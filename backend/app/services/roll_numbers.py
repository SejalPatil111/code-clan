"""Batch-Specific Student Roll Number Management & Selection Service.

Single source of truth for:
- Roll number normalization, canonical uniqueness keys, numeric sorting, and range parsing
- Individual & bulk roll number assignment strictly scoped to a Course (class + division + year)
- Preserving all student primary keys (users.id), submissions, XP, and historical records
- Resolving and previewing roll-number-based task assignments across 4 modes:
  individual | range | entire_class | multiple
  with duplicate prevention and strict class/division boundary validation.
"""
from __future__ import annotations

from collections import defaultdict
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import (
    AcademicPracticalStudent,
    AssignmentStudent,
    CodingTestStudent,
    Course,
    CourseMembership,
    User,
)

_VALID_ROLL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_/.]{0,39}$")


def normalize_roll_number(raw: Optional[str]) -> Optional[str]:
    """Trim whitespace and validate format. Empty/whitespace returns None (unassigned)."""
    if raw is None:
        return None
    val = str(raw).strip()
    if not val:
        return None
    if len(val) > 40:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Roll number '{val}' exceeds maximum length of 40 characters.",
        )
    if not _VALID_ROLL_RE.match(val):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Invalid roll number '{val}'. Use letters, digits, hyphens, underscores, "
                "dots, or slashes only (no spaces)."
            ),
        )
    return val


def canonical_roll_key(raw: Optional[str]) -> Optional[Tuple[int, Any]]:
    """
    Canonical comparison key for uniqueness within a course/class/division:
    - Purely numeric roll numbers compare by integer value ('01' == '1').
    - Alphanumeric roll numbers compare case-insensitively ('CS-01' == 'cs-01').
    """
    if raw is None:
        return None
    val = str(raw).strip()
    if not val:
        return None
    if val.isdigit():
        return (0, int(val))
    return (1, val.lower())


def roll_number_sort_key(raw: Optional[str]) -> Tuple[int, int, str]:
    """Sort purely numeric roll numbers numerically (1, 2, 10), then alphanumeric, then unassigned."""
    if raw is None or not str(raw).strip():
        return (2, 0, "")
    val = str(raw).strip()
    if val.isdigit():
        return (0, int(val), val.lower())
    m = re.match(r"^([A-Za-z\-_/]*)(\d+)$", val)
    if m:
        return (1, int(m.group(2)), m.group(1).lower())
    return (1, 10**9, val.lower())


def extract_numeric_roll(raw: Optional[str]) -> Optional[int]:
    """Return integer value if the roll number is purely digits (e.g., '01' -> 1, '59' -> 59)."""
    if raw is None:
        return None
    val = str(raw).strip()
    if val.isdigit():
        return int(val)
    return None


def parse_roll_number_tokens(raw_items: Sequence[str] | str | None) -> List[str]:
    """
    Parse multiple roll numbers from a list or comma/whitespace-separated string.
    Example: '1, 5, 8, 12, 19, 25' -> ['1', '5', '8', '12', '19', '25'].
    Preserves order and removes duplicates (by canonical key).
    """
    if raw_items is None:
        return []
    tokens: List[str] = []
    items = [raw_items] if isinstance(raw_items, str) else list(raw_items)
    for item in items:
        if item is None:
            continue
        for part in re.split(r"[,;\s]+", str(item).strip()):
            p = part.strip()
            if p:
                tokens.append(p)
    seen: Set[Tuple[int, Any]] = set()
    out: List[str] = []
    for tok in tokens:
        ck = canonical_roll_key(tok)
        if ck is not None and ck not in seen:
            seen.add(ck)
            out.append(tok)
    return out


# ---------------------------------------------------------------------------
# Batch Roll Number Lookup (eliminates N+1 queries)
# ---------------------------------------------------------------------------

