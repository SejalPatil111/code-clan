"""Advanced Academic Report Export Service (Parts 1, 2, 3 & 4).

Generates consistent, database-backed academic records and performance reports in:
- Excel (.xlsx): Multi-worksheet workbook with auto-filters, frozen headers,
  conditional formatting, borders, zebra rows, and native openpyxl BarCharts.
- CSV (.csv) & CSV Bundle (.zip via format='csv_zip'): UTF-8-BOM CSV with formula-injection
  sanitization; `csv_zip` packages one CSV file per worksheet into a single ZIP.
- PDF (.pdf): Printable Landscape A4 ReportLab document with page numbers & generation
  date footer, repeated headers across page breaks, XML-escaped text, and embedded charts.
- Word (.docx): Editable academic document with headings, summary tables, page breaks,
  and embedded charts.
"""
from __future__ import annotations

import csv
from datetime import datetime
import io
import re
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as _xml_escape
import zipfile

from PIL import Image, ImageDraw, ImageFont
from openpyxl import Workbook
from openpyxl.chart import BarChart as XLBarChart, Reference as XLReference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image as RLImage, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from docx import Document
from docx.shared import Inches, Pt, RGBColor

VALID_CATEGORIES = ("student_records", "class_records", "student_report", "class_report")
VALID_FORMATS = ("xlsx", "csv", "csv_zip", "pdf", "docx")

MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
    "csv_zip": "application/zip",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _fmt_dt(val: Any) -> str:
    if not val:
        return "—"
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    return str(val)[:16].replace("T", " ")


def _safe_slug(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "report").strip()).strip("_")
    return (slug[:48] or "report").lower()


def _safe_spreadsheet_cell(val: Any) -> Any:
    """Prevent CSV / Excel formula injection (DDE) on string cells while keeping numbers numeric."""
    if isinstance(val, str) and val and val[0] in _FORMULA_PREFIXES:
        return "'" + val
    return val


def _safe_pdf_text(val: Any) -> str:
    """Escape XML special characters (&, <, >) so ReportLab Paragraph never crashes."""
    return _xml_escape(str(val if val is not None else "—"))


# ---------------------------------------------------------------------------
# High-Resolution Pillow Bar Chart Renderer (for PDF & Word reports)
# ---------------------------------------------------------------------------

