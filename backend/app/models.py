from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    Float,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from app.database import Base

# MySQL TEXT holds only ~64 KB; API limits allow 256 KB (code) / 512 KB (multi-file). MEDIUMTEXT = 16 MB.
# Other dialects (SQLite in tests) use plain TEXT, which has no such limit.
LargeText = Text().with_variant(MEDIUMTEXT(), "mysql")


# =========================================================
# USERS
# =========================================================

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    email = Column(String(150), unique=True, nullable=False, index=True)
    role = Column(String(20), nullable=False, default="student")
    password_hash = Column(String(255), nullable=True)
    # One-time activation code (SHA-256 digest) for accounts provisioned without a password.
    invite_token_hash = Column(String(128), nullable=True)
    invite_expires_at = Column(DateTime, nullable=True)
    # Incremented to revoke every existing access token for this user (password change/reset, etc.).
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    # Admin-managed account state. Deactivated users cannot log in and their tokens stop working;
    # all their academic records are preserved.
    is_active = Column(Boolean, nullable=False, default=True, server_default="1")
    deactivated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    # Relationships
    problems = relationship("Problem", back_populates="creator")
    submissions = relationship("Submission", back_populates="user")

    assignments_created = relationship(
        "Assignment",
        back_populates="creator"
    )

    assignments = relationship(
        "AssignmentStudent",
        back_populates="student"
    )

    coding_tests_created = relationship(
        "CodingTest",
        back_populates="creator"
    )

    coding_tests = relationship(
        "CodingTestStudent",
        back_populates="student"
    )

    practicals_created = relationship(
        "AcademicPractical",
        back_populates="creator"
    )

    practicals = relationship(
        "AcademicPracticalStudent",
        back_populates="student"
    )


# =========================================================
# PROBLEMS
# =========================================================

class Problem(Base):
    __tablename__ = "problems"

    id = Column(Integer, primary_key=True, index=True)

    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False)

    difficulty = Column(String(20), nullable=False)
    topic = Column(String(100), nullable=False)

    input_format = Column(Text, nullable=True)
    output_format = Column(Text, nullable=True)
    constraints = Column(Text, nullable=True)
    examples = Column(Text, nullable=True)

    # Universal Execution Engine & Advanced Assignment metadata
    environment_id = Column(String(40), nullable=False, default="cp")
    problem_type = Column(String(40), nullable=False, default="competitive")
    evaluation_type = Column(String(40), nullable=False, default="exact")
    evaluation_config = Column(Text, nullable=True)
    resource_overrides = Column(Text, nullable=True)
    starter_files = Column(Text, nullable=True)
    entry_point = Column(String(120), nullable=True)
    max_score = Column(Float, nullable=False, default=10.0)

    # Soft delete: archived rows are hidden from normal lists but keep all student history.
    archived_at = Column(DateTime, nullable=True, index=True)

    created_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    created_at = Column(
        DateTime,
        server_default=func.now()
    )

    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now()
    )

    # Relationships
    creator = relationship(
        "User",
        back_populates="problems"
    )

    test_cases = relationship(
        "TestCase",
        back_populates="problem",
        cascade="all, delete-orphan"
    )

    datasets = relationship(
        "ProblemDataset",
        back_populates="problem",
        cascade="all, delete-orphan"
    )

    submissions = relationship(
        "Submission",
        back_populates="problem"
    )

    assignment_problems = relationship(
        "AssignmentProblem",
        back_populates="problem"
    )

    coding_test_problems = relationship(
        "CodingTestProblem",
        back_populates="problem"
    )


# =========================================================
# TEST CASES
# =========================================================

class TestCase(Base):
    __tablename__ = "test_cases"

    id = Column(Integer, primary_key=True, index=True)

    problem_id = Column(
        Integer,
        ForeignKey("problems.id"),
        nullable=False
    )

    input = Column(Text, nullable=False)
    expected_output = Column(Text, nullable=False)

    is_hidden = Column(
        Boolean,
        default=False,
        nullable=False
    )

    archived_at = Column(
        DateTime,
        nullable=True,
        index=True
    )

    created_at = Column(
        DateTime,
        server_default=func.now()
    )

    # Relationships
    problem = relationship(
        "Problem",
        back_populates="test_cases"
    )

    submission_results = relationship(
        "SubmissionResult",
        back_populates="test_case"
    )