def get_student_roll_map(
    db: Session,
    student_ids: Sequence[int],
    course_id: Optional[int] = None,
) -> Dict[int, Dict[str, Any]]:
    """
    Return a dict keyed by student_id containing the student's roll number and academic context
    in ONE batched query.
    - If `course_id` is supplied: strictly uses that course's active membership.
    - Otherwise: picks the student's primary active non-legacy course (falling back to legacy).
    Also attaches `enrollments`: all active course memberships with their respective roll numbers.
    """
    if not student_ids:
        return {}
    unique_ids = list({int(sid) for sid in student_ids if sid is not None})
    q = (
        db.query(CourseMembership, Course)
        .join(Course, Course.id == CourseMembership.course_id)
        .filter(
            CourseMembership.user_id.in_(unique_ids),
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
            Course.status == "active",
        )
    )
    if course_id is not None:
        q = q.filter(CourseMembership.course_id == course_id)
    rows = q.order_by(Course.is_legacy.asc(), CourseMembership.roll_number.is_(None), Course.id.asc()).all()

    enrollments_by_stu: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    primary_by_stu: Dict[int, Dict[str, Any]] = {}
    for mem, c in rows:
        entry = {
            "course_id": c.id,
            "course_name": c.name,
            "department": c.department or "N/A",
            "academic_year": c.academic_year or "N/A",
            "division": c.division or "N/A",
            "semester": c.semester or "",
            "batch": c.batch or "",
            "academic_session": c.academic_session or "",
            "roll_number": mem.roll_number,
            "is_legacy": bool(c.is_legacy),
        }
        enrollments_by_stu[mem.user_id].append(entry)
        if mem.user_id not in primary_by_stu:
            primary_by_stu[mem.user_id] = entry

    out: Dict[int, Dict[str, Any]] = {}
    for sid in unique_ids:
        prim = primary_by_stu.get(sid)
        if prim:
            out[sid] = {**prim, "enrollments": enrollments_by_stu[sid]}
        else:
            out[sid] = {
                "course_id": None,
                "course_name": "Unenrolled" if course_id is None else "Not in Course",
                "department": "N/A",
                "academic_year": "N/A",
                "division": "N/A",
                "semester": "",
                "batch": "",
                "academic_session": "",
                "roll_number": None,
                "is_legacy": False,
                "enrollments": [],
            }
    return out


# ---------------------------------------------------------------------------
# Individual & Bulk Roll Number Assignment (scoped strictly to course_id)
# ---------------------------------------------------------------------------

def _assert_unique_and_set_roll(
    db: Session,
    course_id: int,
    target_mem: CourseMembership,
    normalized_roll: Optional[str],
    course_memberships_cache: Optional[List[CourseMembership]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Validate uniqueness within `course_id` and assign `normalized_roll` onto `target_mem`.
    - Allows NULL (unassigned) for any number of students.
    - Prevents duplicate roll numbers among ACTIVE students in the same course, including
      canonical numeric equivalents like '01' vs '1'.
    - If an INACTIVE (removed/transferred) membership holds that exact roll number string,
      clears it on the inactive row so the unique constraint slot can be reused cleanly.
    Returns (old_roll_number, new_roll_number).
    """
    old_roll = target_mem.roll_number
    if normalized_roll is None:
        target_mem.roll_number = None
        return old_roll, None

    target_ck = canonical_roll_key(normalized_roll)
    members = (
        course_memberships_cache
        if course_memberships_cache is not None
        else db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.role == "student")
        .all()
    )

    for other in members:
        if other.id == target_mem.id or not other.roll_number:
            continue
        if canonical_roll_key(other.roll_number) == target_ck:
            if other.enrollment_status == "active":
                other_user = db.query(User.name, User.email).filter(User.id == other.user_id).first()
                holder = other_user.name if other_user else f"Student #{other.user_id}"
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Roll number '{normalized_roll}' is already assigned to {holder} "
                        f"in this class/division."
                    ),
                )
            # Free the slot held by a removed or transferred student (submissions/XP remain untouched).
            other.roll_number = None

    target_mem.roll_number = normalized_roll
    return old_roll, normalized_roll


def assign_student_roll_number(
    db: Session,
    *,
    course_id: int,
    student_id: int,
    roll_number: Optional[str],
) -> Dict[str, Any]:
    """Assign, edit, or clear a single student's roll number inside `course_id`."""
    mem = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.user_id == student_id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .first()
    )
    if not mem:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student is not actively enrolled in the selected class/course.",
        )

    normalized = normalize_roll_number(roll_number)
    old_roll, new_roll = _assert_unique_and_set_roll(db, course_id, mem, normalized)
    db.flush()

    stu = db.query(User).filter(User.id == student_id).first()
    return {
        "course_id": course_id,
        "student_id": student_id,
        "name": stu.name if stu else f"Student #{student_id}",
        "email": stu.email if stu else "",
        "previous_roll_number": old_roll,
        "roll_number": new_roll,
    }


