---
title: Catchup Protocol
parent: Configuring MQTTReplicate
nav_order: 3
---

## The 'catchup' protocol

When the requester starts, it asks the responder for every archive record after the newest
record it already has. The responder streams those records back on the requester's response
topic. This page describes the MQTT v5 properties and messages that make that exchange bounded
and observable.

The exchange is optional on both ends:

- A requester that does not ask for metadata gets none, which is what every requester did before
  this protocol existed.
- A responder that does not send metadata leaves the requester to end the 'catchup' on
  `startup_max_tries` and `startup_wait_before_retry`, as before.

Nothing in the record format changes: a record is still the JSON object produced by WeeWX's
`genBatchRecords`.

## The exchange

```mermaid
sequenceDiagram
    participant Requester
    participant Broker
    participant Responder

    Requester->>Broker: PUBLISH request topic
    Note over Requester,Broker: payload: start timestamp<br/>data_binding, metadata=true, total<br/>ResponseTopic, limit, chunk, timestamps
    Broker->>Responder: PUBLISH request topic

    Responder->>Responder: genBatchRecords(start, end)
    Note over Responder: published in batches of batch_size<br/>metadata every chunk records

    loop every record
        Responder->>Broker: PUBLISH response topic
        Broker->>Requester: PUBLISH response topic
    end

    Responder->>Broker: PUBLISH response topic (metadata)
    Broker->>Requester: PUBLISH response topic (metadata)
    Note over Broker,Requester: final=true, record_count, has_more

    Requester->>Requester: store the records, end the catchup
```

The requester asks on `{request_topic}/{instance name}`; the records and the metadata messages
come back on the request's `ResponseTopic`. Live archive records use `archive_topic` instead and
never carry metadata, so they cannot be mistaken for a 'catchup' response.

## The request

The requester publishes to `{request_topic}/{instance name}`. The payload is the start
timestamp (epoch seconds); the records after it are requested. Options are MQTT v5
`UserProperty` entries, separate from the payload.

| UserProperty | Required | Meaning |
| --- | --- | --- |
| `data_binding` | yes | The `{instance name}/{binding name}` whose records are requested. |
| `metadata` | no | `true` asks the responder to send the metadata messages below. |
| `limit` | no | The maximum number of records in one response. Clamped by the responder's `max_limit`. |
| `end_timestamp` | no | The last record wanted (epoch seconds, inclusive); bounds the range, not the response. |
| `chunk` | no | Ask for a metadata message every `chunk` records; values below `batch_size` are raised to it. |
| `timestamps` | no | `true` asks for the record timestamps in each metadata message. |
| `total` | no | `true` asks for `total_count`, the request range's record count, in the metadata. Only the initial request needs it. |

`limit` and `end_timestamp` bound different things: the `end_timestamp` ends the range, and `limit`
ends each response, with `has_more` reporting that the range has more records. Both are unset by
default. Every requester version that supports this protocol adds `metadata` to its requests.

The `end_timestamp` is mainly useful when running the requester
[standalone](../../standalone/requester/): a normal requester asks for everything it is missing, and
a [repair](../../standalone/requester/) asks for one range at a time.

## The response

The responder publishes the records and then the metadata messages to the `ResponseTopic` of the
request. Every message carries a `data_binding` `UserProperty`. The responder sets
`message_type` only on a metadata message, where it is `metadata`; a record never carries it, so
the record format is unchanged. The requester reads a missing `message_type` as a record, and
logs and drops any other value, so a future message type is never mistaken for a record.

The responder publishes the metadata messages on the same client and topic as the records, and
the final one after the last record, so MQTT's ordering guarantees that it cannot arrive before
them.

### Metadata payload

The metadata payload is a JSON object.

