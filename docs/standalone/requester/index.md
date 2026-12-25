---
title: As The Requester
parent: Running 'Standalone'
nav_order: 1
---

## Running the requester

`requester` scans the replicated archives for gaps by default. Add a mode option to request
records from the responder:

- `requester` scans each replicated archive; it is read-only and safe while `weewxd` runs.
- `requester --fix` fills the gaps that the scan reports.
- `requester --backfill` completes each archive from its newest record.

All three modes take the common connection options (`--install-type`, `--weewx-root`,
`--user-root`, `--bin-root`, `--config-file` and `--debug`).
`--binding` limits any mode to one `instance/binding`, for example `weather/wx_binding`; the
default processes every binding in `[[Requester]]`.

## Catchup options

These command line options apply to `--backfill` and override the same option in
`[[Requester]]`. An option that is not given leaves the value from the configuration file in
place.

### --end-timestamp

Only request archive records up to this epoch timestamp.
Overrides `limit`.

### --limit

The maximum number of records to request.
The responder may send fewer, if its `max_limit` is lower.

### --chunk

Ask the responder for a progress message every N records.
The responder raises the value to its `batch_size`.

### --metadata-timestamps

Ask for the timestamp of every record in the progress messages.
Use it with `--chunk`, so each message stays small.

## Scanning for gaps

`requester` reports the gaps in each replicated archive.
It is read-only: it opens the databases, reads the archive timestamps in order and prints what is
missing.

```shell
python3 run_mqttreplicate.py requester --install-type git --config-file ~/weewx-data/weewx.conf
```

The scan options also apply to `--fix`.

### --interval

The archive interval, in seconds.
The default is the requester's `archive_interval`.

### --tolerance

Seconds an interval may be stretched before it counts as a gap.
Set it for an extension that writes records a little off the interval.
The default is 0.

### --max-gaps

The number of gaps reported for each binding.
The default is 10.

### --start

Only consider gaps with a missing record at or after this local date or date and time.
The date is `YYYY-MM-DD`; a time (`HH:MM` or `HH:MM:SS`) is optional, and a `T` may separate them.
The default considers every gap.

The exit status is 0 when no gaps are found, 1 when a binding has gaps, and 2 when a binding could
not be scanned: a database schema module that is not importable is reported for that binding and
the scan continues with the rest.

Running the script from a source checkout needs the WeeWX `user` directory first on the path (for
example `PYTHONPATH=~/weewx-data/bin`); otherwise the extension's own `bin/user` wins and extension
schemas such as `user.cmon` cannot be imported.

## Repairing gaps

`requester --fix` fills the gaps that the default scan reports, using the responder as the source.
Stop WeeWX first: it writes to the replicated databases, and two writers on one SQLite database are
not supported.

```shell
python3 run_mqttreplicate.py requester --fix --install-type git --config-file ~/weewx-data/weewx.conf --dry-run
```

It takes the scan options above and `--binding`. The plan is always printed; `--dry-run` stops
after it.

Each gap becomes one request, from the record before the hole to the last missing record.
The start is the record before the hole because the responder's batch query excludes its start; the
end is inclusive.
A gap larger than `limit` is fetched in windows like any other 'catchup', and the range is repeated
for each window.
The gaps are repaired one at a time: the requester keeps a binding's window start, end and
continuation per binding, so two requests for the same binding at once would overwrite each other.

The main binding's records are stored by the command itself, because there is no engine to store
them; the secondary bindings' records are written by the driver while it processes the responses.
They are written one transaction per batch of 200, not one per record, which is what lets a
million-record gap finish in hours rather than days.
A gap that takes many windows reports its progress while it runs: every `limit` records (or every
1000 when `limit` is 0) it prints the count, the last record stored, the rate and the time left,
prefixed with the binding and its position among the bindings being repaired.

```shell
  weather/wx_binding (1 of 4): stored 250000 of 1080000 (23%), at 2019-03-04 12:35:00 EST, 8.1/s, 28h 34m left.
```

Afterwards the command prints the records stored for each binding and scans again to report the
gaps that remain.

The exit status is 0 when no gaps remain, 1 when some do, and 2 when a binding could not be scanned.

**Note:** a gap that the primary archive does not have cannot be filled.
The request comes back empty, the re-scan still reports the gap, and the exit status is 1.
That is the correct outcome for a station outage, not an error to retry.

**Note:** the responder must understand `end_timestamp`.
An older responder ignores the range and sends everything after the start.

## Completing an archive

`requester --backfill` fills each replicated archive from its newest record to the responder's
newest.
Stop WeeWX first, as for `--fix`.

```shell
python3 run_mqttreplicate.py requester --backfill --install-type git --config-file ~/weewx-data/weewx.conf --dry-run
```

This is the mode for a replica with no records at all, or whose newest records are far behind the
primary: `--fix` only fills the holes *between* records, so it cannot seed a new database and finds
nothing to do when only the tail is missing.

It takes the catchup options above, `--binding` and `--dry-run`.
`--end-timestamp` stops short of the responder's newest, and `--limit` bounds each response.

Every configured binding is opened, and a database that does not exist yet is created with the
schema its database section describes, exactly as WeeWX does at startup.
That makes `requester --backfill` the first thing to run on a new replica host, before WeeWX has
ever started there.

The plan is printed before anything is requested; `--dry-run` stops after it.

```shell
weather/wx_binding (1 of 5): 80000 existing records, newest 2025-06-01 00:00:00 EST; requesting the rest.
weather/mem_binding (2 of 5): no records; requesting the whole archive.
```

Each binding's lines carry the binding's position among the bindings being processed.

A request starts at the newest stored record, which the responder's batch query excludes, so a run
continues where the previous one stopped; an empty archive starts at timestamp 0 and asks for
everything the responder has.

Each binding is then requested and consumed before the next one, in windows of `limit` records, with
the records written a batch of 200 per transaction. The initial request asks the responder for the
range's total record count, so a progress line follows every `limit` records (or every 1000 when
`limit` is 0), for the secondary bindings as well, with a percentage and the time left:

```shell
  weather/wx_binding (1 of 5): stored 250000 of 330000 (76%), at 2019-03-04 12:35:00 EST, 8.1/s, 2h 46m left.
```

An older responder omits the count, and the line carries only the stored count and rate. Each
binding ends with what it now holds.

```shell
weather/wx_binding (1 of 5): stored 250000 records; 330000 records, newest 2025-11-20 00:00:00 EST.
```

The exit status is 0 when every catchup reported that its archive is complete, and 1 when one did
not: its binding went `startup_max_tries * startup_wait_before_retry` seconds without a record.
Run the command again to continue; it resumes from the newest record, so nothing is written twice.

Follow it with `requester` to see what is left. Interior gaps that the primary also has no record
for stay reported, as they are for `--fix`.
The whole procedure for a replica that has no records at all is in
[Creating a Replica](../../creating-a-replica/).
