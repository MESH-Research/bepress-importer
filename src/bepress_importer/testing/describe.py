"""A KC Works record as labelled, readable fields, for a person to check."""

from __future__ import annotations


def label_for(pointer: str) -> str:
    """The name a tester sees for a field: "/metadata/title" → "Title".

    A pointer with no label of its own gets one made from its last part
    ("/custom_fields/kcr:some_field" → "Some field").
    """
    raise NotImplementedError


def resource_type_label(record: dict) -> str:
    """The record type's name in English ("Journal article"), or its id."""
    raise NotImplementedError


def describe_record(record: dict) -> dict:
    """The record as the app shows it.

    `record` is one record as the server's API gives it. Returns
    {"fields": [{"pointer", "label", "values": [{"text", "url"}]}],
     "files": [{"name", "size", "mimetype", "url", "kind"}],
     "files_note": str}
    as `recordcheck/schema.sql` describes `imported_json`, without the
    "columns" of each field (the caller adds them). Every part of the record
    a tester could want to check is a field; nothing the server holds under
    metadata, custom_fields, pids or access is left out.
    """
    raise NotImplementedError