| Key | Meaning |
| --- | --- |
| `chunk` | The 1-based sequence number of this metadata message within the response. |
| `record_count` | The number of records this message covers. `0` for a response with no records. |
| `first_timestamp` | The `dateTime` of the first record this message covers; `null` when there are none. |
| `last_timestamp` | The `dateTime` of the last record this message covers; `null` when there are none. |
| `final` | `true` for the last metadata message of the response. |
| `has_more` | `true` when the responder stopped at a limit and more records remain; set on the final message. |
| `incomplete` | `true` when the response could not be published in full; `error` then has the reason. |
| `error` | The reason the response is incomplete; present only when `incomplete` is `true`. |
| `responder_version` | The extension version of the responder that sent this message. |
| `timestamps` | The `dateTime` of every record this message covers, when `timestamps` was requested. |
| `total_count` | The number of records in the request's range when the response began; present only when the request asked for `total`. |

Each metadata message describes the records it covers, not the response as a whole. A requester
that wants the count of this response adds `record_count` across the messages. `total_count` is
the size of the request's entire range, so when `limit` stops the response early it includes the
records left for later windows. A requester asking for progress keeps the first total across the
continuation windows and does not ask for another.

When the request asks for `total`, the responder sends an opening metadata message before the
records, with `record_count` 0, `final` false and `total_count`, so the requester knows the total
before its first progress line. The records follow it and the response ends with the final
metadata as usual.

The requester logs the first `responder_version` it sees for each binding, so the log records which
build answered and when it changed.

A response always ends with exactly one metadata message, including a response with no records.
That is what lets the requester tell "there is nothing new" from "the responder is still
working", instead of waiting out `startup_max_tries * startup_wait_before_retry`.

### Example metadata messages

The examples are payloads; every message also carries `data_binding` and
`message_type = metadata`. The timestamps are arbitrary.

A response with records, with the default options. One message ends the whole response:

```json
{
  "chunk": 1,
  "record_count": 288,
  "first_timestamp": 1700000100,
  "last_timestamp": 1700086500,
  "final": true,
  "has_more": false,
  "incomplete": false,
  "responder_version": "1.3.0"
}
```

A response with no records. This is how the requester learns that it is already up to date:

```json
{
  "chunk": 1,
  "record_count": 0,
  "first_timestamp": null,
  "last_timestamp": null,
  "final": true,
  "has_more": false,
  "incomplete": false,
  "responder_version": "1.3.0"
}
```

A response with `chunk = 3` and `timestamps = true`. The first message is a checkpoint and the
second ends the response:

```json
{
  "chunk": 1,
  "record_count": 3,
  "first_timestamp": 1700000100,
  "last_timestamp": 1700000700,
  "final": false,
  "has_more": false,
  "incomplete": false,
  "timestamps": [1700000100, 1700000400, 1700000700],
  "responder_version": "1.3.0"
}
```

```json
{
  "chunk": 2,
  "record_count": 1,
  "first_timestamp": 1700001000,
  "last_timestamp": 1700001000,
  "final": true,
  "has_more": false,
  "incomplete": false,
  "timestamps": [1700001000],
  "responder_version": "1.3.0"
}
```

A response stopped by the responder's `max_limit`, so the requester knows more records are
waiting:

```json
{
  "chunk": 1,
  "record_count": 1000,
  "first_timestamp": 1700000100,
  "last_timestamp": 1700299900,
  "final": true,
  "has_more": true,
  "incomplete": false,
  "responder_version": "1.3.0"
}
```

## Who controls what

| Option | Side | Controls |
| --- | --- | --- |
| start timestamp (request payload) | requester | The first record of the response. |
| `limit` | requester | The records wanted per response; clamped by the responder's `max_limit`. |
| `end_timestamp` | requester | The last record wanted; the end of the range, not the response. |
| `chunk` | requester | How often a metadata message is sent. |
| `total` | requester | Whether the metadata carries the range's record count. |
| `metadata_timestamps` | requester | The payload size of each metadata message. |
| `catchup_retry_after` | requester | How long a window has to be quiet before it is asked for again. |
| `max_limit` | responder | The hard cap on the records in one response. |
| `batch_size`, `batch_sleep` | responder | The publish pacing. |
| `inflight_limit` | responder | The publishes handed to paho but not yet acknowledged. |
| `log_msg_count` | responder | How often the published count is logged. |

