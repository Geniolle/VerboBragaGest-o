from __future__ import annotations

import time
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from scripts.Colaborador.atualizar_bp_autority import calcular_plano as calcular_authority
from scripts.Colaborador.atualizar_bp_colaborador import calcular_plano as calcular_colaborador
from scripts.Colaborador.marcar_membresia_bp_service_existentes import calcular_matches
from scripts.Colaborador.sincronizar_bp_autority_bp_algoritimo import calcular_plano as calcular_algoritimo
from scripts.Colaborador.sincronizar_id_manager import calcular_plano as calcular_id_manager

from .google_sheets import GoogleSheetsReadAdapter, persist_safe_snapshots, rows_as_dicts
from .persistence import OrchestratorStore


@dataclass(frozen=True)
class TableSimulation:
    table: str
    analyzed: int
    proposed: int
    review_required: int
    details: dict[str, int]


@dataclass(frozen=True)
class SimulationReport:
    execution_id: int
    started_at: str
    duration_ms: int
    api_reads: int
    api_writes: int
    snapshots_changed: int
    tables: tuple[TableSimulation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "tables": [asdict(item) for item in self.tables]}


def run_membresia_simulation(adapter: GoogleSheetsReadAdapter, store: OrchestratorStore) -> SimulationReport:
    started = time.perf_counter()
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    execution_id = store.start_execution("PROCESS_MEMBRESIA_RECONCILIATION", "SIMULATION")
    try:
        read = adapter.read_operational_sheets()
        version = datetime.now(UTC).isoformat(timespec="microseconds")
        snapshots_changed = persist_safe_snapshots(store, adapter.google_settings.spreadsheet_id, read.sheets, version)
        membresia = read.sheets["Membresia"]
        service = read.sheets["BP SERVICE"]
        authority = read.sheets["BP AUTORITY"]
        algoritmo = read.sheets["BP ALGORITIMO"]
        colaborador = read.sheets["BP COLABORADOR"]
        id_manager = read.sheets["ID_MANAGER"]

        encontrados, ambiguos, criacoes = calcular_matches(membresia, service)
        authority_plan = calcular_authority(service, authority)
        algoritmo_plan = calcular_algoritimo(authority, service, algoritmo)
        colaborador_plan = calcular_colaborador(service, colaborador)
        id_manager_plan = calcular_id_manager(authority, id_manager)

        active_names = [
            " ".join(unicodedata.normalize("NFKD", row.get("NOME", "")).encode("ascii", "ignore").decode().upper().split())
            for row in rows_as_dicts(service)
            if row.get("NOME") and row.get("INATIVO", "").strip().lower() not in {"true", "1", "sim", "x"} and not row.get("TYPE")
        ]
        duplicate_name_groups = sum(total > 1 for total in Counter(active_names).values())

        authority_proposed = len(authority_plan.atualizacoes_authority) + len(authority_plan.criar)
        authority_review = len(authority_plan.ignorados_id_duplicado) + len(authority_plan.ignorados_coluna_ausente)
        algoritmo_proposed = sum(len(value) for value in (
            algoritmo_plan.inserir,
            algoritmo_plan.reativar,
            algoritmo_plan.desativar,
            algoritmo_plan.preencher_id_user,
        ))
        algoritmo_review = (
            len(algoritmo_plan.eliminar_duplicados)
            + algoritmo_plan.ignorados_sem_id
            + len(algoritmo_plan.ignorados_type_preenchido)
            + len(algoritmo_plan.ignorados_sem_bp_service)
            + len(algoritmo_plan.ignorados_sem_departamento_service)
            + len(algoritmo_plan.authority_id_divergente_service)
            + len(getattr(algoritmo_plan, "autorizacoes_obsoletas", []))
        )
        colaborador_proposed = sum(len(col.em_falta) + len(col.a_mais) for col in colaborador_plan.colunas)
        id_manager_proposed = len(id_manager_plan.criar) + len(id_manager_plan.atualizar) + len(id_manager_plan.remover)
        id_manager_review = len(id_manager_plan.duplicados_id_manager) + len(id_manager_plan.linhas_id_manager_ambiguas)

        tables = (
            TableSimulation("BP SERVICE", len(service) - 1, len(encontrados) + len(criacoes), len(ambiguos), {"matches": len(encontrados), "new_records": len(criacoes)}),
            TableSimulation("BP AUTORITY", len(authority) - 1, authority_proposed, authority_review, {"updates": len(authority_plan.atualizacoes_authority), "new_records": len(authority_plan.criar), "duplicate_ids": len(authority_plan.ignorados_id_duplicado), "missing_mapping": len(authority_plan.ignorados_coluna_ausente)}),
            TableSimulation("BP ALGORITIMO", len(algoritmo) - 1, algoritmo_proposed, algoritmo_review, {"insert": len(algoritmo_plan.inserir), "reactivate": len(algoritmo_plan.reativar), "deactivate": len(algoritmo_plan.desativar), "id_fixes": len(algoritmo_plan.preencher_id_user), "duplicate_active": len(algoritmo_plan.eliminar_duplicados), "missing_id": algoritmo_plan.ignorados_sem_id, "type_excluded": len(algoritmo_plan.ignorados_type_preenchido), "missing_service": len(algoritmo_plan.ignorados_sem_bp_service), "missing_department_mapping": len(algoritmo_plan.ignorados_sem_departamento_service), "authority_id_mismatch": len(algoritmo_plan.authority_id_divergente_service), "stale_authority": len(getattr(algoritmo_plan, "autorizacoes_obsoletas", []))}),
            TableSimulation("BP COLABORADOR", len(colaborador) - 1, colaborador_proposed, duplicate_name_groups, {"divergent_columns": sum(bool(col.em_falta or col.a_mais) for col in colaborador_plan.colunas), "unmanaged_columns": len(colaborador_plan.func_sem_origem), "ambiguous_name_groups": duplicate_name_groups}),
            TableSimulation("ID_MANAGER", len(id_manager) - 1, id_manager_proposed, id_manager_review, {"insert": len(id_manager_plan.criar), "update": len(id_manager_plan.atualizar), "remove_link": len(id_manager_plan.remover), "duplicate_rows": len(id_manager_plan.duplicados_id_manager), "ambiguous_rows": len(id_manager_plan.linhas_id_manager_ambiguas)}),
        )
        proposed = sum(item.proposed for item in tables)
        reviewed = sum(item.review_required for item in tables)
        store.finish_execution(execution_id, "COMPLETED", analyzed_count=sum(item.analyzed for item in tables), proposed_count=proposed, confirmed_count=0)
        store.record_audit("PROCESS_MEMBRESIA_RECONCILIATION", "simulation", "ALL", "SIMULATE", "COMPLETED", "read-only", {"proposed": proposed, "review_required": reviewed, "api_writes": 0})
        store.record_quota("read_requests", read.api_reads)
        return SimulationReport(execution_id, started_at, round((time.perf_counter() - started) * 1000), read.api_reads, 0, snapshots_changed, tables)
    except Exception as exc:
        store.finish_execution(execution_id, "FAILED", error=str(exc))
        raise