# =========================================================
# SUBMISSIONS
# =========================================================

class Submission(Base):
    __tablename__ = "submissions"

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    problem_id = Column(
        Integer,
        ForeignKey("problems.id"),
        nullable=False
    )

    code = Column(LargeText, nullable=False)

    language = Column(String(30), nullable=False)

    status = Column(String(30), nullable=False)

    score = Column(Float, default=0)

    passed_count = Column(Integer, nullable=False, default=0)

    total_count = Column(Integer, nullable=False, default=0)

    execution_time = Column(
        Float,
        nullable=True
    )

    memory_used = Column(
        Float,
        nullable=True
    )

    error_message = Column(
        Text,
        nullable=True
    )

    submitted_at = Column(
        DateTime,
        server_default=func.now()
    )

    started_at = Column(
        DateTime,
        nullable=True
    )

    evaluated_at = Column(
        DateTime,
        nullable=True
    )

    attempt_count = Column(
        Integer,
        nullable=False,
        default=0
    )

    # Submission context
    submission_type = Column(
        String(20),
        nullable=False,
        default="practice"
    )

    assignment_id = Column(
        Integer,
        ForeignKey("assignments.id"),
        nullable=True
    )

    coding_test_id = Column(
        Integer,
        ForeignKey("coding_tests.id"),
        nullable=True
    )

    practical_id = Column(
        Integer,
        ForeignKey("academic_practicals.id"),
        nullable=True,
        index=True
    )

    # Multi-file submission & evaluation metrics
    files_json = Column(LargeText, nullable=True)
    entry_point = Column(String(120), nullable=True)
    metrics_json = Column(Text, nullable=True)

    # Relationships
    user = relationship(
        "User",
        back_populates="submissions"
    )

    problem = relationship(
        "Problem",
        back_populates="submissions"
    )

    assignment = relationship(
        "Assignment",
        back_populates="submissions"
    )

    coding_test = relationship(
        "CodingTest",
        back_populates="submissions"
    )

    practical = relationship(
        "AcademicPractical",
        back_populates="submissions",
        foreign_keys=[practical_id]
    )

    results = relationship(
        "SubmissionResult",
        back_populates="submission",
        cascade="all, delete-orphan"
    )


# =========================================================
# SUBMISSION RESULTS
# =========================================================

class SubmissionResult(Base):
    __tablename__ = "submission_results"

    id = Column(Integer, primary_key=True, index=True)

    submission_id = Column(
        Integer,
        ForeignKey("submissions.id"),
        nullable=False
    )

    test_case_id = Column(
        Integer,
        ForeignKey("test_cases.id"),
        nullable=False
    )

    status = Column(
        String(30),
        nullable=False
    )

    execution_time = Column(
        Float,
        nullable=True
    )

    memory_used = Column(
        Float,
        nullable=True
    )

    actual_output = Column(
        Text,
        nullable=True
    )

    error_message = Column(
        Text,
        nullable=True
    )

    # Relationships
    submission = relationship(
        "Submission",
        back_populates="results"
    )

    test_case = relationship(
        "TestCase",
        back_populates="submission_results"
    )


# =========================================================
# ASSIGNMENTS
# =========================================================

class Assignment(Base):
    __tablename__ = "assignments"

    id = Column(Integer, primary_key=True, index=True)

    title = Column(
        String(200),
        nullable=False
    )

    description = Column(
        Text,
        nullable=True
    )

    created_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    start_date = Column(
        DateTime,
        nullable=True
    )

    deadline = Column(
        DateTime,
        nullable=True
    )

    allow_copy_paste = Column(
        Boolean,
        nullable=False,
        default=True
    )

    # Soft delete: archived rows are hidden from normal lists but keep all student history.
    archived_at = Column(DateTime, nullable=True, index=True)

    created_at = Column(
        DateTime,
        server_default=func.now()
    )

    # Relationships
    creator = relationship(
        "User",
        back_populates="assignments_created"
    )

    problems = relationship(
        "AssignmentProblem",
        back_populates="assignment",
        cascade="all, delete-orphan"
    )

    students = relationship(
        "AssignmentStudent",
        back_populates="assignment",
        cascade="all, delete-orphan"
    )

    submissions = relationship(
        "Submission",
        back_populates="assignment"
    )


# =========================================================
# ASSIGNMENT PROBLEMS
# =========================================================

