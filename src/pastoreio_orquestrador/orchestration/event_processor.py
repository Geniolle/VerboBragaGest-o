from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Mapping

from .config import OrchestratorSettings
from .department_membership import active_departments
from .diff_engine import DiffEngine
from .event_router import sanitize_for_log
from .google_sheets import GoogleSheetsReadAdapter
from .models import ChangeType, NormalizedChange
from .normalization import deterministic_hash, normalize_identifier
from .persistence import OrchestratorStore
from .simulation import run_membresia_simulation
from .write_manager import WriteManager, WritePlan

logger = logging.getLogger("orchestrator.event_processor")


@dataclass(frozen=True)
class EventBatchResult:
    events_processed: int
    entities_affected: int
    changes_proposed: int
    write_plan: WritePlan | None
    duration_ms: int
    dry_run: bool
    status: str
    error: str | None = None


class EventBatchProcessor:
    """Processador de eventos em tempo quase real com micro-batching e snapshots."""

    def __init__(
        self,
        store: OrchestratorStore,
        settings: OrchestratorSettings,
        write_manager: WriteManager,
        read_adapter: GoogleSheetsReadAdapter | None = None,
    ):
        self.store = store
        self.settings = settings
        self.write_manager = write_manager
        self.read_adapter = read_adapter
        self.diff_engine = DiffEngine()

    def process_pending_events(self, max_events: int = 50) -> EventBatchResult:
        """Coleta eventos pendentes, agrupa por entidade e processa rapidamente."""
        started = time.perf_counter()
        events = self.store.list_source_events(limit=max_events)
        if not events:
            return EventBatchResult(
                events_processed=0,
                entities_affected=0,
                changes_proposed=0,
                write_plan=None,
                duration_ms=0,
                dry_run=self.settings.dry_run,
                status="idle",
            )

        # Agrupar por entidade
        entity_events: dict[str, list[dict[str, Any]]] = {}
        for ev in events:
            key = ev["entity_key"]
            entity_events.setdefault(key, []).append(ev)

        proposed_changes: list[NormalizedChange] = []
        execution_id = self.store.start_execution("PROCESS_MEMBRESIA", "EVENT_DRIVEN")

        try:
            for entity_key, ev_list in entity_events.items():
                changes = self._process_entity_signals(entity_key, ev_list)
                proposed_changes.extend(changes)

            # Preparar plano via WriteManager
            plan = self.write_manager.prepare(proposed_changes)

            duration_ms = round((time.perf_counter() - started) * 1000)
            self.store.finish_execution(
                execution_id,
                status="COMPLETED",
                analyzed_count=len(entity_events),
                proposed_count=len(proposed_changes),
                confirmed_count=0,
            )

            safe_entities = sanitize_for_log(str(list(entity_events.keys())))
            logger.info(
                "Processamento de micro-batch concluído: %d eventos, %d entidades (%s), %d propostas, %d ms",
                len(events),
                len(entity_events),
                safe_entities,
                len(proposed_changes),
                duration_ms,
            )

            return EventBatchResult(
                events_processed=len(events),
                entities_affected=len(entity_events),
                changes_proposed=len(proposed_changes),
                write_plan=plan,
                duration_ms=duration_ms,
                dry_run=self.settings.dry_run,
                status="completed",
            )
        except Exception as exc:
            self.store.finish_execution(execution_id, status="FAILED", error=str(exc))
            logger.exception("Falha no processamento de eventos")
            return EventBatchResult(
                events_processed=len(events),
                entities_affected=len(entity_events),
                changes_proposed=0,
                write_plan=None,
                duration_ms=round((time.perf_counter() - started) * 1000),
                dry_run=self.settings.dry_run,
                status="failed",
                error=str(exc),
            )

    def _process_entity_signals(self, entity_key: str, events: list[dict[str, Any]]) -> list[NormalizedChange]:
        """Avalia sinais para uma pessoa/entidade, compara com snapshot e gera diffs se houver mudança."""
        changes: list[NormalizedChange] = []
        now_version = datetime.now(UTC).isoformat(timespec="microseconds")

        # Verificar se evento mais recente traz estado da entidade
        latest_event = events[0]  # ordenado DESC por id
        payload = latest_event.get("payload", {})
        table = payload.get("table") or payload.get("sheet") or "Membresia"
        op = (payload.get("operation") or payload.get("event_type") or "UPDATE").upper()

        if op in {"DELETE", "REMOVE"}:
            # Pedido de exclusão/quarentena
            changes.append(
                NormalizedChange(
                    process_id="PROCESS_MEMBRESIA_REVIEW",
                    spreadsheet_id=self.settings.database_path.name,
                    sheet=table,
                    entity_key=entity_key,
                    field="*",
                    change_type=ChangeType.REVIEW_REQUIRED,
                    before=None,
                    desired=None,
                    reason=f"Exclusão solicitada via evento {latest_event.get('event_id')}",
                    observed_version=now_version,
                    operation_key=deterministic_hash(["DELETE_REVIEW", table, entity_key, now_version]),
                )
            )
            return changes

        # Verificar snapshot persistido
        existing_snap = self.store.get_snapshot(
            spreadsheet_id=self.settings.database_path.name,
            sheet=table,
            entity_key=entity_key,
        )

        # Se houver metadados de campos no payload, comparar
        current_data = existing_snap.get("observed") if existing_snap else None
        event_metadata = payload.get("metadata", {})

        if current_data is not None and event_metadata:
            # DiffEngine comparando estado observado x novo estado do payload
            diffs = self.diff_engine.compare_record(
                process_id="PROCESS_MEMBRESIA",
                spreadsheet_id=self.settings.database_path.name,
                sheet=table,
                entity_key=entity_key,
                current=current_data,
                desired={**current_data, **event_metadata},
                reason="evento em tempo quase real",
                observed_version=now_version,
            )
            changes.extend(diffs)
        elif current_data is None and event_metadata:
            # Inserção
            changes.append(
                NormalizedChange(
                    process_id="PROCESS_MEMBRESIA",
                    spreadsheet_id=self.settings.database_path.name,
                    sheet=table,
                    entity_key=entity_key,
                    field="*",
                    change_type=ChangeType.INSERT,
                    before=None,
                    desired=event_metadata,
                    reason="novo registo via evento",
                    observed_version=now_version,
                    operation_key=deterministic_hash(["INSERT", table, entity_key, now_version]),
                )
            )

        return changes
