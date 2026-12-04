import hashlib
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import inspect
from app.database import SessionLocal, engine
from app.models.hr import Employee
from app.models.master_hr import MasterUpload
from app.services.master_import_service import MasterImportService

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = Path(__file__).resolve().parents[3]

_seed_lock = threading.Lock()
_seed_state: Dict[str, Any] = {
    "state": "idle",  # idle | seeding | ready | failed
    "phase": "Idle",
    "dataset": None,
    "processed_rows": 0,
    "total_rows": 0,
    "progress_pct": 0.0,
    "duration_seconds": None,
    "error": None,
    "upload_id": None,
}


def resolve_sample_data_path(filename: str) -> Optional[Path]:
    """Finds a bundled sample-data CSV file cleanly regardless of working directory."""
    candidates = [
        _REPO_ROOT / "sample-data" / filename,
        _BACKEND_DIR / "sample-data" / filename,
        Path("sample-data") / filename,
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def get_seed_status() -> Dict[str, Any]:
    """Returns a thread-safe snapshot of current startup/demo seeding progress."""
    with _seed_lock:
        return dict(_seed_state)


def _update_seed_state(**kwargs) -> None:
    with _seed_lock:
        _seed_state.update(kwargs)


def mark_stale_uploads_failed(db) -> int:
    """Marks any leftover in-flight MasterUpload rows from a prior crash/restart as failed."""
    stale = (
        db.query(MasterUpload)
        .filter(MasterUpload.status.in_(["queued", "processing"]))
        .all()
    )
    if not stale:
        return 0
    for row in stale:
        row.status = "failed"
        if not row.error_message:
            row.error_message = "Interrupted mid-import before completion (server restarted)."
    db.commit()
    logger.warning("Recovered %d interrupted upload(s) and marked them failed on startup.", len(stale))
    return len(stale)


def run_alembic_migrations() -> None:
    """
    Runs `alembic upgrade head` programmatically on startup.
    Safely stamps legacy pre-Alembic databases before applying newer migrations.
    """
    alembic_ini = _BACKEND_DIR / "alembic.ini"
    migrations_dir = _BACKEND_DIR / "migrations"
    if not alembic_ini.exists() or not migrations_dir.exists():
        logger.warning("Alembic config not found at %s; skipping migration runner.", alembic_ini)
        return

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(migrations_dir))

    insp = inspect(engine)
    tables = set(insp.get_table_names())

    # Legacy pre-alembic DB detection: tables exist without alembic_version
    if "alembic_version" not in tables and "employees" in tables:
        target_stamp = "004" if "master_uploads" in tables else "001"
        logger.info("Pre-Alembic database detected; stamping revision %s before upgrade.", target_stamp)
        command.stamp(cfg, target_stamp)

    command.upgrade(cfg, "head")
    logger.info("Alembic migrations verified at head.")


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def run_demo_import_sync(
    filename: str = "hr_audit_demo_oct.csv",
    actor_id: str = "service:startup_seed",
    actor_org: str = "ORG_DEMO_01",
    actor_role: str = "service",
    replace_all: bool = False,
) -> Optional[str]:
    """
    Imports a bundled sample-data CSV through MasterImportService.process_upload_task
    and tracks progress in _seed_state. Returns upload_id or None if file missing.
    """
    csv_path = resolve_sample_data_path(filename)
    if not csv_path:
        logger.warning("Bundled demo CSV '%s' not found; skipping demo seed.", filename)
        _update_seed_state(
            state="ready",
            phase="No demo file present",
            progress_pct=100.0,
        )
        return None

    started = time.time()
    upload_id = str(uuid.uuid4())
    _update_seed_state(
        state="seeding",
        phase="Preparing demo data...",
        dataset=filename,
        processed_rows=0,
        total_rows=0,
        progress_pct=2.0,
        duration_seconds=None,
        error=None,
        upload_id=upload_id,
    )

    try:
        sha256 = _compute_file_sha256(csv_path)
        db = SessionLocal()
        try:
            db.add(MasterUpload(
                id=upload_id,
                filename=filename,
                sha256=sha256,
                uploaded_by=actor_id,
                status="queued",
                total_rows=0,
                accepted_rows=0,
                rejected_rows=0,
                duplicate_warning=False,
            ))
            db.commit()
        finally:
            db.close()

        def _on_progress(processed: int, total: int, phase_label: str) -> None:
            pct = round((processed / total) * 85.0, 1) if total > 0 else 10.0
            _update_seed_state(
                state="seeding",
                phase=phase_label,
                processed_rows=processed,
                total_rows=total,
                progress_pct=min(92.0, max(5.0, pct)),
            )

        MasterImportService.process_upload_task(
            upload_id=upload_id,
            file_path=str(csv_path),
            actor_id=actor_id,
            actor_org=actor_org,
            actor_role=actor_role,
            replace_all=replace_all,
            progress_cb=_on_progress,
        )

        # Confirm final upload status
        db_check = SessionLocal()
        try:
            up = db_check.query(MasterUpload).filter(MasterUpload.id == upload_id).first()
            elapsed = round(time.time() - started, 2)
            if up and up.status == "done":
                _update_seed_state(
                    state="ready",
                    phase="Demo data ready",
                    processed_rows=up.total_rows or 0,
                    total_rows=up.total_rows or 0,
                    progress_pct=100.0,
                    duration_seconds=elapsed,
                    error=None,
                )
            else:
                err_msg = up.error_message if up else "Unknown demo seed failure"
                _update_seed_state(
                    state="failed",
                    phase="Demo seed failed",
                    duration_seconds=elapsed,
                    error=err_msg,
                )
        finally:
            db_check.close()
        return upload_id
    except Exception as exc:
        ref = uuid.uuid4().hex[:8]
        logger.exception("Demo seeding failed (%s) [ref=%s]: %s", filename, ref, exc)
        _update_seed_state(
            state="failed",
            phase="Demo seed failed",
            duration_seconds=round(time.time() - started, 2),
            error=f"Demo data preparation failed (ref: {ref})",
        )
        return None


