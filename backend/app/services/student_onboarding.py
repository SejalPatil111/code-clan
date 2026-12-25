"""
Bulk Student Onboarding Service (Phase 8D).

Supports CSV and Excel (.xlsx) student roster uploads with:
  - Configurable column mapping (defaults to Roll Number, Student Name, Email, Course,
    Academic Year, Division, Batch, Clan — with flexible header aliases).
  - Dry-run preview before confirming any DB writes.
  - Validation of email syntax, duplicate emails (in-file & existing DB), duplicate
    roll numbers (in-file & existing DB per course/clan), and course/clan matching.
  - Downloadable CSV error report for invalid or skipped rows.
  - Safe account creation using one-time expiring activation invites (NEVER plaintext
    passwords) + optional SMTP activation email delivery.
"""
from __future__ import annotations

import base64
import csv
from datetime import datetime, timedelta
import io
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from openpyxl import load_workbook
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import INVITE_TTL_HOURS, generate_invite_code, hash_invite_code
from app.mailer import send_invite_email
from app.models import Course, CourseMembership, User
from app.services.courses import enroll_students_in_course
from app.services.roll_numbers import normalize_roll_number

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

SAMPLE_CSV_TEMPLATE = (
    "Roll Number,Student Name,Email,Course,Academic Year,Division,Batch,Clan\n"
    "101,Aarav Sharma,aarav.sharma@college.edu,Third Year AI & DS - Div A,Third Year,A,B1,Third Year AI & DS - Div A\n"
    "102,Diya Patel,diya.patel@college.edu,Third Year AI & DS - Div A,Third Year,A,B1,Third Year AI & DS - Div A\n"
)

DEFAULT_COLUMN_ALIASES: Dict[str, Tuple[str, ...]] = {
    "roll_number": ("roll number", "roll_number", "roll no", "roll_no", "roll", "prn", "seat no"),
    "name": ("student name", "student_name", "name", "full name", "full_name"),
    "email": ("email", "email address", "email_address", "student email", "student_email"),
    "course": ("course", "course name", "course_name", "class", "class name"),
    "academic_year": ("academic year", "academic_year", "year"),
    "division": ("division", "div"),
    "batch": ("batch", "lab batch"),
    "clan": ("clan", "clan name", "clan_name"),
}


def _parse_tabular_file(filename: str, content_b64: str) -> Tuple[List[str], List[List[str]]]:
    try:
        raw = base64.b64decode(content_b64)
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid base64 file content.")
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Import file exceeds 5 MB limit.")

    fname = (filename or "").lower()
    if fname.endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            all_rows = [
                ["" if c is None else str(c).strip() for c in r]
                for r in ws.iter_rows(values_only=True)
            ]
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to read Excel file: {exc}")
    else:
        try:
            text_data = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text_data = raw.decode("latin-1", errors="ignore")
        all_rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text_data))]

    non_empty = [r for r in all_rows if any(cell for cell in r)]
    if len(non_empty) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Import file must include a header row and at least one student row.",
        )
    return non_empty[0], non_empty[1:]


def _resolve_column_indices(
    headers: List[str],
    column_mapping: Optional[Dict[str, str]] = None,
) -> Dict[str, Optional[int]]:
    norm_headers = [h.strip().lower() for h in headers]
    mapping = {k.strip().lower(): v.strip().lower() for k, v in (column_mapping or {}).items() if v}
    indices: Dict[str, Optional[int]] = {}
    for field, aliases in DEFAULT_COLUMN_ALIASES.items():
        idx: Optional[int] = None
        if field in mapping:
            target = mapping[field]
            if target in norm_headers:
                idx = norm_headers.index(target)
        if idx is None:
            for alias in aliases:
                if alias in norm_headers:
                    idx = norm_headers.index(alias)
                    break
        indices[field] = idx
    return indices


def _cell(row: List[str], idx: Optional[int]) -> str:
    if idx is None or idx < 0 or idx >= len(row):
        return ""
    return row[idx].strip()


