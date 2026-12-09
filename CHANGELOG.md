# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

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