class AssignmentProblem(Base):
    __tablename__ = "assignment_problems"

    id = Column(Integer, primary_key=True, index=True)

    assignment_id = Column(
        Integer,
        ForeignKey("assignments.id"),
        nullable=False
    )

    problem_id = Column(
        Integer,
        ForeignKey("problems.id"),
        nullable=False
    )

    marks = Column(
        Float,
        nullable=False,
        default=0
    )

    # Relationships
    assignment = relationship(
        "Assignment",
        back_populates="problems"
    )

    problem = relationship(
        "Problem",
        back_populates="assignment_problems"
    )


# =========================================================
# ASSIGNMENT STUDENTS
# =========================================================

class AssignmentStudent(Base):
    __tablename__ = "assignment_students"

    id = Column(Integer, primary_key=True, index=True)

    assignment_id = Column(
        Integer,
        ForeignKey("assignments.id"),
        nullable=False
    )

    student_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    assigned_at = Column(
        DateTime,
        server_default=func.now()
    )

    status = Column(
        String(30),
        nullable=False,
        default="assigned"
    )

    # Relationships
    assignment = relationship(
        "Assignment",
        back_populates="students"
    )

    student = relationship(
        "User",
        back_populates="assignments"
    )


# =========================================================
# CODING TESTS
# =========================================================

class CodingTest(Base):
    __tablename__ = "coding_tests"

    id = Column(Integer, primary_key=True, index=True)

    title = Column(
        String(200),
        nullable=False
    )

    description = Column(
        Text,
        nullable=True
    )

    created_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    start_time = Column(
        DateTime,
        nullable=True
    )

    end_time = Column(
        DateTime,
        nullable=True
    )

    duration = Column(
        Integer,
        nullable=True
    )

    allow_copy_paste = Column(
        Boolean,
        nullable=False,
        default=False
    )

    # When True, only students with an explicit CodingTestStudent row may see/attempt this test.
    # Defaults to False so all existing course-mapped / open coding tests behave identically.
    is_restricted_assignment = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )

    # Soft delete: archived rows are hidden from normal lists but keep all student history.
    archived_at = Column(DateTime, nullable=True, index=True)

    created_at = Column(
        DateTime,
        server_default=func.now()
    )

    # Relationships
    creator = relationship(
        "User",
        back_populates="coding_tests_created"
    )

    problems = relationship(
        "CodingTestProblem",
        back_populates="coding_test",
        cascade="all, delete-orphan"
    )

    students = relationship(
        "CodingTestStudent",
        back_populates="coding_test",
        cascade="all, delete-orphan"
    )

    submissions = relationship(
        "Submission",
        back_populates="coding_test"
    )


# =========================================================
# CODING TEST PROBLEMS
# =========================================================

class CodingTestProblem(Base):
    __tablename__ = "coding_test_problems"

    id = Column(Integer, primary_key=True, index=True)

    coding_test_id = Column(
        Integer,
        ForeignKey("coding_tests.id"),
        nullable=False
    )

    problem_id = Column(
        Integer,
        ForeignKey("problems.id"),
        nullable=False
    )

    marks = Column(
        Float,
        nullable=False,
        default=0
    )

    # Relationships
    coding_test = relationship(
        "CodingTest",
        back_populates="problems"
    )

    problem = relationship(
        "Problem",
        back_populates="coding_test_problems"
    )


# =========================================================
# CODING TEST STUDENTS
# =========================================================

class CodingTestStudent(Base):
    __tablename__ = "coding_test_students"

    id = Column(Integer, primary_key=True, index=True)

    coding_test_id = Column(
        Integer,
        ForeignKey("coding_tests.id"),
        nullable=False
    )

    student_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    assigned_at = Column(
        DateTime,
        nullable=True
    )

    started_at = Column(
        DateTime,
        nullable=True
    )

    submitted_at = Column(
        DateTime,
        nullable=True
    )

    score = Column(
        Float,
        nullable=True
    )

    status = Column(
        String(30),
        nullable=False,
        default="not_started"
    )

    xp_awarded = Column(
        Boolean,
        nullable=False,
        default=False
    )

    xp_awarded_amount = Column(
        Integer,
        nullable=False,
        default=0
    )

    xp_awarded_at = Column(
        DateTime,
        nullable=True
    )

    # Relationships
    coding_test = relationship(
        "CodingTest",
        back_populates="students"
    )

    student = relationship(
        "User",
        back_populates="coding_tests"
    )


