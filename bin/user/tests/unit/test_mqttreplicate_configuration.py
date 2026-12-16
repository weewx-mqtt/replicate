#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import unittest

import configobj

import helpers

import user.mqttreplicate


class TestMQTTReplicateConfiguration(unittest.TestCase):
    @staticmethod
    def _validate(section):
        """ Run the structural validator over an MQTTReplicate section. """
        configuration = user.mqttreplicate.MQTTReplicateConfiguration()
        error_msgs = []
        warn_msgs = []
        configuration.validate('MQTTReplicate',
                               "",
                               section,
                               section_configspec=configuration.config_spec['MQTTReplicate'],
                               section_deprecated_options=user.mqttreplicate.MQTTReplicateConfiguration.deprecated_options,
                               error_msgs=error_msgs,
                               warn_msgs=warn_msgs)
        return error_msgs, warn_msgs

    def test_a_valid_configuration_has_no_messages(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'driver': 'user.mqttreplicate',
            'Requester': {
                'host': 'localhost',
                'weather': {
                    'wx_binding': {
                        'type': 'main',
                        'secondary_data_binding': 'wx_binding',
                        'initialize': 'true',
                    },
                },
            },
            'Responder': {
                'enable': 'false',
                'batch_size': '200',
                'weather': {
                    'wx_binding': {'type': 'main'},
                },
            },
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs, [])

    def test_the_catchup_options_are_known(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'Requester': {
                'limit': '100',
                'end_timestamp': '1700000000',
                'chunk': '25',
                'metadata_timestamps': 'true',
                'weather': {
                    'wx_binding': {
                        'type': 'main',
                        'secondary_data_binding': 'wx_binding',
                    },
                },
            },
            'Responder': {
                'enable': 'false',
                'max_limit': '1000',
                'inflight_limit': '20',
                'weather': {
                    'wx_binding': {'type': 'main'},
                },
            },
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs, [])

    def test_unknown_top_level_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({'bogus': '1'}))

        self.assertEqual(error_msgs, ['Unknown option, MQTTReplicate-bogus.'])

    def test_unknown_top_level_subsection(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({'bogus': {}}))

        self.assertEqual(error_msgs, ['Unknown option, MQTTReplicate-bogus.'])

    def test_unknown_requester_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {'bogus': '1'},
        }))

        self.assertEqual(error_msgs, ['Unknown option, MQTTReplicate-Requester-bogus.'])

    def test_unknown_responder_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Responder': {'bogus': '1'},
        }))

        self.assertEqual(error_msgs, ['Unknown option, MQTTReplicate-Responder-bogus.'])

    def test_unknown_instance_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {'weather': {'bogus': '1'}},
        }))

        self.assertEqual(error_msgs, ['Unknown option, MQTTReplicate-Requester-weather-bogus.'])

    def test_unknown_binding_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {'weather': {'wx_binding': {'bogus': '1'}}},
        }))

        self.assertEqual(error_msgs,
                         ['Unknown option, MQTTReplicate-Requester-weather-wx_binding-bogus.'])

    def test_unknown_binding_subsection(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Responder': {'weather': {'wx_binding': {'bogus': {}}}},
        }))

        self.assertEqual(error_msgs,
                         ['Unknown option, MQTTReplicate-Responder-weather-wx_binding-bogus.'])

    def test_the_placeholder_instance_is_required(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {'REPLACE_ME': {}},
        }))

        self.assertEqual(error_msgs, ['A value is required for MQTTReplicate-Requester-REPLACE_ME.'])

    def test_the_placeholder_binding_is_required(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Responder': {'weather': {'REPLACE_ME': {'type': 'main'}}},
        }))

        self.assertEqual(error_msgs,
                         ['A value is required for MQTTReplicate-Responder-weather-REPLACE_ME.'])

    def test_the_placeholder_value_is_required(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {'weather': {'wx_binding': {'secondary_data_binding': 'REPLACE_ME'}}},
        }))

        self.assertEqual(error_msgs,
                         ['A value is required for MQTTReplicate-Requester-weather-wx_binding-secondary_data_binding.'])

    def test_the_credentials_options_are_accepted(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'Requester': {'username': 'user', 'password': 'secret'},
            'Responder': {'username': 'user', 'password': 'secret'},
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs, [])

    def test_the_tls_subsections_are_valid(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'Requester': {'tls': {'enable': 'false', 'tls_version': 'tlsv12'}},
            'Responder': {'tls': {'enable': 'false'}},
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs, [])

    def test_an_unknown_tls_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {'tls': {'bogus': '1'}},
        }))

        self.assertEqual(error_msgs, ['Unknown option, MQTTReplicate-Requester-tls-bogus.'])

    def test_the_requester_field_rules_are_known(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'Requester': {
                'weather': {
                    'wx_binding': {
                        'type': 'main',
                        'secondary_data_binding': 'wx_binding',
                        'ignore_fields': ['rain'],
                        'replicate_fields': ['outTemp', 'barometer'],
                        'fields': {
                            'outTemp': {'name': 'outside_temperature', 'ignore': 'false'},
                            'rain': {'ignore': 'true'},
                        },
                    },
                },
            },
            'Responder': {'enable': 'false'},
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs, [])

    def test_an_unknown_field_option(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {
                'weather': {
                    'wx_binding': {
                        'secondary_data_binding': 'wx_binding',
                        'fields': {'outTemp': {'bogus': '1'}},
                    },
                },
            },
        }))

        self.assertEqual(error_msgs,
                         ['Unknown option, MQTTReplicate-Requester-weather-wx_binding-fields-outTemp-bogus.'])

    def test_the_field_placeholder_is_required(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Requester': {
                'weather': {
                    'wx_binding': {
                        'secondary_data_binding': 'wx_binding',
                        'fields': {'REPLACE_ME': {}},
                    },
                },
            },
        }))

        self.assertEqual(error_msgs,
                         ['A value is required for MQTTReplicate-Requester-weather-wx_binding-fields-REPLACE_ME.'])

    def test_the_responder_has_no_field_rules(self):
        error_msgs, _ = self._validate(configobj.ConfigObj({
            'Responder': {
                'enable': 'false',
                'weather': {'wx_binding': {'type': 'main', 'fields': {}}},
            },
        }))

        self.assertEqual(error_msgs,
                         ['Unknown option, MQTTReplicate-Responder-weather-wx_binding-fields.'])

    def test_the_requester_enable_option_is_deprecated(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'Requester': {'enable': 'false'},
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs,
                         ["'enable' is not used by the requester; the driver is enabled by the station type."])

    def test_the_max_responder_threads_option_is_deprecated(self):
        error_msgs, warn_msgs = self._validate(configobj.ConfigObj({
            'Responder': {'max_responder_threads': '2'},
        }))

        self.assertEqual(error_msgs, [])
        self.assertEqual(warn_msgs, ["'max_responder_threads' is deprecated and will be removed."])


if __name__ == '__main__':
    helpers.run_tests()
