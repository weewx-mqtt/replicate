#
#    Copyright (c) 2025-2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#
''' Replicate WeeWX dstabases using MQTT request/response functionality.'''
import argparse
import dataclasses
import datetime
import json
import os
import queue
import random
import sys
import threading
import time
import traceback

import configobj
import paho
import paho.mqtt
import paho.mqtt.client

import weecfg
import weeutil
import weeutil.logger
import weewx
import weewx.drivers
import weewx.engine

from weeutil.weeutil import move_with_timestamp, to_bool, to_float, to_int

from user import mqttcommon
from user import weewx_common

# All the weewx-mqtt extensions ship their own copy of mqttcommon. Fail loudly when the
# loaded copy is older than this extension needs, instead of with a mysterious error later.
if getattr(mqttcommon, 'MQTTCOMMON_API', (0, 0)) < (1, 5):
    raise ImportError("user.mqttcommon is too old. An older weewx-mqtt extension likely overwrote it during"
                      " install; reinstall or upgrade all the weewx-mqtt extensions.")

# All the weewx-mqtt extensions ship their own copy of the shared configuration-validation core.
# Fail loudly when the loaded copy is older than this extension needs, instead of with a mysterious error later.
if getattr(weewx_common, 'WEEWX_COMMON_API', (0, 0)) < (1, 2):
    raise ImportError("user.weewx_common is too old. An older weewx-mqtt extension likely overwrote it during"
                      " install; reinstall or upgrade all the weewx-mqtt extensions.")

VERSION = "1.3.0-rc04a"
DRIVER_NAME = 'MQTTRequester'
DRIVER_VERSION = VERSION
REQUEST_TOPIC = 'replicate/request'
RESPONSE_TOPIC = 'replicate/response'
ARCHIVE_TOPIC = 'replicate/archive'
# How long the requester waits for its subscriptions before asking for catchup data.
CONNECT_TIMEOUT = 30


# Kept as a module alias so callers and tests keep their existing patch point.
log_direct = mqttcommon.log_direct

# The subsection name reserved for the connection options, not a replicating instance.
TLS_SECTION = 'tls'

# Fields WeeWX's addRecord() needs; they cannot be dropped or renamed.
REQUIRED_FIELDS = ('dateTime', 'usUnits')

# A response message is an archive record unless it carries this property as 'metadata'.
# Records deliberately omit the property, so an older requester keeps reading them unchanged.
MESSAGE_TYPE_PROPERTY = 'message_type'
MESSAGE_TYPE_METADATA = 'metadata'
# The request property that asks the responder for the metadata messages.
METADATA_REQUEST_PROPERTY = 'metadata'
# The request property that asks the responder for the request range's record count.
TOTAL_REQUEST_PROPERTY = 'total'

# How many times a refused publish is retried before the response is abandoned.
PUBLISH_ATTEMPTS = 3

# How long the requester waits for paho to write its queued requests at shutdown.
SHUTDOWN_WRITE_TIMEOUT = 2

# Queued when the last 'catchup' request completes, so the driver thread wakes instead of
# waiting out the retry timeout. The infinite timestamp sorts it after every record.
CATCHUP_COMPLETE = (float('inf'), None)

def _instance_names(section):
    ''' The replicating instance subsections; 'tls' is reserved for the connection options. '''
    return [name for name in section.sections if name != TLS_SECTION]

def _to_int_option(value, default):
    ''' Parse an integer option; a blank value falls back to the default. '''
    if value is None or value == '':
        value = default
    return to_int(value)

def _username_only_authentication(section, side):
    ''' Validate username-only credentials, returning whether they are enabled. '''
    try:
        enabled = to_bool(section.get('send_username_without_password', False))
    except ValueError as exception:
        raise ValueError(f"Invalid 'send_username_without_password' option for [[{side}]]; "
                         "expected a boolean.") from exception
    if enabled:
        try:
            mqttcommon.validate_username_only(section.get('username'), section.get('password'))
        except ValueError as exception:
            raise ValueError(f"Invalid credentials for [[{side}]]: {exception}") from exception
    return enabled

def _field_list(binding, option):
    ''' A comma separated field name option as a list, without blanks. '''
    value = binding.get(option)
    if not value:
        return []
    entries = value if isinstance(value, (list, tuple)) else [value]
    return [name for entry in entries for name in (part.strip() for part in str(entry).split(',')) if name]

def _field_ignore(section, source, binding_key):
    ''' A field section's 'ignore' option, defaulting to False when absent or blank. '''
    value = section.get('ignore', False)
    if value == '':
        value = False
    try:
        return to_bool(value)
    except ValueError as exception:
        raise ValueError(f"The field mapping for '{binding_key}' has an invalid 'ignore' "
                         f"for '{source}': {value}.") from exception

def _require_not_required(name, binding_key, text):
    ''' Refuse a field rule on a field WeeWX's addRecord() needs. '''
    if name in REQUIRED_FIELDS:
        raise ValueError(f"The field mapping for '{binding_key}' {text}")

def _field_sections(binding):
    ''' The binding's field sections, ignoring anything that is not one. '''
    sections = binding.get('fields')
    if not isinstance(sections, dict):
        return {}
    return {source: section for source, section in sections.items() if isinstance(section, dict)}

def _field_local_name(source, section, binding_key, targets):
    ''' The local name of a field section, refusing a duplicate or a required name. '''
    local = str(section.get('name') or '').strip() or source
    _require_not_required(local, binding_key,
                          f"cannot rename '{source}' to '{local}', which is required by WeeWX.")
    if local in targets:
        raise ValueError(f"The field mapping for '{binding_key}' maps both '{targets[local]}' and "
                         f"'{source}' to '{local}'.")
    targets[local] = source
    return local

@dataclasses.dataclass
class FieldMap:
    ''' Which responder fields a binding replicates, and their local names. '''
    fields: dict = dataclasses.field(default_factory=dict)
    ignore_fields: tuple = ()
    replicate_fields: tuple = ()

    def map_record(self, record):
        ''' The record with the binding's field rules applied; unchanged without any rules. '''
        if not (self.fields or self.ignore_fields or self.replicate_fields):
            return record
        mapped = {}
        renamed = {}
        for source, value in record.items():
            local = self.local_name(source)
            if local is None:
                continue
            if local == source:
                mapped[source] = value
            else:
                renamed[local] = value
        # A rename wins over a kept field that already holds its local name.
        mapped.update(renamed)
        return mapped

    def local_name(self, source):
        ''' The local name of a responder field, or None when it is not replicated. '''
        if source in REQUIRED_FIELDS:
            return source
        section = self.fields.get(source)
        if section is not None:
            return None if section.get('ignore') else section.get('name') or source
        if source in self.ignore_fields:
            return None
        if self.replicate_fields and source not in self.replicate_fields:
            return None
        return source

def parse_field_map(binding, binding_key):
    ''' Parse a requester binding's field rules into a FieldMap. '''
    ignore_fields = _field_list(binding, 'ignore_fields')
    for name in ignore_fields:
        _require_not_required(name, binding_key, f"cannot ignore '{name}', which is required by WeeWX.")
    fields = {}
    targets = {}
    for source, section in _field_sections(binding).items():
        _require_not_required(source, binding_key, f"cannot configure '{source}', which is required by WeeWX.")
        local = _field_local_name(source, section, binding_key, targets)
        fields[source] = {'name': local, 'ignore': _field_ignore(section, source, binding_key)}
    return FieldMap(fields=fields,
                    ignore_fields=tuple(ignore_fields),
                    replicate_fields=tuple(_field_list(binding, 'replicate_fields')))

class ThreadError(Exception):
    ''' Exception raised when a critical error occurs in a child thread. '''

class MQTTClient():  # (paho callback adapter) pylint: disable=too-many-instance-attributes
    ''' Wrap paho mqtt to protect from breaking changes. '''
    def __init__(self, logger, client_id, userdata, log_connection=True):
        if not mqttcommon.has_v2_api():
            raise ValueError("paho mqtt v2 is required.")

        self.logger = logger
        self.client_id = client_id
        self.log_connection = log_connection
        self.client = mqttcommon.create_client(mqttcommon.API_V2_MQTT5,
                                               client_id=client_id,
                                               protocol=paho.mqtt.client.MQTTv5,
                                               userdata=userdata)

        # The reconnect delays are not configurable; use the paho defaults.
        mqttcommon.configure_reconnect_delay(self.client, min_delay=1, max_delay=128)

        self._on_connect = None
        self._on_connect_fail = None
        self._on_disconnect = None
        self._on_log = None
        self._on_message = None
        self._on_publish = None
        self._on_subscribe = None

        # The disconnect is always logged; a consumer's handler is optional.
        self.client.on_disconnect = self._client_on_disconnect

    # Properties for each supported callback

    @property
    def on_connect(self):
        ''' The on_connect call back function. '''
        return self._on_connect

    @on_connect.setter
    def on_connect(self, value):
        self._on_connect = value
        if value:
            self.client.on_connect = self._client_on_connect
        else:
            self.client.on_connect = None

    @property
    def on_connect_fail(self):
        ''' The on_connect_fail call back function. '''
        return self._on_connect_fail

    @on_connect_fail.setter
    def on_connect_fail(self, value):
        self._on_connect_fail = value
        if value:
            self.client.on_connect_fail = self._client_on_connect_fail
        else:
            self.client.on_connect_fail = None

    @property
    def on_disconnect(self):
        ''' The on_disconnect call back function. '''
        return self._on_disconnect

    @on_disconnect.setter
    def on_disconnect(self, value):
        self._on_disconnect = value
        # The disconnect is always logged; the consumer's handler is optional.
        self.client.on_disconnect = self._client_on_disconnect

    @property
    def on_log(self):
        ''' The on_log call back function. '''
        return self._on_log

    @on_log.setter
    def on_log(self, value):
        self._on_log = value
        if value:
            self.client.on_log = self._client_on_log
        else:
            self.client.on_log = None

    @property
    def on_message(self):
        ''' The on_message call back function. '''
        return self._on_message

    @on_message.setter
    def on_message(self, value):
        self._on_message = value
        if value:
            self.client.on_message = self._client_on_message
        else:
            self.client.on_message = None

    @property
    def on_publish(self):
        ''' The on_publish call back function. '''
        return self._on_publish

    @on_publish.setter
    def on_publish(self, value):
        self._on_publish = value
        if value:
            self.client.on_publish = self._client_on_publish
        else:
            self.client.on_publish = None

    @property
    def on_subscribe(self):
        ''' The on_subscribe call back function. '''
        return self._on_subscribe

    @on_subscribe.setter
    def on_subscribe(self, value):
        self._on_subscribe = value
        if value:
            self.client.on_subscribe = self._client_on_subscribe
        else:
            self.client.on_subscribe = None

    # The  wrappers of the callbacks are next

    def _client_on_connect(self, _client, userdata, flags, reason_code, _properties):
        if self.log_connection:
            rc = int(reason_code.value)
            self.logger.info(None,
                             f"Connected with result code {rc}, "
                             f"{mqttcommon.reason_code_string(mqttcommon.API_V2_MQTT5, 'on_connect', reason_code)}")
            self.logger.info(None, f"Connection flags: {str(flags)}.")
        self._on_connect(userdata)

    def _client_on_connect_fail(self, _client, userdata):
        self._on_connect_fail(userdata)

    def _client_on_disconnect(self, _client, userdata, _flags, reason_code, _properties):
        rc = int(reason_code.value)
        msg_text = (f"Disconnected with result code {rc}, "
                    f"{mqttcommon.reason_code_string(mqttcommon.API_V2_MQTT5, 'on_disconnect', reason_code)}")
        if rc == 0:
            if self.log_connection:
                self.logger.info(None, msg_text)
        else:
            self.logger.error(None, msg_text)
        if self._on_disconnect:
            self._on_disconnect(userdata, rc)

    def _client_on_log(self, _client, userdata, level, msg):
        """ The on_log callback. """
        self._on_log(userdata, level, msg)

    def _client_on_message(self, _client, userdata, msg):
        self._on_message(userdata, msg)

    def _client_on_publish(self, _client, userdata, mid, _reason_codes, _properties):
        """ The on_publish callback. """
        self._on_publish(userdata, mid)

    def _client_on_subscribe(self, _client, userdata, mid, _reason_code_list, _properties):
        self._on_subscribe(userdata, mid)

    # The wrappers of the  client methods are next

    def set_credentials(self, username, password, username_only=False):
        ''' Set the credentials used to authenticate with the broker. '''
        mqttcommon.apply_credentials(self.client, username, password, username_only=username_only)

    def set_tls(self, tls_dict):
        ''' Configure TLS when the section is present and enabled. '''
        if not tls_dict or not to_bool(tls_dict.get('enable', True)):
            return

        def format_error(option, value):
            return f"Invalid '{option}', {value}."

        mqttcommon.configure_tls(self.client, tls_dict, format_error=format_error)

    def connect(self, host, port, keepalive):
        ''' Connect to the MQTT server. '''
        mqttcommon.connect(self.client, mqttcommon.API_V2_MQTT5, host=host, port=port, keepalive=keepalive)

    def connect_async(self, host, port, keepalive, clean_start=True):
        ''' Start the connection; paho's network loop completes it and retries failures. '''
        mqttcommon.connect_async(self.client, mqttcommon.API_V2_MQTT5,
                                 host=host, port=port, keepalive=keepalive,
                                 clean_start=clean_start)

    def disconnect(self):
        ''' Disconnect from the MQTT server. '''
        self.client.disconnect()

    def loop_start(self):
        ''' Start paho's network loop thread. '''
        return self.client.loop_start()

    def loop_stop(self):
        ''' Stop paho's network loop thread. '''
        return self.client.loop_stop()

    def wait_for_pending_writes(self, timeout):
        ''' Wait for paho to write its queued packets; True when none are left.

        A QoS 0 publish is confirmed as soon as it is queued, so a confirmed publish says
        nothing about whether the network thread has written it. want_write() is paho's own
        check for data still waiting to be written. '''
        deadline = time.time() + timeout
        while self.client.want_write():
            if time.time() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def publish(self, topic, data, qos, retain, properties=None):  # pylint: disable=too-many-arguments,too-many-positional-arguments
        ''' Publish a MQTT message. '''
        return self.client.publish(topic, data, qos, retain, properties)

    def subscribe(self, topic, qos):
        ''' Subscribe to a MQTT topic. '''
        return self.client.subscribe(topic, qos)

