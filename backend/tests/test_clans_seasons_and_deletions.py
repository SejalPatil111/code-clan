"""Comprehensive verification tests for:
1. Clan-specific leaderboards & strict clan isolation
2. Automatic 15-day XP seasons, boundary assignment, lifetime XP preservation,
   missed-run catch-up, idempotency, and historical season snapshots
3. Admin Clan Management & permanent clan deletion with impact preview,
   report export reference, verified backup, shared-student & shared-resource protection
4. Teacher Archive & Permanent Delete for Coding Practice Questions, Assignments,
   Practicals, and Coding Tests (including existing submissions, active test guard,
   active grading guard, and shared question protection)
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Stub optional heavy deps if absent in minimal venv
for _opt_mod in ("openpyxl", "reportlab", "docx", "PIL"):
    if _opt_mod not in sys.modules:
        try:
            __import__(_opt_mod)
        except ImportError:
            _stub = types.ModuleType(_opt_mod)
            if _opt_mod == "openpyxl":
                _stub.load_workbook = lambda *a, **kw: None
            sys.modules[_opt_mod] = _stub

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    AuditLog,
    ClanDeletionJob,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Course,
    CourseActivity,
    CourseMembership,
    LeaderboardSeason,
    LeaderboardSeasonResult,
    MentorConversation,
    MentorMessage,
    Problem,
    ProblemDataset,
    ProctoringEvent,
    StudentPenalty,
    Submission,
    SubmissionResult,
    TestCase,
    User,
)
from app.routers.clan_management import (
    PermanentClanDeleteRequest,
    archive_clan,
    get_admin_clans,
    get_clan_deletion_preview,
    permanently_delete_clan,
)
from app.routers.data_management import list_audit_logs, run_verified_backup
from app.routers.leaderboard_seasons import (
    get_clan_leaderboard,
    get_clan_season_results,
    list_leaderboard_clans,
)
from app.routers.teacher_crud import (
    archive_assignment,
    archive_coding_test,
    archive_practical,
    archive_problem,
    get_content_deletion_impact,
)
from app.services.leaderboard_seasons import (
    SEASON_DURATION_DAYS,
    build_clan_leaderboard_payload,
    ensure_active_season_for_clan,
    run_season_transitions_for_all_clans,
)


class _DummyRequest:
    def __init__(self):
        self.client = type("Client", (), {"host": "127.0.0.1"})()
        self.headers = {}


class TestClansSeasonsAndDeletions(unittest.TestCase):
    def setUp(self):
        self._tmp_backup_dir = tempfile.TemporaryDirectory()
        os.environ["BACKUP_DIR"] = self._tmp_backup_dir.name

        self.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=self.engine)
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        self.db = SessionLocal()
        self.req = _DummyRequest()

        self.admin = User(name="Admin One", email="admin@college.edu", role="admin", is_active=True)
        self.teacher = User(name="Prof. Sejal", email="sejal@college.edu", role="teacher", is_active=True)
        self.other_teacher = User(name="Prof. Other", email="other@college.edu", role="teacher", is_active=True)
        self.fy_s1 = User(name="FY Student A", email="fy1@college.edu", role="student", is_active=True)
        self.fy_s2 = User(name="FY Student B", email="fy2@college.edu", role="student", is_active=True)
        self.sy_s1 = User(name="SY Student D", email="sy1@college.edu", role="student", is_active=True)
        self.shared_stu = User(name="Shared Student", email="shared@college.edu", role="student", is_active=True)
        self.db.add_all([
            self.admin, self.teacher, self.other_teacher,
            self.fy_s1, self.fy_s2, self.sy_s1, self.shared_stu,
        ])
        self.db.flush()

        self.clan_fy = Course(
            name="First Year Clan",
            academic_year="First Year",
            department="Computer Engineering",
            division="A",
            batch="2026",
            created_by=self.teacher.id,
            owner_id=self.teacher.id,
            status="active",
        )
        self.clan_sy = Course(
            name="Second Year Clan",
            academic_year="Second Year",
            department="Computer Engineering",
            division="A",
            batch="2025",
            created_by=self.teacher.id,
            owner_id=self.teacher.id,
            status="active",
        )
        self.db.add_all([self.clan_fy, self.clan_sy])
        self.db.flush()

        # Memberships: fy_s1, fy_s2, shared_stu in FY; sy_s1, shared_stu in SY
        self.db.add_all([
            CourseMembership(course_id=self.clan_fy.id, user_id=self.teacher.id, role="teacher", teacher_role="owner", enrollment_status="active"),
            CourseMembership(course_id=self.clan_sy.id, user_id=self.teacher.id, role="teacher", teacher_role="owner", enrollment_status="active"),
            CourseMembership(course_id=self.clan_fy.id, user_id=self.fy_s1.id, role="student", roll_number="1", enrollment_status="active"),
            CourseMembership(course_id=self.clan_fy.id, user_id=self.fy_s2.id, role="student", roll_number="2", enrollment_status="active"),
            CourseMembership(course_id=self.clan_fy.id, user_id=self.shared_stu.id, role="student", roll_number="3", enrollment_status="active"),
            CourseMembership(course_id=self.clan_sy.id, user_id=self.sy_s1.id, role="student", roll_number="1", enrollment_status="active"),
            CourseMembership(course_id=self.clan_sy.id, user_id=self.shared_stu.id, role="student", roll_number="2", enrollment_status="active"),
        ])

        self.prob_shared = Problem(
            title="Shared Array Sum",
            description="Sum array",
            difficulty="Easy",
            topic="Arrays",
            created_by=self.teacher.id,
        )
        self.prob_exclusive = Problem(
            title="Standalone Practice Problem",
            description="Practice only",
            difficulty="Easy",
            topic="Loops",
            created_by=self.teacher.id,
        )
        self.db.add_all([self.prob_shared, self.prob_exclusive])
        self.db.flush()

        self.tc_shared = TestCase(problem_id=self.prob_shared.id, input="1 2", expected_output="3", is_hidden=False)
        self.tc_excl = TestCase(problem_id=self.prob_exclusive.id, input="5", expected_output="5", is_hidden=False)
        self.ds_excl = ProblemDataset(
            problem_id=self.prob_exclusive.id,
            filename="data.csv",
            visibility="public",
            size_bytes=512,
            content_b64=base64.b64encode(b"x" * 512).decode(),
        )
        self.db.add_all([self.tc_shared, self.tc_excl, self.ds_excl])

        self.db.add_all([
            CourseActivity(course_id=self.clan_fy.id, activity_type="problem", activity_id=self.prob_shared.id, assigned_by=self.teacher.id),
            CourseActivity(course_id=self.clan_sy.id, activity_type="problem", activity_id=self.prob_shared.id, assigned_by=self.teacher.id),
        ])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self._tmp_backup_dir.cleanup()

    # ---------------------------------------------------------
    # 1. CLAN-SPECIFIC LEADERBOARD & ISOLATION
    # ---------------------------------------------------------
    def test_clan_leaderboards_are_isolated_and_authorized(self):
        now = datetime(2026, 1, 1, 10, 0, 0)
        ensure_active_season_for_clan(self.db, self.clan_fy.id, now_utc=now)
        ensure_active_season_for_clan(self.db, self.clan_sy.id, now_utc=now)

        # FY Student A solves problem in FY; SY Student D solves problem in SY
        self.db.add_all([
            Submission(
                user_id=self.fy_s1.id, problem_id=self.prob_shared.id, code="print(3)", language="python",
                status="Accepted", score=10.0, passed_count=1, total_count=1, submission_type="practice",
                submitted_at=now + timedelta(hours=2),
            ),
            Submission(
                user_id=self.sy_s1.id, problem_id=self.prob_shared.id, code="print(3)", language="python",
                status="Accepted", score=10.0, passed_count=1, total_count=1, submission_type="practice",
                submitted_at=now + timedelta(hours=3),
            ),
        ])
        self.db.commit()

        # Student in FY sees ONLY FY clan in list
        fy_clans = list_leaderboard_clans(db=self.db, current_user=self.fy_s1)
        self.assertEqual([c["id"] for c in fy_clans], [self.clan_fy.id])

        # Student in FY is BLOCKED from viewing SY clan leaderboard
        with self.assertRaises(HTTPException) as ctx:
            get_clan_leaderboard(self.clan_sy.id, db=self.db, current_user=self.fy_s1)
        self.assertEqual(ctx.exception.status_code, 403)

        # FY leaderboard contains ONLY FY students (no SY student D)
        fy_board = build_clan_leaderboard_payload(self.db, self.clan_fy, current_user=self.fy_s1, now_utc=now + timedelta(days=1))
        fy_uids = [r["user_id"] for r in fy_board["current_season_rankings"]]
        self.assertIn(self.fy_s1.id, fy_uids)
        self.assertNotIn(self.sy_s1.id, fy_uids)
        self.assertEqual(fy_board["current_season_rankings"][0]["user_id"], self.fy_s1.id)
        self.assertEqual(fy_board["current_season_rankings"][0]["seasonal_xp"], 10)
        self.assertEqual(fy_board["current_user_position"]["rank"], 1)

    # ---------------------------------------------------------
    # 2. 15-DAY SEASONS, BOUNDARY XP, LIFETIME XP & CATCH-UP
    # ---------------------------------------------------------
    def test_15_day_season_transitions_preserve_lifetime_xp_and_history(self):
        t0 = datetime(2026, 2, 1, 0, 0, 0)
        s1, trans = ensure_active_season_for_clan(self.db, self.clan_fy.id, now_utc=t0)
        self.db.commit()
        self.assertEqual(s1.season_number, 1)
        self.assertEqual(s1.end_at, t0 + timedelta(days=SEASON_DURATION_DAYS))
        self.assertEqual(trans, 0)

        # Submission during Season 1 (Day 5)
        self.db.add(
            Submission(
                user_id=self.fy_s1.id, problem_id=self.prob_shared.id, code="print(3)", language="python",
                status="Accepted", score=10.0, passed_count=1, total_count=1, submission_type="practice",
                submitted_at=t0 + timedelta(days=5),
            )
        )
        # Submission at EXACT Season 1 end boundary -> must belong ONLY to Season 2
        self.db.add(
            Submission(
                user_id=self.fy_s2.id, problem_id=self.prob_shared.id, code="print(3)", language="python",
                status="Accepted", score=10.0, passed_count=1, total_count=1, submission_type="practice",
                submitted_at=t0 + timedelta(days=15),
            )
        )
        self.db.commit()

        # Advance time to Day 16 -> Season 1 completes, Season 2 becomes active
        t16 = t0 + timedelta(days=16)
        summary = run_season_transitions_for_all_clans(self.db, now_utc=t16)
        self.assertGreaterEqual(summary["transitions_performed"], 1)

        # Idempotency: running again at t16 produces 0 transitions and no duplicate seasons
        summary2 = run_season_transitions_for_all_clans(self.db, now_utc=t16)
        self.assertEqual(summary2["transitions_performed"], 0)

        board = build_clan_leaderboard_payload(self.db, self.clan_fy, current_user=self.teacher, now_utc=t16)
        self.assertEqual(board["current_season"]["season_number"], 2)
        self.assertEqual(board["current_season"]["timezone"], "Asia/Kolkata")
        self.assertIn("IST", board["current_season"]["start_at_ist"])

        # Season 2: fy_s2 has 10 seasonal XP (boundary submission), fy_s1 has 0 seasonal XP
        s2_map = {r["user_id"]: r for r in board["current_season_rankings"]}
        self.assertEqual(s2_map[self.fy_s2.id]["seasonal_xp"], 10)
        self.assertEqual(s2_map[self.fy_s1.id]["seasonal_xp"], 0)

        # Lifetime XP of fy_s1 is NEVER reset (still 10 XP!)
        self.assertEqual(s2_map[self.fy_s1.id]["lifetime_xp"], 10)
        lt_map = {r["user_id"]: r for r in board["lifetime_rankings"]}
        self.assertEqual(lt_map[self.fy_s1.id]["lifetime_xp"], 10)

        # Historical Season 1 preserved in previous_seasons
        self.assertEqual(len(board["previous_seasons"]), 1)
        prev_s1 = board["previous_seasons"][0]
        self.assertEqual(prev_s1["season_number"], 1)
        prev_s1_map = {r["user_id"]: r for r in prev_s1["rankings"]}
        self.assertEqual(prev_s1_map[self.fy_s1.id]["seasonal_xp"], 10)
        self.assertEqual(prev_s1_map[self.fy_s2.id]["seasonal_xp"], 0)

        # Missed-run catch-up (+35 days -> jumps cleanly to Season 4 without overlap)
        t50 = t0 + timedelta(days=50)
        s_active, catchup_count = ensure_active_season_for_clan(self.db, self.clan_fy.id, now_utc=t50)
        self.db.commit()
        self.assertEqual(s_active.season_number, 4)
        self.assertEqual(catchup_count, 2)
        active_cnt = self.db.query(LeaderboardSeason).filter(
            LeaderboardSeason.course_id == self.clan_fy.id,
            LeaderboardSeason.status == "active",
        ).count()
        self.assertEqual(active_cnt, 1)

        # Verify season results endpoint works
        hist_res = get_clan_season_results(self.clan_fy.id, prev_s1["id"], db=self.db, current_user=self.teacher)
        self.assertEqual(hist_res["season"]["season_number"], 1)

    # ---------------------------------------------------------
    # 3. ADMIN PERMANENT CLAN DELETION
    # ---------------------------------------------------------
    def test_admin_permanent_clan_deletion_workflow_and_protections(self):
        # Add FY-exclusive assignment, submission, mentor conv, and season
        asgn_fy = Assignment(title="FY Only Assignment", created_by=self.teacher.id)
        self.db.add(asgn_fy)
        self.db.flush()
        self.db.add(CourseActivity(course_id=self.clan_fy.id, activity_type="assignment", activity_id=asgn_fy.id, assigned_by=self.teacher.id))
        self.db.add(AssignmentStudent(assignment_id=asgn_fy.id, student_id=self.fy_s1.id, status="submitted"))
        self.db.add(Submission(
            user_id=self.fy_s1.id, problem_id=self.prob_shared.id, code="x" * 2048, language="python",
            status="Accepted", score=10.0, submission_type="assignment", assignment_id=asgn_fy.id,
        ))
        conv = MentorConversation(user_id=self.fy_s1.id, title="Help")
        self.db.add(conv)
        self.db.flush()
        self.db.add(MentorMessage(conversation_id=conv.id, role="user", content="help"))
        ensure_active_season_for_clan(self.db, self.clan_fy.id)
        self.db.commit()

        # Admin clan listing
        clans_list = get_admin_clans(db=self.db, _admin=self.admin)
        self.assertEqual(len(clans_list), 2)

        # Deletion preview
        prev = get_clan_deletion_preview(self.clan_fy.id, db=self.db, _admin=self.admin)
        self.assertEqual(prev["total_students"], 3)
        self.assertEqual(prev["exclusive_student_count"], 2)  # fy_s1, fy_s2
        self.assertEqual(prev["protected_student_count"], 1)  # shared_stu
        self.assertEqual(prev["exclusive_activities"]["assignments"], 1)

        backup = run_verified_backup(self.req, db=self.db, admin=self.admin)

        # Wrong confirmation phrase blocked
        with self.assertRaises(HTTPException) as ctx:
            permanently_delete_clan(
                self.clan_fy.id,
                PermanentClanDeleteRequest(
                    backup_id=backup["backup_id"],
                    report_export_ref="CLAN-1-EXPORT.xlsx",
                    confirmation_phrase="WRONG",
                ),
                self.req,
                db=self.db,
                admin=self.admin,
            )
        self.assertEqual(ctx.exception.status_code, 400)

        # Capture IDs before deletion (ORM instances expire once rows are deleted)
        clan_fy_id = self.clan_fy.id
        fy_s1_id = self.fy_s1.id
        asgn_fy_id = asgn_fy.id

        # Valid deletion succeeds
        res = permanently_delete_clan(
            clan_fy_id,
            PermanentClanDeleteRequest(
                backup_id=backup["backup_id"],
                report_export_ref="CLAN-1-EXPORT.xlsx",
                confirmation_phrase="DELETE ENTIRE CLAN",
            ),
            self.req,
            db=self.db,
            admin=self.admin,
        )
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["student_accounts_deleted"], 2)
        self.assertEqual(res["protected_students_skipped"], 1)
        self.assertGreater(res["logical_bytes_deleted"], 0)

        # FY clan and exclusive students deleted; shared student, SY student, teacher, admin & shared problem preserved!
        self.assertIsNone(self.db.query(Course).filter(Course.id == clan_fy_id).first())
        self.assertIsNone(self.db.query(User).filter(User.id == fy_s1_id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.shared_stu.id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.sy_s1.id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.teacher.id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.admin.id).first())
        self.assertIsNotNone(self.db.query(Problem).filter(Problem.id == self.prob_shared.id).first())
        self.assertIsNone(self.db.query(Assignment).filter(Assignment.id == asgn_fy_id).first())

        # Audit log & job persisted
        job = self.db.query(ClanDeletionJob).filter(ClanDeletionJob.id == res["job_id"]).first()
        self.assertEqual(job.status, "completed")
        logs = list_audit_logs(action="clan_permanently_deleted", actor_id=None, limit=10, skip=0, db=self.db, _admin=self.admin)
        self.assertEqual(logs["total"], 1)

    # ---------------------------------------------------------
    # 4. TEACHER PERMANENT DELETE FOR ALL 4 ACADEMIC ACTIVITIES
    # ---------------------------------------------------------
    def test_teacher_permanent_delete_all_four_activities_with_submissions_and_safeguards(self):
        # 4a. Coding Practice Question with submissions (unreferenced -> deletable)
        sub_p = Submission(
            user_id=self.fy_s1.id, problem_id=self.prob_exclusive.id, code="print(5)" * 100, language="python",
            status="Accepted", score=10.0, submission_type="practice",
        )
        self.db.add(sub_p)
        self.db.flush()
        self.db.add(SubmissionResult(submission_id=sub_p.id, test_case_id=self.tc_excl.id, status="Accepted"))
        self.db.commit()

        # Unauthorized teacher blocked
        with self.assertRaises(HTTPException) as ctx:
            archive_problem(self.prob_exclusive.id, self.req, permanent=True, db=self.db, current_user=self.other_teacher)
        self.assertEqual(ctx.exception.status_code, 403)

        impact_p = get_content_deletion_impact("problem", self.prob_exclusive.id, db=self.db, current_user=self.teacher)
        self.assertTrue(impact_p["can_permanently_delete"])
        self.assertTrue(impact_p["has_student_records"])
        self.assertGreater(impact_p["estimated_reclaimable_bytes"], 0)

        excl_pid = self.prob_exclusive.id
        sub_p_id = sub_p.id
        res_p = archive_problem(excl_pid, self.req, permanent=True, db=self.db, current_user=self.teacher)
        self.assertFalse(res_p.archived)
        self.assertGreater(res_p.reclaimed_bytes, 0)
        self.assertIsNone(self.db.query(Problem).filter(Problem.id == excl_pid).first())
        self.assertIsNone(self.db.query(Submission).filter(Submission.id == sub_p_id).first())

        # 4b. Assignment WITH submissions -> permanently deletable, shared problem preserved
        asgn = Assignment(title="A1", created_by=self.teacher.id)
        self.db.add(asgn)
        self.db.flush()
        self.db.add(AssignmentProblem(assignment_id=asgn.id, problem_id=self.prob_shared.id, marks=10.0))
        self.db.add(AssignmentStudent(assignment_id=asgn.id, student_id=self.fy_s1.id, status="submitted"))
        sub_a = Submission(
            user_id=self.fy_s1.id, problem_id=self.prob_shared.id, code="a" * 500, language="python",
            status="Accepted", score=10.0, submission_type="assignment", assignment_id=asgn.id,
        )
        self.db.add(sub_a)
        self.db.commit()

        asgn_id = asgn.id
        res_a = archive_assignment(asgn_id, self.req, permanent=True, db=self.db, current_user=self.teacher)
        self.assertFalse(res_a.archived)
        self.assertEqual(res_a.deleted_counts["submissions"], 1)
        self.assertIsNone(self.db.query(Assignment).filter(Assignment.id == asgn_id).first())
        self.assertIsNotNone(self.db.query(Problem).filter(Problem.id == self.prob_shared.id).first())

        # 4c. Practical WITH submissions & Base64 attachment -> permanently deletable
        prac = AcademicPractical(
            practical_number=1, title="P1", subject_name="DSA", problem_id=self.prob_shared.id, created_by=self.teacher.id,
        )
        self.db.add(prac)
        self.db.flush()
        self.db.add(AcademicPracticalStudent(
            practical_id=prac.id, student_id=self.fy_s1.id, status="Evaluated", marks_obtained=9.0,
            attachment_filename="report.pdf", attachment_content_b64=base64.b64encode(b"PDF" * 400).decode(),
        ))
        self.db.commit()

        prac_id = prac.id
        res_pr = archive_practical(prac_id, self.req, permanent=True, db=self.db, current_user=self.teacher)
        self.assertFalse(res_pr.archived)
        self.assertGreater(res_pr.reclaimed_bytes, 0)
        self.assertIsNone(self.db.query(AcademicPractical).filter(AcademicPractical.id == prac_id).first())
        self.assertIsNotNone(self.db.query(Problem).filter(Problem.id == self.prob_shared.id).first())

        # 4d. Coding Test: BLOCKED while in_progress, ALLOWED after attempt completed
        test = CodingTest(title="CT1", duration=60, created_by=self.teacher.id)
        self.db.add(test)
        self.db.flush()
        self.db.add(CodingTestProblem(coding_test_id=test.id, problem_id=self.prob_shared.id, marks=10.0))
        cts = CodingTestStudent(coding_test_id=test.id, student_id=self.fy_s1.id, status="in_progress")
        self.db.add(cts)
        self.db.flush()
        self.db.add(ProctoringEvent(coding_test_id=test.id, attempt_id=cts.id, student_id=self.fy_s1.id, event_type="tab_switch"))
        self.db.commit()

        impact_t = get_content_deletion_impact("coding_test", test.id, db=self.db, current_user=self.teacher)
        self.assertFalse(impact_t["can_permanently_delete"])
        with self.assertRaises(HTTPException) as ctx:
            archive_coding_test(test.id, self.req, permanent=True, db=self.db, current_user=self.teacher)
        self.assertEqual(ctx.exception.status_code, 409)

        # Complete attempt -> now permanent delete succeeds
        test_id = test.id
        cts.status = "completed"
        self.db.commit()
        res_t = archive_coding_test(test_id, self.req, permanent=True, db=self.db, current_user=self.teacher)
        self.assertFalse(res_t.archived)
        self.assertEqual(res_t.deleted_counts["proctoring_events"], 1)
        self.assertIsNone(self.db.query(CodingTest).filter(CodingTest.id == test_id).first())
        self.assertIsNotNone(self.db.query(Problem).filter(Problem.id == self.prob_shared.id).first())


if __name__ == "__main__":
    unittest.main()
