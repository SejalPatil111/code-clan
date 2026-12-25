"""Clan-Specific Leaderboards & Automatic 15-Day XP Season Engine.

Key guarantees:
- Strict clan isolation: every clan (`courses.id`) has its own independent leaderboard
  and its own 15-day season timeline. Students never appear in another clan's leaderboard.
- Dual XP model:
  * Lifetime XP: total XP earned across the student's CodeClan journey; NEVER reset.
  * Seasonal XP: XP earned strictly within `[season.start_at, season.end_at)` for the clan.
- Idempotent, restart-safe automatic transitions:
  * Continuous, non-overlapping 15-day windows.
  * Catches up across missed scheduler runs or restarts without creating duplicate seasons.
  * Snapshots final rankings into `leaderboard_season_results` before opening the next season.
- Business timezone: timestamps are stored in UTC and formatted for display in Asia/Kolkata (IST).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from zoneinfo import ZoneInfo
    IST_TZ = ZoneInfo("Asia/Kolkata")
except Exception:
    IST_TZ = timezone(timedelta(hours=5, minutes=30))

from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.audit import audit
from app.grading.comparison import STATUS_ACCEPTED, TERMINAL_STATUSES
from app.models import (
    CodingTestStudent,
    Course,
    CourseMembership,
    LeaderboardSeason,
    LeaderboardSeasonResult,
    StudentPenalty,
    Submission,
    User,
)
from app.services.courses import (
    COMPLETED_TEST_STATUSES,
    XP_PER_PROBLEM,
    get_course_activity_ids,
)

logger = logging.getLogger("codeclan.seasons")

SEASON_DURATION_DAYS = 15
BUSINESS_TIMEZONE = "Asia/Kolkata"
TIE_BREAKING_RULE = (
    "Ranked by highest XP, then most problems solved, then most coding tests completed, "
    "then earliest registered student ID."
)


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def format_ist(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    aware_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    ist_dt = aware_utc.astimezone(IST_TZ)
    return ist_dt.strftime("%d %b %Y, %I:%M %p IST")


def format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    aware_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware_utc.isoformat().replace("+00:00", "Z")


def serialize_season(season: LeaderboardSeason, *, now_utc: Optional[datetime] = None) -> Dict[str, Any]:
    now = _to_naive_utc(now_utc) or _utc_now_naive()
    remaining_seconds = 0
    if season.status == "active" and season.end_at > now:
        remaining_seconds = int((season.end_at - now).total_seconds())
    return {
        "id": season.id,
        "course_id": season.course_id,
        "season_number": season.season_number,
        "name": season.name,
        "status": season.status,
        "start_at_utc": format_utc_iso(season.start_at),
        "end_at_utc": format_utc_iso(season.end_at),
        "start_at_ist": format_ist(season.start_at),
        "end_at_ist": format_ist(season.end_at),
        "created_at_utc": format_utc_iso(season.created_at),
        "completed_at_utc": format_utc_iso(season.completed_at),
        "completed_at_ist": format_ist(season.completed_at),
        "remaining_seconds": remaining_seconds,
        "duration_days": SEASON_DURATION_DAYS,
        "timezone": BUSINESS_TIMEZONE,
    }


# =========================================================
# CLAN XP CALCULATION (SEASONAL WINDOW & LIFETIME)
# =========================================================

def compute_clan_window_xp(
    db: Session,
    course_id: int,
    *,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    show_email: bool = False,
) -> List[Dict[str, Any]]:
    """
    Compute deterministic clan-scoped XP strictly for active student members of `course_id`
    and activities mapped to `course_id`.

    - When `start_at` and `end_at` are provided: computes Seasonal XP strictly in `[start_at, end_at)`.
    - When both are None: computes Lifetime Clan XP (never reset).
    """
    memberships = (
        db.query(CourseMembership)
        .filter(
            CourseMembership.course_id == course_id,
            CourseMembership.role == "student",
            CourseMembership.enrollment_status == "active",
        )
        .all()
    )
    if not memberships:
        return []

    roll_by_uid = {m.user_id: m.roll_number for m in memberships}
    student_ids = list(roll_by_uid.keys())
    students = (
        db.query(User)
        .filter(User.id.in_(student_ids), User.role == "student", User.is_active.is_(True))
        .all()
    )
    if not students:
        return []

    active_sids = [u.id for u in students]
    act_ids = get_course_activity_ids(db, course_id)
    asgn_ids = act_ids["assignment"]
    prac_ids = act_ids["practical"]
    test_ids = act_ids["coding_test"]
    direct_prob_ids = act_ids["problem"]

    win_start = _to_naive_utc(start_at)
    win_end = _to_naive_utc(end_at)

    # 1. Submissions within window
    sub_q = db.query(Submission).filter(
        Submission.user_id.in_(active_sids),
        Submission.status.in_(TERMINAL_STATUSES),
    )
    if win_start is not None:
        sub_q = sub_q.filter(Submission.submitted_at >= win_start)
    if win_end is not None:
        sub_q = sub_q.filter(Submission.submitted_at < win_end)

    subs_by_stu: Dict[int, List[Submission]] = defaultdict(list)
    for s in sub_q.all():
        belongs = (
            (s.submission_type == "assignment" and s.assignment_id in asgn_ids)
            or (s.submission_type == "practical" and s.practical_id in prac_ids)
            or (s.submission_type == "coding_test" and s.coding_test_id in test_ids)
            or (s.submission_type == "practice" and s.problem_id in direct_prob_ids)
        )
        if belongs:
            subs_by_stu[s.user_id].append(s)

    # 2. Completed coding tests within window
    cts_by_stu: Dict[int, List[CodingTestStudent]] = defaultdict(list)
    if test_ids:
        cts_rows = (
            db.query(CodingTestStudent)
            .filter(
                CodingTestStudent.student_id.in_(active_sids),
                CodingTestStudent.coding_test_id.in_(test_ids),
                CodingTestStudent.status.in_(COMPLETED_TEST_STATUSES),
            )
            .all()
        )
        for c in cts_rows:
            ts = _to_naive_utc(c.xp_awarded_at or c.submitted_at)
            if win_start is not None and (ts is None or ts < win_start):
                continue
            if win_end is not None and (ts is None or ts >= win_end):
                continue
            cts_by_stu[c.student_id].append(c)

    # 3. Non-excused XP penalties for clan activities within window
    pen_q = db.query(StudentPenalty).filter(
        StudentPenalty.student_id.in_(active_sids),
        StudentPenalty.excused.is_(False),
        StudentPenalty.status.in_(("late", "missed")),
    )
    if win_start is not None:
        pen_q = pen_q.filter(StudentPenalty.effective_at >= win_start)
    if win_end is not None:
        pen_q = pen_q.filter(StudentPenalty.effective_at < win_end)

    xp_ded_by_stu: Dict[int, int] = defaultdict(int)
    for p in pen_q.all():
        if (
            (p.activity_type == "assignment" and p.activity_id in asgn_ids)
            or (p.activity_type == "practical" and p.activity_id in prac_ids)
            or (p.activity_type == "coding_test" and p.activity_id in test_ids)
        ):
            xp_ded_by_stu[p.student_id] += int(p.xp_deduction or 0)

    rows: List[Dict[str, Any]] = []
    for stu in students:
        sid = stu.id
        best_non_test_ratio: Dict[Tuple[str, int, int], float] = {}
        best_test_score: Dict[Tuple[int, int], float] = {}
        solved_pids: Set[int] = set()

        for s in subs_by_stu.get(sid, []):
            if s.status == STATUS_ACCEPTED:
                solved_pids.add(s.problem_id)
            if s.submission_type == "coding_test" and s.coding_test_id:
                k = (s.coding_test_id, s.problem_id)
                sc = float(s.score or 0.0)
                if sc > best_test_score.get(k, 0.0):
                    best_test_score[k] = sc
            else:
                ctx_id = s.assignment_id or s.practical_id or 0
                k = (s.submission_type, int(ctx_id), s.problem_id)
                if s.total_count and s.total_count > 0 and s.passed_count and s.passed_count > 0:
                    ratio = min(1.0, float(s.passed_count) / float(s.total_count))
                elif s.status == STATUS_ACCEPTED:
                    ratio = 1.0
                else:
                    ratio = 0.0
                if ratio > best_non_test_ratio.get(k, 0.0):
                    best_non_test_ratio[k] = ratio

        non_test_xp = sum(XP_PER_PROBLEM * r for r in best_non_test_ratio.values())

        test_score_sum: Dict[int, float] = defaultdict(float)
        for (tid, _pid), sc in best_test_score.items():
            test_score_sum[tid] += sc

        completed_rows = cts_by_stu.get(sid, [])
        for cts in completed_rows:
            if getattr(cts, "xp_awarded", False):
                amt = float(getattr(cts, "xp_awarded_amount", 10) or 10)
                test_score_sum[cts.coding_test_id] = max(test_score_sum.get(cts.coding_test_id, 0.0), amt)

        gross_xp = int(round(non_test_xp + sum(test_score_sum.values())))
        xp_ded = int(xp_ded_by_stu.get(sid, 0))
        net_xp = max(0, gross_xp - xp_ded)

        rows.append(
            {
                "user_id": sid,
                "name": stu.name,
                "email": stu.email if show_email else None,
                "roll_number": roll_by_uid.get(sid),
                "role": stu.role,
                "tests_completed": len({c.coding_test_id for c in completed_rows}),
                "problems_solved": len(solved_pids),
                "gross_xp": gross_xp,
                "xp_deducted": xp_ded,
                "xp": net_xp,
            }
        )

    # Deterministic tie-breaking: XP desc, problems_solved desc, tests_completed desc, user_id asc
    rows.sort(key=lambda r: (-r["xp"], -r["problems_solved"], -r["tests_completed"], r["user_id"]))
    for idx, r in enumerate(rows, start=1):
        r["rank"] = idx
    return rows


# =========================================================
# SEASON TRANSITIONS (IDEMPOTENT & RESTART-SAFE)
# =========================================================

def _snapshot_season_results(
    db: Session,
    season: LeaderboardSeason,
    *,
    now_utc: datetime,
) -> int:
    """Persist final rankings for a closing season into `leaderboard_season_results`."""
    seasonal_rows = compute_clan_window_xp(
        db,
        season.course_id,
        start_at=season.start_at,
        end_at=season.end_at,
        show_email=False,
    )
    lifetime_rows = compute_clan_window_xp(
        db,
        season.course_id,
        start_at=None,
        end_at=None,
        show_email=False,
    )
    lifetime_by_uid = {r["user_id"]: r["xp"] for r in lifetime_rows}

    existing_sids = {
        sid
        for (sid,) in db.query(LeaderboardSeasonResult.student_id)
        .filter(LeaderboardSeasonResult.season_id == season.id)
        .all()
    }
    written = 0
    for r in seasonal_rows:
        if r["user_id"] in existing_sids:
            continue
        db.add(
            LeaderboardSeasonResult(
                season_id=season.id,
                course_id=season.course_id,
                student_id=r["user_id"],
                student_name=r["name"],
                roll_number=r.get("roll_number"),
                rank=r["rank"],
                seasonal_xp=r["xp"],
                lifetime_xp=lifetime_by_uid.get(r["user_id"], r["xp"]),
                problems_solved=r["problems_solved"],
                tests_completed=r["tests_completed"],
                xp_deducted=r["xp_deducted"],
                recorded_at=now_utc,
            )
        )
        written += 1
    db.flush()
    return written


def ensure_active_season_for_clan(
    db: Session,
    course_id: int,
    *,
    now_utc: Optional[datetime] = None,
    actor_id: Optional[int] = None,
) -> Tuple[LeaderboardSeason, int]:
    """
    Ensure `course_id` has exactly ONE active 15-day season at `now_utc`.
    - Creates Season 1 if none exist.
    - Closes any expired active season(s) in continuous 15-day steps, snapshotting
      historical results and creating the next season.
    Returns `(active_season, transitions_performed)`.
    """
    now = _to_naive_utc(now_utc) or _utc_now_naive()
    transitions = 0

    active_list = (
        db.query(LeaderboardSeason)
        .filter(
            LeaderboardSeason.course_id == course_id,
            LeaderboardSeason.status == "active",
        )
        .order_by(LeaderboardSeason.season_number.desc())
        .all()
    )

    # Guard against any pre-existing duplicate active rows: keep newest, close older ones
    if len(active_list) > 1:
        for extra in active_list[1:]:
            _snapshot_season_results(db, extra, now_utc=now)
            extra.status = "completed"
            extra.completed_at = now
        db.flush()
        active = active_list[0]
    elif len(active_list) == 1:
        active = active_list[0]
    else:
        latest = (
            db.query(LeaderboardSeason)
            .filter(LeaderboardSeason.course_id == course_id)
            .order_by(LeaderboardSeason.season_number.desc())
            .first()
        )
        if latest is None:
            start_at = now
            next_num = 1
        else:
            start_at = latest.end_at if latest.end_at and latest.end_at <= now else now
            next_num = latest.season_number + 1

        active = LeaderboardSeason(
            course_id=course_id,
            season_number=next_num,
            name=f"Season {next_num}",
            start_at=start_at,
            end_at=start_at + timedelta(days=SEASON_DURATION_DAYS),
            status="active",
            created_at=now,
        )
        db.add(active)
        db.flush()
        audit(
            "leaderboard_season_created",
            actor_id=actor_id,
            actor_role="system" if actor_id is None else "admin",
            target_id=course_id,
            db=db,
            season_id=active.id,
            season_number=active.season_number,
            start_at=format_utc_iso(active.start_at),
            end_at=format_utc_iso(active.end_at),
        )

    # Catch up any expired 15-day periods continuously without overlap
    max_catchup = 500
    while active.end_at <= now and transitions < max_catchup:
        recorded_count = _snapshot_season_results(db, active, now_utc=now)
        active.status = "completed"
        active.completed_at = now
        db.flush()

        audit(
            "leaderboard_season_completed",
            actor_id=actor_id,
            actor_role="system" if actor_id is None else "admin",
            target_id=course_id,
            db=db,
            season_id=active.id,
            season_number=active.season_number,
            participants_recorded=recorded_count,
        )

        next_start = active.end_at
        next_end = next_start + timedelta(days=SEASON_DURATION_DAYS)
        next_num = active.season_number + 1
        new_season = LeaderboardSeason(
            course_id=course_id,
            season_number=next_num,
            name=f"Season {next_num}",
            start_at=next_start,
            end_at=next_end,
            status="active",
            created_at=now,
        )
        db.add(new_season)
        db.flush()

        audit(
            "leaderboard_season_transition",
            actor_id=actor_id,
            actor_role="system" if actor_id is None else "admin",
            target_id=course_id,
            db=db,
            from_season=active.season_number,
            to_season=new_season.season_number,
            new_start_at=format_utc_iso(new_season.start_at),
            new_end_at=format_utc_iso(new_season.end_at),
        )
        active = new_season
        transitions += 1

    return active, transitions


def run_season_transitions_for_all_clans(
    db: Session,
    *,
    now_utc: Optional[datetime] = None,
    actor_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Run idempotent 15-day season check & transitions across all active clans."""
    now = _to_naive_utc(now_utc) or _utc_now_naive()
    clans = db.query(Course.id).filter(Course.status == "active").all()
    total_transitions = 0
    errors: List[Dict[str, Any]] = []

    for (cid,) in clans:
        try:
            _, count = ensure_active_season_for_clan(db, cid, now_utc=now, actor_id=actor_id)
            db.commit()
            total_transitions += count
        except Exception as exc:
            db.rollback()
            logger.exception("Season transition failed for clan %s", cid)
            errors.append({"course_id": cid, "error": str(exc)[:300]})
            audit(
                "leaderboard_calculation_error",
                actor_id=actor_id,
                actor_role="system" if actor_id is None else "admin",
                target_id=cid,
                outcome="failed",
                error=str(exc)[:300],
            )

    return {
        "clans_checked": len(clans),
        "transitions_performed": total_transitions,
        "errors": errors,
        "checked_at_utc": format_utc_iso(now),
        "checked_at_ist": format_ist(now),
    }


