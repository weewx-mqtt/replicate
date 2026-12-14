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
