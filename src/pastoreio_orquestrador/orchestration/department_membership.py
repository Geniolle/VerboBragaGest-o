from __future__ import annotations

from typing import Any, Mapping, Sequence

from .normalization import normalize_boolean, normalize_department, normalize_identifier


def active_departments(record: Mapping[str, Any]) -> frozenset[str]:
    """Departamentos operacionais válidos, exclusivamente a partir de BP SERVICE."""
    if normalize_boolean(record.get("INATIVO")) is True or str(record.get("TYPE") or "").strip():
        return frozenset()
    return frozenset(
        normalize_department(column.removeprefix("D."))
        for column, value in record.items()
        if column.startswith("D.") and normalize_boolean(value) is True
    )


def service_departments_by_id(rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, frozenset[str]], frozenset[str]]:
    result: dict[str, frozenset[str]] = {}
    duplicates: set[str] = set()
    for row in rows:
        user_id = normalize_identifier(row.get("ID_USER"))
        if not user_id:
            continue
        if user_id in result:
            duplicates.add(user_id)
        result[user_id] = result.get(user_id, frozenset()) | active_departments(row)
    return result, frozenset(duplicates)
