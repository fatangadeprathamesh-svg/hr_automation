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
                        state="ready",
                        phase="Demo data ready",
                        processed_rows=up.total_rows or 0,
                        total_rows=up.total_rows or 0,
                        progress_pct=100.0,
                        duration_seconds=elapsed,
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
