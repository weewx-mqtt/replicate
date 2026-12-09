# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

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