@dataclasses.dataclass
# (configuration object) pylint: disable=too-many-instance-attributes
class MQTTResponderConfig:
    ''' The configuration options for the responder. '''
    client_id: str = None
    enabled: bool = None
    instance_name: str = None
    request_topic: str = None
    archive_topic: str = None
    delta: int = None
    batch_size: int = None
    batch_sleep: float = None
    max_limit: int = None
    inflight_limit: int = None
    wait_for_inflight: int = None
    log_msg_count: int = None
    host: str = None
    port: int = None
    keepalive: int = None
    username: str = None
    password: str = None
    send_username_without_password: bool = False
    tls: dict = None
    subscribe_qos: int = None
    publish_qos: int = None
    max_responder_threads: int = None
    log_mqtt: bool = None
    wait_for_thread_shutdown: int = None

def parse_responder_config(config_dict, logger):
    ''' Parse the responder's configuration options. '''
    client_id = 'MQTTReplicateRespond-' + str(random.randint(1000, 9999))  # nosec B311 - client id suffix, not security

    service_dict = config_dict.get('MQTTReplicate', {}).get('Responder', {})
    enabled = to_bool(service_dict.get('enable', True))
    wait_for_thread_shutdown = to_int(service_dict.get('wait_for_thread_shutdown', 20))
    if wait_for_thread_shutdown is None:
        wait_for_thread_shutdown = 20
    if not enabled:
        return MQTTResponderConfig(client_id=client_id,
                                   enabled=False,
                                   wait_for_thread_shutdown=wait_for_thread_shutdown)

    username_only = _username_only_authentication(service_dict, 'Responder')
    exclude_keys = ['password']
    if username_only:
        exclude_keys.append('username')
    sanitized_service_dict = {k: service_dict[k] for k in set(list(service_dict.keys())) - set(exclude_keys)}
    logger.debug(None, f"Sanitized configuration (removed: {', '.join(exclude_keys)}): {sanitized_service_dict}.")
    if username_only:
        logger.info(None, "MQTT authentication: username without a password (username hidden).")

    instance_names = _instance_names(service_dict)
    if len(instance_names) > 1:
        raise AttributeError("Only one instance is allowed.")

    if not instance_names:
        raise AttributeError("At least one instance is required.")

    instance_name = instance_names[0]
    # request_topic is a prefix on both sides; the instance name is what keeps
    # instances on a shared broker apart.
    request_topic = service_dict.get('request_topic', REQUEST_TOPIC)

    return MQTTResponderConfig(
        client_id=client_id,
        enabled=True,
        instance_name=instance_name,
        request_topic=f'{request_topic}/{instance_name}',
        archive_topic=service_dict.get('archive_topic', ARCHIVE_TOPIC),
        delta=to_int(service_dict.get('delta', 60)),
        batch_size=to_int(service_dict.get('batch_size', 200)),
        batch_sleep=to_float(service_dict.get('batch_sleep', 0.1)),
        max_limit=_to_int_option(service_dict.get('max_limit'), 0) or 0,
        # 0 means no limit, which PublishTracker spells as None.
        inflight_limit=_to_int_option(service_dict.get('inflight_limit'), 50) or None,
        wait_for_inflight=to_int(service_dict.get('wait_for_inflight', 2)),
        log_msg_count=to_int(service_dict.get('log_msg_count', 1000)),
        host=service_dict.get('host', 'localhost'),
        port=to_int(service_dict.get('port', 1883)),
        keepalive=to_int(service_dict.get('keepalive', 60)),
        username=service_dict.get('username') or None,
        password=None if username_only else service_dict.get('password') or None,
        send_username_without_password=username_only,
        tls=service_dict.get(TLS_SECTION),
        subscribe_qos=to_int(service_dict.get('subscribe_qos', 1)),
        publish_qos=to_int(service_dict.get('publish_qos', 1)),
        max_responder_threads=to_int(service_dict.get('max_responder_threads', 1)),
        log_mqtt=to_bool(service_dict.get('log_mqtt', False)),
        wait_for_thread_shutdown=wait_for_thread_shutdown,
    )

class MQTTResponder(weewx.engine.StdService):
    # (service state) pylint: disable=too-many-instance-attributes
    ''' The "server" that sends the replication data to the requester/client. '''
    def __init__(self, engine, config_dict):
        super().__init__(engine, config_dict)
        self.logger = mqttcommon.Logger(self.__class__.__name__,
                                        log_queue=queue.Queue(), log_name=__name__)

        self.config = parse_responder_config(config_dict, self.logger)
        self.client_id = self.config.client_id
        self.logger.debug(None, f"Main MQTT client: {self.client_id}.")

        self.enabled = self.config.enabled
        if not self.enabled:
            self.logger.info(None, "Responder not enabled, exiting.")
            return

        self.logger.log_environment(config_dict, VERSION)

        self.main_data_binding = None
        self.data_bindings = {}
        service_dict = config_dict.get('MQTTReplicate', {}).get('Responder', {})
        for data_binding_name, data_binding in service_dict[self.config.instance_name].items():
            data_binding_key = f"{self.config.instance_name}/{data_binding_name}"
            self.data_bindings[data_binding_key] = {}
            self.data_bindings[data_binding_key]['delta'] = data_binding.get('delta', self.config.delta)
            self.data_bindings[data_binding_key]['type'] = data_binding.get('type', 'secondary')
            manager_dict = weewx.manager.get_manager_dict_from_config(config_dict,
                                                                      data_binding_name)
            self.data_bindings[data_binding_key]['dbmanager'] = \
                weewx.manager.open_manager(manager_dict)
            if self.data_bindings[data_binding_key]['type'] == 'main':
                if self.main_data_binding is not None:
                    raise ValueError(f"Multiple 'main' data bindings found, {self.main_data_binding}, {data_binding_key}.")
                self.main_data_binding = data_binding_key

        self.logger.debug(None, f"Data bindings: {self.data_bindings}.")

        if self.main_data_binding is None:
            raise ValueError("No 'main' data bindings found.")

        self.bind(weewx.NEW_ARCHIVE_RECORD, self.new_archive_record)

        self.mqtt_client = MQTTClient(self.logger, self.client_id, None)
        self.mqtt_client.set_credentials(
            self.config.username, self.config.password,
            username_only=self.config.send_username_without_password)
        self.mqtt_client.set_tls(self.config.tls)
        self.mqtt_client.on_connect = self._on_connect
        if self.config.log_mqtt:
            self.mqtt_client.on_log = self._on_log
        self.mqtt_client.on_message = self._on_message
        self.mqtt_logger = mqttcommon.paho_log_methods(self.logger)

        self.data_queue = queue.Queue()
        self.threads = []
        # A shared event, so a thread pool thread can signal that it has failed.
        self.thread_error = threading.Event()
        for _i in range(self.config.max_responder_threads):
            thread = MQTTResponderThread(self.logger,
                                         self.thread_error,
                                         self.data_queue,
                                         self.config,
                                         config_dict,
                                         self.mqtt_client)
            thread.start()
            self.threads.append(thread)

        # paho's network loop owns the first connection and every reconnect.
        self.mqtt_client.connect_async(self.config.host, self.config.port, self.config.keepalive)
        self.mqtt_client.loop_start()

    def shutDown(self):  # (WeeWX API name) pylint: disable=invalid-name
        """ Stop the responder threads and close the databases. """
        if not self.enabled:
            self.logger.shutdown(self.config.wait_for_thread_shutdown)
            return

        try:
            self.logger.info(None, 'Shutting down.')

            self._stop_threads()

            for _, data_binding in self.data_bindings.items():
                data_binding['dbmanager'].close()
        finally:
            # Flush the queued messages after the threads that produced them have stopped.
            self.logger.info(None, 'Shutting down the logger thread.')
            self.logger.shutdown(self.config.wait_for_thread_shutdown)

        # Logged directly: queued entries are never written once the logger thread has stopped.
        log_direct(self.__class__.__name__, 'INFO', "MQTTResponder is shut down.")

    def _stop_threads(self):
        ''' Stop the responder threads, then paho's network loop. '''
        timeout = self.config.wait_for_thread_shutdown

        if self.threads:
            self.logger.info(None, 'Shutting down the responder threads.')
            for _ in range(self.config.max_responder_threads):
                self.data_queue.put(None)

            for thread in self.threads:
                thread.join(timeout)
                if thread.is_alive():
                    log_direct(self.__class__.__name__, 'ERROR',
                               f"A responder thread did not shut down within {timeout} seconds.")

        # Disconnect before stopping the loop, so the DISCONNECT packet gets sent.
        self.logger.info(None, 'Shutting down the loop.')
        if not self.mqtt_client.wait_for_pending_writes(self.config.wait_for_inflight):
            self.logger.error(None, 'Not every queued message was written before disconnecting.')
        self.mqtt_client.disconnect()
        self.mqtt_client.loop_stop()

    def new_archive_record(self, event):
        ''' Handle the new_archive_record event.'''
        if self.thread_error.is_set():
            raise ThreadError('A thread pool thread ended abnormally.')
        for data_binding_name, data_binding in self.data_bindings.items():
            if data_binding['type'] == 'main':
                continue

            timestamp = event.record['dateTime']
            # some extensions do not force the timestamp to be on an interval
            record = data_binding['dbmanager'].getRecord(timestamp, max_delta=data_binding['delta'])
            if record:
                payload = json.dumps(record)
                self.publish_payload(data_binding_name, self.config.publish_qos, payload)
            else:
                self.logger.info(None, f'No record found for binding {data_binding_name} '
                                 f'and timestamp {timestamp}.')

        payload = json.dumps(event.record)
        self.publish_payload(self.main_data_binding, self.config.publish_qos, payload)

    def publish_payload(self, data_binding_name, qos, payload):
        ''' Publish the record. '''
        properties = paho.mqtt.client.Properties(paho.mqtt.client.PacketTypes.PUBLISH)
        properties.UserProperty = [
            ('data_binding', data_binding_name)
        ]
        self.logger.debug(None, f'Publishing on topic {self.config.archive_topic}, properties {properties}, payload: {payload}.')
        self.mqtt_client.publish(self.config.archive_topic,
                                 payload,
                                 qos,
                                 False,
                                 properties=properties)

    def _on_connect(self, _userdata):
        ''' Subscribe to the request topic. '''
        try:
            (result, mid) = self.mqtt_client.subscribe(self.config.request_topic, self.config.subscribe_qos)
            self.logger.info(None, f"Subscribing to {self.config.request_topic}, "
                             f"mid {int(mid)}, "
                             f"result code {int(result)}.")
        except Exception as exception:  # (want to catch all) pylint: disable=broad-exception-caught
            # paho's network thread must not die on a callback exception.
            self.logger.error(None, f"Subscribing failed with {type(exception)} and reason {exception}.")

    def _on_log(self, _userdata, level, msg):
        self.mqtt_logger.get(level, self.logger.info)(None, f"({self.config.client_id}) MQTT log: {msg}")

    def _on_message(self, _userdata, msg):
        try:
            self.logger.debug(None, f"Request, topic: {msg.topic}, "
                              f"properties: {msg.properties} "
                              f"qos: {int(msg.qos)}, "
                              f"retain: {msg.retain}, "
                              f"payload: {msg.payload} ")

            if not hasattr(msg.properties, 'UserProperty'):
                self.logger.error(None, f'Request with topic skipped: {msg.topic} '
                                  f'payload: {msg.payload} '
                                  'has no UserProperty.')

                return

            user_property = msg.properties.UserProperty
            data_binding = None
            for keyword_value in user_property:
                if keyword_value[0] == 'data_binding':
                    data_binding = keyword_value[1]
                    break

            if not data_binding:
                self.logger.error(None, f'Request with topic skipped: {msg.topic} '
                                  f'UserProperty: {msg.properties.UserProperty} '
                                  f'payload: {msg.payload} '
                                  "has no 'data_binding' UserProperty.")
                return

            if data_binding not in self.data_bindings:
                self.logger.error(None, f'Request with topic skipped: {msg.topic} '
                                  f'UserProperty: {msg.properties.UserProperty} '
                                  f'payload: {msg.payload} '
                                  f"has unknown 'data_binding' {data_binding}.")
                return

            response_topic = msg.properties.ResponseTopic

            properties = paho.mqtt.client.Properties(paho.mqtt.client.PacketTypes.PUBLISH)
            properties.UserProperty = [
                ('data_binding', data_binding)
            ]

            start_timestamp = int(msg.payload.decode('utf-8'))

            data = {'topic': response_topic,
                    'start_timestamp': start_timestamp,
                    'data_binding': data_binding,
                    'options': dict(user_property),
                    'properties': properties}
            self.data_queue.put(data)
            self.logger.debug(None, f'Request with data binding {data_binding}, '
                              f'response topic {response_topic} has been queued for processing: {data}')
        except Exception as exception:  # (want to catch all ) pylint: disable=broad-exception-caught
            self.logger.error(None, f"Request message failed with {type(exception)} and reason {exception}.")
            self.logger.error(None, f"{traceback.format_exc()}")

