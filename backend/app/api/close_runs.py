import os
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, or_, func
from sqlalchemy.orm import Session

from app.auth.security import ActorIdentity, get_current_actor
from app.database import get_db
from app.models.close_run import (
    AutoResolution,
    ChaseNotification,
    CloseRun,
    CloseRunStep,
    PayrollGatePack,
)
from app.models.hr import Employee
from app.services.close_run_service import CloseRunService

router = APIRouter(tags=["Close Run Engine"])


def _require_hr_or_service(actor: ActorIdentity) -> None:
    if actor.role not in ("hr_admin", "hr", "service"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only HR Administrators or authorized n8n service accounts can access Close Run controls.",
        )


def _serialize_step(step: CloseRunStep) -> Dict[str, Any]:
    return {
        "step_id": step.step_id,
        "step_order": step.step_order,
        "step_key": step.step_key,
        "step_name": step.step_name,
        "status": step.status,
        "attempts": step.attempts,
        "max_retries": step.max_retries,
        "counts": step.counts or {},
        "error_message": step.error_message,
        "started_at": step.started_at.isoformat() if step.started_at else None,
        "completed_at": step.completed_at.isoformat() if step.completed_at else None,
        "duration_ms": step.duration_ms,
    }


def _serialize_run(db: Session, run: CloseRun) -> Dict[str, Any]:
    steps = (
        db.query(CloseRunStep)
        .filter(CloseRunStep.close_run_id == run.close_run_id)
        .order_by(CloseRunStep.step_order.asc())
        .all()
    )
    return {
        "close_run_id": run.close_run_id,
        "organization_id": run.organization_id,
        "period": run.period,
        "status": run.status,
        "triggered_by": run.triggered_by,
        "current_step_index": run.current_step_index,
        "current_step_name": run.current_step_name,
        "config": run.config or {},
        "summary": run.summary or {},
        "error_message": run.error_message,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "steps": [_serialize_step(s) for s in steps],
    }


class StartCloseRunRequest(BaseModel):
    period: str = Field("2026-10", pattern=r"^\d{4}-\d{2}$")
    hours_mismatch_max_minutes: float = Field(60.0, ge=0.0, le=240.0)
    missing_punch_min_hours: float = Field(6.0, ge=1.0, le=12.0)
    missing_punch_max_hours: float = Field(9.5, ge=6.0, le=16.0)
    employee_sla_hours: float = Field(24.0, ge=0.1, le=720.0)
    manager_sla_hours: float = Field(24.0, ge=0.1, le=720.0)
    stale_import_hours: float = Field(24.0, ge=1.0, le=720.0)
    assumed_minutes_per_exception: float = Field(4.0, ge=0.5, le=120.0)
    demo_timers: bool = False
    run_sync: bool = False


class UndoAutoResolveRequest(BaseModel):
    reason: str = Field("HR manual undo", min_length=2, max_length=500)


class DecisionActionRequest(BaseModel):
    employee_id: str
    rule_id: str
    record_id: str
    decision: str = Field(..., pattern="^(approved|rejected)$")
    reason: str = Field(..., min_length=2, max_length=500)