def _render_bar_chart_png(
    title: str,
    labels: List[str],
    values: List[float],
    *,
    bar_color: Tuple[int, int, int] = (79, 70, 229),
    width: int = 860,
    height: int = 300,
) -> bytes:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    draw.text((22, 12), title, fill=(15, 23, 42), font=font)
    left, top, right, bottom = 54, 42, width - 24, height - 48
    plot_w = right - left
    plot_h = bottom - top

    draw.rectangle([left, top, right, bottom], outline=(226, 232, 240), width=1)
    max_val = max(values) if values and max(values) > 0 else 1.0
    for step in range(5):
        y = bottom - int((step / 4.0) * plot_h)
        draw.line([(left, y), (right, y)], fill=(241, 245, 249), width=1)
        tick_val = round(max_val * (step / 4.0), 1)
        draw.text((8, y - 6), str(int(tick_val) if tick_val == int(tick_val) else tick_val), fill=(100, 116, 139), font=font)

    if not labels or not values:
        draw.text((left + 20, top + plot_h // 2), "No data in selected date range", fill=(100, 116, 139), font=font)
    else:
        n = min(len(labels), len(values))
        slot = plot_w / max(n, 1)
        bar_w = max(10, min(46, int(slot * 0.58)))
        for idx in range(n):
            v = max(0.0, float(values[idx] or 0.0))
            h = int((v / max_val) * (plot_h - 12))
            cx = int(left + (idx + 0.5) * slot)
            x0, x1 = cx - bar_w // 2, cx + bar_w // 2
            y0 = bottom - h
            draw.rectangle([x0, y0, x1, bottom], fill=bar_color)
            if v > 0:
                val_txt = str(int(v) if v == int(v) else round(v, 1))
                draw.text((max(left, cx - 10), max(top, y0 - 13)), val_txt, fill=(30, 41, 59), font=font)
            lbl = str(labels[idx])[:12]
            draw.text((max(left, cx - 24), bottom + 8), lbl, fill=(71, 85, 105), font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Section Builders for Advanced Class & Individual Student Report Data
# ---------------------------------------------------------------------------

def _build_class_workbook_spec(data: Dict[str, Any], include_charts: bool = True) -> Tuple[str, str, List[Tuple[str, str]], List[Dict[str, Any]], List[Tuple[str, bytes]]]:
    m = data["metadata"]
    ov = data["overview"]
    title = f"Overall Class Performance Report — {m['course_name']}"
    overview_sheet_name = "Class Overview"

    meta = [
        ("Institution", m["institution"]),
        ("Department", m["department"]),
        ("Course / Class", m["course_name"]),
        ("Academic Year / Division", f"{m['academic_year']} / {m['division']}"),
        ("Academic Session", m["academic_session"]),
        ("Report Type", "Overall Class Academic Performance Report"),
        ("Generated By", m["generated_by"]),
        ("Generated Date", m["generated_at"]),
        ("Selected Date Range", m["date_range"]),
        ("Total Students", str(ov["total_students"])),
        ("Total Coding Tests / Assignments / Practicals", f"{ov['total_coding_tests']} / {ov['total_assignments']} / {ov['total_practicals']}"),
        ("Overall Submission Percentage", f"{ov['overall_submission_pct']}%"),
        ("Average Class Performance (Weighted)", f"{ov['average_class_performance']}%"),
        ("Total XP Distributed", f"{ov['total_xp_distributed']} XP"),
        ("Total Penalties Recorded", str(ov["total_penalties"])),
        ("Top-Performing Students", "; ".join(ov["top_performers"]) or "None yet"),
        ("Students Requiring Attention", "; ".join(ov["students_requiring_attention"]) or "None flagged"),
        ("Progress Status Note", m["status_note"]),
    ]

    class_summary_rows = [
        ("Total Students", str(ov["total_students"])),
        ("Total Coding Tests / Assignments / Practicals", f"{ov['total_coding_tests']} / {ov['total_assignments']} / {ov['total_practicals']}"),
        ("Overall Submission Percentage", f"{ov['overall_submission_pct']}%"),
        ("Average Class Performance (Weighted)", f"{ov['average_class_performance']}%"),
        ("Total XP Distributed", f"{ov['total_xp_distributed']} XP"),
        ("Total Penalties Recorded", str(ov["total_penalties"])),
        ("Top-Performing Students", "; ".join(ov["top_performers"]) or "None yet"),
        ("Students Requiring Attention", "; ".join(ov["students_requiring_attention"]) or "None flagged"),
        ("Progress Status Note", m["status_note"]),
    ]

    sections: List[Dict[str, Any]] = [
        {
            "sheet": "Class Performance",
            "title": "Class Performance — Individual Student Performance",
            "status_col": 8,
            "pct_cols": [5, 7],
            "wrap_cols": [10, 11],
            "chart": {"title": "Student XP Comparison", "cat_col": 2, "val_col": 6},
            "headers": [
                "Roll Number",
                "Student Name",
                "Class-Division",
                "Total Marks Obtained / Maximum Marks",
                "Weighted Average Marks Percentage",
                "Total XP Earned",
                "Coding Accuracy",
                "Overall Academic Progress Status",
                "Performance Trend",
                "Strengths",
                "Areas for Improvement",
            ],
            "rows": [
                [
                    r.get("roll_number", "Unassigned"),
                    r["student_name"],
                    r.get("class_division") or f"{r['academic_year']} / {r['division']}",
                    r.get("marks_display") or f"{r.get('total_marks_obtained', 0)} / {r.get('total_max_marks', 0)}",
                    r["avg_academic_performance"],
                    r["total_xp"],
                    r.get("coding_accuracy", 0.0),
                    r["overall_academic_status"],
                    r.get("performance_trend", "Insufficient Data"),
                    r.get("strengths", "Building initial activity record"),
                    r.get("areas_for_improvement", "On track across assigned activities"),
                ]
                for r in data.get("student_rows", [])
            ],
            "summary_table": {
                "title": "Class Summary",
                "rows": class_summary_rows,
            },
        },
        {
            "sheet": "Detailed Activity Report",
            "title": "Detailed Activity Report (Coding Tests, Assignments & Practicals)",
            "headers": ["Roll Number", "Student Name", "Activity Name", "Activity Type", "Submission Status", "Marks", "Max Marks", "XP", "Submission Date"],
            "rows": [
                [
                    r.get("roll_number", "Unassigned"), r["student_name"], r["activity_name"], r["activity_type"],
                    r["status"], r["marks"], r["max_marks"], r["xp"], _fmt_dt(r["submitted_at"]),
                ]
                for r in data.get("detailed_activity_rows", [])
            ],
        },
        {
            "sheet": "Coding Test Summary",
            "title": "Student-Wise Coding Test Summary",
            "headers": ["Roll Number", "Student Name", "Test ID", "Coding Test Name", "Status", "Marks Obtained", "Max Marks", "Percentage (%)", "XP Earned", "Attempts", "Submission Date"],
            "rows": [
                [
                    r.get("roll_number", "Unassigned"), r["student_name"], r["test_id"], r["test_name"], r["status"],
                    r["marks_obtained"], r["max_marks"], r["percentage"], r["xp_earned"],
                    r["attempts"], _fmt_dt(r["submitted_at"]),
                ]
                for r in data.get("coding_test_rows", [])
            ],
        },
        {
            "sheet": "Assignment Summary",
            "title": "Assignment-Wise Student Submissions",
            "headers": ["Assignment ID", "Assignment Name", "Roll Number", "Student Name", "Deadline", "Submission Date", "Status", "Marks Obtained", "Max Marks", "Late"],
            "rows": [
                [
                    r["assignment_id"], r["assignment_name"], r.get("roll_number", "Unassigned"), r["student_name"], _fmt_dt(r["deadline"]),
                    _fmt_dt(r["submitted_at"]), r["status"], r["marks_obtained"], r["max_marks"], r["is_late"],
                ]
                for r in data.get("assignment_rows", [])
            ],
        },
        {
            "sheet": "Practical Summary",
            "title": "Practical-Wise Student Submissions",
            "headers": ["Practical #", "Practical Name", "Subject", "Roll Number", "Student Name", "Deadline", "Submission Date", "Status", "Marks Obtained", "Max Marks", "Teacher Remarks"],
            "rows": [
                [
                    r["practical_number"], r["practical_name"], r["subject"], r.get("roll_number", "Unassigned"), r["student_name"],
                    _fmt_dt(r["deadline"]), _fmt_dt(r["submitted_at"]), r["status"],
                    r["marks_obtained"], r["max_marks"], r["teacher_remarks"],
                ]
                for r in data.get("practical_rows", [])
            ],
        },
        {
            "sheet": "Penalty Summary",
            "title": "Class Penalty Summary",
            "headers": ["Penalty ID", "Student Name", "Activity", "Penalty Reason", "Penalty Type", "Penalty Date", "Marks Deducted", "XP Deduction", "Status", "Teacher Remarks"],
            "rows": [
                [
                    r["penalty_id"], r["student_name"], r["activity"], r["penalty_reason"],
                    r["penalty_type"], _fmt_dt(r["penalty_date"]), r["marks_deducted"],
                    r["xp_deduction"], r["excused_status"], r["teacher_remarks"],
                ]
                for r in data.get("penalty_rows", [])
            ],
        },
        {
            "sheet": "Leaderboard",
            "title": "Class Leaderboard",
            "status_col": 8,
            "chart": {"title": "Leaderboard XP", "cat_col": 2, "val_col": 4},
            "headers": ["Rank", "Student Name", "Email", "XP Earned", "Problems Solved", "Coding Performance (%)", "Academic Completion (%)", "Overall Academic Status"],
            "rows": [
                [
                    r["rank"], r["student_name"], r["email"], r["xp_earned"], r["problems_solved"],
                    r["coding_performance_pct"], r["academic_completion_pct"], r["status"],
                ]
                for r in data.get("leaderboard_rows", [])
            ],
        },
        {
            "sheet": "Missing Submissions",
            "title": "Missing & Late Submissions Tracker",
            "headers": ["Category", "Roll Number", "Student Name", "Email", "Activity", "Deadline", "Current Status"],
            "rows": [
                [
                    r["category"], r.get("roll_number", "Unassigned"), r["student_name"], r["email"], r["activity"],
                    _fmt_dt(r["deadline"]), r["status"],
                ]
                for r in data.get("missing_submissions", [])
            ],
        },
    ]

    charts: List[Tuple[str, bytes]] = []
    if include_charts:
        xpd = data.get("xp_distribution", [])
        charts.append((
            "Class XP Distribution",
            _render_bar_chart_png("Class XP Distribution (Students)", [b["label"] for b in xpd], [b["count"] for b in xpd], bar_color=(79, 70, 229)),
        ))
        wk = data.get("weekly_progress", [])[-8:]
        charts.append((
            "Weekly Class Submissions Trend",
            _render_bar_chart_png("Weekly Class Submissions", [w["label"] for w in wk], [w["submissions"] for w in wk], bar_color=(14, 165, 233)),
        ))
        pdist = data.get("penalty_distribution", [])
        if pdist:
            charts.append((
                "Penalty Distribution",
                _render_bar_chart_png("Penalty Distribution", [p["label"] for p in pdist], [p["count"] for p in pdist], bar_color=(239, 68, 68)),
            ))

    return title, overview_sheet_name, meta, sections, charts


def _build_student_workbook_spec(data: Dict[str, Any], include_charts: bool = True) -> Tuple[str, str, List[Tuple[str, str]], List[Dict[str, Any]], List[Tuple[str, bytes]]]:
    p = data["profile"]
    s = data["summary"]
    title = f"Individual Student Detailed Performance Report — {p['student_name']}"
    overview_sheet_name = "Student Summary"

    meta = [
        ("Institution", p["institution"]),
        ("Student Name", p["student_name"]),
        ("Roll Number / Student ID", f"{p['roll_number']} / {p['student_id']}"),
        ("Email", p["email"]),
        ("Department", p["department"]),
        ("Academic Year / Division", f"{p['academic_year']} / {p['division']}"),
        ("Course / Class", p["course_name"]),
        ("Academic Session", p["academic_session"]),
        ("Generated By", p["generated_by"]),
        ("Report Generation Date", p["generated_at"]),
        ("Selected Date Range", p["date_range"]),
        ("Total Assigned / Completed / Pending Activities", f"{s['total_assigned_activities']} / {s['completed_activities']} / {s['pending_activities']} ({s['completion_pct']}%)"),
        ("Total Marks Obtained / Maximum Marks", f"{s['total_marks_obtained']} / {s['total_max_marks']}"),
        ("Weighted Average Marks Percentage", f"{s['weighted_avg_marks_pct']}%"),
        ("Total XP Earned (Net / Deducted)", f"{s['total_xp_earned']} XP (-{s['xp_deducted']} XP deducted)"),
        ("Coding Accuracy / Current Streak", f"{s['coding_accuracy']}% / {s['current_streak']} day(s)"),
        ("Penalties (Total / Excused / Non-Excused)", f"{s['total_penalties']} / {s['excused_penalties']} / {s['non_excused_penalties']}"),
        ("Overall Academic Progress Status", f"{s['academic_status']} (Progress category, not university grade)"),
        ("Performance Trend", s["performance_trend"]),
        ("Strengths", ", ".join(s["strengths"]) or "None identified yet"),
        ("Areas for Improvement", ", ".join(s["weaknesses"]) or "None flagged"),
    ]

    sections: List[Dict[str, Any]] = [
        {
            "sheet": "Coding Test Performance",
            "title": "Coding Test Detailed History",
            "headers": [
                "Coding Test Name", "Test ID", "Assigned Date", "Test Start Date", "Test Deadline",
                "Submission Date", "Attempted", "Submission Status", "Marks Obtained", "Maximum Marks",
                "Percentage Obtained", "XP Earned", "Number of Attempts", "Average Performance",
                "Penalty Received", "Penalty Reason", "Excused / Non-Excused Status", "Teacher Feedback",
            ],
            "rows": [
                [
                    r["test_name"], r["test_id"], _fmt_dt(r["assigned_date"]), _fmt_dt(r["start_date"]),
                    _fmt_dt(r["deadline"]), _fmt_dt(r["submission_date"]), r["attempted"],
                    r["submission_status"], r["marks_obtained"], r["max_marks"], r["percentage"],
                    r["xp_earned"], r["attempts"], r["avg_performance"], r["penalty_received"],
                    r["penalty_reason"], r["excused_status"], r["teacher_feedback"],
                ]
                for r in data.get("coding_tests", [])
            ],
        },
        {
            "sheet": "Assignment Performance",
            "title": "Assignment Performance History",
            "headers": [
                "Assignment Name", "Assignment ID", "Assigned Date", "Deadline", "Submission Date",
                "Submission Status", "Marks Obtained", "Maximum Marks", "XP Earned",
                "Late Submission Status", "Teacher Feedback",
            ],
            "rows": [
                [
                    r["assignment_name"], r["assignment_id"], _fmt_dt(r["assigned_date"]),
                    _fmt_dt(r["deadline"]), _fmt_dt(r["submission_date"]), r["submission_status"],
                    r["marks_obtained"], r["max_marks"], r["xp_earned"], r["late_status"],
                    r["teacher_feedback"],
                ]
                for r in data.get("assignments", [])
            ],
        },
        {
            "sheet": "Practical Performance",
            "title": "Academic Practical Performance History",
            "headers": [
                "Practical Number", "Practical Name", "Assigned Date", "Submission Deadline",
                "Submission Date", "Submission Status", "Marks Obtained", "Maximum Marks",
                "XP Earned", "Late Submission Status", "Teacher Remarks",
            ],
            "rows": [
                [
                    r["practical_number"], r["practical_name"], _fmt_dt(r["assigned_date"]),
                    _fmt_dt(r["deadline"]), _fmt_dt(r["submission_date"]), r["submission_status"],
                    r["marks_obtained"], r["max_marks"], r["xp_earned"], r["late_status"],
                    r["teacher_remarks"],
                ]
                for r in data.get("practicals", [])
            ],
        },
        {
            "sheet": "Penalty History",
            "title": "Complete Penalty History",
            "headers": ["Penalty ID", "Date", "Activity", "Reason", "Marks Deducted", "XP Deducted", "Penalty Status", "Excuse Date", "Teacher Remarks"],
            "rows": [
                [
                    r["penalty_id"], _fmt_dt(r["date"]), r["activity"], r["reason"],
                    r["marks_deducted"], r["xp_deducted"], r["penalty_status"],
                    _fmt_dt(r["excuse_date"]), r["teacher_remarks"],
                ]
                for r in data.get("penalties", [])
            ],
        },
        {
            "sheet": "Topic & Trend Analysis",
            "title": "Topic-Wise Performance",
            "chart": {"title": "Topic Accuracy (%)", "cat_col": 1, "val_col": 6},
            "headers": ["Topic", "Problems Attempted", "Problems Solved", "Submissions", "Accepted", "Accuracy (%)", "Average Score"],
            "rows": [
                [t["topic"], t["problems_attempted"], t["problems_solved"], t["submissions"], t["accepted"], t["accuracy"], t["avg_score"]]
                for t in data.get("topic_performance", [])
            ],
        },
    ]

    charts: List[Tuple[str, bytes]] = []
    if include_charts:
        wk = data.get("weekly_progress", [])[-8:]
        charts.append((
            "Weekly Submissions Progress",
            _render_bar_chart_png("Weekly Submissions Progress", [w["label"] for w in wk], [w["submissions"] for w in wk], bar_color=(79, 70, 229)),
        ))
        mo = data.get("monthly_progress", [])[-6:]
        charts.append((
            "Monthly Problems Solved",
            _render_bar_chart_png("Monthly Problems Solved", [m["label"] for m in mo], [m["problems_solved"] for m in mo], bar_color=(16, 185, 129)),
        ))

    return title, overview_sheet_name, meta, sections, charts


# ---------------------------------------------------------------------------
# Format Serializers: XLSX (with Native Charts & Conditional Formatting),
# CSV, CSV-ZIP, PDF (Landscape A4 + Page Numbers), DOCX (with Page Breaks)
# ---------------------------------------------------------------------------

def _export_xlsx(
    title: str,
    meta: List[Tuple[str, str]],
    sections: List[Dict[str, Any]],
    *,
    overview_sheet_name: str = "Summary",
    include_charts: bool = True,
) -> bytes:
    wb = Workbook()
    # If the primary section has a summary_table (Class Performance report), make it Sheet 1 (active)
    # so Excel & Google Sheets open directly on the student-wise performance table + Class Summary!
    has_primary_student_sheet = bool(sections and sections[0].get("summary_table"))

    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    meta_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=10.5)
    title_font = Font(bold=True, color="0F172A", size=14)
    label_font = Font(bold=True, color="1E293B", size=10)

    good_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    good_font = Font(bold=True, color="166534")
    warn_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    warn_font = Font(bold=True, color="92400E")
    bad_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    bad_font = Font(bold=True, color="991B1B")

    if not has_primary_student_sheet:
        ws_sum = wb.active
        ws_sum.title = overview_sheet_name[:31]
        ws_sum["A1"] = _safe_spreadsheet_cell(title)
        ws_sum["A1"].font = title_font
        ws_sum.merge_cells("A1:B1")
        ws_sum.row_dimensions[1].height = 24

        for row_idx, (k, v) in enumerate(meta, start=3):
            c1 = ws_sum.cell(row=row_idx, column=1, value=_safe_spreadsheet_cell(k))
            c2 = ws_sum.cell(row=row_idx, column=2, value=_safe_spreadsheet_cell(v))
            c1.font = label_font
            c1.fill = meta_fill
            c1.border = border
            c2.border = border
            c1.alignment = Alignment(vertical="center")
            c2.alignment = Alignment(vertical="center", wrap_text=True)
        ws_sum.column_dimensions["A"].width = 40
        ws_sum.column_dimensions["B"].width = 66

    for sec_idx, sec in enumerate(sections):
        if has_primary_student_sheet and sec_idx == 0:
            ws = wb.active
            ws.title = sec["sheet"][:31]
        else:
            ws = wb.create_sheet(title=sec["sheet"][:31])
        headers = sec["headers"]
        rows = sec["rows"]
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=_safe_spreadsheet_cell(h))
            cell.fill = header_fill
            cell.font = header_font
            cell.border = border
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 24
        ws.freeze_panes = "A2"

        pct_cols = set(sec.get("pct_cols") or [])
        wrap_cols = set(sec.get("wrap_cols") or [])
        for r_idx, row in enumerate(rows, start=2):
            is_zebra = (r_idx % 2 == 1)
            for c_idx, val in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx, value=_safe_spreadsheet_cell(val))
                cell.border = border
                if is_zebra:
                    cell.fill = zebra_fill
                cell.alignment = Alignment(vertical="center", wrap_text=(c_idx in wrap_cols))
                if c_idx in pct_cols and isinstance(val, (int, float)):
                    cell.number_format = '0.0"%"'

        if headers:
            last_col = get_column_letter(len(headers))
            last_row = max(1, len(rows) + 1)
            ws.auto_filter.ref = f"A1:{last_col}{last_row}"

        # Conditional formatting on academic status column if present
        st_col = sec.get("status_col")
        if st_col and rows:
            col_l = get_column_letter(st_col)
            rng = f"{col_l}2:{col_l}{len(rows) + 1}"
            for lbl in ("Excellent", "Excellent Performance", "Good", "Good Performance"):
                ws.conditional_formatting.add(
                    rng, CellIsRule(operator="equal", formula=[f'"{lbl}"'], fill=good_fill, font=good_font)
                )
            for lbl in ("Average", "Average Performance"):
                ws.conditional_formatting.add(
                    rng, CellIsRule(operator="equal", formula=[f'"{lbl}"'], fill=warn_fill, font=warn_font)
                )
            for lbl in ("Needs Improvement", "Incomplete Academic Activities"):
                ws.conditional_formatting.add(
                    rng, CellIsRule(operator="equal", formula=[f'"{lbl}"'], fill=bad_fill, font=bad_font)
                )

        for col_idx, h in enumerate(headers, start=1):
            max_len = max([len(str(h))] + [len(str(r[col_idx - 1])) for r in rows[:200] if col_idx - 1 < len(r)])
            cap = 48 if col_idx in wrap_cols else 40
            ws.column_dimensions[get_column_letter(col_idx)].width = min(cap, max(12, max_len + 4))

        next_row = len(rows) + 3
        summary_tbl = sec.get("summary_table")
        if summary_tbl:
            st_title = ws.cell(row=next_row, column=1, value=_safe_spreadsheet_cell(summary_tbl["title"]))
            st_title.font = title_font
            next_row += 1
            for h_col, h_txt in ((1, "Metric"), (2, "Value")):
                hc = ws.cell(row=next_row, column=h_col, value=h_txt)
                hc.fill = header_fill
                hc.font = header_font
                hc.border = border
                hc.alignment = Alignment(vertical="center")
            next_row += 1
            for m_key, m_val in summary_tbl["rows"]:
                c1 = ws.cell(row=next_row, column=1, value=_safe_spreadsheet_cell(m_key))
                c2 = ws.cell(row=next_row, column=2, value=_safe_spreadsheet_cell(m_val))
                c1.font = label_font
                c1.fill = meta_fill
                c1.border = border
                c2.border = border
                c1.alignment = Alignment(vertical="center", wrap_text=True)
                c2.alignment = Alignment(vertical="center", wrap_text=True)
                next_row += 1
            ws.column_dimensions["A"].width = max(ws.column_dimensions["A"].width or 20, 42)
            ws.column_dimensions["B"].width = max(ws.column_dimensions["B"].width or 20, 48)
            next_row += 2

        # Native Excel BarChart when requested and numeric rows exist
        chart_cfg = sec.get("chart")
        if include_charts and chart_cfg and len(rows) >= 1:
            max_chart_rows = min(len(rows) + 1, 26)
            chart = XLBarChart()
            chart.type = "col"
            chart.title = chart_cfg["title"]
            chart.legend = None
            data_ref = XLReference(ws, min_col=chart_cfg["val_col"], min_row=1, max_row=max_chart_rows)
            cats_ref = XLReference(ws, min_col=chart_cfg["cat_col"], min_row=2, max_row=max_chart_rows)
            chart.add_data(data_ref, titles_from_data=True)
            chart.set_categories(cats_ref)
            chart.width = 16
            chart.height = 9
            ws.add_chart(chart, f"A{next_row}")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _export_csv(title: str, meta: List[Tuple[str, str]], sections: List[Dict[str, Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([_safe_spreadsheet_cell(title)])
    for k, v in meta:
        writer.writerow([_safe_spreadsheet_cell(k), _safe_spreadsheet_cell(v)])
    writer.writerow([])
    for sec in sections:
        writer.writerow([_safe_spreadsheet_cell(sec["title"])])
        writer.writerow([_safe_spreadsheet_cell(h) for h in sec["headers"]])
        for row in sec["rows"]:
            writer.writerow([_safe_spreadsheet_cell(v) for v in row])
        writer.writerow([])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def _export_csv_zip(title: str, meta: List[Tuple[str, str]], sections: List[Dict[str, Any]]) -> bytes:
    """Package each report section as its own UTF-8-BOM CSV file inside a ZIP archive."""
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 00_overview.csv
        s_out = io.StringIO()
        w = csv.writer(s_out)
        w.writerow([_safe_spreadsheet_cell(title)])
        for k, v in meta:
            w.writerow([_safe_spreadsheet_cell(k), _safe_spreadsheet_cell(v)])
        zf.writestr("00_overview.csv", ("\ufeff" + s_out.getvalue()).encode("utf-8"))

        for idx, sec in enumerate(sections, start=1):
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow([_safe_spreadsheet_cell(h) for h in sec["headers"]])
            for row in sec["rows"]:
                w.writerow([_safe_spreadsheet_cell(v) for v in row])
            fname = f"{idx:02d}_{_safe_slug(sec['sheet'])}.csv"
            zf.writestr(fname, ("\ufeff" + buf.getvalue()).encode("utf-8"))
    return zbuf.getvalue()


def _export_pdf(
    title: str,
    meta: List[Tuple[str, str]],
    sections: List[Dict[str, Any]],
    charts: List[Tuple[str, bytes]],
) -> bytes:
    buf = io.BytesIO()
    page_size = landscape(A4)
    gen_stamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")

    def _draw_footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(1.2 * cm, 0.8 * cm, f"CodeClan Academic Report · Generated {gen_stamp}")
        canvas.drawRightString(page_size[0] - 1.2 * cm, 0.8 * cm, f"Page {doc_obj.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf,
        pagesize=page_size,
        leftMargin=1.2 * cm,
        rightMargin=1.2 * cm,
        topMargin=1.3 * cm,
        bottomMargin=1.5 * cm,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CC_Title", parent=styles["Heading1"], fontSize=14, textColor=colors.HexColor("#0f172a"), spaceAfter=8
    )
    h2_style = ParagraphStyle(
        "CC_H2", parent=styles["Heading2"], fontSize=11, textColor=colors.HexColor("#1e293b"), spaceBefore=10, spaceAfter=5
    )
    cell_style = ParagraphStyle("CC_Cell", parent=styles["Normal"], fontSize=7, leading=8.8)

    story: List[Any] = [Paragraph(_safe_pdf_text(title), title_style)]

    meta_rows = [[Paragraph(f"<b>{_safe_pdf_text(k)}</b>", cell_style), Paragraph(_safe_pdf_text(v), cell_style)] for k, v in meta]
    t_meta = Table(meta_rows, colWidths=[7.5 * cm, 19.5 * cm])
    t_meta.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(t_meta)
    story.append(Spacer(1, 8))

    for chart_title, png_bytes in charts:
        story.append(Paragraph(_safe_pdf_text(chart_title), h2_style))
        story.append(RLImage(io.BytesIO(png_bytes), width=22.0 * cm, height=7.6 * cm))
        story.append(Spacer(1, 6))

    avail_w = 27.0 * cm
    for sec in sections:
        story.append(PageBreak())
        story.append(Paragraph(_safe_pdf_text(sec["title"]), h2_style))
        headers = sec["headers"]
        rows = sec["rows"]
        if not rows:
            story.append(Paragraph("No records available for the selected filters.", cell_style))
            continue

        # Landscape A4 comfortably fits up to 14 columns; split very wide 25-col sheets cleanly
        chunk_size = 13
        for col_start in range(0, len(headers), chunk_size):
            col_end = min(len(headers), col_start + chunk_size)
            if col_start > 0:
                story.append(Spacer(1, 6))
                story.append(Paragraph(_safe_pdf_text(f"{sec['title']} (continued)"), h2_style))
            # Always keep the first identifier/name column in continuation chunks
            col_indices = list(range(col_start, col_end))
            if col_start > 0 and 1 < len(headers) and 1 not in col_indices:
                col_indices = [1] + col_indices
            sub_headers = [headers[i] for i in col_indices]
            table_data = [[Paragraph(f"<b>{_safe_pdf_text(h)}</b>", cell_style) for h in sub_headers]]
            for r in rows[:300]:
                table_data.append([Paragraph(_safe_pdf_text(r[i] if i < len(r) else "—"), cell_style) for i in col_indices])

            col_w = avail_w / len(sub_headers)
            tbl = Table(table_data, colWidths=[col_w] * len(sub_headers), repeatRows=1)
            tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 3),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ]
                )
            )
            story.append(tbl)

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buf.getvalue()


