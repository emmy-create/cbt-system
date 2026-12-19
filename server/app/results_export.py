"""Replaceable Excel results export layout for the CBT System.

To swap the downloaded results layout later, replace the rendering functions in
this module while keeping `export_single_exam_xlsx` and
`export_course_all_exams_xlsx` signatures intact.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(bold=True, size=14, color="0F172A")
SUBTITLE_FONT = Font(bold=True, size=11, color="334155")
ABSENT_FONT = Font(italic=True, color="64748B")
PASSED_FONT = Font(bold=True, color="15803D")
FAILED_FONT = Font(bold=True, color="B91C1C")

_INVALID_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")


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
    result_status: str  # "PASSED", "FAILED", or "ABSENT"
    submitted_at: str | None


@dataclass(frozen=True)
class ExportExamBlock:
    """Exam metadata and ordered student rows for export."""

    exam_id: int
    title: str
    exam_type: str
    total_marks: float
    pass_mark: float
    rows: list[ExportStudentRow]


def order_rows_absentees_last(rows: list[ExportStudentRow]) -> list[ExportStudentRow]:
    """Return rows with students who wrote the exam first and absentees last."""
    wrote = sorted(
        (r for r in rows if r.wrote_exam),
        key=lambda r: (r.matric_number, r.full_name),
    )
    absent = sorted(
        (r for r in rows if not r.wrote_exam),
        key=lambda r: (r.matric_number, r.full_name),
    )
    return wrote + absent


def _safe_sheet_title(raw: str, used: set[str]) -> str:
    cleaned = _INVALID_SHEET_CHARS.sub("-", raw).strip() or "Exam"
    base = cleaned[:31]
    candidate = base
    idx = 2
    while candidate in used:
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


def _write_exam_sheet(
    ws,
    *,
    institution_name: str,
    course_code: str,
    course_title: str,
    semester_label: str,
    exam: ExportExamBlock,
) -> None:
    ordered = order_rows_absentees_last(exam.rows)

    ws.append([institution_name])
    ws["A1"].font = TITLE_FONT
    ws.append([f"{course_code} - {course_title} ({semester_label})"])
    ws["A2"].font = SUBTITLE_FONT
    ws.append(
        [
            f"Exam: {exam.title} ({exam.exam_type}) | "
            f"Total Marks: {exam.total_marks:g} | Pass Mark: {exam.pass_mark:g}"
        ]
    )
    ws.append([])

    headers = [
        "#",
        "Matric Number",
        "Full Name",
        "Department",
        "Level",
        "Score",
        "Percentage",
        "Grade",
        "Result",
        "Submitted At",
    ]
    ws.append(headers)
    header_row_idx = ws.max_row
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row_idx, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center" if col_idx in {1, 5, 6, 7, 8, 9} else "left")

    for idx, row in enumerate(ordered, start=1):
        if row.wrote_exam:
            score_val = round(row.score, 2) if row.score is not None else 0.0
            pct_val = f"{round(row.percentage, 2)}%" if row.percentage is not None else "0%"
            grade_val = row.grade or "-"
            result_val = row.result_status
            submitted_val = row.submitted_at or "-"
        else:
            score_val = "ABSENT"
            pct_val = "ABSENT"
            grade_val = "ABSENT"
            result_val = "ABSENT"
            submitted_val = "-"

        ws.append(
            [
                idx,
                row.matric_number,
                row.full_name,
                row.department or "-",
                row.level if row.level is not None else "-",
                score_val,
                pct_val,
                grade_val,
                result_val,
                submitted_val,
            ]
        )
        cur_row = ws.max_row
        result_cell = ws.cell(row=cur_row, column=9)
        if not row.wrote_exam:
            for col_idx in range(1, len(headers) + 1):
                ws.cell(row=cur_row, column=col_idx).font = ABSENT_FONT
        elif row.result_status == "PASSED":
            result_cell.font = PASSED_FONT
        elif row.result_status == "FAILED":
            result_cell.font = FAILED_FONT

    _auto_fit_columns(ws)


def export_single_exam_xlsx(
    *,
    institution_name: str,
    course_code: str,
    course_title: str,
    semester_label: str,
    exam: ExportExamBlock,
) -> bytes:
    """Render a single exam results workbook and return raw .xlsx bytes."""
    wb = Workbook()
    ws = wb.active
    used_titles: set[str] = set()
    ws.title = _safe_sheet_title(exam.title, used_titles)
    _write_exam_sheet(
        ws,
        institution_name=institution_name,
        course_code=course_code,
        course_title=course_title,
        semester_label=semester_label,
        exam=exam,
    )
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
) -> bytes:
    """Render all exams in a course into one .xlsx workbook (Overview + per-exam sheets)."""
    wb = Workbook()
    summary_ws = wb.active
    used_titles: set[str] = {"Overview"}
    summary_ws.title = "Overview"

    summary_ws.append([institution_name])
    summary_ws["A1"].font = TITLE_FONT
    summary_ws.append([f"{course_code} - {course_title} ({semester_label})"])
    summary_ws["A2"].font = SUBTITLE_FONT
    summary_ws.append([])

    sum_headers = [
        "Exam Title",
        "Type",
        "Total Marks",
        "Pass Mark",
        "Total Students",
        "Took Exam",
        "Absent",
        "Passed",
        "Failed",
    ]
    summary_ws.append(sum_headers)
    sum_header_row = summary_ws.max_row
    for col_idx in range(1, len(sum_headers) + 1):
        cell = summary_ws.cell(row=sum_header_row, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    for exam in exams:
        ordered = order_rows_absentees_last(exam.rows)
        wrote_count = sum(1 for r in ordered if r.wrote_exam)
        absent_count = len(ordered) - wrote_count
        passed_count = sum(1 for r in ordered if r.wrote_exam and r.result_status == "PASSED")
        failed_count = sum(1 for r in ordered if r.wrote_exam and r.result_status == "FAILED")

        summary_ws.append(
            [
                exam.title,
                exam.exam_type,
                exam.total_marks,
                exam.pass_mark,
                len(ordered),
                wrote_count,
                absent_count,
                passed_count,
                failed_count,
            ]
        )

        ws = wb.create_sheet(title=_safe_sheet_title(exam.title, used_titles))
        _write_exam_sheet(
            ws,
            institution_name=institution_name,
            course_code=course_code,
            course_title=course_title,
            semester_label=semester_label,
            exam=exam,
        )

    _auto_fit_columns(summary_ws)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
