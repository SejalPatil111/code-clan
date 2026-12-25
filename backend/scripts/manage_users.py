"""
CodeClan operator CLI: first admin + teacher/admin invites.

Run from the backend/ directory (or inside the backend container):

    python -m scripts.manage_users create-admin --email you@school.edu --name "Your Name"
    python -m scripts.manage_users invite --email teacher@school.edu --name "A Teacher" --role teacher
    python -m scripts.manage_users invite --email seeded@school.edu            # re-invite a pre-seeded account
    python -m scripts.manage_users list
    python -m scripts.manage_users promote --email x@school.edu --role teacher

Docker:
    docker compose exec backend python -m scripts.manage_users create-admin --email ... --name ...

Passwords are never accepted as arguments (they would land in shell history). create-admin prompts
for one, or reads CODECLAN_ADMIN_PASSWORD for non-interactive use. Invite codes are printed once.
"""

import argparse
import getpass
import os
import sys

from app.database import Base, SessionLocal, engine
from app import models  # noqa: F401  (register tables)
from app.user_admin import (
    ROLES,
    UserAdminError,
    bootstrap_first_admin,
    create_admin_with_password,
    ensure_invite_columns,
    issue_invite,
    issue_reset_code,
    list_staff_and_pending,
    promote,
)


def _prompt_password() -> str:
    env_pw = os.getenv("CODECLAN_ADMIN_PASSWORD")
    if env_pw:
        return env_pw
    pw = getpass.getpass("Admin password (min 12 chars): ")
    if pw != getpass.getpass("Repeat password: "):
        raise UserAdminError("Passwords do not match.")
    return pw


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="manage_users", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("create-admin", help="create an admin with a password you type")
    a.add_argument("--email", required=True)
    a.add_argument("--name", default="Administrator")

    b = sub.add_parser(
        "bootstrap-first-admin",
        help="one-time initial production admin creation (permanently disabled once any admin exists)",
    )
    b.add_argument("--email", required=True)
    b.add_argument("--name", default="Department Administrator")
    b.add_argument(
        "--bootstrap-token",
        default=None,
        help="one-time bootstrap token (required if FIRST_ADMIN_BOOTSTRAP_TOKEN is set in env)",
    )

    i = sub.add_parser("invite", help="create (or re-issue) a one-time invite code")
    i.add_argument("--email", required=True)
    i.add_argument("--name")
    i.add_argument("--role", choices=ROLES, default="teacher")

    sub.add_parser("list", help="list staff accounts and pending invites")

    rc = sub.add_parser("reset-code", help="issue a one-time password-reset code for an activated account")
    rc.add_argument("--email", required=True)

    r = sub.add_parser("promote", help="change an account's role (operator only)")
    r.add_argument("--email", required=True)
    r.add_argument("--role", choices=ROLES, required=True)

    args = p.parse_args(argv)

    from app.db_migrate import upgrade_database

    upgrade_database()
    db = SessionLocal()
    try:
        if args.cmd == "create-admin":
            user = create_admin_with_password(db, args.name, args.email, _prompt_password())
            print(f"Admin created: {user.email} (id {user.id}). You can log in now.")
        elif args.cmd == "bootstrap-first-admin":
            expected = os.getenv("FIRST_ADMIN_BOOTSTRAP_TOKEN", "").strip() or None
            user = bootstrap_first_admin(
                db,
                args.name,
                args.email,
                _prompt_password(),
                expected_token=expected,
                provided_token=args.bootstrap_token,
            )
            print(f"First administrator bootstrapped: {user.email} (id {user.id}).")
            print("Bootstrap is now permanently disabled for this database. Remove FIRST_ADMIN_BOOTSTRAP_TOKEN from .env.")
        elif args.cmd == "invite":
            user, code, created = issue_invite(db, args.email, args.role, args.name)
            print(f"{'Created' if created else 'Re-invited'} {user.role} account: {user.email}")
            print(f"One-time invite code (shown once, valid until {user.invite_expires_at:%Y-%m-%d %H:%M} UTC):")
            print(f"  {code}")
            print("Give it to the user: Sign Up with this email, any password, and this code.")
        elif args.cmd == "list":
            rows = list_staff_and_pending(db)
            if not rows:
                print("No staff or pending accounts.")
            for email, role, status in rows:
                print(f"{email:40} {role:8} {status}")
        elif args.cmd == "reset-code":
            user, code = issue_reset_code(db, args.email)
            print(f"One-time password-reset code for {user.email} (shown once, valid until {user.invite_expires_at:%Y-%m-%d %H:%M} UTC):")
            print(f"  {code}")
            print("The user submits it with their email and a new password (POST /auth/reset-password).")
        elif args.cmd == "promote":
            user = promote(db, args.email, args.role)
            print(f"{user.email} is now '{user.role}'.")
    except UserAdminError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
