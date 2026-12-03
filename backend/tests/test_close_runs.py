import os
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal
import pytest

from app.auth.security import create_access_token
from app.config import settings
from app.models.close_run import (
    AutoResolution,
    ChaseNotification,
    CloseDecision,
    CloseRun,
    CloseRunStep,
    PayrollGatePack,
)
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
from app.services.close_run_service import CloseRunService


def _hr_headers():
    token = create_access_token({"sub": "HR001", "role": "hr_admin", "org_id": "ORG_DEMO_01"})
    return {"Authorization": f"Bearer {token}"}


def _role_headers(sub: str, role: str):
    token = create_access_token({"sub": sub, "role": role, "org_id": "ORG_DEMO_01"})
    return {"Authorization": f"Bearer {token}"}


def _seed_close_scenario(db_session, period="2026-11"):
    """Seeds an isolated period (2026-11) covering auto-resolve, duplicate, chase, and policy exceptions."""
    yr, mo = [int(x) for x in period.split("-")]
    d1 = date(yr, mo, 3)
    d2 = date(yr, mo, 4)
    d3 = date(yr, mo, 5)
    d4 = date(yr, mo, 6)

    # EMP001: Missing clock_out (with approved 8h TS + 30m break -> auto-resolve)
    #         + Hours mismatch 45m (approved TS -> auto-resolve)
    #         + Duplicate claim (later duplicate -> auto-withdrawn)
    att1 = Attendance(
        organization_id="ORG_DEMO_01",
        source_system="attendance",
        source_record_id=f"ATT_MP_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        work_date=d1,
        clock_in=datetime(yr, mo, 3, 9, 0, tzinfo=timezone.utc),
        clock_out=None,
        hours_total=None,
        status="Present",
        record_version=1,
    )
    mr1 = MasterHRRecord(
        record_id=f"ATT_MP_{period}",
        record_type="attendance",
        employee_id="EMP001",
        event_date=d1,
        break_minutes=30.0,
    )
    ts1 = Timesheet(
        organization_id="ORG_DEMO_01",
        source_system="timesheet",
        source_record_id=f"TS_MP_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        work_date=d1,
        regular_hours=Decimal("8.00"),
        overtime_hours=Decimal("0.00"),
        hours_total=Decimal("8.00"),
        status="Approved",
        approval_state="approved",
        record_version=1,
    )
    att2 = Attendance(
        organization_id="ORG_DEMO_01",
        source_system="attendance",
        source_record_id=f"ATT_HM_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        work_date=d2,
        clock_in=datetime(yr, mo, 4, 9, 0, tzinfo=timezone.utc),
        clock_out=datetime(yr, mo, 4, 17, 0, tzinfo=timezone.utc),
        hours_total=Decimal("8.00"),
        status="Present",
        record_version=1,
    )
    ts2 = Timesheet(
        organization_id="ORG_DEMO_01",
        source_system="timesheet",
        source_record_id=f"TS_HM_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        work_date=d2,
        regular_hours=Decimal("7.25"),
        overtime_hours=Decimal("0.00"),
        hours_total=Decimal("7.25"),  # 45 min variance <= 60m -> auto-resolved
        status="Approved",
        approval_state="approved",
        record_version=1,
    )

    t_first = datetime(yr, mo, 5, 10, 0, tzinfo=timezone.utc)
    t_second = datetime(yr, mo, 5, 10, 5, tzinfo=timezone.utc)
    cl_orig = ExpenseClaim(
        organization_id="ORG_DEMO_01",
        source_system="expense",
        source_record_id=f"EXP_ORIG_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        claim_date=d3,
        category="meals",
        amount=Decimal("20.00"),
        receipt_attached="Y",
        receipt_reference=f"REC_OK_{period}",
        approval_state="approved",
        record_version=1,
        imported_at=t_first,
    )
    cl_dup = ExpenseClaim(
        organization_id="ORG_DEMO_01",
        source_system="expense",
        source_record_id=f"EXP_DUP_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        claim_date=d3,
        category="meals",
        amount=Decimal("20.00"),
        receipt_attached="Y",
        receipt_reference=f"REC_OK_{period}",
        approval_state="approved",
        record_version=1,
        imported_at=t_second,
    )

    # MGR001: Missing receipt (chased -> employee -> manager -> HR) + Leave conflict (straight to HR decisions)
    att_mgr = Attendance(
        organization_id="ORG_DEMO_01",
        source_system="attendance",
        source_record_id=f"ATT_MGR_LC_{period}",
        import_id=f"IMP_{period}",
        employee_id="MGR001",
        work_date=d4,
        clock_in=datetime(yr, mo, 6, 9, 0, tzinfo=timezone.utc),
        clock_out=datetime(yr, mo, 6, 17, 0, tzinfo=timezone.utc),
        hours_total=Decimal("8.00"),
        status="Present",
        record_version=1,
    )
    lv_mgr = Leave(
        organization_id="ORG_DEMO_01",
        source_system="leave",
        source_record_id=f"LV_MGR_LC_{period}",
        import_id=f"IMP_{period}",
        employee_id="MGR001",
        leave_type="annual",
        start_date=d4,
        end_date=d4,
        days_taken=Decimal("1.0"),
        approval_state="approved",
        record_version=1,
    )
    cl_mgr_no_rec = ExpenseClaim(
        organization_id="ORG_DEMO_01",
        source_system="expense",
        source_record_id=f"EXP_NOREC_{period}",
        import_id=f"IMP_{period}",
        employee_id="MGR001",
        claim_date=d3,
        category="travel",
        amount=Decimal("150.00"),
        receipt_attached="N",
        approval_state="pending",
        record_version=1,
        imported_at=t_first,
    )

    imp = SourceImport(
        organization_id="ORG_DEMO_01",
        source_system="attendance",
        covered_period=period,
        status="completed",
        completeness_flag=True,
    )
    db_session.add_all([att1, mr1, ts1, att2, ts2, cl_orig, cl_dup, att_mgr, lv_mgr, cl_mgr_no_rec, imp])
    db_session.commit()


