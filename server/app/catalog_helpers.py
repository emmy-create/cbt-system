"""Shared normalisation and helper utilities for departments, courses, and Semester/Term mode."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

PERIOD_SEMESTER = "SEMESTER"
PERIOD_TERM = "TERM"
VALID_PERIOD_TYPES = {PERIOD_SEMESTER, PERIOD_TERM}

SEMESTER_PERIOD_NAMES = ("First Semester", "Second Semester")
TERM_PERIOD_NAMES = ("First Term", "Second Term", "Third Term")

_WS_RE = re.compile(r"\s+")


def normalize_department_name(raw: str | None) -> tuple[str, str]:
    """Return (display_name, norm_key) with collapsed whitespace and lower-case key."""
    display = _WS_RE.sub(" ", (raw or "").strip())
    return display, display.lower()


def normalize_course_code(raw: str | None) -> tuple[str, str]:
    """Return (display_code, norm_code). norm_code ignores case and all spaces."""
    display = _WS_RE.sub(" ", (raw or "").strip()).upper()
    norm = _WS_RE.sub("", display).upper()
    return display, norm


def get_period_type(db: Session) -> str:
    """Return active institution period type: 'SEMESTER' (default) or 'TERM'."""
    from server.app.models import InstitutionSettings

    inst = db.scalar(select(InstitutionSettings).limit(1))
    if inst is not None and (inst.period_type or "").upper() == PERIOD_TERM:
        return PERIOD_TERM
    return PERIOD_SEMESTER


def period_label(period_type: str | None) -> str:
    """Return singular display label for the active period mode."""
    return "Term" if (period_type or "").upper() == PERIOD_TERM else "Semester"


def period_label_plural(period_type: str | None) -> str:
    """Return plural display label for the active period mode."""
    return "Terms" if (period_type or "").upper() == PERIOD_TERM else "Semesters"


def period_names_for_mode(period_type: str | None) -> tuple[str, ...]:
    """Return the default period names created for a new academic session."""
    if (period_type or "").upper() == PERIOD_TERM:
        return TERM_PERIOD_NAMES
    return SEMESTER_PERIOD_NAMES


def ensure_department(db: Session, raw_name: str | None):
    """Find a department by normalised name or create it. Returns (Department | None, created)."""
    from server.app.models import Department

    display, norm = normalize_department_name(raw_name)
    if not display:
        return None, False
    existing = db.scalar(select(Department).where(Department.name_norm == norm))
    if existing is not None:
        return existing, False
    dept = Department(name=display, name_norm=norm)
    db.add(dept)
    db.flush()
    return dept, True
