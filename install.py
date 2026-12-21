""" Installer for mqttreplicate service.

To uninstall run
wee_extension --uninstall=mqttreplicate
"""

from io import StringIO

import configobj

from weecfg.extension import ExtensionInstaller

VERSION = "1.3.0-rc04a"

MQTTREPLICATE_CONFIG = """
[MQTTReplicate]
    driver = user.mqttreplicate

    # Configuration data for the requester (the WeeWX driver).
    # The requester has no 'enable' option; the driver is enabled by [Station] station_type.
    [[Requester]]
        # The time between between generating loop packets.
        # The default value is 2.5.
        loop_interval = 2.5

        # The WeeWX archive interval.
        # The default value is 300.
        archive_interval = 300

        # When performing 'catch up', the maximum number of times to see if the necessary data is available.
        # The default value is 2.
        startup_max_tries = 2

        # When performing 'catch up', the amount of time to `wait` for the necessary data.
        # The default value is 10.
        startup_wait_before_retry = 10

        # When generating archive records, the maximum number of times to see if the necessary data is available.
        # The default value is 2.
        archive_max_tries = 2

        # When generating archvie records, the amount of time to `wait` for the necessary data.
        # The default value is 10.
        archive_wait_before_retry = 10

        # When a 'catchup' window does not arrive within this many seconds, ask for it again, from
        # the last record received.
        # A value of 0 disables the retry.
        # The default value is 60.
        catchup_retry_after = 60

        # The maximum number of records to request in one 'catchup' response.
        # The responder may send fewer, if its max_limit is lower.
        # While the responder reports that more records are available, the next response is
        # requested from the last record received, once the previous one has been consumed.
        # A value of 0 requests every missing record in a single response.
        # The default value is 0.
        limit = 0

        # The timestamp (epoch seconds) of the last record to request.
        # Bounds the range, not the response: 'limit' still applies to each response.
        # Mainly useful when running the requester standalone.
        # The default value is unset.
        end_timestamp =

        # Ask the responder for a progress message every N records.
        # Values below the responder's batch_size are raised to it.
        # A value of 0 asks for only the final message.
        # The default value is 0.
        chunk = 0

        # Ask the responder for the timestamp of every record in its progress messages.
        # Use it with chunk, so each message stays small.
        # The default value is false.
        metadata_timestamps = false

        # The MQTT QOS when subscribing to a topic.
        # The default value is 1.
        subscribe_qos = 1

        # The MQTT QOS when publishing to a topic.
        # The default value is 1.
        publish_qos = 1

        # The topic that the replication data is published to.
        # And therefore the topic that is subscribed to receive it.
        # The default value is replicate/archive.
        archive_topic = replicate/archive

        # The MQTT server.
        # The default value is localhost.
        host = localhost

        # The port to connect to.
        # The default value is 1883.
        port = 1883

        # Maximum period in seconds allowed between communications with the broker.
        # The default is 60.
        keepalive = 60

        # The username for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # The default is unset.
        username =

        # The password for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # The default is unset.
        password =

        # Send the username without a password.
        # Requires a non-empty username and an unset or empty password.
        # The default is false.
        send_username_without_password = false

        # Controls the MQTT logging.
        # The default value is false.
        log_mqtt = false

        # The prefix for response topic.
        # The default value is replicate/response.
        # The final default value is 'replicate/response/{MQTT client id}'.
        # The response topic is the topic that the responser publishes 'catchup'/'backfill' data to.
        # And therefore the response topic is the topic that the requester subscribes to.
        response_topic = replicate/response

        # The prefix for the request topic.
        # Each replicating instance will have a unique request_topic
        # The default value is replicate/request.
        # The final default value is 'replicate/request/{instance name}'
        # The request topic is the topic that the requester uses to request 'catchup'/'backfill' data.
        request_topic = replicate/request

        # The time in seconds to wait for a thread to shut down.
        # The default value is 20.
        wait_for_thread_shutdown = 20

        # The TLS options that are passed to the tls_set method of the MQTT client.
        [[[tls]]]
            # Turn TLS on and off.
            # The default value is true when this section is present.
            # The install template sets it to false.
            enable = false

            # Path to the Certificate Authority certificate files that are trusted by this client.
            ca_certs =

            # The PEM encoded client certificate and private key.
            # The default value is None.
            certfile = None

            # The certificate requirements that the client imposes on the broker.
            # Valid values: none, optional, required
            # The default value is required.
            certs_required = required

            # The encryption ciphers that are allowable for this connection.
            # Specify None to use the defaults.
            # The default value is None.
            ciphers = None

            # The private key.
            # The default value is None.
            keyfile = None

            # The version of the SSL/TLS protocol to be used.
            # Valid values: sslv2, sslv23, sslv3, tls, tlsv1, tlsv11, tlsv12
            # The default value is tlsv12.
            tls_version = tlsv12

        # This configures the replicating instance(s).
        # Each replicating instance name needs to match an entry in a MQTTReplicate [[Responder]] section.
        # A replicating instance consists of a set of primary (source) databases to replicate.
        [[[weewx]]]
            # This is a source/remote binding
            # And must match a binding in the 'Responder' configuration
            [[[[wx_binding]]]]
                # The main data binding is the database that WeeWX uses to store the archive data.
                # Typically the data binding is 'wx_binding' and the database name is 'weewx'.
                type = main
                # This is the target/local database binding
                secondary_data_binding = wx_binding

                # A comma separated list of responder fields that are not replicated.
                # This is a short hand notation for having to configure each field and
                # setting ignore = true in its section.
                # ignore_fields =

                # A comma separated list of responder fields that are replicated.
                # This is a short hand notation for having to configure each field and
                # setting ignore = false in its section. When set, only the listed fields,
                # plus dateTime and usUnits, are replicated.
                # replicate_fields =

                # The fields to replicate.
                # [[[[[fields]]]]]
                #     [[[[[[outTemp]]]]]]
                #         # The local WeeWX name of the field.
                #         # Default is the field name, the config section name.
                #         name = outside_temperature
                #         # Controls if the field is replicated.
                #         # Default is false.
                #         ignore = false

    [[Responder]]
        enable = false

        # When retrieving secondary data to be published, replicated the largest difference in time that is accepted.
        # Some extensions do not force the time to an archive interval, so the WeeWX default value of 'None' does not always work.
        # The default value is 60.
        delta = 60

        # The maximum number of records sent in one response, whatever the requester asks for.
        # A value of 0 means no limit.
        # The default value is 0.
        max_limit = 0

        # The number of catchup records published in a batch.
        # After each batch the responder waits for the publishes to be acknowledged.
        # The default value is 200.
        batch_size = 200

        # Seconds to sleep between catchup batches, to pace the broker and yield to other threads.
        # The default value is 0.1.
        batch_sleep = 0.1

        # The number of catchup records handed to paho before waiting for acknowledgements.
        # This keeps paho's own queue from growing; a value of 0 means no limit.
        # The default value is 50.
        inflight_limit = 50

        # At shutdown, the seconds to wait for in-flight publishes to be acknowledged.
        # The default value is 2.
        wait_for_inflight = 2

        # How often the published catchup record count is logged.
        # The default value is 1000.
        log_msg_count = 1000

        # The maximum number of responser threads to create.
        # The default value is 1.
        # DEPRECATED - DO NOT USE
        # max_responder_threads = 1

        # The time in seconds to wait for a thread to shut down.
        # The default value is 20.
        wait_for_thread_shutdown = 20

        # The MQTT QOS when subscribing to a topic.
        # The default value is 1.
        subscribe_qos = 1

        # The MQTT QOS when publishing to a topic.
        # The default value is 1.
        publish_qos = 1

        # The topic that the replication data is published to.
        # And therefore the topic that is subscribed to receive it.
        # The default value is replicate/archive.
        archive_topic = replicate/archive

        # The MQTT server.
        # The default value is localhost.
        host = localhost

        # The port to connect to.
        # The default value is 1883.
        port = 1883

        # Maximum period in seconds allowed between communications with the broker.
        # The default is 60.
        keepalive = 60

        # The username for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # The default is unset.
        username =

        # The password for broker authentication.
        # Set both username and password, or neither, unless send_username_without_password is true.
        # The default is unset.
        password =

        # Send the username without a password.
        # Requires a non-empty username and an unset or empty password.
        # The default is false.
        send_username_without_password = false

        # Controls the MQTT logging.
        # The default value is false.
        log_mqtt = false

        # The prefix for the request topic.
        # Each replicating instance will have a unique request_topic
        # The default value is replicate/request.
        # The final default value is 'replicate/request/{instance name}'
        # The request topic is the topic that the requester uses to request 'catchup'/'backfill' data.
        # So, the responser subscribes to this topic
        request_topic = replicate/request

        # The TLS options that are passed to the tls_set method of the MQTT client.
        [[[tls]]]
            # Turn TLS on and off.
            # The default value is true when this section is present.
            # The install template sets it to false.
            enable = false

            # Path to the Certificate Authority certificate files that are trusted by this client.
            ca_certs =

            # The PEM encoded client certificate and private key.
            # The default value is None.
            certfile = None

            # The certificate requirements that the client imposes on the broker.
            # Valid values: none, optional, required
            # The default value is required.
            certs_required = required

            # The encryption ciphers that are allowable for this connection.
            # Specify None to use the defaults.
            # The default value is None.
            ciphers = None

            # The private key.
            # The default value is None.
            keyfile = None

            # The version of the SSL/TLS protocol to be used.
            # Valid values: sslv2, sslv23, sslv3, tls, tlsv1, tlsv11, tlsv12
            # The default value is tlsv12.
            tls_version = tlsv12

        # This configures the replicating instance.
        # There can be only one replicating instance in a running WeeWX instance
        # The name must be unique across all running MQTTReplicate/responders.
        # This needs to match an entry in the [[Requester]] section.
        # A replicating instance consists of a set of primary (source) databases to replicate.
        [[[weewx]]]
            # This is a primary data binding
            # And must match a binding in the 'Requester' configuration
            [[[[wx_binding]]]]
                # The main data binding is the database that WeeWX uses to store the archive data.
                # Typically the data binding is 'wx_binding' and the database name is 'weewx'.
                type = main
"""

def loader():
    """ Load and return the extension installer. """
    return MQTTReplicateInstaller()

class MQTTReplicateInstaller(ExtensionInstaller):  # pylint: disable=too-few-public-methods
    """ The extension installer. """
    def __init__(self):

        install_dict = {
            'version': VERSION,
            'name': 'MQTTReplicate',
            # add a leading space, so that long versions does not run into the description
            'description': ' Replicate WeeWX data to a MQTT broker.',
            'author': "Rich Bell",
            'author_email': "bellrichm@gmail.com",
            'files': [('bin/user',
                       ['bin/user/mqttreplicate.py',
                        'bin/user/run_mqttreplicate.py',
                        'bin/user/mqttcommon.py',
                        'bin/user/weewx_common.py'
                        ]
                       )
                      ]
        }

        mqttreplicate_dict = configobj.ConfigObj(StringIO(MQTTREPLICATE_CONFIG))
        install_dict['config'] = mqttreplicate_dict
        # ToDo: Better service group?
        install_dict['restful_services'] = 'user.mqttreplicate.MQTTResponder'

        super().__init__(install_dict)
