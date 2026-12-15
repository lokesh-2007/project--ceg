"""HTTP API and dashboard.

Local demo:   uvicorn pivaan.api:app --reload
Production:   PIVAAN_SIMULATOR=0 uvicorn pivaan.api:app --workers 1 --host 0.0.0.0
Run with a single worker: the sweeper runs in-process and SQLite allows one writer.
"""
from __future__ import annotations

import base64
import logging
import os
from datetime import datetime
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from .customer import customer_message
from pydantic import BaseModel, Field

from . import __version__, auth
from .clock import ManualClock, SystemClock
from .config import ConfigError, Settings, load_settings
from .db import connect
from .logging_setup import configure_logging
from .psp import SimulatedPSP
from . import ratelimit
from fastapi.exceptions import RequestValidationError
from . import webhooks
from .resilience import DBCircuitBreaker
from .reconcile import (SettlementFormatError, get_run, list_findings, parse_settlement_csv,
                        reconcile, resolve_finding)
from .service import NotFound, PivaanError, PivaanService

log = logging.getLogger("pivaan")
STATIC_DIR = Path(__file__).parent / "static"


class PaymentIn(BaseModel):
    idem_key: str = Field(min_length=8, max_length=128)
    payer_vpa: str = Field(min_length=3, max_length=100)
    merchant_id: str = Field(min_length=1, max_length=64)   # ignored for merchant keys
    amount_paise: int = Field(gt=0)
    kind: Literal["P2P", "MERCHANT"]
    # Simulator-only. Rejected when the simulator is disabled.
    sim_outcome: Literal["success", "debited_not_credited", "pending"] = "success"
    sim_reversal_mode: Literal["ok", "fail", "never"] = "ok"


class ApproveIn(BaseModel):
    approver: str = Field(min_length=1, max_length=64)


class ResolveIn(BaseModel):
    final: Literal["SUCCESS", "FAILED"]


class ReversalModeIn(BaseModel):
    mode: Literal["ok", "fail", "never"]


class AdvanceIn(BaseModel):
    seconds: float = Field(gt=0, le=60 * 60 * 24 * 30)


class AutomationIn(BaseModel):
    paused: bool


class NoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


class CreditIn(BaseModel):
    reference: str = Field(min_length=1, max_length=120)


class SettlementIn(BaseModel):
    csv: str = Field(min_length=1, max_length=5_000_000)


