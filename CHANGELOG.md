# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed

- log_mqtt option works again.

### Changed

### Added

- backfill

- fix

### Removed

- `run_mqttreplicate.py backfill` completes each replicated archive from its newest record to the
  responder's newest, and creates a database that does not exist yet. `fix` repairs the holes
  between existing records, so a new replica — or one whose newest records are behind the primary —
  had to be filled by the driver's startup 'catchup', one committed record at a time. Both commands
  also write a binding's records a batch of 200 per transaction when the requester stores them
  itself (the secondary bindings), rather than one transaction per record.

- The responder can include the requested range's record count (`total_count`) in its metadata when
  the request asks for it with `total = true`; only the initial request asks, so a windowed catchup
  counts its range once. `backfill` uses it for the `stored N of M (%) ... left` progress line,
  falling back to the stored count and rate with an older responder.

- A 'catchup' window that goes unanswered is requested again after `catchup_retry_after` seconds
  (default 60, `0` disables), from the last record received. Previously a request or a response
  lost in transit — a responder that is restarting has no subscription yet, so the broker discards
  the request — left that binding pending for ever: its live archive records stayed held and the
  replica stopped growing while the other bindings kept advancing.

- `log_mqtt = true` logs paho's messages again. The MQTT wrapper passes the log callback three
  arguments (`userdata`, `level`, `message`), the same as every other callback it forwards, but the
  requester's and the responder's handlers took paho's four. The call failed on entry and paho
  swallows errors from `on_log`, so nothing was ever logged. The requester also wired the callback
  regardless of `log_mqtt`; it now honours the option, as the responder does.
- The responder ends a 'catchup' response with a metadata message (UserProperty
  `message_type = metadata`) carrying the record count, first and last timestamps and whether the
  response is final. The requester ends the startup 'catchup' when that message arrives instead of
  waiting out `startup_max_tries * startup_wait_before_retry`, and logs when the responder reports
  that it could not publish the whole response. Metadata is sent only when the requester asks for
  it, so a previous requester keeps working unchanged against a new responder.
- The requester can bound a 'catchup' with `limit` (records per response) and `end_timestamp`, and
  ask for progress with `chunk` (a metadata message every N records, raised to the responder's
  `batch_size`) and `metadata_timestamps` (the sent timestamps). The responder caps a response with
  `max_limit` and reports `has_more` when it stopped early. An `end_timestamp` ends the range
  without removing the per-response `limit`, so a bounded range is still fetched window by window.
  All of these are also available to the standalone requester as `--limit`, `--end-timestamp`,
  `--chunk` and `--metadata-timestamps`.
- With `limit` set, a large 'catchup' is fetched window by window: the responder stops at the
  limit (or its `max_limit`) and reports that more records are available, and the requester asks
  for the next window from the last record it received, only after it has consumed the previous
  one. The responder's window therefore follows the replica's actual progress, which is what bounds
  the broker's per-client queue for a slow replica. The responder needs no change, and a requester
  that leaves `limit` at 0 still gets a single response.
- The requester parses the responses on the WeeWX driver thread instead of paho's network thread,
  so a large 'catchup' no longer keeps the network thread from reading the socket, and the broker's
  per-client queue is drained at socket speed.
- The responder bounds the records it hands to paho with `inflight_limit` (default 50, `0` means no
  limit) and retries a refused publish instead of dropping the record. A response that still cannot
  be published in full is reported in its metadata. paho's queued writes are flushed before the
  disconnect, which is what a QoS of 0 leaves behind. A `publish_qos` of 1 is recommended for large
  'catchups'.
- The requester names a response window that lost records, an error naming the binding and both
  counts; a timed-out catchup says how far it got and whether an old responder or an incomplete
  response is to blame, and a refused request publish is logged instead of waiting out the retry
  budget.
- The metadata message carries the responder's version (`responder_version`), and the requester
  logs it once per binding, so a log records which build answered. A catchup that ends without a
  final metadata now distinguishes an old release (no metadata at all) from responses that did
  not complete.
