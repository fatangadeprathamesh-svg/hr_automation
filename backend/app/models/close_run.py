from datetime import datetime
from sqlalchemy import (
    Column,
    String,
    Integer,
    Float,
    Boolean,
    Text,
    DateTime,
    ForeignKey,
    JSON,
    Index,
    func,
)
from sqlalchemy.orm import relationship
from app.database import Base
from app.models.base import generate_uuid


class CloseRun(Base):
    __tablename__ = "close_runs"

    close_run_id = Column(String(36), primary_key=True, default=generate_uuid)
    organization_id = Column(String(64), nullable=False, default="ORG_DEMO_01", index=True)
    period = Column(String(32), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="queued", index=True)  # queued, running, completed, failed
    triggered_by = Column(String(64), nullable=False, default="system")
    current_step_index = Column(Integer, nullable=False, default=0)
    current_step_name = Column(String(128), nullable=True)
    config = Column(JSON, nullable=False, default=dict)
    summary = Column(JSON, nullable=False, default=dict)
    state_fingerprint = Column(String(128), nullable=True, index=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)

    steps = relationship(
        "CloseRunStep",
        backref="close_run",
        cascade="all, delete-orphan",
        order_by="CloseRunStep.step_order",
    )


class CloseRunStep(Base):
    __tablename__ = "close_run_steps"

    step_id = Column(String(36), primary_key=True, default=generate_uuid)
    close_run_id = Column(String(36), ForeignKey("close_runs.close_run_id"), nullable=False, index=True)
    step_order = Column(Integer, nullable=False)
    step_key = Column(String(64), nullable=False, index=True)
    step_name = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, default="pending")  # pending, running, completed, failed, skipped
    attempts = Column(Integer, nullable=False, default=0)
    max_retries = Column(Integer, nullable=False, default=3)
    counts = Column(JSON, nullable=False, default=dict)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Float, nullable=True)


class AutoResolution(Base):
    __tablename__ = "auto_resolutions"

    resolution_id = Column(String(36), primary_key=True, default=generate_uuid)
    close_run_id = Column(String(36), ForeignKey("close_runs.close_run_id"), nullable=False, index=True)
    organization_id = Column(String(64), nullable=False, default="ORG_DEMO_01", index=True)
    period = Column(String(32), nullable=False, index=True)
    employee_id = Column(String(64), nullable=False, index=True)
    rule_id = Column(String(64), nullable=False, index=True)
    record_id = Column(String(128), nullable=False, index=True)
    entity_name = Column(String(64), nullable=False)  # attendance, timesheet, expense_claim
    entity_id = Column(String(64), nullable=False, index=True)
    action_type = Column(String(64), nullable=False)
    idempotency_key = Column(String(255), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="applied", index=True)  # applied, undone
    original_snapshot = Column(JSON, nullable=False, default=dict)
    applied_changes = Column(JSON, nullable=False, default=dict)
    evidence = Column(JSON, nullable=False, default=dict)
    correction_id = Column(String(36), nullable=True)
    undone_by = Column(String(64), nullable=True)
    undone_at = Column(DateTime(timezone=True), nullable=True)
    undo_reason = Column(String(512), nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_auto_res_period_rule_rec", "period", "rule_id", "record_id"),
    )


class ChaseNotification(Base):
    __tablename__ = "chase_notifications"

    notification_id = Column(String(36), primary_key=True, default=generate_uuid)
    close_run_id = Column(String(36), ForeignKey("close_runs.close_run_id"), nullable=True, index=True)
    organization_id = Column(String(64), nullable=False, default="ORG_DEMO_01", index=True)
    period = Column(String(32), nullable=False, index=True)
    recipient_id = Column(String(64), nullable=False, index=True)
    recipient_role = Column(String(32), nullable=False, index=True)  # employee, manager, hr_admin
    employee_id = Column(String(64), nullable=False, index=True)
    rule_id = Column(String(64), nullable=False, index=True)
    record_id = Column(String(128), nullable=False, index=True)
    fingerprint = Column(String(255), nullable=False, unique=True, index=True)
    escalation_level = Column(String(32), nullable=False, default="employee", index=True)  # employee, manager, hr
    status = Column(String(32), nullable=False, default="sent", index=True)  # sent, acknowledged, resolved, escalated
    title = Column(String(255), nullable=False)
    message_body = Column(Text, nullable=False)
    due_at = Column(DateTime(timezone=True), nullable=False, index=True)
    escalated_at = Column(DateTime(timezone=True), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    money_at_risk = Column(Float, nullable=False, default=0.0)
    evidence = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)


class CloseDecision(Base):
    __tablename__ = "close_decisions"

    decision_id = Column(String(36), primary_key=True, default=generate_uuid)
    organization_id = Column(String(64), nullable=False, default="ORG_DEMO_01", index=True)
    period = Column(String(32), nullable=False, index=True)
    close_run_id = Column(String(36), nullable=True, index=True)
    employee_id = Column(String(64), nullable=False, index=True)
    rule_id = Column(String(64), nullable=False, index=True)
    record_id = Column(String(128), nullable=False, index=True)
    decision = Column(String(32), nullable=False, index=True)  # approved, rejected
    decided_by = Column(String(64), nullable=False)
    reason = Column(String(512), nullable=False)
    evidence = Column(JSON, nullable=False, default=dict)
    decided_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_close_decisions_period_rule_rec", "period", "rule_id", "record_id"),
    )


class PayrollGatePack(Base):
    __tablename__ = "payroll_gate_packs"

    pack_id = Column(String(36), primary_key=True, default=generate_uuid)
    close_run_id = Column(String(36), ForeignKey("close_runs.close_run_id"), nullable=False, index=True)
    organization_id = Column(String(64), nullable=False, default="ORG_DEMO_01", index=True)
    period = Column(String(32), nullable=False, index=True)
    ready_count = Column(Integer, nullable=False, default=0)
    held_count = Column(Integer, nullable=False, default=0)
    total_employees = Column(Integer, nullable=False, default=0)
    ready_employees = Column(JSON, nullable=False, default=list)
    held_employees = Column(JSON, nullable=False, default=list)
    pack_json_uri = Column(String(512), nullable=True)
    pack_pdf_uri = Column(String(512), nullable=True)
    pack_sha256 = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)
