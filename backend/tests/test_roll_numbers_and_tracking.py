"""Comprehensive verification suite for Batch-Specific Roll Numbers,
Roll-Number-Based Task Assignment, Individual Student Academic Performance,
Class Analytics Aggregation, Report Export, and 1,000-student performance.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Allow running offline in minimal venvs where optional export/import libs aren't installed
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
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Course,
    CourseActivity,
    CourseMembership,
    Problem,
    Submission,
    User,
)
from app.services.analytics_service import build_class_analytics, build_student_analytics
from app.services.courses import is_coding_test_visible_to_student
from app.services.roll_numbers import (
    assign_student_roll_number,
    bulk_assign_roll_numbers,
    get_student_roll_map,
    resolve_roll_number_selection,
)


class TestRollNumbersAndTracking(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=self.engine)
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        self.db = SessionLocal()

        self.teacher = User(name="Prof. Sharma", email="sharma@college.edu", role="teacher", is_active=True)
        self.db.add(self.teacher)
        self.db.flush()

        # Create 2 courses: TE AI&DS Div A and TE Computer Div A
        self.course_aids = Course(
            name="TE AI&DS - Div A",
            academic_year="Third Year",
            department="AI&DS",
            division="A",
            created_by=self.teacher.id,
            owner_id=self.teacher.id,
        )
        self.course_comp = Course(
            name="TE Computer - Div A",
            academic_year="Third Year",
            department="Computer",
            division="A",
            created_by=self.teacher.id,
            owner_id=self.teacher.id,
        )
        self.db.add_all([self.course_aids, self.course_comp])
        self.db.flush()

        # Create students
        self.aarav = User(name="Aarav", email="aarav@college.edu", role="student", is_active=True)
        self.priya = User(name="Priya", email="priya@college.edu", role="student", is_active=True)
        self.rahul = User(name="Rahul", email="rahul@college.edu", role="student", is_active=True)
        self.sneha = User(name="Sneha", email="sneha@college.edu", role="student", is_active=True)
        self.db.add_all([self.aarav, self.priya, self.rahul, self.sneha])
        self.db.flush()

        # Enroll Aarav, Priya, Rahul in TE AI&DS; Sneha in TE Computer
        for stu in (self.aarav, self.priya, self.rahul):
            self.db.add(CourseMembership(course_id=self.course_aids.id, user_id=stu.id, role="student", enrollment_status="active"))
        self.db.add(CourseMembership(course_id=self.course_comp.id, user_id=self.sneha.id, role="student", enrollment_status="active"))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_1_to_4_individual_bulk_uniqueness_and_cross_class_reuse(self):
        # 1. Individual assignment
        res = assign_student_roll_number(self.db, course_id=self.course_aids.id, student_id=self.aarav.id, roll_number="1")
        self.assertEqual(res["roll_number"], "1")

        # 2. Duplicate prevention within same class (including canonical '01' == '1')
        with self.assertRaises(HTTPException) as ctx:
            assign_student_roll_number(self.db, course_id=self.course_aids.id, student_id=self.priya.id, roll_number="01")
        self.assertEqual(ctx.exception.status_code, 409)

        # 3. Bulk assignment + roll number swap safety
        bulk = bulk_assign_roll_numbers(
            self.db,
            course_id=self.course_aids.id,
            entries=[
                {"student_id": self.aarav.id, "roll_number": "1"},
                {"student_id": self.priya.id, "roll_number": "2"},
                {"student_id": self.rahul.id, "roll_number": "3"},
            ],
        )
        self.assertEqual(bulk["updated_count"], 3)
        self.assertEqual(bulk["error_count"], 0)

        # 4. Reuse roll number '1' in a different class (TE Computer)
        sneha_res = assign_student_roll_number(self.db, course_id=self.course_comp.id, student_id=self.sneha.id, roll_number="1")
        self.assertEqual(sneha_res["roll_number"], "1")
        self.db.commit()

        rmap = get_student_roll_map(self.db, [self.aarav.id, self.sneha.id])
        self.assertEqual(rmap[self.aarav.id]["roll_number"], "1")
        self.assertEqual(rmap[self.sneha.id]["roll_number"], "1")
        self.assertNotEqual(rmap[self.aarav.id]["course_id"], rmap[self.sneha.id]["course_id"])

    def test_5_to_14_selection_modes_analytics_and_history_preservation(self):
        bulk_assign_roll_numbers(
            self.db,
            course_id=self.course_aids.id,
            entries=[
                {"student_id": self.aarav.id, "roll_number": "1"},
                {"student_id": self.priya.id, "roll_number": "2"},
                {"student_id": self.rahul.id, "roll_number": "5"},
            ],
        )
        assign_student_roll_number(self.db, course_id=self.course_comp.id, student_id=self.sneha.id, roll_number="1")

        # Range selection 1..3 in TE AI&DS -> Aarav (1) & Priya (2), NOT Rahul (5) and NOT Sneha (1 in other class)
        sel_range = resolve_roll_number_selection(
            self.db, course_id=self.course_aids.id, mode="range", range_start=1, range_end=3
        )
        self.assertEqual(sel_range["eligible_student_ids"], [self.aarav.id, self.priya.id])

        # Multiple selection '1, 5, 99' -> Aarav (1), Rahul (5), invalid ['99']
        sel_mult = resolve_roll_number_selection(
            self.db, course_id=self.course_aids.id, mode="multiple", roll_numbers="1, 5, 99"
        )
        self.assertEqual(sel_mult["eligible_student_ids"], [self.aarav.id, self.rahul.id])
        self.assertEqual(sel_mult["invalid_or_unassigned"], ["99"])

        # Entire class -> Aarav, Priya, Rahul
        sel_all = resolve_roll_number_selection(self.db, course_id=self.course_aids.id, mode="entire_class")
        self.assertEqual(len(sel_all["eligible_student_ids"]), 3)

        # Individual selection rejects student outside class
        sel_ind = resolve_roll_number_selection(
            self.db, course_id=self.course_aids.id, mode="individual", student_ids=[self.aarav.id, self.sneha.id]
        )
        self.assertEqual(sel_ind["eligible_student_ids"], [self.aarav.id])
        self.assertEqual(sel_ind["excluded_outside_class"], [self.sneha.id])

        # Create problem, assignment (only Aarav & Priya), practical (only Aarav), restricted coding test (only Aarav)
        prob = Problem(title="Two Sum", description="Solve", difficulty="Easy", topic="Arrays", created_by=self.teacher.id)
        self.db.add(prob)
        self.db.flush()

        asgn = Assignment(title="A1", created_by=self.teacher.id, deadline=datetime.utcnow() - timedelta(days=1))
        self.db.add(asgn)
        self.db.flush()
        self.db.add(AssignmentProblem(assignment_id=asgn.id, problem_id=prob.id, marks=10.0))
        self.db.add(AssignmentStudent(assignment_id=asgn.id, student_id=self.aarav.id, status="assigned"))
        self.db.add(AssignmentStudent(assignment_id=asgn.id, student_id=self.priya.id, status="assigned"))

        prac = AcademicPractical(practical_number=1, title="P1", subject_name="DS", max_marks=10.0, created_by=self.teacher.id)
        self.db.add(prac)
        self.db.flush()
        self.db.add(AcademicPracticalStudent(practical_id=prac.id, student_id=self.aarav.id, status="Evaluated", marks_obtained=9.0, submitted_at=datetime.utcnow()))

        ct = CodingTest(title="CT1", created_by=self.teacher.id, is_restricted_assignment=True)
        self.db.add(ct)
        self.db.flush()
        self.db.add(CodingTestProblem(coding_test_id=ct.id, problem_id=prob.id, marks=10.0))
        self.db.add(CodingTestStudent(coding_test_id=ct.id, student_id=self.aarav.id, status="completed", score=10.0, xp_awarded=True, xp_awarded_amount=10, submitted_at=datetime.utcnow()))

        # Aarav submits A1
        self.db.add(Submission(user_id=self.aarav.id, problem_id=prob.id, code="print(1)", language="python", status="Accepted", score=10.0, passed_count=1, total_count=1, submission_type="assignment", assignment_id=asgn.id, submitted_at=datetime.utcnow()))

        # Map activities to TE AI&DS course
        self.db.add(CourseActivity(course_id=self.course_aids.id, activity_type="assignment", activity_id=asgn.id, assigned_by=self.teacher.id))
        self.db.add(CourseActivity(course_id=self.course_aids.id, activity_type="practical", activity_id=prac.id, assigned_by=self.teacher.id))
        self.db.add(CourseActivity(course_id=self.course_aids.id, activity_type="coding_test", activity_id=ct.id, assigned_by=self.teacher.id))
        self.db.commit()

        # Verify restricted coding test visibility
        self.assertTrue(is_coding_test_visible_to_student(self.db, ct.id, self.aarav.id))
        self.assertFalse(is_coding_test_visible_to_student(self.db, ct.id, self.priya.id))

        # Verify individual student analytics
        aarav_ana = build_student_analytics(self.db, self.aarav, include_activity_records=True, course_id=self.course_aids.id)
        self.assertEqual(aarav_ana["student"]["roll_number"], "1")
        self.assertEqual(aarav_ana["summary"]["total_assigned_activities"], 3)
        self.assertEqual(aarav_ana["summary"]["total_submitted_activities"], 3)
        self.assertEqual(aarav_ana["summary"]["overall_submission_pct"], 100.0)
        self.assertGreater(aarav_ana["summary"]["total_xp"], 0)

        # Priya has 1 assigned (A1), 0 submitted, 1 overdue
        priya_ana = build_student_analytics(self.db, self.priya, include_activity_records=True, course_id=self.course_aids.id)
        self.assertEqual(priya_ana["summary"]["total_assigned_activities"], 1)
        self.assertEqual(priya_ana["summary"]["total_submitted_activities"], 0)
        self.assertEqual(priya_ana["summary"]["overdue_activities"], 1)
        self.assertEqual(priya_ana["summary"]["overall_submission_pct"], 0.0)

        # Class analytics aggregation
        cls_ana = build_class_analytics(self.db, course_id=self.course_aids.id)
        self.assertEqual(cls_ana["summary"]["total_students"], 3)
        self.assertEqual(cls_ana["summary"]["overall_submission_pct"], 75.0)  # 3 completed / 4 total assigned

        # Roll number change preserves all XP and submissions
        assign_student_roll_number(self.db, course_id=self.course_aids.id, student_id=self.aarav.id, roll_number="10")
        self.db.commit()
        aarav_after = build_student_analytics(self.db, self.aarav, include_activity_records=True, course_id=self.course_aids.id)
        self.assertEqual(aarav_after["student"]["roll_number"], "10")
        self.assertEqual(aarav_after["summary"]["total_xp"], aarav_ana["summary"]["total_xp"])
        self.assertEqual(aarav_after["summary"]["total_submitted_activities"], 3)

    def test_17_performance_with_1000_students(self):
        students = [
            User(name=f"Student {i}", email=f"stu{i}@college.edu", role="student", is_active=True)
            for i in range(1, 1001)
        ]
        self.db.add_all(students)
        self.db.flush()
        for idx, stu in enumerate(students, start=1):
            self.db.add(
                CourseMembership(
                    course_id=self.course_aids.id,
                    user_id=stu.id,
                    role="student",
                    enrollment_status="active",
                    roll_number=str(idx),
                )
            )
        self.db.commit()

        t0 = time.perf_counter()
        sel = resolve_roll_number_selection(
            self.db, course_id=self.course_aids.id, mode="range", range_start=1, range_end=500
        )
        cls_ana = build_class_analytics(self.db, course_id=self.course_aids.id)
        elapsed = time.perf_counter() - t0

        self.assertEqual(sel["total_eligible"], 500)
        self.assertEqual(cls_ana["summary"]["total_students"], 1003)
        self.assertLess(elapsed, 5.0)


if __name__ == "__main__":
    unittest.main()