def create_app(settings: Settings | None = None, *, db_path: str | None = None, clock=None,
               psp=None, simulator: bool | None = None, sweep_seconds: int | None = None,
               stuck_after_seconds: int | None = None) -> FastAPI:
    """Build the app. Keyword overrides exist mainly for tests."""
    base = settings or load_settings()
    url = db_path or base.database_url
    simulator = base.simulator if simulator is None else simulator
    sweep_seconds = base.sweep_seconds if sweep_seconds is None else sweep_seconds
    stuck = base.stuck_after_seconds if stuck_after_seconds is None else stuck_after_seconds
    if clock is None:
        clock = SystemClock() if base.clock == "system" else ManualClock()
    if psp is None:
        if base.is_production:
            # Fail closed: the simulator reports every payment as successful, so it must
            # never run in production. Deploy only after a real partner adapter is wired in.
            raise ConfigError("production requires a partner adapter; none is configured yet")
        psp = SimulatedPSP()
    conn = connect(url)
    breaker = DBCircuitBreaker(conn, "partner", failure_threshold=base.breaker_failures,
                               reset_timeout=base.breaker_reset_seconds, clock=clock)
    service = PivaanService(conn, psp, clock, stuck, token_secret=base.token_secret,
                            merchant_reversal_cap=base.merchant_reversal_cap, breaker=breaker)
    stop = threading.Event()

    def sweeper() -> None:
        while not stop.wait(sweep_seconds):
            try:
                service.sweep()
            except Exception:  # keep the loop alive; the error is logged
                log.exception("sweep failed")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        thread = None
        if sweep_seconds > 0:
            thread = threading.Thread(target=sweeper, name="pivaan-sweeper", daemon=True)
            thread.start()
            log.info("sweeper running every %ss", sweep_seconds)
        yield
        stop.set()

    app = FastAPI(title="Pi Vaani", version=__version__, lifespan=lifespan)
    app.state.service = service

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        log.info("request", extra={
            "request_id": request_id, "method": request.method, "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        })
        response.headers["x-request-id"] = request_id
        return response

    # ----------------------------------------------------------- auth deps
    def current(x_api_key: str | None = Header(default=None)) -> auth.Principal:
        if not x_api_key:
            raise HTTPException(401, "missing X-API-Key header")
        principal = auth.lookup(conn, x_api_key)
        if principal is None:
            raise HTTPException(401, "invalid or revoked API key")
        if not ratelimit.hit(conn, f"key:{principal.id}", clock.now(), base.rate_limit_per_minute):
            raise HTTPException(429, "rate limit exceeded; retry after the window resets")
        return principal

    def merchant_only(p: auth.Principal = Depends(current)) -> auth.Principal:
        if p.role != "merchant":
            raise HTTPException(403, "merchant role required")
        return p

    def ops_only(p: auth.Principal = Depends(current)) -> auth.Principal:
        if p.role != "ops":
            raise HTTPException(403, "ops role required")
        return p

    def ensure_access(p: auth.Principal, case_id: str) -> None:
        # Return 404 for other tenants' cases so case IDs cannot be probed.
        if p.role == "ops":
            return
        if service.case_merchant(case_id) != p.merchant_id:
            raise NotFound(f"case {case_id} not found")

    @app.exception_handler(PivaanError)
    async def _pivaan_error(_: Request, exc: PivaanError):
        return JSONResponse(status_code=exc.status, content={"error": str(exc)})

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        # Log the detail for engineers; return nothing internal to the caller.
        request_id = getattr(request.state, "request_id", "")
        log.exception("unhandled error", extra={"request_id": request_id, "path": request.url.path})
        return JSONResponse(status_code=500, content={"error": "internal error", "request_id": request_id})

    @app.middleware("http")
    async def hardening(request: Request, call_next):
        # Body size first, before anything reads the request.
        limit = 6 * 1024 * 1024 if request.url.path == "/api/reconciliation/runs" else base.max_body_bytes
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > limit:
            return JSONResponse(status_code=413, content={"error": "request body too large"})
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    # --------------------------------------------------------- public
    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__, "env": base.env, "simulator": simulator}

    @app.get("/api/ready")
    def ready():
        try:
            conn.execute("SELECT 1").fetchone()
        except Exception:
            log.exception("readiness check failed")
            raise HTTPException(503, "database unavailable")
        return {"ready": True}

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/ops")

    @app.get("/ops", include_in_schema=False)
    def ops_console():
        return FileResponse(STATIC_DIR / "ops.html")

    @app.get("/merchant", include_in_schema=False)
    def merchant_console():
        return FileResponse(STATIC_DIR / "merchant.html")

    # ------------------------------------------------------- merchant + ops
    @app.post("/api/payments")
    def create_payment(body: PaymentIn, response: Response,
                       p: auth.Principal = Depends(merchant_only)):
        if not simulator and (body.sim_outcome != "success" or body.sim_reversal_mode != "ok"):
            raise HTTPException(400, "simulation fields are disabled in this environment")
        data = body.model_dump()
        data["merchant_id"] = p.merchant_id          # tenant comes from the key, never the body
        result = service.create_payment(**data)
        if result.get("status") == "INTENT":
            response.status_code = 202               # accepted; partner confirmation pending
        return result

    def _merchant_case(view: dict[str, Any]) -> dict[str, Any]:
        """What a merchant may see: outcome and timeline in plain language. No gates, actions,
        complaint text, internal state names, or partner internals beyond the reference."""
        updates, last = [], None
        for event in view["events"]:
            msg = customer_message(event["to_state"])["message"]
            if msg != last:
                updates.append({"at": event["at"], "message": msg})
                last = msg
        return {
            "case_id": view["case_id"], "kind": view["kind"], "amount_paise": view["amount_paise"],
            "paid_at": view["paid_at"], "deadline_at": view["deadline_at"],
            "psp_ref": view["psp_ref"],
            "customer": view["customer"], "updates": updates,
        }

    def _merchant_list_item(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "case_id": item["id"], "amount_paise": item["amount_paise"], "kind": item["kind"],
            "paid_at": item["paid_at"], "updated_at": item["updated_at"],
            "customer_status": customer_message(item["state"])["label"],
        }

    @app.get("/api/cases")
    def list_cases(p: auth.Principal = Depends(current), limit: int = 50, cursor: str | None = None):
        scope = None if p.role == "ops" else p.merchant_id
        after = None
        if cursor:
            try:
                created, cid = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
                after = (created, cid)
            except Exception:
                raise HTTPException(422, "invalid cursor")
        page = service.list_cases(limit=limit, merchant_id=scope, after=after)
        if p.role == "merchant":
            page["cases"] = [_merchant_list_item(i) for i in page["cases"]]
        nxt = page["next"]
        page["next_cursor"] = (base64.urlsafe_b64encode(f"{nxt['created_at']}|{nxt['id']}".encode()).decode()
                               if nxt else None)
        del page["next"]
        return page

    @app.get("/api/cases/{case_id}")
    def get_case(case_id: str, p: auth.Principal = Depends(current)):
        ensure_access(p, case_id)
        view = service.case_view(case_id)
        return _merchant_case(view) if p.role == "merchant" else view

    @app.post("/api/cases/{case_id}/tick")
    def tick(case_id: str, p: auth.Principal = Depends(current)):
        ensure_access(p, case_id)
        return service.tick(case_id)           # always evaluated as the system actor

    # ----------------------------------------------------------- ops only
    @app.post("/api/cases/{case_id}/approve")
    def approve(case_id: str, body: ApproveIn, p: auth.Principal = Depends(ops_only)):
        return service.approve(case_id, body.approver)

    @app.post("/api/sweep")
    def sweep(p: auth.Principal = Depends(ops_only)):
        return service.sweep()

    @app.get("/api/audit/verify")
    def verify(p: auth.Principal = Depends(ops_only)):
        return service.verify_audit()

    @app.get("/api/invariants")
    def invariants(p: auth.Principal = Depends(ops_only)):
        return service.invariants()

    @app.get("/api/controls")
    def controls(p: auth.Principal = Depends(ops_only)):
        return {"automation_paused": service.case_view_flags()}

    @app.post("/api/controls/automation")
    def set_automation(body: AutomationIn, p: auth.Principal = Depends(ops_only)):
        if not body.paused:
            raise HTTPException(409, "resume needs two operators: POST /api/controls/resume/request, "
                                     "then a different operator POSTs /api/controls/resume/confirm")
        log.warning("automation paused", extra={"actor": p.name})
        return service.pause_automation(by=p.name)

    @app.post("/api/controls/resume/request")
    def resume_request(p: auth.Principal = Depends(ops_only)):
        log.warning("automation resume requested", extra={"actor": p.name})
        return service.request_resume(principal_id=p.id, name=p.name)

    @app.post("/api/controls/resume/confirm")
    def resume_confirm(p: auth.Principal = Depends(ops_only)):
        log.warning("automation resume confirmed", extra={"actor": p.name})
        return service.confirm_resume(principal_id=p.id, name=p.name)

    @app.post("/api/webhooks/partner")
    async def partner_webhook(request: Request):
        """Signed partner status events. Auth is the HMAC signature, not an API key."""
        body = await request.body()
        try:
            event = webhooks.verify_and_parse(
                base.webhook_secret,
                timestamp_header=request.headers.get("x-pivaan-timestamp"),
                signature_header=request.headers.get("x-pivaan-signature"),
                body=body, now_epoch=int(clock.now().timestamp()))
        except webhooks.WebhookError as exc:
            log.warning("webhook rejected", extra={"status": exc.status, "path": "/api/webhooks/partner"})
            raise HTTPException(exc.status, str(exc))
        return service.apply_partner_event(event.event_id, event.psp_ref, event.status)

    @app.get("/api/metrics", include_in_schema=False)
    def metrics(p: auth.Principal = Depends(ops_only)):
        """Prometheus text format for scraping. Ops keys only."""
        m = service.metrics()
        lines = ["# TYPE pivaan_cases gauge"]
        for state, n in sorted(m["cases_by_state"].items()):
            lines.append(f'pivaan_cases{{state="{state}"}} {n}')
        lines.append(f"pivaan_cases_open {m['cases_open']}")
        lines.append(f"pivaan_intents_unconfirmed {m['intents_unconfirmed']}")
        # Always export the known labels, so alerts can be evaluated before the first event arrives.
        webhook_counts = {"applied": 0, "duplicate": 0, "unknown_reference": 0, "received": 0}
        webhook_counts.update(m["webhooks_by_result"])
        for result, n in sorted(webhook_counts.items()):
            lines.append(f'pivaan_webhooks_total{{result="{result}"}} {n}')
        lines.append(f"pivaan_automation_paused {m['automation_paused']}")
        lines.append(f"pivaan_audit_ok {1 if service.audit_ok_incremental() else 0}")
        lines.append(f"pivaan_invariant_violations {m['invariant_violations']}")
        lines.append(f"pivaan_partner_circuit_open {m['circuit_open']}")
        lines.append(f"pivaan_compensation_owed_paise {m['compensation_owed_paise']}")
        lines.append(f"pivaan_findings_open {m['findings_open']}")
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("\n".join(lines) + "\n")

    @app.get("/api/intents/stale")
    def stale_intents(p: auth.Principal = Depends(ops_only)):
        return {"stale": service.stale_intents()}

    @app.post("/api/intents/{payment_id}/void")
    def void_intent(payment_id: str, body: NoteIn, p: auth.Principal = Depends(ops_only)):
        log.warning("intent voided", extra={"actor": p.name, "path": payment_id})
        return service.resolve_stale_intent(payment_id, principal_id=p.id, name=p.name, note=body.note)

    @app.get("/api/reports/stale-intents.csv", include_in_schema=False)
    def stale_intents_csv(p: auth.Principal = Depends(ops_only)):
        """Daily export for ops: unconfirmed intents, oldest first."""
        import csv
        import io
        now = clock.now()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["payment_id", "case_id", "merchant_id", "amount_paise", "created_at", "age_minutes"])
        for row in service.stale_intents():
            created = datetime.fromisoformat(row["created_at"])
            age = int((now - created).total_seconds() // 60)
            writer.writerow([row["payment_id"], row["case_id"], row["merchant_id"],
                             row["amount_paise"], row["created_at"], age])
        return PlainTextResponse(buf.getvalue(), media_type="text/csv")

    @app.get("/api/compensation")
    def compensation(status: str | None = None, p: auth.Principal = Depends(ops_only)):
        return {"entries": service.compensation_entries(status)}

    @app.post("/api/compensation/{entry_id}/credit")
    def compensation_credit(entry_id: str, body: CreditIn, p: auth.Principal = Depends(ops_only)):
        return service.mark_compensation_credited(entry_id, name=p.name, reference=body.reference)

    @app.post("/api/maintenance/redact")
    def redact(p: auth.Principal = Depends(ops_only)):
        return {"redacted": service.redact_old_payments(base.retention_days)}

    @app.get("/api/reconciliation/findings")
    def findings(status: str = "OPEN", p: auth.Principal = Depends(ops_only)):
        return {"findings": list_findings(conn, status)}

    @app.post("/api/reconciliation/findings/{finding_id}/resolve")
    def resolve(finding_id: str, body: NoteIn, p: auth.Principal = Depends(ops_only)):
        try:
            return resolve_finding(conn, finding_id, name=p.name, note=body.note, now=clock.now())
        except KeyError:
            raise NotFound(f"finding {finding_id} not found")
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.get("/api/partner/circuit")
    def circuit(p: auth.Principal = Depends(ops_only)):
        return breaker.snapshot()

    @app.post("/api/reconciliation/runs")
    def run_reconciliation(body: SettlementIn, p: auth.Principal = Depends(ops_only)):
        try:
            rows = parse_settlement_csv(body.csv)
        except SettlementFormatError as exc:
            raise HTTPException(422, str(exc))
        report = reconcile(conn, rows, psp_status=service.psp.get_status, actor=p.name,
                           now=clock.now())
        log.info("reconciliation complete", extra={"run_id": report["run_id"],
                                                   "rows": report["total_rows"]})
        return report

    @app.get("/api/reconciliation/runs/{run_id}")
    def reconciliation_run(run_id: str, p: auth.Principal = Depends(ops_only)):
        report = get_run(conn, run_id)
        if report is None:
            raise NotFound(f"reconciliation run {run_id} not found")
        return report

    if simulator:
        @app.post("/api/sim/payments/{payment_id}/resolve")
        def sim_resolve(payment_id: str, body: ResolveIn, p: auth.Principal = Depends(ops_only)):
            service.sim_resolve(payment_id, body.final)
            return {"ok": True}

        @app.post("/api/sim/payments/{payment_id}/reversal-mode")
        def sim_mode(payment_id: str, body: ReversalModeIn, p: auth.Principal = Depends(ops_only)):
            service.sim_set_reversal_mode(payment_id, body.mode)
            return {"ok": True}

        @app.post("/api/clock/advance")
        def advance(body: AdvanceIn, p: auth.Principal = Depends(ops_only)):
            return {"clock": service.advance_clock(body.seconds)}

    return app


_settings = load_settings()
configure_logging(_settings.log_level)
app = create_app(_settings)
