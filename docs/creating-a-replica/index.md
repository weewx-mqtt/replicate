---
title: Creating a Replica
nav_order: 5
---

## Two ways

A requester's databases are a copy of the responder's, and there are two ways to make that copy.

1. **Copy the database files.** If you can reach the primary's files, or another replica's, copy
   them. Nothing crosses MQTT, the result is the primary's archive as it stands, and the startup
   'catchup' that follows has only the records written since the copy to fetch.
2. **Ask for everything.** When the files cannot be copied, `requester --backfill` fetches the
   archive through the responder, writing 200 records per database transaction instead of one.

Both are done with WeeWX stopped on the replica. WeeWX is started last, and it asks for whatever
changed in between.

## First, make the two sides agree

The requester and the responder must describe the same bindings.

- An instance name and binding name have to match exactly. `[[[weather]]]` and `[[[[wx_binding]]]]`
  on the requester are `weather/wx_binding`, and the responder needs that same pair.
- Exactly one binding on each side is `type = main`: the database WeeWX stores its archive in.
- Each requester binding's `secondary_data_binding` names the *local* database binding that receives
  the records. That local database is the replica.

A mismatch is not a startup failure. A response whose `data_binding` the requester does not know is
dropped with a line in the log, so the binding simply stays empty; check for that log line before
suspecting the broker or the network.

The replica's schema must be the primary's: an archive schema that has the observation types the
primary records, of the same SQL types. An extension's schema on the primary (say `user.cmon`) needs
the same module on the replica. Observations the replica's schema does not have are dropped from
each record as it is written, without an error.

The responder must be version 1.3.0 or later. An earlier one does not send the metadata that ends a
response window, so the requester cannot tell a finished archive from a paused one.

## Copying the databases

1. Stop `weewxd` on the replica. If it has run since the bindings were added, it has already created
   empty databases and started asking for records; the copy replaces them.
2. Copy each database the `[[Requester]]` bindings name. The file is the `database_name` of the
   database section that a binding's `secondary_data_binding` points at - on the primary, typically
   `archive/weather.sdb`. Copy from the primary or from another replica; both hold the same archive.
3. Start `weewxd`. The requester reads each copy's newest record and requests only what came after
   it, so the log shows a `Request 'catchup' ... payload/timestamp` per binding and then
   `Startup catchup finished`.
4. Optionally run `requester` to confirm the copy: it only reads, so it is safe while `weewxd` runs.

Only the replica databases are copied. A host's own station and monitor databases are its own.

Copying a file that is being written is the one risk, and it is easy to avoid.

- Stop `weewxd` on the primary for the copy. It takes a few seconds, and a plain `cp` or `rsync` is
  then exactly consistent.
- If the primary has to keep running, use SQLite's backup command, which takes a consistent snapshot
  of a live database:

```shell
sqlite3 ~/weewx-data/archive/weather.sdb ".backup '/tmp/weather.sdb'"
```

WeeWX's SQLite defaults keep the rollback journal, not WAL, so there is no `-wal` file to carry
along and a copy taken while nothing writes is the one file.

## Asking for everything

1. Configure the requester, and stop `weewxd` on the replica.
2. `requester --backfill --dry-run` prints what it will request. Then run it without `--dry-run`. An
   exit status of 1 means a binding's catchup ran out of wait; run it again, and it resumes from that
   binding's newest record.
3. `requester` reports gaps between the records fetched. A window the primary has no data for is a
   gap that `requester --fix` cannot fill either; any other gap is repaired by `requester --fix`.
4. Start `weewxd`. It asks for the records written since the newest backfilled one, which is a
   window or two.

`requester --backfill` creates databases that do not exist, using the schema their database section
names, so step 1 works on a host where WeeWX has never run. Use `--binding` to do one binding at a
time.

See [standalone](../standalone/requester/) for the options of `requester`, `requester --fix` and
`requester --backfill`.

## Why the batch matters

| how the records arrive | transactions |
| --- | --- |
| a copied database file | none |
| `requester --backfill` and `--fix` | one per 200 records |
| the driver's startup 'catchup' | one per record |

An insert is nearly free; a commit is not. Each transaction appends to the rollback journal and
syncs it before it returns, so a replica filled one record at a time is limited by the number of
commits, not by the size of the archive.

WeeWX's `addRecord()` accepts a list of records and commits it in one transaction, in chunks of 200,
which is the batch `requester --backfill` and `requester --fix` use. Both pass `log_success=False`
as well, so a batch does not log 200 lines. A duplicate inside a batch is rejected record by record
and the rest of the batch is stored, so re-running the same range is harmless.

The driver itself cannot batch the main binding. Those records go through WeeWX's
`NEW_ARCHIVE_RECORD` event, and `StdArchive` performs the insert, one record per event and
transaction; the event is also how every service sees each record. The secondary bindings are
written by the requester as each record arrives - a batch of one.

Daily summary tables (`archive_day_*`) need no separate step. The binding's manager
(`weewx.manager.DaySummaryManager` or `WXDaySummaryManager`, set by `manager` in the database
binding) updates them as part of each archive insert, in the same transaction, so
`requester --backfill` and `requester --fix` maintain them too. A binding configured with plain
`weewx.manager.Manager` has no daily
summaries in any mode. A duplicate archive record is rejected before its summary is updated.

The cost is visible in the log. On one Raspberry Pi deployment, five bindings settled at about 3
main records a second, which is most of a day per few hundred thousand records and days for a
million. Filling the same archive with `requester --backfill` takes a fraction of that, and copying
the file takes minutes. That is why the copy is the first choice.

If a replica is left to the driver, `log_success = false` under `[StdArchive]` silences the
per-record `Added record ...` line. It does not change how long the fill takes.
