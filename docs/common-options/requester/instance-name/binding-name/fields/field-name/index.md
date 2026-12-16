---
title: Field Name
parent: Fields
nav_order: 1
---

## `[[[[[[field-name]]]]]]`

This is a field name as published by the responder.
The section applies to that field in every replicated record.

`dateTime` and `usUnits` are always replicated and cannot be configured or renamed.

### name

The local WeeWX name of the field.
Default is the `field-name`, the name the responder publishes the field under.

The local name must be a column of the binding's local database; a column of the archive table
for a `main` binding.
If it is not, the requester logs an error at startup, because WeeWX discards record fields that
have no column.

### ignore

Controls if the field is replicated.
Valid values are `true` or `false`.
Default is `false`.

A configured field section takes precedence over the binding's `ignore_fields` and
`replicate_fields` options: the field is replicated unless its section sets `ignore = true`.
A field without a section is replicated unless it is in `ignore_fields`, or `replicate_fields`
is set and does not list it.
If a field is in both lists, `ignore_fields` wins.
