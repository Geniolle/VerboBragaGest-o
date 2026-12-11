from __future__ import annotations

import hmac
import logging
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Literal
from pydantic import BaseModel, Field

from .config import OrchestratorSettings
from .persistence import OrchestratorStore

logger = logging.getLogger("orchestrator.event_router")

# Limpeza de logs para garantir ausência de dados pessoais (PII)
SENSITIVE_PATTERNS = [
    re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"),  # email
    re.compile(r"(?:\+351|00351)?\s*9[1236]\d{7}"),  # telefone PT
    re.compile(r"\b\d{4}-\d{3}\b"),  # codigo postal PT
]


def sanitize_for_log(text: str) -> str:
    """Mascara emails, telefones e codigos postais para preservar privacidade nos logs."""
    sanitized = text
    for pattern in SENSITIVE_PATTERNS:
        sanitized = pattern.sub("[REDACTED]", sanitized)
    return sanitized


class AppSheetWebhookPayload(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    table: Literal["Membresia", "BP SERVICE", "BP AUTORITY", "BP ALGORITIMO", "BP COLABORADOR", "ID_MANAGER"]
    operation: str = Field(pattern="(?i)^(add|update|delete)$")
    entity_key: str = Field(min_length=1, max_length=300)
    origin: str = "appsheet"
    occurred_at: str | None = Field(default=None, max_length=50)
    sequence: int | None = Field(default=None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AppsScriptEditPayload(BaseModel):
    event_id: str = Field(min_length=1, max_length=200)
    spreadsheet_id: str = Field(min_length=1, max_length=100)
    sheet: str = Field(min_length=1, max_length=100)
    range_a1: str = Field(min_length=1, max_length=50)
    event_type: str = Field(default="edit", pattern="(?i)^(edit|change)$")
    row_start: int = Field(ge=1)
    row_end: int = Field(ge=1)
    col_start: int = Field(ge=1)
    col_end: int = Field(ge=1)
    entity_key: str = Field(min_length=1, max_length=300)
    origin: str = "apps_script"
    occurred_at: str | None = Field(default=None, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class EventRoutingDecision:
    accepted: bool
    status: str
    process_id: str
    priority: int
    reason: str
    duplicate: bool = False


class SlidingWindowRateLimiter:
    """Rate limiter em memória por janela deslizante de 60 segundos."""

    def __init__(self, limit_per_minute: int = 60):
        self.limit = limit_per_minute
        self.requests: dict[str, deque[float]] = defaultdict(deque)

    def is_allowed(self, client_ip: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        q = self.requests[client_ip]
        while q and q[0] <= now - 60.0:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True

    def reset(self) -> None:
        self.requests.clear()


# Mapeamento do EventRouter conforme especificação técnica
SUBSCRIPTION_CATALOG: dict[tuple[str, str], tuple[str, int]] = {
    ("MEMBRESIA", "ADD"): ("PROCESS_MEMBRESIA", 10),
    ("MEMBRESIA", "UPDATE"): ("PROCESS_MEMBRESIA", 20),
    ("MEMBRESIA", "EDIT"): ("PROCESS_MEMBRESIA", 20),
    ("MEMBRESIA", "DELETE"): ("PROCESS_MEMBRESIA_REVIEW", 30),
    ("BP SERVICE", "ADD"): ("PROCESS_MEMBRESIA_DEPARTMENTS", 15),
    ("BP SERVICE", "UPDATE"): ("PROCESS_MEMBRESIA_DEPARTMENTS", 25),
    ("BP SERVICE", "EDIT"): ("PROCESS_MEMBRESIA_DEPARTMENTS", 25),
    ("BP SERVICE", "DELETE"): ("PROCESS_MEMBRESIA_REVIEW", 10),
    ("BP AUTORITY", "UPDATE"): ("PROCESS_MEMBRESIA_RECONCILIATION", 35),
    ("BP AUTORITY", "EDIT"): ("PROCESS_MEMBRESIA_RECONCILIATION", 35),
    ("BP ALGORITIMO", "UPDATE"): ("PROCESS_MEMBRESIA_RECONCILIATION", 40),
    ("BP ALGORITIMO", "EDIT"): ("PROCESS_MEMBRESIA_RECONCILIATION", 40),
}

MONITORED_TABLES = frozenset([
    "Membresia",
    "BP SERVICE",
    "BP AUTORITY",
    "BP ALGORITIMO",
    "BP COLABORADOR",
    "ID_MANAGER",
])


class EventRouter:
    """Valida, autentica, deduplica e encaminha eventos para a fila SQLite."""

    def __init__(self, store: OrchestratorStore, settings: OrchestratorSettings):
        self.store = store
        self.settings = settings
        self.rate_limiter = SlidingWindowRateLimiter(settings.webhook_rate_limit_per_minute)

    def check_rate_limit(self, client_ip: str) -> bool:
        return self.rate_limiter.is_allowed(client_ip)

    def authenticate_secret(self, provided_secret: str | None) -> bool:
        expected = self.settings.webhook_secret
        if not expected or not provided_secret:
            return False
        return hmac.compare_digest(expected, provided_secret)

    def route_appsheet_event(self, event: AppSheetWebhookPayload) -> EventRoutingDecision:
        table_norm = event.table.strip()
        op_norm = event.operation.strip().upper()

        if table_norm not in MONITORED_TABLES:
            self.store.record_dead_letter(
                process_id="UNKNOWN",
                entity_key=event.entity_key,
                payload=event.model_dump(),
                reason=f"Tabela não monitorizada: {table_norm}",
            )
            return EventRoutingDecision(
                accepted=False,
                status="rejected",
                process_id="",
                priority=100,
                reason=f"Tabela não monitorizada: {table_norm}",
            )

        mapping = SUBSCRIPTION_CATALOG.get((table_norm.upper(), op_norm))
        if mapping:
            process_id, priority = mapping
        else:
            process_id = "PROCESS_MEMBRESIA"
            priority = 50

        # Persistência atómica e deduplicação
        inserted = self.store.enqueue_event(
            event_id=event.event_id,
            process_id=process_id,
            entity_key=event.entity_key,
            source=event.origin,
            payload=event.model_dump(),
        )

        safe_key = sanitize_for_log(event.entity_key)
        if not inserted:
            logger.info("Evento deduplicado: event_id=%s entity_key=%s", event.event_id, safe_key)
            return EventRoutingDecision(
                accepted=True,
                status="already_received",
                process_id=process_id,
                priority=priority,
                reason="Deduplicated event",
                duplicate=True,
            )

        logger.info(
            "Evento AppSheet recebido e enfileirado: event_id=%s process=%s priority=%d entity_key=%s",
            event.event_id,
            process_id,
            priority,
            safe_key,
        )
        return EventRoutingDecision(
            accepted=True,
            status="queued",
            process_id=process_id,
            priority=priority,
            reason="Queued successfully",
            duplicate=False,
        )

    def route_apps_script_event(self, event: AppsScriptEditPayload) -> EventRoutingDecision:
        sheet_norm = event.sheet.strip()
        op_norm = event.event_type.strip().upper()

        if sheet_norm not in MONITORED_TABLES:
            self.store.record_dead_letter(
                process_id="UNKNOWN",
                entity_key=event.entity_key,
                payload=event.model_dump(),
                reason=f"Folha não monitorizada: {sheet_norm}",
            )
            return EventRoutingDecision(
                accepted=False,
                status="rejected",
                process_id="",
                priority=100,
                reason=f"Folha não monitorizada: {sheet_norm}",
            )

        mapping = SUBSCRIPTION_CATALOG.get((sheet_norm.upper(), op_norm))
        if mapping:
            process_id, priority = mapping
        else:
            process_id = "PROCESS_MEMBRESIA"
            priority = 50

        inserted = self.store.enqueue_event(
            event_id=event.event_id,
            process_id=process_id,
            entity_key=event.entity_key,
            source=event.origin,
            payload=event.model_dump(),
        )

        safe_key = sanitize_for_log(event.entity_key)
        if not inserted:
            logger.info("Evento Apps Script deduplicado: event_id=%s entity_key=%s", event.event_id, safe_key)
            return EventRoutingDecision(
                accepted=True,
                status="already_received",
                process_id=process_id,
                priority=priority,
                reason="Deduplicated event",
                duplicate=True,
            )

        logger.info(
            "Evento Apps Script recebido e enfileirado: event_id=%s process=%s priority=%d entity_key=%s",
            event.event_id,
            process_id,
            priority,
            safe_key,
        )
        return EventRoutingDecision(
            accepted=True,
            status="queued",
            process_id=process_id,
            priority=priority,
            reason="Queued successfully",
            duplicate=False,
        )