# =========================================================
# FULL CLAN LEADERBOARD PAYLOAD BUILDER
# =========================================================

def build_clan_leaderboard_payload(
    db: Session,
    course: Course,
    *,
    current_user: User,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Build the complete clan-specific leaderboard response containing:
    - Current 15-day season metadata & countdown (Asia/Kolkata + UTC)
    - Current season rankings with rank_delta vs previous completed season
    - Separate Lifetime XP rankings (never reset)
    - Previous completed seasons with preserved final rankings
    - Current student's position (if enrolled)
    """
    now = _to_naive_utc(now_utc) or _utc_now_naive()
    show_email = (current_user.role or "").lower() in ("teacher", "admin")

    active_season, _ = ensure_active_season_for_clan(db, course.id, now_utc=now)
    db.commit()

    # Completed historical seasons (newest first)
    completed_seasons = (
        db.query(LeaderboardSeason)
        .filter(
            LeaderboardSeason.course_id == course.id,
            LeaderboardSeason.status == "completed",
        )
        .order_by(desc(LeaderboardSeason.season_number))
        .limit(12)
        .all()
    )

    prev_rank_map: Dict[int, int] = {}
    if completed_seasons:
        last_completed = completed_seasons[0]
        prev_rows = (
            db.query(LeaderboardSeasonResult.student_id, LeaderboardSeasonResult.rank)
            .filter(LeaderboardSeasonResult.season_id == last_completed.id)
            .all()
        )
        prev_rank_map = {int(uid): int(rk) for uid, rk in prev_rows}

    seasonal_raw = compute_clan_window_xp(
        db,
        course.id,
        start_at=active_season.start_at,
        end_at=active_season.end_at,
        show_email=show_email,
    )
    lifetime_raw = compute_clan_window_xp(
        db,
        course.id,
        start_at=None,
        end_at=None,
        show_email=show_email,
    )
    lifetime_xp_by_uid = {r["user_id"]: r["xp"] for r in lifetime_raw}

    current_rankings: List[Dict[str, Any]] = []
    for r in seasonal_raw:
        prev_rk = prev_rank_map.get(r["user_id"])
        delta = (prev_rk - r["rank"]) if prev_rk is not None else None
        current_rankings.append(
            {
                "rank": r["rank"],
                "previous_rank": prev_rk,
                "rank_delta": delta,
                "user_id": r["user_id"],
                "name": r["name"],
                "email": r["email"],
                "roll_number": r["roll_number"],
                "seasonal_xp": r["xp"],
                "lifetime_xp": lifetime_xp_by_uid.get(r["user_id"], r["xp"]),
                "problems_solved": r["problems_solved"],
                "tests_completed": r["tests_completed"],
                "xp_deducted": r["xp_deducted"],
            }
        )

    lifetime_rankings = [
        {
            "rank": r["rank"],
            "user_id": r["user_id"],
            "name": r["name"],
            "email": r["email"],
            "roll_number": r["roll_number"],
            "lifetime_xp": r["xp"],
            "problems_solved": r["problems_solved"],
            "tests_completed": r["tests_completed"],
            "xp_deducted": r["xp_deducted"],
        }
        for r in lifetime_raw
    ]

    # Previous seasons with preserved top/full results
    previous_seasons_out: List[Dict[str, Any]] = []
    for cs in completed_seasons:
        res_rows = (
            db.query(LeaderboardSeasonResult)
            .filter(LeaderboardSeasonResult.season_id == cs.id)
            .order_by(LeaderboardSeasonResult.rank.asc())
            .all()
        )
        previous_seasons_out.append(
            {
                **serialize_season(cs, now_utc=now),
                "participants_count": len(res_rows),
                "rankings": [
                    {
                        "rank": rr.rank,
                        "user_id": rr.student_id,
                        "name": rr.student_name,
                        "roll_number": rr.roll_number,
                        "seasonal_xp": rr.seasonal_xp,
                        "lifetime_xp": rr.lifetime_xp,
                        "problems_solved": rr.problems_solved,
                        "tests_completed": rr.tests_completed,
                        "xp_deducted": rr.xp_deducted,
                    }
                    for rr in res_rows
                ],
            }
        )

    my_pos = next((r for r in current_rankings if r["user_id"] == current_user.id), None)
    my_lifetime_pos = next((r for r in lifetime_rankings if r["user_id"] == current_user.id), None)

    return {
        "clan": {
            "id": course.id,
            "name": course.name,
            "academic_year": course.academic_year,
            "department": course.department,
            "division": course.division,
            "batch": course.batch,
            "status": course.status,
        },
        "current_season": serialize_season(active_season, now_utc=now),
        "tie_breaking_rule": TIE_BREAKING_RULE,
        "banner_message": "New competition starts every 15 days. Your lifetime XP and achievements remain safe.",
        "current_user_position": my_pos,
        "current_user_lifetime_position": my_lifetime_pos,
        "total_students": len(current_rankings),
        "current_season_rankings": current_rankings,
        "lifetime_rankings": lifetime_rankings,
        "previous_seasons": previous_seasons_out,
    }


# =========================================================
# BACKGROUND SCHEDULER (RESTART-SAFE, NO USER VISIT REQUIRED)
# =========================================================

_scheduler_stop_event = threading.Event()
_scheduler_thread: Optional[threading.Thread] = None


def _scheduler_loop(interval_seconds: int) -> None:
    from app.database import SessionLocal

    while not _scheduler_stop_event.is_set():
        try:
            db = SessionLocal()
            try:
                summary = run_season_transitions_for_all_clans(db)
                if summary["transitions_performed"] > 0:
                    logger.info(
                        "Season scheduler completed %s transition(s) across %s clan(s).",
                        summary["transitions_performed"],
                        summary["clans_checked"],
                    )
            finally:
                db.close()
        except Exception:
            logger.exception("Background season scheduler tick failed")
        _scheduler_stop_event.wait(interval_seconds)


def start_season_scheduler() -> None:
    """Start the background 15-day season transition scheduler (idempotent)."""
    global _scheduler_thread
    if os.getenv("SEASON_SCHEDULER_ENABLED", "true").strip().lower() not in ("1", "true", "yes"):
        return
    if _scheduler_thread is not None and _scheduler_thread.is_alive():
        return
    interval = max(30, int(os.getenv("SEASON_SCHEDULER_INTERVAL_SECONDS", "300")))
    _scheduler_stop_event.clear()
    _scheduler_thread = threading.Thread(
        target=_scheduler_loop,
        args=(interval,),
        name="codeclan-season-scheduler",
        daemon=True,
    )
    _scheduler_thread.start()
    logger.info("Started 15-day leaderboard season scheduler (interval=%ss).", interval)


def stop_season_scheduler() -> None:
    _scheduler_stop_event.set()
