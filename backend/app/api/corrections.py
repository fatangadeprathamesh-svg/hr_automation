from typing import Optional, Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, Header, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import func, or_
from app.database import get_db
from app.auth.security import get_current_actor, ActorIdentity
from app.workflow.service import WorkflowService
from app.models.hr import (
    Correction,
    Employee,
    AuditFlag,
    Attendance,
    Timesheet,
    ExpenseClaim,
)

router = APIRouter(prefix="/corrections", tags=["Corrections & Workflow"])


class SubmitCorrectionRequest(BaseModel):
    flag_id: Optional[str] = None
    entity_name: Optional[str] = None
    entity_id: Optional[str] = None
    proposed_data: Optional[Dict[str, Any]] = None
    rule_id: Optional[str] = None
    proposed_value: Optional[str] = None
    employee_reason: str = Field(..., min_length=3)


class CorrectionDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected)$")
    manager_reason: str = Field(..., min_length=3)


def _infer_entity_and_proposed_data(
    db: Session,
    req: SubmitCorrectionRequest,
    employee_id: str,
) -> tuple[str, str, Dict[str, Any]]:
    entity_name = req.entity_name.lower().strip() if req.entity_name else None
    entity_id = req.entity_id.strip() if req.entity_id else None
    proposed_data = dict(req.proposed_data or {})
    rule_upper = (req.rule_id or "").upper()

    if req.flag_id and (not entity_name or not entity_id):
        flag = db.query(AuditFlag).filter(AuditFlag.flag_id == req.flag_id).first()
        if flag:
            rule_upper = rule_upper or (flag.rule_id or "").upper()
            ev = flag.evidence if isinstance(flag.evidence, dict) else {}
            rec_id = flag.record_id or ev.get("record_id") or ev.get("entity_id")
            if rec_id:
                rec_str = str(rec_id)
                if "RECEIPT" in rule_upper or "EXPENSE" in rule_upper or "CLAIM" in rule_upper or rec_str.startswith("EXP"):
                    entity_name = entity_name or "expense_claim"
                elif "MISMATCH" in rule_upper or "TIMESHEET" in rule_upper or "APPROVAL" in rule_upper or "LEAVE" in rule_upper or rec_str.startswith(("TIM", "TS_")):
                    entity_name = entity_name or "timesheet"
                elif "PUNCH" in rule_upper or "OVERTIME" in rule_upper or rec_str.startswith("ATT"):
                    entity_name = entity_name or "attendance"
                entity_id = entity_id or rec_str

    if not entity_name or not entity_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not resolve target entity for correction. Missing entity_name/entity_id or valid flag_id.",
        )

    if not proposed_data and req.proposed_value is not None:
        val = req.proposed_value.strip()
        if entity_name == "attendance":
            if "OVERTIME" in rule_upper:
                proposed_data = {"overtime_approved": "Y"}
            else:
                proposed_data = {"clock_out": val}
        elif entity_name in ("timesheet", "timesheets"):
            try:
                num = float(val.split()[0])
                proposed_data = {"regular_hours": num, "hours_total": num, "approval_state": "approved"}
            except ValueError:
                proposed_data = {"approval_state": "approved"}
        elif entity_name in ("expense_claim", "expense_claims"):
            proposed_data = {"receipt_reference": val, "receipt_attached": "Y"}

    return entity_name, entity_id, proposed_data


@router.post("", status_code=status.HTTP_201_CREATED)
def submit_correction(
    req: SubmitCorrectionRequest,
    x_idempotency_key: Optional[str] = Header(None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    """
    Submits an employee correction request bound to the current record_version of the entity.
    """
    if actor.role not in ("employee", "service", "hr_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only employees can submit self-audit corrections.",
        )

    entity_name, entity_id, proposed_data = _infer_entity_and_proposed_data(db, req, actor.actor_id)

    result = WorkflowService.submit_correction(
        db=db,
        employee_id=actor.actor_id,
        flag_id=req.flag_id,
        entity_name=entity_name,
        entity_id=entity_id,
        proposed_data=proposed_data,
        employee_reason=req.employee_reason,
        organization_id=actor.organization_id,
    )
    return result


@router.post("/{correction_id}/decision", status_code=status.HTTP_200_OK)
def decide_correction(
    correction_id: str,
    req: CorrectionDecisionRequest,
    x_idempotency_key: Optional[str] = Header(None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    """
    Records a version-bound manager approval or rejection.
    Re-checks state transactionally and rejects stale decisions (HTTP 409).
    """
    if actor.role not in ("manager", "hr_admin", "service"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only assigned managers or HR administrators can make correction decisions.",
        )

    result = WorkflowService.decide_correction(
        db=db,
        correction_id=correction_id,
        reviewer_id=actor.actor_id,
        reviewer_role=actor.role,
        decision=req.decision,
        manager_reason=req.manager_reason,
        organization_id=actor.organization_id,
    )
    return result


@router.get("/pending", status_code=status.HTTP_200_OK)
def list_pending_corrections(
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
):
    """
    Retrieves pending corrections:
    - For Managers: corrections submitted by direct reports with before/after diffs.
    - For Employees: corrections submitted by self.
    - For HR/Service: all pending corrections.
    """
    query = db.query(Correction)

    if actor.role == "manager":
        # Match manager by employee_id or email, then find direct reports where manager name matches
        clean_email = (actor.email or "").strip().lower()
        mgr_emp = db.query(Employee).filter(
            or_(
                Employee.employee_id == actor.actor_id,
                func.lower(Employee.email) == clean_email,
            )
        ).first()

        report_ids = []
        if mgr_emp:
            reports = db.query(Employee.employee_id).filter(
                or_(
                    Employee.manager == mgr_emp.full_name,
                    Employee.manager_id == mgr_emp.employee_id,
                )
            ).all()
            report_ids = [r[0] for r in reports]

        query = query.filter(Correction.employee_id.in_(report_ids), Correction.status == "pending_review")

    elif actor.role == "employee":
        query = query.filter(Correction.employee_id == actor.actor_id)

    else:
        # HR Admin or Service
        query = query.filter(Correction.status == "pending_review")

    corrections = query.order_by(Correction.requested_at.desc()).all()
    emp_names = {
        e[0]: e[1]
        for e in db.query(Employee.employee_id, Employee.full_name).all()
    }

    return [
        {
            "correction_id": c.correction_id,
            "flag_id": c.flag_id,
            "employee_id": c.employee_id,
            "employee_name": emp_names.get(c.employee_id, c.employee_id),
            "entity_name": c.entity_name,
            "entity_id": c.entity_id,
            "original_record_version": c.original_record_version,
            "original_data": c.original_data,
            "proposed_data": c.proposed_data,
            "employee_reason": c.employee_reason,
            "status": c.status,
            "requested_at": c.requested_at,
        }
        for c in corrections
    ]