# =========================================================
# PROBLEM DATASETS (Public sample & Hidden evaluation files)
# =========================================================

class ProblemDataset(Base):
    __tablename__ = "problem_datasets"

    id = Column(Integer, primary_key=True, index=True)

    problem_id = Column(
        Integer,
        ForeignKey("problems.id"),
        nullable=False,
        index=True
    )

    filename = Column(String(160), nullable=False)
    visibility = Column(String(20), nullable=False, default="public")  # "public" or "hidden"
    mime_type = Column(String(80), nullable=False, default="text/plain")
    size_bytes = Column(Integer, nullable=False, default=0)
    content_b64 = Column(Text(length=16777215), nullable=False)  # MEDIUMTEXT on MySQL
    description = Column(String(255), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    problem = relationship(
        "Problem",
        back_populates="datasets"
    )


# =========================================================
# ACADEMIC PRACTICALS (Syllabus-Based Practical Coursework)
# =========================================================

class AcademicPractical(Base):
    __tablename__ = "academic_practicals"

    id = Column(Integer, primary_key=True, index=True)

    practical_number = Column(Integer, nullable=False, index=True)
    title = Column(String(200), nullable=False)
    subject_name = Column(String(150), nullable=False)
    subject_code = Column(String(50), nullable=True)
    semester = Column(String(50), nullable=True)

    description = Column(Text, nullable=True)
    objectives = Column(Text, nullable=True)

    problem_id = Column(
        Integer,
        ForeignKey("problems.id"),
        nullable=True
    )

    start_date = Column(DateTime, nullable=True)
    deadline = Column(DateTime, nullable=True)
    max_marks = Column(Float, nullable=False, default=10.0)

    # Soft delete: archived rows are hidden from normal lists but keep all student history.
    archived_at = Column(DateTime, nullable=True, index=True)

    created_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    # Relationships
    creator = relationship(
        "User",
        back_populates="practicals_created"
    )

    problem = relationship(
        "Problem"
    )

    students = relationship(
        "AcademicPracticalStudent",
        back_populates="practical",
        cascade="all, delete-orphan"
    )

    submissions = relationship(
        "Submission",
        back_populates="practical",
        foreign_keys="Submission.practical_id"
    )


class AcademicPracticalStudent(Base):
    __tablename__ = "academic_practical_students"

    id = Column(Integer, primary_key=True, index=True)

    practical_id = Column(
        Integer,
        ForeignKey("academic_practicals.id"),
        nullable=False,
        index=True
    )

    student_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False,
        index=True
    )

    assigned_at = Column(DateTime, server_default=func.now())
    submitted_at = Column(DateTime, nullable=True)
    evaluated_at = Column(DateTime, nullable=True)

    # Allowed statuses: "Not Started", "In Progress", "Submitted", "Evaluated", "Late Submission"
    status = Column(
        String(40),
        nullable=False,
        default="Not Started"
    )

    submission_id = Column(
        Integer,
        ForeignKey("submissions.id"),
        nullable=True
    )

    submission_notes = Column(Text, nullable=True)
    attachment_filename = Column(String(200), nullable=True)
    attachment_content_b64 = Column(Text(length=16777215), nullable=True)

    marks_obtained = Column(Float, nullable=True)
    teacher_feedback = Column(Text, nullable=True)

    # Relationships
    practical = relationship(
        "AcademicPractical",
        back_populates="students"
    )

    student = relationship(
        "User",
        back_populates="practicals"
    )

    submission = relationship(
        "Submission",
        foreign_keys=[submission_id]
    )


# =========================================================
# CODING TEST PROCTORING (basic server-side audit trail)
# =========================================================

class ProctoringEvent(Base):
    """
    Browser-reported exam-integrity event (tab switch, focus loss, copy/paste attempt).

    This is an AUDIT TRAIL, not proof of cheating: browser telemetry can be bypassed or spoofed
    by the student themselves. `student_id` always comes from the authenticated session.
    """
    __tablename__ = "proctoring_events"

    id = Column(Integer, primary_key=True, index=True)
    coding_test_id = Column(Integer, ForeignKey("coding_tests.id"), nullable=False)
    attempt_id = Column(Integer, ForeignKey("coding_test_students.id"), nullable=False)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    event_type = Column(String(30), nullable=False)
    detail = Column(String(255), nullable=True)
    client_time = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_proctoring_test_student", "coding_test_id", "student_id"),
        Index("ix_proctoring_attempt", "attempt_id"),
    )


