#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=wrong-import-order
# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import unittest
import mock

import json
import random

import helpers

import user.mqttreplicate
from user.tests.unit.replicate_helpers import create_responder_thread_config_dict


def create_thread(logger, thread_error, data_queue, config, config_dict, mqtt_client):
    """ Build a responder thread with the standard collaborator arguments. """
    return user.mqttreplicate.MQTTResponderThread(logger, thread_error, data_queue,
                                                  config, config_dict, mqtt_client)


def publish_records(options, records, *, max_limit=0, batch_size=2, range_count=None):
    """ Publish a response's records with the given request options. """
    config, instance_name, binding_name = create_responder_thread_config_dict()
    data = {
        'topic': helpers.random_string(),
        'data_binding': f'{instance_name}/{binding_name}',
        'properties': None,
        'start_timestamp': 0,
        'options': options,
    }
    thread_config = user.mqttreplicate.MQTTResponderConfig(
        instance_name=instance_name, batch_size=batch_size, batch_sleep=0,
        log_msg_count=1000, keepalive=60, publish_qos=1, max_limit=max_limit)

    with mock.patch('user.mqttreplicate.threading'):
        with mock.patch('user.mqttreplicate.weewx.manager'):
            db_manager = mock.Mock()
            db_manager.table_name = 'archive'
            db_manager.genBatchRecords.return_value = records
            if range_count is not None:
                db_manager.getSql.return_value = (range_count,)
            client = mock.Mock()
            client.publish.return_value = mock.Mock(rc=0, mid=1)
            logger = mock.Mock()
            SUT = create_thread(logger, mock.Mock(), mock.Mock(),
                                thread_config, config, client)
            SUT.data_bindings[data['data_binding']]['dbmanager'] = db_manager

            summary = SUT._publish_records(data)

    return summary, db_manager, client, logger


def respond(options, records, *, max_limit=0, batch_size=2, publish_results=None,
            range_count=None):
    """ Run one response end to end and return its metadata payloads. """
    config, instance_name, binding_name = create_responder_thread_config_dict()
    data = {
        'topic': helpers.random_string(),
        'data_binding': f'{instance_name}/{binding_name}',
        'properties': helpers.random_string(),
        'start_timestamp': 0,
        'options': options,
    }
    thread_config = user.mqttreplicate.MQTTResponderConfig(
        instance_name=instance_name, batch_size=batch_size, batch_sleep=0,
        log_msg_count=1000, keepalive=60, publish_qos=1, max_limit=max_limit)

    with mock.patch('user.mqttreplicate.threading'):
        with mock.patch('user.mqttreplicate.weewx.manager'):
            db_manager = mock.Mock()
            db_manager.table_name = 'archive'
            db_manager.genBatchRecords.return_value = records
            if range_count is not None:
                db_manager.getSql.return_value = (range_count,)
            client = mock.Mock()
            if publish_results is None:
                client.publish.return_value = mock.Mock(rc=0, mid=1)
            else:
                client.publish.side_effect = publish_results
            SUT = create_thread(mock.Mock(), mock.Mock(), mock.Mock(),
                                thread_config, config, client)
            SUT.data_bindings[data['data_binding']]['dbmanager'] = db_manager

            SUT._respond(data)

    payloads = [json.loads(call[0][1]) for call in client.publish.call_args_list]
    return [payload for payload in payloads if 'final' in payload], client


