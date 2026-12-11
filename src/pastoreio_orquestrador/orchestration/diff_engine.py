from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .models import ChangeType, NormalizedChange
from .normalization import deterministic_hash


Normalizer = Callable[[Any], Any]


class DiffEngine:
    """Compara estados sem conhecer Google Sheets nem regras de negócio."""

    def compare_record(
        self,
        *,
        process_id: str,
        spreadsheet_id: str,
        sheet: str,
        entity_key: str,
        current: Mapping[str, Any] | None,
        desired: Mapping[str, Any] | None,
        normalizers: Mapping[str, Normalizer] | None = None,
        removal_type: ChangeType = ChangeType.REMOVE_LINK,
        reason: str = "reconciliation",
        observed_version: str = "",
    ) -> list[NormalizedChange]:
        normalizers = normalizers or {}
        if current is None and desired is None:
            return []
        if current is None:
            return [self._change(process_id, spreadsheet_id, sheet, entity_key, "*", ChangeType.INSERT, None, dict(desired or {}), reason, observed_version)]
        if desired is None:
            return [self._change(process_id, spreadsheet_id, sheet, entity_key, "*", removal_type, dict(current), None, reason, observed_version)]

        changes: list[NormalizedChange] = []
        for field in sorted(set(current) | set(desired)):
            before = current.get(field)
            after = desired.get(field)
            normalizer = normalizers.get(field, lambda value: value)
            if normalizer(before) == normalizer(after):
                continue
            changes.append(self._change(process_id, spreadsheet_id, sheet, entity_key, field, ChangeType.UPDATE, before, after, reason, observed_version))
        return changes

    @staticmethod
    def _change(process_id: str, spreadsheet_id: str, sheet: str, entity_key: str, field: str, change_type: ChangeType, before: Any, desired: Any, reason: str, observed_version: str) -> NormalizedChange:
        key_payload = [process_id, sheet, entity_key, field, change_type, desired, observed_version]
        return NormalizedChange(
            process_id=process_id,
            spreadsheet_id=spreadsheet_id,
            sheet=sheet,
            entity_key=entity_key,
            field=field,
            change_type=change_type,
            before=before,
            desired=desired,
            reason=reason,
            observed_version=observed_version,
            operation_key=deterministic_hash(key_payload),
        )