# =========================================================
# AI MENTOR (private per-user conversations)
# =========================================================

class MentorConversation(Base):
    __tablename__ = "mentor_conversations"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String(200), nullable=False, default="New conversation")
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    messages = relationship(
        "MentorMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="MentorMessage.id",
    )

    __table_args__ = (Index("ix_mentor_conv_user_updated", "user_id", "updated_at"),)


class MentorMessage(Base):
    __tablename__ = "mentor_messages"

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("mentor_conversations.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(10), nullable=False)  # "user" | "model"
    content = Column(LargeText, nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)

    conversation = relationship("MentorConversation", back_populates="messages")

    __table_args__ = (Index("ix_mentor_msg_conv", "conversation_id"), Index("ix_mentor_msg_role_time", "role", "created_at"))



# =========================================================
# DEADLINE PENALTIES (per-activity policy, per-student record, history)
# =========================================================

class PenaltyPolicy(Base):
    """
    Deadline & penalty configuration for ONE activity (assignment, practical or coding test).

    No row (or enabled=False) means the activity behaves exactly as before: no deductions and no
    extra submission cut-off. Teachers configure this while creating or editing an activity.
    """
    __tablename__ = "penalty_policies"

    id = Column(Integer, primary_key=True, index=True)
    activity_type = Column(String(20), nullable=False)  # assignment | practical | coding_test
    activity_id = Column(Integer, nullable=False)
    enabled = Column(Boolean, nullable=False, default=False, server_default="0")
    grace_minutes = Column(Integer, nullable=False, default=0, server_default="0")
    penalty_percent = Column(Float, nullable=False, default=5.0, server_default="5")  # per period
    period_hours = Column(Float, nullable=False, default=24.0, server_default="24")
    max_penalty_percent = Column(Float, nullable=False, default=25.0, server_default="25")
    xp_penalty_per_period = Column(Integer, nullable=False, default=0, server_default="0")
    max_xp_penalty = Column(Integer, nullable=False, default=0, server_default="0")  # 0 = no cap
    missed_xp_penalty = Column(Integer, nullable=False, default=0, server_default="0")
    allow_late_submission = Column(Boolean, nullable=False, default=True, server_default="1")
    final_deadline = Column(DateTime, nullable=True)  # hard cut-off for late work (None = no cut-off)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("activity_type", "activity_id", name="uq_penalty_policy_activity"),
    )


class StudentPenalty(Base):
    """
    The penalty applied to ONE student for ONE activity. The unique key makes duplicate penalties
    (and therefore duplicate XP deductions) impossible. Original marks are never modified: they are
    copied here next to the penalty and the resulting final marks.
    """
    __tablename__ = "student_penalties"

    id = Column(Integer, primary_key=True, index=True)
    activity_type = Column(String(20), nullable=False)
    activity_id = Column(Integer, nullable=False)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    policy_id = Column(Integer, ForeignKey("penalty_policies.id"), nullable=True)
    status = Column(String(20), nullable=False)  # late | missed | cleared
    deadline = Column(DateTime, nullable=True)
    submitted_at = Column(DateTime, nullable=True)
    effective_at = Column(DateTime, nullable=True)  # when the penalty took effect (submission or cut-off)
    late_minutes = Column(Integer, nullable=False, default=0, server_default="0")
    periods_late = Column(Integer, nullable=False, default=0, server_default="0")
    penalty_percent = Column(Float, nullable=False, default=0.0, server_default="0")
    original_marks = Column(Float, nullable=True)
    penalty_marks = Column(Float, nullable=False, default=0.0, server_default="0")
    final_marks = Column(Float, nullable=True)
    max_marks = Column(Float, nullable=True)
    xp_deduction = Column(Integer, nullable=False, default=0, server_default="0")
    excused = Column(Boolean, nullable=False, default=False, server_default="0")
    excused_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    excused_at = Column(DateTime, nullable=True)
    excuse_reason = Column(String(255), nullable=True)
    first_applied_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    events = relationship(
        "PenaltyEvent",
        back_populates="penalty",
        cascade="all, delete-orphan",
        order_by="PenaltyEvent.id",
    )

    __table_args__ = (
        UniqueConstraint("activity_type", "activity_id", "student_id", name="uq_student_penalty_activity_student"),
        Index("ix_student_penalty_student", "student_id"),
        Index("ix_student_penalty_activity", "activity_type", "activity_id"),
    )