def bulk_assign_roll_numbers(
    db: Session,
    *,
    course_id: int,
    entries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Bulk assign or update roll numbers in ONE course atomically per valid entry.
    Each entry supports `{student_id, roll_number}` OR `{email, roll_number}`.
    Rejects duplicates within the batch and against existing active students in the same course.
    """
    if not entries:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No roll number entries provided.")

    all_mems = (
        db.query(CourseMembership)
        .filter(CourseMembership.course_id == course_id, CourseMembership.role == "student")
        .all()
    )
    active_by_uid = {m.user_id: m for m in all_mems if m.enrollment_status == "active"}
    emails_needed = [str(e.get("email") or "").strip().lower() for e in entries if e.get("email") and not e.get("student_id")]
    uid_by_email: Dict[str, int] = {}
    if emails_needed:
        for uid, email in db.query(User.id, User.email).filter(User.email.in_(emails_needed), User.role == "student").all():
            uid_by_email[email.lower()] = uid

    # Pre-validate batch payload so duplicate roll numbers inside the batch are reported clearly
    resolved_ops: List[Tuple[CourseMembership, Optional[str], Optional[int], Optional[str]]] = []
    errors: List[Dict[str, Any]] = []
    seen_target_uids: Set[int] = set()
    claimed_cks: Dict[Tuple[int, Any], int] = {}

    for idx, entry in enumerate(entries, start=1):
        raw_uid = entry.get("student_id")
        raw_email = str(entry.get("email") or "").strip().lower()
        raw_roll = entry.get("roll_number")

        target_uid = int(raw_uid) if raw_uid is not None else uid_by_email.get(raw_email)
        if not target_uid or target_uid not in active_by_uid:
            errors.append({
                "row": idx,
                "student_id": raw_uid,
                "email": raw_email or None,
                "roll_number": raw_roll,
                "error": "Student is not actively enrolled in this class/course.",
            })
            continue
        if target_uid in seen_target_uids:
            errors.append({
                "row": idx,
                "student_id": target_uid,
                "roll_number": raw_roll,
                "error": "Duplicate student entry in bulk request.",
            })
            continue
        seen_target_uids.add(target_uid)

        try:
            norm_roll = normalize_roll_number(raw_roll)
        except HTTPException as exc:
            errors.append({
                "row": idx,
                "student_id": target_uid,
                "roll_number": raw_roll,
                "error": str(exc.detail),
            })
            continue

        ck = canonical_roll_key(norm_roll)
        if ck is not None:
            if ck in claimed_cks:
                errors.append({
                    "row": idx,
                    "student_id": target_uid,
                    "roll_number": norm_roll,
                    "error": f"Duplicate roll number '{norm_roll}' repeated in bulk request.",
                })
                continue
            claimed_cks[ck] = target_uid

        resolved_ops.append((active_by_uid[target_uid], norm_roll, target_uid, raw_email or None))

    # Build map of roll numbers held by active students NOT being reassigned in this batch
    unmodified_active_cks: Dict[Tuple[int, Any], CourseMembership] = {}
    inactive_by_ck: Dict[Tuple[int, Any], List[CourseMembership]] = defaultdict(list)
    for m in all_mems:
        ck = canonical_roll_key(m.roll_number)
        if ck is None:
            continue
        if m.enrollment_status == "active":
            if m.user_id not in seen_target_uids:
                unmodified_active_cks[ck] = m
        else:
            inactive_by_ck[ck].append(m)

    # First check conflicts with unmodified active students and clear any valid swaps safely
    valid_ops: List[Tuple[CourseMembership, Optional[str], Optional[int]]] = []
    for mem, norm_roll, target_uid, raw_email in resolved_ops:
        ck = canonical_roll_key(norm_roll)
        if ck is not None and ck in unmodified_active_cks:
            holder_id = unmodified_active_cks[ck].user_id
            holder = db.query(User.name).filter(User.id == holder_id).first()
            errors.append({
                "student_id": target_uid,
                "email": raw_email,
                "roll_number": norm_roll,
                "error": f"Roll number '{norm_roll}' is already assigned to {holder[0] if holder else f'Student #{holder_id}'} in this class.",
            })
            continue
        valid_ops.append((mem, norm_roll, target_uid))

    # Phase 1: Temporarily clear roll_number on all rows being updated (and any colliding inactive rows)
    # so swapping roll numbers between two students (e.g. A: 1->2, B: 2->1) never hits a UNIQUE error.
    previous_rolls: Dict[int, Optional[str]] = {}
    for mem, norm_roll, _uid in valid_ops:
        previous_rolls[mem.id] = mem.roll_number
        mem.roll_number = None
        ck = canonical_roll_key(norm_roll)
        if ck is not None:
            for inact in inactive_by_ck.get(ck, []):
                inact.roll_number = None
    db.flush()

    # Phase 2: Write final roll numbers
    updated: List[Dict[str, Any]] = []
    for mem, norm_roll, target_uid in valid_ops:
        mem.roll_number = norm_roll
        updated.append({
            "student_id": target_uid,
            "previous_roll_number": previous_rolls.get(mem.id),
            "roll_number": norm_roll,
        })
    db.flush()

    return {
        "course_id": course_id,
        "updated_count": len(updated),
        "error_count": len(errors),
        "updated": updated,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Roll-Number-Based Task Assignment Resolver & Preview
# ---------------------------------------------------------------------------

def _existing_assigned_ids(
    db: Session,
    activity_type: Optional[str],
    activity_id: Optional[int],
) -> Set[int]:
    if not activity_type or not activity_id:
        return set()
    if activity_type == "assignment":
        return {
            sid
            for (sid,) in db.query(AssignmentStudent.student_id)
            .filter(AssignmentStudent.assignment_id == activity_id)
            .all()
        }
    if activity_type == "practical":
        return {
            sid
            for (sid,) in db.query(AcademicPracticalStudent.student_id)
            .filter(AcademicPracticalStudent.practical_id == activity_id)
            .all()
        }
    if activity_type == "coding_test":
        return {
            sid
            for (sid,) in db.query(CodingTestStudent.student_id)
            .filter(CodingTestStudent.coding_test_id == activity_id)
            .all()
        }
    return set()


def resolve_roll_number_selection(
    db: Session,
    *,
    course_id: int,
    mode: str,
    student_ids: Optional[Sequence[int]] = None,
    roll_numbers: Sequence[str] | str | None = None,
    range_start: Optional[int] = None,
    range_end: Optional[int] = None,
    activity_type: Optional[str] = None,
    activity_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Resolve eligible students inside `course_id` for one of 4 modes:
      - 'individual': specific student_ids (strictly belonging to `course_id`)
      - 'range': integer roll_number range [range_start, range_end] inclusive
      - 'entire_class': all active enrolled students in `course_id`
      - 'multiple': specific non-consecutive roll numbers (list or comma-separated string)

    Prevents:
      - duplicate students
      - unassigned / invalid roll numbers
      - cross-class / wrong-division assignment
    """
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected class/course not found.")

    norm_mode = (mode or "").strip().lower()
    if norm_mode not in ("individual", "range", "entire_class", "multiple"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid assignment mode. Use 'individual', 'range', 'entire_class', or 'multiple'.",
        )

    members = (
        db.query(CourseMembership, User)
        .join(User, User.id == CourseMembership.user_id)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
            User.role == "student",
            User.is_active.is_(True),
        )
        .all()
    )

    by_uid: Dict[int, Tuple[CourseMembership, User]] = {u.id: (m, u) for m, u in members}
    by_roll_ck: Dict[Tuple[int, Any], Tuple[CourseMembership, User]] = {}
    for m, u in members:
        ck = canonical_roll_key(m.roll_number)
        if ck is not None:
            by_roll_ck[ck] = (m, u)

    selected_pairs: List[Tuple[CourseMembership, User]] = []
    seen_uids: Set[int] = set()
    invalid_or_unassigned: List[str] = []
    excluded_outside_class: List[int] = []
    selection_summary = ""

    if norm_mode == "entire_class":
        selected_pairs = list(members)
        selection_summary = f"Entire Class ({len(members)} active students)"

    elif norm_mode == "individual":
        for raw_sid in student_ids or []:
            sid = int(raw_sid)
            if sid in seen_uids:
                continue
            pair = by_uid.get(sid)
            if pair:
                seen_uids.add(sid)
                selected_pairs.append(pair)
            else:
                excluded_outside_class.append(sid)
        # Also allow supplying roll numbers alongside individual mode
        for tok in parse_roll_number_tokens(roll_numbers):
            ck = canonical_roll_key(tok)
            pair = by_roll_ck.get(ck) if ck is not None else None
            if pair:
                uid = pair[1].id
                if uid not in seen_uids:
                    seen_uids.add(uid)
                    selected_pairs.append(pair)
            else:
                invalid_or_unassigned.append(tok)
        selection_summary = f"Individual Selection ({len(selected_pairs)} student(s))"

    elif norm_mode == "range":
        if range_start is None or range_end is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Both starting roll number and ending roll number are required for range assignment.",
            )
        start_n = int(range_start)
        end_n = int(range_end)
        if start_n <= 0 or end_n <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Roll number range values must be positive integers.",
            )
        if end_n < start_n:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ending roll number must be greater than or equal to starting roll number.",
            )
        if (end_n - start_n) > 2000:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Roll number range cannot exceed 2000 numbers at once.",
            )
        for m, u in members:
            num = extract_numeric_roll(m.roll_number)
            if num is not None and start_n <= num <= end_n:
                if u.id not in seen_uids:
                    seen_uids.add(u.id)
                    selected_pairs.append((m, u))
        matched_nums = {extract_numeric_roll(m.roll_number) for m, _ in selected_pairs}
        # Only report missing numbers if range is reasonably small to avoid huge payload
        if (end_n - start_n) <= 200:
            for n in range(start_n, end_n + 1):
                if n not in matched_nums:
                    invalid_or_unassigned.append(str(n))
        selection_summary = f"Roll Number Range {start_n} to {end_n}"

    elif norm_mode == "multiple":
        tokens = parse_roll_number_tokens(roll_numbers)
        if not tokens:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter at least one roll number (e.g., 1, 5, 8, 12).",
            )
        for tok in tokens:
            ck = canonical_roll_key(tok)
            pair = by_roll_ck.get(ck) if ck is not None else None
            if pair:
                uid = pair[1].id
                if uid not in seen_uids:
                    seen_uids.add(uid)
                    selected_pairs.append(pair)
            else:
                invalid_or_unassigned.append(tok)
        selection_summary = f"Multiple Roll Numbers: {', '.join(tokens[:20])}{'…' if len(tokens) > 20 else ''}"

    selected_pairs.sort(key=lambda pair: (roll_number_sort_key(pair[0].roll_number), pair[1].name.lower()))
    existing_assigned = _existing_assigned_ids(db, activity_type, activity_id)

    selected_students: List[Dict[str, Any]] = []
    eligible_students: List[Dict[str, Any]] = []
    for m, u in selected_pairs:
        already = u.id in existing_assigned
        row = {
            "student_id": u.id,
            "name": u.name,
            "email": u.email,
            "roll_number": m.roll_number,
            "already_assigned": already,
        }
        selected_students.append(row)
        if not already:
            eligible_students.append(row)

    unassigned_count_in_class = sum(1 for m, _ in members if not m.roll_number)

    return {
        "course": {
            "id": course.id,
            "name": course.name,
            "academic_year": course.academic_year,
            "department": course.department,
            "division": course.division or "All",
            "semester": course.semester,
            "batch": course.batch,
            "academic_session": course.academic_session,
        },
        "mode": norm_mode,
        "selection_summary": selection_summary,
        "total_in_class": len(members),
        "unassigned_roll_count_in_class": unassigned_count_in_class,
        "total_selected": len(selected_students),
        "total_eligible": len(eligible_students),
        "duplicate_count": len(selected_students) - len(eligible_students),
        "selected_students": selected_students,
        "eligible_students": eligible_students,
        "eligible_student_ids": [r["student_id"] for r in eligible_students],
        "invalid_or_unassigned": invalid_or_unassigned,
        "excluded_outside_class": excluded_outside_class,
    }
