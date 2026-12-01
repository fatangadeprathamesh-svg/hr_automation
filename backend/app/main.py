from contextlib import asynccontextmanager
import os
import logging
import traceback
import uuid
from fastapi import FastAPI, Depends, Request, HTTPException
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import text, desc
from app.config import settings
from app.database import get_db
from app.seed import init_db_and_seed
from app.auth.security import get_current_actor, ActorIdentity, create_access_token
from app.models.hr import Employee, Attendance, Timesheet, ExpenseClaim, Leave, AuditRun, AuditFlag
from app.models.master_hr import MasterUpload, MasterHRRecord
from app.models.duties import LeaveBalance
from app.api.imports import router as imports_router
from app.api.audit import router as audit_router
from app.api.corrections import router as corrections_router
from app.api.notifications import router as notifications_router
from app.api.enrichments import router as enrichments_router
from app.api.submissions import router as submissions_router
from app.api.exports import router as exports_router
from app.api.auth import router as auth_router
from app.api.explainers import router as explainers_router
from app.api.master_uploads import router as master_uploads_router
from app.api.duties import router as duties_router
from app.api.consent import router as consent_router
from app.services.purge_service import ensure_baseline_schema_and_accounts, purge_all_demo_data
from app.auth.security import require_role
from app.database import SessionLocal

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize and seed database: opt-in via SEED_DEMO_DATA=True
    if settings.SEED_DEMO_DATA:
        init_db_and_seed()
    elif not os.environ.get("PYTEST_CURRENT_TEST"):
        db = SessionLocal()
        try:
            ensure_baseline_schema_and_accounts(db)
        finally:
            db.close()
    yield


app = FastAPI(
    title="Month-End HR Self-Audit Assistant API",
    version="1.0.0",
    description="Automated deterministic HR self-audit assistant and compliance ledger.",
    lifespan=lifespan,
)

cors_origins_env = os.environ.get("CORS_ORIGINS", "")
cors_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()] if cors_origins_env else [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^https?://.*$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

app.include_router(imports_router)
app.include_router(audit_router)
app.include_router(corrections_router)
app.include_router(notifications_router)
app.include_router(enrichments_router)
app.include_router(submissions_router)
app.include_router(exports_router)
app.include_router(auth_router)
app.include_router(explainers_router, prefix="/api")
app.include_router(explainers_router)
app.include_router(master_uploads_router)
app.include_router(duties_router)
app.include_router(consent_router)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    req_id = str(uuid.uuid4())
    logger.error("Unhandled Exception [req_id=%s] on %s: %s\n%s", req_id, request.url.path, exc, traceback.format_exc())
    response = JSONResponse(
        status_code=500,
        content={
            "detail": f"Server error: {str(exc)}",
            "error_type": type(exc).__name__,
            "request_id": req_id,
            "path": request.url.path,
        },
    )
    origin = request.headers.get("origin")
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "*"
    else:
        response.headers["Access-Control-Allow-Origin"] = "*"
    return response


@app.get("/api/health")
@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db_status = "connected"
    try:
        from sqlalchemy import text
        db.execute(text("SELECT 1"))
    except Exception as e:
        db_status = f"error: {str(e)}"
    return {
        "status": "ok",
        "db": db_status,
        "service": "hr-self-audit-backend",
        "environment": "development" if settings.is_dev_mode else settings.ENVIRONMENT,
        "is_dev": settings.is_dev_mode,
        "organization_id": settings.ORGANIZATION_ID,
    }


@app.get("/auth/me")
def get_current_user_profile(actor: ActorIdentity = Depends(get_current_actor)):
    return {
        "actor_id": actor.actor_id,
        "role": actor.role,
        "organization_id": actor.organization_id,
        "email": actor.email,
        "is_service": actor.is_service,
    }


@app.get("/auth/token/{persona_id}")
def get_persona_jwt_token(persona_id: str, db: Session = Depends(get_db)):
    """Provides a valid signed JWT for test personas."""
    pid = persona_id.upper()
    role_map = {
        "EMP001": "employee",
        "MGR001": "manager",
        "HR001": "hr_admin",
    }
    role = role_map.get(pid, "employee")
    emp = db.query(Employee).filter(Employee.employee_id == pid).first()
    token = create_access_token({
        "sub": pid,
        "role": role,
        "org_id": settings.ORGANIZATION_ID,
        "email": emp.email if emp else f"{pid.lower()}@example.com",
    })
    return {
        "access_token": token,
        "token_type": "bearer",
        "persona_id": pid,
        "role": role,
    }


@app.post("/api/admin/reset-data")
def reset_all_data(
    actor: ActorIdentity = Depends(require_role("hr_admin")),
    db: Session = Depends(get_db),
):
    """
    Safely purges all uploaded, ingested, and synthetic data,
    resetting the compliance ledger to genesis while keeping schema and admin accounts.
    """
    from app.api.audit import invalidate_audit_cache
    invalidate_audit_cache()
    result = purge_all_demo_data(db)
    return {
        "status": "ok",
        "message": f"Successfully purged {result['total_deleted']} records across all tables.",
        "details": result,
    }


_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_FRONTEND_DIST = os.path.join(_REPO_ROOT, "frontend", "dist")
_FRONTEND_ASSETS = os.path.join(_FRONTEND_DIST, "assets")

if os.path.isdir(_FRONTEND_ASSETS):
    app.mount("/assets", StaticFiles(directory=_FRONTEND_ASSETS), name="frontend-assets")

_API_RESERVED_PREFIXES = (
    "api/",
    "auth/",
    "health",
    "audit-runs",
    "audit/",
    "audit-re-run",
    "audit-events",
    "employees/",
    "corrections",
    "submissions",
    "exports",
    "imports",
    "notifications",
    "enrichments",
    "ai/",
    "docs",
    "redoc",
    "openapi.json",
)


@app.get("/{full_path:path}", include_in_schema=False)
def serve_frontend_spa(full_path: str):
    """Serve built React SPA and static files when frontend/dist exists."""
    index_html = os.path.join(_FRONTEND_DIST, "index.html")
    if not os.path.isfile(index_html):
        raise HTTPException(status_code=404, detail="Not Found")

    clean_path = full_path.lstrip("/")
    if any(clean_path == p.rstrip("/") or clean_path.startswith(p) for p in _API_RESERVED_PREFIXES):
        raise HTTPException(status_code=404, detail="Not Found")

    if clean_path:
        dist_root = os.path.realpath(_FRONTEND_DIST)
        candidate = os.path.realpath(os.path.join(_FRONTEND_DIST, clean_path))
        if (candidate == dist_root or candidate.startswith(dist_root + os.sep)) and os.path.isfile(candidate):
            return FileResponse(candidate)

    return FileResponse(index_html)

