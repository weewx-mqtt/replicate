#
#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

# pylint: disable=missing-module-docstring, missing-class-docstring, missing-function-docstring

import contextlib
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import configobj
import mock

import helpers

import user.mqttreplicate
import user.run_mqttreplicate

SCRIPT = Path(__file__).resolve().parents[4] / 'bin' / 'user' / 'run_mqttreplicate.py'


def sqlite_manager(connection, table_name='archive'):
    """ Wrap an sqlite connection in the manager methods the scanner uses. """
    def get_sql(sql, sqlargs=()):
        cursor = connection.cursor()
        try:
            cursor.execute(sql, sqlargs)
            return cursor.fetchone()
        finally:
            cursor.close()

    def gen_sql(sql, sqlargs=()):
        cursor = connection.cursor()
        try:
            for row in cursor.execute(sql, sqlargs):
                yield row
        finally:
            cursor.close()

    return SimpleNamespace(table_name=table_name, getSql=get_sql, genSql=gen_sql)

class TestRunMQTTReplicate(unittest.TestCase):
    def run_standalone(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              check=True, capture_output=True, text=True, timeout=30)

    def test_version(self):
        result = self.run_standalone('--version')
        self.assertIn(user.mqttreplicate.VERSION, result.stdout)

    def test_requester_help(self):
        result = self.run_standalone('requester', '--help')
        self.assertIn('Scan the replicated databases for archive gaps.', result.stdout)
        self.assertIn('Use --fix to fill the gaps', result.stdout)
        self.assertIn('--backfill to complete each archive', result.stdout)
        self.assertNotIn('ToDo', result.stdout)

    def test_requester_help_lists_the_options(self):
        result = self.run_standalone('requester', '--help')
        for option in ('--fix', '--backfill', '--binding', '--interval', '--tolerance',
                       '--max-gaps', '--start', '--dry-run', '--end-timestamp', '--limit',
                       '--chunk', '--metadata-timestamps'):
            self.assertIn(option, result.stdout)
        self.assertNotIn('--archive-delay', result.stdout)
        self.assertNotIn('--holes', result.stdout)

    def test_responder_help(self):
        result = self.run_standalone('responder', '--help')
        self.assertIn('Run MQTTReplicate as a responder in standalone mode.', result.stdout)
        self.assertNotIn('ToDo', result.stdout)

    def test_configure_help(self):
        result = self.run_standalone('configure', '--help')
        self.assertIn('Run MQTTReplicate in configure mode.', result.stdout)
        for option in ('--conf', '--create-example', '--validate', '--enable', '--install-type'):
            self.assertIn(option, result.stdout)
        self.assertNotIn('--config-file', result.stdout)

    def test_configure_create_example(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            example_path = os.path.join(tmp_dir, 'example.conf')
            self.run_standalone('configure', '--create-example', example_path)

            with open(example_path, encoding='utf-8') as file_object:
                contents = file_object.read()
        self.assertIn('[MQTTReplicate]', contents)
        self.assertIn('[[Requester]]', contents)

    def test_build_parser_parses_each_subcommand(self):
        for command in ('requester', 'responder', 'configure'):
            options = user.run_mqttreplicate.build_parser().parse_args([command])

            self.assertEqual(options.command, command)
            self.assertEqual(options.install_type, 'package')

    def test_build_parser_parses_the_requester_modes(self):
        parser = user.run_mqttreplicate.build_parser()

        fix = parser.parse_args(['requester', '--fix', '--dry-run'])
        backfill = parser.parse_args(['requester', '--backfill', '--end-timestamp', '1700000000'])
        scan = parser.parse_args(['requester'])

        self.assertTrue(fix.fix)
        self.assertFalse(fix.backfill)
        self.assertFalse(scan.fix)
        self.assertTrue(backfill.backfill)
        self.assertEqual(backfill.end_timestamp, 1700000000)
        self.assertFalse(scan.fix or scan.backfill)
        for name in ('interval', 'tolerance', 'max_gaps', 'start', 'end_timestamp',
                     'limit', 'chunk'):
            self.assertIsNone(getattr(scan, name))
        self.assertFalse(scan.dry_run)
        self.assertFalse(scan.metadata_timestamps)

    def test_build_parser_rejects_both_requester_modes(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                user.run_mqttreplicate.build_parser().parse_args(
                    ['requester', '--fix', '--backfill'])

        self.assertEqual(error.exception.code, 2)

    def test_build_parser_rejects_the_removed_commands(self):
        for command in ('holes', 'fix', 'backfill'):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    user.run_mqttreplicate.build_parser().parse_args([command])

            self.assertEqual(error.exception.code, 2)

    def test_build_parser_parses_the_common_options(self):
        options = user.run_mqttreplicate.build_parser().parse_args(
            ['requester', '--install-type', 'git', '--config-file', 'weewx.conf'])

        self.assertEqual(options.install_type, 'git')
        self.assertEqual(options.config_file, 'weewx.conf')

    def test_build_parser_rejects_an_unknown_subcommand(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                user.run_mqttreplicate.build_parser().parse_args(['bogus'])

        self.assertEqual(error.exception.code, 2)

    def test_no_command_prints_the_help(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = user.run_mqttreplicate.main([])

        self.assertEqual(status, 0)
        self.assertIn('usage:', stdout.getvalue())

    def test_requester_scans_without_an_engine(self):
        with mock.patch.object(user.run_mqttreplicate, 'process_locations',
                               return_value={'config_file': 'weewx.conf'}), \
             mock.patch.object(user.run_mqttreplicate, 'setup_config', return_value={}), \
             mock.patch.object(user.run_mqttreplicate, 'run_holes', return_value=1) as run_holes, \
             mock.patch('weewx.engine.DummyEngine') as dummy_engine:
            status = user.run_mqttreplicate.main(['requester', '--config-file', 'weewx.conf'])

        self.assertEqual(status, 1)
        dummy_engine.assert_not_called()
        options = run_holes.call_args[0][0]
        self.assertEqual(options.command, 'requester')
        self.assertFalse(options.fix or options.backfill)
        self.assertEqual(options.config_file, 'weewx.conf')

    def test_fix_is_dispatched_with_an_engine(self):
        engine = mock.Mock()
        with mock.patch.object(user.run_mqttreplicate, 'process_locations',
                               return_value={'config_file': 'weewx.conf'}), \
             mock.patch.object(user.run_mqttreplicate, 'setup_config', return_value={}) as setup_config, \
             mock.patch.object(user.run_mqttreplicate, 'run_fix', return_value=2) as run_fix, \
             mock.patch('weewx.engine.DummyEngine', return_value=engine):
            status = user.run_mqttreplicate.main(
                ['requester', '--fix', '--debug', 'off'])

        self.assertEqual(status, 2)
        setup_config.assert_called_once_with('weewx.conf', 'off')
        self.assertEqual(run_fix.call_args[0][2], engine)

    def test_backfill_is_dispatched_with_an_engine(self):
        engine = mock.Mock()
        with mock.patch.object(user.run_mqttreplicate, 'process_locations',
                               return_value={'config_file': 'weewx.conf'}), \
             mock.patch.object(user.run_mqttreplicate, 'setup_config', return_value={}), \
             mock.patch.object(user.run_mqttreplicate, 'run_backfill', return_value=1) as run_backfill, \
             mock.patch('weewx.engine.DummyEngine', return_value=engine):
            status = user.run_mqttreplicate.main(
                ['requester', '--backfill', '--end-timestamp', '1700000000'])

        self.assertEqual(status, 1)
        options = run_backfill.call_args[0][0]
        self.assertEqual(options.end_timestamp, 1700000000)
        self.assertEqual(run_backfill.call_args[0][2], engine)

    def test_requester_options_are_accepted_in_their_modes(self):
        parser = user.run_mqttreplicate.build_parser()
        for argv in (
                ['requester', '--binding', 'weather/wx_binding', '--interval', '300',
                 '--tolerance', '0', '--max-gaps', '5', '--start', '2024-01-02'],
                ['requester', '--fix', '--dry-run', '--interval', '300', '--tolerance', '0',
                 '--max-gaps', '5', '--start', '2024-01-02'],
                ['requester', '--backfill', '--dry-run', '--binding', 'weather/wx_binding',
                 '--end-timestamp', '1700000000', '--limit', '5', '--chunk', '2',
                 '--metadata-timestamps']):
            options = parser.parse_args(argv)

            user.run_mqttreplicate.check_requester_options(parser, options)

    def test_default_scan_rejects_update_options(self):
        for argv in (
                ['requester', '--dry-run'],
                ['requester', '--end-timestamp', '1700000000'],
                ['requester', '--limit', '5'],
                ['requester', '--chunk', '5'],
                ['requester', '--metadata-timestamps']):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    user.run_mqttreplicate.main(argv)

            self.assertEqual(error.exception.code, 2)

    def test_fix_rejects_backfill_options(self):
        for argv in (
                ['requester', '--fix', '--end-timestamp', '1700000000'],
                ['requester', '--fix', '--limit', '5'],
                ['requester', '--fix', '--chunk', '5'],
                ['requester', '--fix', '--metadata-timestamps']):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    user.run_mqttreplicate.main(argv)

            self.assertEqual(error.exception.code, 2)

    def test_backfill_rejects_scan_options(self):
        for argv in (
                ['requester', '--backfill', '--interval', '300'],
                ['requester', '--backfill', '--tolerance', '0'],
                ['requester', '--backfill', '--max-gaps', '5'],
                ['requester', '--backfill', '--start', '2024-01-02']):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    user.run_mqttreplicate.main(argv)

            self.assertEqual(error.exception.code, 2)

    def test_responder_is_dispatched(self):
        engine = mock.Mock()
        with mock.patch.object(user.run_mqttreplicate, 'process_locations',
                               return_value={'config_file': 'weewx.conf'}), \
             mock.patch.object(user.run_mqttreplicate, 'setup_config', return_value={}), \
             mock.patch.object(user.run_mqttreplicate, 'run_responder') as run_responder, \
             mock.patch('weewx.engine.DummyEngine', return_value=engine):
            status = user.run_mqttreplicate.main(['responder'])

        self.assertEqual(status, 0)
        run_responder.assert_called_once_with({}, engine)

    def test_responder_runs_until_interrupted(self):
        responder = mock.Mock()
        fake_mqttreplicate = mock.Mock()
        fake_mqttreplicate.MQTTResponder.return_value = responder
        config_dict = {'MQTTReplicate': {'Responder': {}}}
        engine = mock.Mock()

        with mock.patch.dict(sys.modules, {'mqttreplicate': fake_mqttreplicate}), \
             mock.patch.object(user.run_mqttreplicate.time, 'sleep', side_effect=KeyboardInterrupt) as sleep:
            user.run_mqttreplicate.run_responder(config_dict, engine)

        self.assertTrue(config_dict['MQTTReplicate']['Responder']['enable'])
        fake_mqttreplicate.MQTTResponder.assert_called_once_with(engine, config_dict)
        sleep.assert_called_once_with(2)
        responder.shutDown.assert_called_once_with()

    def test_configure_is_dispatched(self):
        with mock.patch.object(user.run_mqttreplicate, 'process_locations',
                               return_value={'config_file': 'weewx.conf'}), \
             mock.patch.object(user.run_mqttreplicate, 'setup_config') as setup_config, \
             mock.patch.object(user.run_mqttreplicate, 'run_configure', return_value=1) as run_configure:
            status = user.run_mqttreplicate.main(
                ['configure', '--conf', 'weewx.conf', '--validate'])

        self.assertEqual(status, 1)
        setup_config.assert_not_called()
        options = run_configure.call_args[0][1]
        self.assertEqual(options.command, 'configure')
        self.assertEqual(options.conf, 'weewx.conf')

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

    def test_gap_detection_ignores_a_step_that_is_merely_off_the_interval(self):
        # 310 seconds is drift, not a missing record.
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 310], 300)), [])

    def test_gap_detection_honours_the_tolerance(self):
        # 360 seconds with a 60 second tolerance is still one interval, not a hole.
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 360], 300, tolerance=60)), [])
        # 700 seconds with the same tolerance is one missing interval.
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([0, 700], 300, tolerance=60)),
                         [(0, 1)])

    def test_gap_detection_ignores_a_sequence_that_goes_backwards(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([900, 300], 300)), [])

    def test_gap_detection_of_an_empty_sequence(self):
        self.assertEqual(list(user.run_mqttreplicate.find_gaps([], 300)), [])

    def test_gap_requests_cover_the_missing_slots(self):
        # One missing slot after 0 is 300; the record after the hole is at 600.
        self.assertEqual(user.run_mqttreplicate.gap_requests([(0, 1)], 300), [(0, 300)])

    def test_gap_requests_end_at_the_last_missing_slot(self):
        self.assertEqual(user.run_mqttreplicate.gap_requests([(600, 2)], 300), [(600, 1200)])

    def test_gap_requests_keep_the_gap_order(self):
        self.assertEqual(user.run_mqttreplicate.gap_requests([(0, 1), (900, 1)], 300),
                         [(0, 300), (900, 1200)])

    def test_gap_requests_of_no_gaps(self):
        self.assertEqual(user.run_mqttreplicate.gap_requests([], 300), [])

    def test_parse_start_accepts_a_date_with_optional_time(self):
        parse_start = user.run_mqttreplicate.parse_start
        expected_date = int(time.mktime(time.strptime('2024-01-02', '%Y-%m-%d')))
        expected_time = int(time.mktime(time.strptime('2024-01-02 03:04:05', '%Y-%m-%d %H:%M:%S')))

        self.assertEqual(parse_start('2024-01-02'), expected_date)
        self.assertEqual(parse_start('2024-01-02 03:04'), expected_date + 3 * 3600 + 4 * 60)
        self.assertEqual(parse_start('2024-01-02T03:04:05'), expected_time)
        with self.assertRaises(ValueError):
            parse_start('not a date')

    def test_filter_gaps_can_ignore_gaps_before_the_start(self):
        gaps = [(0, 1), (300, 2), (900, 1)]

        # The first gap ends at 300; the second ends at 900; the third ends at 1200.
        self.assertEqual(user.run_mqttreplicate.filter_gaps(gaps, 300, 600),
                         [(300, 2), (900, 1)])
        self.assertEqual(user.run_mqttreplicate.filter_gaps(gaps, 300, None), gaps)

    def test_binding_names_skips_the_tls_section(self):
        requester = configobj.ConfigObj({
            'host': 'localhost',
            'weather': {
                'wx_binding': {'secondary_data_binding': 'secondarydb_binding'},
                'mem_binding': {'secondary_data_binding': 'secondary_mem_binding'},
            },
            'tls': {'enable': 'false'},
        })

        self.assertEqual(sorted(user.run_mqttreplicate.binding_names(requester)),
                         [('weather', 'mem_binding', 'secondary_mem_binding'),
                          ('weather', 'wx_binding', 'secondarydb_binding')])

    def test_binding_names_can_select_one_binding(self):
        requester = configobj.ConfigObj({
            'weather': {
                'wx_binding': {'secondary_data_binding': 'secondarydb_binding'},
                'mem_binding': {'secondary_data_binding': 'secondary_mem_binding'},
            },
        })

        self.assertEqual(list(user.run_mqttreplicate.binding_names(requester, 'weather/mem_binding')),
                         [('weather', 'mem_binding', 'secondary_mem_binding')])

    def test_report_binding_gaps_prints_the_report(self):
        with mock.patch.object(user.run_mqttreplicate, 'scan_binding',
                               return_value=(4, [(600, 1)])):
            with mock.patch('builtins.print') as mock_print:
                found, failed = user.run_mqttreplicate.report_binding_gaps(
                    {}, 'weather/wx_binding', 'secondarydb_binding', 300, 0, 10)

        self.assertTrue(found)
        self.assertFalse(failed)
        self.assertEqual(mock_print.call_count, 2)

    def test_report_binding_gaps_reports_a_scan_failure(self):
        with mock.patch.object(user.run_mqttreplicate, 'scan_binding',
                               side_effect=ModuleNotFoundError('user.cmon')):
            with mock.patch('builtins.print') as mock_print:
                found, failed = user.run_mqttreplicate.report_binding_gaps(
                    {}, 'weather/cmon_binding', 'secondary_cmon_binding', 300, 0, 10)

        self.assertFalse(found)
        self.assertTrue(failed)
        self.assertEqual(mock_print.call_count, 1)

    def test_scan_archive_finds_the_gaps(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE archive (dateTime INTEGER)')
        connection.executemany('INSERT INTO archive VALUES (?)',
                               [(0,), (300,), (600,), (1200,)])
        manager = sqlite_manager(connection)

        total, gaps = user.run_mqttreplicate.scan_archive(manager, 300)

        self.assertEqual(total, 4)
        self.assertEqual(gaps, [(600, 1)])

    def test_archive_extent_reports_the_count_and_newest(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE archive (dateTime INTEGER)')
        connection.executemany('INSERT INTO archive VALUES (?)', [(0,), (300,), (900,)])
        manager = sqlite_manager(connection)

        self.assertEqual(user.run_mqttreplicate.archive_extent(manager), (3, 900))

    def test_archive_extent_of_an_empty_archive(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE archive (dateTime INTEGER)')
        manager = sqlite_manager(connection)

        self.assertEqual(user.run_mqttreplicate.archive_extent(manager), (0, None))

    def test_the_backfill_plan_starts_after_the_newest_record(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE archive (dateTime INTEGER)')
        connection.executemany('INSERT INTO archive VALUES (?)', [(0,), (300,)])
        writers = {'weather/wx_binding': SimpleNamespace(
            manager=sqlite_manager(connection))}
        requester = configobj.ConfigObj({
            'weather': {'wx_binding': {'secondary_data_binding': 'secondarydb_binding'}},
        })

        self.assertEqual(user.run_mqttreplicate.backfill_plan(writers, requester),
                         [('weather/wx_binding', 2, 300, 300)])

    def test_the_backfill_plan_of_an_empty_archive_starts_at_zero(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE archive (dateTime INTEGER)')
        writers = {'weather/wx_binding': SimpleNamespace(
            manager=sqlite_manager(connection))}
        requester = configobj.ConfigObj({
            'weather': {'wx_binding': {'secondary_data_binding': 'secondarydb_binding'}},
        })

        self.assertEqual(user.run_mqttreplicate.backfill_plan(writers, requester),
                         [('weather/wx_binding', 0, 0, None)])

    def test_the_backfill_plan_can_select_one_binding(self):
        connection = sqlite3.connect(':memory:')
        connection.execute('CREATE TABLE archive (dateTime INTEGER)')
        manager = sqlite_manager(connection)
        writers = {'weather/wx_binding': SimpleNamespace(manager=manager),
                   'weather/mem_binding': SimpleNamespace(manager=manager)}
        requester = configobj.ConfigObj({
            'weather': {
                'wx_binding': {'secondary_data_binding': 'secondarydb_binding'},
                'mem_binding': {'secondary_data_binding': 'secondary_mem_binding'},
            },
        })

        names = [plan[0] for plan in
                 user.run_mqttreplicate.backfill_plan(writers, requester, 'weather/mem_binding')]

        self.assertEqual(names, ['weather/mem_binding'])

    def test_gap_report_for_a_binding_without_gaps(self):
        self.assertEqual(
            user.run_mqttreplicate.format_gap_report('weather/wx_binding', 3, []),
            ['weather/wx_binding: 3 records, no gaps.'])

    def test_gap_report_summarizes_the_gaps(self):
        lines = user.run_mqttreplicate.format_gap_report(
            'weather/wx_binding', 10, [(0, 1), (900, 2)], max_gaps=1)

        self.assertEqual(lines[0], 'weather/wx_binding: 10 records, 2 gaps, 3 missing intervals.')
        self.assertIn('after ', lines[1])
        self.assertEqual(lines[2], '  ... 1 more')

    def test_fix_report_for_a_binding_without_gaps(self):
        self.assertEqual(user.run_mqttreplicate.format_fix_report('weather/wx_binding', [], 300),
                         ['weather/wx_binding: no gaps, nothing to request.'])

    def test_fix_report_lists_the_requests(self):
        lines = user.run_mqttreplicate.format_fix_report(
            'weather/wx_binding', [(0, 1), (900, 2)], 300, max_gaps=1)

        self.assertEqual(lines[0], 'weather/wx_binding: 2 gaps, 3 records to request.')
        self.assertIn('request ', lines[1])
        self.assertEqual(lines[2], '  ... 1 more')

    def test_gap_requests_are_sent_for_each_range(self):
        requester = mock.Mock()

        count = user.run_mqttreplicate.request_gaps(
            requester, 'weather/wx_binding', [(0, 300), (900, 1200)], 1, 'request/topic')

        self.assertEqual(count, 2)
        self.assertEqual(requester.request_records.call_args_list, [
            mock.call('weather/wx_binding', 1, 'request/topic', 0, end_timestamp=300),
            mock.call('weather/wx_binding', 1, 'request/topic', 900, end_timestamp=1200),
        ])

    def test_a_timed_out_catchup_is_reported_incomplete(self):
        requester = SimpleNamespace(pending_catchup={}, catchup_failures={'weather/wx_binding'})

        self.assertTrue(user.run_mqttreplicate.catchup_incomplete(
            requester, 'weather/wx_binding'))
        self.assertFalse(user.run_mqttreplicate.catchup_incomplete(
            requester, 'weather/mem_binding'))

    def test_a_pending_catchup_is_not_complete(self):
        requester = SimpleNamespace(pending_catchup={'weather/wx_binding': 1},
                                    catchup_failures=set())

        self.assertTrue(user.run_mqttreplicate.catchup_incomplete(
            requester, 'weather/wx_binding'))

    def test_the_duration_is_rendered_in_its_largest_units(self):
        format_duration = user.run_mqttreplicate.format_duration

        self.assertEqual(format_duration(42), '42s')
        self.assertEqual(format_duration(605), '10m 05s')
        self.assertEqual(format_duration(7384), '2h 03m')
        self.assertEqual(format_duration(-1), '0s')

    def test_the_progress_line_has_the_counts_the_rate_and_the_remaining_time(self):
        line = user.run_mqttreplicate.format_progress(250, 1000, 1000, 50)

        self.assertEqual(line, '  stored 250 of 1000 (25%), at '
                               f'{user.run_mqttreplicate.format_timestamp(1000)}, 5.0/s, 2m 30s left.')

    def test_the_progress_of_an_unknown_total_has_no_percentage(self):
        line = user.run_mqttreplicate.format_progress(250, None, 1000, 50)

        self.assertEqual(line, '  stored 250, at '
                               f'{user.run_mqttreplicate.format_timestamp(1000)}, 5.0/s.')

    def test_the_progress_line_names_the_binding_and_its_position(self):
        status = user.run_mqttreplicate.format_binding_status('weather/wx_binding', 2, 5)
        line = user.run_mqttreplicate.format_progress(250, None, 1000, 50, status)

        self.assertEqual(status, 'weather/wx_binding (2 of 5)')
        self.assertEqual(line, '  weather/wx_binding (2 of 5): stored 250, at '
                               f'{user.run_mqttreplicate.format_timestamp(1000)}, 5.0/s.')

    def test_the_progress_line_with_a_total_also_names_the_binding(self):
        status = user.run_mqttreplicate.format_binding_status('weather/wx_binding', 1, 5)
        line = user.run_mqttreplicate.format_progress(250, 1000, 1000, 50, status)

        self.assertEqual(line, '  weather/wx_binding (1 of 5): stored 250 of 1000 (25%), at '
                               f'{user.run_mqttreplicate.format_timestamp(1000)}, '
                               '5.0/s, 2m 30s left.')

    def test_the_backfill_report_of_an_empty_binding(self):
        self.assertEqual(
            user.run_mqttreplicate.format_backfill_report('weather/wx_binding', 0, None),
            'weather/wx_binding: no records; requesting the whole archive.')

    def test_the_backfill_report_of_a_partial_binding(self):
        line = user.run_mqttreplicate.format_backfill_report('weather/wx_binding', 4, 900)

        self.assertIn('weather/wx_binding: 4 existing records, newest ', line)
        self.assertIn('requesting the rest.', line)

    def test_the_backfill_result_reports_what_was_stored(self):
        line = user.run_mqttreplicate.format_backfill_result('weather/wx_binding', 2, 6, 1500)

        self.assertIn('weather/wx_binding: stored 2 records; 6 records, newest ', line)

    def test_the_backfill_result_of_a_binding_that_stored_nothing(self):
        self.assertEqual(
            user.run_mqttreplicate.format_backfill_result('weather/wx_binding', 0, 0, None),
            'weather/wx_binding: stored 0 records; 0 records, newest none.')

    def test_the_backfill_result_uses_the_singular_for_one_record(self):
        line = user.run_mqttreplicate.format_backfill_result('weather/wx_binding', 1, 2, 1500)

        self.assertEqual(line, 'weather/wx_binding: stored 1 record; '
                               f'2 records, newest {user.run_mqttreplicate.format_timestamp(1500)}.')

    def test_the_backfill_report_uses_the_singular_for_one_existing_record(self):
        line = user.run_mqttreplicate.format_backfill_report('weather/wx_binding', 1, 900)

        self.assertIn('weather/wx_binding: 1 existing record, newest ', line)

    def test_a_gap_is_stored_one_batch_per_transaction(self):
        writer = user.run_mqttreplicate.BatchedWriter(mock.Mock(), batch_size=2)
        records = [{'dateTime': 1000 + index * 300} for index in range(5)]

        with mock.patch('builtins.print'):
            stored = user.run_mqttreplicate.store_gap(writer, iter(records))

        self.assertEqual(stored, 5)
        self.assertEqual(writer.manager.addRecord.call_args_list,
                         [mock.call(records[0:2], log_success=False),
                          mock.call(records[2:4], log_success=False),
                          mock.call(records[4:5], log_success=False)])

    def test_a_batched_writer_flushes_what_it_buffered_when_it_closes(self):
        writer = user.run_mqttreplicate.BatchedWriter(mock.Mock(), batch_size=200)
        record = {'dateTime': 1000}

        writer.addRecord(record)
        writer.close()

        self.assertEqual(writer.manager.addRecord.call_args_list,
                         [mock.call([record], log_success=False)])
        writer.manager.close.assert_called_once_with()

    def test_a_long_gap_reports_its_progress(self):
        writer = user.run_mqttreplicate.BatchedWriter(mock.Mock(), batch_size=2)
        writer.start_range(10, 2)
        records = [{'dateTime': 1000 + index * 300} for index in range(5)]

        with mock.patch('builtins.print') as mock_print:
            user.run_mqttreplicate.store_gap(writer, iter(records))

        self.assertEqual(mock_print.call_count, 2)
        self.assertIn('stored 2 of 10 (20%)', mock_print.call_args_list[0][0][0])
        self.assertIn('stored 4 of 10 (40%)', mock_print.call_args_list[1][0][0])

    def test_a_backfill_reports_the_responder_total(self):
        writer = user.run_mqttreplicate.BatchedWriter(
            mock.Mock(), batch_size=2, total_fn=lambda: 10)
        writer.start_range(None, 2)
        records = [{'dateTime': 1000 + index * 300} for index in range(3)]

        with mock.patch('builtins.print') as mock_print:
            user.run_mqttreplicate.store_gap(writer, iter(records))

        self.assertIn('stored 2 of 10 (20%)', mock_print.call_args_list[0][0][0])

    def test_a_known_gap_total_takes_precedence_over_the_responder_total(self):
        writer = user.run_mqttreplicate.BatchedWriter(
            mock.Mock(), batch_size=2, total_fn=lambda: 999)
        writer.start_range(10, 2)
        records = [{'dateTime': 1000 + index * 300} for index in range(2)]

        with mock.patch('builtins.print') as mock_print:
            user.run_mqttreplicate.store_gap(writer, iter(records))

        self.assertIn('stored 2 of 10 (20%)', mock_print.call_args_list[0][0][0])

    def test_batch_writes_reads_the_requester_totals(self):
        requester = mock.Mock()
        requester.data_bindings = {'weather/wx_binding': {'dbmanager': mock.Mock()}}
        requester.catchup_totals = {'weather/wx_binding': 12}

        writers = user.run_mqttreplicate.batch_writes(requester)

        self.assertEqual(writers['weather/wx_binding'].total_fn(), 12)

    def test_the_fix_fills_one_gap_at_a_time(self):
        fixer = mock.Mock()
        fixer.config.publish_qos = 1
        fixer.config.limit = 1000
        fixer.main_data_binding = 'weather/wx_binding'
        fixer.data_bindings = {'weather/wx_binding': {
            'request_topic': 'request/topic',
            'dbmanager': user.run_mqttreplicate.BatchedWriter(mock.Mock(), batch_size=1000)}}
        fixer.config.startup_max_tries = 2
        fixer.config.startup_wait_before_retry = 10
        fixer.gen_replica_record.side_effect = [iter([{'dateTime': 1}]),
                                                iter([{'dateTime': 2}, {'dateTime': 3}])]

        with mock.patch('builtins.print') as mock_print:
            stored = user.run_mqttreplicate.fill_gaps(
                fixer, [('weather/wx_binding', [(0, 1), (900, 1)])], 300)

        # One range at a time, with the response consumed in between.
        self.assertEqual(mock_print.call_count, 2)
        self.assertIn('weather/wx_binding (1 of 1): gap after', mock_print.call_args_list[0][0][0])
        self.assertIn('stored 1 of 1', mock_print.call_args_list[0][0][0])
        self.assertEqual(fixer.request_records.call_args_list, [
            mock.call('weather/wx_binding', 1, 'request/topic', 0, end_timestamp=300),
            mock.call('weather/wx_binding', 1, 'request/topic', 900, end_timestamp=1200),
        ])
        self.assertEqual(fixer.gen_replica_record.call_count, 2)
        self.assertEqual(stored, {'weather/wx_binding': 3})

    def test_the_fix_reports_stored_records_per_binding(self):
        self.assertEqual(
            user.run_mqttreplicate.format_fix_stored(
                {'weather/wx_binding': 3, 'weather/mem_binding': 1, 'monitor/wx_binding': 0}),
            ['Stored 4 archive records.',
             '  weather/wx_binding: 3 records.',
             '  weather/mem_binding: 1 record.',
             '  monitor/wx_binding: 0 records.'])

    def test_the_fix_reports_each_binding_position(self):
        fixer = mock.Mock()
        fixer.config.publish_qos = 1
        fixer.config.limit = 1000
        fixer.data_bindings = {}
        for name in ('weather/wx_binding', 'weather/mem_binding'):
            fixer.data_bindings[name] = {
                'request_topic': f'request/{name}',
                'dbmanager': user.run_mqttreplicate.BatchedWriter(mock.Mock(), batch_size=1000)}
        fixer.config.startup_max_tries = 2
        fixer.config.startup_wait_before_retry = 10
        fixer.gen_replica_record.side_effect = [iter([{'dateTime': 1}]),
                                                iter([{'dateTime': 2}])]

        with mock.patch('builtins.print') as mock_print:
            stored = user.run_mqttreplicate.fill_gaps(
                fixer, [('weather/wx_binding', [(0, 1)]),
                        ('weather/mem_binding', [(0, 1)])], 300)

        self.assertIn('weather/wx_binding (1 of 2): gap after',
                      mock_print.call_args_list[0][0][0])
        self.assertIn('weather/mem_binding (2 of 2): gap after',
                      mock_print.call_args_list[1][0][0])
        self.assertEqual(stored, {'weather/wx_binding': 1, 'weather/mem_binding': 1})

    def test_the_plan_selects_the_bindings_with_gaps(self):
        requester = configobj.ConfigObj({
            'weather': {'wx_binding': {'secondary_data_binding': 'secondarydb_binding'}},
        })

        options = SimpleNamespace(tolerance=0, max_gaps=10, binding=None)
        with mock.patch.object(user.run_mqttreplicate, 'scan_binding',
                               return_value=(4, [(600, 1)])):
            with mock.patch('builtins.print'):
                plans, failed = user.run_mqttreplicate.scan_plan({}, requester, 300, options)

        self.assertEqual(plans, [('weather/wx_binding', [(600, 1)])])
        self.assertFalse(failed)

    def test_the_plan_can_ignore_gaps_before_the_start(self):
        requester = configobj.ConfigObj({
            'weather': {'wx_binding': {'secondary_data_binding': 'secondarydb_binding'}},
        })

        options = SimpleNamespace(tolerance=0, max_gaps=10, binding=None, start=600)
        with mock.patch.object(user.run_mqttreplicate, 'scan_binding',
                               return_value=(4, [(0, 1), (900, 1)])):
            with mock.patch('builtins.print'):
                plans, _failed = user.run_mqttreplicate.scan_plan({}, requester, 300, options)

        self.assertEqual(plans, [('weather/wx_binding', [(900, 1)])])

    def test_the_plan_reports_an_unscannable_binding(self):
        requester = configobj.ConfigObj({
            'weather': {'cmon_binding': {'secondary_data_binding': 'secondary_cmon_binding'}},
        })

        options = SimpleNamespace(tolerance=0, max_gaps=10, binding=None)
        with mock.patch.object(user.run_mqttreplicate, 'scan_binding',
                               side_effect=ModuleNotFoundError('user.cmon')):
            with mock.patch('builtins.print'):
                plans, failed = user.run_mqttreplicate.scan_plan({}, requester, 300, options)

        self.assertEqual(plans, [])
        self.assertTrue(failed)

    def test_the_remaining_gaps_count_per_binding(self):
        requester = configobj.ConfigObj({
            'weather': {'wx_binding': {'secondary_data_binding': 'secondarydb_binding'}},
        })

        with mock.patch.object(user.run_mqttreplicate, 'scan_binding',
                               return_value=(10, [(600, 1), (900, 2)])):
            remaining = user.run_mqttreplicate.remaining_gaps({}, requester, 300, 0)

        self.assertEqual(remaining, {'weather/wx_binding': 2})

    def test_the_requester_options_default_tolerance_and_max_gaps(self):
        parser = user.run_mqttreplicate.build_parser()
        options = parser.parse_args(['requester'])

        user.run_mqttreplicate.check_requester_options(parser, options)

        self.assertEqual(options.tolerance, 0)
        self.assertEqual(options.max_gaps, 10)

if __name__ == '__main__':
    helpers.run_tests()