def test_close_run_rbac_and_service_key(client):
    """Non-HR roles receive 403 on all Close Run & Alert endpoints; HR Admin & n8n service key succeed."""
    for sub, role in [("EMP001", "employee"), ("MGR001", "manager"), ("IC001", "ic_member")]:
        hdrs = _role_headers(sub, role)
        assert client.post("/api/close-runs", headers=hdrs, json={"period": "2026-10", "run_sync": True}).status_code == 403
        assert client.get("/api/close-runs", headers=hdrs).status_code == 403
        assert client.get("/api/alerts?period=2026-10", headers=hdrs).status_code == 403
        assert client.get("/api/close-runs/period/2026-10/decisions", headers=hdrs).status_code == 403
        assert client.get("/api/close-runs/period/2026-10/impact", headers=hdrs).status_code == 403

    # Service key allowed
    svc_hdrs = {"X-Service-Key": settings.N8N_SERVICE_API_KEY}
    assert client.get("/api/close-runs", headers=svc_hdrs).status_code == 200
    assert client.get("/api/alerts?period=2026-10", headers=svc_hdrs).status_code == 200


def test_idempotent_rerun_and_single_run_lock(client, db_session):
    """
    Re-running the same unchanged period produces zero duplicate flags, auto-resolutions,
    chase notifications, or ledger events; concurrent active run is blocked with 409.
    """
    period = "2026-11"
    _seed_close_scenario(db_session, period)
    hdrs = _hr_headers()

    r1 = client.post("/api/close-runs", headers=hdrs, json={"period": period, "run_sync": True})
    assert r1.status_code == 201
    d1 = r1.json()
    assert d1["status"] == "completed"
    assert len(d1["steps"]) == 7

    counts_1 = {
        "flags": db_session.query(AuditFlag).count(),
        "auto": db_session.query(AutoResolution).filter(AutoResolution.period == period).count(),
        "chase": db_session.query(ChaseNotification).filter(ChaseNotification.period == period).count(),
        "ledger": db_session.query(AuditEvent).count(),
    }
    assert counts_1["auto"] == 3  # MISSING_PUNCH + HOURS_MISMATCH + DUPLICATE_CLAIM

    # Second run on same unchanged period must be idempotent
    r2 = client.post("/api/close-runs", headers=hdrs, json={"period": period, "run_sync": True})
    assert r2.status_code == 201
    d2 = r2.json()
    assert d2["status"] == "completed"

    counts_2 = {
        "flags": db_session.query(AuditFlag).count(),
        "auto": db_session.query(AutoResolution).filter(AutoResolution.period == period).count(),
        "chase": db_session.query(ChaseNotification).filter(ChaseNotification.period == period).count(),
        "ledger": db_session.query(AuditEvent).count(),
    }
    assert counts_2 == counts_1

    # Single active run lock -> 409 if an active run exists
    active = CloseRun(
        organization_id="ORG_DEMO_01",
        period=period,
        status="running",
        triggered_by="HR001",
    )
    db_session.add(active)
    db_session.commit()
    locked_resp = client.post("/api/close-runs", headers=hdrs, json={"period": period, "run_sync": True})
    assert locked_resp.status_code == 409


