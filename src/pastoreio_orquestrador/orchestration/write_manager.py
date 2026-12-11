from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from threading import Lock
from typing import Any

from .config import OrchestratorSettings
from .models import NormalizedChange
from .persistence import OrchestratorStore


@dataclass(frozen=True)
class WritePlan:
    proposed: int
    queued: int
    dry_run: bool
    operation_keys: tuple[str, ...]


@dataclass(frozen=True)
class WriteRule:
    process_id: str
    sheet: str
    operations: frozenset[str]
    fields: frozenset[str]
    execution_id: str

    def permits(self, change: NormalizedChange, execution_id: str) -> bool:
        return (
            bool(self.execution_id)
            and execution_id == self.execution_id
            and change.process_id == self.process_id
            and change.sheet == self.sheet
            and change.change_type.value in self.operations
            and change.field in self.fields
        )


class StaleStateError(RuntimeError):
    pass


class WriteManager:
    """Único ponto de entrada do novo orquestrador para alterações.

    O executor concreto deve adaptar para SpreadsheetGuard. A configuração
    arranca em dry-run e não permite execução sem os três gates explícitos.
    """

    def __init__(self, store: OrchestratorStore, settings: OrchestratorSettings):
        self.store = store
        self.settings = settings
        self._entity_locks: dict[tuple[str, str, str], Lock] = {}
        self._locks_guard = Lock()

    def prepare(self, changes: Iterable[NormalizedChange], priority: int = 50) -> WritePlan:
        write_changes = [change for change in changes if change.is_write]
        queued = sum(self.store.enqueue_change(change, priority) for change in write_changes)
        return WritePlan(len(write_changes), queued, self.settings.dry_run, tuple(c.operation_key for c in write_changes))

    def execute_batch(
        self,
        changes: list[NormalizedChange],
        executor: Callable[[list[NormalizedChange]], None],
        *,
        execution_id: str = "",
        allowlist: tuple[WriteRule, ...] = (),
        reread: Callable[[NormalizedChange], tuple[Any, str]] | None = None,
        confirm: Callable[[NormalizedChange], bool] | None = None,
    ) -> int:
        if not self.settings.real_writes_allowed:
            raise PermissionError("Escrita real bloqueada: requer ORCHESTRATOR_ENABLED=true, GOOGLE_SHEETS_WRITE_ENABLED=true e DRY_RUN=false")
        if len(changes) > self.settings.write_max_changes_per_batch:
            raise ValueError("Batch excede WRITE_MAX_CHANGES_PER_BATCH")
        if not execution_id or not allowlist:
            raise PermissionError("Escrita bloqueada: execution_id e allowlist granular são obrigatórios")
        unauthorized = [change for change in changes if not any(rule.permits(change, execution_id) for rule in allowlist)]
        if unauthorized:
            raise PermissionError("Escrita bloqueada: alteração fora da allowlist granular")

        locks = [self._lock_for(change) for change in sorted(changes, key=lambda item: (item.sheet, item.entity_key, item.field))]
        for lock in locks:
            lock.acquire()
        try:
            if reread is None or confirm is None:
                raise PermissionError("Escrita bloqueada: releitura e confirmação pós-operação são obrigatórias")
            for change in changes:
                current, version = reread(change)
                if current != change.before or version != change.observed_version:
                    raise StaleStateError(f"Estado obsoleto: {change.sheet}/{change.entity_key}/{change.field}")
            executor(changes)
            for change in changes:
                if not confirm(change):
                    raise StaleStateError(f"Confirmação falhou: {change.sheet}/{change.entity_key}/{change.field}")
        finally:
            for lock in reversed(locks):
                lock.release()
        self.store.record_quota("write_requests", 1)
        self.store.record_quota("logical_changes", len(changes))
        return len(changes)

    def _lock_for(self, change: NormalizedChange) -> Lock:
        key = (change.process_id, change.sheet, change.entity_key)
        with self._locks_guard:
            return self._entity_locks.setdefault(key, Lock())
