"""Clan-Specific Leaderboards & 15-Day XP Seasons Router."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_admin
from app.database import get_db
from app.models import Course, CourseMembership, LeaderboardSeason, LeaderboardSeasonResult, User
from app.services.courses import get_authorized_course_ids, require_course_member
from app.services.leaderboard_seasons import (
    build_clan_leaderboard_payload,
    run_season_transitions_for_all_clans,
    serialize_season,
)

router = APIRouter(tags=["Clan Leaderboards & Seasons"])


@router.get("/leaderboard/clans")
def list_leaderboard_clans(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    """
    List all clans whose leaderboards the authenticated user is authorized to view:
    - Students: ONLY clans they are actively enrolled in.
    - Teachers: ONLY clans they own or are assigned to.
    - Admins: all clans.
    """
    include_archived = (current_user.role or "").lower() == "admin"
    cids = get_authorized_course_ids(db, current_user, include_archived=include_archived)
    if not cids:
        return []

    clans = (
        db.query(Course)
        .filter(Course.id.in_(cids))
        .order_by(Course.is_legacy.asc(), Course.academic_year.asc(), Course.name.asc())
        .all()
    )
    out: List[Dict[str, Any]] = []
    for c in clans:
        stu_cnt = (
            db.query(CourseMembership.id)
            .filter(
                CourseMembership.course_id == c.id,
                CourseMembership.role == "student",
                CourseMembership.enrollment_status == "active",
            )
            .count()
        )
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "academic_year": c.academic_year,
                "department": c.department,
                "division": c.division,
                "batch": c.batch,
                "status": c.status,
                "student_count": stu_cnt,
            }
        )
    return out


@router.get("/leaderboard/clans/{course_id}")
def get_clan_leaderboard(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Return the independent clan leaderboard with:
    - Current 15-day season rankings (strictly scoped to this clan)
    - Separate Lifetime XP rankings (never reset)
    - Preserved Previous Season Results
    - Current user's rank & rank delta
    """
    course, _role = require_course_member(db, course_id, current_user)
    return build_clan_leaderboard_payload(db, course, current_user=current_user)


@router.get("/leaderboard/clans/{course_id}/seasons/{season_id}")
def get_clan_season_results(
    course_id: int,
    season_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Return preserved historical results for a specific season of an authorized clan."""
    require_course_member(db, course_id, current_user)
    season = (
        db.query(LeaderboardSeason)
        .filter(LeaderboardSeason.id == season_id, LeaderboardSeason.course_id == course_id)
        .first()
    )
    if not season:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Leaderboard season not found for this clan.")

    rows = (
        db.query(LeaderboardSeasonResult)
        .filter(LeaderboardSeasonResult.season_id == season.id)
        .order_by(LeaderboardSeasonResult.rank.asc())
        .all()
    )
    return {
        "season": serialize_season(season),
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
            for rr in rows
        ],
    }


@router.post("/admin/leaderboard/run-transitions")
def trigger_season_transitions(
    _request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Dict[str, Any]:
    """Admin-only idempotent trigger to check & execute any due 15-day season transitions."""
    return run_season_transitions_for_all_clans(db, actor_id=admin.id)
