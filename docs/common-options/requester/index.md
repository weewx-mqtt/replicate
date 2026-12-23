---
title: Requester
parent: Configuring MQTTReplicate
nav_order: 1
---

## `[[Requester]]`

Configuration data for the requester (the WeeWX driver).

### enable

Not used. The requester is a WeeWX driver and is enabled by setting `station_type` in the
`[Station]` section to `MQTTReplicate`, not by an option in this section.

### host

The MQTT server.
The default value is localhost.

### port

The port to connect to.
The default value is 1883.

### keepalive

Maximum period in seconds allowed between communications with the broker.
The default is 60.

### username

The username for broker authentication. The default is unset.
Depending on the broker, configure one of these authentication modes:

- Leave both `username` and `password` unset for an anonymous connection attempt.
- Set `username` and leave `password` unset or empty to send only the username,
  for example when the username is an API key.
- Set both `username` and `password` to send both credentials.

For example, to send an API key as the username:

```ini
[MQTTReplicate]
    [[Requester]]
        username = YOUR_API_KEY
        password =
```

When a username is sent without a password, it is removed from the debug configuration log.
Use TLS when the username is a secret and protect the configuration file and other logs as well.

Previously, configuring a username without a password caused an anonymous connection attempt,
now the username is sent. The broker decides whether to accept the connection.

### password

The password for broker authentication.
The default is unset. An empty value is treated as unset; the literal text `None` is a password.
Quote the value if it contains a `#` or `;`.
The password is removed from the debug configuration log.

The configurator reports a password without a username as an error. At runtime, this configuration
does not set credentials and attempts an anonymous connection.

### log_mqtt

Controls the MQTT logging.
Valid values are `true` or `false`.
The default value is false.

### subscribe_qos

The MQTT QOS when subscribing to a topic.
The default value is 1.

### publish_qos

The MQTT QOS when publishing to a topic.
The default value is 1.

### archive_topic

The topic that the replication data is published to.
And therefore the topic that is subscribed to receive it.
The default value is replicate/archive.

### request_topic

The prefix for the request topic.
Each replicating instance will have a unique request_topic.
The default value is replicate/request.
The final topic is '{request_topic}/{instance name}', so 'replicate/request/{instance name}' by default.

The request topic is the topic that the requester uses to request 'catchup'/'backfill' data.
So, the responder subscribes to this topic.

### response_topic

The prefix for response topic.
The default value is replicate/response.
The final default value is 'replicate/response/{MQTT client id}'.
The response topic is the topic that the responser publishes 'catchup'/'backfill' data to.
And therefore the response topic is the topic that the requester subscribes to.

### loop_interval

The time between between generating loop packets.
The default value is 2.5.

### archive_interval

The WeeWX archive interval.
The default value is 300.

### startup_max_tries

When performing 'catch up', the maximum number of times to see if the necessary data is available.
This is the fallback: the 'catchup' ends as soon as the responder sends the final metadata message.
The default value is 2.

### startup_wait_before_retry

When performing 'catch up', the amount of time to `wait` for the necessary data.
This is the fallback: the 'catchup' ends as soon as the responder sends the final metadata message.
The default value is 10.

### archive_max_tries

When generating archive records, the maximum number of times to see if the necessary data is available.
The default value is 2.

### archive_wait_before_retry

When generating archive records, the amount of time to `wait` for the necessary data.
The default value is 10.

### catchup_retry_after

When a 'catchup' window does not arrive within this many seconds, the requester asks for it again,
from the last record it received.
This covers a request or a response that was lost: without it the binding stays pending, and its
live archive records stay held, until the next restart.
A continuation that is already waiting for the previous records to be consumed is not retried.
A pending catchup waits at least one retry period plus one wait before timing out, so the retry
can be sent even when the startup wait budget is shorter.
A value of 0 disables the retry.
The default value is 60.

### limit

The maximum number of records to request in one 'catchup' response.
The responder may send fewer, if its `max_limit` is lower.
While the responder reports that more records are available, the requester asks for the next
response from the last record it received, but only after it has consumed the previous one.
A value of 0 requests every missing record in a single response.
The default value is 0.

### end_timestamp

The timestamp (epoch seconds) of the last record to request when performing a 'catchup'.
Overrides `limit`.
This is mainly useful when running the requester
[standalone](../../standalone/requester/); a normal requester asks for everything it is missing.
The default value is unset; there is no end timestamp.

### chunk

Ask the responder for a progress message every `chunk` records during a 'catchup'.
A value below the responder's `batch_size` is raised to `batch_size`: the responder can only
pace at batch boundaries, so a finer interval would add messages without adding control.
A value of 0 asks for only the final message.
The default value is 0.

### metadata_timestamps

Whether the responder sends the timestamp of every record in its progress messages.
This can make the messages large for a large 'catchup'; use it with `chunk`.
The default value is false.

### wait_for_thread_shutdown

The time in seconds to wait for a thread to stop when shutting down.
This applies to the logger thread.
The default value is 20.