class PenaltyEvent(Base):
    """Append-only history of every change to a StudentPenalty (transparency / audit)."""
    __tablename__ = "penalty_events"

    id = Column(Integer, primary_key=True, index=True)
    student_penalty_id = Column(Integer, ForeignKey("student_penalties.id", ondelete="CASCADE"), nullable=False)
    event_type = Column(String(20), nullable=False)  # applied | recalculated | cleared | excused | unexcused
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # None = automatic
    detail = Column(Text, nullable=True)  # JSON snapshot
    created_at = Column(DateTime, server_default=func.now(), nullable=False)

    penalty = relationship("StudentPenalty", back_populates="events")

    __table_args__ = (Index("ix_penalty_event_penalty", "student_penalty_id"),)



# =========================================================
# COURSES / CLANS (Course & Class Management System)
# =========================================================

class Course(Base):
    """
    A teacher-managed course / academic class / student clan (e.g. 'Third Year AI & DS - Div A').
    Supports multiple authorized teachers (owner / editor / viewer), enrolled students,
    activity mappings, course-scoped XP/leaderboards, analytics, and report exports.
    """
    __tablename__ = "courses"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    academic_year = Column(String(60), nullable=False, default="Custom")  # First Year | Second Year | Third Year | Fourth Year | Custom
    department = Column(String(120), nullable=False, default="General")
    division = Column(String(40), nullable=True)  # A, B, C, or custom
    semester = Column(String(40), nullable=True)
    batch = Column(String(60), nullable=True)
    academic_session = Column(String(40), nullable=True)  # e.g. 2026-2027
    description = Column(Text, nullable=True)
    join_code = Column(String(32), unique=True, nullable=True, index=True)
    status = Column(String(20), nullable=False, default="active", server_default="active")  # active | archived
    is_legacy = Column(Boolean, nullable=False, default=False, server_default="0")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    creator = relationship("User", foreign_keys=[created_by])
    owner = relationship("User", foreign_keys=[owner_id])
    memberships = relationship(
        "CourseMembership",
        back_populates="course",
        cascade="all, delete-orphan",
    )
    activities = relationship(
        "CourseActivity",
        back_populates="course",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_courses_status", "status"),
        Index("ix_courses_owner", "owner_id"),
        Index("ix_courses_dept_year", "department", "academic_year"),
    )


class CourseMembership(Base):
    """
    Enrolls a user (student or teacher) in a Course without duplicating user accounts.
    Unique constraint on (course_id, user_id) prevents duplicate enrollments.
    """
    __tablename__ = "course_memberships"

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(String(20), nullable=False, default="student")  # student | teacher
    # For teachers: owner | editor | viewer. Null for students.
    teacher_role = Column(String(20), nullable=True)
    # Official academic roll number scoped strictly to this course/class/division/year.
    # NULL means unassigned. Never auto-generated and never replaces users.id.
    roll_number = Column(String(40), nullable=True)
    enrollment_status = Column(String(20), nullable=False, default="active", server_default="active")  # active | removed | transferred
    joined_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    course = relationship("Course", back_populates="memberships")
    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("course_id", "user_id", name="uq_course_membership_course_user"),
        UniqueConstraint("course_id", "roll_number", name="uq_course_membership_course_roll"),
        Index("ix_course_mem_course_role_status", "course_id", "role", "enrollment_status"),
        Index("ix_course_mem_course_roll", "course_id", "roll_number"),
        Index("ix_course_mem_user", "user_id"),
    )


class CourseActivity(Base):
    """
    Maps an existing academic activity (problem, assignment, practical, coding_test) to a Course
    without duplicating the activity itself.
    """
    __tablename__ = "course_activities"

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    activity_type = Column(String(20), nullable=False)  # problem | assignment | practical | coding_test
    activity_id = Column(Integer, nullable=False)
    assigned_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    assigned_at = Column(DateTime, server_default=func.now(), nullable=False)
    deadline_override = Column(DateTime, nullable=True)

    course = relationship("Course", back_populates="activities")

    __table_args__ = (
        UniqueConstraint("course_id", "activity_type", "activity_id", name="uq_course_activity_mapping"),
        Index("ix_course_act_course", "course_id"),
        Index("ix_course_act_lookup", "activity_type", "activity_id"),
    )


