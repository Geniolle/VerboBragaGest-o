from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from .models import NormalizedChange, QueueStatus
from .normalization import deterministic_hash


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS snapshot_state (
  spreadsheet_id TEXT NOT NULL, sheet TEXT NOT NULL, entity_key TEXT NOT NULL,
  observed_json TEXT NOT NULL, observed_hash TEXT NOT NULL,
  desired_json TEXT, desired_hash TEXT, confirmed_json TEXT, confirmed_hash TEXT,
  observed_version TEXT NOT NULL, last_observed_at TEXT NOT NULL,
  sync_status TEXT NOT NULL, last_origin TEXT NOT NULL,
  PRIMARY KEY (spreadsheet_id, sheet, entity_key)
);
CREATE TABLE IF NOT EXISTS snapshot_versions (
  id INTEGER PRIMARY KEY, spreadsheet_id TEXT NOT NULL, sheet TEXT NOT NULL,
  entity_key TEXT NOT NULL, content_hash TEXT NOT NULL, changed_json TEXT NOT NULL,
  observed_version TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_events (
  id INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, process_id TEXT NOT NULL,
  entity_key TEXT NOT NULL, source TEXT NOT NULL, payload_json TEXT NOT NULL,
  received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_changes (
  id INTEGER PRIMARY KEY, operation_key TEXT NOT NULL UNIQUE, process_id TEXT NOT NULL,
  entity_key TEXT NOT NULL, sheet TEXT NOT NULL, change_json TEXT NOT NULL,
  status TEXT NOT NULL, priority INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  available_at TEXT NOT NULL, claimed_at TEXT, last_error TEXT, created_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_pending_ready ON pending_changes(status, priority, available_at, id);
CREATE INDEX IF NOT EXISTS ix_pending_entity ON pending_changes(entity_key, status);
CREATE TABLE IF NOT EXISTS write_batches (
  id INTEGER PRIMARY KEY, process_id TEXT NOT NULL, status TEXT NOT NULL,
  logical_change_count INTEGER NOT NULL, request_count INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL, finished_at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS process_executions (
  id INTEGER PRIMARY KEY, process_id TEXT NOT NULL, mode TEXT NOT NULL,
  status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
  analyzed_count INTEGER NOT NULL DEFAULT 0, proposed_count INTEGER NOT NULL DEFAULT 0,
  confirmed_count INTEGER NOT NULL DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS process_audit (
  id INTEGER PRIMARY KEY, process_id TEXT NOT NULL, entity_key TEXT NOT NULL,
  sheet TEXT NOT NULL, action TEXT NOT NULL, result TEXT NOT NULL, reason TEXT,
  details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_checkpoints (
  process_id TEXT NOT NULL, checkpoint_key TEXT NOT NULL, value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL, PRIMARY KEY(process_id, checkpoint_key)
);
CREATE TABLE IF NOT EXISTS dead_letter_events (
  id INTEGER PRIMARY KEY, source_event_id INTEGER, process_id TEXT NOT NULL,
  entity_key TEXT NOT NULL, payload_json TEXT NOT NULL, reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quota_events (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, units INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class OrchestratorStore:
    def __init__(self, path: Path):
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def enqueue_event(self, *, event_id: str, process_id: str, entity_key: str, source: str, payload: dict[str, Any]) -> bool:
        with self.connect() as conn:
            result = conn.execute(
                "INSERT OR IGNORE INTO source_events(event_id,process_id,entity_key,source,payload_json,received_at) VALUES(?,?,?,?,?,?)",
                (event_id, process_id, entity_key, source, json.dumps(payload, ensure_ascii=False, sort_keys=True), utcnow()),
            )
            return result.rowcount == 1

    def observe_snapshot(
        self,
        *,
        spreadsheet_id: str,
        sheet: str,
        entity_key: str,
        observed: dict[str, Any],
        observed_version: str,
        origin: str,
    ) -> bool:
        """Persiste só versões cujo conteúdo observado efetivamente mudou."""
        observed_json = json.dumps(observed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        observed_hash = deterministic_hash(observed)
        now = utcnow()
        with self.connect() as conn:
            previous = conn.execute(
                "SELECT observed_hash FROM snapshot_state WHERE spreadsheet_id=? AND sheet=? AND entity_key=?",
                (spreadsheet_id, sheet, entity_key),
            ).fetchone()
            changed = previous is None or previous["observed_hash"] != observed_hash
            if changed:
                conn.execute(
                    "INSERT INTO snapshot_versions(spreadsheet_id,sheet,entity_key,content_hash,changed_json,observed_version,created_at) VALUES(?,?,?,?,?,?,?)",
                    (spreadsheet_id, sheet, entity_key, observed_hash, observed_json, observed_version, now),
                )
            conn.execute(
                """INSERT INTO snapshot_state(spreadsheet_id,sheet,entity_key,observed_json,observed_hash,observed_version,last_observed_at,sync_status,last_origin)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(spreadsheet_id,sheet,entity_key) DO UPDATE SET
                  observed_json=excluded.observed_json, observed_hash=excluded.observed_hash,
                  observed_version=excluded.observed_version, last_observed_at=excluded.last_observed_at,
                  sync_status=excluded.sync_status, last_origin=excluded.last_origin""",
                (spreadsheet_id, sheet, entity_key, observed_json, observed_hash, observed_version, now, "OBSERVED", origin),
            )
        return changed

    def set_desired_snapshot(self, *, spreadsheet_id: str, sheet: str, entity_key: str, desired: dict[str, Any]) -> None:
        desired_json = json.dumps(desired, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self.connect() as conn:
            result = conn.execute(
                "UPDATE snapshot_state SET desired_json=?, desired_hash=?, sync_status='PENDING' WHERE spreadsheet_id=? AND sheet=? AND entity_key=?",
                (desired_json, deterministic_hash(desired), spreadsheet_id, sheet, entity_key),
            )
            if result.rowcount != 1:
                raise KeyError("Snapshot observado inexistente")

    def confirm_snapshot(self, *, spreadsheet_id: str, sheet: str, entity_key: str, confirmed: dict[str, Any]) -> None:
        confirmed_json = json.dumps(confirmed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self.connect() as conn:
            result = conn.execute(
                "UPDATE snapshot_state SET confirmed_json=?, confirmed_hash=?, sync_status='CONFIRMED' WHERE spreadsheet_id=? AND sheet=? AND entity_key=?",
                (confirmed_json, deterministic_hash(confirmed), spreadsheet_id, sheet, entity_key),
            )
            if result.rowcount != 1:
                raise KeyError("Snapshot observado inexistente")

    def get_snapshot(self, *, spreadsheet_id: str, sheet: str, entity_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM snapshot_state WHERE spreadsheet_id=? AND sheet=? AND entity_key=?",
                (spreadsheet_id, sheet, entity_key),
            ).fetchone()
            if row is None:
                return None
            res = dict(row)
            res["observed"] = json.loads(res.pop("observed_json"))
            if res.get("desired_json"):
                res["desired"] = json.loads(res.pop("desired_json"))
            if res.get("confirmed_json"):
                res["confirmed"] = json.loads(res.pop("confirmed_json"))
            return res

    def enqueue_change(self, change: NormalizedChange, priority: int = 50) -> bool:

        if not change.is_write:
            return False
        payload = json.dumps({**change.__dict__, "change_type": change.change_type.value}, ensure_ascii=False, sort_keys=True)
        with self.connect() as conn:
            result = conn.execute(
                "INSERT OR IGNORE INTO pending_changes(operation_key,process_id,entity_key,sheet,change_json,status,priority,available_at,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (change.operation_key, change.process_id, change.entity_key, change.sheet, payload, QueueStatus.PENDING, priority, utcnow(), utcnow()),
            )
            return result.rowcount == 1

    def recover_interrupted(self) -> int:
        with self.connect() as conn:
            result = conn.execute(
                "UPDATE pending_changes SET status=?, claimed_at=NULL WHERE status=?",
                (QueueStatus.RETRY, QueueStatus.PROCESSING),
            )
            return result.rowcount

    def claim_next_change(self) -> dict[str, Any] | None:
        """Obtém uma alteração sem concorrer com outra da mesma entidade."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT p.* FROM pending_changes p
                WHERE p.status IN (?, ?) AND p.available_at <= ?
                  AND NOT EXISTS (
                    SELECT 1 FROM pending_changes active
                    WHERE active.entity_key=p.entity_key AND active.status=?
                  )
                ORDER BY p.priority ASC, p.id ASC LIMIT 1""",
                (QueueStatus.PENDING, QueueStatus.RETRY, utcnow(), QueueStatus.PROCESSING),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE pending_changes SET status=?, claimed_at=?, attempts=attempts+1 WHERE id=?",
                (QueueStatus.PROCESSING, utcnow(), row["id"]),
            )
            payload = dict(row)
            payload["change"] = json.loads(payload.pop("change_json"))
            payload["status"] = QueueStatus.PROCESSING.value
            return payload

    def complete_change(self, change_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE pending_changes SET status=?, completed_at=? WHERE id=? AND status=?",
                (QueueStatus.COMPLETED, utcnow(), change_id, QueueStatus.PROCESSING),
            )

    def queue_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS total FROM pending_changes GROUP BY status").fetchall()
        return {str(row["status"]): int(row["total"]) for row in rows}

    def list_rows(self, table: str, limit: int = 100) -> list[dict[str, Any]]:
        allowed = {"process_executions", "process_audit", "pending_changes", "write_batches", "dead_letter_events"}
        if table not in allowed:
            raise ValueError("Tabela nao permitida")
        with self.connect() as conn:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id DESC LIMIT ?", (min(limit, 500),)).fetchall()
        return [dict(row) for row in rows]

    def start_execution(self, process_id: str, mode: str) -> int:
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO process_executions(process_id,mode,status,started_at) VALUES(?,?,?,?)",
                (process_id, mode, "RUNNING", utcnow()),
            )
            return int(cursor.lastrowid)

    def finish_execution(
        self,
        execution_id: int,
        status: str,
        *,
        analyzed_count: int = 0,
        proposed_count: int = 0,
        confirmed_count: int = 0,
        error: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """UPDATE process_executions SET status=?,finished_at=?,analyzed_count=?,
                proposed_count=?,confirmed_count=?,error=? WHERE id=?""",
                (status, utcnow(), analyzed_count, proposed_count, confirmed_count, error, execution_id),
            )

    def record_audit(
        self,
        process_id: str,
        entity_key: str,
        sheet: str,
        action: str,
        result: str,
        reason: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO process_audit(process_id,entity_key,sheet,action,result,reason,details_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (process_id, entity_key, sheet, action, result, reason, json.dumps(details or {}, ensure_ascii=False, sort_keys=True), utcnow()),
            )

    def snapshot_summary(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute("SELECT sheet, COUNT(*) total FROM snapshot_state GROUP BY sheet ORDER BY sheet").fetchall()
        return {str(row["sheet"]): int(row["total"]) for row in rows}

    def record_quota(self, kind: str, units: int = 1) -> None:
        with self.connect() as conn:
            conn.execute("INSERT INTO quota_events(kind,units,created_at) VALUES(?,?,?)", (kind, units, utcnow()))

    def quota_summary(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute("SELECT kind, SUM(units) total FROM quota_events GROUP BY kind").fetchall()
        return {str(row["kind"]): int(row["total"]) for row in rows}

    def record_dead_letter(
        self,
        *,
        process_id: str,
        entity_key: str,
        payload: dict[str, Any],
        reason: str,
        source_event_id: int | None = None,
    ) -> int:
        with self.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO dead_letter_events(source_event_id,process_id,entity_key,payload_json,reason,created_at) VALUES(?,?,?,?,?,?)",
                (source_event_id, process_id, entity_key, json.dumps(payload, ensure_ascii=False, sort_keys=True), reason, utcnow()),
            )
            return int(cursor.lastrowid)

    def get_source_event(self, event_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM source_events WHERE event_id=?", (event_id,)).fetchone()
            if row is None:
                return None
            res = dict(row)
            res["payload"] = json.loads(res.pop("payload_json"))
            return res

    def list_source_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM source_events ORDER BY id DESC LIMIT ?", (min(limit, 500),)).fetchall()
            return [dict(r) for r in rows]

