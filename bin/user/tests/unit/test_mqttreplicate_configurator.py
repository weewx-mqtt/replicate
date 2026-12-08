#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import argparse
import configobj
import contextlib
import io
import os
import tempfile
import unittest

import mock

import helpers

import user.mqttreplicate


CLEAN_SECTION = '[MQTTReplicate]\n    driver = user.mqttreplicate\n'


def parse_args_expect_error(test_case, argv, expected_stderr):
    """ Parse argv and assert the expected argparse failure. """
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        with test_case.assertRaises(SystemExit) as error:
            user.mqttreplicate.build_parser().parse_args(argv)

    test_case.assertEqual(error.exception.code, 2)
    test_case.assertIn(expected_stderr, stderr.getvalue())


class TestBuildParser(unittest.TestCase):
    def test_configure_uses_the_conf_flag_name(self):
        options = user.mqttreplicate.build_parser().parse_args(
            ['configure', '--conf', 'weewx.conf', '--validate'])

        self.assertEqual(options.command, 'configure')
        self.assertEqual(options.conf, 'weewx.conf')

    def test_configure_does_not_accept_the_config_flag_name(self):
        parse_args_expect_error(self, ['configure', '--config', 'weewx.conf'],
                                'unrecognized arguments: --config')

    def test_configure_accepts_enable(self):
        options = user.mqttreplicate.build_parser().parse_args(
            ['configure', '--conf', 'weewx.conf', '--enable', 'true'])

        self.assertEqual(options.enable, 'true')

    def test_configure_create_example_needs_no_conf(self):
        options = user.mqttreplicate.build_parser().parse_args(
            ['configure', '--create-example', 'example.conf'])

        self.assertIsNone(options.conf)

    def test_request_still_parses(self):
        options = user.mqttreplicate.build_parser().parse_args(
            ['request', '--conf', 'weewx.conf'])

        self.assertEqual(options.command, 'request')


class TestConfiguratorInput(unittest.TestCase):
    def _error_message(self, options):
        parser = mock.Mock()
        parser.error = mock.Mock(side_effect=Exception('done'))

        with self.assertRaises(Exception):
            user.mqttreplicate.Configurator(parser, options)

        return parser.error.call_args[0][0]

    def test_validate_requires_the_conf(self):
        options = argparse.Namespace(validate=True, create_example=None, print_configspec=None, conf=None)

        self.assertEqual(self._error_message(options), "'--conf' is required for this action.")

    def test_enable_requires_the_conf(self):
        options = argparse.Namespace(validate=None, create_example=None, print_configspec=None, enable='true', conf=None)

        self.assertEqual(self._error_message(options), "'--conf' is required for this action.")

    def test_create_example_does_not_require_the_conf(self):
        options = argparse.Namespace(validate=None, create_example='example.conf',
                                     print_configspec=None, conf=None)
        parser = mock.Mock()

        _ = user.mqttreplicate.Configurator(parser, options)

        parser.error.assert_not_called()

    def test_print_configspec_does_not_require_the_conf(self):
        options = argparse.Namespace(validate=None, create_example=None,
                                     print_configspec='spec.conf', conf=None)
        parser = mock.Mock()

        _ = user.mqttreplicate.Configurator(parser, options)

        parser.error.assert_not_called()


class ValidationHelpers(unittest.TestCase):
    """ Shared temp-file and validate helpers for the configurator tests. """

    # pylint: disable=consider-using-with

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.parser = user.mqttreplicate.build_parser()

    def _write(self, name, contents):
        path = os.path.join(self.tmp_dir.name, name)
        with open(path, 'w', encoding='utf-8') as file_object:
            file_object.write(contents)
        return path

    def _validate(self, contents):
        options = self.parser.parse_args(
            ['configure', '--conf', self._write('weewx.conf', contents), '--validate'])
        out = io.StringIO()
        err = io.StringIO()

        configurator = user.mqttreplicate.Configurator(self.parser, options)
        return configurator.run(out=out, err=err), out.getvalue(), err.getvalue()


