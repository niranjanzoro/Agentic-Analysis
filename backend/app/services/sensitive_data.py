from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.agents.prompt_safety import is_sensitive_field_name


def redact_row(
    row: Mapping[str, Any],
    *,
    sensitive_fields: set[str] | None = None,
    sensitive_patterns: Iterable[str] = (),
    mask: str = "[REDACTED]",
) -> dict[str, Any]:
    """Mask sensitive column values in a result row."""
    redacted: dict[str, Any] = {}
    for key, value in row.items():
        if (sensitive_fields and key in sensitive_fields) or is_sensitive_field_name(
            key, configured_patterns=sensitive_patterns
        ):
            redacted[key] = mask if value is not None else None
        else:
            redacted[key] = value
    return redacted


def redact_rows(
    rows: list[dict[str, Any]],
    *,
    sensitive_fields: set[str] | None = None,
    sensitive_patterns: Iterable[str] = (),
    mask: str = "[REDACTED]",
) -> list[dict[str, Any]]:
    return [
        redact_row(
            row,
            sensitive_fields=sensitive_fields,
            sensitive_patterns=sensitive_patterns,
            mask=mask,
        )
        for row in rows
    ]


def collect_sensitive_fields_from_schema(
    fields: Iterable[Mapping[str, Any]],
    *,
    sensitive_patterns: Iterable[str] = (),
) -> set[str]:
    result: set[str] = set()
    for field in fields:
        field_id = str(field.get("id") or field.get("name") or "")
        if not field_id:
            continue
        if field.get("sensitive") is True or is_sensitive_field_name(
            field_id, configured_patterns=sensitive_patterns
        ):
            result.add(field_id)
    return result
