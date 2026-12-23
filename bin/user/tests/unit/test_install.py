#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring
# pylint: disable=invalid-name

import importlib.util
import os
import unittest
from io import StringIO

import configobj
import mock

import helpers

import user.mqttreplicate

INSTALL_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), '..', '..', '..', '..', 'install.py'))


def load_installer():
    """ Load install.py, which is not a module on the path. """
    spec = importlib.util.spec_from_file_location('mqttreplicate_install', INSTALL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestInstallConfig(unittest.TestCase):
    def setUp(self):
        self.install = load_installer()
        self.config = configobj.ConfigObj(StringIO(self.install.MQTTREPLICATE_CONFIG))
        self.spec = configobj.ConfigObj(user.mqttreplicate.CONFIG_SPEC_TEXT.splitlines())

    def _check_subset(self, section, spec_section, path):
        """ Every template option must exist in the spec at the same level. """
        for key in section:
            if key in section.sections:
                if key in spec_section.sections:
                    spec_child = spec_section[key]
                else:
                    self.assertIn('REPLACE_ME', spec_section.sections,
                                  f"{path}/{key} has no counterpart in the spec.")
                    spec_child = spec_section['REPLACE_ME']
                self._check_subset(section[key], spec_child, f"{path}/{key}")
            else:
                self.assertIn(key, spec_section.scalars, f"{path}/{key} is not in the spec.")

    def test_the_template_parses(self):
        self.assertIn('MQTTReplicate', self.config)
        self.assertIn('Requester', self.config['MQTTReplicate'])
        self.assertIn('Responder', self.config['MQTTReplicate'])

    def test_the_template_keys_are_in_the_spec(self):
        self._check_subset(self.config['MQTTReplicate'], self.spec['MQTTReplicate'], 'MQTTReplicate')

    def test_the_requester_has_the_catchup_options(self):
        requester = self.config['MQTTReplicate']['Requester']

        for option in ('limit', 'end_timestamp', 'chunk', 'metadata_timestamps'):
            self.assertIn(option, requester.scalars)

    def test_the_responder_has_the_catchup_options(self):
        responder = self.config['MQTTReplicate']['Responder']

        for option in ('max_limit', 'inflight_limit'):
            self.assertIn(option, responder.scalars)

    def test_the_requester_has_no_enable_option(self):
        self.assertNotIn('enable', self.config['MQTTReplicate']['Requester'].scalars)

    def test_the_responder_has_the_runtime_batching_options(self):
        responder = self.config['MQTTReplicate']['Responder']

        for option in ('batch_size', 'batch_sleep', 'wait_for_inflight', 'log_msg_count'):
            self.assertIn(option, responder.scalars)

    def test_the_responder_does_not_ship_the_deprecated_option(self):
        self.assertNotIn('max_responder_threads', self.config['MQTTReplicate']['Responder'].scalars)

    def test_both_sections_have_the_credentials_options(self):
        for config in (self.config, self.spec):
            for side in ('Requester', 'Responder'):
                with self.subTest(side=side, source='template' if config is self.config else 'spec'):
                    section = config['MQTTReplicate'][side]
                    self.assertEqual(section['username'], '')
                    self.assertEqual(section['password'], '')
                    self.assertNotIn('send_username_without_password', section)

    def test_both_sections_have_the_tls_options(self):
        for side in ('Requester', 'Responder'):
            tls = self.config['MQTTReplicate'][side]['tls']
            for option in ('enable', 'ca_certs', 'certfile', 'certs_required',
                           'ciphers', 'keyfile', 'tls_version'):
                self.assertIn(option, tls.scalars)

    def test_the_request_topics_match(self):
        requester = self.config['MQTTReplicate']['Requester']
        responder = self.config['MQTTReplicate']['Responder']
        responder['enable'] = 'true'

        parsed = user.mqttreplicate.parse_responder_config(self.config, mock.Mock())

        # The template must not leave the requester and responder on different request topics.
        self.assertEqual(parsed.request_topic,
                         f"{requester['request_topic']}/{parsed.instance_name}")

    def test_the_version_matches_the_module(self):
        self.assertEqual(self.install.VERSION, user.mqttreplicate.VERSION)

    def test_files(self):
        files = self.install.MQTTReplicateInstaller()['files'][0][1]

        self.assertIn('bin/user/mqttreplicate.py', files)
        self.assertIn('bin/user/run_mqttreplicate.py', files)
        self.assertIn('bin/user/mqttcommon.py', files)
        self.assertIn('bin/user/weewx_common.py', files)


if __name__ == '__main__':
    helpers.run_tests()
