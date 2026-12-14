#
#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import helpers

import user.mqttreplicate
import user.run_mqttreplicate

SCRIPT = Path(__file__).resolve().parents[4] / 'bin' / 'user' / 'run_mqttreplicate.py'

class TestRunMQTTReplicate(unittest.TestCase):
    def run_standalone(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              check=True, capture_output=True, text=True, timeout=30)

    def test_version(self):
        result = self.run_standalone('--version')
        self.assertIn(user.mqttreplicate.VERSION, result.stdout)

    def test_requester_help(self):
        result = self.run_standalone('requester', '--help')
        self.assertIn('Run MQTTReplicate as a requester in standalone mode.', result.stdout)
        self.assertNotIn('ToDo', result.stdout)

    def test_requester_help_lists_the_catchup_options(self):
        result = self.run_standalone('requester', '--help')
        for option in ('--end-timestamp', '--limit', '--chunk', '--metadata-timestamps'):
            self.assertIn(option, result.stdout)

    def test_responder_help(self):
        result = self.run_standalone('responder', '--help')
        self.assertIn('Run MQTTReplicate as a responder in standalone mode.', result.stdout)
        self.assertNotIn('ToDo', result.stdout)

    def test_catchup_options_default_to_nothing(self):
        options = SimpleNamespace(end_timestamp=None, limit=None, chunk=None,
                                  metadata_timestamps=False)

        # Nothing is written, so the configuration file keeps its own values.
        self.assertEqual(user.run_mqttreplicate.catchup_options(options), {})

    def test_catchup_options_are_applied(self):
        options = SimpleNamespace(end_timestamp=1700000000, limit=100, chunk=25,
                                  metadata_timestamps=True)

        self.assertEqual(user.run_mqttreplicate.catchup_options(options),
                         {'end_timestamp': '1700000000',
                          'limit': '100',
                          'chunk': '25',
                          'metadata_timestamps': 'true'})

    def test_gap_detection_finds_nothing_in_a_regular_sequence(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 300, 600], 300)), [])

    def test_gap_detection_counts_the_missing_intervals(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 600], 300)), [(0, 1)])
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 900], 300)), [(0, 2)])

    def test_gap_detection_reports_each_gap(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 300, 900, 1200], 300)),
                         [(300, 1)])

    def test_gap_detection_honours_the_tolerance(self):
        # A record that is off the interval is not a hole.
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 360], 300, tolerance=60)), [])

    def test_gap_detection_ignores_a_sequence_that_goes_backwards(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([900, 300], 300)), [])

    def test_gap_detection_of_an_empty_sequence(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([], 300)), [])

if __name__ == '__main__':
    helpers.run_tests()
