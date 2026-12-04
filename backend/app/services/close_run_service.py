import csv
import hashlib
import json
import logging
import os
import threading
import time
from collections import defaultdict
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.exports.close_pack_generator import ClosePackGenerator
from app.models.base import generate_uuid
from app.models.close_run import (
    AutoResolution,
    ChaseNotification,
    CloseDecision,
    CloseRun,
    CloseRunStep,
    PayrollGatePack,
)
from app.models.duties import EmployeeSalary
from app.models.hr import (
    Attendance,
    AuditEvent,
    AuditFlag,
    AuditRun,
    Correction,
    Employee,
    ExpenseClaim,
    Leave,
    SourceImport,
    Timesheet,
)
from app.models.master_hr import MasterHRRecord, MasterUpload
from app.rules.engine import AuditEngine, get_period_date_range

logger = logging.getLogger(__name__)
_close_run_start_lock = threading.Lock()

CLOSE_STEPS: List[Tuple[int, str, str]] = [
    (1, "data_check", "Data Check"),
    (2, "audit", "9-Rule Audit Evaluation"),
    (3, "auto_resolve", "Deterministic Auto-Resolve"),
    (4, "chase", "Chase Employees & Managers"),
    (5, "escalate", "Apply SLA & Escalate"),
    (6, "pre_payroll_gate", "Pre-Payroll Gate & Dual Pack"),
    (7, "report", "Impact & Ground-Truth Report"),
]

DEFAULT_CLOSE_CONFIG: Dict[str, Any] = {
    "hours_mismatch_max_minutes": 60.0,
    "missing_punch_min_hours": 6.0,
    "missing_punch_max_hours": 9.5,
    "employee_sla_hours": 24.0,
    "manager_sla_hours": 24.0,
    "stale_import_hours": 24.0,
    "assumed_minutes_per_exception": 4.0,
    "demo_timers": False,
}

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
GROUND_TRUTH_PATH = REPO_ROOT / "sample-data" / "hr_audit_demo_oct_ground_truth.csv"
EXPORT_DIR = Path(__file__).resolve().parent.parent.parent / "storage" / "exports"