@router.post("/api/close-runs", status_code=status.HTTP_201_CREATED)
def trigger_close_run(
    req: StartCloseRunRequest,
    background_tasks: BackgroundTasks,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    """Starts an autonomous month-end close run for a period (HR Admin or n8n service key only)."""
    _require_hr_or_service(actor)

    run = CloseRunService.start_close_run(
        db=db,
        period=req.period,
        actor_id=actor.actor_id,
        organization_id=actor.organization_id,
        config_overrides={
            "hours_mismatch_max_minutes": req.hours_mismatch_max_minutes,
            "missing_punch_min_hours": req.missing_punch_min_hours,
            "missing_punch_max_hours": req.missing_punch_max_hours,
            "employee_sla_hours": req.employee_sla_hours,
            "manager_sla_hours": req.manager_sla_hours,
            "stale_import_hours": req.stale_import_hours,
            "assumed_minutes_per_exception": req.assumed_minutes_per_exception,
            "demo_timers": req.demo_timers,
        },
    )

    if req.run_sync:
        run = CloseRunService.execute_close_run_sync(db=db, close_run_id=run.close_run_id)
    else:
        background_tasks.add_task(CloseRunService.run_close_background, run.close_run_id, False)

    return _serialize_run(db, run)


@router.get("/api/close-runs", status_code=status.HTTP_200_OK)
def list_close_runs(
    period: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    q = db.query(CloseRun).filter(CloseRun.organization_id == actor.organization_id)
    if period:
        q = q.filter(CloseRun.period == period)
    runs = q.order_by(desc(CloseRun.created_at)).limit(limit).all()
    return {"runs": [_serialize_run(db, r) for r in runs]}


@router.get("/api/close-runs/{close_run_id}", status_code=status.HTTP_200_OK)
def get_close_run_status(
    close_run_id: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    run = db.query(CloseRun).filter(CloseRun.close_run_id == close_run_id).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Close run not found.")
    # Auto-advance due SLA timers on completed runs so live UI polls reflect 1m demo escalations promptly
    if run.status == "completed":
        CloseRunService.advance_escalation_for_period(db, run.period, run.organization_id)
        db.refresh(run)
    return _serialize_run(db, run)


@router.post("/api/close-runs/{close_run_id}/retry", status_code=status.HTTP_200_OK)
def retry_close_run(
    close_run_id: str,
    background_tasks: BackgroundTasks,
    run_sync: bool = Query(False),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    run = CloseRunService.retry_failed_run(db=db, close_run_id=close_run_id, run_sync=run_sync)
    if not run_sync:
        background_tasks.add_task(CloseRunService.run_close_background, run.close_run_id, True)
    return _serialize_run(db, run)


@router.post("/api/close-runs/{close_run_id}/advance-escalation", status_code=status.HTTP_200_OK)
def advance_run_escalation(
    close_run_id: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    run = db.query(CloseRun).filter(CloseRun.close_run_id == close_run_id).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Close run not found.")
    res = CloseRunService.advance_escalation_for_period(db, run.period, run.organization_id)
    db.refresh(run)
    return {"escalation": res, "run": _serialize_run(db, run)}


@router.get("/api/close-runs/{close_run_id}/pack", status_code=status.HTTP_200_OK)
def get_close_pack_details(
    close_run_id: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    pack = db.query(PayrollGatePack).filter(PayrollGatePack.close_run_id == close_run_id).first()
    if not pack:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pre-payroll gate pack not found for this run.")
    return {
        "pack_id": pack.pack_id,
        "close_run_id": pack.close_run_id,
        "period": pack.period,
        "ready_count": pack.ready_count,
        "held_count": pack.held_count,
        "total_employees": pack.total_employees,
        "ready_employees": pack.ready_employees or [],
        "held_items": pack.held_employees or [],
        "pack_sha256": pack.pack_sha256,
        "created_at": pack.created_at.isoformat() if pack.created_at else None,
    }


@router.get("/api/close-runs/{close_run_id}/export/{file_type}")
def download_close_pack_file(
    close_run_id: str,
    file_type: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    pack = db.query(PayrollGatePack).filter(PayrollGatePack.close_run_id == close_run_id).first()
    if not pack:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pre-payroll gate pack not found.")
    ft = file_type.lower().strip()
    if ft == "pdf":
        path = pack.pack_pdf_uri
        media_type = "application/pdf"
    elif ft == "json":
        path = pack.pack_json_uri
        media_type = "application/json"
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="file_type must be 'pdf' or 'json'.")

    if not path or not os.path.exists(path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Export file not found on disk.")
    return FileResponse(path=path, media_type=media_type, filename=os.path.basename(path))


@router.get("/api/close-runs/period/{period}/auto-resolved", status_code=status.HTTP_200_OK)
def list_auto_resolved_items(
    period: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    items = (
        db.query(AutoResolution)
        .filter(AutoResolution.period == period)
        .order_by(desc(AutoResolution.created_at))
        .all()
    )
    emp_names = {e.employee_id: e.full_name for e in db.query(Employee).all()}
    return {
        "period": period,
        "items": [
            {
                "resolution_id": i.resolution_id,
                "close_run_id": i.close_run_id,
                "employee_id": i.employee_id,
                "employee_name": emp_names.get(i.employee_id, i.employee_id),
                "rule_id": i.rule_id,
                "record_id": i.record_id,
                "entity_name": i.entity_name,
                "entity_id": i.entity_id,
                "action_type": i.action_type,
                "status": i.status,
                "original_snapshot": i.original_snapshot or {},
                "applied_changes": i.applied_changes or {},
                "evidence": i.evidence or {},
                "undone_by": i.undone_by,
                "undone_at": i.undone_at.isoformat() if i.undone_at else None,
                "undo_reason": i.undo_reason,
                "created_at": i.created_at.isoformat() if i.created_at else None,
            }
            for i in items
        ],
    }


@router.post("/api/auto-resolutions/{resolution_id}/undo", status_code=status.HTTP_200_OK)
def undo_auto_resolution(
    resolution_id: str,
    req: UndoAutoResolveRequest = UndoAutoResolveRequest(),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    return CloseRunService.undo_auto_resolution(
        db=db,
        resolution_id=resolution_id,
        actor_id=actor.actor_id,
        reason=req.reason,
    )


@router.get("/api/close-runs/period/{period}/decisions", status_code=status.HTTP_200_OK)
def get_decisions_needed_queue(
    period: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    CloseRunService.advance_escalation_for_period(db, period, actor.organization_id)
    queue = CloseRunService.get_decisions_needed_queue(db=db, period=period)
    return {"period": period, "count": len(queue), "items": queue}


@router.post("/api/close-runs/period/{period}/decisions", status_code=status.HTTP_200_OK)
def submit_hr_decision(
    period: str,
    req: DecisionActionRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    return CloseRunService.decide_hr_queue_item(
        db=db,
        period=period,
        employee_id=req.employee_id,
        rule_id=req.rule_id,
        record_id=req.record_id,
        decision=req.decision,
        reason=req.reason,
        actor_id=actor.actor_id,
        organization_id=actor.organization_id,
    )


@router.get("/api/close-runs/period/{period}/impact", status_code=status.HTTP_200_OK)
def get_close_impact(
    period: str,
    assumed_minutes: float = Query(4.0, ge=0.5, le=120.0),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    return CloseRunService.compute_impact_metrics(
        db=db,
        period=period,
        organization_id=actor.organization_id,
        assumed_minutes=assumed_minutes,
    )


@router.get("/api/alerts", status_code=status.HTTP_200_OK)
def get_hr_alerts(
    period: str = Query("2026-10"),
    stale_hours: float = Query(24.0, ge=1.0, le=720.0),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    _require_hr_or_service(actor)
    CloseRunService.advance_escalation_for_period(db, period, actor.organization_id)
    return CloseRunService.compute_alerts(
        db=db,
        period=period,
        organization_id=actor.organization_id,
        stale_hours=stale_hours,
    )


@router.get("/api/notifications/my", status_code=status.HTTP_200_OK)
def get_my_chase_notifications(
    period: Optional[str] = Query(None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    """Returns in-app chase notifications scoped strictly to the authenticated employee/manager/HR."""
    clean_email = (actor.email or "").strip().lower()
    emp = db.query(Employee).filter(
        or_(
            Employee.employee_id == actor.actor_id,
            func.lower(Employee.email) == clean_email,
        )
    ).first()
    resolved_id = emp.employee_id if emp else actor.actor_id

    q = db.query(ChaseNotification).filter(ChaseNotification.status != "resolved")
    if period:
        q = q.filter(ChaseNotification.period == period)

    if actor.role in ("hr_admin", "hr", "service"):
        pass
    else:
        q = q.filter(ChaseNotification.recipient_id == resolved_id)

    rows = q.order_by(desc(ChaseNotification.created_at)).limit(50).all()
    return {
        "count": len(rows),
        "items": [
            {
                "notification_id": n.notification_id,
                "period": n.period,
                "employee_id": n.employee_id,
                "recipient_id": n.recipient_id,
                "recipient_role": n.recipient_role,
                "rule_id": n.rule_id,
                "record_id": n.record_id,
                "escalation_level": n.escalation_level,
                "status": n.status,
                "title": n.title,
                "message_body": n.message_body,
                "due_at": n.due_at.isoformat() if n.due_at else None,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in rows
        ],
    }