@dataclasses.dataclass
class ResponseSummary:
    ''' What one response has published, and the chunk the next metadata message covers. '''
    chunk_size: int = 0
    chunk: int = 1
    record_count: int = 0
    first_timestamp: int = None
    last_timestamp: int = None
    total_count: int = 0
    range_count: int = None
    has_more: bool = False
    incomplete: bool = False
    error: str = None
    timestamps: list = dataclasses.field(default_factory=list)

    def add(self, timestamp):
        ''' Add one sent record. '''
        self.record_count += 1
        self.total_count += 1
        if self.first_timestamp is None:
            self.first_timestamp = timestamp
        self.last_timestamp = timestamp
        self.timestamps.append(timestamp)

    def chunk_full(self):
        ''' Whether the current chunk holds every record it may report. '''
        return bool(self.chunk_size) and self.record_count >= self.chunk_size

    def start_chunk(self):
        ''' Start the next chunk once the current one has been reported. '''
        self.chunk += 1
        self.record_count = 0
        self.first_timestamp = None
        self.last_timestamp = None
        self.timestamps = []

class MQTTResponderThread(threading.Thread):
    # (thread state) pylint: disable=too-many-instance-attributes
    '''  Publish the requested data. '''
    def __init__(self,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                 logger,
                 thread_error,
                 data_queue,
                 config,
                 config_dict,
                 mqtt_client):
        threading.Thread.__init__(self)
        self.thread_id = threading.get_native_id()
        self.logger = logger
        self.thread_error = thread_error
        self.data_queue = data_queue
        self.config = config
        self.config_dict = config_dict
        self.mqtt_client = mqtt_client

        self.data_bindings = {}

        service_dict = config_dict.get('MQTTReplicate', {}).get('Responder', {})

        for data_binding_name, data_binding in service_dict[config.instance_name].items():
            data_binding_key = f"{config.instance_name}/{data_binding_name}"
            self.data_bindings[data_binding_key] = {}
            self.data_bindings[data_binding_key]['delta'] = data_binding.get('delta', config.delta)
            self.data_bindings[data_binding_key]['type'] = data_binding.get('type', 'secondary')
            self.data_bindings[data_binding_key]['manager_dict'] = \
                weewx.manager.get_manager_dict_from_config(config_dict, data_binding_name)

        # Each publish is tracked before the next is handed to paho, so a full window waits
        # for the oldest instead of letting paho's own queue grow without bound. The batch
        # boundary still drains and paces the whole batch.
        self.inflight = mqttcommon.PublishTracker(max_outstanding=config.inflight_limit)

    def run(self):
        ''' Publish the data. '''
        threading.current_thread().name = f"MQTTReplicate-{self.thread_id}"
        self.logger.info(None, f"MQTTResponderThread, {threading.current_thread().name}, is running.")
        for _data_binding_key, data_binding in self.data_bindings.items():
            data_binding['dbmanager'] = weewx.manager.open_manager(data_binding['manager_dict'])

        while True:
            try:
                data = self.data_queue.get()
                if not data:
                    break
                self._respond(data)
            except Exception as exception:  # (want to catch all ) pylint: disable=broad-exception-caught
                self.logger.error(None, f'Responding/publishing topic {data["topic"]} '
                                  f'data_binding {data["data_binding"]} '
                                  f'qos {self.config.publish_qos} '
                                  f'properties {data["properties"]} '
                                  f"failed with {type(exception)} and reason {exception}.")
                self.logger.error(None, f"{traceback.format_exc()}")
                self.thread_error.set()
                break

        # As in publish, the thread drains before the service stops paho's network loop.
        self._drain_inflight(self.config.wait_for_inflight)

        for _data_binding_key, data_binding in self.data_bindings.items():
            data_binding['dbmanager'].close()

        self.logger.info(None, "Responder thread is shut down.")

    def _respond(self, data):
        ''' Respond to one request by publishing its records and the metadata. '''
        self.logger.debug(None, f"In MQTTResponderThread.run request: {data}")

        summary = self._publish_records(data)
        if self._metadata_requested(data):
            self._publish_metadata(data, summary, final=True)

        self.logger.info(None, f'Responding/publishing topic {data["topic"]} '
                         f'data_binding {data["data_binding"]} '
                         f'qos {self.config.publish_qos} '
                         f'properties {data["properties"]} '
                         f'with records: {summary.total_count}.')
        self._flush_inflight(data)

    def _publish_records(self, data):
        ''' Publish the records for one request; return what was sent. '''
        summary = ResponseSummary(chunk_size=self._request_chunk(data))
        publish_metadata = self._metadata_requested(data)
        end_timestamp = self._request_count(data, 'end_timestamp')
        limit = self._response_limit(data)
        self._record_range_count(data, summary, end_timestamp, publish_metadata)
        self._publish_range_total(data, summary)
        self.logger.debug(None, f'Responding/publishing topic {data["topic"]} '
                          f'data_binding {data["data_binding"]} '
                          f'qos {self.config.publish_qos} '
                          f'properties {data["properties"]} '
                          f'end_timestamp {end_timestamp} limit {limit} chunk {summary.chunk_size}')

        records = iter(self.data_bindings[data['data_binding']]['dbmanager']
                       .genBatchRecords(data['start_timestamp'], end_timestamp))
        record = next(records, None)
        while record is not None:
            if not self._publish_one(data, record, summary):
                break
            # One record ahead, so the last chunk is reported as the final metadata,
            # never as a checkpoint followed by an empty end.
            record = next(records, None)
            if record is None:
                break
            if self._response_limit_reached(summary, limit):
                summary.has_more = True
                break
            if publish_metadata and summary.chunk_full():
                self._publish_metadata(data, summary, final=False)
                summary.start_chunk()

        return summary

    def _record_range_count(self, data, summary, end_timestamp, publish_metadata):
        ''' Count the request's range when the metadata will carry it. '''
        if publish_metadata and self._total_requested(data):
            summary.range_count = self._count_range(data, end_timestamp)

    def _publish_range_total(self, data, summary):
        ''' Send the range's total before the records, so the first progress line has it. '''
        if summary.range_count is not None:
            self._publish_metadata(data, summary, final=False)
            summary.start_chunk()

    def _count_range(self, data, end_timestamp):
        ''' Count the records in the request's range before the response streams. '''
        dbmanager = self.data_bindings[data['data_binding']]['dbmanager']
        sql = f"SELECT COUNT(*) FROM {dbmanager.table_name} WHERE dateTime > ?"  # nosec B608 - table_name is from the DB manager
        params = (data['start_timestamp'],)
        if end_timestamp is not None:
            sql += " AND dateTime <= ?"
            params += (end_timestamp,)
        return dbmanager.getSql(sql, params)[0]

    @staticmethod
    def _response_limit_reached(summary, limit):
        ''' Whether the response has sent every record it was asked for.

        The record is already in hand, so a stop here means the responder has more to send. '''
        return bool(limit) and summary.total_count >= limit

    def _publish_one(self, data, record, summary):
        ''' Publish one record, track it, log the progress and pace the batch.

        Returns False when the response cannot continue: a record that paho refuses after the
        retries must not be dropped silently. '''
        mqtt_message_info = self._publish_record(data, record)
        if mqtt_message_info is None:
            summary.incomplete = True
            summary.error = f'publish refused after {PUBLISH_ATTEMPTS} attempts'
            return False

        summary.add(record['dateTime'])
        self._track_inflight(mqtt_message_info)

        if summary.total_count % self.config.log_msg_count == 0:
            self.logger.info(None, f"{summary.total_count} 'catchup' records {weeutil.weeutil.timestamp_to_string(record['dateTime'])} "
                             "have been published.")

        self._pace_batch(data, summary.total_count)
        return True

    def _request_chunk(self, data):
        ''' How often to report progress: the request's chunk, never finer than one batch. '''
        chunk = self._request_count(data, 'chunk') or 0
        if not chunk:
            return 0
        return max(chunk, self.config.batch_size or 1)

    def _response_limit(self, data):
        ''' The records to send in this response: the request's limit, capped by max_limit.

        The range and the window are separate: an end timestamp ends the catchup at that record,
        while the limit ends each response and reports that more are available. Without the
        limit the responder would stream a whole range in one response, which is what overflows
        the broker's queue for the slow consumer the limit exists to protect. '''
        requested = self._request_count(data, 'limit') or 0
        if not self.config.max_limit:
            return requested
        if not requested:
            return self.config.max_limit
        return min(requested, self.config.max_limit)

    def _request_count(self, data, name):
        ''' A non-negative integer request option, or None when it is absent or unusable. '''
        value = data.get('options', {}).get(name)
        if value is None or value == '':
            return None
        try:
            count = to_int(value)
        except (TypeError, ValueError):
            count = None
        if count is None or count < 0:
            self.logger.error(None, f"Ignoring the '{name}' request option: {value}.")
            return None
        return count

    def _publish_record(self, data, record):
        ''' Publish one catchup record, retrying a refused publish; None when it keeps failing.

        paho refuses a publish when its own queue is full or the client is not connected.
        Draining what is already in flight makes room, so the record is retried rather than
        dropped. '''
        payload = json.dumps(record)
        self.logger.debug(None, f"Responding/publishing on topic {data['topic']}, properties {data['properties']}, payload: {payload}.")
        for _attempt in range(PUBLISH_ATTEMPTS):
            mqtt_message_info = self._publish_payload(data, payload, data['properties'])
            if mqtt_message_info.rc == 0:
                return mqtt_message_info
            self._flush_inflight(data)
        return None

    def _publish_metadata(self, data, summary, final):
        ''' Publish a metadata message for the records the summary currently covers. '''
        metadata = self._metadata_payload(data, summary, final)
        payload = json.dumps(metadata)
        properties = paho.mqtt.client.Properties(paho.mqtt.client.PacketTypes.PUBLISH)
        properties.UserProperty = [
            ('data_binding', data['data_binding']),
            (MESSAGE_TYPE_PROPERTY, MESSAGE_TYPE_METADATA),
        ]
        self.logger.debug(None, f"Responding/publishing metadata on topic {data['topic']}, properties {properties}, payload: {payload}.")
        mqtt_message_info = self._publish_payload(data, payload, properties)
        if mqtt_message_info.rc == 0:
            self._track_inflight(mqtt_message_info)
        return mqtt_message_info

    def _metadata_payload(self, data, summary, final):
        ''' The metadata message body; the timestamps are only included when requested. '''
        metadata = {'chunk': summary.chunk,
                    'record_count': summary.record_count,
                    'first_timestamp': summary.first_timestamp,
                    'last_timestamp': summary.last_timestamp,
                    'final': final,
                    'has_more': summary.has_more if final else False,
                    'incomplete': summary.incomplete,
                    'responder_version': VERSION}
        if summary.range_count is not None:
            metadata['total_count'] = summary.range_count
        if summary.error:
            metadata['error'] = summary.error
        if self._timestamps_requested(data):
            metadata['timestamps'] = summary.timestamps
        return metadata

    @staticmethod
    def _timestamps_requested(data):
        ''' Whether the request asked for the record timestamps in the metadata. '''
        return to_bool(data.get('options', {}).get('timestamps', False))

    @staticmethod
    def _total_requested(data):
        ''' Whether the request asked for the total number of records in its range. '''
        return to_bool(data.get('options', {}).get(TOTAL_REQUEST_PROPERTY, False))

    def _publish_payload(self, data, payload, properties):
        ''' Publish a payload; the returned message info carries paho's result code. '''
        mqtt_message_info = self.mqtt_client.publish(data['topic'],
                                                     payload,
                                                     self.config.publish_qos,
                                                     False,
                                                     properties=properties)
        if mqtt_message_info.rc > 0:
            self.logger.error(None, f"Error {int(mqtt_message_info.rc)}, "
                              f"{paho.mqtt.client.error_string(mqtt_message_info.rc)} "
                              f"responding/publishing on topic {data['topic']}, "
                              f"properties {properties}, payload: {payload}.")
        return mqtt_message_info

    @staticmethod
    def _metadata_requested(data):
        ''' Whether the request asked for the metadata messages. '''
        return to_bool(data.get('options', {}).get(METADATA_REQUEST_PROPERTY, False))

    def _pace_batch(self, data, record_count):
        ''' Drain and pace at each batch boundary. '''
        if record_count % self.config.batch_size == 0:
            self._flush_inflight(data)
            if self.config.batch_sleep:
                time.sleep(self.config.batch_sleep)

    def _track_inflight(self, mqtt_message_info):
        ''' Add a publish to the in-flight window. '''
        self.inflight.add(mqtt_message_info, self.config.keepalive)

    def _drain_inflight(self, timeout):
        """ Give paho a bounded chance to confirm in-flight publishes before disconnect. """
        mqttcommon.wait_for_inflight(self.inflight, timeout)

    def _flush_inflight(self, data):
        ''' Wait for the request's outstanding publishes to be confirmed. '''
        inflight = self.inflight.inflight
        if not inflight:
            return

        # Bound the wait by the keepalive, so a lost connection does not hang the thread.
        deadline = time.time() + self.config.keepalive
        while inflight:
            remaining = deadline - time.time()
            if remaining <= 0:
                self.logger.error(None, f'Timed out after {self.config.keepalive} seconds '
                                  f'waiting for {len(inflight)} messages '
                                  f'to be published on topic {data["topic"]}.')
                inflight.clear()
                return
            mqtt_message_info = next(iter(inflight.values()))
            try:
                mqtt_message_info.wait_for_publish(remaining)
            except (ValueError, RuntimeError):
                pass
            del inflight[mqtt_message_info.mid]

