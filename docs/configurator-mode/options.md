---
title: Options
parent: Configurator Mode
nav_order: 3
---

## Options

The MQTTReplicate `configure` mode uses `--conf` to name the WeeWX configuration file.
It is run from the standalone runner, so it also accepts the runner's location options
(`--install-type`, `--weewx-root`, `--user-root`, `--bin-root` and `--debug`).
Actions that read the configuration stanza require `--conf`; `--create-example` and
`--print-configspec` generate from the registered spec without reading the file.

### --add-from ADD_FROM

Add the configuration in ADD_FROM to (but not update existing settings of) the stanza in `--conf`.

### --conf CONF

The WeeWX configuration file. Typically weewx.conf.

### --create-example CREATE_EXAMPLE

Create an example MQTTReplicate configuration in CREATE_EXAMPLE, generated from the registered spec.

### --enable ENABLE

Enable or disable the responder in the `[[Responder]]` section of `--conf`.

The requester is a driver and is enabled by `[Station] station_type`, not by a setting in
`[MQTTReplicate]`; this option does not affect it.

### --export EXPORT

Export the `[MQTTReplicate]` stanza from `--conf` to EXPORT.

### --no-backup

When updating the configuration specified with `--conf`, do not back it up.

### --output OUTPUT

Instead of updating the WeeWX configuration (`--conf`), write it to OUTPUT.

### --print-configspec PRINT_CONFIGSPEC

Write the registered configspec to PRINT_CONFIGSPEC.

### --remove

Remove the configuration stanza from the configuration specified with `--conf`.

### --replace-with REPLACE_WITH

Replace the configuration stanza in `--conf` with the one in REPLACE_WITH.

### --top-level

Use the complete input configuration as the MQTTReplicate stanza.

### --update-from UPDATE_FROM

Update (and add to) the configuration stanza in `--conf` with the one in UPDATE_FROM.

### --validate

Validate the configuration stanza in the configuration specified with `--conf`.

The validation checks:

- the `[MQTTReplicate]`, `[[Requester]]` and `[[Responder]]` options, the repeated instance and
  binding sections, and the deprecated options;
- that both the `[[Requester]]` and `[[Responder]]` sections exist;
- the `[[Requester]]`: at least one instance, each instance with at least one binding, exactly one
  `main` binding across all instances, `type` values of `main` or `secondary`, a
  `secondary_data_binding` on every binding, and that each `secondary_data_binding` names a
  `[DataBindings]` binding;
- the `[[Responder]]` when it is enabled (`enable` absent counts as enabled): exactly one instance,
  at least one binding, exactly one `main` binding, `type` values of `main` or `secondary`, and that
  each binding name names a `[DataBindings]` binding;
- the cross-side pairing, but only when the responder is enabled and the requester is the active
  station driver (`[Station] station_type` resolves to a section whose `driver` is
  `user.mqttreplicate`): for each instance name the two sides share, the requester's binding names
  must all exist on the responder, and the two sides' `request_topic` prefixes must match.

The cross-side check is deliberately conditional. A single `weewx.conf` can describe a requester
that pulls from a responder on another machine, where the local `[[Responder]]` section is either
disabled or unrelated. A two-box deployment therefore cannot have its pairing checked from one
file; the requester's instance and binding names must be compared with the responder's
configuration on the other machine.

With `--top-level` the input is the stanza alone, so the `[DataBindings]` checks and the cross-side
check are skipped.

The command exits 0 when there are no errors and 1 when there are. Warnings, such as the unused
`[[Requester]] enable`, are reported but do not change the exit code.
