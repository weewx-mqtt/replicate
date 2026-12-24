#
#    Copyright (c) 2026 Rich Bell <bellrichm@gmail.com>
#
#    See the file LICENSE.txt for your full rights.
#

''' Run mqttreplicate 'standalone'.'''
import argparse
import ast
import sys
import time

from pathlib import Path


def module_version():
    """ Return mqttreplicate.py's VERSION without importing it.

    Importing mqttreplicate needs the WeeWX and paho paths that process_locations()
    has not resolved yet, and --version has to answer before that.
    """
    source = (Path(__file__).resolve().parent / 'mqttreplicate.py').read_text(encoding='utf-8')
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == 'VERSION'
                                                for target in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError('mqttreplicate.py has no VERSION')


def catchup_options(options):
    """ The standalone 'catchup' options, as Requester configuration values.

    An option that was not given is left out, so the configuration file keeps its value.
    """
    applied = {}
    if options.end_timestamp is not None:
        applied['end_timestamp'] = str(options.end_timestamp)
    if options.limit is not None:
        applied['limit'] = str(options.limit)
    if options.chunk is not None:
        applied['chunk'] = str(options.chunk)
    if options.metadata_timestamps:
        applied['metadata_timestamps'] = 'true'
    return applied


TLS_SECTION = 'tls'

# The records between progress lines when the requester sets no 'limit'.
PROGRESS_RECORDS = 1000

# The records written per transaction. A commit per record is slow enough to dominate a large
# repair, and 200 is the chunk that WeeWX's addRecord commits internally anyway.
STORE_BATCH = 200


def binding_names(requester_section, only=None):
    """ Yield (instance, binding, secondary data binding) from the requester configuration.

    'only' limits the output to one 'instance/binding'. """
    for instance in requester_section.sections:
        if instance == TLS_SECTION:
            continue
        for binding_name in requester_section[instance].sections:
            name = f'{instance}/{binding_name}'
            if only is None or name == only:
                binding = requester_section[instance][binding_name]
                yield instance, binding_name, binding['secondary_data_binding']


def format_timestamp(timestamp):
    """ Render an epoch timestamp in the local time zone. """
    # Duplicated from weeutil so that --version and --help do not need the WeeWX paths.
    return time.strftime('%Y-%m-%d %H:%M:%S %Z', time.localtime(timestamp))


