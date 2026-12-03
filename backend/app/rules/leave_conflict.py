from datetime import date, timedelta
from typing import Dict, Any, List
from collections import defaultdict
from app.rules.base import BaseRule, RuleResult, RuleOutcome, RuleSeverity


class LeaveConflictRule(BaseRule):
    rule_id = "LEAVE_CONFLICT"
    rule_version = "1.0"

    def evaluate(
        self,
        context: Dict[str, Any],
        policy_config: Dict[str, Any],
        policy_version: str,
    ) -> List[RuleResult]:
        """
        LEAVE_CONFLICT:
        1. Approved leave day where employee also has attendance Present/Late or punches (blocking).
        2. Half-day leave where timesheet hours exceed 4.5h (warning).
        """
        results: List[RuleResult] = []
        leaves = context.get("leave", [])
        attendance = context.get("attendance", [])
        timesheets = context.get("timesheets", [])

        if not leaves:
            results.append(
                RuleResult(
                    rule_id=self.rule_id,
                    rule_version=self.rule_version,
                    status=RuleOutcome.NOT_APPLICABLE,
                    severity=RuleSeverity.INFO,
                    evidence={"message": "No leave records found for this period."},
                    policy_version=policy_version,
                    suggested_action=None,
                )
            )
            return results

        # Index attendance by work_date
        attendance_by_date = {}
        for att in attendance:
            if hasattr(att, "work_date") and att.work_date:
                attendance_by_date[att.work_date] = att

        # Index timesheets by work_date
        timesheets_by_date = {}
        for ts in timesheets:
            if hasattr(ts, "work_date") and ts.work_date:
                timesheets_by_date[ts.work_date] = ts

        seen_conflict_dates = set()

        for lv in leaves:
            leave_id = getattr(lv, "source_record_id", None) or getattr(lv, "id", "UNKNOWN")
            approval = (getattr(lv, "approval_state", "") or "").strip().lower()

            start_d = getattr(lv, "start_date", None)
            end_d = getattr(lv, "end_date", None)
            try:
                days_taken = float(getattr(lv, "days_taken", 1.0) or 0.0)
            except (ValueError, TypeError):
                days_taken = -1.0

            # Data health check: missing dates, inverted range, or negative days
            if not start_d or not end_d or start_d > end_d or days_taken < 0:
                results.append(
                    RuleResult(
                        rule_id=self.rule_id,
                        rule_version=self.rule_version,
                        status=RuleOutcome.UNKNOWN,
                        severity=RuleSeverity.WARNING,
                        evidence={
                            "record_id": leave_id,
                            "start_date": str(start_d) if start_d else None,
                            "end_date": str(end_d) if end_d else None,
                            "days_taken": days_taken,
                            "message": "Corrupted leave record: invalid date range or negative days.",
                        },
                        is_data_health_issue=True,
                        policy_version=policy_version,
                        suggested_action="Data health issue: contact HRIS admin to correct leave dates.",
                    )
                )
                continue

            if approval != "approved":
                continue

            tol_hours = float((policy_config.get("leave_conflict") or {}).get("half_day_tolerance_hours", 4.5))
            cur = start_d
            conflict_found = False
            while cur <= end_d:
                if cur in seen_conflict_dates:
                    cur += timedelta(days=1)
                    continue

                # 1. Evaluate Attendance side for this day
                att = attendance_by_date.get(cur)
                att_conflict = False
                att_rec_id = None
                att_status = ""
                if att:
                    att_status = (getattr(att, "status", "") or "").strip().lower()
                    att_hours = float(getattr(att, "hours_total", 0.0) or 0.0)
                    has_punch = att.clock_in is not None
                    if att_status in ("present", "late") or att_hours > 0 or has_punch:
                        att_conflict = True
                        att_rec_id = getattr(att, "source_record_id", None) or getattr(att, "id", None)

                # 2. Evaluate Timesheet side for this day
                ts = timesheets_by_date.get(cur)
                ts_conflict = False
                ts_is_half_day_warning = False
                ts_hours = 0.0
                ts_rec_id = None
                if ts:
                    reg_ot = float(getattr(ts, "regular_hours", 0.0) or 0.0) + float(getattr(ts, "overtime_hours", 0.0) or 0.0)
                    ts_hours = reg_ot if reg_ot > 0 else float(getattr(ts, "hours_total", 0.0) or 0.0)
                    ts_rec_id = getattr(ts, "source_record_id", None) or getattr(ts, "id", None)
                    if days_taken <= 0.5 and ts_hours > tol_hours:
                        ts_conflict = True
                        ts_is_half_day_warning = True
                    elif days_taken > 0.5 and ts_hours > 0:
                        ts_conflict = True

                # Produce ONE deduplicated finding per employee-day
                if att_conflict or ts_conflict:
                    conflict_found = True
                    seen_conflict_dates.add(cur)

                    severity = (
                        RuleSeverity.WARNING
                        if (ts_is_half_day_warning and not att_conflict)
                        else RuleSeverity.BLOCKING
                    )
                    primary_rec_id = att_rec_id if att_conflict else leave_id
                    ev = {
                        "record_id": primary_rec_id,
                        "leave_record_id": leave_id,
                        "conflict_date": str(cur),
                        "leave_type": getattr(lv, "leave_type", "leave"),
                        "leave_days": days_taken,
                    }
                    if att_conflict:
                        ev["attendance_record_id"] = att_rec_id
                        ev["attendance_status"] = att_status or "Present"
                    if ts_conflict:
                        ev["timesheet_record_id"] = ts_rec_id
                        ev["timesheet_hours"] = ts_hours

                    if att_conflict and ts_conflict:
                        action = f"Approved leave on {cur} conflicts with both attendance ({att_status or 'Present'}) and logged timesheet ({ts_hours}h)."
                    elif att_conflict:
                        action = f"Approved leave on {cur} conflicts with attendance ({att_status or 'Present'})."
                    elif ts_is_half_day_warning:
                        ev["message"] = f"Half-day leave with {ts_hours}h exceeds {tol_hours}h threshold."
                        action = f"Half-day leave cannot exceed {tol_hours}h logged work."
                    else:
                        action = f"Full-day leave on {cur} conflicts with logged timesheet hours."

                    results.append(
                        RuleResult(
                            rule_id=self.rule_id,
                            rule_version=self.rule_version,
                            status=RuleOutcome.FAIL,
                            severity=severity,
                            evidence=ev,
                            policy_version=policy_version,
                            suggested_action=action,
                        )
                    )

                cur += timedelta(days=1)

            if not conflict_found:
                results.append(
                    RuleResult(
                        rule_id=self.rule_id,
                        rule_version=self.rule_version,
                        status=RuleOutcome.PASS,
                        severity=RuleSeverity.INFO,
                        evidence={
                            "record_id": leave_id,
                            "start_date": str(start_d),
                            "end_date": str(end_d),
                        },
                        policy_version=policy_version,
                    )
                )

        return results