# Rules eligible for HR Decisions queue immediately as policy exceptions
POLICY_EXCEPTION_RULES = {"LEAVE_CONFLICT"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _invalidate_caches() -> None:
    try:
        from app.api.audit import invalidate_audit_cache
        invalidate_audit_cache()
    except Exception:
        pass


def _resolve_manager_for_employee(
    emp: Optional[Employee],
    emp_by_id: Dict[str, Employee],
    emp_by_name: Dict[str, Employee],
) -> Optional[Employee]:
    if not emp:
        return None
    if emp.manager_id and emp.manager_id in emp_by_id:
        return emp_by_id[emp.manager_id]
    if emp.manager:
        mgr = emp_by_name.get(emp.manager.strip().lower())
        if mgr and mgr.employee_id != emp.employee_id:
            return mgr
    return None


def _pick_hr_admin_id(employees: List[Employee]) -> str:
    for e in employees:
        if e.employee_id in ("EMP0003", "HR001") or (e.email or "").lower() in ("carol@company.com", "carol.hr@example.com"):
            return e.employee_id
    return "EMP0003"


def _load_hourly_rates(db: Session) -> Dict[str, float]:
    """Derives approximate hourly rates from monthly_gross salary rows (safe if absent)."""
    rates: Dict[str, float] = {}
    for s in db.query(EmployeeSalary).all():
        mg = float(getattr(s, "monthly_gross", 0) or 0)
        if mg > 0:
            rates[s.employee_id] = round(mg / 160.0, 2)
    return rates


def _compute_money_at_risk(
    rule_id: str,
    evidence: Dict[str, Any],
    hourly_rate: float = 50.0,
) -> float:
    """Deterministic money-at-risk estimate for ranking HR decisions."""
    if rule_id in ("MISSING_RECEIPT", "OVER_LIMIT_CLAIM", "DUPLICATE_CLAIM"):
        amt = evidence.get("amount") or evidence.get("excess_amount") or 0.0
        try:
            return round(max(float(amt), 0.0), 2)
        except (TypeError, ValueError):
            return 0.0
    if rule_id == "OVERTIME_NO_APPROVAL":
        hrs = float(evidence.get("hours_total") or 10.0)
        ot_hrs = max(hrs - 8.0, 1.0)
        return round(ot_hrs * hourly_rate * 1.5, 2)
    if rule_id == "HOURS_MISMATCH":
        diff_hrs = float(evidence.get("diff") or (float(evidence.get("delta_minutes") or 60.0) / 60.0))
        return round(max(diff_hrs, 0.5) * hourly_rate, 2)
    if rule_id == "MISSING_PUNCH":
        return round(8.0 * hourly_rate, 2)
    if rule_id == "LEAVE_CONFLICT":
        return round(8.0 * hourly_rate, 2)
    if rule_id == "PENDING_APPROVAL":
        return round(8.0 * hourly_rate, 2)
    return round(hourly_rate, 2)


def _stable_hash(data: Any) -> str:
    raw = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _append_idempotent_ledger_event(
    db: Session,
    organization_id: str,
    action_type: str,
    target_entity: str,
    target_id: str,
    payload_diff: Dict[str, Any],
) -> bool:
    """Appends an AuditEvent only if an identical target_id + action_type was not already logged."""
    exists = (
        db.query(AuditEvent.event_id)
        .filter(
            AuditEvent.organization_id == organization_id,
            AuditEvent.action_type == action_type,
            AuditEvent.target_entity == target_entity,
            AuditEvent.target_id == target_id,
        )
        .first()
    )
    if exists:
        return False
    db.add(
        AuditEvent(
            organization_id=organization_id,
            actor_id="system",
            actor_role="system",
            action_type=action_type,
            target_entity=target_entity,
            target_id=target_id,
            payload_diff=payload_diff,
            occurred_at=_utcnow(),
        )
    )
    return True


def _sync_employee_run_counts(db: Session, period: str, employee_ids: Optional[List[str]] = None) -> None:
    """Recomputes blocking_count, warning_count, and submission_allowed on existing AuditRun rows."""
    q = db.query(AuditRun).filter(AuditRun.period == period)
    if employee_ids:
        q = q.filter(AuditRun.employee_id.in_(employee_ids))
    runs = q.all()
    if not runs:
        return
    run_ids = [r.audit_run_id for r in runs]
    flags_by_run: Dict[str, List[AuditFlag]] = defaultdict(list)
    for fl in db.query(AuditFlag).filter(AuditFlag.audit_run_id.in_(run_ids)).all():
        flags_by_run[fl.audit_run_id].append(fl)

    for r in runs:
        flags = flags_by_run.get(r.audit_run_id, [])
        unresolved_blocking = sum(
            1
            for f in flags
            if f.outcome == "fail" and f.severity == "blocking" and f.resolution_status == "unresolved"
        )
        unresolved_warn = sum(
            1
            for f in flags
            if f.severity == "warning" and f.outcome in ("fail", "unknown") and f.resolution_status == "unresolved"
        )
        r.blocking_count = unresolved_blocking
        r.warning_count = unresolved_warn
        r.submission_allowed = (unresolved_blocking == 0 and r.data_health == "complete")


class CloseRunService:
    @staticmethod
    def merge_config(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        cfg = dict(DEFAULT_CLOSE_CONFIG)
        if raw:
            for k, v in raw.items():
                if v is not None:
                    cfg[k] = v
        if cfg.get("demo_timers") and not settings.is_dev_mode:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Demo timers can only be enabled in DEV mode.",
            )
        return cfg

    @staticmethod
    def start_close_run(
        db: Session,
        period: str,
        actor_id: str,
        organization_id: str,
        config_overrides: Optional[Dict[str, Any]] = None,
    ) -> CloseRun:
        with _close_run_start_lock:
            active = (
                db.query(CloseRun)
                .filter(
                    CloseRun.organization_id == organization_id,
                    CloseRun.period == period,
                    CloseRun.status.in_(["queued", "running"]),
                )
                .first()
            )
            if active:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"A close run ({active.close_run_id}) is already in progress for period {period}.",
                )

            cfg = CloseRunService.merge_config(config_overrides)
            run_id = generate_uuid()
            run = CloseRun(
                close_run_id=run_id,
                organization_id=organization_id,
                period=period,
                status="queued",
                triggered_by=actor_id,
                current_step_index=0,
                current_step_name="Queued",
                config=cfg,
                summary={},
                started_at=_utcnow(),
                created_at=_utcnow(),
            )
            db.add(run)
            for order, key, name in CLOSE_STEPS:
                db.add(
                    CloseRunStep(
                        step_id=generate_uuid(),
                        close_run_id=run_id,
                        step_order=order,
                        step_key=key,
                        step_name=name,
                        status="pending",
                        attempts=0,
                        max_retries=3,
                        counts={},
                    )
                )
            db.commit()
            db.refresh(run)
            return run

    @staticmethod
    def execute_close_run_sync(
        db: Session,
        close_run_id: str,
        resume_from_failed: bool = False,
        step_hook: Optional[Callable[[str, int], None]] = None,
        backoff_seconds: Optional[Tuple[float, ...]] = None,
    ) -> CloseRun:
        """
        Executes all 7 deterministic close steps sequentially with 3x retry + backoff.
        When resume_from_failed=True, skips completed steps and resumes from the failed step.
        """
        run = db.query(CloseRun).filter(CloseRun.close_run_id == close_run_id).first()
        if not run:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Close run not found.")

        delays = backoff_seconds or ((0.02, 0.05, 0.1) if os.environ.get("PYTEST_CURRENT_TEST") else (0.25, 0.75, 1.5))

        run.status = "running"
        run.error_message = None
        db.commit()

        steps = (
            db.query(CloseRunStep)
            .filter(CloseRunStep.close_run_id == close_run_id)
            .order_by(CloseRunStep.step_order.asc())
            .all()
        )

        # Preserve prior summary when resuming
        ctx: Dict[str, Any] = dict(run.summary or {})
        ctx["period"] = run.period
        ctx["organization_id"] = run.organization_id
        ctx["config"] = run.config or dict(DEFAULT_CLOSE_CONFIG)

        for step in steps:
            if resume_from_failed and step.status == "completed":
                continue

            step.status = "running"
            step.started_at = _utcnow()
            step.error_message = None
            run.current_step_index = step.step_order
            run.current_step_name = step.step_name
            db.commit()

            last_err: Optional[Exception] = None
            succeeded = False
            step_counts: Dict[str, Any] = {}
            max_attempts = step.max_retries or 3

            for attempt in range(1, max_attempts + 1):
                step.attempts = attempt
                db.commit()
                t0 = time.perf_counter()
                savepoint = db.begin_nested()
                try:
                    if step_hook:
                        step_hook(step.step_key, attempt)
                    step_counts = CloseRunService._run_single_step(db, run, step.step_key, ctx)
                    savepoint.commit()
                    step.duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    step.counts = step_counts
                    step.status = "completed"
                    step.completed_at = _utcnow()

                    # Write idempotent ledger entry keyed by steady-state signature (avoids duplicates on idempotent re-run)
                    steady_map = {
                        "data_check": {
                            "employees_active": step_counts.get("employees_active"),
                            "total_period_rows": step_counts.get("total_period_rows"),
                        },
                        "audit": {
                            "employees_evaluated": step_counts.get("employees_evaluated"),
                            "exceptions_found": step_counts.get("exceptions_found"),
                        },
                        "auto_resolve": {
                            "total_auto_resolved": step_counts.get("total_auto_resolved"),
                        },
                        "chase": {
                            "total_open_chased": step_counts.get("total_open_chased"),
                        },
                        "escalate": {
                            "total_in_hr_queue": step_counts.get("total_in_hr_queue"),
                        },
                        "pre_payroll_gate": {
                            "ready_count": step_counts.get("ready_count"),
                            "held_count": step_counts.get("held_count"),
                        },
                        "report": {
                            "exceptions_found": step_counts.get("exceptions_found"),
                            "auto_resolved_count": step_counts.get("auto_resolved_count"),
                            "chased_count": step_counts.get("chased_count"),
                            "escalated_count": step_counts.get("escalated_count"),
                            "left_for_humans": step_counts.get("left_for_humans"),
                        },
                    }
                    state_sig = _stable_hash({"step": step.step_key, "steady": steady_map.get(step.step_key, step_counts)})
                    target_id = f"{run.period}:{step.step_key}:{state_sig}"
                    wrote_ledger = _append_idempotent_ledger_event(
                        db=db,
                        organization_id=run.organization_id,
                        action_type=f"CLOSE_STEP_{step.step_key.upper()}",
                        target_entity="close_runs",
                        target_id=target_id,
                        payload_diff={
                            "close_run_id": run.close_run_id,
                            "period": run.period,
                            "step_key": step.step_key,
                            "counts": step_counts,
                        },
                    )
                    if not wrote_ledger:
                        step_counts["idempotent_ledger_reused"] = True
                        step.counts = dict(step_counts)

                    run.summary = CloseRunService._build_run_summary(db, run, ctx)
                    db.commit()
                    succeeded = True
                    break
                except Exception as exc:
                    if savepoint.is_active:
                        savepoint.rollback()
                    last_err = exc
                    logger.warning(
                        "Close run %s step %s attempt %d/%d failed: %s",
                        close_run_id,
                        step.step_key,
                        attempt,
                        max_attempts,
                        exc,
                    )
                    if attempt < max_attempts:
                        time.sleep(delays[min(attempt - 1, len(delays) - 1)])

            if not succeeded:
                # Persist failure clearly without traceback/SQL leakage
                msg = str(last_err) or f"Step '{step.step_name}' failed after {max_attempts} attempts."
                step = db.query(CloseRunStep).filter(CloseRunStep.step_id == step.step_id).first()
                run = db.query(CloseRun).filter(CloseRun.close_run_id == close_run_id).first()
                step.status = "failed"
                step.error_message = msg[:500]
                step.completed_at = _utcnow()
                run.status = "failed"
                run.error_message = f"Failed at step {step.step_order} ({step.step_name}): {msg[:400]}"
                db.commit()
                db.refresh(run)
                return run

        run.status = "completed"
        run.completed_at = _utcnow()
        run.current_step_index = len(CLOSE_STEPS)
        run.current_step_name = "Completed"
        run.summary = CloseRunService._build_run_summary(db, run, ctx)
        run.state_fingerprint = _stable_hash(run.summary)
        db.commit()
        db.refresh(run)
        _invalidate_caches()
        return run

    @staticmethod
    def run_close_background(close_run_id: str, resume_from_failed: bool = False) -> None:
        db = SessionLocal()
        try:
            CloseRunService.execute_close_run_sync(
                db=db,
                close_run_id=close_run_id,
                resume_from_failed=resume_from_failed,
            )
        except Exception as exc:
            logger.exception("Background close run %s aborted: %s", close_run_id, exc)
            try:
                run = db.query(CloseRun).filter(CloseRun.close_run_id == close_run_id).first()
                if run and run.status != "failed":
                    run.status = "failed"
                    run.error_message = str(exc)[:400]
                    db.commit()
            except Exception:
                db.rollback()
        finally:
            db.close()

    @staticmethod
    def retry_failed_run(
        db: Session,
        close_run_id: str,
        step_hook: Optional[Callable[[str, int], None]] = None,
        run_sync: bool = True,
    ) -> CloseRun:
        run = db.query(CloseRun).filter(CloseRun.close_run_id == close_run_id).first()
        if not run:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Close run not found.")
        if run.status != "failed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Close run is '{run.status}', not 'failed'.",
            )
        if run_sync:
            return CloseRunService.execute_close_run_sync(
                db=db,
                close_run_id=close_run_id,
                resume_from_failed=True,
                step_hook=step_hook,
            )
        run.status = "queued"
        run.error_message = None
        db.commit()
        db.refresh(run)
        return run

    @staticmethod
    def _run_single_step(db: Session, run: CloseRun, step_key: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
        period = run.period
        if step_key == "data_check":
            return CloseRunService._step_data_check(db, period)
        if step_key == "audit":
            return CloseRunService._step_audit(db, run, ctx)
        if step_key == "auto_resolve":
            return CloseRunService._step_auto_resolve(db, run, ctx)
        if step_key == "chase":
            return CloseRunService._step_chase(db, run, ctx)
        if step_key == "escalate":
            return CloseRunService._step_escalate(db, run)
        if step_key == "pre_payroll_gate":
            return CloseRunService._step_pre_payroll_gate(db, run, ctx)
        if step_key == "report":
            return CloseRunService._step_report(db, run, ctx)
        raise ValueError(f"Unknown close step '{step_key}'")

    @staticmethod
    def _step_data_check(db: Session, period: str) -> Dict[str, Any]:
        start_d, end_d = get_period_date_range(period)
        att_cnt = db.query(Attendance).filter(Attendance.work_date >= start_d, Attendance.work_date < end_d).count()
        ts_cnt = db.query(Timesheet).filter(Timesheet.work_date >= start_d, Timesheet.work_date < end_d).count()
        exp_cnt = db.query(ExpenseClaim).filter(ExpenseClaim.claim_date >= start_d, ExpenseClaim.claim_date < end_d).count()
        lv_cnt = db.query(Leave).filter(Leave.start_date < end_d, Leave.end_date >= start_d).count()
        emp_cnt = db.query(Employee).filter(Employee.is_active == True).count()

        total_period_rows = att_cnt + ts_cnt + exp_cnt + lv_cnt
        if total_period_rows == 0:
            raise ValueError(
                f"No attendance, timesheet, expense, or leave records found for period {period}. Import data first."
            )

        latest_upload = db.query(MasterUpload).order_by(desc(MasterUpload.uploaded_at)).first()
        latest_source = (
            db.query(SourceImport)
            .filter(SourceImport.covered_period == period)
            .order_by(desc(SourceImport.imported_at))
            .first()
        )
        latest_ts = None
        if latest_upload and latest_upload.uploaded_at:
            latest_ts = _as_utc(latest_upload.uploaded_at)
        if latest_source and latest_source.imported_at:
            src_dt = _as_utc(latest_source.imported_at)
            if latest_ts is None or (src_dt and src_dt > latest_ts):
                latest_ts = src_dt

        return {
            "period": period,
            "employees_active": emp_cnt,
            "attendance_rows": att_cnt,
            "timesheet_rows": ts_cnt,
            "expense_rows": exp_cnt,
            "leave_rows": lv_cnt,
            "total_period_rows": total_period_rows,
            "latest_import_at": latest_ts.isoformat() if latest_ts else None,
        }

    @staticmethod
    def _step_audit(db: Session, run: CloseRun, ctx: Dict[str, Any]) -> Dict[str, Any]:
        engine = AuditEngine()
        res = engine.evaluate_all_employees(
            db=db,
            period=run.period,
            trigger_source=f"close_run:{run.close_run_id}",
            write_ledger_event=False,
            commit=False,
        )
        # Count total detected fail exceptions (including already auto-resolved whose flags resolved/vanished)
        run_ids = [r[0] for r in db.query(AuditRun.audit_run_id).filter(AuditRun.period == run.period).all()]
        fail_flags_cnt = (
            db.query(AuditFlag)
            .filter(
                AuditFlag.audit_run_id.in_(run_ids),
                AuditFlag.outcome == "fail",
            )
            .count()
            if run_ids
            else 0
        )
        # Include applied MISSING_PUNCH & DUPLICATE_CLAIM resolutions whose raw records were corrected/withdrawn
        mutated_auto_cnt = (
            db.query(AutoResolution)
            .filter(
                AutoResolution.period == run.period,
                AutoResolution.rule_id.in_(["MISSING_PUNCH", "DUPLICATE_CLAIM"]),
                AutoResolution.status == "applied",
            )
            .count()
        )
        exceptions_found = fail_flags_cnt + mutated_auto_cnt
        ctx["exceptions_found"] = exceptions_found
        return {
            "employees_evaluated": res["total_employees"],
            "audit_runs": res["total_runs"],
            "exceptions_found": exceptions_found,
            "open_blocking": res["total_blocking"],
            "open_warning": res["total_warning"],
        }

    @staticmethod
    def _step_auto_resolve(db: Session, run: CloseRun, ctx: Dict[str, Any]) -> Dict[str, Any]:
        period = run.period
        cfg = run.config or DEFAULT_CLOSE_CONFIG
        max_mismatch_mins = float(cfg.get("hours_mismatch_max_minutes", 60.0))
        punch_min_h = float(cfg.get("missing_punch_min_hours", 6.0))
        punch_max_h = float(cfg.get("missing_punch_max_hours", 9.5))

        start_d, end_d = get_period_date_range(period)

        # Track existing resolutions for idempotency & respecting prior HR Undo
        existing_resolutions = (
            db.query(AutoResolution)
            .filter(AutoResolution.period == period)
            .all()
        )
        touched_keys = {
            (ar.employee_id, ar.rule_id, ar.record_id)
            for ar in existing_resolutions
        }
        already_applied_count = sum(1 for ar in existing_resolutions if ar.status == "applied")

        runs = db.query(AuditRun).filter(AuditRun.period == period).all()
        run_emp_map = {r.audit_run_id: r.employee_id for r in runs}
        run_ids = list(run_emp_map.keys())
        unresolved_flags = (
            db.query(AuditFlag)
            .filter(
                AuditFlag.audit_run_id.in_(run_ids),
                AuditFlag.outcome == "fail",
                AuditFlag.resolution_status == "unresolved",
                AuditFlag.rule_id.in_(["MISSING_PUNCH", "HOURS_MISMATCH", "DUPLICATE_CLAIM"]),
            )
            .all()
            if run_ids
            else []
        )
        if not unresolved_flags:
            return {
                "newly_auto_resolved": 0,
                "total_auto_resolved": already_applied_count,
                "by_rule": {},
            }

        # Preload operational tables once for speed
        att_by_rec: Dict[str, Attendance] = {}
        att_by_id: Dict[str, Attendance] = {}
        for att in db.query(Attendance).filter(Attendance.work_date >= start_d, Attendance.work_date < end_d).all():
            att_by_id[att.id] = att
            if att.source_record_id:
                att_by_rec[att.source_record_id] = att

        ts_by_rec: Dict[str, Timesheet] = {}
        ts_by_emp_date: Dict[Tuple[str, date], List[Timesheet]] = defaultdict(list)
        for ts in db.query(Timesheet).filter(Timesheet.work_date >= start_d, Timesheet.work_date < end_d).all():
            if ts.source_record_id:
                ts_by_rec[ts.source_record_id] = ts
            ts_by_emp_date[(ts.employee_id, ts.work_date)].append(ts)

        claims_by_rec: Dict[str, ExpenseClaim] = {}
        claims_by_emp: Dict[str, List[ExpenseClaim]] = defaultdict(list)
        for cl in (
            db.query(ExpenseClaim)
            .filter(ExpenseClaim.claim_date >= start_d, ExpenseClaim.claim_date < end_d)
            .order_by(ExpenseClaim.imported_at.asc(), ExpenseClaim.source_record_id.asc(), ExpenseClaim.id.asc())
            .all()
        ):
            claims_by_emp[cl.employee_id].append(cl)
            if cl.source_record_id:
                claims_by_rec[cl.source_record_id] = cl
            claims_by_rec[cl.id] = cl

        break_mins_by_rec: Dict[str, float] = {}
        target_rec_ids = [f.record_id for f in unresolved_flags if f.rule_id == "MISSING_PUNCH" and f.record_id]
        if target_rec_ids:
            for i in range(0, len(target_rec_ids), 500):
                chunk = target_rec_ids[i:i + 500]
                for mr in db.query(MasterHRRecord).filter(MasterHRRecord.record_id.in_(chunk)).all():
                    if mr.break_minutes is not None:
                        break_mins_by_rec[mr.record_id] = float(mr.break_minutes)

        newly_resolved = 0
        by_rule_counts: Dict[str, int] = defaultdict(int)
        affected_emp_ids: set = set()

        for flag in unresolved_flags:
            emp_id = run_emp_map.get(flag.audit_run_id)
            rec_id = str(flag.record_id or "")
            if not emp_id or not rec_id:
                continue
            if (emp_id, flag.rule_id, rec_id) in touched_keys:
                continue

            ev = dict(flag.evidence or {})

            # 1) MISSING_PUNCH playbook
            if flag.rule_id == "MISSING_PUNCH":
                att = att_by_rec.get(rec_id) or att_by_id.get(str(ev.get("entity_id") or ""))
                if not att or not att.clock_in or att.clock_out is not None:
                    continue
                day_ts_list = ts_by_emp_date.get((emp_id, att.work_date), [])
                approved_ts = None
                approved_hours = 0.0
                for ts in day_ts_list:
                    st = (ts.status or ts.approval_state or "").strip().lower()
                    if st != "approved":
                        continue
                    hrs = (
                        float(ts.hours_total)
                        if ts.hours_total is not None
                        else float(ts.regular_hours or 0.0) + float(ts.overtime_hours or 0.0)
                    )
                    if punch_min_h <= hrs <= punch_max_h:
                        approved_ts = ts
                        approved_hours = hrs
                        break
                if not approved_ts:
                    continue

                break_mins = break_mins_by_rec.get(rec_id, 0.0)
                new_clock_out = att.clock_in + timedelta(hours=approved_hours) + timedelta(minutes=break_mins)
                orig_snap = {
                    "clock_out": None,
                    "hours_total": float(att.hours_total) if att.hours_total is not None else None,
                    "record_version": att.record_version,
                    "flag_id": flag.flag_id,
                }
                corr_id = generate_uuid()
                corr = Correction(
                    correction_id=corr_id,
                    flag_id=flag.flag_id,
                    employee_id=emp_id,
                    entity_name="attendance",
                    entity_id=att.id,
                    original_record_version=att.record_version,
                    original_data=orig_snap,
                    proposed_data={"clock_out": new_clock_out.isoformat(), "hours_total": round(approved_hours, 2)},
                    employee_reason=f"System auto-resolved: matched approved timesheet {approved_ts.source_record_id or approved_ts.id} ({approved_hours}h + {int(break_mins)}m break).",
                    status="approved",
                    requested_at=_utcnow(),
                )
                db.add(corr)

                att.clock_out = new_clock_out
                att.hours_total = round(approved_hours, 2)
                att.record_version = (att.record_version or 1) + 1

                changes = {
                    "clock_out": new_clock_out.isoformat(),
                    "hours_total": round(approved_hours, 2),
                    "break_minutes_added": break_mins,
                    "matched_timesheet_record_id": approved_ts.source_record_id or approved_ts.id,
                }
                ar = AutoResolution(
                    resolution_id=generate_uuid(),
                    close_run_id=run.close_run_id,
                    organization_id=run.organization_id,
                    period=period,
                    employee_id=emp_id,
                    rule_id="MISSING_PUNCH",
                    record_id=rec_id,
                    entity_name="attendance",
                    entity_id=att.id,
                    action_type="SET_CLOCK_OUT_FROM_TIMESHEET",
                    idempotency_key=f"{period}:MISSING_PUNCH:{rec_id}",
                    status="applied",
                    original_snapshot=orig_snap,
                    applied_changes=changes,
                    evidence={**ev, **changes},
                    correction_id=corr_id,
                )
                db.add(ar)
                flag.resolution_status = "auto_resolved"
                _append_idempotent_ledger_event(
                    db,
                    run.organization_id,
                    "AUTO_RESOLVE_APPLIED",
                    "auto_resolutions",
                    ar.idempotency_key,
                    {
                        "close_run_id": run.close_run_id,
                        "resolution_id": ar.resolution_id,
                        "employee_id": emp_id,
                        "rule_id": "MISSING_PUNCH",
                        "record_id": rec_id,
                        "applied_changes": changes,
                    },
                )
                touched_keys.add((emp_id, "MISSING_PUNCH", rec_id))
                affected_emp_ids.add(emp_id)
                newly_resolved += 1
                by_rule_counts["MISSING_PUNCH"] += 1

            # 2) HOURS_MISMATCH playbook
            elif flag.rule_id == "HOURS_MISMATCH":
                ts = ts_by_rec.get(rec_id)
                if not ts:
                    continue
                st = (ts.status or ts.approval_state or "").strip().lower()
                if st != "approved":
                    continue
                delta_mins = float(ev.get("delta_minutes") or (float(ev.get("diff") or 999.0) * 60.0))
                if delta_mins > max_mismatch_mins:
                    continue

                orig_snap = {
                    "record_version": ts.record_version,
                    "status": ts.status,
                    "delta_minutes": delta_mins,
                    "flag_id": flag.flag_id,
                }
                changes = {
                    "accepted_variance_minutes": delta_mins,
                    "threshold_max_minutes": max_mismatch_mins,
                    "timesheet_status": ts.status or ts.approval_state,
                }
                ar = AutoResolution(
                    resolution_id=generate_uuid(),
                    close_run_id=run.close_run_id,
                    organization_id=run.organization_id,
                    period=period,
                    employee_id=emp_id,
                    rule_id="HOURS_MISMATCH",
                    record_id=rec_id,
                    entity_name="timesheet",
                    entity_id=ts.id,
                    action_type="ACCEPT_MINOR_VARIANCE",
                    idempotency_key=f"{period}:HOURS_MISMATCH:{rec_id}",
                    status="applied",
                    original_snapshot=orig_snap,
                    applied_changes=changes,
                    evidence={**ev, **changes},
                )
                db.add(ar)
                flag.resolution_status = "auto_resolved"
                _append_idempotent_ledger_event(
                    db,
                    run.organization_id,
                    "AUTO_RESOLVE_APPLIED",
                    "auto_resolutions",
                    ar.idempotency_key,
                    {
                        "close_run_id": run.close_run_id,
                        "resolution_id": ar.resolution_id,
                        "employee_id": emp_id,
                        "rule_id": "HOURS_MISMATCH",
                        "record_id": rec_id,
                        "applied_changes": changes,
                    },
                )
                touched_keys.add((emp_id, "HOURS_MISMATCH", rec_id))
                affected_emp_ids.add(emp_id)
                newly_resolved += 1
                by_rule_counts["HOURS_MISMATCH"] += 1

            # 3) DUPLICATE_CLAIM playbook (withdraw only the later duplicate; keep the first)
            elif flag.rule_id == "DUPLICATE_CLAIM":
                claim = claims_by_rec.get(rec_id)
                if not claim:
                    continue
                curr_state = (claim.approval_state or "pending").strip().lower()
                if curr_state in ("withdrawn", "cancelled", "rejected"):
                    continue

                # Confirm an earlier matching claim exists and is NOT withdrawn
                emp_claims = claims_by_emp.get(emp_id, [])
                c_date = str(claim.claim_date)
                c_cat = (claim.category or "").strip().lower()
                c_amt = round(float(claim.amount or 0.0), 2)
                c_ref = (claim.receipt_reference or "").strip()

                earlier_matches = [
                    other
                    for other in emp_claims
                    if other.id != claim.id
                    and (other.approval_state or "pending").strip().lower() not in ("withdrawn", "cancelled", "rejected")
                    and (
                        (c_ref and (other.receipt_reference or "").strip() == c_ref)
                        or (
                            str(other.claim_date) == c_date
                            and (other.category or "").strip().lower() == c_cat
                            and round(float(other.amount or 0.0), 2) == c_amt
                        )
                    )
                ]
                if not earlier_matches:
                    continue
                earliest = earlier_matches[0]
                if (_as_utc(claim.imported_at) or _utcnow(), claim.source_record_id or "", claim.id) <= (
                    _as_utc(earliest.imported_at) or _utcnow(),
                    earliest.source_record_id or "",
                    earliest.id,
                ):
                    # Safety guard: never withdraw the earliest original claim
                    continue

                orig_snap = {
                    "approval_state": claim.approval_state,
                    "record_version": claim.record_version,
                    "flag_id": flag.flag_id,
                    "kept_original_record_id": earliest.source_record_id or earliest.id,
                }
                claim.approval_state = "withdrawn"
                claim.record_version = (claim.record_version or 1) + 1

                changes = {
                    "withdrawn_record_id": rec_id,
                    "new_approval_state": "withdrawn",
                    "kept_original_record_id": earliest.source_record_id or earliest.id,
                    "amount": c_amt,
                }
                ar = AutoResolution(
                    resolution_id=generate_uuid(),
                    close_run_id=run.close_run_id,
                    organization_id=run.organization_id,
                    period=period,
                    employee_id=emp_id,
                    rule_id="DUPLICATE_CLAIM",
                    record_id=rec_id,
                    entity_name="expense_claim",
                    entity_id=claim.id,
                    action_type="WITHDRAW_DUPLICATE_CLAIM",
                    idempotency_key=f"{period}:DUPLICATE_CLAIM:{rec_id}",
                    status="applied",
                    original_snapshot=orig_snap,
                    applied_changes=changes,
                    evidence={**ev, **changes},
                )
                db.add(ar)
                flag.resolution_status = "auto_resolved"
                _append_idempotent_ledger_event(
                    db,
                    run.organization_id,
                    "AUTO_RESOLVE_APPLIED",
                    "auto_resolutions",
                    ar.idempotency_key,
                    {
                        "close_run_id": run.close_run_id,
                        "resolution_id": ar.resolution_id,
                        "employee_id": emp_id,
                        "rule_id": "DUPLICATE_CLAIM",
                        "record_id": rec_id,
                        "applied_changes": changes,
                    },
                )
                touched_keys.add((emp_id, "DUPLICATE_CLAIM", rec_id))
                affected_emp_ids.add(emp_id)
                newly_resolved += 1
                by_rule_counts["DUPLICATE_CLAIM"] += 1

        db.flush()
        if affected_emp_ids:
            engine = AuditEngine()
            for emp_id in affected_emp_ids:
                engine.run_audit(
                    db=db,
                    employee_id=emp_id,
                    period=period,
                    trigger_source=f"close_run_post_resolve:{run.close_run_id}",
                    commit=False,
                )
            db.flush()

        # Also resolve any open chase notifications whose flags just became auto_resolved
        now = _utcnow()
        for ar_emp_id, ar_rule_id, ar_rec_id in touched_keys:
            fp = f"{period}:{ar_rule_id}:{ar_rec_id}"
            ch = db.query(ChaseNotification).filter(ChaseNotification.fingerprint == fp).first()
            if ch and ch.status in ("sent", "escalated"):
                ch.status = "resolved"
                ch.resolved_at = now

        _invalidate_caches()
        return {
            "newly_auto_resolved": newly_resolved,
            "total_auto_resolved": already_applied_count + newly_resolved,
            "by_rule": dict(by_rule_counts),
        }

    @staticmethod
    def _step_chase(db: Session, run: CloseRun, ctx: Dict[str, Any]) -> Dict[str, Any]:
        period = run.period
        cfg = run.config or DEFAULT_CLOSE_CONFIG
        demo_timers = bool(cfg.get("demo_timers", False))
        emp_delta = timedelta(minutes=1) if demo_timers else timedelta(hours=float(cfg.get("employee_sla_hours", 24.0)))
        mgr_delta = timedelta(minutes=1) if demo_timers else timedelta(hours=float(cfg.get("manager_sla_hours", 24.0)))

        employees = db.query(Employee).all()
        emp_by_id = {e.employee_id: e for e in employees}
        emp_by_name = {e.full_name.strip().lower(): e for e in employees if e.full_name}
        hr_admin_id = _pick_hr_admin_id(employees)
        salaries = _load_hourly_rates(db)

        runs = db.query(AuditRun).filter(AuditRun.period == period).all()
        run_emp_map = {r.audit_run_id: r.employee_id for r in runs}
        run_ids = list(run_emp_map.keys())
        open_flags = (
            db.query(AuditFlag)
            .filter(
                AuditFlag.audit_run_id.in_(run_ids),
                AuditFlag.outcome == "fail",
                AuditFlag.severity == "blocking",
                AuditFlag.resolution_status == "unresolved",
            )
            .all()
            if run_ids
            else []
        )

        # Mark resolved chases if flag is no longer unresolved
        active_fps = set()
        now = _utcnow()
        newly_chased = 0
        reused_chases = 0

        existing_chases = {
            c.fingerprint: c
            for c in db.query(ChaseNotification).filter(ChaseNotification.period == period).all()
        }

        for flag in open_flags:
            emp_id = run_emp_map.get(flag.audit_run_id)
            if not emp_id:
                continue
            rec_id = str(flag.record_id or flag.flag_id)
            fp = f"{period}:{flag.rule_id}:{rec_id}"
            active_fps.add(fp)

            if fp in existing_chases:
                ch = existing_chases[fp]
                if ch.status == "resolved":
                    ch.status = "sent"
                    ch.resolved_at = None
                reused_chases += 1
                continue

            emp = emp_by_id.get(emp_id)
            mgr = _resolve_manager_for_employee(emp, emp_by_id, emp_by_name)
            ev = dict(flag.evidence or {})
            hourly_rate = salaries.get(emp_id, 50.0)
            money_risk = _compute_money_at_risk(flag.rule_id, ev, hourly_rate=hourly_rate)

            if flag.rule_id in POLICY_EXCEPTION_RULES:
                level = "hr"
                recp_role = "hr_admin"
                recp_id = hr_admin_id
                due_at = now
                title = f"HR Decision Required: {flag.rule_id} ({emp_id})"
                body = f"Policy exception {flag.rule_id} detected for {emp_id} (record {rec_id}) in {period}."
            elif flag.rule_id == "PENDING_APPROVAL":
                if mgr:
                    level = "manager"
                    recp_role = "manager"
                    recp_id = mgr.employee_id
                    due_at = now + mgr_delta
                    title = f"Approval SLA Reminder: {rec_id}"
                    body = f"Pending approval {rec_id} for {emp_id} requires manager sign-off in {period}."
                else:
                    level = "hr"
                    recp_role = "hr_admin"
                    recp_id = hr_admin_id
                    due_at = now
                    title = f"HR Escalated Approval: {rec_id}"
                    body = f"Pending approval {rec_id} for {emp_id} has no assigned manager in {period}."
            else:
                level = "employee"
                recp_role = "employee"
                recp_id = emp_id
                due_at = now + emp_delta
                title = f"Action Required: {flag.rule_id} ({rec_id})"
                body = f"Your {period} self-audit flagged {flag.rule_id} on record {rec_id}. Sign in to the HR portal to review."

            ch = ChaseNotification(
                notification_id=generate_uuid(),
                close_run_id=run.close_run_id,
                organization_id=run.organization_id,
                period=period,
                recipient_id=recp_id,
                recipient_role=recp_role,
                employee_id=emp_id,
                rule_id=flag.rule_id,
                record_id=rec_id,
                fingerprint=fp,
                escalation_level=level,
                status="sent",
                title=title,
                message_body=body,
                due_at=due_at,
                money_at_risk=money_risk,
                evidence=ev,
                created_at=now,
            )
            db.add(ch)
            existing_chases[fp] = ch
            _append_idempotent_ledger_event(
                db,
                run.organization_id,
                "DISPATCH_NOTIFICATION",
                "notifications",
                fp,
                {
                    "close_run_id": run.close_run_id,
                    "recipient_id": recp_id,
                    "recipient_role": recp_role,
                    "escalation_level": level,
                    "message_body": body,
                },
            )
            newly_chased += 1

        # Resolve stale chases whose blockers are gone
        for fp, ch in existing_chases.items():
            if fp not in active_fps and ch.status in ("sent", "escalated"):
                ch.status = "resolved"
                ch.resolved_at = now

        db.flush()
        total_open_chased = sum(1 for c in existing_chases.values() if c.status in ("sent", "escalated"))
        return {
            "newly_chased": newly_chased,
            "reused_existing": reused_chases,
            "total_open_chased": total_open_chased,
        }

    @staticmethod
    def _step_escalate(
        db: Session,
        run: CloseRun,
        now_override: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        period = run.period
        cfg = run.config or DEFAULT_CLOSE_CONFIG
        demo_timers = bool(cfg.get("demo_timers", False))
        mgr_delta = timedelta(minutes=1) if demo_timers else timedelta(hours=float(cfg.get("manager_sla_hours", 24.0)))
        now = now_override or _utcnow()

        employees = db.query(Employee).all()
        emp_by_id = {e.employee_id: e for e in employees}
        emp_by_name = {e.full_name.strip().lower(): e for e in employees if e.full_name}
        hr_admin_id = _pick_hr_admin_id(employees)

        open_chases = (
            db.query(ChaseNotification)
            .filter(
                ChaseNotification.period == period,
                ChaseNotification.status.in_(["sent", "escalated"]),
                ChaseNotification.escalation_level.in_(["employee", "manager"]),
            )
            .all()
        )

        escalated_to_manager = 0
        escalated_to_hr = 0

        for ch in open_chases:
            due = _as_utc(ch.due_at)
            if not due or due > now:
                continue

            if ch.escalation_level == "employee":
                emp = emp_by_id.get(ch.employee_id)
                mgr = _resolve_manager_for_employee(emp, emp_by_id, emp_by_name)
                if mgr:
                    ch.escalation_level = "manager"
                    ch.recipient_role = "manager"
                    ch.recipient_id = mgr.employee_id
                    ch.due_at = now + mgr_delta
                    ch.status = "escalated"
                    ch.escalated_at = now
                    ch.title = f"Manager Escalation: {ch.rule_id} ({ch.employee_id})"
                    ch.message_body = f"Employee {ch.employee_id} passed SLA for {ch.rule_id} ({ch.record_id}). Manager follow-up required."
                    escalated_to_manager += 1
                    _append_idempotent_ledger_event(
                        db,
                        run.organization_id,
                        "SLA_ESCALATION_MANAGER",
                        "chase_notifications",
                        f"{ch.fingerprint}:manager",
                        {"close_run_id": run.close_run_id, "employee_id": ch.employee_id, "recipient_id": mgr.employee_id},
                    )
                else:
                    ch.escalation_level = "hr"
                    ch.recipient_role = "hr_admin"
                    ch.recipient_id = hr_admin_id
                    ch.status = "escalated"
                    ch.escalated_at = now
                    ch.title = f"HR Escalation: {ch.rule_id} ({ch.employee_id})"
                    ch.message_body = f"Escalated to HR Decisions queue: {ch.rule_id} ({ch.record_id}) for {ch.employee_id}."
                    escalated_to_hr += 1
                    _append_idempotent_ledger_event(
                        db,
                        run.organization_id,
                        "SLA_ESCALATION_HR",
                        "chase_notifications",
                        f"{ch.fingerprint}:hr",
                        {"close_run_id": run.close_run_id, "employee_id": ch.employee_id, "recipient_id": hr_admin_id},
                    )
            elif ch.escalation_level == "manager":
                ch.escalation_level = "hr"
                ch.recipient_role = "hr_admin"
                ch.recipient_id = hr_admin_id
                ch.status = "escalated"
                ch.escalated_at = now
                ch.title = f"HR Escalation: {ch.rule_id} ({ch.employee_id})"
                ch.message_body = f"Manager SLA passed for {ch.rule_id} ({ch.record_id}, {ch.employee_id}). Moved to HR Decisions queue."
                escalated_to_hr += 1
                _append_idempotent_ledger_event(
                    db,
                    run.organization_id,
                    "SLA_ESCALATION_HR",
                    "chase_notifications",
                    f"{ch.fingerprint}:hr",
                    {"close_run_id": run.close_run_id, "employee_id": ch.employee_id, "recipient_id": hr_admin_id},
                )

        db.flush()
        total_hr_escalated = (
            db.query(ChaseNotification)
            .filter(
                ChaseNotification.period == period,
                ChaseNotification.status.in_(["sent", "escalated"]),
                ChaseNotification.escalation_level == "hr",
            )
            .count()
        )
        return {
            "newly_escalated_to_manager": escalated_to_manager,
            "newly_escalated_to_hr": escalated_to_hr,
            "total_in_hr_queue": total_hr_escalated,
        }

    @staticmethod
    def advance_escalation_for_period(
        db: Session,
        period: str,
        organization_id: str,
        now_override: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Advances any due SLA timers; stays strictly read-only when zero timers are overdue."""
        now = now_override or _utcnow()
        has_due = (
            db.query(ChaseNotification.notification_id)
            .filter(
                ChaseNotification.period == period,
                ChaseNotification.status.in_(["sent", "escalated"]),
                ChaseNotification.escalation_level.in_(["employee", "manager"]),
                ChaseNotification.due_at <= now,
            )
            .first()
        )
        if not has_due:
            return {"newly_escalated_to_manager": 0, "newly_escalated_to_hr": 0, "total_in_hr_queue": 0}

        latest_run = (
            db.query(CloseRun)
            .filter(CloseRun.organization_id == organization_id, CloseRun.period == period)
            .order_by(desc(CloseRun.created_at))
            .first()
        )
        if not latest_run:
            return {"newly_escalated_to_manager": 0, "newly_escalated_to_hr": 0, "total_in_hr_queue": 0}
        res = CloseRunService._step_escalate(db, latest_run, now_override=now)
        if res["newly_escalated_to_manager"] or res["newly_escalated_to_hr"]:
            latest_run.summary = CloseRunService._build_run_summary(db, latest_run, dict(latest_run.summary or {}))
            db.commit()
        return res

    @staticmethod
    def _step_pre_payroll_gate(db: Session, run: CloseRun, ctx: Dict[str, Any]) -> Dict[str, Any]:
        period = run.period
        active_emps = db.query(Employee).filter(Employee.is_active == True).order_by(Employee.employee_id.asc()).all()
        runs_by_emp = {
            r.employee_id: r
            for r in db.query(AuditRun).filter(AuditRun.period == period).all()
        }
        run_ids = [r.audit_run_id for r in runs_by_emp.values()]
        unresolved_flags_by_run: Dict[str, List[AuditFlag]] = defaultdict(list)
        if run_ids:
            for fl in (
                db.query(AuditFlag)
                .filter(
                    AuditFlag.audit_run_id.in_(run_ids),
                    AuditFlag.outcome == "fail",
                    AuditFlag.severity == "blocking",
                    AuditFlag.resolution_status == "unresolved",
                )
                .all()
            ):
                unresolved_flags_by_run[fl.audit_run_id].append(fl)

        pending_corr_by_emp: Dict[str, int] = defaultdict(int)
        for c in db.query(Correction).filter(Correction.status == "pending_review").all():
            pending_corr_by_emp[c.employee_id] += 1

        # Include any HR rejected decision for this period as explicit hold
        rejected_by_emp: Dict[str, List[CloseDecision]] = defaultdict(list)
        for dec in db.query(CloseDecision).filter(CloseDecision.period == period, CloseDecision.decision == "rejected").all():
            rejected_by_emp[dec.employee_id].append(dec)

        salaries = _load_hourly_rates(db)

        # Lookup department cleanly via MasterHRRecord employee_profile if present
        dept_map: Dict[str, str] = {}
        for mr in db.query(MasterHRRecord.employee_id, MasterHRRecord.department).filter(MasterHRRecord.record_type == "employee_profile").all():
            if mr[0] and mr[1]:
                dept_map[mr[0]] = mr[1]

        ready_employees: List[Dict[str, Any]] = []
        held_employees: List[Dict[str, Any]] = []

        for emp in active_emps:
            eid = emp.employee_id
            arun = runs_by_emp.get(eid)
            flags = unresolved_flags_by_run.get(arun.audit_run_id, []) if arun else []
            pend_corr = pending_corr_by_emp.get(eid, 0)
            rej_decs = rejected_by_emp.get(eid, [])
            data_incomplete = bool(arun and arun.data_health != "complete")

            is_blocked = bool(flags or pend_corr > 0 or rej_decs or data_incomplete)
            if not is_blocked:
                ready_employees.append({
                    "employee_id": eid,
                    "full_name": emp.full_name,
                    "department": dept_map.get(eid, "Operations"),
                    "status": "ready",
                })
            else:
                reasons: List[str] = []
                rules_list: List[str] = []
                risk = 0.0
                hr_rate = salaries.get(eid, 50.0)
                for fl in flags:
                    rules_list.append(fl.rule_id)
                    reasons.append(f"{fl.rule_id} ({fl.record_id or 'period'})")
                    risk += _compute_money_at_risk(fl.rule_id, dict(fl.evidence or {}), hourly_rate=hr_rate)
                if pend_corr > 0:
                    rules_list.append("PENDING_CORRECTION")
                    reasons.append(f"{pend_corr} correction(s) pending manager review")
                for rd in rej_decs:
                    rules_list.append(f"HR_REJECTED_{rd.rule_id}")
                    reasons.append(f"HR rejected {rd.rule_id} ({rd.record_id}): {rd.reason}")
                if data_incomplete:
                    rules_list.append("DATA_HEALTH")
                    reasons.append("Source feed incomplete")

                held_employees.append({
                    "employee_id": eid,
                    "full_name": emp.full_name,
                    "department": dept_map.get(eid, "Operations"),
                    "status": "held",
                    "blockers_count": len(flags) + pend_corr + len(rej_decs),
                    "blocking_rules": sorted(set(rules_list)),
                    "reasons": reasons[:6],
                    "money_at_risk": round(risk, 2),
                })

        summary = CloseRunService._build_run_summary(db, run, ctx)
        summary["ready_employees_count"] = len(ready_employees)
        summary["held_employees_count"] = len(held_employees)

        pack_payload = {
            "close_run_id": run.close_run_id,
            "period": period,
            "generated_at": _utcnow().isoformat(),
            "total_employees": len(active_emps),
            "ready_count": len(ready_employees),
            "held_count": len(held_employees),
            "summary": summary,
            "ready_employees": ready_employees,
            "held_items": held_employees,
        }
        uris = ClosePackGenerator.build_and_write_dual_pack(
            pack_payload=pack_payload,
            output_dir=str(EXPORT_DIR),
            filename_base=f"close_pack_{period}_{run.close_run_id[:8]}",
        )

        # Upsert PayrollGatePack for this close run
        pack = db.query(PayrollGatePack).filter(PayrollGatePack.close_run_id == run.close_run_id).first()
        if not pack:
            pack = PayrollGatePack(
                pack_id=generate_uuid(),
                close_run_id=run.close_run_id,
                organization_id=run.organization_id,
                period=period,
            )
            db.add(pack)
        pack.ready_count = len(ready_employees)
        pack.held_count = len(held_employees)
        pack.total_employees = len(active_emps)
        pack.ready_employees = ready_employees
        pack.held_employees = held_employees
        pack.pack_json_uri = uris["pack_json_uri"]
        pack.pack_pdf_uri = uris["pack_pdf_uri"]
        pack.pack_sha256 = uris["pack_sha256"]
        db.flush()

        ctx["pack_id"] = pack.pack_id
        ctx["ready_employees_count"] = len(ready_employees)
        ctx["held_employees_count"] = len(held_employees)
        ctx["total_employees"] = len(active_emps)

        return {
            "total_employees": len(active_emps),
            "ready_count": len(ready_employees),
            "held_count": len(held_employees),
            "pack_id": pack.pack_id,
            "pack_sha256": uris["pack_sha256"],
        }

    @staticmethod
    def _step_report(db: Session, run: CloseRun, ctx: Dict[str, Any]) -> Dict[str, Any]:
        impact = CloseRunService.compute_impact_metrics(
            db=db,
            period=run.period,
            organization_id=run.organization_id,
            assumed_minutes=float((run.config or {}).get("assumed_minutes_per_exception", 4.0)),
        )
        ctx.update(impact)
        return {
            "exceptions_found": impact["exceptions_found"],
            "auto_resolved_count": impact["auto_resolved_count"],
            "auto_resolved_pct": impact["auto_resolved_pct"],
            "chased_count": impact["chased_count"],
            "escalated_count": impact["escalated_count"],
            "left_for_humans": impact["left_for_humans"],
            "estimated_minutes_saved": impact["estimated_minutes_saved"],
            "ground_truth_available": impact["ground_truth_available"],
        }

    @staticmethod
    def _build_run_summary(db: Session, run: CloseRun, ctx: Dict[str, Any]) -> Dict[str, Any]:
        period = run.period
        cfg = run.config or DEFAULT_CLOSE_CONFIG
        assumed_mins = float(cfg.get("assumed_minutes_per_exception", 4.0))

        run_ids = [r[0] for r in db.query(AuditRun.audit_run_id).filter(AuditRun.period == period).all()]
        fail_flags_cnt = (
            db.query(AuditFlag)
            .filter(AuditFlag.audit_run_id.in_(run_ids), AuditFlag.outcome == "fail")
            .count()
            if run_ids
            else 0
        )
        applied_res = db.query(AutoResolution).filter(AutoResolution.period == period, AutoResolution.status == "applied").all()
        mutated_auto = sum(1 for a in applied_res if a.rule_id in ("MISSING_PUNCH", "DUPLICATE_CLAIM"))
        exceptions_found = max(int(ctx.get("exceptions_found") or 0), fail_flags_cnt + mutated_auto)
        auto_cnt = len(applied_res)
        auto_pct = round((auto_cnt / exceptions_found) * 100.0, 1) if exceptions_found > 0 else 0.0

        chases = db.query(ChaseNotification).filter(ChaseNotification.period == period).all()
        chased_cnt = len(chases)
        escalated_cnt = sum(1 for c in chases if c.status == "escalated" or c.escalated_at is not None)
        decisions_cnt = len(CloseRunService.get_decisions_needed_queue(db, period))

        duration_s = 0.0
        if run.started_at:
            end_ts = _as_utc(run.completed_at) or _utcnow()
            duration_s = round((end_ts - _as_utc(run.started_at)).total_seconds(), 2)

        return {
            "exceptions_found": exceptions_found,
            "auto_resolved_count": auto_cnt,
            "auto_resolved_pct": auto_pct,
            "chased_count": chased_cnt,
            "escalated_count": escalated_cnt,
            "decisions_needed_count": decisions_cnt,
            "left_for_humans": decisions_cnt,
            "ready_employees_count": int(ctx.get("ready_employees_count", 0)),
            "held_employees_count": int(ctx.get("held_employees_count", 0)),
            "total_employees": int(ctx.get("total_employees", 0)),
            "run_duration_seconds": duration_s,
            "estimated_minutes_saved": round(auto_cnt * assumed_mins, 1),
            "assumed_minutes_per_exception": assumed_mins,
            "pack_id": ctx.get("pack_id"),
        }

    @staticmethod
    def undo_auto_resolution(
        db: Session,
        resolution_id: str,
        actor_id: str,
        reason: str = "HR manual undo",
    ) -> Dict[str, Any]:
        ar = db.query(AutoResolution).filter(AutoResolution.resolution_id == resolution_id).first()
        if not ar:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auto-resolution record not found.")
        if ar.status == "undone":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This auto-resolution was already undone.")

        snap = dict(ar.original_snapshot or {})

        if ar.entity_name == "attendance":
            att = db.query(Attendance).filter(Attendance.id == ar.entity_id).first()
            if att:
                att.clock_out = None if snap.get("clock_out") is None else att.clock_out
                att.hours_total = snap.get("hours_total")
                att.record_version = snap.get("record_version", (att.record_version or 1) + 1)
            if ar.correction_id:
                corr = db.query(Correction).filter(Correction.correction_id == ar.correction_id).first()
                if corr:
                    db.delete(corr)

        elif ar.entity_name == "expense_claim":
            cl = db.query(ExpenseClaim).filter(ExpenseClaim.id == ar.entity_id).first()
            if cl:
                cl.approval_state = snap.get("approval_state", "pending")
                cl.record_version = snap.get("record_version", (cl.record_version or 1) + 1)

        elif ar.entity_name == "timesheet":
            ts = db.query(Timesheet).filter(Timesheet.id == ar.entity_id).first()
            if ts and "record_version" in snap:
                ts.record_version = snap["record_version"]

        ar.status = "undone"
        ar.undone_by = actor_id
        ar.undone_at = _utcnow()
        ar.undo_reason = reason

        db.add(
            AuditEvent(
                organization_id=ar.organization_id,
                actor_id=actor_id,
                actor_role="hr_admin",
                action_type="AUTO_RESOLVE_UNDONE",
                target_entity="auto_resolutions",
                target_id=ar.resolution_id,
                payload_diff={
                    "rule_id": ar.rule_id,
                    "record_id": ar.record_id,
                    "employee_id": ar.employee_id,
                    "restored_snapshot": snap,
                    "reason": reason,
                },
                occurred_at=_utcnow(),
            )
        )
        db.flush()

        # Re-audit the affected employee so flags & blockers restore cleanly
        AuditEngine().run_audit(
            db=db,
            employee_id=ar.employee_id,
            period=ar.period,
            trigger_source="auto_resolve_undo",
            commit=False,
        )
        db.commit()
        _invalidate_caches()

        return {
            "resolution_id": ar.resolution_id,
            "status": ar.status,
            "employee_id": ar.employee_id,
            "rule_id": ar.rule_id,
            "record_id": ar.record_id,
            "undone_by": actor_id,
        }

    @staticmethod
    def get_decisions_needed_queue(db: Session, period: str) -> List[Dict[str, Any]]:
        """
        Returns items that are NOT auto-resolved AND either:
        - escalated to HR after passing SLA, OR
        - policy-exception types (LEAVE_CONFLICT).
        Ranked by (-money_at_risk, age/created_at asc).
        """
        employees = {e.employee_id: e for e in db.query(Employee).all()}
        salaries = _load_hourly_rates(db)

        # Existing explicit HR decisions in this period
        decided_keys = {
            (d.employee_id, d.rule_id, d.record_id): d
            for d in db.query(CloseDecision).filter(CloseDecision.period == period).all()
        }

        runs = db.query(AuditRun).filter(AuditRun.period == period).all()
        run_emp_map = {r.audit_run_id: r.employee_id for r in runs}
        run_ids = list(run_emp_map.keys())
        unresolved_flags = (
            db.query(AuditFlag)
            .filter(
                AuditFlag.audit_run_id.in_(run_ids),
                AuditFlag.outcome == "fail",
                AuditFlag.severity == "blocking",
                AuditFlag.resolution_status == "unresolved",
            )
            .all()
            if run_ids
            else []
        )
        chases_by_fp = {
            c.fingerprint: c
            for c in db.query(ChaseNotification).filter(ChaseNotification.period == period).all()
        }

        items: List[Dict[str, Any]] = []
        seen = set()

        for flag in unresolved_flags:
            emp_id = run_emp_map.get(flag.audit_run_id)
            if not emp_id:
                continue
            rec_id = str(flag.record_id or flag.flag_id)
            if (emp_id, flag.rule_id, rec_id) in seen:
                continue
            if (emp_id, flag.rule_id, rec_id) in decided_keys:
                continue

            fp = f"{period}:{flag.rule_id}:{rec_id}"
            chase = chases_by_fp.get(fp)
            is_policy_exc = flag.rule_id in POLICY_EXCEPTION_RULES
            is_hr_escalated = bool(chase and chase.escalation_level == "hr" and chase.status in ("sent", "escalated"))

            if not (is_policy_exc or is_hr_escalated):
                continue

            seen.add((emp_id, flag.rule_id, rec_id))
            emp = employees.get(emp_id)
            ev = dict(flag.evidence or {})
            money_risk = chase.money_at_risk if chase else _compute_money_at_risk(flag.rule_id, ev, salaries.get(emp_id, 50.0))

            recommended = flag.suggested_action or "Review evidence and decide whether to approve exception or hold payroll."
            if flag.rule_id == "LEAVE_CONFLICT":
                recommended = "Verify whether employee worked on approved leave date; approve leave adjustment or reject & hold."
            elif flag.rule_id == "OVER_LIMIT_CLAIM":
                recommended = "Verify business justification; approve policy exception or reject excess claim."
            elif flag.rule_id == "MISSING_RECEIPT":
                recommended = "Request itemized receipt or reject reimbursement before payroll export."
            elif flag.rule_id == "PENDING_APPROVAL":
                recommended = "Approver passed SLA; HR override-approve or reject item."

            created_ts = _as_utc(chase.created_at if chase else flag.created_at) or _utcnow()
            items.append({
                "item_key": fp,
                "flag_id": flag.flag_id,
                "employee_id": emp_id,
                "employee_name": emp.full_name if emp else emp_id,
                "rule_id": flag.rule_id,
                "record_id": rec_id,
                "reason_category": "policy_exception" if is_policy_exc else "sla_escalated",
                "money_at_risk": round(float(money_risk or 0.0), 2),
                "age_hours": round(max((_utcnow() - created_ts).total_seconds() / 3600.0, 0.0), 2),
                "created_at": created_ts.isoformat(),
                "escalated_at": chase.escalated_at.isoformat() if (chase and chase.escalated_at) else None,
                "recommended_action": recommended,
                "evidence": ev,
            })

        items.sort(key=lambda x: (-x["money_at_risk"], x["created_at"]))
        return items

    @staticmethod
    def decide_hr_queue_item(
        db: Session,
        period: str,
        employee_id: str,
        rule_id: str,
        record_id: str,
        decision: str,
        reason: str,
        actor_id: str,
        organization_id: str,
    ) -> Dict[str, Any]:
        if decision not in ("approved", "rejected"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Decision must be 'approved' or 'rejected'.")

        # Locate flag evidence if available
        runs = db.query(AuditRun).filter(AuditRun.employee_id == employee_id, AuditRun.period == period).all()
        run_ids = [r.audit_run_id for r in runs]
        flag = (
            db.query(AuditFlag)
            .filter(
                AuditFlag.audit_run_id.in_(run_ids),
                AuditFlag.rule_id == rule_id,
                AuditFlag.record_id == record_id,
            )
            .first()
            if run_ids
            else None
        )

        # Upsert CloseDecision cleanly
        dec = (
            db.query(CloseDecision)
            .filter(
                CloseDecision.period == period,
                CloseDecision.employee_id == employee_id,
                CloseDecision.rule_id == rule_id,
                CloseDecision.record_id == record_id,
            )
            .first()
        )
        if not dec:
            dec = CloseDecision(
                decision_id=generate_uuid(),
                organization_id=organization_id,
                period=period,
                employee_id=employee_id,
                rule_id=rule_id,
                record_id=record_id,
                decision=decision,
                decided_by=actor_id,
                reason=reason,
                evidence=dict(flag.evidence or {}) if flag else {},
            )
            db.add(dec)
        else:
            dec.decision = decision
            dec.decided_by = actor_id
            dec.reason = reason
            dec.decided_at = _utcnow()

        # Close out any open ChaseNotification for this item
        fp = f"{period}:{rule_id}:{record_id}"
        ch = db.query(ChaseNotification).filter(ChaseNotification.fingerprint == fp).first()
        if ch:
            ch.status = "resolved"
            ch.resolved_at = _utcnow()

        if flag and decision == "approved":
            flag.resolution_status = "waived"

        db.add(
            AuditEvent(
                organization_id=organization_id,
                actor_id=actor_id,
                actor_role="hr_admin",
                action_type=f"HR_CLOSE_DECISION_{decision.upper()}",
                target_entity="close_decisions",
                target_id=fp,
                payload_diff={
                    "employee_id": employee_id,
                    "rule_id": rule_id,
                    "record_id": record_id,
                    "decision": decision,
                    "reason": reason,
                },
                occurred_at=_utcnow(),
            )
        )
        db.flush()

        # Refresh employee readiness & blocking count
        AuditEngine().run_audit(
            db=db,
            employee_id=employee_id,
            period=period,
            trigger_source=f"hr_decision_{decision}",
            commit=False,
        )
        db.commit()
        _invalidate_caches()

        return {
            "decision_id": dec.decision_id,
            "period": period,
            "employee_id": employee_id,
            "rule_id": rule_id,
            "record_id": record_id,
            "decision": decision,
            "decided_by": actor_id,
        }

    @staticmethod
    def compute_impact_metrics(
        db: Session,
        period: str,
        organization_id: str,
        assumed_minutes: float = 4.0,
    ) -> Dict[str, Any]:
        runs = db.query(AuditRun).filter(AuditRun.period == period).all()
        run_ids = [r.audit_run_id for r in runs]
        fail_flags = (
            db.query(AuditFlag)
            .filter(AuditFlag.audit_run_id.in_(run_ids), AuditFlag.outcome == "fail")
            .all()
            if run_ids
            else []
        )
        run_emp_map = {r.audit_run_id: r.employee_id for r in runs}

        applied_res = (
            db.query(AutoResolution)
            .filter(AutoResolution.period == period, AutoResolution.status == "applied")
            .all()
        )
        mutated_auto = [a for a in applied_res if a.rule_id in ("MISSING_PUNCH", "DUPLICATE_CLAIM")]

        exceptions_found = len(fail_flags) + len(mutated_auto)
        auto_resolved_count = len(applied_res)
        auto_resolved_pct = round((auto_resolved_count / exceptions_found) * 100.0, 1) if exceptions_found > 0 else 0.0

        chases = db.query(ChaseNotification).filter(ChaseNotification.period == period).all()
        chased_count = len(chases)
        escalated_count = sum(1 for c in chases if c.status == "escalated" or c.escalated_at is not None)
        decisions_needed = len(CloseRunService.get_decisions_needed_queue(db, period))

        latest_close = (
            db.query(CloseRun)
            .filter(CloseRun.organization_id == organization_id, CloseRun.period == period)
            .order_by(desc(CloseRun.created_at))
            .first()
        )
        run_duration_seconds = 0.0
        if latest_close and latest_close.started_at:
            end_ts = _as_utc(latest_close.completed_at) or _utcnow()
            run_duration_seconds = round((end_ts - _as_utc(latest_close.started_at)).total_seconds(), 2)

        latest_pack = (
            db.query(PayrollGatePack)
            .filter(PayrollGatePack.period == period)
            .order_by(desc(PayrollGatePack.created_at))
            .first()
        )
        if latest_pack:
            ready_cnt = latest_pack.ready_count
            held_cnt = latest_pack.held_count
        else:
            ready_cnt = sum(1 for r in runs if r.blocking_count == 0 and r.data_health == "complete")
            held_cnt = max(len(runs) - ready_cnt, 0)

        # Ground-truth Precision & Recall per rule for October 2026 (if ground truth CSV exists)
        per_rule_accuracy: List[Dict[str, Any]] = []
        gt_available = (period == "2026-10" and GROUND_TRUTH_PATH.exists())
        if gt_available:
            gt_by_rule: Dict[str, set] = defaultdict(set)
            with open(GROUND_TRUTH_PATH, "r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    r_name = (row.get("rule") or "").strip()
                    rec_id = (row.get("record_id") or "").strip()
                    if r_name and rec_id:
                        gt_by_rule[r_name].add(rec_id)

            pred_by_rule: Dict[str, set] = defaultdict(set)
            for fl in fail_flags:
                if fl.record_id:
                    pred_by_rule[fl.rule_id].add(str(fl.record_id))
            for a in applied_res:
                if a.record_id:
                    pred_by_rule[a.rule_id].add(str(a.record_id))

            all_rules = sorted(set(gt_by_rule.keys()) | set(pred_by_rule.keys()))
            for r_name in all_rules:
                gt_set = gt_by_rule.get(r_name, set())
                pr_set = pred_by_rule.get(r_name, set())
                tp = len(gt_set & pr_set)
                fp = len(pr_set - gt_set)
                fn = len(gt_set - pr_set)
                precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
                recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else (1.0 if fp == 0 else 0.0)
                per_rule_accuracy.append({
                    "rule": r_name,
                    "ground_truth_count": len(gt_set),
                    "detected_count": len(pr_set),
                    "tp": tp,
                    "fp": fp,
                    "fn": fn,
                    "precision": precision,
                    "recall": recall,
                })

        return {
            "period": period,
            "exceptions_found": exceptions_found,
            "auto_resolved_count": auto_resolved_count,
            "auto_resolved_pct": auto_resolved_pct,
            "chased_count": chased_count,
            "escalated_count": escalated_count,
            "left_for_humans": decisions_needed,
            "decisions_needed_count": decisions_needed,
            "run_duration_seconds": run_duration_seconds,
            "ready_employees_count": ready_cnt,
            "held_employees_count": held_cnt,
            "assumed_minutes_per_exception": assumed_minutes,
            "estimated_minutes_saved": round(auto_resolved_count * assumed_minutes, 1),
            "assumption_label": f"ASSUMPTION: {assumed_minutes:g} minutes saved per auto-resolved exception (editable)",
            "ground_truth_available": gt_available,
            "per_rule_accuracy": per_rule_accuracy,
        }

    @staticmethod
    def compute_alerts(
        db: Session,
        period: str,
        organization_id: str,
        stale_hours: float = 24.0,
    ) -> Dict[str, Any]:
        now = _utcnow()
        alerts: List[Dict[str, Any]] = []

        # 1. Stale data check (no MasterUpload or SourceImport in N hours)
        latest_upload = db.query(MasterUpload).order_by(desc(MasterUpload.uploaded_at)).first()
        latest_source = db.query(SourceImport).order_by(desc(SourceImport.imported_at)).first()
        latest_dt = None
        for cand in (
            _as_utc(latest_upload.uploaded_at) if latest_upload else None,
            _as_utc(latest_source.imported_at) if latest_source else None,
        ):
            if cand and (latest_dt is None or cand > latest_dt):
                latest_dt = cand

        if latest_dt is None:
            alerts.append({
                "id": "stale_data",
                "type": "stale_data",
                "severity": "warning",
                "title": "No Source Import Recorded",
                "detail": "No CSV or source import exists yet in the database.",
            })
        else:
            hrs_ago = round((now - latest_dt).total_seconds() / 3600.0, 2)
            if hrs_ago > stale_hours:
                alerts.append({
                    "id": "stale_data",
                    "type": "stale_data",
                    "severity": "warning",
                    "title": f"Stale Import Data ({hrs_ago}h old)",
                    "detail": f"Latest data import was {hrs_ago} hours ago (threshold: {stale_hours}h).",
                })

        # 2. Rejected-row spike (> 5% of an upload)
        recent_uploads = db.query(MasterUpload).order_by(desc(MasterUpload.uploaded_at)).limit(5).all()
        for up in recent_uploads:
            if up.total_rows and up.total_rows > 0:
                rej_pct = (up.rejected_rows / up.total_rows) * 100.0
                if rej_pct > 5.0:
                    alerts.append({
                        "id": f"rejected_spike_{up.id}",
                        "type": "rejected_row_spike",
                        "severity": "high",
                        "title": f"Rejected-Row Spike on {up.filename} ({rej_pct:.1f}%)",
                        "detail": f"{up.rejected_rows} of {up.total_rows} rows rejected (> 5% threshold).",
                    })

        # 3. Stuck close run (step running > 10 minutes)
        stuck_steps = (
            db.query(CloseRunStep, CloseRun)
            .join(CloseRun, CloseRunStep.close_run_id == CloseRun.close_run_id)
            .filter(
                CloseRun.organization_id == organization_id,
                CloseRunStep.status == "running",
                CloseRunStep.started_at.isnot(None),
            )
            .all()
        )
        for st, cr in stuck_steps:
            st_start = _as_utc(st.started_at)
            if st_start and (now - st_start).total_seconds() > 600:
                mins_running = round((now - st_start).total_seconds() / 60.0, 1)
                alerts.append({
                    "id": f"stuck_step_{st.step_id}",
                    "type": "stuck_run",
                    "severity": "critical",
                    "title": f"Stuck Close Step: {st.step_name} ({mins_running}m)",
                    "detail": f"Close run {cr.close_run_id[:8]} step '{st.step_name}' has been running > 10 min.",
                })

        # 4. SLA breaches
        overdue_chases = (
            db.query(ChaseNotification)
            .filter(
                ChaseNotification.period == period,
                ChaseNotification.status.in_(["sent", "escalated"]),
                ChaseNotification.due_at < now,
            )
            .count()
        )
        hr_escalated = (
            db.query(ChaseNotification)
            .filter(
                ChaseNotification.period == period,
                ChaseNotification.status == "escalated",
                ChaseNotification.escalation_level == "hr",
            )
            .count()
        )
        if overdue_chases > 0 or hr_escalated > 0:
            alerts.append({
                "id": "sla_breaches",
                "type": "sla_breach",
                "severity": "high",
                "title": f"SLA Breaches & HR Escalations ({overdue_chases + hr_escalated})",
                "detail": f"{overdue_chases} overdue SLA timer(s), {hr_escalated} item(s) escalated to HR Decisions queue.",
            })

        # 5. Ledger verification check
        events = (
            db.query(AuditEvent)
            .filter(AuditEvent.organization_id == organization_id)
            .order_by(AuditEvent.occurred_at.asc(), AuditEvent.event_id.asc())
            .all()
        )
        ledger_ok = True
        ledger_msg = f"Verified {len(events)} immutable events"
        if not events:
            ledger_ok = False
            ledger_msg = "Ledger empty (no genesis block present)"
        else:
            prev_ts = None
            for evt in events:
                if not evt.event_id or not evt.action_type or not evt.actor_id:
                    ledger_ok = False
                    ledger_msg = f"Malformed ledger entry {evt.event_id}"
                    break
                cur_ts = _as_utc(evt.occurred_at)
                if prev_ts and cur_ts and cur_ts < prev_ts:
                    ledger_ok = False
                    ledger_msg = "Out-of-order ledger timestamp detected"
                    break
                prev_ts = cur_ts
        if not ledger_ok:
            alerts.append({
                "id": "ledger_integrity_fail",
                "type": "ledger_verification_failure",
                "severity": "critical",
                "title": "Ledger Integrity Verification Failed",
                "detail": ledger_msg,
            })

        # 6. Close forecast ("At the current resolution rate, X blockers will remain at cutoff")
        runs = db.query(AuditRun).filter(AuditRun.period == period).all()
        open_blockers = sum(int(r.blocking_count or 0) for r in runs)
        resolved_auto = db.query(AutoResolution).filter(AutoResolution.period == period, AutoResolution.status == "applied").count()
        resolved_hr = db.query(CloseDecision).filter(CloseDecision.period == period, CloseDecision.decision == "approved").count()
        resolved_chases = db.query(ChaseNotification).filter(ChaseNotification.period == period, ChaseNotification.status == "resolved").count()
        total_resolved = resolved_auto + resolved_hr + resolved_chases

        # Estimate remaining blockers at cutoff from empirical resolution rate & remaining cycles
        if open_blockers == 0:
            projected_remaining = 0
        elif total_resolved == 0:
            projected_remaining = open_blockers
        else:
            # Conservative remaining-cutoff projection assuming 1 remaining human/chase cycle at current resolution ratio
            resolution_ratio = min(0.85, total_resolved / max(total_resolved + open_blockers, 1))
            projected_remaining = max(0, round(open_blockers * (1.0 - resolution_ratio)))

        forecast_msg = f"At the current resolution rate, {projected_remaining} blockers will remain at cutoff."
        alerts.append({
            "id": "close_forecast",
            "type": "close_forecast",
            "severity": "warning" if projected_remaining > 0 else "info",
            "title": "Month-End Close Cutoff Forecast",
            "detail": forecast_msg,
            "open_blockers": open_blockers,
            "resolved_so_far": total_resolved,
            "projected_remaining": projected_remaining,
        })

        actionable_count = sum(1 for a in alerts if a["severity"] in ("warning", "high", "critical"))
        return {
            "period": period,
            "alert_count": actionable_count,
            "ledger_verified": ledger_ok,
            "ledger_summary": ledger_msg,
            "forecast_message": forecast_msg,
            "projected_remaining_blockers": projected_remaining,
            "open_blockers": open_blockers,
            "alerts": alerts,
        }
