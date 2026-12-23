#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=wrong-import-order
# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import json
import unittest
import mock

import contextlib
import queue

from collections import namedtuple
import random
import threading
import time

import paho.mqtt.client as paho_mqtt

import helpers

import user.mqttreplicate
from user.tests.unit.replicate_helpers import create_requester_config, patched_requester

def process(SUT, data_binding, record, message_type=None, topic=None):
    """ Deliver a response and process it as the driver thread would. """
    SUT._on_message(None, create_message(data_binding, record, message_type, topic))
    SUT._process_messages()


def create_message(data_binding, record, message_type=None, topic=None):
    """ Build an MQTT message carrying a replication response. """
    user_property = [('data_binding', data_binding)]
    if message_type:
        user_property.append(('message_type', message_type))
    properties_dict = {
        'UserProperty': user_property,
    }
    properties = namedtuple('properties', properties_dict.keys())(**properties_dict)

    msg_dict = {
        'topic': helpers.random_string() if topic is None else topic,
        'properties': properties,
        'qos': random.randint(1, 10),
        'retain': helpers.random_string(),
        'payload': json.dumps(record).encode('utf-8'),
    }
    return namedtuple('msg', msg_dict.keys())(**msg_dict)


@contextlib.contextmanager
def requester_with_fields(topic_overrides=None, sqlkeys=()):
    """ Build a requester whose secondary binding has the given field rules. """
    mock_engine = mock.Mock()
    config, instance_name, primary_name = create_requester_config(
        topic_overrides=topic_overrides or {})
    key = f'{instance_name}/{primary_name}'

    with patched_requester() as mocks:
        db_manager = mock.Mock()
        db_manager.sqlkeys = list(sqlkeys)
        mocks.manager.open_manager.return_value = db_manager
        SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
        SUT.data_bindings[key]['type'] = 'secondary'
        yield SUT, key, db_manager, mocks


def assert_requester_rejects(test_case, topic_overrides, message):
    """ The requester must refuse a binding whose field rules it cannot honor. """
    config, _, _ = create_requester_config(topic_overrides=topic_overrides)

    with patched_requester():
        with test_case.assertRaises(ValueError) as error:
            user.mqttreplicate.MQTTRequester(config, mock.Mock())

    test_case.assertIn(message, str(error.exception))


class TestMQTTRequesterFieldMapping(unittest.TestCase):
    """ The requester replicates a binding's chosen fields under their chosen local names. """

    RECORD = {'dateTime': 1000, 'usUnits': 1, 'outTemp': 50.0, 'rain': 0.2, 'barometer': 29.9}

    def test_replicate_fields_keeps_only_the_listed_fields(self):
        with requester_with_fields({'replicate_fields': ['outTemp', 'rain']}) as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outTemp': 50.0, 'rain': 0.2})

    def test_ignore_fields_drops_the_listed_fields(self):
        with requester_with_fields({'ignore_fields': ['barometer']}) as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outTemp': 50.0, 'rain': 0.2})

    def test_ignore_fields_wins_over_replicate_fields(self):
        with requester_with_fields({'replicate_fields': ['outTemp', 'rain'],
                                    'ignore_fields': ['rain']}) as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outTemp': 50.0})

    def test_a_binding_without_field_rules_stores_the_record_unchanged(self):
        with requester_with_fields() as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(self.RECORD)

    def test_a_field_section_renames_a_field(self):
        overrides = {'fields': {'outTemp': {'name': 'outside_temperature'}}}
        with requester_with_fields(overrides, sqlkeys=['dateTime', 'usUnits', 'outside_temperature']) \
                as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outside_temperature': 50.0, 'rain': 0.2, 'barometer': 29.9})

    def test_a_field_section_keeps_a_field_the_whitelist_omits(self):
        overrides = {'replicate_fields': ['rain'],
                     'fields': {'outTemp': {'name': 'outside_temperature'}}}
        with requester_with_fields(overrides, sqlkeys=['dateTime', 'usUnits', 'outside_temperature']) \
                as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outside_temperature': 50.0, 'rain': 0.2})

    def test_a_field_section_keeps_a_field_ignore_fields_drops(self):
        overrides = {'ignore_fields': ['outTemp'],
                     'fields': {'outTemp': {'name': 'outside_temperature'}}}
        with requester_with_fields(overrides, sqlkeys=['dateTime', 'usUnits', 'outside_temperature']) \
                as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outside_temperature': 50.0, 'rain': 0.2, 'barometer': 29.9})

    def test_a_field_section_can_ignore_a_listed_field(self):
        overrides = {'replicate_fields': ['outTemp', 'rain'],
                     'fields': {'rain': {'ignore': 'true'}}}
        with requester_with_fields(overrides) as (SUT, key, db_manager, _mocks):
            process(SUT, key, self.RECORD)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outTemp': 50.0})

    def test_field_mapping_applies_to_the_main_binding(self):
        config, instance_name, primary_name = create_requester_config(
            topic_overrides={'fields': {'outTemp': {'name': 'outside_temperature'}}})

        with patched_requester() as mocks:
            db_manager = mock.Mock()
            db_manager.sqlkeys = ['dateTime', 'usUnits', 'outside_temperature']
            mocks.manager.open_manager.return_value = db_manager
            SUT = user.mqttreplicate.MQTTRequester(config, mock.Mock())
            process(SUT, f'{instance_name}/{primary_name}', self.RECORD)

            self.assertEqual(SUT.data_queue.get_nowait(),
                             (1000, {'dateTime': 1000, 'usUnits': 1, 'outside_temperature': 50.0,
                                     'rain': 0.2, 'barometer': 29.9}))

    def test_a_released_held_record_is_mapped(self):
        overrides = {'fields': {'outTemp': {'name': 'outside_temperature'}}}
        with requester_with_fields(overrides, sqlkeys=['dateTime', 'usUnits', 'outside_temperature']) \
                as (SUT, key, db_manager, _mocks):
            SUT.latest_record[key] = 900
            SUT.held_records[key] = [self.RECORD]

            SUT._release_held_records(key)

        db_manager.addRecord.assert_called_once_with(
            {'dateTime': 1000, 'usUnits': 1, 'outside_temperature': 50.0, 'rain': 0.2, 'barometer': 29.9})

    def test_date_time_cannot_be_ignored(self):
        assert_requester_rejects(self, {'ignore_fields': ['dateTime']},
                                 "cannot ignore 'dateTime'")

    def test_a_required_field_cannot_have_a_field_section(self):
        assert_requester_rejects(self, {'fields': {'usUnits': {'name': 'units'}}},
                                 "cannot configure 'usUnits'")

    def test_a_field_cannot_be_renamed_to_a_required_field(self):
        assert_requester_rejects(self, {'fields': {'outTemp': {'name': 'usUnits'}}},
                                 "cannot rename 'outTemp' to 'usUnits'")

    def test_two_fields_cannot_map_to_the_same_local_name(self):
        assert_requester_rejects(
            self,
            {'fields': {'outTemp': {'name': 'temp'}, 'extraTemp1': {'name': 'temp'}}},
            "maps both 'outTemp' and 'extraTemp1' to 'temp'")

    def test_an_invalid_ignore_is_rejected(self):
        assert_requester_rejects(self, {'fields': {'outTemp': {'ignore': 'maybe'}}},
                                 "has an invalid 'ignore' for 'outTemp': maybe")

    def test_a_rename_to_a_missing_column_is_logged(self):
        overrides = {'fields': {'outTemp': {'name': 'outside_temperature'}}}
        with requester_with_fields(overrides, sqlkeys=['dateTime', 'usUnits', 'outTemp']) \
                as (_SUT, _key, _db_manager, mocks):
            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]

        self.assertTrue(any("renames 'outTemp' to 'outside_temperature'" in message
                            for message in messages), messages)
        self.assertTrue(any('not a column' in message for message in messages), messages)

    def test_a_rename_to_an_existing_column_is_not_logged(self):
        overrides = {'fields': {'outTemp': {'name': 'outside_temperature'}}}
        with requester_with_fields(overrides, sqlkeys=['dateTime', 'usUnits', 'outside_temperature']) \
                as (_SUT, _key, _db_manager, mocks):
            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]

        self.assertFalse(any('not a column' in message for message in messages), messages)

