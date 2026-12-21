#
#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

import unittest
import mock

import helpers

import user.mqttreplicate


class TestMQTTClient(unittest.TestCase):
    # pylint: disable=protected-access
    @staticmethod
    def _make_client(log_connection=True):
        mock_logger = mock.Mock()

        with mock.patch('user.mqttreplicate.mqttcommon.has_v2_api', return_value=True):
            with mock.patch('user.mqttreplicate.mqttcommon.create_client') as mock_create_client:
                with mock.patch('user.mqttreplicate.mqttcommon.configure_reconnect_delay'):
                    SUT = user.mqttreplicate.MQTTClient(mock_logger, helpers.random_string(), None,
                                                        log_connection=log_connection)

        return SUT, mock_logger, mock_create_client

    def test_the_disconnect_is_always_logged(self):
        SUT, _, mock_create_client = self._make_client()

        # The wrapper is wired even though no consumer registered a handler.
        self.assertEqual(mock_create_client.return_value.on_disconnect, SUT._client_on_disconnect)

    def test_a_connection_is_informational(self):
        SUT, mock_logger, _ = self._make_client()
        SUT.on_connect = mock.Mock()
        reason_code = mock.Mock(value=0, getName=mock.Mock(return_value='Success'))

        SUT._client_on_connect(None, 'userdata', {'session present': 0}, reason_code, None)

        mock_logger.info.assert_any_call(None, "Connected with result code 0, Success.")
        mock_logger.info.assert_any_call(None, "Connection flags: {'session present': 0}.")
        mock_logger.debug.assert_not_called()

    def test_a_per_request_connection_is_quiet(self):
        SUT, mock_logger, _ = self._make_client(log_connection=False)
        SUT.on_connect = mock.Mock()
        reason_code = mock.Mock(value=0, getName=mock.Mock(return_value='Success'))

        SUT._client_on_connect(None, 'userdata', {}, reason_code, None)
        SUT._client_on_disconnect(None, 'userdata', None, reason_code, None)

        mock_logger.info.assert_not_called()
        mock_logger.debug.assert_not_called()

    def test_a_per_request_disconnect_error_is_still_logged(self):
        SUT, mock_logger, _ = self._make_client(log_connection=False)
        reason_code = mock.Mock(value=128, getName=mock.Mock(return_value='Unspecified error'))

        SUT._client_on_disconnect(None, 'userdata', None, reason_code, None)

        mock_logger.error.assert_called_once_with(
            None, "Disconnected with result code 128, Unspecified error.")
        mock_logger.info.assert_not_called()

    def test_the_log_callback_drops_the_client(self):
        SUT, _, _ = self._make_client()
        callback = mock.Mock()
        SUT.on_log = callback

        SUT._client_on_log(None, 'userdata', 'level', 'message')

        callback.assert_called_once_with('userdata', 'level', 'message')

    def test_credentials_are_applied_to_the_client(self):
        SUT, _, _ = self._make_client()

        with mock.patch('user.mqttreplicate.mqttcommon.apply_credentials') as mock_apply_credentials:
            SUT.set_credentials('username', 'password')

            mock_apply_credentials.assert_called_once_with(
                SUT.client, 'username', 'password', username_only=False)

    def test_username_only_credentials_are_applied_to_the_client(self):
        SUT, _, _ = self._make_client()

        with mock.patch('user.mqttreplicate.mqttcommon.apply_credentials') as mock_apply_credentials:
            SUT.set_credentials('username', None, username_only=True)

            mock_apply_credentials.assert_called_once_with(
                SUT.client, 'username', None, username_only=True)

    def test_tls_is_configured_when_enabled(self):
        SUT, _, _ = self._make_client()
        tls = {'enable': 'true', 'ca_certs': '/path/ca_certs'}

        with mock.patch('user.mqttreplicate.mqttcommon.configure_tls') as mock_configure_tls:
            SUT.set_tls(tls)

            mock_configure_tls.assert_called_once_with(SUT.client, tls, format_error=mock.ANY)
            format_error = mock_configure_tls.call_args.kwargs['format_error']
            self.assertEqual(format_error('tls_version', 'bogus'), "Invalid 'tls_version', bogus.")

    def test_tls_defaults_to_enabled_when_the_section_is_present(self):
        SUT, _, _ = self._make_client()

        with mock.patch('user.mqttreplicate.mqttcommon.configure_tls') as mock_configure_tls:
            SUT.set_tls({'ca_certs': '/path/ca_certs'})

            mock_configure_tls.assert_called_once()

    def test_tls_is_skipped_when_disabled(self):
        SUT, _, _ = self._make_client()

        with mock.patch('user.mqttreplicate.mqttcommon.configure_tls') as mock_configure_tls:
            SUT.set_tls({'enable': 'false'})

            mock_configure_tls.assert_not_called()

    def test_tls_is_skipped_when_absent(self):
        SUT, _, _ = self._make_client()

        with mock.patch('user.mqttreplicate.mqttcommon.configure_tls') as mock_configure_tls:
            SUT.set_tls(None)

            mock_configure_tls.assert_not_called()

    def test_the_network_loop_owns_the_connection(self):
        SUT, _, mock_create_client = self._make_client()

        with mock.patch('user.mqttreplicate.mqttcommon.connect_async') as mock_connect_async:
            SUT.connect_async('localhost', 1883, 60)

            mock_connect_async.assert_called_once_with(SUT.client,
                                                       user.mqttreplicate.mqttcommon.API_V2_MQTT5,
                                                       host='localhost',
                                                       port=1883,
                                                       keepalive=60,
                                                       clean_start=True)

        SUT.loop_start()
        mock_create_client.return_value.loop_start.assert_called_once_with()

        SUT.loop_stop()
        mock_create_client.return_value.loop_stop.assert_called_once_with()

    def test_a_requested_disconnect_is_informational(self):
        SUT, mock_logger, _ = self._make_client()
        reason_code = mock.Mock(value=0, getName=mock.Mock(return_value='Normal disconnection'))

        SUT._client_on_disconnect(None, None, None, reason_code, None)

        mock_logger.info.assert_called_once_with(None, "Disconnected with result code 0, Normal disconnection.")
        mock_logger.error.assert_not_called()

    def test_an_unexpected_disconnect_is_an_error(self):
        SUT, mock_logger, _ = self._make_client()
        reason_code = mock.Mock(value=128, getName=mock.Mock(return_value='Unspecified error'))
        SUT.on_disconnect = mock.Mock()

        SUT._client_on_disconnect(None, 'userdata', None, reason_code, None)

        mock_logger.error.assert_called_once_with(
            None, "Disconnected with result code 128, Unspecified error.")
        mock_logger.info.assert_not_called()
        # A registered handler still receives the normalized result code.
        SUT.on_disconnect.assert_called_once_with('userdata', 128)

    def test_pending_writes_are_quiet_immediately(self):
        SUT, _, _ = self._make_client()
        SUT.client.want_write.return_value = False

        with mock.patch('user.mqttreplicate.time') as mock_time:
            self.assertTrue(SUT.wait_for_pending_writes(2))

        mock_time.sleep.assert_not_called()

    def test_pending_writes_wait_for_the_queue_to_empty(self):
        SUT, _, _ = self._make_client()
        SUT.client.want_write.side_effect = [True, True, False]

        with mock.patch('user.mqttreplicate.time') as mock_time:
            mock_time.time.return_value = 100
            self.assertTrue(SUT.wait_for_pending_writes(2))

        self.assertEqual(mock_time.sleep.call_count, 2)

    def test_pending_writes_give_up_at_the_deadline(self):
        SUT, _, _ = self._make_client()
        SUT.client.want_write.return_value = True

        with mock.patch('user.mqttreplicate.time') as mock_time:
            # The first check is already past the deadline.
            mock_time.time.side_effect = [100, 200]
            self.assertFalse(SUT.wait_for_pending_writes(2))

        mock_time.sleep.assert_not_called()


if __name__ == '__main__':
    helpers.run_tests()
