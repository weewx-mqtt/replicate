---
title: Running 'Standalone'
nav_order: 3
---

WeeWX-MQTTReplicate can be run in 'standalone' mode.
This mode still requires from of the WeeWX infrastructure/code.
A sample invocation would look like python3 USER_ROOT/run_mqttreplicate.py ARGS.
Where USER_ROOT is the [location that extensions are installed into](https://weewx.com/docs/5.0/usersguide/where/).
This location varies by the method used to install WeeWX.
Use `--help` after a command to see its arguments.
ARGS are the arguments to pass to WeeWX-MQTTReplicate: `requester`, `responder` or `configure`.
`requester` scans the replicated databases for archive gaps by default; add `--fix` to fill the
gaps or `--backfill` to complete each archive from its newest record.
