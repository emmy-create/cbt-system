"""Excel results export and Admin report export for the CBT System.

Implements the Version 1.3 Fix 3 workbook layouts:
- Single assessment: sheets "Results" and "Summary".
- Combined course export: one sheet per assessment, "Combined", and "Summary".
- Admin report export: summary rows of courses and assessments (no questions).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
import re
from typing import Any
from urllib.parse import quote

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
BLOCK_HEADER_FILL = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
BLOCK_HEADER_FONT = Font(bold=True, color="0F172A", size=11)
TOTAL_FILL = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
TOTAL_FONT = Font(bold=True, color="0F172A", size=11)
ABSENT_FONT = Font(italic=True, color="64748B")
PASSED_FONT = Font(bold=True, color="15803D")
FAILED_FONT = Font(bold=True, color="B91C1C")
MUTED_FONT = Font(italic=True, color="64748B")

_INVALID_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_CA_TYPES = {"CA", "QUIZ", "ASSIGNMENT"}
_SUBMITTED_STATUSES = {"submitted", "auto_submitted"}

RESULT_COLUMNS = [
    "Rank",
    "Matric Number",
    "Full Name",
    "Department",
    "Score",
    "Out Of",
    "Percentage (%)",
    "Grade",
    "Passed",
    "Status",
    "Submitted At",
]

DEFAULT_GRADE_SCALE: list[dict[str, Any]] = [
    {"grade": "A", "min_percentage": 70},
    {"grade": "B", "min_percentage": 60},
    {"grade": "C", "min_percentage": 50},
    {"grade": "D", "min_percentage": 40},
    {"grade": "F", "min_percentage": 0},
]


def compute_grade(
    percentage: float,
    grade_scale: list[dict[str, Any]] | None = None,
) -> str:
    """Map a percentage score to a letter grade using the configured grade scale."""
    scale = grade_scale if grade_scale else DEFAULT_GRADE_SCALE
    ordered = sorted(
        scale,
        key=lambda item: float(item.get("min_percentage", 0)),
        reverse=True,
    )
    for entry in ordered:
        if percentage >= float(entry.get("min_percentage", 0)):
            return str(entry.get("grade", "F"))
    return "F"


def format_local_datetime(dt: datetime | None) -> str | None:
    """Format a datetime as local YYYY-MM-DD HH:MM (assuming naive timestamps are UTC)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M")