def _export_docx(
    title: str,
    meta: List[Tuple[str, str]],
    sections: List[Dict[str, Any]],
    charts: List[Tuple[str, bytes]],
) -> bytes:
    doc = Document()
    h = doc.add_heading(title, level=1)
    if h.runs:
        h.runs[0].font.color.rgb = RGBColor(15, 23, 42)

    t_meta = doc.add_table(rows=len(meta), cols=2)
    t_meta.style = "Light Grid Accent 1"
    for idx, (k, v) in enumerate(meta):
        row_cells = t_meta.rows[idx].cells
        row_cells[0].text = str(k)
        row_cells[1].text = str(v)

    for chart_title, png_bytes in charts:
        doc.add_heading(chart_title, level=2)
        doc.add_picture(io.BytesIO(png_bytes), width=Inches(6.3))

    for sec in sections:
        doc.add_page_break()
        doc.add_heading(sec["title"], level=2)
        headers = sec["headers"]
        rows = sec["rows"]
        if not rows:
            doc.add_paragraph("No records available for the selected filters.")
            continue
        max_cols = min(len(headers), 12)
        tbl = doc.add_table(rows=1 + min(len(rows), 250), cols=max_cols)
        tbl.style = "Light Grid Accent 1"
        hdr_cells = tbl.rows[0].cells
        for c_idx, h_txt in enumerate(headers[:max_cols]):
            hdr_cells[c_idx].text = str(h_txt)
            for p in hdr_cells[c_idx].paragraphs:
                for run in p.runs:
                    run.bold = True
                    run.font.size = Pt(8)
        for r_idx, r in enumerate(rows[:250], start=1):
            cells = tbl.rows[r_idx].cells
            for c_idx, val in enumerate(r[:max_cols]):
                cells[c_idx].text = str(val if val is not None else "—")
                for p in cells[c_idx].paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(7.5)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def generate_export_file(
    *,
    category: str,
    fmt: str,
    analytics_data: Dict[str, Any],
    include_charts: bool = True,
) -> Tuple[bytes, str, str]:
    """
    Build the requested export file from advanced report data (or legacy analytics_data).
    Returns (file_bytes, media_type, suggested_filename).
    """
    if category not in VALID_CATEGORIES:
        raise ValueError(f"Unsupported report category '{category}'.")
    if fmt not in VALID_FORMATS:
        raise ValueError(f"Unsupported export format '{fmt}'.")

    is_report = category in ("student_report", "class_report")
    use_charts = include_charts and is_report
    course = analytics_data.get("course")
    c_slug = f"_{_safe_slug(course['name'])}" if course else ""

    if analytics_data.get("kind") == "student":
        title, overview_sheet, meta, sections, charts = _build_student_workbook_spec(
            analytics_data, include_charts=use_charts
        )
        base_name = f"codeclan_{category}{c_slug}_{_safe_slug(analytics_data['student']['name'])}"
    else:
        title, overview_sheet, meta, sections, charts = _build_class_workbook_spec(
            analytics_data, include_charts=use_charts
        )
        base_name = f"codeclan_{category}{c_slug}"

    stamp = datetime.utcnow().strftime("%Y%m%d")
    ext = "zip" if fmt == "csv_zip" else fmt
    filename = f"{base_name}_{stamp}.{ext}"

    if fmt == "xlsx":
        payload = _export_xlsx(title, meta, sections, overview_sheet_name=overview_sheet, include_charts=use_charts)
    elif fmt == "csv":
        payload = _export_csv(title, meta, sections)
    elif fmt == "csv_zip":
        payload = _export_csv_zip(title, meta, sections)
    elif fmt == "pdf":
        payload = _export_pdf(title, meta, sections, charts)
    else:
        payload = _export_docx(title, meta, sections, charts)

    return payload, MEDIA_TYPES[fmt], filename
