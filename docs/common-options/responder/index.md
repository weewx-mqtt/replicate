---
title: Responder
parent: Configuring MQTTReplicate
nav_order: 2
---

## `[[Responder]]`

Configuration data for the responder (the WeeWX service).

### enable

Controls whether the responder is enabled.
Valid values are `true` or `false`.
The default value is `true`; the install template sets it to `false`.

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
    [[Responder]]
        username = YOUR_API_KEY
        password =
```

When a username is sent without a password, it is removed from the debug configuration log.
Use TLS when the username is a secret and protect the configuration file and other logs as well.

Previously, configuring a username without a password caused an anonymous connection attempt,
now the username is sent. The broker decides whether to accept the connection.

### password

The password for broker authentication.
The default is unset. An empty value is treated as unset, the literal text `None` is a password.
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

### delta

When retrieving secondary data to be published, replicated the largest difference in time that is accepted.
Some extensions do not force the time to an archive interval, so the WeeWX default value of 'None' does not always work.
The default value is 60.

### max_limit

The maximum number of records the responder will send in one response, whatever the requester
asks for. A requester that wants a longer 'catchup' is told that more records are available and
continues from the newest record it stored.
A value of 0 means no limit.
The default value is 0.

### log_msg_count

Controls how often the count of published 'catchup' records is logged.
The default value is 1000.

### batch_size

Catchup records are published in batches; after each batch the responder waits for all
acknowledgements before starting the next. The default value is 200 records.

### batch_sleep

Seconds to sleep between catchup batches, to pace the broker and yield to other threads.
The default value is 0.1 seconds.

### inflight_limit

The number of catchup records the responder hands to paho before waiting for acknowledgements.
This keeps paho's own queue from growing without bound; the records are published in batches of
`batch_size` regardless.
A value of 0 means no limit.
The default value is 50.

### wait_for_inflight

At shutdown, the responder thread waits up to this many seconds for paho to confirm any
remaining publishes before the network loop is stopped.
The same wait covers messages paho has queued but not yet written to the socket, which is what a
QoS of 0 leaves behind. The default value is 2 seconds.

### max_responder_threads

Deprecated; do not use.
The maximum number of responder threads to create.
The default value is 1.

### wait_for_thread_shutdown

The time in seconds to wait for a thread to stop when shutting down.
This applies to the responder threads and the logger thread.
The default value is 20.
