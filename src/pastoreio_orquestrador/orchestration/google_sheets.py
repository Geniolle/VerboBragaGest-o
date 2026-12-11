from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pastoreio_orquestrador.config import Settings
from pastoreio_orquestrador.sheets_client import READ_ONLY_SCOPES, SpreadsheetGuard

from .config import OrchestratorSettings
from .normalization import deterministic_hash
from .persistence import OrchestratorStore


OPERATIONAL_SHEETS = (
    "Membresia",
    "BP SERVICE",
    "BP AUTORITY",
    "BP ALGORITIMO",
    "BP COLABORADOR",
    "ID_MANAGER",
)

REQUIRED_HEADERS = {
    "Membresia": {"BP SERVICE", "TIMESTAMP"},
    "BP SERVICE": {"ID_USER", "NOME", "INATIVO", "TYPE", "DEPARTAMENTOS"},
    "BP AUTORITY": {"ID_USER", "NOME"},
    "BP ALGORITIMO": {"ID_USER", "NOME", "DEPARTAMENTO", "ATIVO", "ID_TABLE"},
    "BP COLABORADOR": set(),
    "ID_MANAGER": {"DEPARTAMENTOS", "NOME", "TELEFONE", "EMAIL"},
}


class SourceUnavailableError(RuntimeError):
    """A leitura não é suficientemente completa para calcular remoções."""


@dataclass(frozen=True)
class ReadResult:
    sheets: dict[str, list[list[str]]]
    api_reads: int
    retries: int


class GoogleSheetsReadAdapter:
    """Adaptador estritamente read-only sobre SpreadsheetGuard."""

    def __init__(self, google_settings: Settings, orchestrator_settings: OrchestratorSettings):
        if not orchestrator_settings.google_sheets_read_enabled:
            raise PermissionError("Leitura Google desativada por GOOGLE_SHEETS_READ_ENABLED=false")
        self.google_settings = google_settings
        self.orchestrator_settings = orchestrator_settings
        self.guard = SpreadsheetGuard(
            google_settings,
            writable_original_titles=set(),
            scopes=READ_ONLY_SCOPES,
        )

    def read_operational_sheets(self) -> ReadResult:
        self.guard.prefetch_worksheets(list(OPERATIONAL_SHEETS))
        sheets = {title: self.guard.read_worksheet(title) for title in OPERATIONAL_SHEETS}
        for title, rows in sheets.items():
            if not rows or not rows[0]:
                raise SourceUnavailableError(f'{title}: resposta vazia ou sem cabeçalho')
            missing = REQUIRED_HEADERS[title] - {str(value).strip() for value in rows[0]}
            if missing:
                raise SourceUnavailableError(f'{title}: cabeçalhos obrigatórios ausentes: {sorted(missing)}')
        return ReadResult(sheets, int(self.guard.metrics["api_reads"]), int(self.guard.metrics["retries"]))


def rows_as_dicts(rows: list[list[str]]) -> list[dict[str, str]]:
    if not rows:
        return []
    header = [str(value).strip() for value in rows[0]]
    return [
        {column: (str(row[index]).strip() if index < len(row) else "") for index, column in enumerate(header)}
        for row in rows[1:]
    ]


def persist_safe_snapshots(store: OrchestratorStore, spreadsheet_id: str, sheets: dict[str, list[list[str]]], observed_version: str) -> int:
    """Persiste estado operacional mínimo; dados pessoais viram hashes."""
    changed = 0
    for title, rows in sheets.items():
        records = rows_as_dicts(rows)
        seen_keys: dict[str, int] = {}
        for offset, record in enumerate(records, start=2):
            entity_key, payload = _safe_record(title, offset, record)
            seen_keys[entity_key] = seen_keys.get(entity_key, 0) + 1
            if seen_keys[entity_key] > 1:
                entity_key = f"{entity_key}#{seen_keys[entity_key]}"
            changed += int(store.observe_snapshot(
                spreadsheet_id=spreadsheet_id,
                sheet=title,
                entity_key=entity_key,
                observed=payload,
                observed_version=observed_version,
                origin="google_sheets_read_only",
            ))
    return changed


def _safe_record(title: str, row_number: int, record: dict[str, str]) -> tuple[str, dict[str, Any]]:
    if title == "BP SERVICE":
        key = record.get("ID_USER") or f"row:{row_number}"
        keep = {k: v for k, v in record.items() if k in {"ID_USER", "INATIVO", "TYPE", "DEPARTAMENTOS", "BP AUTORITY"} or k.startswith("D.")}
    elif title == "BP AUTORITY":
        key = record.get("ID_USER") or f"row:{row_number}"
        keep = {k: v for k, v in record.items() if k == "ID_USER" or k.startswith(("MANAGER_", "COORDENADOR_", "COLABORADOR_", "DEPARTAMENTOS_", "USER_ALL", "GERAL_"))}
    elif title == "BP ALGORITIMO":
        key = record.get("ID_TABLE") or f"row:{row_number}"
        keep = {k: record.get(k, "") for k in ("ID_USER", "DEPARTAMENTO", "FUNÇÃO", "ATIVO", "ELIMINAR DA ESCALA", "ID_TABLE")}
    elif title == "Membresia":
        key = f"row:{row_number}"
        identity = [record.get("Nome Próprio + Apelido", ""), record.get("Email", ""), record.get("Contacto Telefónico", "")]
        keep = {"identity_hash": deterministic_hash(identity), "BP SERVICE": record.get("BP SERVICE", ""), "TIMESTAMP": record.get("TIMESTAMP", "")}
    elif title == "BP COLABORADOR":
        key = f"row:{row_number}"
        keep = {"row_hash": deterministic_hash(record), "filled_columns": sorted(k for k, value in record.items() if value)}
    else:
        key = f"{record.get('DEPARTAMENTOS') or 'blank'}:row:{row_number}"
        keep = {"DEPARTAMENTOS": record.get("DEPARTAMENTOS", ""), "identity_hash": deterministic_hash([record.get("NOME", ""), record.get("TELEFONE", ""), record.get("EMAIL", "")])}
    return key, keep
