import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.auth.security import create_access_token
from app.database import Base
from app.main import app
from app.models.hr import Attendance, AuditFlag, AuditRun, PolicyVersion, SourceImport
from app.models.master_hr import MasterUpload
from app.services import startup_seed_service
from app.services.close_run_service import CloseRunService


def _auth_headers(actor_id: str, role: str, org_id: str = "ORG_DEMO_01") -> dict:
    token = create_access_token({
        "sub": actor_id,
        "role": role,
        "org_id": org_id,
        "email": f"{actor_id.lower()}@example.com",
    })
    return {"Authorization": f"Bearer {token}"}


def test_concurrent_start_close_run_serializes_with_409(tmp_path):
    db_file = tmp_path / "race.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def _start_worker():
        db = LocalSession()
        try:
            run = CloseRunService.start_close_run(
                db=db,
                period="2026-10",
                actor_id="HR001",
                organization_id="ORG_DEMO_01",
            )
            return ("ok", run.close_run_id)
        except HTTPException as exc:
            return ("err", exc.status_code)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_start_worker)
        f2 = pool.submit(_start_worker)
        results = [f1.result(), f2.result()]

    statuses = sorted(r[0] for r in results)
    assert statuses == ["err", "ok"], f"Expected one 201 and one 409, got {results}"
    err_codes = [r[1] for r in results if r[0] == "err"]
    assert err_codes == [409]
    engine.dispose()


def test_mark_stale_uploads_failed_recovers_in_flight(db_session):
    stale_proc = MasterUpload(
        id=str(uuid.uuid4()),
        filename="crash_mid_import.csv",
        sha256="a" * 64,
        uploaded_by="HR001",
        status="processing",
        total_rows=10,
        accepted_rows=2,
        rejected_rows=0,
    )
    stale_queue = MasterUpload(
        id=str(uuid.uuid4()),
        filename="queued_before_restart.csv",
        sha256="b" * 64,
        uploaded_by="HR001",
        status="queued",
        total_rows=0,
        accepted_rows=0,
        rejected_rows=0,
    )
    finished = MasterUpload(
        id=str(uuid.uuid4()),
        filename="completed_ok.csv",
        sha256="c" * 64,
        uploaded_by="HR001",
        status="done",
        total_rows=5,
        accepted_rows=5,
        rejected_rows=0,
    )
    db_session.add_all([stale_proc, stale_queue, finished])
    db_session.commit()

    updated = startup_seed_service.mark_stale_uploads_failed(db_session)
    assert updated >= 2

    db_session.refresh(stale_proc)
    db_session.refresh(stale_queue)
    db_session.refresh(finished)

    assert stale_proc.status == "failed"
    assert "Interrupted mid-import" in (stale_proc.error_message or "")
    assert stale_queue.status == "failed"
    assert finished.status == "done"


def test_partial_or_corrupt_db_lifespan_fails_safely(monkeypatch):
    def _boom():
        raise OperationalError("SELECT 1", {}, Exception("table employees already exists"))

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("app.main.run_alembic_migrations", _boom)

    with TestClient(app) as tc:
        resp = tc.get("/health")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["status"] == "ok"
        assert payload["seed_status"]["state"] == "failed"
        assert payload["seed_status"]["phase"] == "Startup database check failed"

    # Reset in-memory seed status for subsequent tests
    startup_seed_service._update_seed_state(state="idle", phase="Idle", error=None)


def test_employee_correction_and_manager_approval_flow(client, db_session):
    if not db_session.query(PolicyVersion).filter_by(policy_version="POLICY-2026.1").first():
        db_session.add(PolicyVersion(
            policy_version="POLICY-2026.1",
            effective_from=date(2026, 1, 1),
            rule_configurations={},
            is_active=True,
        ))
        db_session.flush()

    src = SourceImport(
        import_id="IMP_QA_01",
        organization_id="ORG_DEMO_01",
        source_system="csv",
        covered_period="2026-10",
        status="completed",
        completeness_flag=True,
    )
    att = Attendance(
        id="ATT_QA_01",
        organization_id="ORG_DEMO_01",
        source_system="csv",
        source_record_id="ATT_QA_01",
        import_id="IMP_QA_01",
        employee_id="EMP001",
        work_date=date(2026, 10, 12),
        clock_in=datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc),
        clock_out=None,
        status="incomplete",
    )
    run = AuditRun(
        audit_run_id="RUN_QA_01",
        employee_id="EMP001",
        period="2026-10",
        policy_version="POLICY-2026.1",
        trigger_source="manual",
        blocking_count=1,
        warning_count=0,
        data_health="complete",
        submission_allowed=False,
    )
    flag = AuditFlag(
        flag_id="FLAG_QA_01",
        audit_run_id="RUN_QA_01",
        rule_id="MISSING_PUNCH",
        record_id="ATT_QA_01",
        outcome="fail",
        severity="blocking",
        evidence={"message": "Missing clock_out on 2026-10-12."},
        policy_version="POLICY-2026.1",
        resolution_status="unresolved",
    )
    db_session.add_all([src, att, run, flag])
    db_session.commit()

    emp_hdrs = _auth_headers("EMP001", "employee")
    mgr_hdrs = _auth_headers("MGR001", "manager")

    sub = client.post(
        "/corrections",
        json={
            "flag_id": "FLAG_QA_01",
            "entity_name": "attendance",
            "entity_id": "ATT_QA_01",
            "proposed_data": {"clock_out": "2026-10-12T18:00:00Z"},
            "employee_reason": "Forgot evening biometric swipe out at 6 PM.",
        },
        headers=emp_hdrs,
    )
    assert sub.status_code == 201, sub.text
    correction_id = sub.json()["correction_id"]

    # Employee cannot approve own correction
    self_approve = client.post(
        f"/corrections/{correction_id}/decision",
        json={"decision": "approved", "manager_reason": "Trying to self approve"},
        headers=emp_hdrs,
    )
    assert self_approve.status_code == 403

    # Manager approves using manager_reason
    mgr_approve = client.post(
        f"/corrections/{correction_id}/decision",
        json={"decision": "approved", "manager_reason": "Verified presence until 6 PM on floor."},
        headers=mgr_hdrs,
    )
    assert mgr_approve.status_code == 200, mgr_approve.text
    assert mgr_approve.json()["status"] == "approved"