- Live archive records that arrive while a binding is catching up are held until its 'catchup'
  ends, so an interrupted backfill can resume. Previously they were stored at once, which moved the
  replica's newest timestamp to the present and left the middle of the archive unrepaired. When the
  catchup completes only the live records it did not cover are stored; a timed-out catchup releases
  them, and a shutdown drops them so the next start asks for them again.
- `run_mqttreplicate.py fix` fills the gaps that `holes` reports: one request per gap, bounded by
  `end_timestamp`, one gap at a time, with the main binding's records stored by the command and a
  re-scan that reports what is left. It runs offline, and `--dry-run` prints the plan without
  requesting anything. A gap that spans many windows reports its progress as it goes: every
  `limit` records (or every 1000 when `limit` is 0) it prints the count, the last record stored,
  the rate and the time left. The records are written one transaction per batch of 200 instead of
  one per record, which is what makes a repair of a million records practical.
- `run_mqttreplicate.py holes` scans the replicated archives for gaps. It reports the record count,
  the gaps and the missing intervals for each binding, and exits 1 when a binding has gaps (2 when
  one could not be scanned). It is read-only and needs only the configuration.
- The requester and responder support TLS with a `[[[tls]]]` subsection (`enable`, `ca_certs`,
  `certfile`, `certs_required`, `ciphers`, `keyfile`, `tls_version`), using the shared
  `mqttcommon.configure_tls()`. `tls` is now a reserved instance name, and the two sides can use
  different TLS settings. The install template ships `enable = false`.
- The requester and responder can authenticate to the broker with `username` and `password`. Set
  both or neither; a blank or missing pair connects anonymously. The two sides connect
  independently and can use different credentials. `configure --validate` reports a section that
  sets only one of the two options.
- The responder now treats `request_topic` as a prefix and appends its instance name, matching the
  requester. The install template sets `request_topic = replicate/request` in both sections, but the
  requester published to `replicate/request/{instance name}` while the responder subscribed to
  `replicate/request`, so catch-up requests were never answered. A responder config that set
  `request_topic` to the full topic, including the instance name, must now use the prefix instead
  (or remove the option).
- `configure --validate` reports a `[[Requester]]`/`[[Responder]]` `request_topic` prefix mismatch
  for a local, enabled pair instead of leaving it to fail silently at runtime.
- The requester writes replicated secondary-binding records on the WeeWX driver thread instead of
  paho's network thread. SQLite connections are bound to the thread that opened them, so the
  callback now only queues the records. Fixes `ProgrammingError: SQLite objects created in a
  thread can only be used in that same thread` on the first replicated secondary record.
- `mqttreplicate.py configure` provides configure-mode actions for the whole `[MQTTReplicate]`
  stanza, including `--validate`, `--create-example` and `--print-configspec`. `--validate`
  checks the structure and the requester/responder instance, `main` and `[DataBindings]`
  semantics, and the requester/responder binding pairing when the local responder is enabled and
  the requester is the station driver.
- The shared `weewx_common` configuration validator and configurator are adopted; the extension
  now requires `weewx_common` API 1.2.
- The install template documents the responder batching options (`batch_size`, `batch_sleep`,
  `wait_for_inflight`, `log_msg_count`) and notes that the requester is enabled by the station
  type.
- Catchup publishing is batched (`batch_size`, default 200, and `batch_sleep`), with in-flight
  publishes drained at each batch boundary and again at shutdown (`wait_for_inflight`).
  `throttle_count` and `throttle_sleep` are replaced.
- Direct logging and the bounded in-flight drain now come from the shared `user.mqttcommon` (API 1.3).
- The MQTT connection now runs on paho's network loop instead of a custom loop thread; broker
  connectivity retries automatically until the broker is reachable, and catchup publishing is bounded
  by a fixed in-flight window before further records are sent.

## [1.1.0]

- Start the changelog. Earlier release history is in the git history and GitHub releases.
