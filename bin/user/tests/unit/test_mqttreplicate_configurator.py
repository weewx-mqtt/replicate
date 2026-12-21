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


VALID_SECTION = '''\
[MQTTReplicate]
    driver = user.mqttreplicate
    [[Requester]]
        [[[weather]]]
            [[[[wx_binding]]]]
                type = main
                secondary_data_binding = wx_binding
    [[Responder]]
        enable = false
'''

DATA_BINDINGS = '''
[DataBindings]
    [[wx_binding]]
        database = wx
'''

CLEAN_SECTION = VALID_SECTION + DATA_BINDINGS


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

    def _validate_file(self, path):
        options = self.parser.parse_args(['configure', '--conf', path, '--validate'])
        out = io.StringIO()
        err = io.StringIO()

        configurator = user.mqttreplicate.Configurator(self.parser, options)
        return configurator.run(out=out, err=err), out.getvalue(), err.getvalue()

    def _validate(self, contents):
        return self._validate_file(self._write('weewx.conf', contents))

    def _config(self, requester=..., responder=..., station=None, data_bindings=None):
        config = configobj.ConfigObj()
        stanza = {'driver': 'user.mqttreplicate'}
        if requester is not ...:
            stanza['Requester'] = requester
        if responder is not ...:
            stanza['Responder'] = responder
        config['MQTTReplicate'] = stanza
        config['DataBindings'] = {'wx_binding': {'database': 'wx'}} if data_bindings is None else data_bindings
        if station is not None:
            config['Station'] = station

        path = os.path.join(self.tmp_dir.name, 'semantics.conf')
        config.filename = path
        config.write()
        return self._validate_file(path)

    @staticmethod
    def _main(secondary='wx_binding'):
        return {'wx_binding': {'type': 'main', 'secondary_data_binding': secondary}}

    @staticmethod
    def _secondary(secondary='wx_binding'):
        return {'wx_binding': {'secondary_data_binding': secondary}}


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
        contents = VALID_SECTION.replace('    [[Requester]]\n',
                                         '    [[Requester]]\n        enable = false\n') + DATA_BINDINGS
        return_code, out, err = self._validate(contents)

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
        fragment = self._write('fragment.conf', VALID_SECTION.replace('[MQTTReplicate]', '[fragment]'))
        options = self.parser.parse_args(['configure', '--conf', fragment, '--top-level', '--validate'])

        configurator = user.mqttreplicate.Configurator(self.parser, options)

        self.assertEqual(configurator.run(out=io.StringIO()), 0)


