from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ChangeType(StrEnum):
    NO_CHANGE = "NO_CHANGE"
    INSERT = "INSERT"
    UPDATE = "UPDATE"
    REMOVE_LINK = "REMOVE_LINK"
    DEACTIVATE = "DEACTIVATE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class QueueStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    RETRY = "RETRY"
    FAILED = "FAILED"
    DEAD_LETTER = "DEAD_LETTER"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True)
class NormalizedChange:
    process_id: str
    spreadsheet_id: str
    sheet: str
    entity_key: str
    field: str
    change_type: ChangeType
    before: Any = None
    desired: Any = None
    reason: str = ""
    observed_version: str = ""
    operation_key: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_write(self) -> bool:
        return self.change_type not in {ChangeType.NO_CHANGE, ChangeType.REVIEW_REQUIRED}