class TestMQTTResponderThread(unittest.TestCase):
    def test_init(self):
        mock_logger = mock.Mock()
        mqtt_client = mock.Mock()

        config, instance_name, data_binding_name = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                manager_dict = helpers.random_string()
                mock_manager.get_manager_dict_from_config.return_value = manager_dict

                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name,
                    log_mqtt=True)
                SUT = create_thread(mock_logger, None, None, thread_config, config, mqtt_client)

        expected_results = {
            f"{instance_name}/{data_binding_name}": {
                'delta': None,
                'type': 'secondary',
                'manager_dict': manager_dict,
            }
        }
        self.assertDictEqual(SUT.data_bindings, expected_results)
        # The thread publishes through the service's client, not its own.
        self.assertEqual(SUT.mqtt_client, mqtt_client)
        self.assertFalse(SUT.inflight.inflight)

    def test_run(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()
        publish_qos = helpers.random_string()
        record = {'dateTime': 1700000000}

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                mock_db_manager = mock.Mock()
                mock_manager.open_manager.return_value = mock_db_manager
                mock_db_manager.genBatchRecords.return_value = [record]

                data = {
                    'topic': helpers.random_string(),
                    'data_binding': f'{instance_name}/{binding_name}',
                    'properties': helpers.random_string(),
                    'start_timestamp': helpers.random_string()
                }
                mock_data_queue = mock.Mock()
                mock_data_queue.get.side_effect = [data, None]

                mock_mqtt_client = mock.Mock()
                message_info = mock.Mock(rc=0)
                mock_mqtt_client.publish.return_value = message_info

                mock_thread_error = mock.Mock()

                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name,
                    log_msg_count=random.randint(2, 100),
                    batch_size=200,
                    batch_sleep=0.1,
                    keepalive=60,
                    publish_qos=publish_qos)
                SUT = create_thread(mock_logger, mock_thread_error, mock_data_queue,
                                    thread_config, config, mock_mqtt_client)

                SUT.run()

                mock_manager.open_manager.assert_called_once()
                mock_mqtt_client.publish.assert_called_once_with(data['topic'],
                                                                 json.dumps(record),
                                                                 publish_qos,
                                                                 False,
                                                                 properties=data['properties'])
                # The flush waits for the last publish, so the batch is complete.
                message_info.wait_for_publish.assert_called_once()
                mock_db_manager.close.assert_called_once()
                mock_logger.info.assert_any_call(None, "Responder thread is shut down.")
                # The happy path must not signal a thread error.
                mock_thread_error.set.assert_not_called()

    def test_run_publishes_the_metadata_when_requested(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()
        record = {'dateTime': 1700000000}

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                mock_db_manager = mock.Mock()
                mock_manager.open_manager.return_value = mock_db_manager
                mock_db_manager.genBatchRecords.return_value = [record]

                data = {
                    'topic': helpers.random_string(),
                    'data_binding': f'{instance_name}/{binding_name}',
                    'properties': helpers.random_string(),
                    'start_timestamp': helpers.random_string(),
                    'options': {'metadata': 'true'},
                }
                mock_data_queue = mock.Mock()
                mock_data_queue.get.side_effect = [data, None]

                mock_mqtt_client = mock.Mock()
                mock_mqtt_client.publish.return_value = mock.Mock(rc=0)

                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name,
                    log_msg_count=1000,
                    batch_size=200,
                    batch_sleep=0.1,
                    keepalive=60,
                    publish_qos=1)
                SUT = create_thread(mock_logger, mock.Mock(), mock_data_queue,
                                    thread_config, config, mock_mqtt_client)

                SUT.run()

                self.assertEqual(mock_mqtt_client.publish.call_count, 2)
                # The metadata goes out after the records, on the same topic.
                metadata_call = mock_mqtt_client.publish.call_args_list[1]
                self.assertEqual(metadata_call[0][0], data['topic'])
                self.assertEqual(json.loads(metadata_call[0][1]),
                                 {'chunk': 1,
                                  'record_count': 1,
                                  'first_timestamp': record['dateTime'],
                                  'last_timestamp': record['dateTime'],
                                  'final': True,
                                  'has_more': False,
                                  'incomplete': False,
                                  'responder_version': user.mqttreplicate.VERSION})
                self.assertEqual(metadata_call[1]['properties'].UserProperty,
                                 [('data_binding', data['data_binding']),
                                  ('message_type', 'metadata')])
                # A record never carries a message_type.
                self.assertEqual(mock_mqtt_client.publish.call_args_list[0][1]['properties'],
                                 data['properties'])

    def test_respond_metadata_reports_a_truncated_response(self):
        metadata, client = respond({'metadata': 'true', 'limit': '2'},
                                   [{'dateTime': index} for index in range(3)])

        # Two records, then the metadata saying more are waiting.
        self.assertEqual(client.publish.call_count, 3)
        self.assertEqual(metadata[0]['record_count'], 2)
        self.assertEqual(metadata[0]['last_timestamp'], 1)
        self.assertTrue(metadata[0]['has_more'])
        self.assertTrue(metadata[0]['final'])

    def test_respond_sends_a_checkpoint_every_chunk(self):
        metadata, client = respond({'metadata': 'true', 'chunk': '2'},
                                   [{'dateTime': index} for index in range(5)])

        # Five records, two checkpoints, and the final message.
        self.assertEqual(client.publish.call_count, 8)
        self.assertEqual([(m['chunk'], m['record_count'], m['final'], m['has_more'])
                          for m in metadata],
                         [(1, 2, False, False), (2, 2, False, False), (3, 1, True, False)])

    def test_respond_raises_a_small_chunk_to_the_batch_size(self):
        metadata, _ = respond({'metadata': 'true', 'chunk': '1'},
                              [{'dateTime': index} for index in range(7)], batch_size=3)

        self.assertEqual([(m['chunk'], m['record_count'], m['final']) for m in metadata],
                         [(1, 3, False), (2, 3, False), (3, 1, True)])

    def test_respond_does_not_send_an_empty_final_metadata(self):
        metadata, _ = respond({'metadata': 'true', 'chunk': '2'},
                              [{'dateTime': index} for index in range(4)])

        # The last chunk is reported as final, not as a checkpoint plus an empty end.
        self.assertEqual([(m['chunk'], m['record_count'], m['final']) for m in metadata],
                         [(1, 2, False), (2, 2, True)])

    def test_respond_sends_no_checkpoints_without_the_metadata_request(self):
        metadata, client = respond({'chunk': '2'},
                                   [{'dateTime': index} for index in range(5)])

        self.assertEqual(client.publish.call_count, 5)
        self.assertEqual(metadata, [])

    def test_respond_includes_the_timestamps_when_requested(self):
        metadata, _ = respond({'metadata': 'true', 'chunk': '2', 'timestamps': 'true'},
                              [{'dateTime': index} for index in range(5)])

        self.assertEqual([m['timestamps'] for m in metadata], [[0, 1], [2, 3], [4]])

    def test_respond_omits_the_timestamps_by_default(self):
        metadata, _ = respond({'metadata': 'true'}, [{'dateTime': index} for index in range(2)])

        self.assertNotIn('timestamps', metadata[0])

    def test_respond_includes_the_total_when_requested(self):
        metadata, client = respond({'metadata': 'true', 'total': 'true', 'limit': '2'},
                                   [{'dateTime': index} for index in range(5)], range_count=5)

        # An opening metadata message carries the total before any record is published.
        self.assertEqual(metadata[0]['total_count'], 5)
        self.assertEqual(metadata[0]['record_count'], 0)
        self.assertFalse(metadata[0]['final'])
        self.assertEqual(json.loads(client.publish.call_args_list[0][0][1]),
                         metadata[0])
        # The count covers the request's range, including the records beyond the window.
        self.assertEqual(metadata[1]['total_count'], 5)
        self.assertEqual(metadata[1]['record_count'], 2)
        self.assertTrue(metadata[1]['has_more'])

    def test_respond_omits_the_total_without_the_request(self):
        metadata, _ = respond({'metadata': 'true'},
                              [{'dateTime': index} for index in range(2)])

        self.assertNotIn('total_count', metadata[0])

    def test_count_range_counts_the_request_range(self):
        summary, db_manager, _, _ = publish_records(
            {'metadata': 'true', 'total': 'true', 'end_timestamp': '1700000600'},
            [{'dateTime': 1}], range_count=1)
        self.assertEqual(summary.range_count, 1)
        db_manager.getSql.assert_called_once_with(
            'SELECT COUNT(*) FROM archive WHERE dateTime > ? AND dateTime <= ?',
            (0, 1700000600))

    def test_count_range_has_no_upper_bound_without_an_end_timestamp(self):
        _, db_manager, _, _ = publish_records(
            {'metadata': 'true', 'total': 'true'}, [{'dateTime': 1}], range_count=1)
        db_manager.getSql.assert_called_once_with(
            'SELECT COUNT(*) FROM archive WHERE dateTime > ?', (0,))

    def test_total_requested_reads_the_request_option(self):
        self.assertFalse(user.mqttreplicate.MQTTResponderThread._total_requested({}))
        self.assertFalse(user.mqttreplicate.MQTTResponderThread._total_requested(
            {'options': {'total': 'false'}}))
        self.assertTrue(user.mqttreplicate.MQTTResponderThread._total_requested(
            {'options': {'total': 'true'}}))

    def test_respond_retries_a_refused_publish(self):
        metadata, client = respond({'metadata': 'true'}, [{'dateTime': 1}],
                                   publish_results=[mock.Mock(rc=4),
                                                    mock.Mock(rc=0),
                                                    mock.Mock(rc=0)])

        # The record was refused once, retried, then the response was ended.
        self.assertEqual(client.publish.call_count, 3)
        self.assertEqual(metadata[0]['record_count'], 1)
        self.assertFalse(metadata[0]['incomplete'])

    def test_respond_reports_a_response_it_could_not_publish(self):
        attempts = user.mqttreplicate.PUBLISH_ATTEMPTS
        publish_results = [mock.Mock(rc=4)] * attempts + [mock.Mock(rc=0)]
        metadata, client = respond({'metadata': 'true'},
                                   [{'dateTime': 1}, {'dateTime': 2}],
                                   publish_results=publish_results)

        # One record attempted every allowed time, then the metadata that says why.
        self.assertEqual(client.publish.call_count, attempts + 1)
        self.assertEqual(metadata[0]['record_count'], 0)
        self.assertTrue(metadata[0]['incomplete'])
        self.assertEqual(metadata[0]['error'], f'publish refused after {attempts} attempts')

    def test_run_does_not_stop_the_thread_for_an_incomplete_response(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                mock_db_manager = mock.Mock()
                mock_manager.open_manager.return_value = mock_db_manager
                mock_db_manager.genBatchRecords.return_value = [{'dateTime': 1}]

                data = {
                    'topic': helpers.random_string(),
                    'data_binding': f'{instance_name}/{binding_name}',
                    'properties': helpers.random_string(),
                    'start_timestamp': 0,
                    'options': {'metadata': 'true'},
                }
                mock_data_queue = mock.Mock()
                mock_data_queue.get.side_effect = [data, None]

                mock_mqtt_client = mock.Mock()
                mock_mqtt_client.publish.side_effect = (
                    [mock.Mock(rc=4)] * user.mqttreplicate.PUBLISH_ATTEMPTS + [mock.Mock(rc=0)])

                mock_thread_error = mock.Mock()
                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name, batch_size=200, batch_sleep=0,
                    log_msg_count=1000, keepalive=60, publish_qos=1)
                SUT = create_thread(mock_logger, mock_thread_error, mock_data_queue,
                                    thread_config, config, mock_mqtt_client)

                SUT.run()

                # An incomplete response is reported, not treated as a thread failure.
                mock_thread_error.set.assert_not_called()

    def test_metadata_requested_reads_the_request_option(self):
        self.assertFalse(user.mqttreplicate.MQTTResponderThread._metadata_requested({}))
        self.assertFalse(user.mqttreplicate.MQTTResponderThread._metadata_requested(
            {'options': {'metadata': 'false'}}))
        self.assertTrue(user.mqttreplicate.MQTTResponderThread._metadata_requested(
            {'options': {'metadata': 'true'}}))

    def test_run_publish_error_is_logged(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                mock_db_manager = mock.Mock()
                mock_manager.open_manager.return_value = mock_db_manager
                mock_db_manager.genBatchRecords.return_value = [{'dateTime': 1700000000}]

                data = {
                    'topic': helpers.random_string(),
                    'data_binding': f'{instance_name}/{binding_name}',
                    'properties': helpers.random_string(),
                    'start_timestamp': helpers.random_string()
                }
                mock_data_queue = mock.Mock()
                mock_data_queue.get.side_effect = [data, None]

                mock_mqtt_client = mock.Mock()
                mock_mqtt_client.publish.return_value = mock.Mock(rc=4)

                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name,
                    log_msg_count=1000,
                    batch_size=200,
                    batch_sleep=0.1,
                    keepalive=60,
                    publish_qos=1)
                SUT = create_thread(mock_logger, mock.Mock(), mock_data_queue,
                                    thread_config, config, mock_mqtt_client)

                SUT.run()

                # A refused publish is logged and is not tracked as in flight.
                self.assertIn('Error 4', mock_logger.error.call_args[0][1])
                self.assertFalse(SUT.inflight.inflight)

    def test_run_publish_wait_timeout(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()

        keepalive = 10

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                with mock.patch('user.mqttreplicate.time') as mock_time:
                    # The flush sets its deadline from the first call, then finds
                    # the wait has already passed it on the second.
                    mock_time.time.side_effect = [100, 100 + keepalive + 1]

                    mock_db_manager = mock.Mock()
                    mock_manager.open_manager.return_value = mock_db_manager
                    mock_db_manager.genBatchRecords.return_value = [{'dateTime': 1700000000}]

                    data = {
                        'topic': helpers.random_string(),
                        'data_binding': f'{instance_name}/{binding_name}',
                        'properties': helpers.random_string(),
                        'start_timestamp': helpers.random_string()
                    }
                    mock_data_queue = mock.Mock()
                    mock_data_queue.get.side_effect = [data, None]

                    mock_mqtt_client = mock.Mock()
                    mock_mqtt_client.publish.return_value = mock.Mock(rc=0)

                    thread_config = user.mqttreplicate.MQTTResponderConfig(
                        instance_name=instance_name,
                        log_msg_count=1000,
                        batch_size=200,
                        batch_sleep=0.1,
                        keepalive=keepalive,
                        publish_qos=1)
                    SUT = create_thread(mock_logger, mock.Mock(), mock_data_queue,
                                        thread_config, config, mock_mqtt_client)

                    SUT.run()

                    # The wait gives up after the keepalive, logs, and clears the window.
                    self.assertEqual(mock_logger.error.call_count, 1)
                    self.assertIn(f'Timed out after {keepalive} seconds',
                                  mock_logger.error.call_args[0][1])
                    self.assertFalse(SUT.inflight.inflight)
                    mock_db_manager.close.assert_called_once()

    def test_run_has_exception(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager') as mock_manager:
                mock_db_manager = mock.Mock()
                mock_manager.open_manager.return_value = mock_db_manager
                mock_db_manager.genBatchRecords.return_value = [{'dateTime': 1700000000}]

                mock_mqtt_client = mock.Mock()
                mock_mqtt_client.publish.side_effect = Exception()

                mock_thread_error = mock.Mock()

                data = {
                    'topic': helpers.random_string(),
                    'data_binding': f'{instance_name}/{binding_name}',
                    'properties': helpers.random_string(),
                    'start_timestamp': helpers.random_string()
                }
                mock_data_queue = mock.Mock()
                mock_data_queue.get.side_effect = [data]

                thread_config = user.mqttreplicate.MQTTResponderConfig(instance_name=instance_name)
                SUT = create_thread(mock_logger, mock_thread_error, mock_data_queue,
                                    thread_config, config, mock_mqtt_client)

                SUT.run()

                mock_manager.open_manager.assert_called_once()
                self.assertEqual(mock_logger.error.call_count, 2)
                # The failure must be signaled through the shared thread_error event.
                mock_thread_error.set.assert_called_once_with()
                mock_db_manager.close.assert_called_once()

    def test_track_inflight_is_unbounded_without_a_limit(self):
        mock_logger = mock.Mock()
        config, instance_name, _ = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager'):
                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name,
                    keepalive=random.randint(1, 99))
                SUT = create_thread(mock_logger, None, None, thread_config, config, mock.Mock())

        first = mock.Mock()
        first.mid = 1
        first.is_published.return_value = False
        second = mock.Mock()
        second.mid = 2
        second.is_published.return_value = False

        SUT._track_inflight(first)
        SUT._track_inflight(second)
        self.assertEqual(list(SUT.inflight.inflight.values()), [first, second])
        # No limit: waiting happens at the batch boundary instead.
        first.wait_for_publish.assert_not_called()

    def test_track_inflight_waits_for_the_oldest_when_the_window_is_full(self):
        mock_logger = mock.Mock()
        config, instance_name, _ = create_responder_thread_config_dict()
        keepalive = random.randint(1, 99)

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager'):
                thread_config = user.mqttreplicate.MQTTResponderConfig(
                    instance_name=instance_name,
                    keepalive=keepalive,
                    inflight_limit=1)
                SUT = create_thread(mock_logger, None, None, thread_config, config, mock.Mock())

        first = mock.Mock()
        first.mid = 1
        first.is_published.return_value = False
        second = mock.Mock()
        second.mid = 2
        second.is_published.return_value = False

        SUT._track_inflight(first)
        SUT._track_inflight(second)

        # The second publish fills the window, so paho has to confirm the first.
        first.wait_for_publish.assert_called_once_with(keepalive)
        self.assertEqual(list(SUT.inflight.inflight.values()), [second])

    def test_prune_inflight_drops_published_messages(self):
        mock_logger = mock.Mock()
        config, instance_name, _ = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager'):
                thread_config = user.mqttreplicate.MQTTResponderConfig(instance_name=instance_name)
                SUT = create_thread(mock_logger, None, None, thread_config, config, mock.Mock())

        published = mock.Mock()
        published.mid = 1
        published.is_published.return_value = True
        pending = mock.Mock()
        pending.mid = 2
        pending.is_published.return_value = False
        SUT.inflight.inflight = {1: published, 2: pending}

        SUT.inflight.prune()

        self.assertEqual(list(SUT.inflight.inflight.values()), [pending])

    def test_prune_inflight_drops_messages_that_cannot_be_checked(self):
        mock_logger = mock.Mock()
        config, instance_name, _ = create_responder_thread_config_dict()

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager'):
                thread_config = user.mqttreplicate.MQTTResponderConfig(instance_name=instance_name)
                SUT = create_thread(mock_logger, None, None, thread_config, config, mock.Mock())

        failed = mock.Mock()
        failed.mid = 1
        failed.is_published.side_effect = ValueError()
        SUT.inflight.inflight = {1: failed}

        SUT.inflight.prune()

        self.assertFalse(SUT.inflight.inflight)

    def test_publish_records_drains_each_batch_and_sleeps(self):
        mock_logger = mock.Mock()
        config, instance_name, binding_name = create_responder_thread_config_dict()
        data = {
            'topic': helpers.random_string(),
            'data_binding': f'{instance_name}/{binding_name}',
            'properties': None,
            'start_timestamp': 0,
        }
        thread_config = user.mqttreplicate.MQTTResponderConfig(
            instance_name=instance_name, batch_size=2, batch_sleep=0.5,
            log_msg_count=1000, keepalive=60, publish_qos=1)

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager'):
                with mock.patch('user.mqttreplicate.time') as mock_time:
                    mock_time.time.return_value = 100
                    db_manager = mock.Mock()
                    db_manager.genBatchRecords.return_value = [{'dateTime': i} for i in range(5)]
                    client = mock.Mock()
                    message_info = mock.Mock(rc=0, mid=1)
                    client.publish.return_value = message_info
                    SUT = create_thread(mock_logger, mock.Mock(), mock.Mock(), thread_config, config, client)
                    SUT.data_bindings[data['data_binding']]['dbmanager'] = db_manager

                    summary = SUT._publish_records(data)
                    self.assertEqual(summary.record_count, 5)
                    self.assertEqual(summary.first_timestamp, 0)
                    self.assertEqual(summary.last_timestamp, 4)
                    self.assertEqual(client.publish.call_count, 5)
                    # Two full batches, each drained and paced before the next.
                    self.assertEqual(message_info.wait_for_publish.call_count, 2)
                    self.assertEqual(mock_time.sleep.call_count, 2)
                    mock_time.sleep.assert_called_with(0.5)
                    # The last, partial batch is drained by _respond, not here.
                    self.assertEqual(list(SUT.inflight.inflight.values()), [message_info])

    def test_publish_records_summarizes_an_empty_response(self):
        summary, _, client, _ = publish_records({}, [])

        self.assertEqual(summary.record_count, 0)
        self.assertIsNone(summary.first_timestamp)
        self.assertIsNone(summary.last_timestamp)
        self.assertFalse(summary.has_more)
        client.publish.assert_not_called()

    def test_publish_records_forwards_the_end_timestamp(self):
        records = [{'dateTime': index} for index in range(5)]

        # The end timestamp bounds the range, not the response; without a limit the whole
        # range is sent.
        summary, db_manager, client, _ = publish_records({'end_timestamp': '1700000600'}, records)

        db_manager.genBatchRecords.assert_called_once_with(0, 1700000600)
        self.assertEqual(summary.record_count, 5)
        self.assertFalse(summary.has_more)
        self.assertEqual(client.publish.call_count, 5)

    def test_publish_records_still_windows_a_bounded_range(self):
        records = [{'dateTime': index} for index in range(5)]

        # A repair asks for a range and a window; the window must still apply, or the whole
        # gap streams into the broker's queue in one response.
        summary, db_manager, client, _ = publish_records(
            {'end_timestamp': '1700000600', 'limit': '2'}, records)

        db_manager.genBatchRecords.assert_called_once_with(0, 1700000600)
        self.assertEqual(summary.record_count, 2)
        self.assertTrue(summary.has_more)
        self.assertEqual(client.publish.call_count, 2)

    def test_publish_records_stops_at_the_requested_limit(self):
        records = [{'dateTime': index} for index in range(5)]

        summary, db_manager, client, _ = publish_records({'limit': '2'}, records)

        db_manager.genBatchRecords.assert_called_once_with(0, None)
        self.assertEqual(summary.record_count, 2)
        self.assertEqual(summary.last_timestamp, 1)
        # The record that stopped the response proves more are waiting.
        self.assertTrue(summary.has_more)
        self.assertEqual(client.publish.call_count, 2)

    def test_publish_records_stops_at_the_max_limit(self):
        records = [{'dateTime': index} for index in range(5)]

        summary, _, client, _ = publish_records({'limit': '5'}, records, max_limit=1)

        self.assertEqual(summary.record_count, 1)
        self.assertTrue(summary.has_more)
        self.assertEqual(client.publish.call_count, 1)

    def test_publish_records_end_timestamp_still_honours_the_max_limit(self):
        records = [{'dateTime': index} for index in range(5)]

        summary, db_manager, _, _ = publish_records(
            {'end_timestamp': '1700000600'}, records, max_limit=2)

        db_manager.genBatchRecords.assert_called_once_with(0, 1700000600)
        # The end replaces the request's limit, but the responder's cap still applies.
        self.assertEqual(summary.record_count, 2)
        self.assertTrue(summary.has_more)

    def test_publish_records_reports_the_end_of_the_data(self):
        records = [{'dateTime': index} for index in range(5)]

        summary, _, _, _ = publish_records({'limit': '5'}, records)

        # Exactly the limit, with nothing left over, is not a truncated response.
        self.assertEqual(summary.record_count, 5)
        self.assertFalse(summary.has_more)

    def test_publish_records_ignores_an_invalid_limit(self):
        records = [{'dateTime': index} for index in range(5)]

        summary, _, _, logger = publish_records({'limit': 'many'}, records)

        self.assertEqual(summary.record_count, 5)
        self.assertFalse(summary.has_more)
        self.assertIn("Ignoring the 'limit' request option", logger.error.call_args[0][1])

    def test_publish_records_ignores_a_negative_end_timestamp(self):
        records = [{'dateTime': index} for index in range(2)]

        summary, db_manager, _, logger = publish_records({'end_timestamp': '-1'}, records)

        db_manager.genBatchRecords.assert_called_once_with(0, None)
        self.assertEqual(summary.record_count, 2)
        self.assertIn("Ignoring the 'end_timestamp' request option",
                      logger.error.call_args[0][1])

    def test_drain_inflight_waits_within_the_timeout(self):
        mock_logger = mock.Mock()
        config, instance_name, _ = create_responder_thread_config_dict()
        thread_config = user.mqttreplicate.MQTTResponderConfig(instance_name=instance_name, keepalive=60)

        with mock.patch('user.mqttreplicate.threading'):
            with mock.patch('user.mqttreplicate.weewx.manager'):
                SUT = create_thread(mock_logger, mock.Mock(), mock.Mock(), thread_config, config, mock.Mock())

        pending = mock.Mock()
        SUT.inflight.inflight = {1: pending}
        SUT._drain_inflight(2)

        pending.wait_for_publish.assert_called_once()
        self.assertFalse(SUT.inflight.inflight)


if __name__ == '__main__':
    helpers.run_tests()