A request can make a response longer only through `limit`, and `max_limit` bounds that. It cannot
enlarge the responder's per-batch work: `batch_size`, `batch_sleep` and `inflight_limit` remain
responder options, and `chunk` only adds metadata messages, never records. A `chunk` below
`batch_size` is raised to `batch_size`, so the responder sends at most one metadata message per
publish batch.

## When a response is not complete

- **`has_more` is `true`:** the request's `limit`, or the responder's `max_limit`, stopped the
  response while records remain. The requester asks for the next window from
  `last_timestamp + 1`, but only after it has consumed the records of the previous one, so a slow
  replica cannot be outrun. A requester that sets no `limit` gets one response instead, and a
  responder that ignores `limit` (an older version) never reports `has_more`, so no continuation
  is attempted.
- **`incomplete` is `true`:** the responder could not publish every record, for example because
  paho refused a publish and the retries were exhausted. `error` has the reason and the
  requester logs the failure rather than reporting a complete 'catchup'.
- **No metadata at all:** the responder does not support this protocol. The requester falls back
  to the `startup_max_tries`/`startup_wait_before_retry` timeout and logs a warning that the
  response ended without metadata.
- **A window goes quiet:** a request or a response can be lost — a responder that is restarting has
  no subscription yet, so the broker discards the request. A window that has been quiet for
  `catchup_retry_after` seconds is asked for again from the last record the requester accepted, so
  a lost message costs a retry rather than the binding. A continuation that is already waiting for
  the previous records to be consumed is not retried. A pending catchup waits at least one retry
  period before the timeout ends it, so the retry can be sent.

When a window's metadata reports more records than arrived, the requester logs an error with the
binding and both counts, so a lost window is named where it happened rather than being left to the
end-of-catchup totals.

An incomplete response, after the responder retried the refused publish:

```json
{
  "chunk": 3,
  "record_count": 137,
  "first_timestamp": 1700100000,
  "last_timestamp": 1700140900,
  "final": true,
  "has_more": false,
  "incomplete": true,
  "error": "publish refused after 3 attempts",
  "responder_version": "1.3.0"
}
```

## Live archive records during a catchup

The requester subscribes to `archive_topic` as well as its response topic, so live archive records
from the primary keep arriving while a 'catchup' is running. Writing them straight away would move
the replica's `MAX(dateTime)` to the present while the backfill is still years behind: an
interrupted 'catchup' would then resume from the newest live record and never ask for the years in
between again.

A live record for a binding that is still catching up is therefore held in memory, while the
catchup's own records are stored as they arrive. When the binding's catchup ends, the held records
are compared with the newest record the catchup stored: duplicates at or below it are dropped, and
anything newer — a record produced after the responder's last one, or beyond an `end_timestamp` —
is stored. The responder is not involved, and the wire format is unchanged.

- It is per binding: a binding whose catchup has finished stores live records normally.
- A catchup that times out releases its held records and is forgotten, so a stalled or older
  responder cannot keep them in memory for ever.
- Shutdown drops them: nothing is written, so the next startup resumes from the backfill position
  and re-requests them.

## Compatibility

| Requester | Responder | Result |
| --- | --- | --- |
| Previous version | New | No metadata is requested, so none is sent. Unchanged. |
| New | Previous version | No metadata; the timeout ends it, and `limit`/`end_timestamp`/`chunk` are ignored (no `has_more`, no continuation). |
| New | New | 'catchup' ends on the final metadata message. |

The `limit`, `end_timestamp`, `chunk` and `total` options need the responder to be upgraded; the
requester logs what it asked for, and the records it receives show whether they were honoured.
An older responder ignores `total` and sends no `total_count`, so progress reports fall back to
the stored count and rate.

## Publish quality of service

The metadata messages are published with the same `publish_qos` as the records. A QoS of 1 is
recommended for a large 'catchup': a QoS of 0 has no acknowledgement to wait for, so the
responder can only pace the records with `batch_size` and `batch_sleep`.
