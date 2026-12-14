---
title: As The Requester
parent: Running 'Standalone'
nav_order: 1
---

## Catchup options

These command line options apply to the 'catchup' and override the same option in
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

`holes` reports the gaps in each replicated archive.
It is read-only: it opens the databases, reads the archive timestamps in order and prints what is
missing.

```shell
python3 run_mqttreplicate.py holes --install-type git --config-file ~/weewx-data/weewx.conf
```

The same connection options as the other commands apply (`--install-type`, `--weewx-root`,
`--user-root`, `--bin-root`, `--config-file` and `--debug`).

### --binding

Only scan `instance/binding`, for example `weather/wx_binding`.
The default scans every binding in `[[Requester]]`.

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

The exit status is 0 when no gaps are found, 1 when a binding has gaps, and 2 when a binding could
not be scanned: a database schema module that is not importable is reported for that binding and
the scan continues with the rest.

Running the script from a source checkout needs the WeeWX `user` directory first on the path (for
example `PYTHONPATH=~/weewx-data/bin`); otherwise the extension's own `bin/user` wins and extension
schemas such as `user.cmon` cannot be imported.

## Repairing gaps

`fix` fills the gaps that `holes` reports, using the responder as the source.
Stop WeeWX first: the command writes to the replicated databases, and two writers on one SQLite
database are not supported.

```shell
python3 run_mqttreplicate.py fix --install-type git --config-file ~/weewx-data/weewx.conf --dry-run
```

It takes the same options as `holes`. The plan is always printed; `--dry-run` stops after it.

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
1000 when `limit` is 0) it prints the count, the last record stored, the rate and the time left.

```shell
  stored 250000 of 1080000 (23%), at 2019-03-04 12:35:00 EST, 8.1/s, 28h 34m left.
```

Afterwards the command scans again and reports the gaps that remain, for each binding.

The exit status is 0 when no gaps remain, 1 when some do, and 2 when a binding could not be scanned.

**Note:** a gap that the primary archive does not have cannot be filled.
The request comes back empty, the re-scan still reports the gap, and the exit status is 1.
That is the correct outcome for a station outage, not an error to retry.

**Note:** the responder must understand `end_timestamp`.
An older responder ignores the range and sends everything after the start.
