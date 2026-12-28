# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [1.3.0]

### Fixed

- The requester aborts startup when its subscriptions are not set within the connect timeout.
- Log connection and disconnect failures with their MQTT v5 reason code description
  instead of paho's generic `Unknown error`.
- `log_mqtt = true` logs paho's messages again; the requester also honours the option.
- Replicated secondary-binding records are written on the WeeWX driver thread, fixing SQLite
  `ProgrammingError` on the first replicated record.
- The responder treats `request_topic` as a prefix and appends its instance name, matching the
  requester. A responder that set `request_topic` to the full topic must now use the prefix (or
  remove the option).

### Changed

- Requester and Responder now send a configured `username` when no `password` is set instead of
  attempting an anonymous connection; both credentials are omitted from the sanitized
  configuration log.
- The MQTT connection runs on paho's network loop, retrying broker connectivity automatically.
  Responses are parsed on the WeeWX driver thread, and catchup publishing is paced in batches
  (`batch_size`, `batch_sleep`) with a bounded in-flight window (`inflight_limit`) and drained at
  shutdown (`wait_for_inflight`). `throttle_count` and `throttle_sleep` are replaced. A
  `publish_qos` of 1 is recommended for large catchups.
- At startup, the requester finishes filling its archive as soon as the responder reports that
  it has sent the last record, instead of waiting out the startup retry timeout. An older responder
  still works: the timeout remains as the fallback.
- A startup catchup that loses a request or response no longer stalls that binding: the window is
  requested again after `catchup_retry_after` seconds (default 60, `0` disables) from the last
  record received. Lost windows, incomplete responses, and the responder's version are reported
  in the log, and an old responder is distinguished from an incomplete reply.
- Large catchups can be fetched in windows: `limit` caps the records per response (`max_limit` on
  the responder), metadata progress can be requested with `chunk` and `metadata_timestamps`, and
  `end_timestamp` bounds a range. The requester asks for the next window only after storing the
  previous one, keeping the broker queue bounded for a slow replica.
- Live archive records that arrive while a binding is still catching up at startup are held until
  the catchup ends, so an interrupted backfill resumes from where it stopped instead of jumping to
  the newest record. When it finishes only records newer than the catchup are stored; a timed-out
  catchup releases them, and shutdown drops them.
- The responder bounds in-flight publishes (`inflight_limit`, default 50), retries a refused
  publish instead of dropping the record, and reports a response it could not publish in full;
  the requester logs the failure.
- The configuration validator and configurator now come from `weewx_common` (API 1.2), and direct
  logging and in-flight draining from `user.mqttcommon` (API 1.3).
- The command line lives in `run_mqttreplicate.py`: `configure` replaces `mqttreplicate.py
  configure`, and `responder` runs until interrupted and shuts down cleanly, replacing
  `mqttreplicate.py respond`. `requester` scans for archive gaps by default, with `--fix` and
  `--backfill` for updates; the old standalone requester run and its `--archive-delay` option are
  removed. `mqttreplicate.py` is now only the WeeWX driver and service; its `request` command is
  removed.

### Added

- `run_mqttreplicate.py requester` scans replicas for archive gaps; `requester --fix` fills the
  gaps; `requester --backfill` completes an archive from its newest record and creates a missing
  database. `--fix` and `--backfill` write records 200 per transaction and report progress with
  percentage and time left (and the binding's position among the bindings being processed).
- `run_mqttreplicate.py configure` provides `--validate`, `--create-example` and `--print-configspec`
  for the whole `[MQTTReplicate]` stanza.
- TLS support with a `[[[tls]]]` subsection (`enable`, `ca_certs`, `certfile`, `certs_required`,
  `ciphers`, `keyfile`, `tls_version`); `tls` is a reserved instance name, and the two sides can
  configure TLS independently.
- Broker authentication with `username` and `password`.
- The install template documents the responder batching options and notes that the requester is
  enabled by the station type.
- A requester binding can replicate a subset of the responder's archive fields and rename them
  into its local database: `ignore_fields` and `replicate_fields` on the binding, and a
  `[[[[[fields]]]]]` section per field with `name` and `ignore`. `dateTime` and `usUnits` are always
  kept, and a rename to a column the local database lacks is logged at startup. The responder is
  unchanged.

## [1.1.0]

- Start the changelog. Earlier release history is in the git history and GitHub releases.