def _match_course(
    courses: List[Course],
    *,
    default_course_id: Optional[int],
    clan_name: str,
    course_name: str,
    academic_year: str,
    division: str,
    batch: str,
) -> Optional[Course]:
    by_id = {c.id: c for c in courses}
    for candidate in (clan_name, course_name):
        if candidate:
            low = candidate.strip().lower()
            for c in courses:
                if c.name.strip().lower() == low:
                    return c
    if academic_year or division or batch:
        for c in courses:
            if academic_year and (c.academic_year or "").strip().lower() != academic_year.lower():
                continue
            if division and (c.division or "").strip().lower() != division.lower():
                continue
            if batch and (c.batch or "").strip().lower() != batch.lower():
                continue
            return c
    if default_course_id and default_course_id in by_id:
        return by_id[default_course_id]
    return None


def _build_error_csv(errors: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Row Number", "Roll Number", "Student Name", "Email", "Errors"])
    for err in errors:
        writer.writerow([
            err.get("row_number", ""),
            err.get("roll_number", ""),
            err.get("name", ""),
            err.get("email", ""),
            "; ".join(err.get("errors", [])),
        ])
    return buf.getvalue()


def preview_bulk_student_import(
    db: Session,
    *,
    filename: str,
    content_b64: str,
    default_course_id: Optional[int] = None,
    column_mapping: Optional[Dict[str, str]] = None,
    authorized_course_ids: Optional[set[int]] = None,
) -> Dict[str, Any]:
    """Validate every row of a CSV/XLSX roster without writing to the database."""
    headers, rows = _parse_tabular_file(filename, content_b64)
    col = _resolve_column_indices(headers, column_mapping)
    if col["email"] is None or col["name"] is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not locate required 'Email' and 'Student Name' columns. Provide column_mapping or use the sample template.",
        )

    q_courses = db.query(Course).filter(Course.status == "active")
    if authorized_course_ids is not None:
        if not authorized_course_ids:
            all_courses = []
        else:
            all_courses = q_courses.filter(Course.id.in_(authorized_course_ids)).all()
    else:
        all_courses = q_courses.all()
    existing_users = {
        u.email.strip().lower(): u
        for u in db.query(User).all()
    }
    existing_rolls: Dict[Tuple[int, str], int] = {
        (m.course_id, m.roll_number.strip().lower()): m.user_id
        for m in db.query(CourseMembership).filter(CourseMembership.roll_number.isnot(None)).all()
    }

    seen_emails: set[str] = set()
    seen_course_rolls: set[Tuple[int, str]] = set()
    valid_rows: List[Dict[str, Any]] = []
    invalid_rows: List[Dict[str, Any]] = []

    for row_idx, r in enumerate(rows, start=2):
        raw_roll = _cell(r, col["roll_number"])
        name = _cell(r, col["name"])
        email = _cell(r, col["email"]).lower()
        course_name = _cell(r, col["course"])
        academic_year = _cell(r, col["academic_year"])
        division = _cell(r, col["division"])
        batch = _cell(r, col["batch"])
        clan_name = _cell(r, col["clan"])

        row_errors: List[str] = []
        if not name or len(name) < 2:
            row_errors.append("Student Name is required (min 2 chars).")
        if not email or not EMAIL_RE.match(email):
            row_errors.append("Invalid or missing Email address.")
        elif email in seen_emails:
            row_errors.append("Duplicate Email inside import file.")
        else:
            seen_emails.add(email)

        existing_user = existing_users.get(email)
        if existing_user and existing_user.role != "student":
            row_errors.append(f"Email already belongs to a {existing_user.role} account.")

        matched_course = _match_course(
            all_courses,
            default_course_id=default_course_id,
            clan_name=clan_name,
            course_name=course_name,
            academic_year=academic_year,
            division=division,
            batch=batch,
        )
        if (clan_name or course_name or default_course_id) and matched_course is None:
            row_errors.append(f"Course/Clan '{clan_name or course_name}' not found.")

        norm_roll: Optional[str] = None
        if raw_roll:
            try:
                norm_roll = normalize_roll_number(raw_roll)
            except HTTPException as exc:
                row_errors.append(str(exc.detail))
        if norm_roll and matched_course:
            key = (matched_course.id, norm_roll.lower())
            if key in seen_course_rolls:
                row_errors.append(f"Duplicate Roll Number '{norm_roll}' for course '{matched_course.name}' in file.")
            else:
                seen_course_rolls.add(key)
            owner_uid = existing_rolls.get(key)
            if owner_uid is not None and (existing_user is None or owner_uid != existing_user.id):
                row_errors.append(f"Roll Number '{norm_roll}' is already assigned in course '{matched_course.name}'.")

        record = {
            "row_number": row_idx,
            "roll_number": norm_roll or raw_roll or None,
            "name": name,
            "email": email,
            "course_id": matched_course.id if matched_course else None,
            "course_name": matched_course.name if matched_course else (clan_name or course_name or None),
            "academic_year": academic_year or (matched_course.academic_year if matched_course else None),
            "division": division or (matched_course.division if matched_course else None),
            "batch": batch or (matched_course.batch if matched_course else None),
            "action": "enroll_existing" if existing_user else "create_and_invite",
            "errors": row_errors,
        }
        if row_errors:
            invalid_rows.append(record)
        else:
            valid_rows.append(record)

    return {
        "total_rows": len(rows),
        "valid_count": len(valid_rows),
        "invalid_count": len(invalid_rows),
        "detected_columns": {k: (headers[v] if v is not None else None) for k, v in col.items()},
        "valid_rows": valid_rows,
        "invalid_rows": invalid_rows,
        "error_report_csv": _build_error_csv(invalid_rows) if invalid_rows else "",
    }