class TestMQTTRequester(unittest.TestCase):
    def test_init(self):
        mock_engine = mock.Mock()
        random_int = random.randint(1, 9999)
        config, instance_name, primary_name = create_requester_config()

        with patched_requester(random_int=random_int) as mocks:
            last_good_timestamp = helpers.random_string()
            manager_dict = helpers.random_string()
            mock_db_manager = mock.Mock()
            mocks.manager.get_manager_dict_from_config.return_value = manager_dict
            mocks.manager.open_manager.return_value = mock_db_manager
            mock_db_manager.lastGoodStamp.return_value = last_good_timestamp

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            client_id = f'MQTTReplicateRequest-{random_int}'
            self.assertEqual(SUT.config.wait_for_thread_shutdown, 20)
            mocks.mqtt_client.assert_called_once_with(SUT.logger, client_id, None)
            # The requester connects without authentication unless configured.
            self.assertIsNone(SUT.config.username)
            self.assertIsNone(SUT.config.password)
            SUT.mqtt_client.set_credentials.assert_called_once_with(None, None)
            self.assertIsNone(SUT.config.tls)
            SUT.mqtt_client.set_tls.assert_called_once_with(None)
            # paho's network loop owns the connection and the reconnect.
            SUT.mqtt_client.connect_async.assert_called_once_with('localhost', 1883, 60)
            SUT.mqtt_client.loop_start.assert_called_once_with()
            SUT.subscribed.wait.assert_called_once_with(user.mqttreplicate.CONNECT_TIMEOUT)
            SUT.mqtt_client.publish.assert_called_once()

            # The default response_topic is RESPONSE_TOPIC.
            self.assertEqual(SUT.response_topic, f'replicate/response/{client_id}')

            expected_results = {
                f"{instance_name}/{primary_name}": {
                    'request_topic': f"replicate/request/{instance_name}",
                    'type': 'main',
                    'manager_dict': manager_dict,
                    'last_good_timestamp': last_good_timestamp,
                    'dbmanager': mock_db_manager,
                }
            }
            self.assertDictEqual(SUT.data_bindings, expected_results)

    def test_init_aborts_when_subscriptions_time_out(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester() as mocks:
            user.mqttreplicate.threading.Event.return_value.wait.return_value = False
            with self.assertRaises(ValueError) as error:
                user.mqttreplicate.MQTTRequester(config, mock_engine)

            message = f"Subscriptions were not set within {user.mqttreplicate.CONNECT_TIMEOUT} seconds."
            self.assertEqual(str(error.exception), message)
            mocks.logger.return_value.error.assert_called_with(None, message)
            mocks.mqtt_client.return_value.publish.assert_not_called()

    def test_init_with_credentials(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config(
            requester_overrides={'username': 'mqtt-user', 'password': 'mqtt-secret'})

        with patched_requester() as mocks:
            mocks.manager.open_manager.return_value = mock.Mock()

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertEqual(SUT.config.username, 'mqtt-user')
            self.assertEqual(SUT.config.password, 'mqtt-secret')
            SUT.mqtt_client.set_credentials.assert_called_once_with(
                'mqtt-user', 'mqtt-secret')
            self.assertIn('mqtt-user', repr(mocks.logger.return_value.debug.call_args_list))

    def test_init_with_username_only_authentication(self):
        for password in (None, ''):
            with self.subTest(password=password):
                overrides = {'username': 'secret-username'}
                if password is not None:
                    overrides['password'] = password
                config, _, _ = create_requester_config(requester_overrides=overrides)

                with patched_requester() as mocks:
                    mocks.manager.open_manager.return_value = mock.Mock()
                    SUT = user.mqttreplicate.MQTTRequester(config, mock.Mock())

                    self.assertEqual(SUT.config.username, 'secret-username')
                    self.assertIsNone(SUT.config.password)
                    SUT.mqtt_client.set_credentials.assert_called_once_with('secret-username', None)
                    logged = repr(mocks.logger.return_value.debug.call_args_list +
                                  mocks.logger.return_value.info.call_args_list)
                    self.assertNotIn('secret-username', logged)
                    mocks.logger.return_value.info.assert_any_call(
                        None, 'MQTT authentication: username without a password (username hidden).')

    def test_password_without_username_is_passed_to_client(self):
        config, _, _ = create_requester_config(requester_overrides={'password': 'secret-password'})

        with patched_requester() as mocks:
            mocks.manager.open_manager.return_value = mock.Mock()
            SUT = user.mqttreplicate.MQTTRequester(config, mock.Mock())

            SUT.mqtt_client.set_credentials.assert_called_once_with(None, 'secret-password')

    def test_literal_none_remains_a_password(self):
        config, _, _ = create_requester_config(requester_overrides={'username': 'user', 'password': 'None'})

        with patched_requester() as mocks:
            mocks.manager.open_manager.return_value = mock.Mock()
            SUT = user.mqttreplicate.MQTTRequester(config, mock.Mock())

            SUT.mqtt_client.set_credentials.assert_called_once_with('user', 'None')

    def test_blank_credentials_are_unset(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config(
            requester_overrides={'username': '', 'password': ''})

        with patched_requester() as mocks:
            mocks.manager.open_manager.return_value = mock.Mock()

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertIsNone(SUT.config.username)
            self.assertIsNone(SUT.config.password)

    def test_init_with_tls(self):
        mock_engine = mock.Mock()
        tls = {'enable': 'true', 'ca_certs': '/path/ca_certs'}
        config, instance_name, primary_name = create_requester_config(
            requester_overrides={'tls': tls})

        with patched_requester() as mocks:
            mocks.manager.open_manager.return_value = mock.Mock()

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertDictEqual(dict(SUT.config.tls), tls)
            SUT.mqtt_client.set_tls.assert_called_once_with(SUT.config.tls)
            # 'tls' is reserved, so it is not treated as a replicating instance.
            self.assertEqual(list(SUT.data_bindings), [f'{instance_name}/{primary_name}'])

    def test_init_log_mqtt_string(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config(requester_overrides={'log_mqtt': 'False'})

        with patched_requester() as mocks:
            mocks.manager.open_manager.return_value = mock.Mock()

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertFalse(SUT.config.log_mqtt)

    def test_close_port(self):
        mock_engine = mock.Mock()
        config, instance_name, primary_name = create_requester_config(
            requester_overrides={'wait_for_thread_shutdown': 3})

        with patched_requester(log_direct=True) as mocks:
            mock_db_manager = mock.Mock()
            mocks.manager.open_manager.return_value = mock_db_manager

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            record = {'dateTime': random.randint(1, 9999)}
            # The record is a secondary binding's, so it is written rather than queued.
            SUT.data_bindings[f'{instance_name}/{primary_name}']['type'] = 'secondary'
            SUT._on_message(None, create_message(f'{instance_name}/{primary_name}', record))
            SUT.closePort()

            SUT.mqtt_client.disconnect.assert_called_once_with()
            SUT.mqtt_client.loop_stop.assert_called_once_with()
            # The loop is only stopped after paho has written what it had queued.
            SUT.mqtt_client.wait_for_pending_writes.assert_called_once_with(
                user.mqttreplicate.SHUTDOWN_WRITE_TIMEOUT)
            # Records that arrived before the loop stopped are written, then the manager closes.
            mock_db_manager.addRecord.assert_called_once_with(record)
            mock_db_manager.close.assert_called_once_with()
            mocks.logger.return_value.info.assert_any_call(None, "Shutting down.")
            mocks.logger.return_value.info.assert_any_call(None, "Shutting down the loop.")
            mocks.logger.return_value.info.assert_any_call(None, "Shutting down the logger thread.")
            mocks.logger.return_value.shutdown.assert_called_once_with(3)
            # The completion is logged directly, because the logger thread has stopped by then.
            mocks.log_direct.assert_called_once_with('MQTTRequester', 'INFO',
                                                     "MQTTRequester is shut down.")

    def test_gen_startup_records(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config(
            requester_overrides={'startup_max_tries': 2, 'startup_wait_before_retry': 0.01,
                                 'catchup_retry_after': 0})
        records = [{'dateTime': 1000}, {'dateTime': 1300}]

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.config.catchup_retry_after = 0
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            for record in records:
                SUT._on_message(None, create_message(instance_name, record))

            self.assertEqual(list(SUT.genStartupRecords(0)), records)

            messages = [call[0][1] for call in mocks.logger().info.call_args_list]
            self.assertTrue(any("Startup catchup finished: received 2 'catchup' records" in message
                                for message in messages))
            # The mock responder sent no metadata, so the retry timeout ended the wait.
            self.assertTrue(any('ended without the final metadata' in message
                                for message in messages))

    def test_gen_startup_records_logs_the_reported_count(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config(
            requester_overrides={'startup_max_tries': 1, 'startup_wait_before_retry': 0.01})

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.catchup_main_record_count = 7
            for data_binding in list(SUT.pending_catchup):
                SUT._clear_pending_catchup(data_binding)

            self.assertEqual(list(SUT.genStartupRecords(0)), [])

        messages = [call[0][1] for call in mocks.logger().info.call_args_list]
        self.assertTrue(any('the responder reported 7' in message for message in messages))

    def test_gen_archive_records(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config(
            requester_overrides={'archive_max_tries': 2, 'archive_wait_before_retry': 0.01})
        records = [{'dateTime': 1000}]

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            for record in records:
                SUT._on_message(None, create_message(instance_name, record))

            self.assertEqual(list(SUT.genArchiveRecords(0)), records)

            self.assertEqual(mocks.logger().info.call_count, 1)

    def test_on_connect(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.mqtt_client.subscribe.reset_mock()
            SUT.mqtt_client.subscribe.side_effect = [(0, 11), (0, 22)]

            SUT._on_connect(None)

            self.assertEqual(SUT.mqtt_client.subscribe.call_count, 2)
            self.assertEqual(SUT.response_topic_mid, 11)

    def test_on_connect_can_skip_the_archive_topic(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine,
                                                   request_missing=False,
                                                   subscribe_archive=False)
            SUT.mqtt_client.subscribe.reset_mock()
            SUT.mqtt_client.subscribe.return_value = (0, 11)

            SUT._on_connect(None)

            SUT.mqtt_client.subscribe.assert_called_once_with(
                SUT.config.response_topic, SUT.config.subscribe_qos)
            self.assertEqual(SUT.response_topic_mid, 11)

    def test_on_connect_subscribe_failure_is_logged(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.mqtt_client.subscribe.side_effect = Exception()

            # The network thread must not die on a callback exception.
            SUT._on_connect(None)

            self.assertIn('Subscribing failed', mocks.logger.return_value.error.call_args[0][1])

    def test_on_subscribe(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.response_topic_mid = random.randint(1, 10)

            SUT._on_subscribe(None, SUT.response_topic_mid)
            SUT.subscribed.set.assert_called_once_with()

            # A different mid is not the subscription the requester waits for.
            SUT._on_subscribe(None, SUT.response_topic_mid + 1)
            SUT.subscribed.set.assert_called_once_with()

    def test_mqtt_logger_levels(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertEqual(SUT.mqtt_logger[paho_mqtt.MQTT_LOG_INFO], mocks.logger.return_value.info)
            self.assertEqual(SUT.mqtt_logger[paho_mqtt.MQTT_LOG_NOTICE], mocks.logger.return_value.info)
            self.assertEqual(SUT.mqtt_logger[paho_mqtt.MQTT_LOG_WARNING], mocks.logger.return_value.info)
            self.assertEqual(SUT.mqtt_logger[paho_mqtt.MQTT_LOG_ERR], mocks.logger.return_value.error)
            self.assertEqual(SUT.mqtt_logger[paho_mqtt.MQTT_LOG_DEBUG], mocks.logger.return_value.debug)

    def test_on_log(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()
        msg = helpers.random_string()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            mocks.logger.return_value.info.reset_mock()
            mocks.logger.return_value.error.reset_mock()

            # A mapped level dispatches to the mapped logger method. The wrapper passes
            # (userdata, level, msg), having dropped paho's client.
            SUT._on_log(None, paho_mqtt.MQTT_LOG_ERR, msg)
            mocks.logger.return_value.error.assert_called_once_with(None, f'({SUT.client_id}) MQTT log: {msg}')

            # An unmapped level falls back to info instead of raising KeyError.
            SUT._on_log(None, helpers.random_string(), msg)
            mocks.logger.return_value.info.assert_called_once_with(None, f'({SUT.client_id}) MQTT log: {msg}')

    def test_log_mqtt_wires_the_paho_log_callback_only_when_enabled(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertNotEqual(SUT.mqtt_client.on_log, SUT._on_log)

        config, _, _ = create_requester_config(requester_overrides={'log_mqtt': 'true'})

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertEqual(SUT.mqtt_client.on_log, SUT._on_log)

    def test_on_message(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        mock_db_manager = mock.Mock()
        data = {'dateTime': random.randint(1, 9999)}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock_db_manager, 'type': 'secondary'}}
            message = create_message(instance_name, data)

            SUT._on_message(None, message)

            # paho's thread only queues: nothing is parsed and nothing is written there.
            self.assertIs(SUT.message_queue.get_nowait(), message)
            mock_db_manager.addRecord.assert_not_called()

            SUT.message_queue.put(message)
            SUT._process_messages()

            mock_db_manager.addRecord.assert_called_once_with(data)
            self.assertTrue(SUT.message_queue.empty())

    def test_on_message_writes_secondary_records_on_the_driver_thread(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        mock_db_manager = mock.Mock()
        data = {'dateTime': random.randint(1, 9999)}
        written_on = []
        mock_db_manager.addRecord.side_effect = lambda _record: written_on.append(threading.get_ident())

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock_db_manager, 'type': 'secondary'}}

            # paho delivers _on_message on its own network thread.
            callback = threading.Thread(target=SUT._on_message,
                                        args=(None, create_message(instance_name, data)))
            callback.start()
            callback.join()

            # The manager was opened on this thread; SQLite refuses to use it from another one.
            self.assertEqual(written_on, [])

            SUT._process_messages()

            self.assertEqual(written_on, [threading.get_ident()])

    def test_process_messages_writes_secondary_records(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        mock_db_manager = mock.Mock()
        records = [{'dateTime': index} for index in range(3)]

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock_db_manager, 'type': 'secondary'}}
            for record in records:
                SUT.message_queue.put(create_message(instance_name, record))

            SUT._process_messages()

            self.assertEqual([call[0][0] for call in mock_db_manager.addRecord.call_args_list], records)
            self.assertTrue(SUT.message_queue.empty())

    def test_process_messages_logs_and_continues(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        mock_db_manager = mock.Mock()
        mock_db_manager.addRecord.side_effect = [Exception('bad record'), None]

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock_db_manager, 'type': 'secondary'}}
            for _ in range(2):
                SUT.message_queue.put(create_message(instance_name,
                                                     {'dateTime': random.randint(1, 9999)}))

            SUT._process_messages()

            self.assertEqual(mock_db_manager.addRecord.call_count, 2)
            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertTrue(any('Response failed with' in message for message in messages))

    def test_gen_replica_record_writes_the_secondary_records_first(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        mock_db_manager = mock.Mock()
        record = {'dateTime': random.randint(1, 9999)}
        secondary_record = {'dateTime': random.randint(1, 9999)}
        secondary_binding = f'{instance_name}/secondary'
        main_binding = f'{instance_name}/main'

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {
                secondary_binding: {'dbmanager': mock_db_manager, 'type': 'secondary'},
                main_binding: {'dbmanager': mock.Mock(), 'type': 'main'},
            }
            SUT.message_queue.put(create_message(secondary_binding, secondary_record))
            SUT.message_queue.put(create_message(main_binding, record))

            self.assertEqual(next(SUT.gen_replica_record(1, 0.1)), record)

            # The main record is only yielded after the secondary record is written.
            mock_db_manager.addRecord.assert_called_once_with(secondary_record)

    def test_gen_replica_record_stops_when_the_catchup_is_complete(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()
        record = {'dateTime': random.randint(1, 9999)}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_queue.put((record['dateTime'], record))
            # The final metadata arrives before the startup records are asked for.
            for data_binding in list(SUT.pending_catchup):
                SUT._clear_pending_catchup(data_binding)

            start = time.time()
            records = list(SUT.gen_replica_record(5, 10, stop_on_catchup_complete=True))
            elapsed = time.time() - start

        self.assertEqual(records, [record])
        # Completion wakes the wait, so the 10 second retry is never used.
        self.assertLess(elapsed, 5)

    def test_a_timeout_after_metadata_blames_the_response_not_the_version(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.config.catchup_retry_after = 0
            SUT.pending_catchup[instance_name] = 1
            SUT.metadata_seen.add(instance_name)

            list(SUT.gen_replica_record(1, 0.01, stop_on_catchup_complete=True))

            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('some responses did not complete' in message for message in messages))
            self.assertFalse(any('older release' in message for message in messages))

    def test_a_timeout_without_metadata_blames_the_release(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.config.catchup_retry_after = 0
            SUT.pending_catchup[instance_name] = 1

            list(SUT.gen_replica_record(1, 0.01, stop_on_catchup_complete=True))

            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('older release' in message for message in messages))

    def test_gen_replica_record_waits_when_the_catchup_is_pending(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.config.catchup_retry_after = 0
            SUT.pending_catchup[instance_name] = 1

            records = list(SUT.gen_replica_record(2, 0.01, stop_on_catchup_complete=True))

            # No metadata arrived, so the retry timeout ends the wait and says which request
            # never reported completion.
            self.assertEqual(records, [])
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('ended without the final metadata' in message
                                for message in messages))

    def test_gen_archive_records_ignores_the_catchup_completion(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config(
            requester_overrides={'archive_max_tries': 2, 'archive_wait_before_retry': 0.01})

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.pending_catchup.clear()

            self.assertEqual(list(SUT.genArchiveRecords(None)), [])

            # Live archive records have no metadata, so they always wait out the retries.
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertFalse(any('ended without the final metadata' in message
                                 for message in messages))

    def test_on_message_with_main_database(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        data = {'dateTime': random.randint(1, 9999)}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()

            process(SUT, instance_name, data)

            SUT.data_queue.put.assert_called_once_with((data['dateTime'], data))

    def test_a_live_main_record_is_held_while_the_binding_catches_up(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        record = {'dateTime': random.randint(1, 9999)}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()
            SUT.pending_catchup = {instance_name: 1}

            process(SUT, instance_name, record, topic=SUT.config.archive_topic)

            # Not queued: storing it would move MAX(dateTime) past the backfill.
            SUT.data_queue.put.assert_not_called()
            self.assertEqual(SUT.held_records, {instance_name: [record]})
            self.assertEqual(SUT.latest_record, {})

    def test_a_live_secondary_record_is_held_while_the_binding_catches_up(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        record = {'dateTime': random.randint(1, 9999)}
        db_manager = mock.Mock()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': db_manager, 'type': 'secondary'}}
            SUT.pending_catchup = {instance_name: 1}

            process(SUT, instance_name, record, topic=SUT.config.archive_topic)

            db_manager.addRecord.assert_not_called()
            self.assertEqual(SUT.held_records, {instance_name: [record]})

    def test_a_live_record_is_stored_when_the_binding_is_not_catching_up(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        record = {'dateTime': random.randint(1, 9999)}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()

            process(SUT, instance_name, record, topic=SUT.config.archive_topic)

            SUT.data_queue.put.assert_called_once_with((record['dateTime'], record))
            self.assertEqual(SUT.held_records, {})

    def test_a_catchup_response_record_is_stored_even_while_catching_up(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        record = {'dateTime': random.randint(1, 9999)}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()
            SUT.pending_catchup = {instance_name: 1}

            process(SUT, instance_name, record, topic=SUT.config.response_topic)

            SUT.data_queue.put.assert_called_once_with((record['dateTime'], record))
            self.assertEqual(SUT.held_records, {})
            self.assertEqual(SUT.latest_record, {instance_name: record['dateTime']})

    def test_on_message_unknown_data_binding(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': None}}
            SUT.data_queue = mock.Mock()

            process(SUT, helpers.random_string(), {'dateTime': 1})

            SUT.data_queue.put.assert_not_called()
            self.assertIn('has unknown', mocks.logger.return_value.error.call_args[0][1])

    def test_on_message_metadata(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1,
                    'record_count': 2,
                    'first_timestamp': 1700000000,
                    'last_timestamp': 1700000300,
                    'final': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()

            process(SUT, instance_name, metadata, 'metadata')

            # Metadata is not a record and must not be queued.
            SUT.data_queue.put.assert_not_called()
            message = mocks.logger.return_value.info.call_args[0][1]
            self.assertIn(f'Response metadata for {instance_name}', message)
            self.assertIn('2 records', message)
            self.assertIn('catchup complete', message)

    def test_a_catchup_completion_drops_the_live_records_it_covered(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        final = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1,
                 'last_timestamp': 100, 'final': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()
            SUT.pending_catchup = {instance_name: 1}
            SUT.latest_record = {instance_name: 100}
            SUT.held_records = {instance_name: [{'dateTime': 50}, {'dateTime': 100}]}

            process(SUT, instance_name, final, 'metadata', topic=SUT.config.response_topic)

            # The sentinel still goes out, but neither duplicate is stored.
            SUT.data_queue.put.assert_called_once_with(user.mqttreplicate.CATCHUP_COMPLETE)
            self.assertEqual(SUT.held_records, {})
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertFalse(any('Released' in message for message in messages))

    def test_a_live_record_newer_than_the_catchup_is_stored_when_it_ends(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        final = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1,
                 'last_timestamp': 100, 'final': True}
        record = {'dateTime': 200}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()
            SUT.pending_catchup = {instance_name: 1}
            SUT.latest_record = {instance_name: 100}
            SUT.held_records = {instance_name: [record, {'dateTime': 50}]}

            process(SUT, instance_name, final, 'metadata', topic=SUT.config.response_topic)

            # The newer record first, then the sentinel that ends the startup catchup.
            self.assertEqual(SUT.data_queue.put.call_args_list, [
                mock.call((record['dateTime'], record)),
                mock.call(user.mqttreplicate.CATCHUP_COMPLETE),
            ])
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any(f'Released 1 live records for {instance_name}' in message
                                for message in messages))

    def test_a_startup_catchup_yields_the_released_live_record_before_it_ends(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        final = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1,
                 'last_timestamp': 100, 'final': True}
        record = {'dateTime': 200}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.latest_record = {instance_name: 100}
            SUT.held_records = {instance_name: [record]}

            process(SUT, instance_name, final, 'metadata', topic=SUT.config.response_topic)
            records = list(SUT.gen_replica_record(1, 0.01, stop_on_catchup_complete=True))

            self.assertEqual(records, [record])

    def test_a_released_secondary_record_is_written(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        db_manager = mock.Mock()
        record = {'dateTime': 200}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': db_manager, 'type': 'secondary'}}
            SUT.latest_record = {instance_name: 100}
            SUT.held_records = {instance_name: [record]}

            SUT._release_held_records(instance_name)

            db_manager.addRecord.assert_called_once_with(record)

    def test_on_message_metadata_ends_the_catchup(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        final = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                 'last_timestamp': 2, 'final': True}
        checkpoint = dict(final, chunk=2, final=False)

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}

            SUT.pending_catchup = {instance_name: 2}

            # A checkpoint does not end the request; the final metadata clears exactly one.
            process(SUT, instance_name, checkpoint, 'metadata')
            self.assertEqual(SUT.pending_catchup, {instance_name: 2})
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('progress checkpoint' in message for message in messages))

            process(SUT, instance_name, final, 'metadata')
            self.assertEqual(SUT.pending_catchup, {instance_name: 1})

    def test_on_message_metadata_sums_the_main_record_count(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 3, 'first_timestamp': 1,
                    'last_timestamp': 2, 'final': False}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}

            process(SUT, instance_name, metadata, 'metadata')
            process(SUT, instance_name, metadata, 'metadata')

            # Checkpoints add up, so the final log can be compared with what was received.
            self.assertEqual(SUT.catchup_main_record_count, 6)

    def test_on_message_metadata_ignores_secondary_bindings(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 3, 'first_timestamp': 1,
                    'last_timestamp': 2, 'final': True}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'secondary'}}

            process(SUT, instance_name, metadata, 'metadata')

            # Only the main binding drives the archive records, so it owns the reported count.
            self.assertIsNone(SUT.catchup_main_record_count)

    def test_on_message_empty_metadata(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 0,
                    'first_timestamp': None, 'last_timestamp': None, 'final': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}

            process(SUT, instance_name, metadata, 'metadata')

            self.assertIn('none to none', mocks.logger.return_value.info.call_args[0][1])

    def test_on_message_unsupported_message_type(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()

            # A future message type must not be written as an archive record.
            process(SUT, instance_name, {'dateTime': 1}, helpers.random_string())

            SUT.data_queue.put.assert_not_called()
            self.assertIn('unsupported message_type',
                          mocks.logger.return_value.error.call_args[0][1])

    def test_request_records_requests_the_metadata(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.mqtt_client.publish.reset_mock()

            SUT.request_records(instance_name, 1, 'request/topic', 0)

            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            self.assertIn(('data_binding', instance_name), properties.UserProperty)
            self.assertIn(('metadata', 'true'), properties.UserProperty)
            self.assertNotIn(('total', 'true'), properties.UserProperty)

    def test_request_records_asks_for_the_total_only_initially(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine, request_total=True)
            SUT.mqtt_client.publish.reset_mock()

            SUT.request_records(instance_name, 1, 'request/topic', 0)

            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            self.assertIn(('total', 'true'), properties.UserProperty)

            # Once the responder has reported the total, a continuation does not ask again.
            SUT.catchup_totals[instance_name] = 7
            SUT.mqtt_client.publish.reset_mock()
            SUT.request_records(instance_name, 1, 'request/topic', 100, continuing=True)

            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            self.assertNotIn(('total', 'true'), properties.UserProperty)

    def test_on_message_metadata_records_the_total(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1,
                    'last_timestamp': 2, 'final': True, 'total_count': 7}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}

            process(SUT, instance_name, metadata, 'metadata')

            self.assertEqual(SUT.catchup_totals, {instance_name: 7})

    def test_on_message_opening_metadata_records_the_total(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 0, 'first_timestamp': None,
                    'last_timestamp': None, 'final': False, 'total_count': 7}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}

            process(SUT, instance_name, metadata, 'metadata')

            self.assertEqual(SUT.catchup_totals, {instance_name: 7})
            self.assertEqual(SUT.pending_catchup, {instance_name: 1})
            mocks.logger.return_value.error.assert_not_called()

    def test_catchup_options_default_to_unset(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            properties = SUT.mqtt_client.publish.call_args_list[-1][1]['properties']
            names = [name for name, _value in properties.UserProperty]

            self.assertEqual(SUT.config.limit, 0)
            self.assertIsNone(SUT.config.end_timestamp)
            self.assertEqual(SUT.config.chunk, 0)
            self.assertFalse(SUT.config.metadata_timestamps)
            self.assertNotIn('limit', names)
            self.assertNotIn('end_timestamp', names)
            self.assertNotIn('chunk', names)
            self.assertNotIn('timestamps', names)

    def test_catchup_options_are_parsed(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config(
            requester_overrides={'limit': 100, 'end_timestamp': 1700000000, 'chunk': 50,
                                 'metadata_timestamps': True})

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            self.assertEqual(SUT.config.limit, 100)
            self.assertEqual(SUT.config.end_timestamp, 1700000000)
            self.assertEqual(SUT.config.chunk, 50)
            self.assertTrue(SUT.config.metadata_timestamps)

    def test_blank_catchup_options_are_unset(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config(
            requester_overrides={'limit': '', 'end_timestamp': '', 'chunk': '',
                                 'metadata_timestamps': ''})

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)

            # An option left blank in the config is the same as not setting it.
            self.assertEqual(SUT.config.limit, 0)
            self.assertIsNone(SUT.config.end_timestamp)
            self.assertEqual(SUT.config.chunk, 0)
            self.assertFalse(SUT.config.metadata_timestamps)

    def test_request_records_sends_the_catchup_options(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.config.limit = 100
            SUT.config.end_timestamp = 1700000000
            SUT.config.chunk = 25
            SUT.config.metadata_timestamps = True
            SUT.mqtt_client.publish.reset_mock()

            SUT.request_records(instance_name, 1, 'request/topic', 0)

            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            # Both are sent; the responder decides that the end timestamp wins.
            self.assertIn(('limit', '100'), properties.UserProperty)
            self.assertIn(('end_timestamp', '1700000000'), properties.UserProperty)
            self.assertIn(('chunk', '25'), properties.UserProperty)
            self.assertIn(('timestamps', 'true'), properties.UserProperty)

    def test_on_message_metadata_keeps_the_catchup_open(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                    'last_timestamp': 1700000000, 'final': True, 'has_more': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}

            process(SUT, instance_name, metadata, 'metadata')

            # The response is complete but the catchup is not, and the log says so.
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('more to come' in message for message in messages))
            self.assertEqual(SUT.pending_catchup, {instance_name: 1})
            self.assertEqual(SUT.catchup_continuation, {instance_name: 1700000001})
            self.assertTrue(SUT.data_queue.empty())

    def test_on_message_metadata_with_more_but_no_timestamp_ends_the_catchup(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                    'last_timestamp': 'not a timestamp', 'final': True, 'has_more': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}

            process(SUT, instance_name, metadata, 'metadata')

            # Without a usable timestamp there is no next window, so the catchup ends.
            self.assertEqual(SUT.pending_catchup, {})
            self.assertEqual(SUT.catchup_continuation, {})
            self.assertIs(SUT.data_queue.get_nowait(), user.mqttreplicate.CATCHUP_COMPLETE)
            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertTrue(any('last timestamp is unusable' in message for message in messages))

    def test_a_stalled_window_ends_the_catchup(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        # The responder claims there is more, but its last record is behind the window start.
        metadata = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                    'last_timestamp': 1700000900, 'final': True, 'has_more': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700001000}

            process(SUT, instance_name, metadata, 'metadata')

            # Asking again from a start that did not move would loop forever.
            self.assertEqual(SUT.pending_catchup, {})
            self.assertEqual(SUT.catchup_continuation, {})
            self.assertEqual(SUT.catchup_start, {})
            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertTrue(any('did not move past' in message for message in messages))

    def test_request_records_tracks_the_window_start(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': 'request/topic'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_continuation = {instance_name: 1700000001}
            SUT.catchup_start = {}
            SUT.mqtt_client.publish.reset_mock()

            SUT._continue_catchup()

            # The next window's start is what the following window has to beat.
            self.assertEqual(SUT.catchup_start, {instance_name: 1700000001})

    def test_a_window_that_lost_records_is_reported(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                    'last_timestamp': 2, 'final': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}
            topic = SUT.config.response_topic

            # One record arrives, the window claimed two.
            process(SUT, instance_name, {'dateTime': 1}, topic=topic)
            process(SUT, instance_name, metadata, 'metadata', topic=topic)

            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertTrue(any('reported 2 records' in message for message in messages))

    def test_a_complete_window_is_not_reported(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1,
                    'last_timestamp': 1, 'final': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}
            topic = SUT.config.response_topic

            process(SUT, instance_name, {'dateTime': 1}, topic=topic)
            process(SUT, instance_name, metadata, 'metadata', topic=topic)

            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertFalse(any('reported 1 records' in message for message in messages))

    def test_request_records_logs_a_refused_publish(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': 'request/topic'}}
            SUT.mqtt_client.publish.return_value = mock.Mock(rc=4)

            SUT.request_records(instance_name, 1, 'request/topic', 0)

            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertTrue(any('Error 4' in message for message in messages))

    def test_a_timed_out_catchup_releases_its_held_records_and_is_forgotten(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        record = {'dateTime': 200}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.data_queue = mock.Mock()
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_continuation = {instance_name: 150}
            SUT.catchup_start = {instance_name: 100}
            SUT.catchup_end = {instance_name: 190}
            SUT.latest_record = {instance_name: 100}
            SUT.held_records = {instance_name: [record]}

            SUT._log_catchup_timeout(True)

            # The live record is stored, and no sentinel follows: the wait has given up.
            self.assertEqual(SUT.data_queue.put.call_args_list, [mock.call((200, record))])
            self.assertEqual(SUT.catchup_failures, {instance_name})
            self.assertEqual(SUT.pending_catchup, {})
            self.assertEqual(SUT.catchup_continuation, {})
            self.assertEqual(SUT.catchup_start, {})
            self.assertEqual(SUT.catchup_end, {})
            self.assertEqual(SUT.held_records, {})

    def test_shutdown_drops_the_held_records_of_an_unfinished_catchup(self):
        mock_engine = mock.Mock()
        config, instance_name, primary_name = create_requester_config()
        record = {'dateTime': 200}

        with patched_requester(log_direct=True) as mocks:
            mock_db_manager = mock.Mock()
            mocks.manager.open_manager.return_value = mock_db_manager

            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            binding = f'{instance_name}/{primary_name}'
            SUT.pending_catchup = {binding: 1}
            SUT.held_records = {binding: [record]}

            SUT.closePort()

            # Writing the record would move MAX(dateTime) past the backfill, so the next startup
            # would not ask for it; dropping it leaves the request to start at the backfill.
            self.assertTrue(SUT.data_queue.empty())
            mock_db_manager.addRecord.assert_not_called()
            self.assertEqual(SUT.held_records, {})

    def test_a_timeout_says_how_far_the_catchup_got(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_records = {instance_name: 7}

            SUT._log_catchup_timeout(True)

            message = mocks.logger.return_value.info.call_args[0][1]
            self.assertIn(f'{instance_name} after 7 records', message)

    def test_on_message_metadata_logs_the_responder_version_once(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                    'last_timestamp': 2, 'final': True, 'responder_version': '9.9.9'}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}

            process(SUT, instance_name, metadata, 'metadata')
            process(SUT, instance_name, metadata, 'metadata')

            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertEqual(sum('Responder for ' in message for message in messages), 1)
            self.assertTrue(any('is version 9.9.9' in message for message in messages))

    def test_on_message_metadata_logs_an_incomplete_response(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1,
                    'last_timestamp': 2, 'final': True, 'incomplete': True,
                    'error': 'publish refused after 3 attempts'}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}

            process(SUT, instance_name, metadata, 'metadata')

            messages = [call[0][1] for call in mocks.logger.return_value.error.call_args_list]
            self.assertTrue(any('could not publish the whole response' in message
                                for message in messages))
            self.assertEqual(SUT.catchup_failures, {instance_name})

    def test_request_records_sends_the_range(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': 'request/topic'}}
            SUT.catchup_end = {}
            SUT.mqtt_client.publish.reset_mock()

            SUT.request_records(instance_name, 1, 'request/topic', 1000,
                                end_timestamp=1700000000)

            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            self.assertIn(('end_timestamp', '1700000000'), properties.UserProperty)
            # The range is remembered for the continuation of this catchup.
            self.assertEqual(SUT.catchup_end, {instance_name: 1700000000})

    def test_continue_catchup_keeps_the_range(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': 'request/topic'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_continuation = {instance_name: 1700000001}
            SUT.catchup_end = {instance_name: 1700000600}
            SUT.mqtt_client.publish.reset_mock()

            SUT._continue_catchup()

            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            self.assertIn(('end_timestamp', '1700000600'), properties.UserProperty)

    def test_construction_can_skip_the_automatic_catchup(self):
        mock_engine = mock.Mock()
        config, _, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine, request_missing=False)

            SUT.mqtt_client.publish.assert_not_called()
            self.assertEqual(SUT.pending_catchup, {})
            self.assertEqual(SUT.catchup_start, {})

    def test_continue_catchup_requests_the_next_window(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_continuation = {instance_name: 1700000001}
            SUT.mqtt_client.publish.reset_mock()

            SUT._continue_catchup()

            self.assertEqual(SUT.mqtt_client.publish.call_args[0][0], request_topic)
            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000001)
            properties = SUT.mqtt_client.publish.call_args[1]['properties']
            self.assertIn(('data_binding', instance_name), properties.UserProperty)
            self.assertIn(('metadata', 'true'), properties.UserProperty)
            # It is the same catchup, so the pending entry is neither added nor cleared.
            self.assertEqual(SUT.pending_catchup, {instance_name: 1})
            self.assertEqual(SUT.catchup_continuation, {})

    def test_the_message_that_wakes_the_wait_is_processed(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 0, 'first_timestamp': None,
                    'last_timestamp': None, 'final': True}

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}
            message = create_message(instance_name, metadata, 'metadata')

            # The wait returns the message that woke it; before the fix it was discarded.
            with mock.patch.object(SUT.message_queue, 'get',
                                   side_effect=[message, queue.Empty()]):
                self.assertEqual(list(SUT.gen_replica_record(1, 0.01,
                                                             stop_on_catchup_complete=True)), [])

            self.assertEqual(SUT.pending_catchup, {})
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('catchup complete' in line for line in messages))

    def test_continue_catchup_waits_for_the_queued_record(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()
        record = {'dateTime': 1700000000}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_continuation = {instance_name: 1700000001}
            SUT.config.catchup_retry_after = 0
            SUT.mqtt_client.publish.reset_mock()
            SUT._on_message(None, create_message(instance_name, record))

            generator = SUT.gen_replica_record(1, 0.01, stop_on_catchup_complete=True)
            self.assertEqual(next(generator), record)
            # The window's record had not been consumed yet, so the next window waited.
            SUT.mqtt_client.publish.assert_not_called()

            self.assertEqual(list(generator), [])
            self.assertEqual(SUT.mqtt_client.publish.call_count, 1)
            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000001)

    def test_a_continued_catchup_runs_window_by_window(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()
        window_one = {'chunk': 1, 'record_count': 2, 'first_timestamp': 1,
                      'last_timestamp': 1700000000, 'final': True, 'has_more': True}
        window_two = {'chunk': 1, 'record_count': 1, 'first_timestamp': 1700000300,
                      'last_timestamp': 1700000300, 'final': True, 'has_more': False}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.mqtt_client.publish.reset_mock()

            process(SUT, instance_name, window_one, 'metadata')
            self.assertEqual(SUT.pending_catchup, {instance_name: 1})
            self.assertEqual(SUT.catchup_continuation, {instance_name: 1700000001})

            SUT._continue_catchup()
            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000001)

            process(SUT, instance_name, window_two, 'metadata')
            # The last window ends the catchup and releases the startup wait.
            self.assertEqual(SUT.pending_catchup, {})
            self.assertEqual(SUT.catchup_continuation, {})
            self.assertIs(SUT.data_queue.get_nowait(), user.mqttreplicate.CATCHUP_COMPLETE)

    def test_an_unanswered_window_is_requested_again(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()

        with patched_requester() as mocks:
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            # Nothing has arrived for this window for longer than the retry period.
            stalled_at = time.monotonic() - 61
            SUT.catchup_awaiting = {instance_name: stalled_at}
            SUT.mqtt_client.publish.reset_mock()

            SUT._retry_stalled_catchups()

            self.assertEqual(SUT.mqtt_client.publish.call_args[0][0], request_topic)
            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000000)
            # The retry is the same catchup, so its pending entry is untouched.
            self.assertEqual(SUT.pending_catchup, {instance_name: 1})
            self.assertGreater(SUT.catchup_awaiting[instance_name], stalled_at)
            messages = [call[0][1] for call in mocks.logger.return_value.info.call_args_list]
            self.assertTrue(any('No response for' in message for message in messages))

    def test_an_unanswered_window_resumes_after_the_last_accepted_record(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            SUT.catchup_awaiting = {instance_name: time.monotonic() - 61}
            # Part of the window was stored before its response stopped.
            SUT.latest_record = {instance_name: 1700000500}
            SUT.mqtt_client.publish.reset_mock()

            SUT._retry_stalled_catchups()

            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000501)
            # The window still has to beat the start it was first asked for.
            self.assertEqual(SUT.catchup_start, {instance_name: 1700000000})

    def test_a_window_that_is_still_delivering_is_not_retried(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            SUT.catchup_awaiting = {instance_name: time.monotonic() - 61}
            SUT.mqtt_client.publish.reset_mock()

            process(SUT, instance_name, {'dateTime': 1700000000}, topic=SUT.config.response_topic)
            SUT._retry_stalled_catchups()

            # Receiving a record resets the retry timer.
            SUT.mqtt_client.publish.assert_not_called()

    def test_a_queued_continuation_is_not_requested_again(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': 'request/topic'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            # The next window waits for the queued records to be consumed; it is not lost.
            SUT.catchup_continuation = {instance_name: 1700000001}
            SUT.catchup_awaiting = {instance_name: 0}
            SUT.mqtt_client.publish.reset_mock()

            SUT._retry_stalled_catchups()

            SUT.mqtt_client.publish.assert_not_called()
            self.assertEqual(SUT.catchup_continuation, {instance_name: 1700000001})

    def test_a_completed_catchup_forgets_its_outstanding_window(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        metadata = {'chunk': 1, 'record_count': 0, 'first_timestamp': None,
                    'last_timestamp': None, 'final': True, 'has_more': False}

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_awaiting = {instance_name: 0}

            process(SUT, instance_name, metadata, 'metadata')

            self.assertEqual(SUT.catchup_awaiting, {})

    def test_the_catchup_retry_can_be_disabled(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': 'request/topic'}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            SUT.catchup_awaiting = {instance_name: time.monotonic() - 61}
            SUT.config.catchup_retry_after = 0
            SUT.mqtt_client.publish.reset_mock()

            SUT._retry_stalled_catchups()

            SUT.mqtt_client.publish.assert_not_called()

    def test_the_wait_retries_a_stalled_window(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config()
        request_topic = helpers.random_string()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            SUT.catchup_awaiting = {instance_name: time.monotonic() - 61}
            SUT.mqtt_client.publish.reset_mock()

            # Nothing arrives during the whole wait, so the window is asked for again.
            self.assertEqual(list(SUT.gen_replica_record(1, 0.01)), [])

            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000000)

    def test_a_startup_wait_allows_a_retry_before_it_times_out(self):
        mock_engine = mock.Mock()
        config, instance_name, _ = create_requester_config(
            requester_overrides={'startup_max_tries': 1,
                                 'startup_wait_before_retry': 0.01,
                                 'catchup_retry_after': 0.03})
        request_topic = helpers.random_string()

        with patched_requester():
            SUT = user.mqttreplicate.MQTTRequester(config, mock_engine)
            SUT.data_bindings = {instance_name: {'dbmanager': mock.Mock(), 'type': 'main',
                                                 'request_topic': request_topic}}
            SUT.pending_catchup = {instance_name: 1}
            SUT.catchup_start = {instance_name: 1700000000}
            SUT.catchup_awaiting = {instance_name: time.monotonic()}
            SUT.mqtt_client.publish.reset_mock()

            started = time.monotonic()
            records = list(SUT.gen_replica_record(1, 0.01, stop_on_catchup_complete=True))
            elapsed = time.monotonic() - started

            self.assertEqual(records, [])
            self.assertGreaterEqual(elapsed, 0.03)
            self.assertEqual(SUT.mqtt_client.publish.call_args[0][1], 1700000000)
            self.assertEqual(SUT.catchup_failures, {instance_name})

if __name__ == '__main__':
    helpers.run_tests()
