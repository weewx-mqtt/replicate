---
title: Configuring MQTTReplicate
nav_order: 2
---

## The `[MQTTReplicate]` section

This configures the MQTT connection and any necessary WeeWX options.
The requester and responder connect independently, so each can use its own broker credentials.
Each side also configures TLS independently, in its own `[[[tls]]]` subsection.

### driver = user.mqttreplicate

The requester driver, loaded when `station_type` in `[Station]` is `MQTTReplicate`.

### [[Requester]]

The requester (driver) options. See [Requester](https://weewx-mqtt.github.io/replicate/common-options/requester/).

### [[Responder]]

The responder (service) options. See [Responder](https://weewx-mqtt.github.io/replicate/common-options/responder/).

### [[Catchup protocol]]

The properties and messages the requester and responder exchange while replicating the archive
records the requester is missing. See
[Catchup Protocol](https://weewx-mqtt.github.io/replicate/common-options/catchup/).