# =========================================================
# PERSISTENT AUDIT LOGS (Append-only administrative & academic audit trail)
# =========================================================

class AuditLog(Base):
    """
    Append-only persistent audit trail for sensitive operations:
    student deactivation/reactivation/deletion, graduated batch purges,
    roll number edits, backup verification, and academic content edits/deletes.
    Never stores passwords, tokens, or secrets.
    """
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    action = Column(String(80), nullable=False, index=True)
    actor_id = Column(Integer, nullable=True, index=True)
    actor_role = Column(String(20), nullable=True)
    target_id = Column(Integer, nullable=True, index=True)
    outcome = Column(String(20), nullable=False, default="success", server_default="success")
    ip = Column(String(64), nullable=True)
    details_json = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)

    __table_args__ = (
        Index("ix_audit_action_created", "action", "created_at"),
    )


# =========================================================
# LEADERBOARD XP SEASONS (15-Day Clan-Specific Competitions)
# =========================================================

class LeaderboardSeason(Base):
    """
    A 15-day clan-specific leaderboard competition season.
    - Every clan (`courses.id`) has at most one active season at any time.
    - Periods are continuous and non-overlapping: [start_at, end_at).
    - Closing a season snapshots final rankings into `leaderboard_season_results`
      and starts the next season without ever resetting students' lifetime XP.
    """
    __tablename__ = "leaderboard_seasons"

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    season_number = Column(Integer, nullable=False)
    name = Column(String(120), nullable=False)
    start_at = Column(DateTime, nullable=False, index=True)
    end_at = Column(DateTime, nullable=False, index=True)
    status = Column(String(20), nullable=False, default="active", server_default="active", index=True)  # active | completed
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    completed_at = Column(DateTime, nullable=True)

    results = relationship(
        "LeaderboardSeasonResult",
        back_populates="season",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("course_id", "season_number", name="uq_leaderboard_season_course_num"),
        Index("ix_leaderboard_season_course_status", "course_id", "status"),
    )


class LeaderboardSeasonResult(Base):
    """
    Preserved historical ranking snapshot for a completed 15-day clan season.
    """
    __tablename__ = "leaderboard_season_results"

    id = Column(Integer, primary_key=True, index=True)
    season_id = Column(Integer, ForeignKey("leaderboard_seasons.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id = Column(Integer, ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    student_name = Column(String(100), nullable=False)
    roll_number = Column(String(40), nullable=True)
    rank = Column(Integer, nullable=False)
    seasonal_xp = Column(Integer, nullable=False, default=0)
    lifetime_xp = Column(Integer, nullable=False, default=0)
    problems_solved = Column(Integer, nullable=False, default=0)
    tests_completed = Column(Integer, nullable=False, default=0)
    xp_deducted = Column(Integer, nullable=False, default=0)
    recorded_at = Column(DateTime, server_default=func.now(), nullable=False)

    season = relationship("LeaderboardSeason", back_populates="results")

    __table_args__ = (
        UniqueConstraint("season_id", "student_id", name="uq_season_result_season_student"),
        Index("ix_season_result_course_rank", "course_id", "season_id", "rank"),
    )


# =========================================================
# ADMIN CLAN DELETION JOBS (Progress, Idempotency & Audit)
# =========================================================

class ClanDeletionJob(Base):
    """
    Tracks staged permanent clan deletion jobs so large clans can be deleted safely
    without duplicate concurrent executions and with clear stage-level progress.
    """
    __tablename__ = "clan_deletion_jobs"

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, nullable=False, index=True)
    clan_name = Column(String(200), nullable=False)
    actor_id = Column(Integer, nullable=True, index=True)
    status = Column(String(20), nullable=False, default="pending", server_default="pending", index=True)  # pending | running | completed | failed
    current_stage = Column(String(80), nullable=False, default="initializing")
    completed_stages_json = Column(Text, nullable=True)
    backup_id = Column(String(200), nullable=False)
    report_export_ref = Column(String(200), nullable=True)
    summary_json = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    completed_at = Column(DateTime, nullable=True)
