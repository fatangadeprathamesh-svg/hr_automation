import os
import json
import hashlib
from typing import Dict, Any
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    HRFlowable,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle


class ClosePackGenerator:
    """
    Generates a dual JSON and PDF Pre-Payroll Gate Pack from the exact same
    frozen close payload:
      - Ready Employees (0 open blockers, included in payroll batch)
      - Held Employees (separate section listing blocking reasons & money at risk)
      - Cryptographic SHA-256 checksum binding both outputs
    """

    @staticmethod
    def build_and_write_dual_pack(
        pack_payload: Dict[str, Any],
        output_dir: str,
        filename_base: str,
    ) -> Dict[str, str]:
        os.makedirs(output_dir, exist_ok=True)
        canonical_str = json.dumps(pack_payload, sort_keys=True, default=str)
        pack_sha256 = hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

        full_payload = dict(pack_payload)
        full_payload["pack_sha256"] = pack_sha256

        json_path = os.path.join(output_dir, f"{filename_base}.json")
        pdf_path = os.path.join(output_dir, f"{filename_base}.pdf")

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(full_payload, f, indent=2, default=str)

        ClosePackGenerator._generate_pdf(full_payload, pack_sha256, pdf_path)

        return {
            "pack_json_uri": json_path,
            "pack_pdf_uri": pdf_path,
            "pack_sha256": pack_sha256,
        }

    @staticmethod
    def _generate_pdf(payload: Dict[str, Any], pack_sha256: str, output_path: str) -> None:
        doc = SimpleDocTemplate(
            output_path,
            pagesize=letter,
            rightMargin=36,
            leftMargin=36,
            topMargin=36,
            bottomMargin=36,
        )
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "CloseTitle",
            parent=styles["Heading1"],
            fontSize=16,
            leading=20,
            textColor=colors.HexColor("#0f172a"),
            fontName="Helvetica-Bold",
        )
        section_style = ParagraphStyle(
            "CloseSection",
            parent=styles["Heading2"],
            fontSize=11,
            leading=15,
            textColor=colors.HexColor("#0369a1"),
            fontName="Helvetica-Bold",
            spaceBefore=10,
            spaceAfter=4,
        )
        normal_style = ParagraphStyle(
            "CloseNormal",
            parent=styles["Normal"],
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#334155"),
        )

        elements = [
            Paragraph("Autonomous Month-End Close — Pre-Payroll Gate Pack", title_style),
            Paragraph(
                f"Period: <b>{payload.get('period')}</b> &nbsp;|&nbsp; Close Run: <b>{payload.get('close_run_id')}</b> &nbsp;|&nbsp; Generated: {payload.get('generated_at')}",
                normal_style,
            ),
            Spacer(1, 8),
            HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#0284c7"), spaceAfter=10),
        ]

        summary = payload.get("summary", {})
        meta_rows = [
            ["Total Employees", str(payload.get("total_employees", 0)), "Ready for Payroll", str(payload.get("ready_count", 0))],
            ["Held (Blocked)", str(payload.get("held_count", 0)), "Exceptions Found", str(summary.get("exceptions_found", 0))],
            ["Auto-Resolved", f"{summary.get('auto_resolved_count', 0)} ({summary.get('auto_resolved_pct', 0)}%)", "Decisions Needed", str(summary.get("decisions_needed_count", 0))],
        ]
        t_meta = Table(meta_rows, colWidths=[115, 145, 115, 155])
        t_meta.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
            ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
            ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        elements.extend([t_meta, Spacer(1, 10)])

        # 1. Ready Employees section (included in payroll export)
        elements.append(Paragraph(f"1. Payroll-Ready Employees ({payload.get('ready_count', 0)})", section_style))
        ready_list = payload.get("ready_employees", [])
        ready_rows = [["Employee ID", "Full Name", "Department", "Status"]]
        if not ready_list:
            ready_rows.append(["None", "No employees ready", "-", "HELD"])
        else:
            for item in ready_list[:150]:
                ready_rows.append([
                    str(item.get("employee_id", "")),
                    Paragraph(str(item.get("full_name", "")), normal_style),
                    Paragraph(str(item.get("department", "") or "-"), normal_style),
                    "READY",
                ])
            if len(ready_list) > 150:
                ready_rows.append(["...", f"+ {len(ready_list) - 150} additional ready employees (see JSON)", "-", "READY"])

        t_ready = Table(ready_rows, colWidths=[90, 210, 140, 90])
        t_ready.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#059669")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f0fdf4")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        elements.extend([t_ready, Spacer(1, 12)])

        # 2. Held Employees section (carved out of payroll export)
        elements.append(Paragraph(f"2. Held Employees & Blocking Reasons ({payload.get('held_count', 0)})", section_style))
        held_list = payload.get("held_items", [])
        held_rows = [["Employee ID", "Full Name", "Blockers", "Blocking Reasons"]]
        if not held_list:
            held_rows.append(["None", "Zero employees held", "0", "All active employees cleared pre-payroll gate."])
        else:
            for item in held_list[:150]:
                reasons_str = "; ".join(item.get("reasons", [])) or ", ".join(item.get("blocking_rules", []))
                held_rows.append([
                    str(item.get("employee_id", "")),
                    Paragraph(str(item.get("full_name", "")), normal_style),
                    str(item.get("blockers_count", 0)),
                    Paragraph(reasons_str[:260], normal_style),
                ])
            if len(held_list) > 150:
                held_rows.append(["...", f"+ {len(held_list) - 150} additional held employees (see JSON)", "-", "See full JSON pack"])

        t_held = Table(held_rows, colWidths=[85, 130, 55, 260])
        t_held.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dc2626")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fef2f2")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        elements.extend([t_held, Spacer(1, 14)])

        elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#94a3b8"), spaceAfter=6))
        elements.append(Paragraph(f"<b>Pack SHA-256 Signature:</b> <font face='Courier'>{pack_sha256}</font>", normal_style))
        elements.append(Paragraph("Dual PDF & JSON Pre-Payroll Gate Pack generated deterministically from the identical payload.", normal_style))

        doc.build(elements)