def test_step_retry_and_resume(db_session):
    """Failed step retries 3x, halts with failed status, and resumes cleanly from failed step on retry."""
    period = "2026-12"
    _seed_close_scenario(db_session, period)

    run = CloseRunService.start_close_run(db_session, period, "HR001", "ORG_DEMO_01")
    attempts_seen = []

    def fail_chase(step_key: str, attempt: int):
        if step_key == "chase":
            attempts_seen.append(attempt)
            raise RuntimeError("Simulated transient notification error")

    failed_run = CloseRunService.execute_close_run_sync(
        db_session, run.close_run_id, step_hook=fail_chase, backoff_seconds=(0.0, 0.0, 0.0)
    )
    assert failed_run.status == "failed"
    assert attempts_seen == [1, 2, 3]

    steps = (
        db_session.query(CloseRunStep)
        .filter(CloseRunStep.close_run_id == run.close_run_id)
        .order_by(CloseRunStep.step_order.asc())
        .all()
    )
    assert [s.status for s in steps] == [
        "completed",
        "completed",
        "completed",
        "failed",
        "pending",
        "pending",
        "pending",
    ]
    assert steps[3].attempts == 3

    # Resume from failed step without re-running completed steps 1..3
    steps_reexecuted = []

    def track_resume(step_key: str, attempt: int):
        steps_reexecuted.append(step_key)

    resumed = CloseRunService.retry_failed_run(
        db_session, run.close_run_id, step_hook=track_resume, run_sync=True
    )
    assert resumed.status == "completed"
    assert steps_reexecuted == ["chase", "escalate", "pre_payroll_gate", "report"]


def test_undo_and_duplicate_claim_keeps_original(client, db_session):
    """
    DUPLICATE_CLAIM playbook withdraws ONLY the later duplicate (preserving original claim).
    Undo restores exact original state on Attendance clock_out and ExpenseClaim approval_state.
    """
    period = "2026-09"
    _seed_close_scenario(db_session, period)
    hdrs = _hr_headers()

    r = client.post("/api/close-runs", headers=hdrs, json={"period": period, "run_sync": True})
    assert r.status_code == 201

    orig = db_session.query(ExpenseClaim).filter(ExpenseClaim.source_record_id == f"EXP_ORIG_{period}").first()
    dup = db_session.query(ExpenseClaim).filter(ExpenseClaim.source_record_id == f"EXP_DUP_{period}").first()
    assert orig.approval_state == "approved"
    assert dup.approval_state == "withdrawn"

    att_mp = db_session.query(Attendance).filter(Attendance.source_record_id == f"ATT_MP_{period}").first()
    assert att_mp.clock_out is not None
    # Verify clock_in (09:00) + 8h + 30m break = 17:30
    assert att_mp.clock_out.hour == 17 and att_mp.clock_out.minute == 30

    # EMP001 had all 3 issues auto-resolved -> 0 open blockers in Ready pack
    pack_resp = client.get(f"/api/close-runs/{r.json()['close_run_id']}/pack", headers=hdrs)
    assert pack_resp.status_code == 200
    pack_data = pack_resp.json()
    ready_ids = {e["employee_id"] for e in pack_data["ready_employees"]}
    held_ids = {e["employee_id"] for e in pack_data["held_items"]}
    assert "EMP001" in ready_ids
    assert "MGR001" in held_ids  # MGR001 has LEAVE_CONFLICT & MISSING_RECEIPT
    assert os.path.exists(
        db_session.query(PayrollGatePack).filter(PayrollGatePack.close_run_id == r.json()["close_run_id"]).first().pack_pdf_uri
    )
    assert os.path.exists(
        db_session.query(PayrollGatePack).filter(PayrollGatePack.close_run_id == r.json()["close_run_id"]).first().pack_json_uri
    )

    # Undo MISSING_PUNCH and DUPLICATE_CLAIM
    ar_mp = db_session.query(AutoResolution).filter(
        AutoResolution.period == period, AutoResolution.rule_id == "MISSING_PUNCH"
    ).first()
    ar_dup = db_session.query(AutoResolution).filter(
        AutoResolution.period == period, AutoResolution.rule_id == "DUPLICATE_CLAIM"
    ).first()

    u1 = client.post(f"/api/auto-resolutions/{ar_mp.resolution_id}/undo", headers=hdrs, json={"reason": "Verify punch"})
    assert u1.status_code == 200
    u2 = client.post(f"/api/auto-resolutions/{ar_dup.resolution_id}/undo", headers=hdrs, json={"reason": "Keep claim"})
    assert u2.status_code == 200

    db_session.expire_all()
    att_mp_after = db_session.query(Attendance).filter(Attendance.source_record_id == f"ATT_MP_{period}").first()
    dup_after = db_session.query(ExpenseClaim).filter(ExpenseClaim.source_record_id == f"EXP_DUP_{period}").first()
    assert att_mp_after.clock_out is None
    assert dup_after.approval_state == "approved"

    emp_run = db_session.query(AuditRun).filter(AuditRun.employee_id == "EMP001", AuditRun.period == period).first()
    assert emp_run.blocking_count == 2  # MISSING_PUNCH + DUPLICATE_CLAIM restored


