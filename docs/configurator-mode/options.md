---
title: Options
parent: Configurator Mode
nav_order: 3
---

## Options

The MQTTReplicate `configure` mode uses `--conf` to name the WeeWX configuration file.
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

The validation checks the `[MQTTReplicate]` options, the `[[Requester]]` and `[[Responder]]`
options, the repeated instance and binding sections, and the deprecated options. The command
exits 0 when there are no errors and 1 when there are. Warnings are reported but do not change
the exit code.
