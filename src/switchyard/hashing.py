"""Record hash (D30): SHA-256 of one reading as canonical JSON.

Standard library only, no contract import, so the tests run without installs.
Callers pass the contract's hash_exclude_fields and sort_lists_before_hash.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any


def _as_text(value: Any) -> Any:
    """Return a new copy with every scalar turned into text. None stays null."""
    if isinstance(value, dict):
        return {str(key): _as_text(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_as_text(item) for item in value]
    if value is None:
        return None
    return str(value)


def _canonical(value: Any) -> str:
    """Sorted keys, no spaces, real UTF-8 characters."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _parent(record: dict[str, Any], path: str) -> tuple[dict[str, Any], str] | None:
    """For a dotted path like sensor.sensor_type.name, return (the dict holding it, last key)."""
    *parents, last = path.split(".")
    node: Any = record
    for key in parents:
        node = node.get(key) if isinstance(node, dict) else None
    if not isinstance(node, dict):
        return None
    return node, last






def record_hash(
    record: dict[str, Any],
    exclude_fields: Iterable[str] = (),
    sort_lists: Iterable[str] = (),
) -> str:
    """SHA-256 hex of the reading minus exclude_fields, with sort_lists sorted first."""
    work = _as_text(record)
    for path in exclude_fields:
        found = _parent(work, path)
        if found:
            node, key = found
            node.pop(key, None)
    for path in sort_lists:
        found = _parent(work, path)
        if found:
            node, key = found
            if isinstance(node.get(key), list):
                node[key] = sorted(node[key], key=_canonical)
    return hashlib.sha256(_canonical(work).encode("utf-8")).hexdigest()
