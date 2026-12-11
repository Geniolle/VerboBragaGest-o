from __future__ import annotations

import hmac
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .config import OrchestratorSettings, load_orchestrator_settings
from .event_processor import EventBatchProcessor
from .event_router import AppsScriptEditPayload, AppSheetWebhookPayload, EventRouter
from .google_sheets import GoogleSheetsReadAdapter
from .persistence import OrchestratorStore
from .registry import ProcessRegistry, build_registry
from .simulation import run_membresia_simulation
from .write_manager import WriteManager

AppSheetEvent = AppSheetWebhookPayload


def create_app(settings: OrchestratorSettings | None = None, store: OrchestratorStore | None = None) -> FastAPI:
    settings = settings or load_orchestrator_settings()
    store = store or OrchestratorStore(settings.database_path)
    registry = build_registry(settings.membresia_enabled, settings.reconciliation_enabled)
    write_manager = WriteManager(store, settings)
    event_router = EventRouter(store, settings)
    processor = EventBatchProcessor(store, settings, write_manager)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        store.initialize()
        store.recover_interrupted()
        yield

    app = FastAPI(title="Pastoreio Orquestrador", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.store = store
    app.state.registry = registry
    app.state.event_router = event_router
    app.state.processor = processor

    def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
        expected = os.getenv("ORCHESTRATOR_ADMIN_TOKEN", "")
        if not expected or not x_admin_token or not hmac.compare_digest(expected, x_admin_token):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Autenticação administrativa necessária")

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "environment": settings.app_env, "dry_run": settings.dry_run, "writes_enabled": settings.real_writes_allowed, "database": "ready"}

    @app.get("/api/v1/processes", dependencies=[Depends(require_admin)])
    def processes() -> list[dict[str, object]]:
        return registry.all()

    @app.get("/api/v1/processes/{process_id}", dependencies=[Depends(require_admin)])
    def process(process_id: str) -> dict[str, object]:
        found = registry.get(process_id)
        if found is None:
            raise HTTPException(404, "Processo inexistente")
        return found.__dict__

    @app.post("/api/v1/events/appsheet", status_code=status.HTTP_202_ACCEPTED)
    def appsheet_event(event: AppSheetWebhookPayload, x_webhook_secret: str | None = Header(default=None)) -> dict[str, Any]:
        if not settings.appsheet_webhook_enabled:
            raise HTTPException(503, "Webhook AppSheet desativado")
        if not event_router.authenticate_secret(x_webhook_secret):
            raise HTTPException(401, "Webhook não autenticado")
        decision = event_router.route_appsheet_event(event)
        if not decision.accepted:
            raise HTTPException(400, decision.reason)
        return {
            "accepted": decision.accepted,
            "duplicate": decision.duplicate,
            "status": decision.status,
            "process_id": decision.process_id,
            "priority": decision.priority,
        }

    @app.post("/api/v1/events/apps-script", status_code=status.HTTP_202_ACCEPTED)
    def apps_script_event(event: AppsScriptEditPayload, x_webhook_secret: str | None = Header(default=None)) -> dict[str, Any]:
        if not settings.apps_script_webhook_enabled:
            raise HTTPException(503, "Webhook Apps Script desativado")
        if not event_router.authenticate_secret(x_webhook_secret):
            raise HTTPException(401, "Webhook não autenticado")
        decision = event_router.route_apps_script_event(event)
        if not decision.accepted:
            raise HTTPException(400, decision.reason)
        return {
            "accepted": decision.accepted,
            "duplicate": decision.duplicate,
            "status": decision.status,
            "process_id": decision.process_id,
            "priority": decision.priority,
        }

    @app.post("/api/v1/events/process-batch", dependencies=[Depends(require_admin)])
    def process_batch(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
        result = processor.process_pending_events(max_events=limit)
        return {
            "events_processed": result.events_processed,
            "entities_affected": result.entities_affected,
            "changes_proposed": result.changes_proposed,
            "duration_ms": result.duration_ms,
            "status": result.status,
            "dry_run": result.dry_run,
            "error": result.error,
        }


    @app.post("/api/v1/processes/{process_id}/simulate", dependencies=[Depends(require_admin)])
    def simulate(process_id: str) -> dict[str, Any]:
        if registry.get(process_id) is None:
            raise HTTPException(404, "Processo inexistente")
        if process_id not in {"PROCESS_MEMBRESIA", "PROCESS_MEMBRESIA_RECONCILIATION"}:
            raise HTTPException(409, "Processo ainda não possui simulador")
        from pastoreio_orquestrador.config import load_settings

        try:
            adapter = GoogleSheetsReadAdapter(load_settings(), settings)
            return run_membresia_simulation(adapter, store).to_dict()
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"Simulação falhou sem aplicar escritas: {exc}") from exc

    @app.post("/api/v1/processes/{process_id}/run", dependencies=[Depends(require_admin)])
    def run_process(process_id: str) -> dict[str, Any]:
        if registry.get(process_id) is None:
            raise HTTPException(404, "Processo inexistente")
        if not settings.real_writes_allowed:
            raise HTTPException(409, "Processo permanece em simulação; escrita real bloqueada")
        return {"execution_id": str(uuid.uuid4()), "process_id": process_id, "status": "accepted"}

    @app.get("/api/v1/queue", dependencies=[Depends(require_admin)])
    def queue() -> dict[str, int]:
        return store.queue_counts()

    @app.get("/api/v1/audit", dependencies=[Depends(require_admin)])
    def audit(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
        return store.list_rows("process_audit", limit)

    @app.get("/api/v1/executions", dependencies=[Depends(require_admin)])
    def executions(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
        return store.list_rows("process_executions", limit)

    @app.get("/api/v1/quotas", dependencies=[Depends(require_admin)])
    def quotas() -> dict[str, int]:
        return store.quota_summary()

    @app.get("/api/v1/snapshots", dependencies=[Depends(require_admin)])
    def snapshots() -> dict[str, int]:
        return store.snapshot_summary()

    @app.get("/api/v1/errors", dependencies=[Depends(require_admin)])
    def errors(limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
        return store.list_rows("dead_letter_events", limit)

    @app.get("/api/v1/membresia/status", dependencies=[Depends(require_admin)])
    def membresia_status() -> dict[str, Any]:
        return {"enabled": settings.membresia_enabled, "reconciliation_enabled": settings.reconciliation_enabled, "dry_run": settings.dry_run}

    @app.get("/cockpit", response_class=HTMLResponse)
    def cockpit() -> str:
        return COCKPIT_HTML

    return app


app = create_app()


def run() -> None:
    uvicorn.run("pastoreio_orquestrador.orchestration.api:app", host="127.0.0.1", port=int(os.getenv("ORCHESTRATOR_PORT", "8080")), reload=False)


COCKPIT_HTML = """<!doctype html>
<html lang="pt"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Orquestrador Verbo Braga</title><style>
:root{color-scheme:dark;--bg:#0b1220;--card:#152033;--line:#2b3a52;--muted:#a9b7ca;--ok:#4ade80;--accent:#60a5fa}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#eef4ff;font:15px system-ui,sans-serif}
main{max-width:1100px;margin:auto;padding:24px}h1{font-size:1.5rem}p{color:var(--muted)}.bar{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0}
button,input{border:1px solid var(--line);border-radius:8px;padding:10px;background:#101a2a;color:white}button{cursor:pointer;background:#1d4ed8}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;min-height:110px}
.value{font-size:1.8rem;font-weight:700;color:var(--ok)}table{width:100%;border-collapse:collapse;margin-top:12px}th,td{text-align:left;padding:9px;border-bottom:1px solid var(--line)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;color:var(--muted)}.safe{color:var(--ok);font-weight:700}.warn{color:#fbbf24}.wide{grid-column:1/-1}
</style></head><body><main><h1>Orquestrador Verbo Braga</h1><p class="safe">MODO SEGURO — DRY-RUN, zero escritas Google</p>
<div class="bar"><input id="token" type="password" placeholder="Token administrativo"><button onclick="saveToken()">Ligar</button><button onclick="simulate()">Executar simulação</button></div>
<div class="grid"><section class="card"><h3>Saúde</h3><pre id="health">A carregar…</pre></section><section class="card"><h3>Fila</h3><pre id="queue">—</pre></section><section class="card"><h3>Snapshots</h3><pre id="snapshots">—</pre></section><section class="card"><h3>Quotas</h3><pre id="quotas">—</pre></section>
<section class="card wide"><h3>Processos</h3><div id="processes">—</div></section><section class="card wide"><h3>Últimas execuções</h3><div id="executions">—</div></section><section class="card wide"><h3>Resultado da simulação</h3><div id="simulation">Ainda não executada.</div></section><section class="card wide"><h3>Auditoria</h3><pre id="audit">—</pre></section></div>
<script>
const tokenInput=document.getElementById('token');tokenInput.value=sessionStorage.getItem('adminToken')||'';
const hdr=()=>({'X-Admin-Token':tokenInput.value});const fmt=x=>JSON.stringify(x,null,2);
async function api(path,opt={}){const r=await fetch(path,{...opt,headers:{...hdr(),...(opt.headers||{})}});if(!r.ok)throw new Error(await r.text());return r.json()}
function table(rows){if(!rows.length)return '<p>Sem registos.</p>';const keys=Object.keys(rows[0]);return '<table><thead><tr>'+keys.map(k=>'<th>'+k+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+keys.map(k=>'<td>'+String(r[k]??'')+'</td>').join('')+'</tr>').join('')+'</tbody></table>'}
async function load(){try{const [h,q,s,qt,p,e,a]=await Promise.all([fetch('/api/v1/health').then(r=>r.json()),api('/api/v1/queue'),api('/api/v1/snapshots'),api('/api/v1/quotas'),api('/api/v1/processes'),api('/api/v1/executions?limit=10'),api('/api/v1/audit?limit=10')]);health.textContent=fmt(h);queue.textContent=fmt(q);snapshots.textContent=fmt(s);quotas.textContent=fmt(qt);processes.innerHTML=table(p);executions.innerHTML=table(e);audit.textContent=fmt(a)}catch(err){audit.textContent='Autenticação/ligação: '+err.message}}
function saveToken(){sessionStorage.setItem('adminToken',tokenInput.value);load()}
async function simulate(){simulation.innerHTML='<p class="warn">Simulação em curso…</p>';try{const r=await api('/api/v1/processes/PROCESS_MEMBRESIA_RECONCILIATION/simulate',{method:'POST'});simulation.innerHTML=table(r.tables);load()}catch(err){simulation.textContent=err.message}}
load();
</script></main></body></html>"""
