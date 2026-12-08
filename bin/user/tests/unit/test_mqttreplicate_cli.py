#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=wrong-import-order
# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import contextlib
import io
import unittest
from types import SimpleNamespace

import mock

import helpers

import user.mqttreplicate


class TestBuildParser(unittest.TestCase):
    def test_request(self):
        options = user.mqttreplicate.build_parser().parse_args(['request', '--conf', 'weewx.conf'])

        self.assertEqual(options.command, 'request')
        self.assertEqual(options.conf, 'weewx.conf')
        self.assertIsNone(options.timestamp)

    def test_request_timestamp(self):
        options = user.mqttreplicate.build_parser().parse_args(
            ['request', '--conf', 'weewx.conf', '--timestamp', '1700000000'])

        self.assertEqual(options.timestamp, 1700000000)

    def test_respond(self):
        options = user.mqttreplicate.build_parser().parse_args(['respond', '--conf', 'weewx.conf'])

        self.assertEqual(options.command, 'respond')
        self.assertEqual(options.conf, 'weewx.conf')

    def test_respond_requires_the_config(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                user.mqttreplicate.build_parser().parse_args(['respond'])

        self.assertEqual(error.exception.code, 2)

    def test_an_unknown_command_is_an_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                user.mqttreplicate.build_parser().parse_args(['bogus'])

        self.assertEqual(error.exception.code, 2)

    def test_version(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with self.assertRaises(SystemExit) as error:
                user.mqttreplicate.build_parser().parse_args(['--version'])

        self.assertEqual(error.exception.code, 0)
        self.assertIn(user.mqttreplicate.VERSION, stdout.getvalue())


class TestRun(unittest.TestCase):
    def test_no_command_prints_help(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(user.mqttreplicate.main([]), 0)

        self.assertIn('usage:', stdout.getvalue())

    def test_request_dispatches(self):
        options = SimpleNamespace(command='request', conf='weewx.conf')
        config_dict = {'MQTTReplicate': {}}
        stdout = io.StringIO()
        with mock.patch.object(user.mqttreplicate, '_read_config', return_value=config_dict) as read_config:
            with mock.patch.object(user.mqttreplicate, '_run_request') as run_request:
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(user.mqttreplicate.run(options), 0)

        read_config.assert_called_once_with(options)
        run_request.assert_called_once_with(config_dict)
        self.assertIn('done', stdout.getvalue())

    def test_respond_dispatches(self):
        options = SimpleNamespace(command='respond', conf='weewx.conf')
        config_dict = {'MQTTReplicate': {}}
        with mock.patch.object(user.mqttreplicate, '_read_config', return_value=config_dict) as read_config:
            with mock.patch.object(user.mqttreplicate, '_run_respond') as run_respond:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(user.mqttreplicate.run(options), 0)

        read_config.assert_called_once_with(options)
        run_respond.assert_called_once_with(config_dict)


if __name__ == '__main__':
    helpers.run_tests()
