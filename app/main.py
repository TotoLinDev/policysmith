"""PolicySmith FastAPI application."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import BASE_DIR, llm_config, llm_configured
from .db import SessionLocal, get_db, init_db
from .gateway import audit_event_to_dict, invoke_gateway
from .models import DecisionLog, HardeningRun, PolicyVersion, Workspace
from .orchestrator import (
    create_hardening_run,
    demo_payload,
    run_to_dict,
    start_hardening_thread,
    startup,
)
from .policy import PolicyEngineError, PolicyEvaluator, opa_version
from .rate_limit import RateLimitExceeded, run_limiter
from .schemas import ConfirmRequest, GatewayRequest, HardeningRunCreate, PolicySpec
from .seed import WORKSPACE_ID, ensure_seeded, reset_demo, reset_sandbox


FRONTEND_DIST = BASE_DIR / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with SessionLocal() as db:
        ensure_seeded(db)
        startup(db)
    yield


app = FastAPI(
    title="PolicySmith",
    version="0.2.0",
    description="Executable guardrails for AI agent tool calls.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
    content: dict[str, Any]
    if isinstance(exc.detail, dict) and "error" in exc.detail:
        content = exc.detail
    else:
        content = {
            "error": {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail),
                "retryable": False,
            }
        }
    return JSONResponse(status_code=exc.status_code, content=content)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "retryable": False,
                "details": exc.errors(),
            }
        },
    )


def _get_workspace(db: Session) -> Workspace:
    workspace = db.get(Workspace, WORKSPACE_ID)
    if workspace is None:
        raise HTTPException(status_code=500, detail="Demo workspace is not initialized")
    return workspace


@app.get("/api/health")
def health(db: Session = Depends(get_db)) -> JSONResponse:
    database_ok = False
    try:
        db.execute(text("SELECT 1"))
        database_ok = True
    except Exception:
        database_ok = False
    try:
        version = opa_version()
        opa_ok = True
    except PolicyEngineError as exc:
        version = str(exc)
        opa_ok = False
    payload = {
        "status": "ok" if database_ok and opa_ok else "degraded",
        "service": "policysmith",
        "version": app.version,
        "database": "ok" if database_ok else "error",
        "opa": version if opa_ok else "unavailable",
        "opa_ready": opa_ok,
        "llm_configured": llm_configured(),
    }
    return JSONResponse(status_code=200 if database_ok and opa_ok else 503, content=payload)


@app.get("/api/demo")
def demo(db: Session = Depends(get_db)) -> dict[str, Any]:
    _get_workspace(db)
    payload = demo_payload(db)
    payload["llm_configured"] = llm_configured()
    cfg = llm_config()
    payload["llm_model"] = cfg["model"] or None
    return payload


@app.post("/api/hardening-runs", status_code=202)
def create_run(
    body: HardeningRunCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> JSONResponse:
    workspace = db.get(Workspace, body.workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    try:
        run = create_hardening_run(
            db,
            workspace_id=body.workspace_id,
            brief_text=body.brief_text,
            base_version_id=body.base_version_id,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if llm_configured():
        try:
            run_limiter.check_and_record(request.client.host if request.client else "unknown")
        except RateLimitExceeded as exc:
            # The run already exists only if we committed; it does not. Keep
            # the run row out of the database when the public cost guard trips.
            db.delete(run)
            db.commit()
            raise HTTPException(
                status_code=429,
                detail=str(exc),
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from exc
    start_hardening_thread(run.id)
    return JSONResponse(status_code=202, content={"run_id": run.id, "status": "queued"})


@app.get("/api/hardening-runs/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(HardeningRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Hardening run not found")
    return run_to_dict(db, run)


@app.post("/api/policies/{version_id}/publish")
def publish_version(
    version_id: str,
    body: ConfirmRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Publishing requires explicit confirmation")
    version = db.get(PolicyVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="Policy version not found")
    workspace = db.get(Workspace, version.workspace_id)
    if workspace is None:
        raise HTTPException(status_code=500, detail="Workspace missing")
    if version.status == "published":
        raise HTTPException(status_code=409, detail="Version is already published")
    if version.status != "draft":
        raise HTTPException(status_code=409, detail="Only draft versions can be published")

    run = db.get(HardeningRun, version.run_id) if version.run_id else None
    if run is None or run.status != "completed":
        raise HTTPException(status_code=409, detail="Version has no completed verification run")
    if run.base_version_id != workspace.active_version_id:
        raise HTTPException(
            status_code=409,
            detail="The workspace active version changed after this run; rerun hardening",
        )
    spec = PolicySpec.model_validate_json(version.spec_json)
    if any(getattr(spec.rules, field) is None for field in type(spec.rules).model_fields):
        raise HTTPException(
            status_code=409,
            detail="All four refund rules must be defined before publishing",
        )
    try:
        with PolicyEvaluator(version.rego_text) as evaluator:
            evaluator.check()
    except PolicyEngineError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    previous = db.get(PolicyVersion, workspace.active_version_id) if workspace.active_version_id else None
    if previous is not None and previous.id != version.id:
        previous.status = "archived"
    version.status = "published"
    workspace.active_version_id = version.id
    db.commit()
    return {
        "active_version_id": version.id,
        "active_version_label": version.label,
        "previous_version_id": previous.id if previous is not None else None,
        "status": "published",
    }


@app.post("/api/gateway/invoke")
def gateway_invoke(
    body: GatewayRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        return invoke_gateway(db, body)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/audit-events")
def audit_events(
    db: Session = Depends(get_db),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    query = db.query(DecisionLog).filter(DecisionLog.workspace_id == WORKSPACE_ID)
    if run_id:
        query = query.filter(DecisionLog.run_id == run_id)
    rows = query.order_by(DecisionLog.created_at.desc()).limit(limit).all()
    return {"items": [audit_event_to_dict(row) for row in rows]}


@app.post("/api/demo/reset")
def reset(body: ConfirmRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Reset requires explicit confirmation")
    running = (
        db.query(HardeningRun)
        .filter(
            HardeningRun.workspace_id == WORKSPACE_ID,
            HardeningRun.status.in_(["queued", "running"]),
        )
        .first()
    )
    if running is not None:
        raise HTTPException(status_code=409, detail="Cannot reset while a run is in progress")
    reset_demo(db)
    return {"active_version_label": "legacy-v1", "orders_reset": True}


@app.post("/api/demo/reset-sandbox")
def reset_runtime_sandbox(body: ConfirmRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Clear refunds/audit while keeping the active policy version."""

    if not body.confirm:
        raise HTTPException(status_code=400, detail="Reset requires explicit confirmation")
    running = (
        db.query(HardeningRun)
        .filter(
            HardeningRun.workspace_id == WORKSPACE_ID,
            HardeningRun.status.in_(["queued", "running"]),
        )
        .first()
    )
    if running is not None:
        raise HTTPException(status_code=409, detail="Cannot reset while a run is in progress")
    reset_sandbox(db)
    workspace = _get_workspace(db)
    return {"orders_reset": True, "active_version_id": workspace.active_version_id}


# The production image serves the built frontend from the same FastAPI origin.
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")

else:

    @app.get("/", include_in_schema=False)
    def api_welcome() -> dict[str, str]:
        return {
            "service": "PolicySmith",
            "message": "Frontend not built. Run the Vite build or open /docs.",
            "docs": "/docs",
        }