def confirm_bulk_student_import(
    db: Session,
    *,
    filename: str,
    content_b64: str,
    default_course_id: Optional[int] = None,
    column_mapping: Optional[Dict[str, str]] = None,
    send_invites: bool = False,
    authorized_course_ids: Optional[set[int]] = None,
) -> Dict[str, Any]:
    """
    Create validated new student accounts (passwordless with expiring one-time invite),
    enroll them in their matched course/clan with roll numbers, and optionally email invites.
    """
    preview = preview_bulk_student_import(
        db,
        filename=filename,
        content_b64=content_b64,
        default_course_id=default_course_id,
        column_mapping=column_mapping,
        authorized_course_ids=authorized_course_ids,
    )

    created_count = 0
    enrolled_existing_count = 0
    emails_sent = 0
    emails_failed = 0
    created_invites: List[Dict[str, Any]] = []

    for row in preview["valid_rows"]:
        email = row["email"]
        user = db.query(User).filter(func.lower(User.email) == email).first()
        plaintext_code: Optional[str] = None
        if user is None:
            plaintext_code = generate_invite_code()
            expires_at = datetime.utcnow() + timedelta(hours=INVITE_TTL_HOURS)
            user = User(
                name=row["name"],
                email=email,
                role="student",
                password_hash=None,
                invite_token_hash=hash_invite_code(plaintext_code),
                invite_expires_at=expires_at,
                is_active=True,
            )
            db.add(user)
            db.flush()
            created_count += 1
        else:
            enrolled_existing_count += 1

        cid = row.get("course_id")
        if cid:
            enroll_students_in_course(db, cid, [user.id])
            if row.get("roll_number"):
                mem = (
                    db.query(CourseMembership)
                    .filter(CourseMembership.course_id == cid, CourseMembership.user_id == user.id)
                    .first()
                )
                if mem:
                    mem.roll_number = row["roll_number"]

        delivery_status = "not_requested"
        if plaintext_code is not None and send_invites:
            res = send_invite_email(
                to_email=user.email,
                name=user.name,
                role="student",
                invite_code=plaintext_code,
                expires_at=user.invite_expires_at,
            )
            delivery_status = res.status
            if res.sent:
                emails_sent += 1
            else:
                emails_failed += 1

        if plaintext_code is not None:
            created_invites.append({
                "user_id": user.id,
                "name": user.name,
                "email": user.email,
                "roll_number": row.get("roll_number"),
                "course_name": row.get("course_name"),
                "email_status": delivery_status,
                "invite_expires_at": user.invite_expires_at.isoformat() if user.invite_expires_at else None,
            })

    db.commit()
    return {
        "total_rows": preview["total_rows"],
        "created_count": created_count,
        "enrolled_existing_count": enrolled_existing_count,
        "skipped_invalid_count": preview["invalid_count"],
        "emails_sent": emails_sent,
        "emails_failed": emails_failed,
        "created_students": created_invites,
        "invalid_rows": preview["invalid_rows"],
        "error_report_csv": preview["error_report_csv"],
    }