def loader(config_dict, engine):
    """ Load and return the driver. """
    return MQTTRequester(config_dict, engine)  # pragma: no cover

@dataclasses.dataclass
# (configuration object) pylint: disable=too-many-instance-attributes
class MQTTRequesterConfig:
    ''' The configuration options for the requester. '''
    client_id: str = None
    loop_interval: float = None
    archive_interval: int = None
    startup_max_tries: float = None
    startup_wait_before_retry: float = None
    archive_max_tries: float = None
    archive_wait_before_retry: float = None
    limit: int = None
    end_timestamp: int = None
    chunk: int = None
    metadata_timestamps: bool = None
    catchup_retry_after: float = None
    subscribe_qos: int = None
    publish_qos: int = None
    archive_topic: str = None
    response_topic: str = None
    request_topic: str = None
    host: str = None
    port: int = None
    keepalive: int = None
    username: str = None
    password: str = None
    send_username_without_password: bool = False
    tls: dict = None
    log_mqtt: bool = None
    wait_for_thread_shutdown: int = None

def parse_requester_config(config_dict, logger):
    ''' Parse the requester's configuration options. '''
    client_id = 'MQTTReplicateRequest-' + str(random.randint(1000, 9999))  # nosec B311 - client id suffix, not security

    stn_dict = config_dict['MQTTReplicate']['Requester']
    username_only = _username_only_authentication(stn_dict, 'Requester')
    exclude_keys = ['password']
    if username_only:
        exclude_keys.append('username')
    sanitized_service_dict = {k: stn_dict[k] for k in set(list(stn_dict.keys())) - set(exclude_keys)}
    logger.debug(None, f"Sanitized configuration (removed: {', '.join(exclude_keys)}): {sanitized_service_dict}.")
    if username_only:
        logger.info(None, "MQTT authentication: username without a password (username hidden).")

    response_topic = stn_dict.get('response_topic', RESPONSE_TOPIC)
    request_topic = stn_dict.get('request_topic', REQUEST_TOPIC)
    wait_for_thread_shutdown = to_int(stn_dict.get('wait_for_thread_shutdown', 20))
    if wait_for_thread_shutdown is None:
        wait_for_thread_shutdown = 20

    return MQTTRequesterConfig(
        client_id=client_id,
        loop_interval=float(stn_dict.get('loop_interval', 2.5)),
        archive_interval=to_int(stn_dict.get('archive_interval', 300)),
        startup_max_tries=float(stn_dict.get('startup_max_tries', 2)),
        startup_wait_before_retry=float(stn_dict.get('startup_wait_before_retry', 10)),
        archive_max_tries=float(stn_dict.get('archive_max_tries', 2)),
        archive_wait_before_retry=float(stn_dict.get('archive_wait_before_retry', 10)),
        limit=to_int(stn_dict.get('limit', 0) or 0) or 0,
        end_timestamp=to_int(stn_dict.get('end_timestamp')) if stn_dict.get('end_timestamp') else None,
        chunk=to_int(stn_dict.get('chunk', 0) or 0) or 0,
        metadata_timestamps=to_bool(stn_dict.get('metadata_timestamps') or False),
        catchup_retry_after=to_float(stn_dict.get('catchup_retry_after') or 60),
        subscribe_qos=to_int(stn_dict.get('subscribe_qos', 1)),
        publish_qos=to_int(stn_dict.get('publish_qos', 1)),
        archive_topic=stn_dict.get('archive_topic', ARCHIVE_TOPIC),
        response_topic=f'{response_topic}/{client_id}',
        request_topic=request_topic,
        host=stn_dict.get('host', 'localhost'),
        port=to_int(stn_dict.get('port', 1883)),
        keepalive=to_int(stn_dict.get('keepalive', 60)),
        username=stn_dict.get('username') or None,
        password=None if username_only else stn_dict.get('password') or None,
        send_username_without_password=username_only,
        tls=stn_dict.get(TLS_SECTION),
        log_mqtt=to_bool(stn_dict.get('log_mqtt', False)),
        wait_for_thread_shutdown=wait_for_thread_shutdown,
    )

