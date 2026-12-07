"""
Live-MySQL check for Phase 1 (does NOT leave data behind: everything is rolled back).

    python scripts/verify_large_submission_mysql.py

Inserts a 300 KB code row and a 500 KB files_json row through the ORM into the configured MySQL
database inside a transaction, reads them back, compares, and rolls back.
"""
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("SQL_ECHO", "false")

from app.database import SessionLocal, engine  # noqa: E402
from app.models import Problem, Submission, User  # noqa: E402


def main() -> int:
    if engine.dialect.name != "mysql":
        print("Not a MySQL database; nothing to verify.")
        return 2
    db = SessionLocal()
    try:
        user = db.query(User).first()
        problem = db.query(Problem).first()
        if not user or not problem:
            print("Need at least one user and problem in the DB.")
            return 2
        code = "x" * 300_000
        files = {f"f{i}.py": "y" * 100_000 for i in range(5)}
        sub = Submission(user_id=user.id, problem_id=problem.id, code=code, language="python",
                         status="Pending", files_json=json.dumps(files))
        db.add(sub)
        db.flush()
        db.expire(sub)
        again = db.get(Submission, sub.id)
        ok = again.code == code and json.loads(again.files_json) == files
        print("300 KB code + 500 KB files_json round-trip:", "OK" if ok else "MISMATCH")
        return 0 if ok else 1
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    sys.exit(main())