def test_escalation_timers_and_hr_decisions(client, db_session):
    """
    Tests demo_timers (1m SLA): Employee -> Manager -> HR escalation, ranked Decisions Needed queue,
    Approve/Reject actions, and Alerts computation.
    """
    period = "2026-07"
    d1 = date(2026, 7, 10)
    # EMP001 has MISSING_RECEIPT ($200) + OVER_LIMIT_CLAIM (Wait: meals $120 > $60 limit, $120 risk)
    # MGR001 is EMP001's manager
    cl_rec = ExpenseClaim(
        organization_id="ORG_DEMO_01",
        source_system="expense",
        source_record_id=f"EXP_SLA_REC_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        claim_date=d1,
        category="travel",
        amount=Decimal("200.00"),
        receipt_attached="N",
        approval_state="approved",
        record_version=1,
    )
    # Pending approval timesheet on EMP001 -> initially assigned to Manager
    ts_pend = Timesheet(
        organization_id="ORG_DEMO_01",
        source_system="timesheet",
        source_record_id=f"TS_PEND_{period}",
        import_id=f"IMP_{period}",
        employee_id="EMP001",
        work_date=d1,
        regular_hours=Decimal("8.00"),
        overtime_hours=Decimal("0.00"),
        hours_total=Decimal("8.00"),
        status="Unapproved",
        approval_state="pending",
        record_version=1,
    )
    db_session.add_all([cl_rec, ts_pend])
    db_session.commit()

    hdrs = _hr_headers()
    r = client.post(
        "/api/close-runs",
        headers=hdrs,
        json={"period": period, "demo_timers": True, "run_sync": True},
    )
    assert r.status_code == 201

    ch_rec = db_session.query(ChaseNotification).filter(ChaseNotification.record_id == f"EXP_SLA_REC_{period}").first()
    ch_pend = db_session.query(ChaseNotification).filter(ChaseNotification.record_id == f"TS_PEND_{period}").first()
    assert ch_rec.escalation_level == "employee"
    assert ch_pend.escalation_level == "manager"  # PENDING_APPROVAL chases approver first

    # Advance +65s: ch_rec -> manager, ch_pend -> hr
    t_plus_65 = datetime.now(timezone.utc) + timedelta(seconds=65)
    esc1 = CloseRunService.advance_escalation_for_period(db_session, period, "ORG_DEMO_01", now_override=t_plus_65)
    assert esc1["newly_escalated_to_manager"] >= 1
    assert esc1["newly_escalated_to_hr"] >= 1

    # Advance another +65s: ch_rec -> hr
    t_plus_130 = t_plus_65 + timedelta(seconds=65)
    esc2 = CloseRunService.advance_escalation_for_period(db_session, period, "ORG_DEMO_01", now_override=t_plus_130)
    assert esc2["newly_escalated_to_hr"] >= 1

    # Decisions queue must contain both, ranked by money_at_risk descending
    dec_resp = client.get(f"/api/close-runs/period/{period}/decisions", headers=hdrs)
    assert dec_resp.status_code == 200
    items = dec_resp.json()["items"]
    assert len(items) == 2
    assert items[0]["money_at_risk"] >= items[1]["money_at_risk"]

    # Alerts panel checks rejected-row spike & forecast
    up_spike = MasterUpload(
        filename="spike.csv",
        sha256="abc",
        status="done",
        total_rows=100,
        accepted_rows=80,
        rejected_rows=20,  # 20% > 5% spike
    )
    db_session.add(up_spike)
    db_session.commit()
    alerts_resp = client.get(f"/api/alerts?period={period}", headers=hdrs)
    assert alerts_resp.status_code == 200
    a_types = {a["type"] for a in alerts_resp.json()["alerts"]}
    assert "rejected_row_spike" in a_types
    assert "close_forecast" in a_types

    # Approve both HR decisions -> clears EMP001 blockers
    for it in items:
        d_res = client.post(
            f"/api/close-runs/period/{period}/decisions",
            headers=hdrs,
            json={
                "employee_id": it["employee_id"],
                "rule_id": it["rule_id"],
                "record_id": it["record_id"],
                "decision": "approved",
                "reason": "HR approved after escalation review",
            },
        )
        assert d_res.status_code == 200

    db_session.expire_all()
    emp_run = db_session.query(AuditRun).filter(AuditRun.employee_id == "EMP001", AuditRun.period == period).first()
    assert emp_run.blocking_count == 0