class MQTTRequester(weewx.drivers.AbstractDevice):
    # (methods not used) pylint: disable=abstract-method
    # (driver state) pylint: disable=too-many-instance-attributes
    ''' The "client" class that data ts replicated to. '''
    def __init__(self, config_dict, _engine, *, request_missing=True, request_total=False,
                 subscribe_archive=True):
        self.logger = mqttcommon.Logger(self.__class__.__name__,
                                        log_queue=queue.Queue(), log_name=__name__)
        self.logger.log_environment(config_dict, VERSION)

        self.config = parse_requester_config(config_dict, self.logger)
        self.request_total = request_total
        self.subscribe_archive = subscribe_archive
        self.client_id = self.config.client_id
        self.logger.debug(None, f"Main MQTT client: {self.client_id}.")

        self.the_time = time.time()
        self.response_topic = self.config.response_topic

        self.main_data_binding = None
        self.data_bindings = {}
        self.field_maps = {}
        self._build_data_bindings(config_dict)

        self.mqtt_client = MQTTClient(self.logger, self.client_id, None)
        self.mqtt_client.set_credentials(
            self.config.username, self.config.password,
            username_only=self.config.send_username_without_password)
        self.mqtt_client.set_tls(self.config.tls)
        self.mqtt_client.on_connect = self._on_connect
        if self.config.log_mqtt:
            self.mqtt_client.on_log = self._on_log
        self.mqtt_client.on_message = self._on_message
        self.mqtt_client.on_subscribe = self._on_subscribe

        self.mqtt_logger = mqttcommon.paho_log_methods(self.logger)
        self.response_topic_mid = None
        self.subscribed = threading.Event()

        self.data_queue = queue.PriorityQueue()
        # paho's network thread only queues the responses; the driver thread parses them.
        # Anything else keeps that thread from reading the socket during a large 'catchup',
        # and the backlog then lands in the broker's queue, where records are dropped.
        self.message_queue = queue.Queue()

        # The 'catchups' still running, one entry per catchup rather than per response: a
        # windowed catchup stays pending across its windows. request_records() records one
        # before publishing, so a final metadata always has one to clear.
        self.pending_catchup = {}
        # The start of the next window for a binding whose last response reported more records.
        self.catchup_continuation = {}
        # The start of the request currently outstanding, so a window has to make progress.
        self.catchup_start = {}
        # When the outstanding request for a binding was last answered (monotonic), so a window
        # whose response never arrives is asked for again instead of leaving the binding pending.
        self.catchup_awaiting = {}
        # The end of the request, when it was addressed to a range rather than 'everything'.
        self.catchup_end = {}
        # The version of the responder that answered, per binding.
        self.responder_versions = {}
        # The bindings that answered with metadata, so a timeout can say what went wrong.
        self.metadata_seen = set()
        # The record count the responder reported for a binding's catchup range, when asked.
        self.catchup_totals = {}
        # Bindings whose catchup ended without a complete response.
        self.catchup_failures = set()
        # Records received since the last metadata of a binding, and for its catchup as a whole.
        self.window_records = {}
        self.catchup_records = {}
        # The record count the responder reported for the main binding, or None until it does.
        self.catchup_main_record_count = None
        # Live archive records held while their binding catches up. They are written only once
        # the catchup ends, so MAX(dateTime) stays at the backfill position and an interrupted
        # catchup can resume there.
        self.held_records = {}
        # The newest dateTime accepted for each binding, so released holds know what the
        # catchup already covered.
        self.latest_record = {}

        # paho's network loop owns the first connection and every reconnect.
        self.mqtt_client.connect_async(self.config.host, self.config.port, self.config.keepalive)
        self.mqtt_client.loop_start()

        self.logger.debug(None, "Waiting for subscriptions to be set.")
        if not self.subscribed.wait(CONNECT_TIMEOUT):
            message = f"Subscriptions were not set within {CONNECT_TIMEOUT} seconds."
            self.logger.error(None, message)
            raise ValueError(message)

        if request_missing:
            # Request any possible missing records
            # Do it now, so hopefully queue is primed when genStartupRecords is called
            self._request_missing_records()

    def _build_data_bindings(self, config_dict):
        ''' Build the data bindings and validate the 'main' binding. '''
        stn_dict = config_dict['MQTTReplicate']['Requester']
        for instance_name in _instance_names(stn_dict):
            for primary_name, binding in stn_dict[instance_name].items():
                self._add_data_binding(config_dict, instance_name, primary_name, binding)

        self.logger.debug(None, f"Data bindings: {self.data_bindings}.")

        if self.main_data_binding is None:
            raise ValueError("No 'main' data bindings found.")
        self.logger.debug(None, f"Main data binding: {self.main_data_binding}.")

    def _add_data_binding(self, config_dict, instance_name, primary_name, binding):
        ''' Add one data binding, tracking the 'main' binding. '''
        secondary_name = binding['secondary_data_binding']
        data_binding_key = f'{instance_name}/{primary_name}'
        field_map = parse_field_map(binding, data_binding_key)
        self.data_bindings[data_binding_key] = {}
        self.data_bindings[data_binding_key]['request_topic'] = (f'{self.config.request_topic}/'
                                                                 f'{instance_name}')
        self.data_bindings[data_binding_key]['type'] = binding.get('type', 'secondary')
        self.data_bindings[data_binding_key]['manager_dict'] = \
            weewx.manager.get_manager_dict_from_config(config_dict, secondary_name)
        # 5/1/2024 - The DBBinder is instantiated after the driver
        # db_manager = engine.db_binder.get_manager(data_binding=secondary_name,
        #                                          initialize=False)
        db_manager = \
            weewx.manager.open_manager(self.data_bindings[data_binding_key]['manager_dict'],
                                       initialize=binding.get('initialize', True))
        self._check_field_targets(data_binding_key, field_map, db_manager)
        self.field_maps[data_binding_key] = field_map

        self.data_bindings[data_binding_key]['last_good_timestamp'] = \
            db_manager.lastGoodStamp()
        if self.data_bindings[data_binding_key]['last_good_timestamp'] is None:
            self.data_bindings[data_binding_key]['last_good_timestamp'] = 0

        self.data_bindings[data_binding_key]['dbmanager'] = db_manager
        if self.data_bindings[data_binding_key]['type'] == 'main':
            if self.main_data_binding is not None:
                raise ValueError(f"Multiple 'main' data bindings found, {self.main_data_binding}, {data_binding_key}.")
            self.main_data_binding = data_binding_key

    def _check_field_targets(self, data_binding_key, field_map, db_manager):
        ''' Log a rename whose local name is not a column; addRecord() would drop it silently. '''
        renamed = {source: section['name'] for source, section in field_map.fields.items()
                   if not section.get('ignore') and section['name'] != source}
        if not renamed:
            return
        columns = set(db_manager.sqlkeys or [])
        for source, local in renamed.items():
            if local not in columns:
                self.logger.error(None, f"The field mapping for {data_binding_key} renames '{source}' to "
                                        f"'{local}', which is not a column in the local database.")

    def _request_missing_records(self):
        ''' Request any records missing from the secondary bindings. '''
        for data_binding_name, data_binding in self.data_bindings.items():
            if data_binding['type'] == 'main':
                continue
            self.request_records(data_binding_name,
                                 self.config.publish_qos,
                                 data_binding['request_topic'],
                                 data_binding['last_good_timestamp'])

        if self.main_data_binding:
            # Request 'main' last, so new_archive_record event fired after other DBs are updated
            self.request_records(self.main_data_binding,
                                 self.config.publish_qos,
                                 self.data_bindings[self.main_data_binding]['request_topic'],
                                 self.data_bindings[self.main_data_binding]['last_good_timestamp'])

    def _on_connect(self, _userdata):
        ''' Subscribe to the topics the requester listens to. '''
        try:
            (result, mid) = self.mqtt_client.subscribe(self.config.response_topic, self.config.subscribe_qos)
            self.logger.info(None, f"Subscribing to {self.config.response_topic}, "
                             f"mid {int(mid)}, result code {int(result)}.")
            self.response_topic_mid = mid

            if self.subscribe_archive:
                (result, mid) = self.mqtt_client.subscribe(self.config.archive_topic, self.config.subscribe_qos)
                self.logger.info(None, f"Subscribing to {self.config.archive_topic}, "
                                 f"mid {int(mid)}, result code {int(result)}.")
        except Exception as exception:  # (want to catch all) pylint: disable=broad-exception-caught
            # paho's network thread must not die on a callback exception.
            self.logger.error(None, f"Subscribing failed with {type(exception)} and reason {exception}.")

    def _on_log(self, _userdata, level, msg):
        self.mqtt_logger.get(level, self.logger.info)(None, f"({self.config.client_id}) MQTT log: {msg}")

    def _on_message(self, _userdata, msg):
        ''' Queue the response and return to paho's network thread.

        Parsing here would keep that thread from reading the socket, which is how a large
        'catchup' overflows the broker's queue. The driver thread does the work instead. '''
        try:
            self.message_queue.put(msg)
        except Exception as exception:  # (want to catch all) pylint: disable=broad-exception-caught
            # paho's network thread must not die on a callback exception.
            self.logger.error(None, f"Queueing a response failed with {type(exception)} and reason {exception}.")

    def _process_messages(self):
        ''' Parse and route every queued response; only the driver thread may call this. '''
        while True:
            try:
                msg = self.message_queue.get_nowait()
            except queue.Empty:
                return
            self._process_message(msg)

    def _process_message(self, msg):
        ''' Parse one queued response and route it to its records' destination. '''
        try:
            record = json.loads(msg.payload.decode('utf-8'))

            if not hasattr(msg.properties, 'UserProperty'):
                self.logger.error(None, f'Response with topic {msg.topic}, payload: {msg.payload} skipped; has no "UserProperty".')
                return

            user_property = dict(msg.properties.UserProperty)
            data_binding = user_property.get('data_binding')
            message_type = user_property.get(MESSAGE_TYPE_PROPERTY)

            if not data_binding:
                self.logger.error(None, f'Response with topic skipped: {msg.topic} payload: {msg.payload}, UserProperty: {user_property} '
                                  'has no "data_binding" UserProperty.')
                return

            if data_binding not in self.data_bindings:
                self.logger.error(None, f'Response with topic skipped: {msg.topic} payload: {msg.payload}, UserProperty: {user_property} '
                                  f"has unknown 'data_binding' {data_binding}.")
                return

            if message_type == MESSAGE_TYPE_METADATA:
                self._handle_metadata(data_binding, record)
                return

            if message_type is not None:
                # A future message type must not be written as an archive record.
                self.logger.error(None, f'Response with topic {msg.topic}, payload: {msg.payload} '
                                  f"skipped; has unsupported message_type '{message_type}'.")
                return

            if msg.topic == self.config.response_topic:
                self._note_catchup_record(data_binding)

            if msg.topic == self.config.archive_topic and data_binding in self.pending_catchup:
                self._hold_record(data_binding, record)
                return

            self._store_record(data_binding, record)
        except Exception as exception:  # (want to catch all ) pylint: disable=broad-exception-caught
            self.logger.error(None, f"Response failed with {type(exception)} and reason {exception}.")
            self.logger.error(None, f"{traceback.format_exc()}")

    def _hold_record(self, data_binding, record):
        ''' Keep a live archive record until the binding's catchup ends. '''
        self.held_records.setdefault(data_binding, []).append(record)

    def _note_catchup_record(self, data_binding):
        ''' Count a response record against its window, and note that the window is still arriving. '''
        self.window_records[data_binding] = self.window_records.get(data_binding, 0) + 1
        self.catchup_records[data_binding] = self.catchup_records.get(data_binding, 0) + 1
        if data_binding in self.catchup_awaiting:
            self.catchup_awaiting[data_binding] = time.monotonic()

    def _release_held_records(self, data_binding):
        ''' Store the held live records the catchup did not cover; drop the duplicates.

        A record at or below the newest accepted one is one the backfill already wrote; anything
        newer was produced after the responder's last record (or beyond the catchup's end). '''
        held = self.held_records.pop(data_binding, None)
        if not held:
            return
        latest = self.latest_record.get(data_binding)
        released = 0
        for record in sorted(held, key=lambda held_record: held_record['dateTime']):
            if latest is not None and record['dateTime'] <= latest:
                continue
            self._store_record(data_binding, record)
            released += 1
        if released:
            self.logger.info(None, f'Released {released} live records for {data_binding} '
                             'that the catchup did not cover.')

    def _store_record(self, data_binding, record):
        ''' Send one replicated record to its destination, noting it as the newest accepted. '''
        field_map = self.field_maps.get(data_binding)
        if field_map is not None:
            record = field_map.map_record(record)
        self.latest_record[data_binding] = record['dateTime']
        if self.data_bindings[data_binding]['type'] == 'main':
            # For all records from the 'main' db, create an archive_record
            self.data_queue.put((record['dateTime'], record))
        else:
            self._write_record(data_binding, record)

    def _write_record(self, data_binding, record):
        ''' Write one replicated secondary record; one bad record must not stop the loop. '''
        try:
            self.data_bindings[data_binding]['dbmanager'].addRecord(record)
        except Exception as exception:  # (want to catch all) pylint: disable=broad-exception-caught
            self.logger.error(None, f"Response failed with {type(exception)} and reason {exception}.")
            self.logger.error(None, f"{traceback.format_exc()}")

    def _handle_metadata(self, data_binding, metadata):
        ''' Log the metadata that ends a 'catchup' response. '''
        self.metadata_seen.add(data_binding)
        if data_binding in self.catchup_awaiting:
            self.catchup_awaiting[data_binding] = time.monotonic()
        record_count = to_int(metadata.get('record_count')) or 0
        received = self.window_records.pop(data_binding, 0)
        if data_binding in self.pending_catchup and received != record_count:
            self.logger.error(None, f"{data_binding}: the responder reported {record_count} records "
                              f"for a response window, but {received} arrived.")
        self.logger.info(None, f"Response metadata for {data_binding}: "
                         f"{record_count} records, "
                         f"{self._format_timestamp(metadata.get('first_timestamp'))} to "
                         f"{self._format_timestamp(metadata.get('last_timestamp'))}, "
                         f"{self._metadata_state(metadata)}.")
        self._note_metadata_total(data_binding, metadata)
        version = metadata.get('responder_version')
        if version and self.responder_versions.get(data_binding) != version:
            self.responder_versions[data_binding] = version
            self.logger.info(None, f"Responder for {data_binding} is version {version}.")
        if self.data_bindings[data_binding]['type'] == 'main':
            self.catchup_main_record_count = (self.catchup_main_record_count or 0) + record_count
        if to_bool(metadata.get('final', False)):
            self._finish_or_continue(data_binding, metadata)
        if to_bool(metadata.get('incomplete', False)):
            self.catchup_failures.add(data_binding)
            self.logger.error(None, f"The responder could not publish the whole response for {data_binding}: "
                              f"{metadata.get('error')}.")

    def _note_metadata_total(self, data_binding, metadata):
        ''' Keep the range's record count when the responder reported one. '''
        total_count = to_int(metadata.get('total_count'))
        if total_count is not None:
            self.catchup_totals[data_binding] = total_count

    @staticmethod
    def _metadata_state(metadata):
        ''' What a metadata message means, in words that do not borrow protocol field names. '''
        if not to_bool(metadata.get('final', False)):
            return 'progress checkpoint'
        if to_bool(metadata.get('has_more', False)):
            return 'more to come'
        return 'catchup complete'

    def _finish_or_continue(self, data_binding, metadata):
        ''' End the catchup, or remember where the next window starts.

        A windowed catchup keeps its pending entry: it is not finished until a response reports
        that nothing is left, otherwise the completion sentinel would release the startup wait
        after the first window. '''
        if not to_bool(metadata.get('has_more', False)):
            self._clear_pending_catchup(data_binding)
            return

        next_start = self._next_window_start(data_binding, metadata.get('last_timestamp'))
        if next_start is None:
            self._clear_pending_catchup(data_binding)
            return
        self.catchup_continuation[data_binding] = next_start

    def _next_window_start(self, data_binding, last_timestamp):
        ''' The start of the window after this one, or None when it cannot be worked out.

        The responder sent records, so it must have said which one was last; without that a
        continuation would restart from a guess. '''
        try:
            last = to_int(last_timestamp)
        except (TypeError, ValueError):
            last = None
        if last is None:
            self.logger.error(None, f"The responder reported more records for {data_binding} "
                              f"but the last timestamp is unusable: {last_timestamp}.")
            return None

        next_start = last + 1
        current_start = self.catchup_start.get(data_binding)
        if current_start is not None and next_start <= current_start:
            self.logger.error(None, f"The responder reported more records for {data_binding} "
                              f"but did not move past {self._format_timestamp(current_start)}; "
                              'ending the catchup rather than asking again.')
            return None
        return next_start

    def _clear_pending_catchup(self, data_binding):
        ''' Clear one outstanding 'catchup' when its last response has no more records. '''
        self.catchup_continuation.pop(data_binding, None)
        self.catchup_start.pop(data_binding, None)
        self.catchup_end.pop(data_binding, None)
        self.catchup_awaiting.pop(data_binding, None)
        if data_binding not in self.pending_catchup:
            return
        remaining = self.pending_catchup[data_binding] - 1
        if remaining > 0:
            self.pending_catchup[data_binding] = remaining
            return

        del self.pending_catchup[data_binding]
        self.window_records.pop(data_binding, None)
        self.catchup_records.pop(data_binding, None)
        self._release_held_records(data_binding)
        if not self.pending_catchup:
            # Wake the driver thread rather than let it wait out the retry timeout.
            self.data_queue.put(CATCHUP_COMPLETE)

    def _reported_catchup_count(self):
        ''' The responder's record count for the main binding, when it reported one. '''
        if self.catchup_main_record_count is None:
            return ''
        return f"; the responder reported {self.catchup_main_record_count}"

    @staticmethod
    def _format_timestamp(timestamp):
        ''' Render a metadata timestamp, or 'none' when there is not one. '''
        if timestamp is None:
            return 'none'
        try:
            return weeutil.weeutil.timestamp_to_string(timestamp)
        except (TypeError, ValueError, OverflowError):
            # A malformed metadata message must still be logged and then rejected.
            return str(timestamp)

    def _on_subscribe(self, _userdata, mid):
        if mid == self.response_topic_mid:
            self.subscribed.set()

    @property
    def hardware_name(self):
        """ The name of the hardware driver. """
        return DRIVER_NAME

    @property
    def archive_interval(self):
        """ The archive interval. """
        return self.config.archive_interval

    def genStartupRecords(self, _lastgood_ts):  # (WeeWX API name) pylint: disable=invalid-name
        """ Yield the archive records missing from the local database. """
        record_count = 0
        record = {'dateTime': 0}
        for record in self.gen_replica_record(self.config.startup_max_tries,
                                              self.config.startup_wait_before_retry,
                                              stop_on_catchup_complete=True):
            record_count += 1
            # ToDo: Make configurable
            if record_count % 1000 == 0:
                self.logger.info(None, f"Received {record_count} 'catchup' records so far, "
                                 f"{weeutil.weeutil.timestamp_to_string(record['dateTime'])}")
            yield record

        # ToDo: decided what to do when record_count is 0
        self.logger.info(None, f"Startup catchup finished: received {record_count} 'catchup' records, "
                         f"{weeutil.weeutil.timestamp_to_string(record['dateTime'])}"
                         f"{self._reported_catchup_count()}")

    def genArchiveRecords(self, _lastgood_ts):  # (WeeWX API name) pylint: disable=invalid-name
        """ Yield the archive records generated since the last good record. """
        yield from self.gen_replica_record(self.config.archive_max_tries,
                                           self.config.archive_wait_before_retry)

    def gen_replica_record(self, max_tries, wait_before_retry, *, stop_on_catchup_complete=False):
        ''' Generator to return the records that are in the queue.

        A 'catchup' in progress ends when the responder reports its final metadata, instead of
        waiting out the retries. Only the startup wait sets stop_on_catchup_complete; the live
        archive records have no metadata to end them. '''
        while True:
            entry = self._wait_for_replica_entry(max_tries, wait_before_retry,
                                                 stop_on_catchup_complete)
            if entry is None:
                return
            yield entry[1]

    def _wait_budget(self, max_tries, wait_before_retry, stop_on_catchup_complete):
        ''' How long to wait for records before ending a replica wait.

        A pending catchup with retries enabled waits at least one retry period, so a stalled
        window is asked for again instead of timing out before the retry can be sent.
        '''
        wait_budget = max_tries * wait_before_retry
        retry_after = self.config.catchup_retry_after or 0
        if stop_on_catchup_complete and self.pending_catchup and retry_after > 0:
            return max(wait_budget, retry_after + wait_before_retry)
        return wait_budget

    def _wait_for_replica_entry(self, max_tries, wait_before_retry, stop_on_catchup_complete):
        ''' Wait for the next archive record; None when this wait is over.

        The retry budget restarts with every record, so a slow response is not cut short by
        waits that happened before it produced anything. '''
        deadline = time.monotonic() + self._wait_budget(max_tries, wait_before_retry,
                                                        stop_on_catchup_complete)
        tries = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            tries += 1
            entry = self._next_replica_entry(min(wait_before_retry, remaining))
            if self._is_replica_record(entry):
                return entry
            if entry is CATCHUP_COMPLETE and stop_on_catchup_complete:
                self.logger.debug(None, 'The catchup response is complete.')
                return None
            self.logger.debug(None, f"No replica record available after a wait of {wait_before_retry} seconds, "
                              f"try {tries}.")
        self._log_catchup_timeout(stop_on_catchup_complete)
        return None

    @staticmethod
    def _is_replica_record(entry):
        ''' Whether the entry is an archive record, not a sentinel or a timed out wait. '''
        return entry is not None and entry is not CATCHUP_COMPLETE

    def _next_replica_entry(self, wait_before_retry):
        ''' Return the next main record, or None when no response arrives in time.

        Secondary records and metadata are processed here too, so a stream of them is not
        mistaken for an idle responder. '''
        while True:
            # Route everything that has arrived before deciding what to do next, so a window
            # is never continued past records that are still waiting to be queued.
            self._process_messages()
            try:
                return self.data_queue.get_nowait()
            except queue.Empty:
                pass

            # Only ask for the next window once the queued records have been consumed; that
            # is what makes the responder's window follow this replica's progress.
            self._continue_catchup()
            # A window that was asked for and never answered is asked for again, so one lost
            # request or response cannot leave a binding pending for ever.
            self._retry_stalled_catchups()

            try:
                msg = self.message_queue.get(True, wait_before_retry)
            except queue.Empty:
                return None
            # Process the message that woke the wait; the loop top then drains the rest.
            self._process_message(msg)

    def _continue_catchup(self):
        ''' Request the next window of every catchup the responder has more records for. '''
        for data_binding, start in list(self.catchup_continuation.items()):
            del self.catchup_continuation[data_binding]
            data_binding_details = self.data_bindings.get(data_binding)
            if not data_binding_details:
                continue
            self.logger.info(None, f"Requesting the next 'catchup' window for {data_binding} "
                             f"from {self._format_timestamp(start)}.")
            self.request_records(data_binding,
                                 self.config.publish_qos,
                                 data_binding_details['request_topic'],
                                 start,
                                 continuing=True,
                                 end_timestamp=self.catchup_end.get(data_binding))

    def _retry_stalled_catchups(self):
        ''' Ask again for a window whose response never arrived, or stopped part way. '''
        retry_after = self.config.catchup_retry_after or 0
        if retry_after <= 0:
            return
        now = time.monotonic()
        for data_binding, last_activity in list(self.catchup_awaiting.items()):
            # A continuation is queued for the next window and is published as soon as the
            # records already received have been consumed; asking now would duplicate it.
            if data_binding in self.catchup_continuation:
                continue
            if now - last_activity < retry_after:
                continue
            self._request_window_again(data_binding, retry_after)

    def _request_window_again(self, data_binding, retry_after):
        ''' Publish a new request for a window that stopped arriving, from where it stopped. '''
        data_binding_details = self.data_bindings.get(data_binding)
        window_start = self.catchup_start.get(data_binding)
        if data_binding_details is None or window_start is None:
            del self.catchup_awaiting[data_binding]
            return
        # A window that stored some of its records resumes after the last one, so asking
        # again never writes a record twice.
        latest = self.latest_record.get(data_binding)
        start = latest + 1 if latest is not None and latest >= window_start else window_start
        self.logger.info(None, f"No response for {data_binding} within {retry_after:g} seconds; "
                         f"requesting its 'catchup' window from {self._format_timestamp(start)} again.")
        self.request_records(data_binding,
                             self.config.publish_qos,
                             data_binding_details['request_topic'],
                             start,
                             continuing=True,
                             end_timestamp=self.catchup_end.get(data_binding),
                             retry=True)

    def _log_catchup_timeout(self, stop_on_catchup_complete):
        ''' Note a 'catchup' that ended on the retry timeout rather than its metadata. '''
        if not stop_on_catchup_complete:
            return
        # A responder that sent metadata spoke the protocol, so the timeout is a lost or
        # incomplete response rather than an old build.
        reason = ('some responses did not complete' if self.metadata_seen
                  else 'the responder may be an older release')
        details = ', '.join(f'{name} after {self.catchup_records.get(name, 0)} records'
                            for name in sorted(self.pending_catchup))
        self.logger.info(None, f'The catchup response ended without the final metadata from '
                         f'{details}; {reason}.')
        self.catchup_failures.update(self.pending_catchup)
        self._abandon_catchup()

    def _abandon_catchup(self):
        ''' Forget every unfinished catchup once the retry wait has given up.

        Held live records are released so a stalled or old responder does not keep them in
        memory for ever. The sentinel is not queued: the wait that would read it has ended. '''
        for data_binding in list(self.pending_catchup):
            self._release_held_records(data_binding)
        self.pending_catchup.clear()
        self.catchup_continuation.clear()
        self.catchup_start.clear()
        self.catchup_end.clear()
        self.catchup_awaiting.clear()

    def genLoopPackets(self):  # (WeeWX API name) pylint: disable=invalid-name
        """ Yield the loop packets requested by WeeWX. """
        while True:
            self._process_messages()

            sleep_time = self.the_time + self.config.loop_interval - time.time()
            if sleep_time > 0:
                time.sleep(sleep_time)

            self.the_time += self.config.loop_interval
            yield {'dateTime': int(self.the_time + 0.5),
                   'usUnits': weewx.US}

    def closePort(self):  # (WeeWX API name) pylint: disable=invalid-name
        """Run when an engine shutdown is requested."""
        self.logger.info(None, "Shutting down.")
        self.logger.info(None, "Shutting down the loop.")
        if not self.mqtt_client.wait_for_pending_writes(SHUTDOWN_WRITE_TIMEOUT):
            self.logger.error(None, "Not every queued message was written before disconnecting.")
        self.mqtt_client.disconnect()
        self.mqtt_client.loop_stop()
        # No callback can enqueue now; process what arrived while shutting down.
        self._process_messages()
        # An unfinished catchup drops its held live records. Writing them would move the newest
        # stored record past the backfill, hiding the gap from the next startup.
        self.held_records.clear()
        for _, data_binding in self.data_bindings.items():
            if data_binding['dbmanager']:
                data_binding['dbmanager'].close()
        self.logger.info(None, "Shutting down the logger thread.")
        self.logger.shutdown(self.config.wait_for_thread_shutdown)
        # Logged directly: queued entries are never written once the logger thread has stopped.
        log_direct(self.__class__.__name__, 'INFO', "MQTTRequester is shut down.")

    def _catchup_options(self, end_timestamp=None):
        ''' The per-request 'catchup' options, as MQTT UserProperty name/value pairs.

        'end_timestamp' addresses the request to a range; without it the configured value, if
        any, applies. '''
        end_timestamp = self.config.end_timestamp if end_timestamp is None else end_timestamp
        options = []
        if end_timestamp:
            options.append(('end_timestamp', str(end_timestamp)))
        if self.config.limit:
            options.append(('limit', str(self.config.limit)))
        if self.config.chunk:
            options.append(('chunk', str(self.config.chunk)))
        if self.config.metadata_timestamps:
            options.append(('timestamps', 'true'))
        return options

    def request_records(self, data_binding_name, qos, topic, last_ts,  # pylint: disable=too-many-arguments
                        *, continuing=False, end_timestamp=None, retry=False):
        ''' Request the missing data, or the next window of a continued 'catchup'. '''
        properties = paho.mqtt.client.Properties(paho.mqtt.client.PacketTypes.PUBLISH)
        properties.ResponseTopic = self.response_topic
        properties.UserProperty = [
            ('data_binding', data_binding_name),
            (METADATA_REQUEST_PROPERTY, 'true'),
        ]
        # The first request of a catchup counts the range; each continuation starts at the
        # last record and would count the remainder again. A retry before the first total
        # arrives still needs to ask for it.
        if self.request_total and (not continuing or
                                   data_binding_name not in self.catchup_totals):
            properties.UserProperty.append((TOTAL_REQUEST_PROPERTY, 'true'))
        properties.UserProperty.extend(self._catchup_options(end_timestamp))

        self.logger.info(None, f"Request 'catchup' on topic {topic}, properties {properties}, payload/timestamp: {last_ts}.")

        # Record the request before publishing it, so its metadata cannot arrive first.
        # A continuation is the same 'catchup', so it must not add a second pending entry.
        if not continuing:
            self.pending_catchup[data_binding_name] = self.pending_catchup.get(data_binding_name, 0) + 1
            self.window_records[data_binding_name] = 0
            self.catchup_records[data_binding_name] = 0
        # A retry is the same window: its start must keep measuring the window's progress, not
        # the retry's, or a late response to the first request would look like no progress.
        if not retry:
            self.catchup_start[data_binding_name] = last_ts
        self.catchup_end[data_binding_name] = \
            self.config.end_timestamp if end_timestamp is None else end_timestamp
        self.catchup_awaiting[data_binding_name] = time.monotonic()

        mqtt_message_info = self.mqtt_client.publish(topic,
                                                     last_ts,
                                                     qos,
                                                     False,
                                                     properties=properties)
        if mqtt_message_info.rc > 0:
            # Waiting out the retry budget would look like a silent responder.
            self.logger.error(None, f"Error {int(mqtt_message_info.rc)}, "
                              f"{paho.mqtt.client.error_string(mqtt_message_info.rc)} "
                              f"requesting a 'catchup' on topic {topic}.")

