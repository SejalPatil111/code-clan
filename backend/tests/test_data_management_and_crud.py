"""Comprehensive tests for Student Deletion, Graduated Batch Purge,
Storage Reporting, Persistent Audit Logs, and Academic Content Ownership RBAC.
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

# Allow running offline in minimal venvs where optional export/import libs aren't installed
for _opt_mod in ("openpyxl", "reportlab", "docx", "PIL", "alembic", "alembic.command", "alembic.config"):
    if _opt_mod not in sys.modules:
        try:
            __import__(_opt_mod)
        except ImportError:
            _stub = types.ModuleType(_opt_mod)
            if _opt_mod == "openpyxl":
                _stub.load_workbook = lambda *a, **kw: None
            if _opt_mod == "alembic":
                _stub.command = types.ModuleType("alembic.command")
                _stub.command.upgrade = lambda *a, **kw: None
                _stub.command.stamp = lambda *a, **kw: None
                _stub.config = types.ModuleType("alembic.config")
                class _DummyCfg:
                    def __init__(self, *a, **kw): pass
                    def set_main_option(self, *a, **kw): pass
                _stub.config.Config = _DummyCfg
            if _opt_mod == "alembic.command":
                _stub.upgrade = lambda *a, **kw: None
                _stub.stamp = lambda *a, **kw: None
            if _opt_mod == "alembic.config":
                class _DummyCfg2:
                    def __init__(self, *a, **kw): pass
                    def set_main_option(self, *a, **kw): pass
                _stub.Config = _DummyCfg2
            sys.modules[_opt_mod] = _stub

# Provide a lightweight `main` stub so unit tests run offline without triggering main.py's MySQL startup
if "main" not in sys.modules:
    _main_stub = types.ModuleType("main")
    _main_stub._serialize_problem = lambda p, db=None: {"id": p.id, "title": p.title}
    _main_stub._serialize_assignment = lambda a, db=None, include_all_students=True: {"id": a.id, "title": a.title}
    _main_stub._serialize_coding_test = lambda t, db=None: {"id": t.id, "title": t.title, "duration": t.duration}
    _main_stub._serialize_practical = lambda pr, db=None, current_user=None: {"id": pr.id, "title": pr.title}
    _main_stub._problem_to_response = lambda p, db=None: {"id": p.id, "title": p.title}
    _main_stub._assignment_to_response = lambda a, db=None, current_user=None: {"id": a.id, "title": a.title}
    _main_stub._coding_test_to_response = lambda t, db=None, current_user=None: {"id": t.id, "title": t.title}
    _main_stub._build_problem_response = lambda p, db=None: {"id": p.id, "title": p.title}
    _main_stub._build_assignment_response = lambda a, db=None: {"id": a.id, "title": a.title}
    _main_stub._build_coding_test_response = lambda t, db=None: {"id": t.id, "title": t.title, "duration": t.duration}
    _main_stub._build_practical_response = lambda pr, db=None: {"id": pr.id, "title": pr.title}
    sys.modules["main"] = _main_stub

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.audit import audit
from app.database import Base
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    AuditLog,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Course,
    CourseActivity,
    CourseMembership,
    MentorConversation,
    MentorMessage,
    Problem,
    ProctoringEvent,
    StudentPenalty,
    Submission,
    SubmissionResult,
    User,
)
from app.routers.admin_users import (
    delete_student_permanently,
    get_student_deletion_preview,
)
from app.routers.data_management import (
    BatchPurgeRequest,
    execute_graduated_batch_purge,
    get_storage_report,
    list_audit_logs,
    preview_graduated_batch,
    run_verified_backup,
)
from app.routers.teacher_crud import (
    AssignmentUpdate,
    CodingTestUpdate,
    ProblemUpdate,
    archive_assignment,
    archive_problem,
    get_content_deletion_impact,
    patch_assignment,
    patch_coding_test,
    patch_problem,
)
from app.services.roll_numbers import assign_student_roll_number


class _DummyRequest:
    def __init__(self):
        self.client = type("Client", (), {"host": "127.0.0.1"})()
        self.headers = {}


class TestDataManagementAndCrud(unittest.TestCase):
    def setUp(self):
        self._tmp_backup_dir = tempfile.TemporaryDirectory()
        os.environ["BACKUP_DIR"] = self._tmp_backup_dir.name

        self.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=self.engine)
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        self.db = SessionLocal()
        self.req = _DummyRequest()

        self.admin = User(name="Admin User", email="admin@college.edu", role="admin", is_active=True)
        self.teacher_a = User(name="Prof. A", email="profa@college.edu", role="teacher", is_active=True)
        self.teacher_b = User(name="Prof. B", email="profb@college.edu", role="teacher", is_active=True)
        self.teacher_editor = User(name="Prof. Editor", email="editor@college.edu", role="teacher", is_active=True)
        self.stu_grad_1 = User(name="Grad One", email="grad1@college.edu", role="student", is_active=True)
        self.stu_grad_2 = User(name="Grad Two", email="grad2@college.edu", role="student", is_active=True)
        self.stu_active = User(name="Active Stu", email="active@college.edu", role="student", is_active=True)
        self.db.add_all([
            self.admin, self.teacher_a, self.teacher_b, self.teacher_editor,
            self.stu_grad_1, self.stu_grad_2, self.stu_active,
        ])
        self.db.flush()

        # Courses: Graduating BE batch and Active SE batch
        self.course_be = Course(
            name="BE Computer - Div A",
            academic_year="BE",
            department="Computer",
            division="A",
            batch="2025",
            created_by=self.teacher_a.id,
            owner_id=self.teacher_a.id,
            status="active",
        )
        self.course_se = Course(
            name="SE Computer - Div A",
            academic_year="SE",
            department="Computer",
            division="A",
            batch="2027",
            created_by=self.teacher_a.id,
            owner_id=self.teacher_a.id,
            status="active",
        )
        self.db.add_all([self.course_be, self.course_se])
        self.db.flush()

        # Memberships: stu_grad_1 only in BE; stu_grad_2 in BE AND active SE (shared); stu_active only in SE
        self.db.add_all([
            CourseMembership(course_id=self.course_be.id, user_id=self.teacher_a.id, role="teacher", teacher_role="owner", enrollment_status="active"),
            CourseMembership(course_id=self.course_be.id, user_id=self.teacher_editor.id, role="teacher", teacher_role="editor", enrollment_status="active"),
            CourseMembership(course_id=self.course_be.id, user_id=self.stu_grad_1.id, role="student", enrollment_status="active", roll_number="1"),
            CourseMembership(course_id=self.course_be.id, user_id=self.stu_grad_2.id, role="student", enrollment_status="active", roll_number="2"),
            CourseMembership(course_id=self.course_se.id, user_id=self.stu_grad_2.id, role="student", enrollment_status="active", roll_number="10"),
            CourseMembership(course_id=self.course_se.id, user_id=self.stu_active.id, role="student", enrollment_status="active", roll_number="1"),
        ])

        # Shared Problem, Assignment, Practical, Coding Test created by teacher_a
        self.problem = Problem(
            title="Two Sum",
            description="Find two indices",
            difficulty="Easy",
            topic="Arrays",
            created_by=self.teacher_a.id,
        )
        self.unused_problem = Problem(
            title="Unused Draft Problem",
            description="No submissions yet",
            difficulty="Easy",
            topic="Strings",
            created_by=self.teacher_a.id,
        )
        self.db.add_all([self.problem, self.unused_problem])
        self.db.flush()

        self.assignment = Assignment(
            title="Lab Assignment 1",
            description="Solve Two Sum",
            created_by=self.teacher_a.id,
            deadline=datetime.utcnow() + timedelta(days=5),
        )
        self.db.add(self.assignment)
        self.db.flush()
        self.db.add(AssignmentProblem(assignment_id=self.assignment.id, problem_id=self.problem.id))
        self.db.add(AssignmentStudent(assignment_id=self.assignment.id, student_id=self.stu_grad_1.id))
        self.db.add(CourseActivity(course_id=self.course_be.id, activity_type="assignment", activity_id=self.assignment.id))

        self.practical = AcademicPractical(
            practical_number=1,
            title="Practical 1",
            subject_name="DSA",
            created_by=self.teacher_a.id,
            max_marks=10,
            problem_id=self.problem.id,
        )
        self.db.add(self.practical)
        self.db.flush()
        self.db.add(AcademicPracticalStudent(
            practical_id=self.practical.id,
            student_id=self.stu_grad_1.id,
            status="Evaluated",
            marks_obtained=9.5,
            attachment_filename="report.pdf",
            attachment_content_b64=base64.b64encode(b"PDF" * 500).decode("ascii"),
        ))

        self.coding_test = CodingTest(
            title="Midterm Test",
            duration=60,
            created_by=self.teacher_a.id,
        )
        self.db.add(self.coding_test)
        self.db.flush()
        self.db.add(CodingTestProblem(coding_test_id=self.coding_test.id, problem_id=self.problem.id))
        self.cts = CodingTestStudent(
            coding_test_id=self.coding_test.id,
            student_id=self.stu_grad_1.id,
            started_at=datetime.utcnow() - timedelta(minutes=20),
            submitted_at=None,
        )
        self.db.add(self.cts)
        self.db.flush()

        # Heavy submission + dependent records for stu_grad_1
        self.sub = Submission(
            user_id=self.stu_grad_1.id,
            problem_id=self.problem.id,
            assignment_id=self.assignment.id,
            code="print('hello')\n" * 200,
            files_json='{"main.py": "print(1)"}',
            language="python",
            status="Accepted",
            score=10.0,
        )
        self.db.add(self.sub)
        self.db.flush()
        self.db.add(SubmissionResult(submission_id=self.sub.id, test_case_id=1, status="Passed"))
        self.db.add(ProctoringEvent(coding_test_id=self.coding_test.id, attempt_id=self.cts.id, student_id=self.stu_grad_1.id, event_type="tab_switch"))
        self.db.add(StudentPenalty(
            student_id=self.stu_grad_1.id,
            activity_type="assignment",
            activity_id=self.assignment.id,
            status="late",
            penalty_percent=10.0,
        ))
        conv = MentorConversation(user_id=self.stu_grad_1.id, title="Help")
        self.db.add(conv)
        self.db.flush()
        self.db.add(MentorMessage(conversation_id=conv.id, role="user", content="How to solve?"))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self._tmp_backup_dir.cleanup()

    # --- Phase 1: Individual Student Deletion & Roll Number Integrity ---
    def test_individual_student_permanent_delete_and_protections(self):
        # Cannot delete teacher or self
        with self.assertRaises(HTTPException) as ctx:
            delete_student_permanently(
                self.teacher_a.id,
                self.req,
                confirm_email=self.teacher_a.email,
                db=self.db,
                admin=self.admin,
            )
        self.assertEqual(ctx.exception.status_code, 403)

        # Wrong confirm email rejected
        with self.assertRaises(HTTPException) as ctx:
            delete_student_permanently(
                self.stu_grad_1.id,
                self.req,
                confirm_email="wrong@college.edu",
                db=self.db,
                admin=self.admin,
            )
        self.assertEqual(ctx.exception.status_code, 400)

        # Preview works
        preview = get_student_deletion_preview(self.stu_grad_1.id, db=self.db, admin=self.admin)
        self.assertEqual(preview["dependent_counts"]["submissions"], 1)
        self.assertEqual(preview["dependent_counts"]["academic_practical_students"], 1)

        # Permanent delete removes student & dependents, preserves shared Problem and other students
        grad1_id = self.stu_grad_1.id
        res = delete_student_permanently(
            grad1_id,
            self.req,
            confirm_email=self.stu_grad_1.email,
            db=self.db,
            admin=self.admin,
        )
        self.assertEqual(res["user_id"], grad1_id)
        self.assertIsNone(self.db.query(User).filter(User.id == grad1_id).first())
        self.assertEqual(self.db.query(Submission).filter(Submission.user_id == grad1_id).count(), 0)
        self.assertIsNotNone(self.db.query(Problem).filter(Problem.id == self.problem.id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.stu_active.id).first())

    def test_roll_number_edit_preserves_user_id_and_rejects_duplicate(self):
        orig_id = self.stu_grad_1.id
        assign_student_roll_number(self.db, course_id=self.course_be.id, student_id=self.stu_grad_1.id, roll_number="42")
        self.assertEqual(self.stu_grad_1.id, orig_id)
        self.assertEqual(self.db.query(Submission).filter(Submission.user_id == orig_id).count(), 1)
        with self.assertRaises(HTTPException) as ctx:
            assign_student_roll_number(self.db, course_id=self.course_be.id, student_id=self.stu_grad_2.id, roll_number="42")
        self.assertEqual(ctx.exception.status_code, 409)

    # --- Phase 2: Graduated Batch Purge, Backup Verification & Storage Report ---
    def test_batch_purge_requires_verified_backup_and_phrase(self):
        with self.assertRaises(HTTPException) as ctx:
            execute_graduated_batch_purge(
                BatchPurgeRequest(
                    course_id=self.course_be.id,
                    mode="delete_accounts",
                    backup_id="nonexistent_backup.json.gz",
                    confirmation_phrase="DELETE GRADUATED BATCH",
                ),
                self.req,
                db=self.db,
                admin=self.admin,
            )
        self.assertEqual(ctx.exception.status_code, 400)

        backup = run_verified_backup(self.req, db=self.db, admin=self.admin)
        self.assertTrue(backup["verified"])

        # Wrong confirmation phrase blocked
        with self.assertRaises(HTTPException) as ctx:
            execute_graduated_batch_purge(
                BatchPurgeRequest(
                    course_id=self.course_be.id,
                    mode="delete_accounts",
                    backup_id=backup["backup_id"],
                    confirmation_phrase="WRONG PHRASE",
                ),
                self.req,
                db=self.db,
                admin=self.admin,
            )
        self.assertEqual(ctx.exception.status_code, 400)

    def test_batch_purge_option1_deletes_only_graduated_unshared_students(self):
        preview = preview_graduated_batch(course_id=self.course_be.id, db=self.db, _admin=self.admin)
        self.assertEqual(preview["student_count"], 2)
        self.assertEqual(len(preview["shared_other_course_student_ids"]), 1)

        grad1_id = self.stu_grad_1.id
        backup = run_verified_backup(self.req, db=self.db, admin=self.admin)
        res = execute_graduated_batch_purge(
            BatchPurgeRequest(
                course_id=self.course_be.id,
                mode="delete_accounts",
                backup_id=backup["backup_id"],
                confirmation_phrase="DELETE GRADUATED BATCH",
                include_shared_course_students=False,
            ),
            self.req,
            db=self.db,
            admin=self.admin,
        )
        self.assertEqual(res["target_student_count"], 1)
        self.assertEqual(len(res["skipped_shared_student_ids"]), 1)
        # stu_grad_1 deleted, stu_grad_2 (also in active SE) preserved, stu_active preserved, Problem preserved
        self.assertIsNone(self.db.query(User).filter(User.id == grad1_id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.stu_grad_2.id).first())
        self.assertIsNotNone(self.db.query(User).filter(User.id == self.stu_active.id).first())
        self.assertIsNotNone(self.db.query(Problem).filter(Problem.id == self.problem.id).first())

    def test_batch_purge_option2_archives_heavy_storage_and_preserves_marks(self):
        backup = run_verified_backup(self.req, db=self.db, admin=self.admin)
        res = execute_graduated_batch_purge(
            BatchPurgeRequest(
                course_id=self.course_be.id,
                mode="archive_heavy_storage",
                backup_id=backup["backup_id"],
                confirmation_phrase="ARCHIVE HEAVY DATA",
            ),
            self.req,
            db=self.db,
            admin=self.admin,
        )
        self.assertEqual(res["result"]["submissions_trimmed"], 1)
        self.assertEqual(res["result"]["attachments_cleared"], 1)

        # Student account, marks, score, and XP remain intact; heavy payloads cleared
        refreshed_sub = self.db.query(Submission).filter(Submission.id == self.sub.id).first()
        self.assertEqual(refreshed_sub.score, 10.0)
        self.assertIsNone(refreshed_sub.files_json)
        self.assertIn("archived", refreshed_sub.code.lower())

        refreshed_prac = self.db.query(AcademicPracticalStudent).filter(
            AcademicPracticalStudent.student_id == self.stu_grad_1.id
        ).first()
        self.assertEqual(refreshed_prac.marks_obtained, 9.5)
        self.assertIsNone(refreshed_prac.attachment_content_b64)

        refreshed_course = self.db.query(Course).filter(Course.id == self.course_be.id).first()
        self.assertEqual(refreshed_course.status, "archived")

    def test_storage_report_structure(self):
        rep = get_storage_report(db=self.db, _admin=self.admin)
        self.assertIn("total_db_mb", rep)
        self.assertEqual(rep["counts"]["students"], 3)
        self.assertEqual(rep["counts"]["submissions"], 1)
        self.assertEqual(rep["heavy_payloads"]["practical_attachments_count"], 1)

    # --- Phase 3: Academic Content Ownership RBAC & Safe Delete ---
    def test_unauthorized_teacher_cannot_modify_or_delete_other_teachers_content(self):
        with self.assertRaises(HTTPException) as ctx:
            patch_problem(
                self.problem.id,
                ProblemUpdate(title="Hijacked"),
                self.req,
                db=self.db,
                current_user=self.teacher_b,
            )
        self.assertEqual(ctx.exception.status_code, 403)

        with self.assertRaises(HTTPException) as ctx:
            archive_assignment(
                self.assignment.id,
                self.req,
                permanent=False,
                db=self.db,
                current_user=self.teacher_b,
            )
        self.assertEqual(ctx.exception.status_code, 403)

        # Authorized course editor CAN update course-mapped assignment
        updated = patch_assignment(
            self.assignment.id,
            AssignmentUpdate(title="Lab Assignment 1 (Revised)"),
            self.req,
            db=self.db,
            current_user=self.teacher_editor,
        )
        self.assertEqual(updated["title"], "Lab Assignment 1 (Revised)")

    def test_content_impact_and_safe_permanent_delete_protection(self):
        impact_used = get_content_deletion_impact("problem", self.problem.id, db=self.db, current_user=self.teacher_a)
        self.assertFalse(impact_used["can_permanently_delete"])
        self.assertEqual(impact_used["recommended_action"], "archive")

        # Permanent delete blocked when submissions/references exist
        with self.assertRaises(HTTPException) as ctx:
            archive_problem(self.problem.id, self.req, permanent=True, db=self.db, current_user=self.teacher_a)
        self.assertEqual(ctx.exception.status_code, 409)

        # Permanent delete allowed on unused problem
        unused_id = self.unused_problem.id
        impact_unused = get_content_deletion_impact("problem", unused_id, db=self.db, current_user=self.teacher_a)
        self.assertTrue(impact_unused["can_permanently_delete"])
        res = archive_problem(unused_id, self.req, permanent=True, db=self.db, current_user=self.teacher_a)
        self.assertFalse(res.archived)
        self.assertIsNone(self.db.query(Problem).filter(Problem.id == unused_id).first())

    def test_active_coding_test_duration_cannot_be_shortened(self):
        with self.assertRaises(HTTPException) as ctx:
            patch_coding_test(
                self.coding_test.id,
                CodingTestUpdate(duration=30),
                self.req,
                db=self.db,
                current_user=self.teacher_a,
            )
        self.assertEqual(ctx.exception.status_code, 409)

    # --- Audit Logs Secret Filtering ---
    def test_audit_log_persists_without_secrets(self):
        audit(
            "test.secret_check",
            actor_id=self.admin.id,
            actor_role="admin",
            target_id=99,
            db=self.db,
            password="super-secret-password",
            access_token="jwt-token-value",
            safe_field="visible_value",
        )
        self.db.commit()
        logs = list_audit_logs(action="test.secret_check", actor_id=None, limit=10, skip=0, db=self.db, _admin=self.admin)
        self.assertEqual(logs["total"], 1)
        details = logs["items"][0]["details"]
        self.assertNotIn("password", details)
        self.assertNotIn("access_token", details)
        self.assertEqual(details.get("safe_field"), "visible_value")

    def test_batch_filter_without_course_id_protects_shared_students_and_reports_xp_and_reclaimed(self):
        # Preview filtering by academic_year + division + batch (no course_id)
        preview = preview_graduated_batch(
            course_id=None,
            academic_year="BE",
            division="A",
            batch="2025",
            db=self.db,
            _admin=self.admin,
        )
        self.assertEqual(preview["student_count"], 2)
        self.assertEqual(preview["protected_shared_count"], 1)
        self.assertEqual(preview["eligible_delete_count"], 1)
        self.assertIn(self.stu_grad_2.id, preview["shared_other_course_student_ids"])
        self.assertEqual(preview["matched_courses"][0]["batch"], "2025")
        # Each student includes xp and roll_number
        stu_map = {s["id"]: s for s in preview["students"]}
        self.assertIn("xp", stu_map[self.stu_grad_1.id])
        self.assertEqual(stu_map[self.stu_grad_1.id]["roll_number"], "1")

        # Verified backup persists audit log in DB and includes expires_at
        backup = run_verified_backup(self.req, db=self.db, admin=self.admin)
        self.assertTrue(backup["verified"])
        self.assertIn("expires_at", backup)
        backup_logs = list_audit_logs(action="database_backup_verified", actor_id=None, limit=10, skip=0, db=self.db, _admin=self.admin)
        self.assertGreaterEqual(backup_logs["total"], 1)

        # Option 2 archive measures actual reclaimed bytes and preserves marks/records
        res = execute_graduated_batch_purge(
            BatchPurgeRequest(
                academic_year="BE",
                division="A",
                batch="2025",
                mode="archive_heavy_storage",
                backup_id=backup["backup_id"],
                confirmation_phrase="ARCHIVE HEAVY DATA",
            ),
            self.req,
            db=self.db,
            admin=self.admin,
        )
        self.assertEqual(res["status"], "completed")
        self.assertGreater(res["result"]["reclaimed_bytes"], 0)
        self.assertGreater(res["records_retained"], 0)
        purge_logs = list_audit_logs(action="graduated_batch_archived_heavy", actor_id=None, limit=10, skip=0, db=self.db, _admin=self.admin)
        self.assertGreaterEqual(purge_logs["total"], 1)

    def test_storage_report_extended_payload_fields(self):
        rep = get_storage_report(db=self.db, _admin=self.admin)
        hp = rep["heavy_payloads"]
        self.assertIn("submissions_total_mb", hp)
        self.assertIn("other_large_payloads_mb", hp)
        self.assertIn("problem_datasets_mb", hp)
        self.assertIn("mentor_messages_mb", hp)
        self.assertIn("estimated_reclaimable_mb", hp)


if __name__ == "__main__":
    unittest.main()