def _sanitize_filename_part(value: str) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("", value or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    return cleaned


def build_export_filename(
    course_code: str,
    course_title: str,
    exam_types: list[str],
) -> str:
    """Build export .xlsx filename per v1.3 Fix 3 rules."""
    has_ca = False
    has_exam = False
    for raw_type in exam_types:
        t = (raw_type or "").strip().upper()
        if t == "EXAM":
            has_exam = True
        elif t in _CA_TYPES:
            has_ca = True
        else:
            has_ca = True

    if has_ca and has_exam:
        suffix = "CA & EXAM"
    elif has_exam:
        suffix = "EXAM"
    else:
        suffix = "CA"

    code = _sanitize_filename_part(course_code) or "COURSE"
    title = _sanitize_filename_part(course_title) or "Results"
    return f"{code} - {title} - {suffix}.xlsx"


def build_content_disposition(filename: str) -> str:
    """Return an RFC 5987 Content-Disposition header safe for browsers and Electron."""
    ascii_fallback = (
        filename.encode("ascii", "ignore").decode("ascii").replace('"', "").strip()
        or "results.xlsx"
    )
    utf8_encoded = quote(filename, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_encoded}'


@dataclass(frozen=True)
class ExportStudentRow:
    """Single student result row for an exam export."""

    matric_number: str
    full_name: str
    department: str | None
    level: int | None
    wrote_exam: bool
    score: float | None
    percentage: float | None
    grade: str | None
    result_status: str  # "PASSED", "FAILED", "ABSENT", or unfinished label
    submitted_at: str | None  # local YYYY-MM-DD HH:MM for submitted rows
    attempt_status: str = "ABSENT"  # "submitted", "auto_submitted", "in_progress", "paused", "ABSENT"
    submitted_sort_key: str = ""  # sortable ISO timestamp for tie-breaking


@dataclass(frozen=True)
class ExportExamBlock:
    """Exam metadata and student rows for export."""

    exam_id: int
    title: str
    exam_type: str
    total_marks: float
    pass_mark: float
    rows: list[ExportStudentRow]


def _is_submitted(row: ExportStudentRow) -> bool:
    return row.wrote_exam and row.attempt_status.lower() in _SUBMITTED_STATUSES


def _is_absent(row: ExportStudentRow) -> bool:
    return not row.wrote_exam and row.attempt_status.upper() == "ABSENT"


def order_rows_absentees_last(rows: list[ExportStudentRow]) -> list[ExportStudentRow]:
    """Order submitted rows by score desc then submit time asc, unfinished next, absentees last."""
    submitted = sorted(
        (r for r in rows if _is_submitted(r)),
        key=lambda r: (
            -(r.score if r.score is not None else 0.0),
            r.submitted_sort_key or r.submitted_at or "9999-99-99",
            r.matric_number,
        ),
    )
    unfinished = sorted(
        (r for r in rows if not _is_submitted(r) and not _is_absent(r)),
        key=lambda r: (r.matric_number, r.full_name),
    )
    absent = sorted(
        (r for r in rows if _is_absent(r)),
        key=lambda r: (r.matric_number, r.full_name),
    )
    return submitted + unfinished + absent


def _safe_sheet_title(raw: str, used: set[str]) -> str:
    cleaned = _INVALID_SHEET_CHARS.sub("-", raw or "").strip() or "Exam"
    cleaned = cleaned.strip("'") or "Exam"
    base = cleaned[:31]
    candidate = base
    idx = 2
    while candidate.lower() in {u.lower() for u in used}:
        suffix = f" ({idx})"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        idx += 1
    used.add(candidate)
    return candidate


def _auto_fit_columns(ws) -> None:
    for col_idx in range(1, ws.max_column + 1):
        max_len = 0
        for row in ws.iter_rows(min_col=col_idx, max_col=col_idx, values_only=True):
            val = row[0]
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 42)


def _style_header_row(ws, row_idx: int, col_count: int, center_cols: set[int] | None = None) -> None:
    for col_idx in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        horiz = "center" if (center_cols and col_idx in center_cols) else "left"
        cell.alignment = Alignment(horizontal=horiz, vertical="center")


def _write_results_sheet(ws, exam: ExportExamBlock) -> None:
    """Write the exact 11-column Results sheet for a single assessment."""
    ordered = order_rows_absentees_last(exam.rows)
    ws.append(RESULT_COLUMNS)
    _style_header_row(ws, 1, len(RESULT_COLUMNS), center_cols={1, 5, 6, 7, 8, 9, 10, 11})

    out_of = float(exam.total_marks)
    rank = 0
    for row in ordered:
        if _is_submitted(row):
            rank += 1
            score_val = float(row.score if row.score is not None else 0.0)
            pct_val = round(float(row.percentage if row.percentage is not None else (score_val / out_of * 100.0 if out_of > 0 else 0.0)), 2)
            passed_val = "Yes" if score_val >= float(exam.pass_mark) else "No"
            status_val = row.attempt_status.lower()
            ws.append(
                [
                    rank,
                    row.matric_number,
                    row.full_name,
                    row.department or "",
                    score_val,
                    out_of,
                    pct_val,
                    row.grade or "",
                    passed_val,
                    status_val,
                    row.submitted_at or "",
                ]
            )
            r_idx = ws.max_row
            ws.cell(row=r_idx, column=7).number_format = "0.00"
            passed_cell = ws.cell(row=r_idx, column=9)
            passed_cell.font = PASSED_FONT if passed_val == "Yes" else FAILED_FONT
        elif _is_absent(row):
            ws.append(
                [
                    None,
                    row.matric_number,
                    row.full_name,
                    row.department or "",
                    None,
                    out_of,
                    None,
                    None,
                    None,
                    "ABSENT",
                    None,
                ]
            )
            r_idx = ws.max_row
            for col_idx in range(1, len(RESULT_COLUMNS) + 1):
                ws.cell(row=r_idx, column=col_idx).font = ABSENT_FONT
        else:
            # Unfinished attempt (e.g. in_progress, paused)
            ws.append(
                [
                    None,
                    row.matric_number,
                    row.full_name,
                    row.department or "",
                    None,
                    out_of,
                    None,
                    None,
                    None,
                    row.attempt_status.lower(),
                    None,
                ]
            )
            r_idx = ws.max_row
            for col_idx in range(1, len(RESULT_COLUMNS) + 1):
                ws.cell(row=r_idx, column=col_idx).font = MUTED_FONT

    _auto_fit_columns(ws)