CONFIG_SPEC_TEXT = """ \
[MQTTReplicate]
    # The driver to use.
    driver = user.mqttreplicate

    # Configuration data for the requester (the WeeWX driver).
    [[Requester]]
        # The time between generating loop packets.
        # Default is 2.5.
        loop_interval = 2.5

        # The WeeWX archive interval.
        # Default is 300.
        archive_interval = 300

        # When performing catch up, the maximum number of times to see if the necessary data is available.
        # Default is 2.
        startup_max_tries = 2

        # When performing catch up, the amount of time to wait for the necessary data.
        # Default is 10.
        startup_wait_before_retry = 10

        # When generating archive records, the maximum number of times to see if the necessary data is available.
        # Default is 2.
        archive_max_tries = 2

        # When generating archive records, the amount of time to wait for the necessary data.
        # Default is 10.
        archive_wait_before_retry = 10

        # When a 'catchup' window does not arrive within this many seconds, ask for it again,
        # from the last record received.
        # A value of 0 disables the retry.
        # Default is 60.
        catchup_retry_after = 60

        # The maximum number of records to request in one catchup response.
        # The responder may send fewer, if its max_limit is lower.
        # The next response is requested from the last record received, once the
        # previous one has been consumed.
        # A value of 0 requests every missing record in a single response.
        # Default is 0.
        limit = 0

        # The timestamp (epoch seconds) of the last record to request.
        # Bounds the range, not the response: 'limit' still applies to each response.
        # Mainly useful when running the requester standalone.
        # Default is unset.
        end_timestamp =

        # Ask the responder for a progress message every N records.
        # Values below the responder's batch_size are raised to it.
        # A value of 0 asks for only the final message.
        # Default is 0.
        chunk = 0

        # Ask the responder for the timestamp of every record in its progress messages.
        # Default is false.
        metadata_timestamps = false

        # The MQTT QOS when subscribing to a topic.
        # Default is 1.
        subscribe_qos = 1

        # The MQTT QOS when publishing to a topic.
        # Default is 1.
        publish_qos = 1

        # The topic that the replication data is published to.
        # Default is replicate/archive.
        archive_topic = replicate/archive

        # The prefix for the response topic.
        # Default is replicate/response.
        response_topic = replicate/response

        # The prefix for the request topic.
        # Default is replicate/request.
        request_topic = replicate/request

        # The MQTT server.
        # Default is localhost.
        host = localhost

        # The port to connect to.
        # Default is 1883.
        port = 1883

        # Maximum period in seconds allowed between communications with the broker.
        # Default is 60.
        keepalive = 60

        # The username for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # Default is unset.
        username =

        # The password for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # Default is unset.
        password =

        # Send the username without a password.
        # Requires a non-empty username and an unset or empty password.
        # Default is false.
        send_username_without_password = false

        # Controls the MQTT logging.
        # Default is false.
        log_mqtt = false

        # The time in seconds to wait for a thread to shut down.
        # Default is 20.
        wait_for_thread_shutdown = 20

        # The TLS options that are passed to the tls_set method of the MQTT client.
        [[[tls]]]
            # Whether TLS is enabled.
            # The default is true when this section is present; the install template sets it to false.
            enable = false

            # Path to the Certificate Authority certificate files that are trusted by this client.
            ca_certs =

            # The PEM encoded client certificate and private key.
            # Default is None.
            certfile = None

            # The certificate requirements that the client imposes on the broker.
            # Valid values: none, optional, required
            # Default is required.
            certs_required = required

            # The encryption ciphers that are allowable for this connection; None uses the defaults.
            # Default is None.
            ciphers = None

            # The private key.
            # Default is None.
            keyfile = None

            # The version of the SSL/TLS protocol to be used.
            # Valid values: sslv2, sslv23, sslv3, tls, tlsv1, tlsv11, tlsv12
            # Default is tlsv12.
            tls_version = tlsv12

        # Each replicating instance names a remote responder and the bindings to replicate.
        [[[REPLACE_ME]]]
            [[[[REPLACE_ME]]]]
                # The binding type.
                # Valid values: main, secondary
                # Default is secondary.
                type = secondary

                # The local data binding that stores the replicated records.
                secondary_data_binding = REPLACE_ME

                # Whether to create the local database when it does not exist.
                # Default is true.
                initialize = true

                # A comma separated list of responder fields that are not replicated.
                # This is a short hand notation for having to configure each field and
                # setting ignore = true in its section.
                ignore_fields =

                # A comma separated list of responder fields that are replicated.
                # This is a short hand notation for having to configure each field and
                # setting ignore = false in its section. When set, only the listed fields,
                # plus dateTime and usUnits, are replicated.
                replicate_fields =

                # The fields to replicate.
                [[[[[fields]]]]]
                    [[[[[[REPLACE_ME]]]]]]
                        # The local WeeWX name of the field.
                        # Default is the field name, the config section name.
                        name =

                        # Controls if the field is replicated.
                        # Valid values: true or false
                        # Default is false.
                        ignore = false

    # Configuration data for the responder (the WeeWX service).
    [[Responder]]
        # Whether the responder is enabled.
        # Default is false.
        enable = false

        # When retrieving secondary data, the largest difference in time that is accepted.
        # Default is 60.
        delta = 60

        # The maximum number of records sent in one response, whatever the requester asks for.
        # A value of 0 means no limit.
        # Default is 0.
        max_limit = 0

        # The number of catchup records in a batch.
        # Default is 200.
        batch_size = 200

        # Seconds to sleep between catchup batches.
        # Default is 0.1.
        batch_sleep = 0.1

        # The number of records handed to paho before waiting for acknowledgements.
        # A value of 0 means no limit.
        # Default is 50.
        inflight_limit = 50

        # Seconds to wait for in-flight publishes at shutdown.
        # Default is 2.
        wait_for_inflight = 2

        # How often the published catchup record count is logged.
        # Default is 1000.
        log_msg_count = 1000

        # The MQTT QOS when subscribing to a topic.
        # Default is 1.
        subscribe_qos = 1

        # The MQTT QOS when publishing to a topic.
        # Default is 1.
        publish_qos = 1

        # The topic that the replication data is published to.
        # Default is replicate/archive.
        archive_topic = replicate/archive

        # The MQTT server.
        # Default is localhost.
        host = localhost

        # The port to connect to.
        # Default is 1883.
        port = 1883

        # Maximum period in seconds allowed between communications with the broker.
        # Default is 60.
        keepalive = 60

        # The username for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # Default is unset.
        username =

        # The password for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # Default is unset.
        password =

        # Send the username without a password.
        # Requires a non-empty username and an unset or empty password.
        # Default is false.
        send_username_without_password = false

        # Controls the MQTT logging.
        # Default is false.
        log_mqtt = false

        # The prefix for the request topic.
        # The final topic is {request_topic}/{instance name}.
        # Default is replicate/request, so replicate/request/{instance name}.
        request_topic = replicate/request

        # The time in seconds to wait for a thread to shut down.
        # Default is 20.
        wait_for_thread_shutdown = 20

        # The TLS options that are passed to the tls_set method of the MQTT client.
        [[[tls]]]
            # Whether TLS is enabled.
            # The default is true when this section is present; the install template sets it to false.
            enable = false

            # Path to the Certificate Authority certificate files that are trusted by this client.
            ca_certs =

            # The PEM encoded client certificate and private key.
            # Default is None.
            certfile = None

            # The certificate requirements that the client imposes on the broker.
            # Valid values: none, optional, required
            # Default is required.
            certs_required = required

            # The encryption ciphers that are allowable for this connection; None uses the defaults.
            # Default is None.
            ciphers = None

            # The private key.
            # Default is None.
            keyfile = None

            # The version of the SSL/TLS protocol to be used.
            # Valid values: sslv2, sslv23, sslv3, tls, tlsv1, tlsv11, tlsv12
            # Default is tlsv12.
            tls_version = tlsv12

        # Each responder instance serves one set of bindings.
        [[[REPLACE_ME]]]
            [[[[REPLACE_ME]]]]
                # The binding type.
                # Valid values: main, secondary
                # Default is secondary.
                type = secondary

                # The largest accepted difference in time for this binding.
                # Default is the responder's delta.
                delta = 60
"""