def start_background_demo_seed(
    filename: str = "hr_audit_demo_oct.csv",
    actor_id: str = "service:startup_seed",
    actor_org: str = "ORG_DEMO_01",
    actor_role: str = "service",
    replace_all: bool = False,
) -> Optional[str]:
    """
    Queues a bundled sample-data CSV import, writes its MasterUpload row immediately,
    and executes MasterImportService.process_upload_task on a daemon thread so the API stays responsive.
    """
    csv_path = resolve_sample_data_path(filename)
    if not csv_path:
        _update_seed_state(state="ready", phase="No demo file present", progress_pct=100.0)
        return None

    with _seed_lock:
        if _seed_state.get("state") == "seeding":
            return _seed_state.get("upload_id")
        upload_id = str(uuid.uuid4())
        _seed_state.update({
            "state": "seeding",
            "phase": "Preparing demo data...",
            "dataset": filename,
            "processed_rows": 0,
            "total_rows": 0,
            "progress_pct": 1.0,
            "duration_seconds": None,
            "error": None,
            "upload_id": upload_id,
        })

    started = time.time()
    sha256 = _compute_file_sha256(csv_path)
    db = SessionLocal()
    try:
        db.add(MasterUpload(
            id=upload_id,
            filename=filename,
            sha256=sha256,
            uploaded_by=actor_id,
            status="queued",
            total_rows=0,
            accepted_rows=0,
            rejected_rows=0,
            duplicate_warning=False,
        ))
        db.commit()
    finally:
        db.close()

    def _worker() -> None:
        try:
            def _on_progress(processed: int, total: int, phase_label: str) -> None:
                pct = round((processed / total) * 85.0, 1) if total > 0 else 10.0
                _update_seed_state(
                    state="seeding",
                    phase=phase_label,
                    processed_rows=processed,
                    total_rows=total,
                    progress_pct=min(92.0, max(5.0, pct)),
                )

            MasterImportService.process_upload_task(
                upload_id=upload_id,
                file_path=str(csv_path),
                actor_id=actor_id,
                actor_org=actor_org,
                actor_role=actor_role,
                replace_all=replace_all,
                progress_cb=_on_progress,
            )

            db_check = SessionLocal()
            try:
                up = db_check.query(MasterUpload).filter(MasterUpload.id == upload_id).first()
                elapsed = round(time.time() - started, 2)
                if up and up.status == "done":
                    _update_seed_state(
                        state="seeding",
                        phase="Running initial automated close & duty bots...",
                        processed_rows=up.total_rows or 0,
                        total_rows=up.total_rows or 0,
                        progress_pct=94.0,
                        duration_seconds=elapsed,
                        error=None,
                    )
                    run_post_seed_automation_sync("2026-10")
                    _update_seed_state(
                        state="ready",
                        phase="Demo data & initial close ready",
                        processed_rows=up.total_rows or 0,
                        total_rows=up.total_rows or 0,
                        progress_pct=100.0,
                        duration_seconds=round(time.time() - started, 2),
                        error=None,
                    )
                else:
                    _update_seed_state(
                        state="failed",
                        phase="Demo seed failed",
                        duration_seconds=elapsed,
                        error=up.error_message if up else "Unknown demo seed failure",
                    )
            finally:
                db_check.close()
        except Exception as exc:
            ref = uuid.uuid4().hex[:8]
            logger.exception("Background demo seed failed (%s) [ref=%s]: %s", filename, ref, exc)
            _update_seed_state(
                state="failed",
                phase="Demo seed failed",
                duration_seconds=round(time.time() - started, 2),
                error=f"Demo data preparation failed (ref: {ref})",
            )

    threading.Thread(target=_worker, name=f"demo-seed-{filename}", daemon=True).start()
    return upload_id


