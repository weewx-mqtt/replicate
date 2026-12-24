---
title: Invocation
parent: Configurator Mode
nav_order: 2
---

## Invocation

```
python3 $USER_ROOT/run_mqttreplicate.py configure --help
```

The `configure` command is part of the standalone runner and also accepts its location options
(`--install-type`, `--weewx-root`, `--user-root`, `--bin-root` and `--debug`).

The `configure` mode takes the WeeWX configuration file through `--conf` and reports on it,
or generates one from the registered configuration spec.

The `configure` mode does not start the requester or the responder. WeeWX still runs them from
`[Station] station_type` and `[Engine] [[Services]]`, as it does without configure mode.
