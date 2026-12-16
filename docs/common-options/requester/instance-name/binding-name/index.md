---
title: Binding Name
parent: Instance Name
ancestor: Requester
nav_order: 1
---

## `[[[[binding-name]]]]`

This is a primary/remote binding name, and must match a name in the same `[[[instance-name]]]` section of the `[[Responder]]`.
A replicating instance consists of a primary (source) and secondary (target) databases to replicate.

### initialize

Controls if a new database is created when the database specified by the `secondary_data_binding` does not exist.
Default value is `true`.

### type

The main data binding is the binding that WeeWX uses to store the archive data.
Typically the data binding is 'wx_binding' and the database name is 'weewx'.
Valid values are 'main' or 'secondary'.
Default value is 'secondary'.

### secondary_data_binding

This is the target/local database binding.
It is the binding used by the requester to store the data.
It must name a binding in the local `[DataBindings]` section.

### ignore_fields

A comma separated list of fields, as published by the responder, that are not replicated.
This is a short hand notation for having to configure each field and setting `ignore = true` in its section.
The default is empty.

### replicate_fields

A comma separated list of fields, as published by the responder, that are replicated.
This is a short hand notation for having to configure each field and setting `ignore = false` in its section.
When set, only the listed fields, plus `dateTime` and `usUnits`, are replicated.
The default is empty, meaning every field is replicated unless ignored.

### fields

The `[[[[[fields]]]]]` section configures individual fields, to rename them or to ignore them.
For additional information see, [the fields section]({{ site.baseurl }}{% link common-options/requester/instance-name/binding-name/fields/field-name/index.md %}).
