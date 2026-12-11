from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from pastoreio_orquestrador.config import PROJECT_ROOT


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class OrchestratorSettings:
    database_path: Path
    app_env: str = "production"
    timezone: str = "Europe/Lisbon"
    orchestrator_enabled: bool = True
    membresia_enabled: bool = False
    google_sheets_read_enabled: bool = False
    google_sheets_write_enabled: bool = False
    appsheet_webhook_enabled: bool = False
    reconciliation_enabled: bool = False
    dry_run: bool = True
    reconciliation_interval_minutes: int = 10
    write_rate_limit_per_minute: int = 20
    write_batch_window_ms: int = 500
    write_max_changes_per_batch: int = 100
    max_retries: int = 5
    webhook_secret: str = ""
    apps_script_webhook_enabled: bool = False
    webhook_rate_limit_per_minute: int = 60

    @property
    def real_writes_allowed(self) -> bool:
        return self.orchestrator_enabled and self.google_sheets_write_enabled and not self.dry_run


def load_orchestrator_settings() -> OrchestratorSettings:
    raw_db = os.getenv("ORCHESTRATOR_DATABASE_PATH", "runtime/orchestrator.sqlite3")
    database_path = Path(raw_db)
    if not database_path.is_absolute():
        database_path = PROJECT_ROOT / database_path
    return OrchestratorSettings(
        database_path=database_path,
        app_env=os.getenv("APP_ENV", "production"),
        timezone=os.getenv("APP_TIMEZONE", "Europe/Lisbon"),
        orchestrator_enabled=_bool("ORCHESTRATOR_ENABLED", True),
        membresia_enabled=_bool("MEMBRESIA_ENABLED", False),
        google_sheets_read_enabled=_bool("GOOGLE_SHEETS_READ_ENABLED", False),
        google_sheets_write_enabled=_bool("GOOGLE_SHEETS_WRITE_ENABLED", False),
        appsheet_webhook_enabled=_bool("APPSHEET_WEBHOOK_ENABLED", False),
        apps_script_webhook_enabled=_bool("APPS_SCRIPT_WEBHOOK_ENABLED", False),
        reconciliation_enabled=_bool("RECONCILIATION_ENABLED", False),
        dry_run=_bool("DRY_RUN", True),
        reconciliation_interval_minutes=int(os.getenv("RECONCILIATION_INTERVAL_MINUTES", "10")),
        write_rate_limit_per_minute=int(os.getenv("WRITE_RATE_LIMIT_PER_MINUTE", "20")),
        write_batch_window_ms=int(os.getenv("WRITE_BATCH_WINDOW_MS", "500")),
        write_max_changes_per_batch=int(os.getenv("WRITE_MAX_CHANGES_PER_BATCH", "100")),
        max_retries=int(os.getenv("MAX_RETRIES", "5")),
        webhook_secret=os.getenv("APPSHEET_WEBHOOK_SECRET", os.getenv("ORCHESTRATOR_WEBHOOK_SECRET", "")),
        webhook_rate_limit_per_minute=int(os.getenv("WEBHOOK_RATE_LIMIT_PER_MINUTE", "60")),
    )