_escalation_tick_started = False
_escalation_tick_lock = threading.Lock()


def run_post_seed_automation_sync(period: str = "2026-10") -> Dict[str, Any]:
    """
    Idempotently seeds HR Duties tasks (via seed_all_duties + automated duty bots)
    and executes the initial automated Close Run for `period` if none exists yet.
    Safe to call from background threads; never raises to callers.
    """
    from app.config import settings
    from app.models.close_run import CloseRun
    from app.models.duties import ComplianceDeadline, DutyTask, POSHAwarenessSession, POSHRecord, PayrollRun
    from app.seed_duties import seed_all_duties
    from app.services.close_run_service import CloseRunService, _append_idempotent_ledger_event
    from app.services.duty_engine import DutyEngineService, PayrollEngine
    from sqlalchemy import func

    result: Dict[str, Any] = {"duties_seeded": False, "close_run_id": None, "skipped_close": False}
    db = SessionLocal()
    try:
        emp_count = db.query(Employee).count()
        if emp_count == 0:
            return result

        # 1. Seed duties & run deterministic duty bots idempotently
        try:
            seed_all_duties(db)
            if not db.query(PayrollRun).filter(PayrollRun.period == period).first():
                PayrollEngine.calculate_monthly_payroll(db, period=period)

            for dl in db.query(ComplianceDeadline).filter(ComplianceDeadline.period == period).all():
                title = f"Statutory Return Sign-off: {dl.title} ({dl.period})"
                if not db.query(DutyTask).filter(DutyTask.duty_key == "labour_compliance", DutyTask.title == title).first():
                    DutyEngineService.create_task(
                        db=db,
                        duty_key="labour_compliance",
                        title=title,
                        category="Statutory & Legal",
                        payload={"authority": dl.authority, "due_date": dl.due_date.isoformat(), "description": dl.description},
                        prepared_by="bot:compliance",
                        due_date=dl.due_date,
                        status_val="awaiting_approval",
                    )

            posh_title = "POSH Annual Statutory Return (Aggregate Summary)"
            if not db.query(DutyTask).filter(DutyTask.duty_key == "posh", DutyTask.title == posh_title).first():
                total_received = db.query(POSHRecord).count()
                total_disposed = db.query(POSHRecord).filter(POSHRecord.status.in_(["resolved", "dismissed"])).count()
                awareness_count = db.query(POSHAwarenessSession).count()
                attendees = db.query(func.coalesce(func.sum(POSHAwarenessSession.attendees_count), 0)).scalar() or 0
                DutyEngineService.create_task(
                    db=db,
                    duty_key="posh",
                    title=posh_title,
                    category="Workplace Safety & Ethics",
                    payload={
                        "annual_period": "2026",
                        "complaints_received": total_received,
                        "complaints_disposed": total_disposed,
                        "complaints_pending": total_received - total_disposed,
                        "awareness_workshops_held": awareness_count,
                        "employees_sensitized": attendees,
                    },
                    prepared_by="bot:posh_aggregator",
                    status_val="awaiting_approval",
                )
            result["duties_seeded"] = True
        except Exception as duty_exc:
            logger.warning("Post-seed duty bot setup encountered non-fatal error: %s", duty_exc)
            db.rollback()

        # 2. Auto-run the first Close Run for `period` if none exists yet (idempotent, actor: system)
        org_id = settings.ORGANIZATION_ID
        existing_close = (
            db.query(CloseRun)
            .filter(CloseRun.organization_id == org_id, CloseRun.period == period)
            .first()
        )
        if existing_close:
            result["close_run_id"] = existing_close.close_run_id
            result["skipped_close"] = True
            return result

        has_uploads = db.query(MasterUpload).first() is not None
        if not has_uploads:
            return result

        run = CloseRunService.start_close_run(
            db=db,
            period=period,
            actor_id="system",
            organization_id=org_id,
            config_overrides={
                "run_label": "Initial automated close",
                "auto_triggered": True,
            },
        )
        run = CloseRunService.execute_close_run_sync(db=db, close_run_id=run.close_run_id)
        _append_idempotent_ledger_event(
            db=db,
            organization_id=org_id,
            action_type="INITIAL_AUTOMATED_CLOSE",
            target_entity="close_runs",
            target_id=f"initial_automated_close_{period}",
            payload_diff={
                "label": "Initial automated close",
                "period": period,
                "close_run_id": run.close_run_id,
                "status": run.status,
                "summary": run.summary,
            },
        )
        db.commit()
        result["close_run_id"] = run.close_run_id
        logger.info("Initial automated close completed for %s (run_id=%s)", period, run.close_run_id)
    except Exception as exc:
        logger.warning("Post-seed automation failed safely: %s", exc)
    finally:
        db.close()
    return result