class TestValidateSemantics(ValidationHelpers):
    """ Drive validate_semantics through the configurator, as --validate does. """

    def test_a_valid_requester_and_disabled_responder(self):
        return_code, out, err = self._config(requester={'weather': self._main()}, responder={'enable': 'false'})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_the_requester_tls_subsection_is_not_an_instance(self):
        return_code, out, err = self._config(
            requester={'tls': {'enable': 'false'}, 'weather': self._main()},
            responder={'enable': 'false'})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_the_responder_tls_subsection_is_not_an_instance(self):
        responder = {'enable': 'true', 'tls': {'enable': 'false'},
                     'weather': {'wx_binding': {'type': 'main'}}}

        return_code, out, err = self._config(requester={'weather': self._main()}, responder=responder)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_the_requester_section_is_required(self):
        return_code, out, _ = self._config(requester=..., responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn('The [[Requester]] section is required.', out)

    def test_the_requester_needs_an_instance(self):
        return_code, out, _ = self._config(requester={}, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn('The [[Requester]] section must have at least one instance.', out)

    def test_the_requester_instance_needs_a_binding(self):
        return_code, out, _ = self._config(requester={'weather': {}}, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] instance 'weather' must have at least one binding.", out)

    def test_the_requester_binding_needs_a_secondary_data_binding(self):
        return_code, out, _ = self._config(
            requester={'weather': {'wx_binding': {'type': 'main'}}}, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn('A value is required for MQTTReplicate-Requester-weather-wx_binding-secondary_data_binding.', out)

    def test_the_requester_needs_one_main_binding(self):
        return_code, out, _ = self._config(requester={'weather': self._secondary()}, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] section must have exactly one 'main' data binding; found 0.", out)

    def test_the_requester_cannot_have_two_main_bindings(self):
        requester = {'one': self._main(), 'two': self._main()}

        return_code, out, _ = self._config(requester=requester, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] section must have exactly one 'main' data binding; found 2.", out)

    def test_the_requester_rejects_an_unknown_binding_type(self):
        requester = {'weather': {'wx_binding': {'type': 'primary', 'secondary_data_binding': 'wx_binding'}}}

        return_code, out, _ = self._config(requester=requester, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] binding 'weather/wx_binding' has an invalid 'type' 'primary'", out)

    def test_the_requester_secondary_data_binding_must_resolve(self):
        return_code, out, _ = self._config(requester={'weather': self._main('nope')}, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The binding 'nope' is not in [DataBindings].", out)

    def test_a_missing_data_binding_is_reported_once(self):
        requester = {'one': self._main('nope'), 'two': self._main('nope')}

        return_code, out, _ = self._config(requester=requester, responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertEqual(out.count("The binding 'nope' is not in [DataBindings]."), 1)

    def test_the_responder_section_is_required(self):
        return_code, out, _ = self._config(requester={'weather': self._main()}, responder=...)

        self.assertEqual(return_code, 1)
        self.assertIn('The [[Responder]] section is required.', out)

    def test_an_enabled_responder_needs_one_instance(self):
        return_code, out, _ = self._config(requester={'weather': self._main()}, responder={'enable': 'true'})

        self.assertEqual(return_code, 1)
        self.assertIn('The [[Responder]] section must have exactly one instance; found 0.', out)

    def test_an_enabled_responder_cannot_have_two_instances(self):
        responder = {'enable': 'true', 'one': {'wx_binding': {'type': 'main'}},
                     'two': {'wx_binding': {'type': 'main'}}}

        return_code, out, _ = self._config(requester={'weather': self._main()}, responder=responder)

        self.assertEqual(return_code, 1)
        self.assertIn('The [[Responder]] section must have exactly one instance; found 2.', out)

    def test_an_enabled_responder_instance_needs_a_binding(self):
        return_code, out, _ = self._config(
            requester={'weather': self._main()}, responder={'enable': 'true', 'weather': {}})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Responder]] instance 'weather' must have at least one binding.", out)

    def test_an_enabled_responder_needs_one_main_binding(self):
        return_code, out, _ = self._config(
            requester={'weather': self._main()},
            responder={'enable': 'true', 'weather': {'wx_binding': {}}})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Responder]] section must have exactly one 'main' data binding; found 0.", out)

    def test_an_enabled_responder_binding_must_resolve(self):
        responder = {'enable': 'true', 'weather': {'missing_binding': {'type': 'main'}}}

        return_code, out, _ = self._config(requester={'weather': self._main()}, responder=responder)

        self.assertEqual(return_code, 1)
        self.assertIn("The binding 'missing_binding' is not in [DataBindings].", out)

    def test_a_disabled_responder_has_no_instance_requirements(self):
        return_code, out, err = self._config(requester={'weather': self._main()}, responder={'enable': 'false'})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_an_absent_enable_counts_as_enabled(self):
        return_code, out, _ = self._config(requester={'weather': self._main()}, responder={})

        self.assertEqual(return_code, 1)
        self.assertIn('The [[Responder]] section must have exactly one instance; found 0.', out)


class TestValidateCredentials(ValidationHelpers):
    """ The username/password pairing check. """

    def test_a_lone_requester_username_is_an_error(self):
        return_code, out, _ = self._config(
            requester={'username': 'user', 'weather': self._main()},
            responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] section must set both 'username' and 'password', or neither.", out)

    def test_a_lone_requester_password_is_an_error(self):
        return_code, out, _ = self._config(
            requester={'password': 'secret', 'weather': self._main()},
            responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] section must set both 'username' and 'password', or neither.", out)

    def test_requester_credentials_form_a_valid_pair(self):
        return_code, out, err = self._config(
            requester={'username': 'user', 'password': 'secret', 'weather': self._main()},
            responder={'enable': 'false'})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_blank_requester_credentials_are_valid(self):
        return_code, out, err = self._config(
            requester={'username': '', 'password': '', 'weather': self._main()},
            responder={'enable': 'false'})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_a_lone_responder_username_is_an_error(self):
        return_code, out, _ = self._config(
            requester={'weather': self._main()},
            responder={'enable': 'true', 'username': 'user', 'weather': {'wx_binding': {'type': 'main'}}})

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Responder]] section must set both 'username' and 'password', or neither.", out)

    def test_requester_username_only_authentication_is_valid(self):
        return_code, out, err = self._config(
            requester={
                'username': 'user',
                'password': '',
                'send_username_without_password': 'true',
                'weather': self._main(),
            },
            responder={'enable': 'false'})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_responder_username_only_authentication_is_valid(self):
        return_code, out, err = self._config(
            requester={'weather': self._main()},
            responder={
                'enable': 'true',
                'username': 'user',
                'send_username_without_password': 'true',
                'weather': {'wx_binding': {'type': 'main'}},
            })

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_username_only_requires_a_nonempty_requester_username(self):
        return_code, out, _ = self._config(
            requester={
                'send_username_without_password': 'true',
                'weather': self._main(),
            },
            responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn('Username-only authentication requires a non-empty username.', out)

    def test_username_only_rejects_a_responder_password_without_echoing_it(self):
        return_code, out, _ = self._config(
            requester={'weather': self._main()},
            responder={
                'enable': 'true',
                'username': 'api-key',
                'password': 'secret-password',
                'send_username_without_password': 'true',
                'weather': {'wx_binding': {'type': 'main'}},
            })

        self.assertEqual(return_code, 1)
        self.assertIn('Username-only authentication cannot use a password.', out)
        self.assertNotIn('secret-password', out)

    def test_username_only_rejects_an_invalid_flag(self):
        return_code, out, _ = self._config(
            requester={
                'username': 'user',
                'send_username_without_password': 'maybe',
                'weather': self._main(),
            },
            responder={'enable': 'false'})

        self.assertEqual(return_code, 1)
        self.assertIn("Invalid 'send_username_without_password' option for [[Requester]]", out)


class TestValidateCrossSide(ValidationHelpers):
    """ The conditional requester/responder parity check. """

    ACTIVE_STATION = {'station_type': 'MQTTReplicate'}

    def _cross_side_config(self, requester, responder, station=None):
        config = configobj.ConfigObj()
        stanza = {'driver': 'user.mqttreplicate',
                  'Requester': requester,
                  'Responder': responder}
        config['MQTTReplicate'] = stanza

        bindings = set()
        for instance in requester.values():
            if isinstance(instance, dict):
                bindings.update(binding.get('secondary_data_binding') for binding in instance.values()
                                if isinstance(binding, dict))
        bindings.update(name for instance in responder.values() if isinstance(instance, dict)
                        for name, binding in instance.items() if isinstance(binding, dict))
        config['DataBindings'] = {name: {'database': 'wx'} for name in bindings if name}
        if station is not None:
            config['Station'] = station

        path = os.path.join(self.tmp_dir.name, 'cross.conf')
        config.filename = path
        config.write()
        return self._validate_file(path)

    @staticmethod
    def _responder(*bindings):
        return {'enable': 'true',
                'weather': {name: {'type': 'main' if index == 0 else 'secondary'}
                            for index, name in enumerate(bindings)}}

    def test_a_requester_binding_missing_from_the_responder_is_an_error(self):
        requester = {'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'},
                                 'mem_binding': {'secondary_data_binding': 'wx_binding'}}}

        return_code, out, _ = self._cross_side_config(requester, self._responder('wx_binding'),
                                                      station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] instance 'weather' has bindings the [[Responder]] instance does not: mem_binding.", out)

    def test_a_requester_subset_is_clean(self):
        requester = {'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'}}}

        return_code, out, _ = self._cross_side_config(requester, self._responder('wx_binding', 'mem_binding'),
                                                      station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')

    def test_an_inactive_requester_is_not_checked(self):
        requester = {'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'},
                                 'mem_binding': {'secondary_data_binding': 'wx_binding'}}}

        return_code, out, _ = self._cross_side_config(requester, self._responder('wx_binding'))

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')

    def test_no_shared_instance_is_not_checked(self):
        requester = {'other': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'},
                               'mem_binding': {'secondary_data_binding': 'wx_binding'}}}

        return_code, out, _ = self._cross_side_config(requester, self._responder('wx_binding'),
                                                      station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')

    def test_a_disabled_responder_is_not_checked(self):
        requester = {'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'},
                                 'mem_binding': {'secondary_data_binding': 'wx_binding'}}}

        return_code, out, _ = self._cross_side_config(requester, {'enable': 'false'}, station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')

    def test_the_tls_sections_are_not_cross_checked(self):
        requester = {'tls': {'enable': 'false'},
                     'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'}}}
        responder = self._responder('wx_binding')
        responder['tls'] = {'enable': 'true'}

        return_code, out, _ = self._cross_side_config(requester, responder, station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')

    def test_different_request_topics_are_an_error(self):
        requester = {'request_topic': 'replicate/request',
                     'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'}}}
        responder = self._responder('wx_binding')
        responder['request_topic'] = 'replicate/request/weather'

        return_code, out, _ = self._cross_side_config(requester, responder, station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 1)
        self.assertIn("The [[Requester]] request_topic 'replicate/request' and the "
                      "[[Responder]] request_topic 'replicate/request/weather' differ; "
                      "both sides must use the same prefix.", out)

    def test_the_same_request_topics_are_clean(self):
        requester = {'request_topic': 'my/request',
                     'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'}}}
        responder = self._responder('wx_binding')
        responder['request_topic'] = 'my/request'

        return_code, out, _ = self._cross_side_config(requester, responder, station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')

    def test_an_unset_request_topic_matches_the_default(self):
        requester = {'request_topic': 'replicate/request',
                     'weather': {'wx_binding': {'type': 'main', 'secondary_data_binding': 'wx_binding'}}}
        responder = self._responder('wx_binding')

        return_code, out, _ = self._cross_side_config(requester, responder, station=self.ACTIVE_STATION)

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')


class TestValidateFieldRules(ValidationHelpers):
    """ The requester's per-binding field rules. """

    def _config_with_binding(self, **field_rules):
        binding = {'type': 'main', 'secondary_data_binding': 'wx_binding'}
        binding.update(field_rules)
        return self._config(requester={'weather': {'wx_binding': binding}},
                            responder={'enable': 'false'})

    def test_field_rules_are_clean(self):
        return_code, out, err = self._config_with_binding(
            ignore_fields='rain', replicate_fields='outTemp, barometer',
            fields={'outTemp': {'name': 'outside_temperature'}, 'rain': {'ignore': 'true'}})

        self.assertEqual(return_code, 0)
        self.assertEqual(out, '')
        self.assertEqual(err, '')

    def test_a_required_field_cannot_be_ignored(self):
        return_code, out, _ = self._config_with_binding(ignore_fields='dateTime, rain')

        self.assertEqual(return_code, 1)
        self.assertIn("The field mapping for 'MQTTReplicate-Requester-weather-wx_binding' cannot ignore 'dateTime'", out)

    def test_a_required_field_cannot_have_a_field_section(self):
        return_code, out, _ = self._config_with_binding(fields={'usUnits': {'ignore': 'false'}})

        self.assertEqual(return_code, 1)
        self.assertIn("cannot configure 'usUnits'", out)

    def test_a_field_cannot_be_renamed_to_a_required_field(self):
        return_code, out, _ = self._config_with_binding(fields={'outTemp': {'name': 'usUnits'}})

        self.assertEqual(return_code, 1)
        self.assertIn("cannot rename 'outTemp' to 'usUnits'", out)

    def test_two_fields_cannot_map_to_the_same_local_name(self):
        return_code, out, _ = self._config_with_binding(
            fields={'outTemp': {'name': 'temp'}, 'extraTemp1': {'name': 'temp'}})

        self.assertEqual(return_code, 1)
        self.assertIn("maps both 'outTemp' and 'extraTemp1' to 'temp'", out)

    def test_an_invalid_ignore_is_reported(self):
        return_code, out, _ = self._config_with_binding(fields={'outTemp': {'ignore': 'maybe'}})

        self.assertEqual(return_code, 1)
        self.assertIn("has an invalid 'ignore' for 'outTemp': maybe", out)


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
        conf_path = self._write('weewx.conf', CLEAN_SECTION)
        options = self.parser.parse_args(
            ['configure', '--conf', conf_path, '--enable', 'true', '--no-backup'])

        self.assertEqual(user.mqttreplicate.Configurator(self.parser, options).run(), 0)

        written = configobj.ConfigObj(conf_path, encoding='utf-8')
        self.assertTrue(written['MQTTReplicate']['Responder']['enable'])
        self.assertNotIn('enable', written['MQTTReplicate'])

    def test_enable_creates_the_responder_section(self):
        stanza = CLEAN_SECTION.replace('    [[Responder]]\n        enable = false\n', '')
        conf_path = self._write('weewx.conf', stanza)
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