class MQTTReplicateConfiguration(weewx_common.ConfigValidator):  # pylint: disable=too-few-public-methods
    """ Manage the MQTTReplicate configuration. """

    root_section = 'MQTTReplicate'
    binding_types = ('main', 'secondary')
    deprecated_options = {
        'Requester': {
            'enable': {
                'deprecated_severity': 'WARN',
                'deprecated_msg': "'enable' is not used by the requester; the driver is enabled by the station type.",
            },
        },
        'Responder': {
            'max_responder_threads': {
                'deprecated_severity': 'WARN',
                'deprecated_msg': "'max_responder_threads' is deprecated and will be removed.",
            },
        },
    }

    def __init__(self):
        self.config_spec = configobj.ConfigObj(CONFIG_SPEC_TEXT.splitlines())
        self._error_msgs = []
        self._data_bindings = None

    def validate_semantics(self, config, *, config_dict=None, top_level=False, error_msgs):
        """ Check the invariants that the key tree cannot express. """
        self._error_msgs = error_msgs
        # A --top-level fragment is validated on its own; it has no [DataBindings] to resolve
        # against, and the full file it was cut from is unknown. None skips resolution.
        self._data_bindings = None if top_level or config_dict is None else config_dict.get('DataBindings', {})

        requester = config.get('Requester')
        responder = config.get('Responder')
        requester_present = isinstance(requester, configobj.Section)
        responder_present = isinstance(responder, configobj.Section)
        responder_enabled = responder_present and to_bool(responder.get('enable', True))

        if requester_present:
            self._validate_instances('Requester', requester)
            self._validate_credentials('Requester', requester)
        else:
            self._error_msgs.append("The [[Requester]] section is required.")

        if responder_present:
            self._validate_credentials('Responder', responder)
        else:
            self._error_msgs.append("The [[Responder]] section is required.")

        if responder_enabled:
            self._validate_instances('Responder', responder, exact_instances=1)

        if responder_enabled and requester_present and self._data_bindings is not None:
            self._validate_cross_side(requester, responder, config_dict)

    def _validate_credentials(self, side, section):
        """ Report a lone username or password; the client applies them as a pair. """
        try:
            username_only = _username_only_authentication(section, side)
        except ValueError as exception:
            self._error_msgs.append(str(exception))
            return
        if username_only:
            return
        username = section.get('username') or None
        password = section.get('password') or None
        if (username is None) != (password is None):
            self._error_msgs.append(f"The [[{side}]] section must set both 'username' and 'password', or neither.")

    def _validate_instances(self, side, section, exact_instances=None):
        """ Validate a side's instances and bindings; exact_instances is None when unbounded. """
        instance_names = _instance_names(section)
        if exact_instances is not None and len(instance_names) != exact_instances:
            self._error_msgs.append(f"The [[{side}]] section must have exactly one instance; found {len(instance_names)}.")
        elif exact_instances is None and not instance_names:
            self._error_msgs.append(f"The [[{side}]] section must have at least one instance.")

        mains = 0
        for instance_name in instance_names:
            mains += self._validate_bindings(side, instance_name, section[instance_name])
        # Do not pile a missing 'main' on top of a side that has no bindings yet.
        if any(section[instance_name].sections for instance_name in instance_names):
            self._check_main_count(side, mains)

    def _validate_bindings(self, side, instance_name, instance):
        """ Validate one instance's bindings; return the number of 'main' bindings. """
        if not instance.sections:
            self._error_msgs.append(f"The [[{side}]] instance '{instance_name}' must have at least one binding.")
            return 0

        return sum(self._validate_binding(side, instance_name, binding_name, instance[binding_name])
                   for binding_name in instance.sections)

    def _validate_binding(self, side, instance_name, binding_name, binding):
        """ Validate one binding; return 1 when it is the 'main' binding. """
        binding_type = binding.get('type', 'secondary')
        if binding_type not in self.binding_types:
            self._error_msgs.append(f"The [[{side}]] binding '{instance_name}/{binding_name}' has an invalid "
                                    f"'type' '{binding_type}'; valid values are 'main' and 'secondary'.")

        target = binding.get('secondary_data_binding') if side == 'Requester' else binding_name
        if side == 'Requester' and not target:
            self._error_msgs.append(f"A value is required for MQTTReplicate-{side}-{instance_name}-"
                                    f"{binding_name}-secondary_data_binding.")
        else:
            self._check_data_binding(target)
        if side == 'Requester':
            try:
                parse_field_map(binding, f'MQTTReplicate-{side}-{instance_name}-{binding_name}')
            except ValueError as exception:
                self._error_msgs.append(str(exception))
        return 1 if binding_type == 'main' else 0

    def _check_main_count(self, side, mains):
        if mains != 1:
            self._error_msgs.append(f"The [[{side}]] section must have exactly one 'main' data binding; found {mains}.")

    def _check_data_binding(self, binding_name):
        """ Report a name that is not a local [DataBindings] binding, once. """
        if self._data_bindings is None:
            return
        msg = f"The binding '{binding_name}' is not in [DataBindings]."
        if binding_name not in self._data_bindings and msg not in self._error_msgs:
            self._error_msgs.append(msg)

    def _validate_cross_side(self, requester, responder, config_dict):
        """ Check the shared instances, but only when the local requester is the station driver. """
        if not self._requester_is_active(config_dict):
            return

        responder_names = _instance_names(responder)
        for instance_name in _instance_names(requester):
            if instance_name not in responder_names:
                continue
            missing = [name for name in requester[instance_name].sections
                       if name not in responder[instance_name].sections]
            if missing:
                self._error_msgs.append(f"The [[Requester]] instance '{instance_name}' has bindings the "
                                        f"[[Responder]] instance does not: {', '.join(missing)}.")

        requester_topic = requester.get('request_topic', REQUEST_TOPIC)
        responder_topic = responder.get('request_topic', REQUEST_TOPIC)
        if requester_topic != responder_topic:
            self._error_msgs.append(f"The [[Requester]] request_topic '{requester_topic}' and the "
                                    f"[[Responder]] request_topic '{responder_topic}' differ; "
                                    "both sides must use the same prefix.")

    @staticmethod
    def _requester_is_active(config_dict):
        """ Whether [Station] station_type resolves to the MQTTReplicate driver. """
        station_type = config_dict.get('Station', {}).get('station_type')
        if not station_type:
            return False
        return config_dict.get(station_type, {}).get('driver') == 'user.mqttreplicate'