def parse_start(value):
    """ Parse a local date, optionally with a time, into an epoch timestamp. """
    text = value.strip().replace('T', ' ')
    for pattern in ('%Y-%m-%d', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S'):
        try:
            return int(time.mktime(time.strptime(text, pattern)))
        except ValueError:
            continue
    raise ValueError(f"invalid date/time '{value}', expected YYYY-MM-DD [HH:MM[:SS]]")


def format_duration(seconds):
    """ Render a remaining time as hours and minutes, or minutes and seconds. """
    seconds = max(int(seconds), 0)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f'{hours}h {minutes:02d}m'
    if minutes:
        return f'{minutes}m {seconds:02d}s'
    return f'{seconds}s'


def format_binding_status(name, index, total):
    """ The binding's name with its position among the bindings being processed. """
    return f'{name} ({index} of {total})'


def format_progress(stored, missing, timestamp, elapsed, status=None):
    """ The progress line for a range that is still being filled.

    'stored' is how many records the range has stored, 'timestamp' is the last one stored, and
    'elapsed' is the seconds since the range's request was published. 'missing' is how many
    records the range should hold, or None when only the responder knows: a backfill then
    reports the count without a total. 'status' names the binding and its position. """
    prefix = f'{status}: ' if status else ''
    rate = stored / elapsed if elapsed > 0 else 0
    if missing is None:
        return f'  {prefix}stored {stored}, at {format_timestamp(timestamp)}, {rate:.1f}/s.'
    percent = 100 * stored / missing if missing else 100
    remaining = (missing - stored) / rate if rate > 0 else 0
    return (f'  {prefix}stored {stored} of {missing} ({percent:.0f}%), '
            f'at {format_timestamp(timestamp)}, {rate:.1f}/s, {format_duration(remaining)} left.')


def format_gap_report(name, total, gaps, max_gaps=10):
    """ The report lines for one binding's archive table. """
    if not gaps:
        return [f'{name}: {total} records, no gaps.']

    missing = sum(count for _previous, count in gaps)
    lines = [f'{name}: {total} records, {len(gaps)} gaps, {missing} missing intervals.']
    for previous, count in gaps[:max_gaps]:
        lines.append(f'  after {format_timestamp(previous)}: {count} missing')
    if len(gaps) > max_gaps:
        lines.append(f'  ... {len(gaps) - max_gaps} more')
    return lines


def scan_binding(config_dict, secondary_name, interval, tolerance=0):
    """ Return (record count, gaps) for one configured secondary binding. """
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import weewx.manager
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    manager_dict = weewx.manager.get_manager_dict_from_config(config_dict, secondary_name)
    manager = weewx.manager.open_manager(manager_dict, initialize=False)
    try:
        return scan_archive(manager, interval, tolerance)
    finally:
        manager.close()


def format_fix_report(name, gaps, interval, max_gaps=10):
    """ The plan lines for one binding's gaps. """
    if not gaps:
        return [f'{name}: no gaps, nothing to request.']

    missing = sum(count for _previous, count in gaps)
    lines = [f'{name}: {len(gaps)} gaps, {missing} records to request.']
    for start, end in gap_requests(gaps, interval)[:max_gaps]:
        lines.append(f'  request {format_timestamp(start)} -> {format_timestamp(end)}')
    if len(gaps) > max_gaps:
        lines.append(f'  ... {len(gaps) - max_gaps} more')
    return lines


def record_word(count):
    """ The singular or plural of 'record' for a count. """
    return 'record' if count == 1 else 'records'


def format_backfill_report(name, total, newest):
    """ The plan line for one binding that the backfill will continue. """
    if newest is None:
        return f'{name}: no records; requesting the whole archive.'
    return (f'{name}: {total} existing {record_word(total)}, newest {format_timestamp(newest)}; '
            'requesting the rest.')


def format_backfill_result(name, stored, total, newest):
    """ The line for one binding the backfill has finished with. """
    newest_text = format_timestamp(newest) if newest is not None else 'none'
    return (f'{name}: stored {stored} {record_word(stored)}; '
            f'{total} {record_word(total)}, newest {newest_text}.')


def request_gaps(requester, name, ranges, qos, topic):
    """ Ask the responder for each range; return how many ranges were requested. """
    for start, end in ranges:
        requester.request_records(name, qos, topic, start, end_timestamp=end)
    return len(ranges)


def catchup_incomplete(requester, name):
    """ Whether a binding's catchup is still pending or ended without a complete response. """
    return name in requester.pending_catchup or name in requester.catchup_failures


class BatchedWriter:  # pylint: disable=too-many-instance-attributes
    """ Write one replica's records a batch per transaction, reporting the progress.

    The requester writes a binding's records one at a time, and WeeWX commits every addRecord()
    call, so a from-scratch restore is dominated by a commit per record. Buffering to the batch
    WeeWX commits internally anyway leaves what is stored unchanged. It is also the one place
    that sees every record of a range, whether the command stores it itself (the main binding)
    or the requester does (a secondary binding), so it reports the progress.
    """

    def __init__(self, manager, batch_size=STORE_BATCH, total_fn=None):
        self.manager = manager
        self.batch_size = batch_size
        self.total_fn = total_fn
        self.batch = []
        self.stored = 0
        self.reported = 0
        self.missing = None
        self.progress_every = 0
        self.status = None
        self.started = time.time()

    @property
    def sqlkeys(self):
        """Return the SQL keys from the wrapped manager, or a default if not available."""
        # Try to get sqlkeys from the wrapped manager
        if hasattr(self.manager, 'sqlkeys'):
            return self.manager.sqlkeys
        # If the wrapped manager doesn't have sqlkeys, return None or empty list
        return None

    def start_range(self, missing=None, progress_every=PROGRESS_RECORDS, status=None):
        """ Start counting a new range; 'missing' is its expected size, or None when unknown. """
        self.flush()
        self.stored = 0
        self.reported = 0
        self.missing = missing
        self.progress_every = progress_every
        self.status = status
        self.started = time.time()

    def addRecord(self, record):  # pylint: disable=invalid-name
        """ Buffer one record; the requester writes a binding's records through this. """
        self.batch.append(record)
        self.stored += 1
        if len(self.batch) >= self.batch_size:
            self.flush()
        if self.progress_every and self.stored - self.reported >= self.progress_every:
            self.reported = self.stored
            total = self.missing
            if total is None and self.total_fn is not None:
                total = self.total_fn()
            print(format_progress(self.stored, total, record['dateTime'],
                                  time.time() - self.started, self.status))

    def flush(self):
        """ Commit the buffered records; a rejected duplicate is logged and the rest are stored. """
        if not self.batch:
            return
        batch, self.batch = self.batch, []
        self.manager.addRecord(batch, log_success=False)

    def close(self):
        """ Commit what is buffered, then close the database. """
        self.flush()
        self.manager.close()


def batch_writes(requester):
    """ Write every replica through a batched writer; return {name: writer}.

    The requester writes secondary records through its bindings' 'dbmanager', so installing a
    writer there batches them too."""
    writers = {}
    for name, data_binding in requester.data_bindings.items():
        writer = BatchedWriter(data_binding['dbmanager'],
                               total_fn=lambda binding=name: requester.catchup_totals.get(binding))
        data_binding['dbmanager'] = writer
        writers[name] = writer
    return writers


def store_gap(writer, records):
    """ Store one range's records; return how many were stored.

    The range's progress is reported by the writer, which also counts the records the requester
    stores itself. """
    for record in records:
        writer.addRecord(record)
    writer.flush()
    return writer.stored


def filter_gaps(gaps, interval, start):
    """ Keep the gaps with a missing record at or after the start timestamp. """
    if start is None:
        return gaps
    return [(previous, missing) for previous, missing in gaps
            if previous + missing * interval >= start]


def scan_plan(config_dict, requester_section, interval, options):
    """ Scan the selected bindings and print the repair plan.

    Returns (plans, failed): plans is a list of (name, gaps), failed says whether a binding could
    not be scanned. """
    plans = []
    failed = False
    start = getattr(options, 'start', None)
    for instance, binding_name, secondary_name in binding_names(requester_section, options.binding):
        name = f'{instance}/{binding_name}'
        try:
            _total, gaps = scan_binding(config_dict, secondary_name, interval, options.tolerance)
        except Exception as exception:  # (want to catch all) pylint: disable=broad-exception-caught
            print(f'{name}: could not be scanned: {type(exception).__name__}: {exception}')
            failed = True
            continue

        gaps = filter_gaps(gaps, interval, start)
        for line in format_fix_report(name, gaps, interval, options.max_gaps):
            print(line)
        if gaps:
            plans.append((name, gaps))
    return plans, failed


def format_fix_stored(stored_by_binding):
    """ The summary lines for the records stored by a fix run. """
    total = sum(stored_by_binding.values())
    lines = [f'Stored {total} archive {record_word(total)}.']
    for name, count in stored_by_binding.items():
        lines.append(f'  {name}: {count} {record_word(count)}.')
    return lines


def fill_gaps(fixer, plans, interval):  # pylint: disable=too-many-locals
    """ Fill the gaps one at a time; return how many records each binding stored.

    Only one catchup per binding may be in flight: the requester keeps the window start, end and
    continuation per binding, so overlapping requests for the same binding would overwrite each
    other's state. Each gap is therefore requested and consumed before the next is requested. """
    # A gap of a million records takes hours, so its progress is reported every window; without
    # a 'limit' there is one response for the whole gap, hence the record count.
    progress_every = fixer.config.limit or PROGRESS_RECORDS
    stored_by_binding = {}
    for index, (name, gaps) in enumerate(plans, 1):
        status = format_binding_status(name, index, len(plans))
        writer = fixer.data_bindings[name]['dbmanager']
        topic = fixer.data_bindings[name]['request_topic']
        stored = 0
        for (previous, missing), (start, end) in zip(gaps, gap_requests(gaps, interval)):
            writer.start_range(missing, progress_every, status)
            request_gaps(fixer, name, [(start, end)], fixer.config.publish_qos, topic)
            # genStartupRecords' summary compares this gap's count with a cumulative total, so
            # the records are taken from the generator directly.
            records = fixer.gen_replica_record(fixer.config.startup_max_tries,
                                               fixer.config.startup_wait_before_retry,
                                               stop_on_catchup_complete=True)
            gap_stored = store_gap(writer, records)
            stored += gap_stored
            print(f'{status}: gap after {format_timestamp(previous)}: '
                  f'stored {gap_stored} of {missing}.')
        stored_by_binding[name] = stored
    return stored_by_binding


def remaining_gaps(config_dict,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                   requester_section, interval, tolerance, only=None, start=None):
    """ Re-scan the selected bindings; return {name: number of gaps left}. """
    remaining = {}
    for instance, binding_name, secondary_name in binding_names(requester_section, only):
        _total, gaps = scan_binding(config_dict, secondary_name, interval, tolerance)
        remaining[f'{instance}/{binding_name}'] = len(filter_gaps(gaps, interval, start))
    return remaining


def report_binding_gaps(config_dict,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                        name, secondary_name, interval, tolerance, max_gaps, start=None):
    """ Scan one binding and print its report. Returns (gaps found, scan failed). """
    try:
        total, gaps = scan_binding(config_dict, secondary_name, interval, tolerance)
    except Exception as exception:  # (want to catch all) pylint: disable=broad-exception-caught
        # One binding that cannot be opened must not hide the others.
        print(f'{name}: could not be scanned: {type(exception).__name__}: {exception}')
        return False, True

    gaps = filter_gaps(gaps, interval, start)
    for line in format_gap_report(name, total, gaps, max_gaps):
        print(line)
    return bool(gaps), False


def scan_archive(manager, interval, tolerance=0):
    """ Return (record count, gaps) for one manager's archive table. """
    total = manager.getSql(f'SELECT COUNT(*) FROM {manager.table_name}')[0]  # nosec B608 - table_name is from the DB manager
    timestamps = manager.genSql(f'SELECT dateTime FROM {manager.table_name} ORDER BY dateTime')  # nosec B608 - table_name is from the DB manager
    gaps = list(find_gaps((row[0] for row in timestamps), interval, tolerance))
    return total, gaps


def archive_extent(manager):
    """ Return (record count, newest timestamp) for one manager's archive table. """
    return manager.getSql(f'SELECT COUNT(*), MAX(dateTime) FROM {manager.table_name}')  # nosec B608 - table_name is from the DB manager


def backfill_plan(writers, requester_section, only=None):
    """ Return (name, record count, start, newest) for each binding a backfill continues.

    The responder's batch query excludes its start, so the newest record is the start that asks
    for everything after it; an empty archive asks for all of it. """
    plan = []
    for instance, binding_name, _secondary_name in binding_names(requester_section, only):
        name = f'{instance}/{binding_name}'
        total, newest = archive_extent(writers[name].manager)
        plan.append((name, total, 0 if newest is None else newest, newest))
    return plan


def gap_requests(gaps, interval):
    """ Return the (start, end) request ranges that fill the gaps.

    'start' is the record before the hole, which the responder's genBatchRecords() excludes, and
    'end' is the last missing slot, which it includes. """
    return [(previous, previous + missing * interval) for previous, missing in gaps]


def find_gaps(timestamps, interval, tolerance=0):
    """ Yield (previous, missing) for each gap in an ascending sequence of archive timestamps.

    'missing' is the number of archive intervals with no record between the two neighbours, so a
    step that is merely off the interval is not a gap. 'tolerance' is subtracted from each step
    before counting, for extensions that write records a little off the interval.
    """
    previous = None
    for timestamp in timestamps:
        if previous is not None:
            missing = (timestamp - previous - tolerance) // interval - 1
            if missing > 0:
                yield previous, missing
        previous = timestamp


typical_install_locations = {
    'pip': {
        'weewx_root': '~/weewx-data/',
        'user_root': '~/weewx-data/bin/user/',
        'bin_root': None,
        'config_file': '~/weewx-data/weewx.conf',
    },
    'package': {
        'weewx_root': '/etc/weewx/',
        'user_root': '/etc/weewx/bin/user/',
        'bin_root': '/usr/share/weewx/',
        'config_file': '/etc/weewx/weewx.conf',
    },
    'git': {
        'weewx_root': '~/weewx-data/',
        'user_root': '~/weewx-data/bin/user/',
        'bin_root': '~/weewx/src',
        'config_file': '~/weewx-data/weewx.conf',
    },
}

def common_options(parser, config_file=True):
    ''' Setup parsing for options that are common between the commands. '''
    parser.add_argument("--install-type", choices=["pip", "package", "git"],
                        help="The type of install used.",
                        default="package")
    parser.add_argument("--debug", choices=["on", "off"], default="on",
                        help="Turn WeeWX debug on/off.",)

    parser.add_argument("--weewx-root",
                        help="The WeeWX root directory.",)
    parser.add_argument("--user-root",
                        help="The user directory.",)
    parser.add_argument("--bin-root",
                        help="The location of the WeeWX executables.",)
    if config_file:
        parser.add_argument("--config-file",
                            help="The WeeWX configuration.",)

def requester_options(parser):
    ''' Setup parser when running as the requester. '''
    subparser = parser.add_parser('requester',
                                  description='Run MQTTReplicate as a requester in standalone mode.',
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    common_options(subparser)

    subparser.add_argument('--archive-delay', type=int, default=30,
                           help='The simulated archive delay in seconds.')

    subparser.add_argument('--end-timestamp', type=int,
                           help='Only request records up to this epoch timestamp.')
    subparser.add_argument('--limit', type=int,
                           help='The maximum number of records to request.')
    subparser.add_argument('--chunk', type=int,
                           help='Ask for a progress message every N records.')
    subparser.add_argument('--metadata-timestamps', action='store_true',
                           help='Ask for every record timestamp in the progress messages.')

    return subparser

def fix_options(parser):
    ''' Setup parser when filling the gaps in the replicated databases. '''
    subparser = parser.add_parser('fix',
                                  description='Fill the gaps in the replicated databases.',
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    common_options(subparser)

    subparser.add_argument('--binding',
                           help="Only fix this instance/binding, for example weather/wx_binding.")
    subparser.add_argument('--interval', type=int,
                           help='The archive interval in seconds. Defaults to archive_interval.')
    subparser.add_argument('--tolerance', type=int, default=0,
                           help='Seconds an interval may be stretched without being a gap.')
    subparser.add_argument('--max-gaps', type=int, default=10,
                           help='The number of gaps to report for each binding.')
    subparser.add_argument('--start', type=parse_start,
                           help='Only consider gaps at or after this local date/time '
                                '(YYYY-MM-DD [HH:MM[:SS]]).')
    subparser.add_argument('--dry-run', action='store_true',
                           help='Report the requests without making them.')

    return subparser

def backfill_options(parser):
    ''' Setup parser when completing the replicated databases. '''
    subparser = parser.add_parser('backfill',
                                  description='Complete the replicated databases from their newest record.',
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    common_options(subparser)

    subparser.add_argument('--binding',
                           help="Only backfill this instance/binding, for example weather/wx_binding.")
    subparser.add_argument('--end-timestamp', type=int,
                           help='Only request records up to this epoch timestamp.')
    subparser.add_argument('--limit', type=int,
                           help='The maximum number of records to request at a time.')
    subparser.add_argument('--chunk', type=int,
                           help='Ask for a progress message every N records.')
    subparser.add_argument('--metadata-timestamps', action='store_true',
                           help='Ask for every record timestamp in the progress messages.')
    subparser.add_argument('--dry-run', action='store_true',
                           help='Report the ranges without requesting them.')

    return subparser

def holes_options(parser):
    ''' Setup parser when scanning the replicated databases for gaps. '''
    subparser = parser.add_parser('holes',
                                  description='Scan the replicated databases for archive gaps.',
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    common_options(subparser)

    subparser.add_argument('--binding',
                           help="Only scan this instance/binding, for example weather/wx_binding.")
    subparser.add_argument('--interval', type=int,
                           help='The archive interval in seconds. Defaults to archive_interval.')
    subparser.add_argument('--tolerance', type=int, default=0,
                           help='Seconds an interval may be stretched without being a gap.')
    subparser.add_argument('--max-gaps', type=int, default=10,
                           help='The number of gaps to report for each binding.')
    subparser.add_argument('--start', type=parse_start,
                           help='Only consider gaps at or after this local date/time '
                                '(YYYY-MM-DD [HH:MM[:SS]]).')

    return subparser

def responder_options(parser):
    ''' Setup parser when running as the responder. '''
    subparser = parser.add_parser('responder',
                                  description='Run MQTTReplicate as a responder in standalone mode.',
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    common_options(subparser)

    return subparser

def configure_options(parser):
    ''' Setup parser when configuring MQTTReplicate. '''
    subparser = parser.add_parser('configure',
                                  description='''
Run MQTTReplicate in configure mode.
Configure mode provides utilities that make MQTTReplicate easier to configure.
See https://weewx-mqtt.github.io/replicate/configurator-mode/ for more information.
''',
                                  formatter_class=argparse.RawDescriptionHelpFormatter)

    common_options(subparser, config_file=False)
    subparser.add_argument('--create-example', help="Create an example MQTTReplicate configuration.")
    try:
        # Need to setup python path before importing - pylint: disable=import-outside-toplevel
        from user import weewx_common
        # Need to setup python path before importing - pylint: enable=import-outside-toplevel
    except ImportError:
        # WeeWX is not on the path yet: --version and the top-level help can still be answered.
        return subparser
    weewx_common.Configurator.add_common_options(subparser, conf_option='--conf',
                                                 conf_required=False, enable_option=True)
    return subparser

def process_locations(options):
    ''' Set the location of WeeWX bits and pieces. '''
    config_file = getattr(options, 'config_file', None)
    locations = {
        'weewx_root': options.weewx_root if options.weewx_root else typical_install_locations[options.install_type]['weewx_root'],
        'user_root': options.user_root if options.user_root else typical_install_locations[options.install_type]['user_root'],
        'bin_root': options.bin_root if options.bin_root else typical_install_locations[options.install_type]['bin_root'],
        'config_file': config_file if config_file else typical_install_locations[options.install_type]['config_file'],
    }

    for key, value in locations.items():
        locations[key] = value if value is None else str(Path(value).expanduser())

    if locations['bin_root']:
        sys.path.append(locations['bin_root'])

    if locations['user_root']:
        sys.path.append(str(Path(locations['user_root']).parent))

    return locations

def setup_config(config_file, debug):
    ''' Setup the config file. '''
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import weecfg
    import weeutil.logger
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    _config_path, config_dict = weecfg.read_config(config_file)

    config_dict['debug'] = 1 if debug == 'on' else 0
    weeutil.logger.setup('wee-replicate', config_dict)

    config_dict['Station'] = {
        'altitude': [0, 'foot'],
        'latitude': 0.0,
        'longitude': 0.0,
    }

    config_dict['Engine'] = {}
    config_dict['Engine']['Services'] = {}

    return config_dict

def calculate_sleep(archive_interval, archive_delay):
    ''' Calculate the amount of time to sleep until the start of the next interval. '''
    current_time = int(time.time() + 0.5)
    end_period_ts = (int(current_time / archive_interval) + 1) * archive_interval
    end_delay_ts = end_period_ts + archive_delay
    return end_delay_ts - current_time

def run_requester(options, config_dict, engine):  # pylint: disable=too-many-locals
    ''' Run as a requester in 'standalone mode'. '''
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import weeutil
    import mqttreplicate
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    archive_delay = options.archive_delay
    stn_dict = config_dict['MQTTReplicate']['Requester']
    stn_dict.update(catchup_options(options))
    archive_interval = weeutil.weeutil.to_int(stn_dict.get('archive_interval', 300))

    mqtt_requester = mqttreplicate.MQTTRequester(config_dict, engine)

    print("Calling genStartupRecords.")
    record_count = 0
    prev_datetime = 0
    start_time = time.time()
    for record in mqtt_requester.genStartupRecords(None):
        record_count += 1
        time_delta = record['dateTime'] - prev_datetime
        if time_delta != 300:
            print(f"Unexpected time delta: {time_delta}, record={record_count}, "
                  f"dateTime={weeutil.weeutil.timestamp_to_string(record['dateTime'])}.")
        prev_datetime = record['dateTime']
        if record_count % 1000 == 0:
            print(f"Record {record_count}: "
                  f"{weeutil.weeutil.timestamp_to_string(record['dateTime'])}.")

    run_time = time.time() - start_time
    print(f"Total record count: {record_count} in {run_time} seconds ({run_time/60} minutes).")

    sleep_amount = calculate_sleep(archive_interval, archive_delay)
    print(f"Sleeping {int(sleep_amount)} seconds.")
    time.sleep(sleep_amount)

    print("Calling genArchiveRecords.")
    record_count = 0
    for record in mqtt_requester.genArchiveRecords(None):
        record_count += 1
        print(f"Record {record_count}: "
              f"{weeutil.weeutil.timestamp_to_string(record['dateTime'])}.")

    mqtt_requester.closePort()

def run_fix(options, config_dict, engine):
    ''' Fill the gaps in the replicated archives. Returns the exit status. '''
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import mqttreplicate
    import weeutil.weeutil
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    requester_section = config_dict['MQTTReplicate']['Requester']
    interval = options.interval or weeutil.weeutil.to_int(requester_section.get('archive_interval', 300))

    plans, failed = scan_plan(config_dict, requester_section, interval, options)
    if failed:
        return 2
    if not plans or options.dry_run:
        return 0

    fixer = mqttreplicate.MQTTRequester(config_dict, engine, request_missing=False,
                                        subscribe_archive=False)
    try:
        batch_writes(fixer)
        stored = fill_gaps(fixer, plans, interval)
    finally:
        fixer.closePort()
    for line in format_fix_stored(stored):
        print(line)

    remaining = remaining_gaps(config_dict, requester_section, interval,
                               options.tolerance, options.binding,
                               getattr(options, 'start', None))
    for name, count in remaining.items():
        print(f'{name}: {count} gaps remain.' if count else f'{name}: no gaps.')
    return 1 if any(remaining.values()) else 0

def run_backfill(options, config_dict, engine):  # pylint: disable=too-many-locals
    ''' Complete each replicated archive from its newest record onwards. Returns the exit status. '''
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import mqttreplicate
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    requester_section = config_dict['MQTTReplicate']['Requester']
    requester_section.update(catchup_options(options))

    # The requester opens every configured binding, which creates a database that does not
    # exist yet; that is what makes this the command for a replica's first load.
    backfill = mqttreplicate.MQTTRequester(config_dict, engine, request_missing=False,
                                           request_total=True, subscribe_archive=False)
    status = 0
    try:
        writers = batch_writes(backfill)
        plans = backfill_plan(writers, requester_section, options.binding)
        for index, (name, before, start, newest) in enumerate(plans, 1):
            binding_status = format_binding_status(name, index, len(plans))
            print(format_backfill_report(binding_status, before, newest))
            if options.dry_run:
                continue
            writer = writers[name]
            # The responder's newest record is not known ahead of the request, so the range
            # has no total; its progress is reported every 'limit' records, like a gap's.
            writer.start_range(None, backfill.config.limit or PROGRESS_RECORDS, binding_status)
            request_gaps(backfill, name, [(start, backfill.config.end_timestamp)],
                         backfill.config.publish_qos,
                         backfill.data_bindings[name]['request_topic'])
            store_gap(writer, backfill.gen_replica_record(backfill.config.startup_max_tries,
                                                          backfill.config.startup_wait_before_retry,
                                                          stop_on_catchup_complete=True))
            total, newest = archive_extent(writer.manager)
            print(format_backfill_result(binding_status, total - before, total, newest))
            if catchup_incomplete(backfill, name):
                # The waiter gave up or the responder reported an incomplete response.
                print(f'{binding_status}: the catchup did not finish; '
                      'run the command again to continue.')
                status = 1
    finally:
        backfill.closePort()
    return status

def run_holes(options, config_dict):
    ''' Report the gaps in each replicated archive. Returns the exit status. '''
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import weeutil.weeutil
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    requester = config_dict['MQTTReplicate']['Requester']
    interval = options.interval or weeutil.weeutil.to_int(requester.get('archive_interval', 300))
    found = False
    failed = False
    for instance, binding_name, secondary_name in binding_names(requester, options.binding):
        binding_found, binding_failed = report_binding_gaps(
            config_dict, f'{instance}/{binding_name}', secondary_name,
            interval, options.tolerance, options.max_gaps,
            getattr(options, 'start', None))
        found = found or binding_found
        failed = failed or binding_failed

    if failed:
        return 2
    return 1 if found else 0

def run_responder(config_dict, engine):
    ''' Run as a responder in 'standalone mode' until interrupted. '''
    config_dict['MQTTReplicate']['Responder']['enable'] = True
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import mqttreplicate
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel
    mqtt_responder = mqttreplicate.MQTTResponder(engine, config_dict)
    try:
        while True:
            time.sleep(2)
    except KeyboardInterrupt:
        mqtt_responder.shutDown()

def run_configure(arg_parser, options):
    ''' Configure MQTTReplicate. Returns the exit status. '''
    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import mqttreplicate
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel
    return mqttreplicate.Configurator(arg_parser, options).run()

def preparse_locations(argv):
    ''' Resolve the location options before the parser is built.

    The configure options come from weewx_common, which can only be imported
    once process_locations() has put WeeWX on the path.
    '''
    pre_parser = argparse.ArgumentParser(add_help=False)
    common_options(pre_parser, config_file=False)
    pre_options, _ = pre_parser.parse_known_args(argv)
    return process_locations(pre_options)

def build_parser():
    """ The command line parser. """
    arg_parser = argparse.ArgumentParser()
    arg_parser.add_argument('--version', action='version', version=f'%(prog)s {module_version()}')

    subparsers = arg_parser.add_subparsers(dest='command')
    _ = requester_options(subparsers)
    _ = responder_options(subparsers)
    _ = holes_options(subparsers)
    _ = fix_options(subparsers)
    _ = backfill_options(subparsers)
    _ = configure_options(subparsers)
    return arg_parser


def main(argv=None):
    """ Run it. """

    argv = sys.argv[1:] if argv is None else argv
    locations = preparse_locations(argv) if argv[:1] == ['configure'] else None

    arg_parser = build_parser()
    options = arg_parser.parse_args(argv)
    if options.command is None:
        arg_parser.print_help()
        return 0

    if locations is None:
        locations = process_locations(options)
    if options.command == 'configure':
        return run_configure(arg_parser, options)

    # Need to setup python path before importing - pylint: disable=import-outside-toplevel
    import weewx.engine
    # Need to setup python path before importing - pylint: enable=import-outside-toplevel

    config_dict = setup_config(locations['config_file'], options.debug)

    # A scan needs no engine.
    if options.command == 'holes':
        return run_holes(options, config_dict)

    engine = weewx.engine.DummyEngine(config_dict)

    if options.command == 'fix':
        return run_fix(options, config_dict, engine)
    if options.command == 'backfill':
        return run_backfill(options, config_dict, engine)
    if options.command == 'requester':
        run_requester(options, config_dict, engine)
    elif options.command == 'responder':
        run_responder(config_dict, engine)
    return 0


if __name__ == '__main__':
    sys.exit(main())