def test_get_endpoints_perform_zero_db_writes(client, db_session):
    """Verify GET /api/alerts, /decisions, and /close-runs/{id} perform only SELECT queries (no INSERT/UPDATE/DELETE)."""
    from sqlalchemy import event

    period = "2026-08"
    d1 = date(2026, 8, 10)
    db_session.add(
        Timesheet(
            id=f"TS_RO_{period}",
            organization_id="ORG_DEMO_01",
            source_system="timesheet",
            source_record_id=f"TS_RO_{period}",
            import_id=f"IMP_{period}",
            employee_id="EMP001",
            work_date=d1,
            regular_hours=Decimal("8.00"),
            overtime_hours=Decimal("0.00"),
            hours_total=Decimal("8.00"),
            status="Unapproved",
            approval_state="pending",
            record_version=1,
        )
    )
    db_session.commit()

    hdrs = _hr_headers()
    r = client.post(
        "/api/close-runs",
        headers=hdrs,
        json={"period": period, "demo_timers": True, "run_sync": True},
    )
    assert r.status_code == 201
    run_id = r.json()["close_run_id"]

    writes = []

    def _track_writes(conn, cursor, statement, parameters, context, executemany):
        stmt = statement.lstrip().upper()
        if stmt.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE")):
            writes.append(statement[:120])

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", _track_writes)
    try:
        assert client.get(f"/api/close-runs/{run_id}", headers=hdrs).status_code == 200
        assert client.get(f"/api/close-runs/period/{period}/decisions", headers=hdrs).status_code == 200
        assert client.get(f"/api/alerts?period={period}", headers=hdrs).status_code == 200
    finally:
        event.remove(bind, "before_cursor_execute", _track_writes)

    assert writes == [], f"Read endpoints triggered unexpected DB writes: {writes}"


def test_post_seed_automation_idempotent_and_logged(monkeypatch, db_session):
    """Verify run_post_seed_automation_sync runs 1 idempotent 'Initial automated close' + duty bots on seeded DB."""
    from app.models.duties import DutyTask
    from app.models.hr import AuditEvent
    from app.models.master_hr import MasterUpload
    from app.services import startup_seed_service

    # Point SessionLocal inside startup_seed_service to test db_session bind
    from tests.conftest import TestingSessionLocal

    bind = db_session.get_bind()
    db_session.add(
        MasterUpload(
            id="UP_AUTO_CLOSE",
            filename="demo.csv",
            sha256="abc123",
            uploaded_by="service:startup_seed",
            status="done",
            total_rows=10,
            accepted_rows=10,
            rejected_rows=0,
        )
    )
    db_session.commit()

    monkeypatch.setattr(startup_seed_service, "SessionLocal", lambda: TestingSessionLocal(bind=bind))
    res1 = startup_seed_service.run_post_seed_automation_sync("2026-10")
    assert res1["duties_seeded"] is True
    assert res1["close_run_id"] is not None
    assert res1["skipped_close"] is False

    # Re-running must be idempotent
    res2 = startup_seed_service.run_post_seed_automation_sync("2026-10")
    assert res2["close_run_id"] == res1["close_run_id"]
    assert res2["skipped_close"] is True

    db_session.expire_all()
    assert db_session.query(DutyTask).count() >= 5
    ev = db_session.query(AuditEvent).filter(AuditEvent.action_type == "INITIAL_AUTOMATED_CLOSE").first()
    assert ev is not None
    assert ev.actor_id == "system"
    assert (ev.payload_diff or {}).get("label") == "Initial automated close"
