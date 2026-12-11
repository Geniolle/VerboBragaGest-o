from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any


TRUE_VALUES = {"true", "1", "yes", "sim", "x"}
FALSE_VALUES = {"false", "0", "no", "nao", "não", ""}


def normalize_boolean(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().casefold()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    return None


def normalize_identifier(value: Any) -> str:
    return str(value or "").strip()


def normalize_department(value: Any) -> str:
    text = " ".join(str(value or "").strip().split()).upper()
    return unicodedata.normalize("NFC", text)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def deterministic_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
