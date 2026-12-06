import csv
import io
import json
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime
from queue import Empty, SimpleQueue
from secrets import token_hex
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from .anomalies import SIGNALS
from .approvals import Approvals
from .auth import COOKIE, MERCHANTS, SESSION_SECONDS, Login, Session, Sessions
from .config import Settings
from .db import Database, DatabaseUnavailable
from .finance import Finance, FinanceError
from .investigation import Investigations
from .ledger import LedgerClient, LedgerUnavailable, OfflineLedger
from .providers import provider_from_environment
from .reporting import evaluation_summaries
from .request_limits import BODY_LIMIT, SAFE_METHODS, ApiBodyLimit, MinuteLimits
from .workflow_store import WorkflowError, list_audit


log = logging.getLogger("payops.requests")
log.setLevel(logging.INFO)
if not log.handlers:
    log.addHandler(logging.StreamHandler())
log.propagate = False
RouteID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]
PathID = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]
ShortQuery = Annotated[str | None, Query(max_length=100)]
Page = Annotated[int, Query(ge=1, le=10000)]
Limit = Annotated[int, Query(ge=1, le=100)]
REQUEST_ID = re.compile(r"[a-zA-Z0-9_-]{8,64}\Z")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunInput(Input):
    start: date | None = None
    end: date | None = None
    batch_id: RouteID | None = None
    payment_id: RouteID | None = None

    @model_validator(mode="after")
    def chronological(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("The end date must be on or after the start date.")
        return self


class InvestigationInput(Input):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=5, max_length=1000)
    payment_id: RouteID | None = None
    prior_id: RouteID | None = None


class DecisionInput(Input):
    decision: Literal["approve", "reject"]


class SeedInput(Input):
    count: int = Field(default=320, ge=1, le=10000)
    seed: int = Field(default=42, ge=0, le=2147483647)
    reset: bool = False


class IncidentInput(Input):
    scenario: str = Field(min_length=2, max_length=64, pattern=r"^[a-z0-9_-]+$")


class PaymentInput(Input):
    amount_minor: int = Field(gt=0, le=1_000_000_000, strict=True)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    method: str = Field(min_length=2, max_length=32)


class WebhookInput(Input):
    provider_event_id: RouteID
    status: Literal["created", "authorized", "captured", "failed"]
    occurred_at: datetime
    reason: str | None = Field(default=None, max_length=100)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=10)


def problem(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "request_id": request.state.request_id}},
    )


def require(*roles: str) -> Callable:
    def check(request: Request) -> Session:
        identity = request.app.state.sessions.verify(request.cookies.get(COOKIE, ""))
        if request.app.state.hosted_read_only and identity is not None and (
            identity.merchant != "meridian" or identity.role != "analyst" or not identity.actor.startswith("viewer-")
        ):
            identity = None
        if identity is None:
            raise HTTPException(401, {"code": "session_required", "message": "Start a demo session."})
        if roles and identity.role not in roles:
            raise HTTPException(403, {
                "code": "role_required", "message": "This role cannot perform the requested operation.",
            })
        return identity
    return check


Operator = Annotated[Session, Depends(require())]
Approver = Annotated[Session, Depends(require("approver", "admin"))]
Admin = Annotated[Session, Depends(require("admin"))]


def record_or_404(value, label: str):
    if value is None:
        raise HTTPException(404, {"code": "not_found", "message": f"{label} was not found."})
    return value