def start_post_seed_automation_background(period: str = "2026-10") -> None:
    """Runs post-seed duties bots + initial automated close in a daemon thread."""
    threading.Thread(
        target=run_post_seed_automation_sync,
        args=(period,),
        name=f"post-seed-automation-{period}",
        daemon=True,
    ).start()


def start_escalation_background_tick(interval_seconds: int = 60) -> None:
    """
    Lightweight background tick every `interval_seconds` that performs a fast
    read-only check for overdue SLA chase timers and writes only when due.
    Prevents any DB writes on GET endpoints.
    """
    global _escalation_tick_started
    with _escalation_tick_lock:
        if _escalation_tick_started:
            return
        _escalation_tick_started = True

    def _tick_loop() -> None:
        from datetime import datetime, timezone
        from app.config import settings
        from app.models.close_run import ChaseNotification
        from app.services.close_run_service import CloseRunService

        while True:
            time.sleep(interval_seconds)
            db = SessionLocal()
            try:
                now = datetime.now(timezone.utc)
                due_periods = (
                    db.query(ChaseNotification.period)
                    .filter(
                        ChaseNotification.status.in_(["sent", "escalated"]),
                        ChaseNotification.escalation_level != "hr",
                        ChaseNotification.due_at.isnot(None),
                        ChaseNotification.due_at <= now,
                    )
                    .distinct()
                    .all()
                )
                for (p,) in due_periods:
                    if p:
                        CloseRunService.advance_escalation_for_period(db, p, settings.ORGANIZATION_ID)
            except Exception as exc:
                logger.debug("Background escalation tick skipped: %s", exc)
            finally:
                db.close()

    threading.Thread(target=_tick_loop, name="close-sla-escalation-tick", daemon=True).start()


def run_startup_demo_seed_sync() -> None:
    """Synchronous startup helper (used by seed.py CLI or unit tests) when employees table is empty."""
    db = SessionLocal()
    try:
        emp_count = db.query(Employee).count()
    finally:
        db.close()

    # Run only when no business employees exist yet (<= 4 core personas and 0 master uploads)
    if emp_count == 0:
        run_demo_import_sync("hr_audit_demo_oct.csv")
        return

    db2 = SessionLocal()
    try:
        has_uploads = db2.query(MasterUpload).first() is not None
    finally:
        db2.close()

    if emp_count <= 4 and not has_uploads:
        run_demo_import_sync("hr_audit_demo_oct.csv")
    else:
        _update_seed_state(state="ready", phase="Demo data ready", progress_pct=100.0)
