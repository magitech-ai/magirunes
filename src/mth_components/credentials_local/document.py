"""Versioned YAML document format for the local credential provider.

Ports the durable-boundary rules of ``packages/credentials/credentials-local``:
a strict ``version: 1`` mapping with ``refs`` and ``records`` sections, loud
rejection of anything unaddressable, and a patch-in-place writer that keeps the
comments and formatting of every entry the caller did not edit.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, cast

import yaml  # type: ignore[import-untyped]


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""

    def construct_mapping(self: Any, node: Any, deep: bool = False) -> dict[str, Any]:
        mapping: dict[str, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in mapping:
                raise ValueError(f"credentials-local: duplicate key '{key}'")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


DOCUMENT_VERSION = 1
REF_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
KEY_RE = re.compile(r"^[a-z][a-z0-9-]*/[a-z][a-z0-9-]*$")
ENV_NAME_RE = REF_RE


def _assert_ref(name: Any) -> str:
    if not isinstance(name, str) or not REF_RE.fullmatch(name):
        raise ValueError(f"credentials-local: invalid credential reference '{name}'")
    return name


def _assert_key(key: Any) -> str:
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise ValueError(f"credentials-local: invalid credential key '{key}'")
    return key


def _assert_json(where: str, value: Any, seen: set[int] | None = None) -> None:
    seen = seen or set()
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError(f"credentials-local: {where} holds a non-finite number")
        return
    if isinstance(value, (dict, list)):
        if id(value) in seen:
            raise TypeError(f"credentials-local: {where} is cyclic")
        seen.add(id(value))
        items = value.values() if isinstance(value, dict) else value
        for item in items:
            _assert_json(where, item, seen)
        return
    raise TypeError(f"credentials-local: {where} holds a value JSON cannot represent")


def _parse_record(  # noqa: PLR0912
    key: str, value: Any, filename: str
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(
            f"credentials-local: record '{key}' in {filename} must be a mapping"
        )
    kind = value.get("kind")
    if kind == "api-key":
        unknown = set(value) - {"kind", "key", "env"}
        if unknown:
            raise ValueError(
                f"credentials-local: record '{key}' in {filename} has unknown field "
                f"'{sorted(unknown)[0]}'"
            )
        stored_key = value.get("key")
        if stored_key is not None and (
            not isinstance(stored_key, str) or not stored_key
        ):
            raise TypeError(
                f"credentials-local: record '{key}' in {filename} has a "
                "non-string or empty key"
            )
        env = value.get("env")
        parsed_env: dict[str, str] = {}
        if env is not None:
            if not isinstance(env, dict):
                raise TypeError(
                    f"credentials-local: record '{key}' in {filename} has a "
                    "non-mapping env"
                )
            for name, entry in env.items():
                _assert_ref(name)
                if not isinstance(entry, str) or not entry:
                    raise TypeError(
                        f"credentials-local: record '{key}' env '{name}' in {filename} "
                        "must be a non-empty string"
                    )
                parsed_env[name] = entry
        result: dict[str, Any] = {"kind": "api-key"}
        if stored_key is not None:
            result["key"] = stored_key
        if env is not None:
            result["env"] = parsed_env
        return result
    if kind == "grant":
        unknown = set(value) - {"kind", "payload"}
        if unknown:
            raise ValueError(
                f"credentials-local: record '{key}' in {filename} has unknown field "
                f"'{sorted(unknown)[0]}'"
            )
        if "payload" not in value:
            raise ValueError(
                f"credentials-local: record '{key}' in {filename} has no payload"
            )
        _assert_json(f'record "{key}" payload in {filename}', value["payload"])
        return {"kind": "grant", "payload": value["payload"]}
    if kind is None:
        raise ValueError(f"credentials-local: record '{key}' in {filename} has no kind")
    raise ValueError(
        f"credentials-local: record '{key}' in {filename} has unknown kind '{kind}'"
    )


def parse_document(  # noqa: PLR0912
    text: str, filename: str
) -> dict[str, Any]:
    """Parse and validate a credentials document."""
    try:
        root = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as error:
        raise ValueError(
            f"credentials-local: invalid document at {filename}: "
            f"{error.problem or 'yaml error'}"
        ) from error
    if root is None:
        return {"refs": {}, "records": {}, "ignored_keys": []}
    if not isinstance(root, dict):
        raise TypeError(f"credentials-local: {filename} must be a mapping")
    keys = list(root)
    if not keys:
        return {"refs": {}, "records": {}, "ignored_keys": []}
    if "version" not in root:
        raise ValueError(
            f"credentials-local: {filename} uses the pre-release flat layout. "
            f"Add 'version: {DOCUMENT_VERSION}'."
        )
    if root["version"] != DOCUMENT_VERSION:
        raise ValueError(
            f"credentials-local: {filename} declares version {root['version']}; "
            f"this build reads version {DOCUMENT_VERSION}"
        )
    refs_section = root.get("refs")
    if refs_section is None:
        refs_section = {}
    records_section = root.get("records")
    if records_section is None:
        records_section = {}
    if not isinstance(refs_section, dict):
        raise TypeError(f'credentials-local: "refs" in {filename} must be a mapping')
    if not isinstance(records_section, dict):
        raise TypeError(f'credentials-local: "records" in {filename} must be a mapping')
    refs: dict[str, str] = {}
    for name, value in refs_section.items():
        _assert_ref(name)
        if not isinstance(value, str):
            raise TypeError(
                f'credentials-local: the value for "{name}" in {filename} '
                "must be a string"
            )
        if not value:
            raise ValueError(
                f'credentials-local: the value for "{name}" in {filename} is empty; '
                "remove the key instead"
            )
        refs[name] = value
    records: dict[str, dict[str, Any]] = {}
    for key, value in records_section.items():
        _assert_key(key)
        records[key] = _parse_record(key, value, filename)
    ignored = {
        key: root[key] for key in keys if key not in ("version", "refs", "records")
    }
    return {"refs": refs, "records": records, "ignored_keys": ignored}


def render_document(
    refs: dict[str, str],
    records: dict[str, dict[str, Any]],
    ignored: dict[str, Any] | None = None,
) -> str:
    """Render the current store as version-1 YAML."""
    document: dict[str, Any] = dict(ignored or {})
    document.update(
        {
            "version": DOCUMENT_VERSION,
            "refs": dict(sorted(refs.items())),
            "records": dict(sorted(records.items())),
        }
    )
    return cast(str, yaml.safe_dump(document, sort_keys=True, allow_unicode=True))


# --- Patch-in-place edits -------------------------------------------------
#
# The upstream provider edits a comment-aware YAML document tree and renders it
# back, so a mutation keeps every untouched entry's comments and spelling. PyYAML
# has no round-trip tree, so these helpers edit only the lines of the entry being
# changed; every other line (including comments and blank lines) is copied
# through verbatim.

_ENTRY_RE = re.compile(r"^  (?P<key>[^\s:#][^:]*):(?:\s|$)")


def _render_scalar(value: str) -> str:
    """Render one string scalar on a single YAML line."""
    rendered = yaml.safe_dump(value, allow_unicode=True, sort_keys=False)
    if rendered.endswith("\n...\n"):
        rendered = rendered[: -len("\n...\n")]
    rendered = rendered.rstrip("\n")
    if "\n" in rendered:
        # PyYAML folds embedded newlines across lines; a double-quoted JSON
        # scalar keeps the entry on one line and reparses to the same value.
        return json.dumps(value, ensure_ascii=False)
    return cast(str, rendered)


def _render_entry(key: str, value: Any, indent: int) -> list[str]:
    """Render one mapping entry at *indent*, as a scalar or a nested record."""
    prefix = " " * indent
    if isinstance(value, str):
        return [f"{prefix}{key}: {_render_scalar(value)}"]
    rendered = yaml.safe_dump(
        {key: value}, allow_unicode=True, sort_keys=False, default_flow_style=False
    )
    return [prefix + line for line in rendered.rstrip("\n").split("\n")]


def _body_end(lines: list[str], start: int) -> int:
    """Return the first line of the next top-level entry at or after *start*."""
    for index in range(start, len(lines)):
        line = lines[index]
        if line.startswith(("---", "...")):
            break
        if line.strip() and not line[0].isspace():
            break
    else:
        return len(lines)
    return index


def _section(lines: list[str], name: str) -> tuple[int, int, int] | None:
    """Locate one top-level mapping: header index, body start, body end."""
    header = re.compile(rf"^{re.escape(name)}:(?:\s+(?P<rest>.*))?$")
    for index, line in enumerate(lines):
        match = header.match(line)
        if match is None:
            continue
        rest = (match.group("rest") or "").strip()
        if rest not in ("", "{}") and not rest.startswith("#"):
            continue
        return index, index + 1, _body_end(lines, index + 1)
    return None


def _header_index(lines: list[str], name: str) -> int | None:
    pattern = re.compile(rf"^{re.escape(name)}:(?:\s|$)")
    for index, line in enumerate(lines):
        if pattern.match(line):
            return index
    return None


def _entries(body: list[str]) -> dict[str, tuple[int, int, int]]:
    """Map each entry to its preceding-comment start, first line and block end."""
    result: dict[str, tuple[int, int, int]] = {}
    previous_end = 0
    index = 0
    while index < len(body):
        match = _ENTRY_RE.match(body[index])
        if match is None:
            index += 1
            continue
        begin = index
        end = index + 1
        while end < len(body):
            candidate = body[end]
            if not candidate.strip() or candidate.startswith("    "):
                end += 1
                continue
            break
        result[match.group("key")] = (previous_end, begin, end)
        previous_end = end
        index = end
    return result


def _patch_section(lines: list[str], name: str, key: str, value: Any) -> None:
    """Patch one entry of a section in place, leaving every other line alone."""
    section = _section(lines, name)
    if section is None:
        if value is None:
            return  # removing an entry from an absent section is a no-op
        insert_at = _header_index(lines, "records") if name == "refs" else None
        if insert_at is None:
            insert_at = len(lines)
        added = [f"{name}:", *_render_entry(key, value, 2)]
        lines[insert_at:insert_at] = added
        section = _section(lines, name)
        assert section is not None
    header_index, start, end = section
    body = list(lines[start:end])
    entries = _entries(body)
    if key in entries:
        pre, begin, block_end = entries[key]
        if value is None:
            # A comment above an entry annotates that entry and leaves with it.
            body[pre:block_end] = []
        else:
            body[begin:block_end] = _render_entry(key, value, 2)
    elif value is not None:
        if lines[header_index].strip() == f"{name}: {{}}":
            lines[header_index] = f"{name}:"
        body.extend(_render_entry(key, value, 2))
    lines[start:end] = body
    if not _entries(body):
        lines[header_index] = f"{name}: {{}}"
        del lines[start:end]


def _ensure_version(lines: list[str]) -> None:
    if not any(line.startswith("version:") for line in lines):
        lines.insert(0, f"version: {DOCUMENT_VERSION}")


def patch_ref(text: str | None, ref: str, value: str | None) -> str:
    """Return the document with one reference set or removed, comments intact."""
    lines = list(text.splitlines()) if text else []
    _ensure_version(lines)
    _patch_section(lines, "refs", ref, value)
    return "\n".join(lines).rstrip("\n") + "\n"


def patch_record(text: str | None, key: str, record: dict[str, Any] | None) -> str:
    """Return the document with one record set or removed, comments intact."""
    lines = list(text.splitlines()) if text else []
    _ensure_version(lines)
    _patch_section(lines, "records", key, record)
    return "\n".join(lines).rstrip("\n") + "\n"


__all__ = [
    "DOCUMENT_VERSION",
    "parse_document",
    "patch_record",
    "patch_ref",
    "render_document",
]