def create_app(settings: Settings | None = None, *, ledger=None, provider=None) -> FastAPI:
    conf = settings or Settings.from_environment()
    db = Database(conf.database_url)
    if ledger is None:
        ledger = (
            LedgerClient(conf.ledger_url, conf.ledger_token, conf.ledger_admin_token)
            if conf.ledger_url else OfflineLedger()
        )
    finance = Finance(db, ledger)
    provider = provider if provider is not None else provider_from_environment()
    investigations = Investigations(db, finance, provider)
    approvals = Approvals(db, finance)
    investigation_slots = BoundedSemaphore(3)
    traffic = MinuteLimits()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            db.initialize()
            recovered = investigations.expire_interrupted()
            if recovered:
                log.info(json.dumps({"event": "investigations_recovered", "count": recovered}))
            if conf.auto_seed:
                for merchant in MERCHANTS:
                    if finance.payments(merchant, limit=1)["total"] == 0:
                        finance.seed(merchant, count=conf.seed_count)
                        if not finance.runs(merchant):
                            finance.reconcile(merchant)
                    elif finance.ensure_ledger_demo(merchant):
                        finance.reconcile(merchant)
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="payops-investigation") as workers:
                app.state.workers = workers
                yield
        finally:
            db.close()

    app = FastAPI(title="PayOps AI", version="2.0.0", lifespan=lifespan,
                  docs_url=None if conf.hosted_read_only else "/api/docs",
                  openapi_url=None if conf.hosted_read_only else "/api/openapi.json", redoc_url=None)
    app.add_middleware(ApiBodyLimit)
    app.state.sessions = Sessions(conf.session_key)
    app.state.db = db
    app.state.finance = finance
    app.state.hosted_read_only = conf.hosted_read_only

    def request_rejection(request: Request):
        path = request.url.path
        write = request.method not in SAFE_METHODS
        if not path.startswith("/api/"):
            return None
        if conf.hosted_read_only and write and path != "/api/session":
            return problem(request, 403, "workspace_read_only", "This hosted workspace is read-only.")
        if write:
            origin = request.headers.get("origin")
            allowed = conf.public_origin or f"{request.url.scheme}://{request.headers.get('host', '')}"
            if (origin and origin != allowed) or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
                return problem(request, 403, "origin_mismatch", "Use the same-origin operations workspace.")
            size = request.headers.get("content-length", "0")
            if not size.isdecimal() or len(size) > 6 or int(size) > BODY_LIMIT:
                return problem(request, 413, "request_too_large", "The request body is too large.")
        client = request.client.host if request.client else "unknown"
        retry = 0
        if conf.hosted_read_only:
            retry = traffic.take("hosted", client, conf.hosted_requests_per_minute)
        elif write and path in {"/api/investigations", "/api/investigations/stream"}:
            retry = traffic.take("investigations", client, conf.investigations_per_minute)
        if retry:
            response = problem(request, 429, "rate_limited", "Too many requests. Try again shortly.")
            response.headers["Retry-After"] = str(retry)
            return response
        return None

    @app.middleware("http")
    async def track(request: Request, call_next):
        supplied = request.headers.get("X-Request-ID", "")
        request.state.request_id = supplied if REQUEST_ID.fullmatch(supplied) else token_hex(12)
        start = time.monotonic()
        response = request_rejection(request)
        if response is None:
            response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if conf.hosted_read_only:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        log.info(json.dumps({
            "event": "http_request", "request_id": request.state.request_id, "method": request.method,
            "route": getattr(request.scope.get("route"), "path", "unmatched"), "status": response.status_code,
            "duration_ms": round((time.monotonic() - start) * 1000, 2),
        }))
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_problem(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return problem(request, exc.status_code, detail["code"], detail["message"])
        return problem(request, exc.status_code, "http_error", str(detail))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        issue = exc.errors()[0]
        field = ".".join(str(part) for part in issue["loc"][1:])
        message = f"Check the {field} field." if field else "Check the request format."
        return problem(request, 422, "invalid_input", message)

    @app.exception_handler(LedgerUnavailable)
    async def ledger_problem(request: Request, exc: LedgerUnavailable):
        return problem(request, 503, "ledger_unavailable", str(exc))

    @app.exception_handler(DatabaseUnavailable)
    async def database_problem(request: Request, exc: DatabaseUnavailable):
        return problem(request, 503, "database_unavailable", str(exc))

    async def expected_error(request: Request, exc: Exception):
        return problem(request, exc.status_code, exc.code, exc.message)

    app.add_exception_handler(FinanceError, expected_error)
    app.add_exception_handler(WorkflowError, expected_error)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.error("unhandled_request request_id=%s exception_class=%s", request.state.request_id,
                  type(exc).__name__)
        return problem(request, 500, "internal_error", "The operation failed. Retry using the request ID.")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    def readiness():
        try:
            with db.connect() as conn:
                conn.execute("SELECT 1").fetchone()
            db_ready = True
        except Exception as exc:
            log.warning("database_readiness exception_class=%s", type(exc).__name__)
            db_ready = False
        return db_ready, ledger.ready()

    @app.get("/ready")
    def ready(response: Response):
        db_ready, ledger_ready = readiness()
        if not (db_ready and ledger_ready):
            response.status_code = 503
        return {"status": "ready" if db_ready and ledger_ready else "unavailable",
                "database": db_ready, "ledger": ledger_ready, "ledger_mode": ledger.mode}

    def session_data(identity: Session):
        return {**identity.public(), "access_mode": conf.access_mode, "read_only": conf.hosted_read_only}

    @app.post("/api/session")
    def login(body: Login, response: Response):
        if conf.hosted_read_only and body != Login():
            raise HTTPException(403, {"code": "fixed_viewer", "message": "The hosted workspace has a fixed viewer role."})
        if not conf.demo_login and not conf.hosted_read_only:
            raise HTTPException(403, {"code": "demo_login_disabled", "message": "Demo login is disabled."})
        identity, token = app.state.sessions.issue(body, viewer=conf.hosted_read_only)
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                            secure=conf.secure_cookie, samesite="strict", path="/api")
        return session_data(identity)

    @app.get("/api/session")
    def session(identity: Operator):
        return session_data(identity)

    @app.get("/api/overview")
    def overview(identity: Operator):
        data = finance.overview(identity.merchant)
        activity = investigations.list(identity.merchant, limit=12)
        data["agent_activity"] = activity
        data["active_investigations"] = sum(item["status"] == "running" for item in activity)
        return data

    @app.get("/api/payments")
    def payments(identity: Operator, q: ShortQuery = None, status: ShortQuery = None,
                 method: ShortQuery = None, page: Page = 1, limit: Limit = 25,
                 sort: ShortQuery = None):
        return finance.payments(identity.merchant, q=q, status=status, method=method,
                                offset=(page - 1) * limit, limit=limit, sort=sort or "newest")

    @app.get("/api/payments/{payment_id}")
    def payment(identity: Operator, payment_id: PathID):
        return record_or_404(finance.payment(identity.merchant, payment_id), "Payment")

    @app.post("/api/payments", status_code=201)
    def create_payment(identity: Admin, body: PaymentInput,
                       key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
        return finance.create_payment(identity.merchant, **body.model_dump(), idempotency_key=key, actor=identity.actor)

    @app.post("/api/payments/{payment_id}/webhooks")
    def webhook(identity: Admin, payment_id: PathID, body: WebhookInput):
        return finance.process_webhook(identity.merchant, payment_id, **body.model_dump(), actor=identity.actor)

    @app.get("/api/settlements")
    def settlements(identity: Operator, status: ShortQuery = None, batch_id: ShortQuery = None,
                    page: Page = 1, limit: Limit = 25):
        return finance.settlements(identity.merchant, status=status, batch_id=batch_id,
                                   offset=(page - 1) * limit, limit=limit)

    @app.get("/api/settlements/{settlement_id}")
    def settlement(identity: Operator, settlement_id: PathID):
        return record_or_404(finance.settlement(identity.merchant, settlement_id), "Settlement")

    @app.get("/api/reconciliation/runs")
    def reconciliation_runs(identity: Operator):
        return finance.runs(identity.merchant)

    @app.post("/api/reconciliation/runs", status_code=201)
    def reconcile(identity: Operator, body: RunInput):
        return finance.reconcile(identity.merchant, actor=identity.actor,
                                 **body.model_dump(mode="json", exclude_none=True))

    @app.get("/api/reconciliation/runs/{run_id}")
    def reconciliation_run(identity: Operator, run_id: PathID):
        return record_or_404(finance.run(identity.merchant, run_id), "Reconciliation run")

    @app.get("/api/reconciliation/runs/{run_id}/export")
    def export_reconciliation(identity: Operator, run_id: PathID):
        run = record_or_404(finance.run(identity.merchant, run_id), "Reconciliation run")
        fields = ("payment_id", "settlement_id", "kind", "severity", "currency", "impact_minor", "summary")
        lines = io.StringIO(newline="")
        writer = csv.DictWriter(lines, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for issue in run["discrepancies"]:
            writer.writerow({
                key: "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r"))
                else value for key, value in issue.items()
            })
        return Response(lines.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{run_id}.csv"'})

    @app.get("/api/anomalies")
    def anomalies(identity: Operator):
        return finance.anomalies(identity.merchant)

    def claim_investigation():
        if not investigation_slots.acquire(blocking=False):
            raise HTTPException(429, {"code": "investigations_busy",
                                     "message": "Investigations are busy. Try again shortly."})

    @app.post("/api/investigations", status_code=201)
    def investigate(identity: Operator, body: InvestigationInput):
        claim_investigation()
        try:
            return investigations.run(identity.merchant, identity.actor, **body.model_dump())
        finally:
            investigation_slots.release()

    @app.post("/api/investigations/stream")
    def investigate_stream(identity: Operator, body: InvestigationInput):
        claim_investigation()
        events = SimpleQueue()
        done = object()

        def work():
            try:
                report = investigations.run(identity.merchant, identity.actor, **body.model_dump(),
                                            progress=lambda event: events.put(("progress", event)))
                events.put(("report", report))
            except Exception as exc:
                log.warning("investigation_stream_error exception_class=%s", type(exc).__name__)
                events.put(("error", {"code": getattr(exc, "code", "investigation_failed"),
                                      "message": getattr(exc, "message", "The investigation failed.")}))
            finally:
                events.put(done)
                investigation_slots.release()

        app.state.workers.submit(work)

        def frames():
            while True:
                try:
                    event = events.get(timeout=10)
                except Empty:
                    yield ": waiting\n\n"
                    continue
                if event is done:
                    return
                name, content = event
                yield f"event: {name}\ndata: {json.dumps(content, default=str)}\n\n"

        return StreamingResponse(frames(), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})

    @app.get("/api/investigations")
    def investigation_list(identity: Operator, limit: Limit = 25, page: Page = 1):
        return investigations.list(identity.merchant, limit=limit, offset=(page - 1) * limit)

    @app.get("/api/investigations/{run_id}")
    def investigation_detail(identity: Operator, run_id: PathID):
        return record_or_404(investigations.get(identity.merchant, run_id), "Investigation")

    @app.get("/api/approvals")
    def approval_list(identity: Operator):
        return approvals.list(identity.merchant, read_only=conf.hosted_read_only)

    @app.get("/api/approvals/{approval_id}")
    def approval_detail(identity: Operator, approval_id: PathID):
        return record_or_404(approvals.get(identity.merchant, approval_id, read_only=conf.hosted_read_only), "Approval")

    @app.post("/api/approvals/{approval_id}/decision")
    def decide(identity: Approver, approval_id: PathID, body: DecisionInput):
        return approvals.decide(identity.merchant, approval_id, identity.actor, body.decision)

    @app.post("/api/approvals/{approval_id}/execute")
    def execute(identity: Approver, approval_id: PathID):
        return approvals.execute(identity.merchant, approval_id, identity.actor)

    @app.get("/api/audit")
    def audit(identity: Operator, page: Page = 1, limit: Limit = 100):
        return list_audit(db, identity.merchant, limit=limit, offset=(page - 1) * limit)

    @app.get("/api/settings")
    def settings_view(identity: Operator):
        name = getattr(provider, "name", "simulated")
        status = "offline_ready" if name == "simulated" else (
            "configured" if getattr(provider, "configured", False) else "configuration_required"
        )
        return {"environment": "synthetic", "provider": name, "provider_mode": name,
                "provider_status": status,
                "ledger_mode": ledger.mode, "ledger_coverage": finance.ledger_coverage(identity.merchant),
                "merchant": identity.merchant,
                "merchants": ({identity.merchant: MERCHANTS[identity.merchant]} if conf.hosted_read_only else MERCHANTS),
                "anomaly_thresholds": [
                    {"signal": signal, "label": label, "unit": unit, "min_change": floor}
                    for signal, (label, unit, floor) in SIGNALS.items()
                ]}

    @app.get("/api/system")
    def system_view(identity: Operator):
        db_ready, ledger_ready = readiness()
        return {
            "evaluation_runs": evaluation_summaries(conf.evaluation_dir),
            "database": {"ready": db_ready},
            "ledger": {"ready": ledger_ready, "mode": ledger.mode,
                       "coverage": finance.ledger_coverage(identity.merchant) if db_ready else {}},
            "recent_agent_failures": investigations.recent_failure_count(identity.merchant) if db_ready else None,
        }

    @app.post("/api/ledger/recover")
    def recover_ledger(identity: Admin):
        return finance.recover_ledger(identity.merchant, actor=identity.actor)

    @app.post("/api/simulation/seed")
    def seed(identity: Admin, body: SeedInput):
        return finance.seed(identity.merchant, **body.model_dump(), actor=identity.actor)

    @app.post("/api/simulation/incidents", status_code=201)
    def incident(identity: Admin, body: IncidentInput):
        return finance.inject(identity.merchant, body.scenario, actor=identity.actor)

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, {"code": "not_found", "message": "The API route was not found."})
        dist = conf.frontend_dist.resolve()
        candidate = (dist / path).resolve()
        if path and candidate.is_relative_to(dist) and candidate.is_file():
            return FileResponse(candidate)
        index = dist / "index.html"
        if not index.is_file() or path.startswith("assets/"):
            raise HTTPException(404, {"code": "frontend_unavailable", "message": "Build and start the frontend."})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
