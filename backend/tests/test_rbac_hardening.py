from app.auth.security import create_access_token
from app.config import settings


def _auth_headers(actor_id: str, role: str, org_id: str = "ORG_DEMO_01") -> dict:
    token = create_access_token({
        "sub": actor_id,
        "role": role,
        "org_id": org_id,
        "email": f"{actor_id.lower()}@example.com",
    })
    return {"Authorization": f"Bearer {token}"}


def test_dev_token_endpoint_locked_down(client, monkeypatch):
    # Unauthenticated access must fail with 401
    resp = client.get("/auth/token/HR001")
    assert resp.status_code == 401

    # Employee and IC member cannot mint arbitrary persona tokens
    emp_hdrs = _auth_headers("EMP001", "employee")
    ic_hdrs = _auth_headers("IC001", "ic_member")
    assert client.get("/auth/token/HR001", headers=emp_hdrs).status_code == 403
    assert client.get("/auth/token/HR001", headers=ic_hdrs).status_code == 403

    # HR Admin works in dev mode
    hr_hdrs = _auth_headers("HR001", "hr_admin")
    assert client.get("/auth/token/EMP001", headers=hr_hdrs).status_code == 200

    # Disabled outside dev mode even for HR Admin
    monkeypatch.setattr(settings, "APP_ENV", "production")
    assert client.get("/auth/token/EMP001", headers=hr_hdrs).status_code == 403


def test_exports_and_audit_events_rbac(client):
    emp_hdrs = _auth_headers("EMP001", "employee")
    ic_hdrs = _auth_headers("IC001", "ic_member")
    hr_hdrs = _auth_headers("HR001", "hr_admin")

    for hdrs in (emp_hdrs, ic_hdrs):
        assert client.get("/exports", headers=hdrs).status_code == 403
        assert client.get("/exports/EXP_NONE", headers=hdrs).status_code == 403
        assert client.get("/exports/EXP_NONE/download/csv", headers=hdrs).status_code == 403
        assert client.post("/exports", json={}, headers=hdrs).status_code == 403
        assert client.post("/exports/deliver-destination", json={}, headers=hdrs).status_code == 403
        assert client.get("/audit-events", headers=hdrs).status_code == 403
        assert client.get("/api/audit-events", headers=hdrs).status_code == 403

    # HR retains read access to exports and audit-events
    assert client.get("/exports", headers=hr_hdrs).status_code == 200
    assert client.get("/audit-events", headers=hr_hdrs).status_code == 200
    assert client.get("/api/audit-events", headers=hr_hdrs).status_code == 200


def test_duties_rbac_hardening(client):
    emp_hdrs = _auth_headers("EMP001", "employee")
    ic_hdrs = _auth_headers("IC001", "ic_member")
    mgr_hdrs = _auth_headers("MGR001", "manager")

    # Statutory CSV exports restricted to HR/Manager/Service
    for hdrs in (emp_hdrs, ic_hdrs):
        assert client.get("/api/duties/payroll_statutory/challans-csv", headers=hdrs).status_code == 403
        assert client.get("/api/duties/labour_compliance/registers-csv", headers=hdrs).status_code == 403

    assert client.get("/api/duties/payroll_statutory/challans-csv", headers=mgr_hdrs).status_code == 200

    # IC Member strictly isolated from non-POSH duties
    assert client.get("/api/duties/payroll_statutory/payslip/EMP001", headers=ic_hdrs).status_code == 403
    assert client.post(
        "/api/duties/attendance_leave/request-leave",
        json={"leave_type": "Casual Leave", "start_date": "2026-10-12", "end_date": "2026-10-12", "days_requested": 1.0},
        headers=ic_hdrs,
    ).status_code == 403
    assert client.get("/api/duties/policies_records/search?q=leave", headers=ic_hdrs).status_code == 403
    assert client.post(
        "/api/duties/payroll_statutory/ai-draft",
        json={"context": {"period": "2026-10"}},
        headers=ic_hdrs,
    ).status_code == 403


def test_403_before_validation_on_hr_only_mutations(client):
    emp_hdrs = _auth_headers("EMP001", "employee")
    ic_hdrs = _auth_headers("IC001", "ic_member")

    for hdrs in (emp_hdrs, ic_hdrs):
        # Empty / invalid bodies must fail RBAC with 403 before 422 validation
        assert client.post("/imports", headers=hdrs).status_code == 403
        assert client.get("/imports/IMP_NONE", headers=hdrs).status_code == 403
        assert client.post("/notifications/check-dedup", json={}, headers=hdrs).status_code == 403
        assert client.post("/notifications/dispatch", json={}, headers=hdrs).status_code == 403
        assert client.post("/api/close-runs/period/2026-10/decisions", json={}, headers=hdrs).status_code == 403
        assert client.get("/api/alerts", headers=hdrs).status_code == 403
        assert client.post("/api/close-runs", json={}, headers=hdrs).status_code == 403