def _summary_metrics_for_rows(
    *,
    exam_title: str,
    exam_type: str,
    course_display: str,
    rows: list[ExportStudentRow],
    total_marks: float,
    pass_mark: float,
) -> list[tuple[str, Any]]:
    """Build the 12 exact Summary rows; stats count only submitted students."""
    enrolled = len(rows)
    submitted = [r for r in rows if _is_submitted(r)]
    scores = [float(r.score if r.score is not None else 0.0) for r in submitted]
    passed = sum(1 for s in scores if s >= float(pass_mark))
    failed = len(scores) - passed
    pass_rate = round((passed / len(scores)) * 100.0, 2) if scores else 0.0
    avg_score = round(sum(scores) / len(scores), 2) if scores else 0.0
    high_score = round(max(scores), 2) if scores else 0.0
    low_score = round(min(scores), 2) if scores else 0.0

    return [
        ("Exam Title", exam_title),
        ("Exam Type", exam_type),
        ("Course", course_display),
        ("Total Students Enrolled", enrolled),
        ("Students Passed", passed),
        ("Students Failed", failed),
        ("Pass Rate (%)", pass_rate),
        ("Average Score", avg_score),
        ("Highest Score", high_score),
        ("Lowest Score", low_score),
        ("Total Marks", float(total_marks)),
        ("Pass Mark", float(pass_mark)),
    ]


def _append_summary_block(ws, rows_kv: list[tuple[str, Any]]) -> None:
    for metric, value in rows_kv:
        ws.append([metric, value])
        if metric in {"Pass Rate (%)", "Average Score", "Highest Score", "Lowest Score"}:
            ws.cell(row=ws.max_row, column=2).number_format = "0.00"