def _default_config():
    """ A fresh example configuration, generated from the spec. """
    config_spec = configobj.ConfigObj(CONFIG_SPEC_TEXT.splitlines())
    config_spec.initial_comment = [
        '#',
        '# This is an example configuration for MQTTReplicate',
        f'# It was created on {datetime.date.today()} at {datetime.datetime.now().strftime("%H:%M:%S")} with MQTTReplicate version {VERSION}',
        '#',
        '',
        '# For additional information see, https://weewx-mqtt.github.io/replicate/common-options',
    ]
    return config_spec


class Configurator(weewx_common.Configurator):
    """ Configure MQTTReplicate. """

    description = '''
Run MQTTReplicate in configure mode.
Configure mode provides utilities that make MQTTReplicate easier to configure.
See https://weewx-mqtt.github.io/replicate/configurator-mode/ for more information.
'''

    @classmethod
    def add_parsers(cls, parser, subcommand='configure'):  # pylint: disable=arguments-differ
        command_parser = parser.add_parser(subcommand,
                                           description=cls.description,
                                           formatter_class=argparse.RawDescriptionHelpFormatter)
        command_parser.add_argument('--create-example', help="Create an example MQTTReplicate configuration.")
        cls.add_common_options(command_parser, conf_option='--conf', conf_required=False, enable_option=True)
        return command_parser

    def __init__(self, parser, options, **kwargs):
        if self._needs_config(options) and not getattr(options, 'conf', None):
            parser.error("'--conf' is required for this action.")
        configuration = MQTTReplicateConfiguration()
        kwargs['section'] = MQTTReplicateConfiguration.root_section
        kwargs['config_spec'] = configuration.config_spec
        kwargs['default_config'] = _default_config()
        kwargs['validate_section'] = self._validate_section
        super().__init__(parser, options, **kwargs)

    @staticmethod
    def _needs_config(options):
        """ The actions that edit or validate the stanza need the input file. """
        return not (getattr(options, 'create_example', None) or getattr(options, 'print_configspec', None))

    def _validate_section(self, section, config, *, error_msgs, warn_msgs):
        """ Validate the MQTTReplicate section structure and its semantics. """
        configuration = MQTTReplicateConfiguration()
        configuration.validate(section,
                               "",
                               config,
                               section_configspec=configuration.config_spec[MQTTReplicateConfiguration.root_section],
                               section_deprecated_options=MQTTReplicateConfiguration.deprecated_options,
                               error_msgs=error_msgs,
                               warn_msgs=warn_msgs)
        configuration.validate_semantics(
            config,
            config_dict=self.config_dict,
            top_level=bool(getattr(self.options, 'top_level', False)),
            error_msgs=error_msgs)

    def _update_config(self) -> int:
        """ Write --enable to [[Responder]] rather than the stanza, then write the file. """
        self._update()

        if self.enable is not None:
            stanza = self.config_dict[self.section]
            if 'Responder' not in stanza:
                stanza['Responder'] = {}
            stanza['Responder']['enable'] = self.enable

        if os.path.exists(self.config_output_path) and not self.no_backup:
            _ = move_with_timestamp(self.config_output_path)

        self.config_dict.filename = self.config_output_path
        self.config_dict.write()
        return 0


def add_request_parser(parser):
    ''' Add the requester parser. '''
    description = '''
'''
    subparser = parser.add_parser('request',
                                  description=description,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    subparser.add_argument("--conf",
                           required=True,
                           help="The WeeWX configuration file. Typically weewx.conf.")
    subparser.add_argument('--timestamp',
                           type=int,
                           help='The timestamp to replicate from.')

    return subparser


def add_respond_parser(parser):
    ''' Add the responder parser. '''
    description = '''
'''
    subparser = parser.add_parser('respond',
                                  description=description,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    subparser.add_argument("--conf",
                           required=True,
                           help="The WeeWX configuration file. Typically weewx.conf.")

    return subparser


def build_parser():
    """ The command line parser. """
    arg_parser = argparse.ArgumentParser()
    arg_parser.add_argument('--version',
                            action='version',
                            version=f"mqttreplicate version is {VERSION}")

    subparsers = arg_parser.add_subparsers(dest='command')
    Configurator.add_parsers(subparsers)
    add_request_parser(subparsers)
    add_respond_parser(subparsers)
    return arg_parser


def _read_config(options):
    """ Read the WeeWX configuration and reduce the engine to its service list. """
    _config_path, config_dict = weecfg.read_config(options.conf)
    weewx.debug = 1
    weeutil.logger.setup('weewx', config_dict)

    del config_dict['Engine']
    config_dict['Engine'] = {}
    config_dict['Engine']['Services'] = {}
    return config_dict


def _run_request(config_dict):
    """ Run the requester once through its loop packets. """
    config_dict['MQTTReplicate']['Requester']['command_line'] = True
    engine = weewx.engine.DummyEngine(config_dict)
    mqtt_requester = MQTTRequester(config_dict, engine)
    try:
        for _packet in mqtt_requester.genLoopPackets():
            pass
    except (KeyboardInterrupt, Exception):  # pylint: disable=broad-exception-caught
        mqtt_requester.closePort()
    print('done')


def _run_respond(config_dict):
    """ Run the responder until interrupted. """
    del config_dict['MQTTReplicate']['Responder']['enable']
    engine = weewx.engine.DummyEngine(config_dict)
    mqtt_responder = MQTTResponder(engine, config_dict)
    try:
        while True:
            time.sleep(2)
    except KeyboardInterrupt:
        mqtt_responder.shutDown()


def run(options, out=None, err=None):
    """ Run the selected command, returning the exit code. """
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if options.command == 'configure':
        return Configurator(build_parser(), options).run(out=out, err=err)
    if options.command not in ('request', 'respond'):
        # No command still gets the usage text, without loading the configuration.
        build_parser().print_help()
        return 0

    config_dict = _read_config(options)
    if options.command == 'request':
        _run_request(config_dict)
    else:
        _run_respond(config_dict)
    print("done")
    return 0


def main(argv=None):
    """ The command line entry point. """
    return run(build_parser().parse_args(argv))


if __name__ == '__main__':  # pragma: no cover
    sys.exit(main())
