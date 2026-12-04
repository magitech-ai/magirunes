"""JSON storage backend component."""

from __future__ import annotations

from magirunes.storage_json.backend import (
    JsonStorageBackend,
    register_json_backend,
    validate_descriptor,
)
from magirunes.storage_json.format import (
    MISSING,
    UnitState,
    parse,
    parse_record,
    serialize,
    serialize_record,
)
from magirunes.storage_json.per_record import SAFE_KEY_RE, PerRecordJsonUnit
from magirunes.storage_json.single import SingleJsonUnit

__all__ = [
    "MISSING",
    "SAFE_KEY_RE",
    "JsonStorageBackend",
    "PerRecordJsonUnit",
    "SingleJsonUnit",
    "UnitState",
    "parse",
    "parse_record",
    "register_json_backend",
    "serialize",
    "serialize_record",
    "validate_descriptor",
]