def export_single_exam_xlsx(
    *,
    institution_name: str,
    course_code: str,
    course_title: str,
    semester_label: str,
    exam: ExportExamBlock,
) -> bytes:
    """Render a single assessment workbook with sheets 'Results' and 'Summary'."""
    wb = Workbook()
    results_ws = wb.active
    results_ws.title = "Results"
    _write_results_sheet(results_ws, exam)

    summary_ws = wb.create_sheet(title="Summary")
    summary_ws.append(["Metric", "Value"])
    _style_header_row(summary_ws, 1, 2)
    course_display = f"{course_code} - {course_title}"
    _append_summary_block(
        summary_ws,
        _summary_metrics_for_rows(
            exam_title=exam.title,
            exam_type=exam.exam_type,
            course_display=course_display,
            rows=exam.rows,
            total_marks=exam.total_marks,
            pass_mark=exam.pass_mark,
        ),
    )
    _auto_fit_columns(summary_ws)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_course_all_exams_xlsx(
    *,
    institution_name: str,
    course_code: str,
    course_title: str,
    semester_label: str,
    exams: list[ExportExamBlock],
    grade_scale: list[dict[str, Any]] | None = None,
) -> bytes:
    """Render combined course workbook: per-assessment sheets, 'Combined', and 'Summary'."""
    wb = Workbook()
    # Reserve 'Combined' and 'Summary' so per-assessment sheets never collide.
    used_titles: set[str] = {"Combined", "Summary"}

    # Remove default sheet after creating per-exam sheets (or reuse first).
    first_exam_ws = wb.active
    for idx, exam in enumerate(exams):
        sheet_title = _safe_sheet_title(exam.title, used_titles)
        if idx == 0:
            ws = first_exam_ws
            ws.title = sheet_title
        else:
            ws = wb.create_sheet(title=sheet_title)
        _write_results_sheet(ws, exam)

    # Build Combined sheet data
    combined_out_of = sum(float(e.total_marks) for e in exams)
    combined_pass_mark = sum(float(e.pass_mark) for e in exams)

    students_meta: dict[str, tuple[str, str]] = {}
    rows_by_exam: list[dict[str, ExportStudentRow]] = []
    for exam in exams:
        mapping: dict[str, ExportStudentRow] = {}
        for r in exam.rows:
            mapping[r.matric_number] = r
            if r.matric_number not in students_meta:
                students_meta[r.matric_number] = (r.full_name, r.department or "")
        rows_by_exam.append(mapping)

    combined_records: list[dict[str, Any]] = []
    for matric, (full_name, dept) in students_meta.items():
        total_score = 0.0
        submitted_count = 0
        auto_count = 0
        earliest_submit = ""
        per_exam_cells: list[Any] = []

        for mapping in rows_by_exam:
            r = mapping.get(matric)
            if r is not None and _is_submitted(r):
                s = float(r.score if r.score is not None else 0.0)
                total_score += s
                submitted_count += 1
                if r.attempt_status.lower() == "auto_submitted":
                    auto_count += 1
                sub_key = r.submitted_sort_key or r.submitted_at or ""
                if sub_key and (not earliest_submit or sub_key < earliest_submit):
                    earliest_submit = sub_key
                per_exam_cells.append(s)
            elif r is not None and not _is_absent(r):
                per_exam_cells.append(r.attempt_status.lower())
            else:
                per_exam_cells.append("ABSENT")

        wrote_any = submitted_count > 0
        pct = round((total_score / combined_out_of) * 100.0, 2) if (wrote_any and combined_out_of > 0) else 0.0
        grade = compute_grade(pct, grade_scale) if wrote_any else None
        passed = ("Yes" if total_score >= combined_pass_mark else "No") if wrote_any else None
        if not wrote_any:
            status_val = "ABSENT"
        elif auto_count == submitted_count:
            status_val = "auto_submitted"
        else:
            status_val = "submitted"

        combined_records.append(
            {
                "matric": matric,
                "full_name": full_name,
                "department": dept,
                "per_exam": per_exam_cells,
                "wrote_any": wrote_any,
                "total": total_score if wrote_any else None,
                "percentage": pct if wrote_any else None,
                "grade": grade,
                "passed": passed,
                "status": status_val,
                "sort_submit": earliest_submit,
            }
        )

    wrote_list = sorted(
        (rec for rec in combined_records if rec["wrote_any"]),
        key=lambda rec: (
            -(rec["total"] or 0.0),
            rec["sort_submit"] or "9999-99-99",
            rec["matric"],
        ),
    )
    absent_list = sorted(
        (rec for rec in combined_records if not rec["wrote_any"]),
        key=lambda rec: (rec["matric"], rec["full_name"]),
    )

    combined_ws = wb.create_sheet(title="Combined")
    exam_headers = [f"{e.title} ({e.total_marks:g})" for e in exams]
    combined_headers = (
        ["Rank", "Matric Number", "Full Name", "Department"]
        + exam_headers
        + ["Total", "Out Of", "Percentage (%)", "Grade", "Passed", "Status"]
    )
    combined_ws.append(combined_headers)
    center_cols = {1} | set(range(5, len(combined_headers) + 1))
    _style_header_row(combined_ws, 1, len(combined_headers), center_cols=center_cols)

    pct_col_idx = 5 + len(exams) + 2
    passed_col_idx = pct_col_idx + 2

    rank = 0
    for rec in wrote_list:
        rank += 1
        combined_ws.append(
            [
                rank,
                rec["matric"],
                rec["full_name"],
                rec["department"],
                *rec["per_exam"],
                rec["total"],
                float(combined_out_of),
                rec["percentage"],
                rec["grade"],
                rec["passed"],
                rec["status"],
            ]
        )
        r_idx = combined_ws.max_row
        combined_ws.cell(row=r_idx, column=pct_col_idx).number_format = "0.00"
        combined_ws.cell(row=r_idx, column=passed_col_idx).font = (
            PASSED_FONT if rec["passed"] == "Yes" else FAILED_FONT
        )

    for rec in absent_list:
        combined_ws.append(
            [
                None,
                rec["matric"],
                rec["full_name"],
                rec["department"],
                *rec["per_exam"],
                None,
                float(combined_out_of),
                None,
                None,
                None,
                "ABSENT",
            ]
        )
        r_idx = combined_ws.max_row
        for col_idx in range(1, len(combined_headers) + 1):
            combined_ws.cell(row=r_idx, column=col_idx).font = ABSENT_FONT

    _auto_fit_columns(combined_ws)

    # Summary sheet: one block per assessment + one block for Combined
    summary_ws = wb.create_sheet(title="Summary")
    summary_ws.append(["Metric", "Value"])
    _style_header_row(summary_ws, 1, 2)
    course_display = f"{course_code} - {course_title}"

    for exam in exams:
        _append_summary_block(
            summary_ws,
            _summary_metrics_for_rows(
                exam_title=exam.title,
                exam_type=exam.exam_type,
                course_display=course_display,
                rows=exam.rows,
                total_marks=exam.total_marks,
                pass_mark=exam.pass_mark,
            ),
        )
        summary_ws.append([])

    combined_rows_for_summary = [
        ExportStudentRow(
            matric_number=rec["matric"],
            full_name=rec["full_name"],
            department=rec["department"],
            level=None,
            wrote_exam=rec["wrote_any"],
            score=rec["total"],
            percentage=rec["percentage"],
            grade=rec["grade"],
            result_status=(
                "PASSED" if rec["passed"] == "Yes" else "FAILED" if rec["passed"] == "No" else "ABSENT"
            ),
            submitted_at=None,
            attempt_status=rec["status"],
        )
        for rec in (wrote_list + absent_list)
    ]
    _append_summary_block(
        summary_ws,
        _summary_metrics_for_rows(
            exam_title="Combined",
            exam_type="Combined",
            course_display=course_display,
            rows=combined_rows_for_summary,
            total_marks=combined_out_of,
            pass_mark=combined_pass_mark,
        ),
    )
    _auto_fit_columns(summary_ws)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_admin_report_xlsx(
    *,
    institution_name: str,
    period_label: str,
    filter_summary: str,
    items: list[dict[str, Any]],
    totals: dict[str, int],
) -> bytes:
    """Render Admin Reports workbook (course & assessment participation counts, no questions)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Report"

    ws.append([institution_name])
    ws["A1"].font = Font(bold=True, size=14, color="0F172A")
    ws.append([f"Assessment Participation Report ({filter_summary})"])
    ws["A2"].font = Font(bold=True, size=11, color="334155")
    ws.append([])

    headers = [
        "Session",
        period_label,
        "Course Code",
        "Course Title",
        "Department",
        "Tutor",
        "Assessment",
        "Type",
        "Enrolled",
        "Took It",
        "Did Not Take It",
        "Status",
    ]
    ws.append(headers)
    _style_header_row(ws, ws.max_row, len(headers), center_cols={9, 10, 11, 12})

    for item in items:
        not_held = bool(item.get("not_yet_held"))
        ws.append(
            [
                item.get("session_name") or "",
                item.get("semester_name") or "",
                item.get("course_code") or "",
                item.get("course_title") or "",
                item.get("department") or "",
                item.get("tutor_name") or "Unclaimed",
                item.get("exam_title") or "",
                item.get("exam_type") or "",
                item.get("enrolled", 0),
                item.get("took_count", 0),
                item.get("did_not_take_count", 0),
                "Not yet held" if not_held else "Held",
            ]
        )
        if not_held:
            r_idx = ws.max_row
            for col_idx in range(1, len(headers) + 1):
                ws.cell(row=r_idx, column=col_idx).font = MUTED_FONT

    ws.append([])
    ws.append(
        [
            "Totals (Held assessments only)",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            totals.get("enrolled", 0),
            totals.get("took_count", 0),
            totals.get("did_not_take_count", 0),
            "",
        ]
    )
    t_idx = ws.max_row
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=t_idx, column=col_idx)
        cell.fill = TOTAL_FILL
        cell.font = TOTAL_FONT

    _auto_fit_columns(ws)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