class TestValidate(ValidationHelpers):
    def test_clean_section(self):
        return_code, out, err = self._validate(CLEAN_SECTION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_unknown_option(self):
        return_code, out, _ = self._validate('[MQTTReplicate]\n    bogus = 1\n')

        self.assertEqual(return_code, 1)
        self.assertIn('Unknown option, MQTTReplicate-bogus.', out)

    def test_unknown_nested_option(self):
        return_code, out, _ = self._validate(
            '[MQTTReplicate]\n'
            '    [[Requester]]\n'
            '        [[[weather]]]\n'
            '            [[[[wx_binding]]]]\n'
            '                bogus = 1\n')

        self.assertEqual(return_code, 1)
        self.assertIn('Unknown option, MQTTReplicate-Requester-weather-wx_binding-bogus.', out)

    def test_sentinel_value(self):
        return_code, out, _ = self._validate(
            '[MQTTReplicate]\n'
            '    [[Requester]]\n'
            '        loop_interval = REPLACE_ME\n')

        self.assertEqual(return_code, 1)
        self.assertIn('A value is required for MQTTReplicate-Requester-loop_interval.', out)

    def test_deprecated_option_is_a_warning(self):
        return_code, out, err = self._validate('[MQTTReplicate]\n    [[Requester]]\n        enable = false\n')

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertIn("'enable' is not used by the requester", err)

    def test_missing_section(self):
        stderr = io.StringIO()

        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as error:
                self._validate('[OtherSection]\n    keep = me\n')

        self.assertEqual(error.exception.code, 2)
        self.assertIn("Section 'MQTTReplicate' not found", stderr.getvalue())

    def test_top_level_fragment(self):
        options = self.parser.parse_args(
            ['configure', '--conf', self._write('fragment.conf', '[fragment]\n    driver = user.mqttreplicate\n'),
             '--top-level', '--validate'])

        configurator = user.mqttreplicate.Configurator(self.parser, options)

        self.assertEqual(configurator.run(out=io.StringIO()), 0)


class TestActions(unittest.TestCase):
    # pylint: disable=consider-using-with

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.parser = user.mqttreplicate.build_parser()

    def _path(self, name):
        return os.path.join(self.tmp_dir.name, name)

    def _write(self, name, contents):
        path = self._path(name)
        with open(path, 'w', encoding='utf-8') as file_object:
            file_object.write(contents)
        return path

    def test_create_example_generates_from_the_spec(self):
        options = self.parser.parse_args(['configure', '--create-example', self._path('example.conf')])

        self.assertEqual(user.mqttreplicate.Configurator(self.parser, options).run(), 0)

        example = configobj.ConfigObj(self._path('example.conf'), encoding='utf-8')
        self.assertIn('MQTTReplicate', example)
        self.assertIn('Requester', example['MQTTReplicate'])
        self.assertIn('Responder', example['MQTTReplicate'])
        self.assertIn('REPLACE_ME', example['MQTTReplicate']['Requester'])
        with open(self._path('example.conf'), encoding='utf-8') as file_object:
            contents = file_object.read()
        self.assertIn('# This is an example configuration for MQTTReplicate', contents)
        self.assertIn('# The number of catchup records in a batch.', contents)

    def test_print_configspec_writes_the_spec(self):
        options = self.parser.parse_args(['configure', '--print-configspec', self._path('spec.conf')])

        self.assertEqual(user.mqttreplicate.Configurator(self.parser, options).run(), 0)

        with open(self._path('spec.conf'), encoding='utf-8') as file_object:
            contents = file_object.read()
        self.assertIn('REPLACE_ME', contents)
        self.assertNotIn('This is an example configuration', contents)

    def test_export_writes_only_the_section(self):
        conf_path = self._write('weewx.conf', CLEAN_SECTION + '\n[OtherSection]\n    keep = me\n')
        options = self.parser.parse_args(
            ['configure', '--conf', conf_path, '--export', self._path('exported.conf')])

        self.assertEqual(user.mqttreplicate.Configurator(self.parser, options).run(), 0)

        exported = configobj.ConfigObj(self._path('exported.conf'), encoding='utf-8')
        self.assertEqual(exported.sections, ['MQTTReplicate'])

    def test_enable_writes_the_responder_section(self):
        conf_path = self._write('weewx.conf', CLEAN_SECTION + '\n    [[Responder]]\n        enable = false\n')
        options = self.parser.parse_args(
            ['configure', '--conf', conf_path, '--enable', 'true', '--no-backup'])

        self.assertEqual(user.mqttreplicate.Configurator(self.parser, options).run(), 0)

        written = configobj.ConfigObj(conf_path, encoding='utf-8')
        self.assertTrue(written['MQTTReplicate']['Responder']['enable'])
        self.assertNotIn('enable', written['MQTTReplicate'])

    def test_enable_creates_the_responder_section(self):
        conf_path = self._write('weewx.conf', CLEAN_SECTION)
        options = self.parser.parse_args(
            ['configure', '--conf', conf_path, '--enable', 'false', '--no-backup'])

        self.assertEqual(user.mqttreplicate.Configurator(self.parser, options).run(), 0)

        written = configobj.ConfigObj(conf_path, encoding='utf-8')
        self.assertEqual(written['MQTTReplicate']['Responder']['enable'], 'False')

    def test_enable_cannot_be_combined_with_validate(self):
        options = self.parser.parse_args(
            ['configure', '--conf', 'weewx.conf', '--enable', 'true', '--validate'])
        parser = mock.Mock()
        parser.error = mock.Mock(side_effect=Exception('done'))

        with self.assertRaises(Exception):
            user.mqttreplicate.Configurator(parser, options)

        self.assertEqual(parser.error.call_args[0][0], "'--enable' is mutually exclusive with '--validate'.")


class TestRun(unittest.TestCase):
    # pylint: disable=consider-using-with

    def test_configure_dispatches_to_the_configurator(self):
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        conf_path = os.path.join(tmp_dir.name, 'weewx.conf')
        with open(conf_path, 'w', encoding='utf-8') as file_object:
            file_object.write(CLEAN_SECTION)
        options = user.mqttreplicate.build_parser().parse_args(
            ['configure', '--conf', conf_path, '--validate'])

        self.assertEqual(user.mqttreplicate.run(options, out=io.StringIO(), err=io.StringIO()), 0)

    def test_main_runs_the_selected_command(self):
        example_path = os.path.join(tempfile.mkdtemp(), 'example.conf')

        self.assertEqual(user.mqttreplicate.main(['configure', '--create-example', example_path]), 0)
        self.assertTrue(os.path.exists(example_path))


if __name__ == '__main__':
    helpers.run_tests()
