"""Course & Class Management: courses, course_memberships, course_activities + safe legacy migration.

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "courses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("academic_year", sa.String(60), nullable=False, server_default="Custom"),
        sa.Column("department", sa.String(120), nullable=False, server_default="General"),
        sa.Column("division", sa.String(40), nullable=True),
        sa.Column("semester", sa.String(40), nullable=True),
        sa.Column("batch", sa.String(60), nullable=True),
        sa.Column("academic_session", sa.String(40), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("join_code", sa.String(32), nullable=True, unique=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("is_legacy", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_courses_id", "courses", ["id"])
    op.create_index("ix_courses_join_code", "courses", ["join_code"], unique=True)
    op.create_index("ix_courses_status", "courses", ["status"])
    op.create_index("ix_courses_owner", "courses", ["owner_id"])
    op.create_index("ix_courses_dept_year", "courses", ["department", "academic_year"])

    op.create_table(
        "course_memberships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="student"),
        sa.Column("teacher_role", sa.String(20), nullable=True),
        sa.Column("enrollment_status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("joined_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("course_id", "user_id", name="uq_course_membership_course_user"),
    )
    op.create_index("ix_course_memberships_id", "course_memberships", ["id"])
    op.create_index("ix_course_mem_course_role_status", "course_memberships", ["course_id", "role", "enrollment_status"])
    op.create_index("ix_course_mem_user", "course_memberships", ["user_id"])

    op.create_table(
        "course_activities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("activity_type", sa.String(20), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("assigned_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("deadline_override", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("course_id", "activity_type", "activity_id", name="uq_course_activity_mapping"),
    )
    op.create_index("ix_course_activities_id", "course_activities", ["id"])
    op.create_index("ix_course_act_course", "course_activities", ["course_id"])
    op.create_index("ix_course_act_lookup", "course_activities", ["activity_type", "activity_id"])

    # Safe Legacy Data Migration:
    # If existing users exist in this database, create a "Legacy Department Pool" course
    # and enroll existing active students and teachers without guessing academic years.
    conn = op.get_bind()
    staff_row = conn.execute(
        sa.text(
            "SELECT id FROM users WHERE role IN ('admin', 'teacher') AND is_active = 1 "
            "ORDER BY CASE WHEN role = 'admin' THEN 0 ELSE 1 END, id ASC LIMIT 1"
        )
    ).fetchone()
    if staff_row:
        owner_id = int(staff_row[0])
        conn.execute(
            sa.text(
                "INSERT INTO courses (name, academic_year, department, division, description, join_code, status, is_legacy, created_by, owner_id) "
                "VALUES (:name, :ay, :dept, :div, :desc, :code, 'active', 1, :uid, :uid)"
            ),
            {
                "name": "Department Pool (Legacy)",
                "ay": "Legacy",
                "dept": "Department-Wide",
                "div": "All",
                "desc": "Auto-migrated course preserving pre-existing department-wide students, activities, and historical records. Administrators can reorganize students into dedicated year/division courses.",
                "code": "LEGACY-DEPT-01",
                "uid": owner_id,
            },
        )
        legacy_row = conn.execute(
            sa.text("SELECT id FROM courses WHERE is_legacy = 1 ORDER BY id ASC LIMIT 1")
        ).fetchone()
        if legacy_row:
            legacy_cid = int(legacy_row[0])
            # Enroll all active students
            students = conn.execute(sa.text("SELECT id FROM users WHERE role = 'student' AND is_active = 1")).fetchall()
            for (sid,) in students:
                conn.execute(
                    sa.text(
                        "INSERT INTO course_memberships (course_id, user_id, role, teacher_role, enrollment_status) "
                        "VALUES (:cid, :uid, 'student', NULL, 'active')"
                    ),
                    {"cid": legacy_cid, "uid": int(sid)},
                )
            # Enroll all active teachers/admins
            staff_all = conn.execute(
                sa.text("SELECT id FROM users WHERE role IN ('teacher', 'admin') AND is_active = 1")
            ).fetchall()
            for (tid,) in staff_all:
                t_role = "owner" if int(tid) == owner_id else "editor"
                conn.execute(
                    sa.text(
                        "INSERT INTO course_memberships (course_id, user_id, role, teacher_role, enrollment_status) "
                        "VALUES (:cid, :uid, 'teacher', :tr, 'active')"
                    ),
                    {"cid": legacy_cid, "uid": int(tid), "tr": t_role},
                )
            # Map existing assignments, practicals, and coding tests into the legacy course
            for atype, tbl in (
                ("assignment", "assignments"),
                ("practical", "academic_practicals"),
                ("coding_test", "coding_tests"),
            ):
                rows = conn.execute(sa.text(f"SELECT id, created_by FROM {tbl} WHERE archived_at IS NULL")).fetchall()
                for aid, cby in rows:
                    conn.execute(
                        sa.text(
                            "INSERT INTO course_activities (course_id, activity_type, activity_id, assigned_by) "
                            "VALUES (:cid, :at, :aid, :cby)"
                        ),
                        {"cid": legacy_cid, "at": atype, "aid": int(aid), "cby": int(cby) if cby else owner_id},
                    )


def downgrade() -> None:
    op.drop_table("course_activities")
    op.drop_table("course_memberships")
    op.drop_table("courses")
