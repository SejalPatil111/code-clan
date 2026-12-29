import base64
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import io
import json
import os
import posixpath
import threading
import time
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.request
import zipfile

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, func, inspect, or_, text
from sqlalchemy.orm import Session

from app.auth import (
    SECRET_KEY,
    INVITE_TTL_HOURS,
    clear_auth_cookies,
    create_access_token,
    dummy_password_hash,
    generate_invite_code,
    get_current_user,
    hash_invite_code,
    hash_password,
    require_roles,
    require_teacher,
    set_auth_cookies,
    verify_invite_code,
    verify_password,
)
from app.secrets_config import assert_distinct_in_production
from app.audit import audit
from app.mailer import EmailDeliveryResult, send_invite_email, send_password_reset_email
from app.password_policy import password_problem
from app.web_security import (
    CORS_ALLOW_HEADERS,
    CORS_ALLOW_METHODS,
    api_docs_enabled,
    load_cors_origins,
    security_headers_for,
)
from app.rate_limit import (
    MAX_UNFINISHED_SUBMISSIONS,
    client_ip,
    login_email_lock,
    login_ip_window,
    login_pair_lock,
    register_claim_lock,
    register_ip_window,
    submission_window,
    too_many,
)
from app.database import Base, engine, get_db, wait_for_db
from app.grading.comparison import (
    STATUS_ACCEPTED,
    STATUS_PENDING,
    STATUS_RUNNING,
    SUPPORTED_LANGUAGES,
    TERMINAL_STATUSES,
    normalize_language,
)
from app.grading.environments import (
    effective_profile,
    get_environment,
    list_environments,
)
from app.grading.evaluators import (
    SUPPORTED_EVALUATION_TYPES,
    parse_evaluation_config,
)
from app.grading.worker import (
    INTERNAL_TOKEN,
    evaluate_submission_by_id,
    execute_sample_cases,
    get_submission_max_score,
    get_worker_telemetry,
    recompute_coding_test_student_score,
)
from app.models import (
    AcademicPractical,
    AcademicPracticalStudent,
    Assignment,
    AssignmentProblem,
    AssignmentStudent,
    CodingTest,
    CodingTestProblem,
    CodingTestStudent,
    Problem,
    ProblemDataset,
    Submission,
    SubmissionResult,
    TestCase,
    User,
)
from app.schemas import (
    AcademicPracticalBulkAssign,
    AcademicPracticalCreate,
    AcademicPracticalEvaluateRequest,
    AcademicPracticalResponse,
    AcademicPracticalStudentInfo,
    AcademicPracticalStudentSubmit,
    AssignedProblemInfo,
    AssignedStudentInfo,
    AssignmentCreate,
    AssignmentResponse,
    AuthResponse,
    ChangePasswordRequest,
    CodingTestAssignRequest,
    CodingTestCreate,
    CodingTestResponse,
    DatasetCreate,
    DatasetPublicResponse,
    HiddenTestsSummary,
    LeaderboardEntry,
    LoginRequest,
    ProblemCreate,
    ProblemResponse,
    PublicSubmissionCaseResult,
    RegisterRequest,
    ResetPasswordRequest,
    RunSamplesRequest,
    RunSamplesResponse,
    SampleTestCaseResult,
    StudentGroupedProblemSubmission,
    StudentOverview,
    StudentProgress,
    SubmissionCreate,
    SubmissionResponse,
    TeacherGroupedStudentSubmission,
    TeacherOverview,
    TestCaseCreate,
    TestCasePublic,
    TestCaseResponse,
    UserCreate,
    UserManagementEntry,
    UserProvisionResponse,
    UserResponse,
)

# Production: the user-token signing key must never double as the Backend->Grader RPC token.
assert_distinct_in_production(SECRET_KEY, INTERNAL_TOKEN)

# Retry briefly if MySQL is still starting (e.g. right after `docker compose up`).
wait_for_db()

from app.db_migrate import upgrade_database

# Alembic-managed schema (legacy databases are stamped, never re-created). See app/db_migrate.py.
upgrade_database()

_docs_on = api_docs_enabled()
app = FastAPI(
    title="Code Clan API",
    description="Backend API for Code Clan — Collaborative Coding & Learning Platform",
    version="2.0.0",
    # Interactive docs/schema are disabled in production unless ENABLE_API_DOCS=true.
    docs_url="/docs" if _docs_on else None,
    redoc_url="/redoc" if _docs_on else None,
    openapi_url="/openapi.json" if _docs_on else None,
)

# Validated at startup: production requires explicit https origins and no wildcards.
CORS_ORIGINS = load_cors_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,  # auth is a Bearer header, not cookies - never allow credentialed CORS
    allow_methods=CORS_ALLOW_METHODS,
    allow_headers=CORS_ALLOW_HEADERS,
)


@app.middleware("http")
async def _add_security_headers(request: Request, call_next):
    response = await call_next(request)
    forwarded_https = request.headers.get("x-forwarded-proto", "").lower() == "https"
    for k, v in security_headers_for(request.url.path, request.url.scheme == "https" or forwarded_https).items():
        response.headers.setdefault(k, v)
    return response

from app.routers import admin_users as _admin_users_router
from app.routers import ai_mentor as _ai_mentor_router
from app.routers import analytics as _analytics_router
from app.routers import courses as _courses_router
from app.routers import penalties as _penalties_router
from app.routers import proctoring as _proctoring_router
from app.routers import reports as _reports_router
from app.routers import teacher_crud as _teacher_crud_router
from app.routers.analytics import compute_student_xp_and_stats as _compute_student_xp_and_stats
from app.services.courses import (
    attach_activity_to_courses as _attach_activity_to_courses,
    is_coding_test_visible_to_student as _is_coding_test_visible_to_student,
)
from app.services.penalties import (
    check_late_submission_allowed as _check_late_submission_allowed,
    get_policy as _get_penalty_policy,
    policy_to_dict as _penalty_policy_to_dict,
    serialize_student_penalty as _serialize_student_penalty,
    sync_activity_penalties as _sync_activity_penalties,
    upsert_policy as _upsert_penalty_policy,
)
from app.models import StudentPenalty
from app.routers import clan_management as _clan_mgmt_router
from app.routers import data_management as _data_mgmt_router
from app.routers import integrations as _integrations_router
from app.routers import leaderboard_seasons as _leaderboard_seasons_router
from app.services.backup_scheduler import start_backup_scheduler, stop_backup_scheduler
from app.services.leaderboard_seasons import start_season_scheduler, stop_season_scheduler

app.include_router(_admin_users_router.router)
from app.routers import sso as _sso_router
from app import oidc as _oidc
app.include_router(_sso_router.router)
app.include_router(_data_mgmt_router.router)
app.include_router(_integrations_router.router)
app.include_router(_clan_mgmt_router.router)
app.include_router(_leaderboard_seasons_router.router)
app.include_router(_teacher_crud_router.router)
app.include_router(_ai_mentor_router.router)
app.include_router(_proctoring_router.router)
app.include_router(_penalties_router.router)
app.include_router(_courses_router.router)
app.include_router(_reports_router.router)
app.include_router(_analytics_router.router)


@app.on_event("startup")
def _start_background_schedulers():
    from app.mailer import get_smtp_health
    from app.services.gemini_mentor import get_gemini_health
    smtp_h = get_smtp_health()
    gemini_h = get_gemini_health()
    print(
        f"[startup] integrations: smtp_configured={smtp_h['configured']} "
        f"(host={smtp_h['host'] or 'none'}), gemini_configured={gemini_h['configured']} "
        f"(model={gemini_h['model']})"
    )
    start_season_scheduler()
    start_backup_scheduler()


@app.on_event("shutdown")
def _stop_background_schedulers():
    stop_season_scheduler()
    stop_backup_scheduler()

# Rate limiting state for /submissions/run-samples (per user_id, sliding 60s window; Redis-backed if configured)
SAMPLE_RUN_RATE_LIMIT = int(os.getenv("SAMPLE_RUN_RATE_LIMIT_PER_MIN", "15"))
from app.rate_limit import SlidingWindow as _SlidingWindow
_sample_run_window = _SlidingWindow(SAMPLE_RUN_RATE_LIMIT, 60, name="sample_run")

GRADER_URL = os.getenv("GRADER_URL", "").strip()
INLINE_GRADING_FALLBACK = os.getenv("INLINE_GRADING_FALLBACK", "true").lower() == "true"


def _check_sample_rate_limit(user_id: int) -> None:
    wait = _sample_run_window.hit(f"u:{user_id}")
    if wait:
        raise too_many(
            f"Rate limit exceeded ({SAMPLE_RUN_RATE_LIMIT} sample runs per minute). Please wait a moment.",
            wait,
        )


@app.get("/", tags=["General"])
def root():
    return {
        "message": "Welcome to Code Clan API",
        "status": "healthy",
        "version": "2.0.0",
        "supported_languages": list(SUPPORTED_LANGUAGES),
    }


@app.get("/health", tags=["General"])
def health(db: Session = Depends(get_db)):
    """Liveness + database connectivity check (used by the Docker health check)."""
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable")
    return {"status": "ok", "database": "ok"}


@app.get("/execution/security-status", tags=["General"])
def execution_security_status(_teacher: User = Depends(require_teacher)):
    """Teacher/admin only: verified sandbox isolation status from the isolated grader worker."""
    return _execution_security_status_payload()


def _execution_security_status_payload() -> dict:
    """
    Return verified sandbox isolation & runtime security status from the isolated
    grader worker. Never claims gVisor (`runsc`) is active unless verified.
    """
    if GRADER_URL:
        try:
            req = urllib.request.Request(
                f"{GRADER_URL.rstrip('/')}/internal/runtime-status",
                headers={"X-Internal-Token": INTERNAL_TOKEN},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            # Log the detail server-side; do not leak internal hostnames/errors to API clients.
            print(f"[security-status] grader unreachable: {type(exc).__name__}")
            return {
                "execution_env": os.getenv("EXECUTION_ENV", "development"),
                "requested_runtime": "runsc",
                "active_runtime": "unreachable",
                "available_runtimes": [],
                "host_kernel": "unknown",
                "sandbox_kernel": "unknown",
                "gvisor_verified": False,
                "fallback_active": False,
                "production_secure": False,
                "blocked": True,
                "security_mode": "GRADER_WORKER_UNREACHABLE",
                "message": "Isolated grader worker is unreachable.",
                "warnings": ["Isolated grader worker is unreachable."],
                "active_sandbox_containers": [],
            }
    return {
        "execution_env": os.getenv("EXECUTION_ENV", "development"),
        "requested_runtime": "runsc",
        "active_runtime": "unconfigured",
        "available_runtimes": [],
        "host_kernel": "unknown",
        "sandbox_kernel": "unknown",
        "gvisor_verified": False,
        "fallback_active": False,
        "production_secure": False,
        "blocked": True,
        "security_mode": "GRADER_URL_NOT_CONFIGURED",
        "message": "GRADER_URL is not configured on backend.",
        "warnings": ["GRADER_URL is not configured."],
        "active_sandbox_containers": [],
    }


@app.get("/environments", tags=["General"])
def get_execution_environments(_user: User = Depends(get_current_user)):
    """Authenticated users: preconfigured execution environments and evaluation strategies."""
    return {
        "environments": list_environments(),
        "evaluation_types": list(SUPPORTED_EVALUATION_TYPES),
        "supported_languages": list(SUPPORTED_LANGUAGES),
    }


@app.get("/execution/metrics", tags=["General"])
def get_execution_metrics(
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    """Teacher/admin only: queue depth, submission status counts, and grader worker telemetry."""
    pending_count = db.query(Submission).filter(Submission.status == STATUS_PENDING).count()
    running_count = db.query(Submission).filter(Submission.status == STATUS_RUNNING).count()
    total_submissions = db.query(Submission).count()
    accepted_submissions = db.query(Submission).filter(Submission.status == STATUS_ACCEPTED).count()

    sec_status = _execution_security_status_payload()
    return {
        "queue": {
            "pending": pending_count,
            "running": running_count,
            "total_submissions": total_submissions,
            "accepted_submissions": accepted_submissions,
        },
        "worker_telemetry": sec_status.get("telemetry", get_worker_telemetry()),
        "runtime_security": {
            "active_runtime": sec_status.get("active_runtime"),
            "security_mode": sec_status.get("security_mode"),
            "gvisor_verified": sec_status.get("gvisor_verified", False),
            "containers_verified": sec_status.get("containers_verified", 0),
            "container_verification_failures": sec_status.get("container_verification_failures", 0),
            "active_sandbox_containers": sec_status.get("active_sandbox_containers", []),
        },
        "environments": list_environments(),
    }


# =========================================================
# AUTH ENDPOINTS
# =========================================================

def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _require_local_auth() -> None:
    """Local email/password auth is disabled when Keycloak SSO is the only login method."""
    if not _oidc.local_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password login is disabled. Please sign in with single sign-on.",
        )


@app.post("/auth/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED, tags=["Auth"])
def register(payload: RegisterRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """
    Public self-registration. ALWAYS creates a Student. (Disabled when SSO-only.)

    * A user-supplied privileged role (teacher/admin/anything but student) is rejected.
    * An existing account that already has a password can never be modified here.
    * A pre-provisioned account without a password (e.g. a teacher created by an admin) can
      only be activated with the one-time invite code issued by an authorized teacher/admin.
      Its role is never taken from the request.
    """
    _require_local_auth()
    if payload.role is not None and payload.role.strip().lower() != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public registration creates student accounts only. "
            "Teacher accounts are provisioned by an administrator or teacher.",
        )

    email = _normalize_email(payload.email)
    problem = password_problem(payload.password, email=email, name=payload.name)
    if problem:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)
    claim_key = f"{client_ip(request)}|{email}"
    wait = register_ip_window.hit(client_ip(request))
    if wait:
        raise too_many("Too many registration attempts. Please try again later.", wait)
    existing = db.query(User).filter(func.lower(User.email) == email).first()

    if existing:
        if existing.password_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An account with this email already exists. Please log in.",
            )
        # Pre-provisioned account with no password: require a valid, unexpired invite code.
        wait = register_claim_lock.remaining_lock(claim_key)
        if wait:
            raise too_many("Too many invalid invitation codes. Try again later.", wait)
        expired = bool(existing.invite_expires_at and existing.invite_expires_at < datetime.utcnow())
        if not verify_invite_code(payload.invite_code, existing.invite_token_hash) or expired:
            register_claim_lock.fail(claim_key)
            audit("register_claim_failed", ip=client_ip(request), target_id=existing.id, outcome="denied")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This email is reserved. Activating it requires a valid invitation code "
                "from your instructor or administrator.",
            )
        existing.password_hash = hash_password(payload.password)
        existing.invite_token_hash = None  # one-time use
        existing.invite_expires_at = None
        # role is intentionally left untouched; name is kept as provisioned.
        db.commit()
        db.refresh(existing)
        user = existing
    else:
        user = User(
            name=payload.name.strip(),
            email=email,
            role="student",
            password_hash=hash_password(payload.password),
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    audit("register", ip=client_ip(request), actor_id=user.id, actor_role=user.role,
          activated_invite=bool(existing))
    token = create_access_token(user)
    set_auth_cookies(response, token)
    return AuthResponse(access_token=token, user=user)


@app.post("/auth/login", response_model=AuthResponse, tags=["Auth"])
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """
    Brute-force protected login. Throttled per IP, with temporary lockouts after repeated failures
    (per IP+email and per email). Unknown email, wrong password and not-yet-activated accounts all
    return the same 401 and take comparable time, so the endpoint can't be used to find accounts.
    """
    _require_local_auth()
    email = _normalize_email(payload.email)
    ip = client_ip(request)
    pair_key = f"{ip}|{email}"

    wait = login_ip_window.hit(ip)
    if wait:
        audit("login_throttled", ip=ip, outcome="denied", email=email)
        raise too_many("Too many login attempts. Please wait and try again.", wait)
    wait = max(login_pair_lock.remaining_lock(pair_key), login_email_lock.remaining_lock(email))
    if wait:
        audit("login_locked_out", ip=ip, outcome="denied", email=email)
        raise too_many("Too many failed login attempts for this account. Try again later.", wait)

    user = db.query(User).filter(func.lower(User.email) == email).first()
    # Always run one password-hash verification so response time doesn't reveal account existence.
    stored = user.password_hash if user and user.password_hash else dummy_password_hash()
    ok = verify_password(payload.password, stored) and bool(user and user.password_hash)
    if not ok:
        login_pair_lock.fail(pair_key)
        login_email_lock.fail(email)
        audit("login_failed", ip=ip, outcome="denied", email=email, target_id=user.id if user else None)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")

    login_pair_lock.success(pair_key)
    login_email_lock.success(email)
    if user.is_active is False:
        # Only reachable with the correct password, so this does not help enumerate accounts.
        audit("login_denied_deactivated", ip=ip, target_id=user.id, outcome="denied")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated. Contact an administrator.",
        )
    audit("login_success", ip=ip, actor_id=user.id, actor_role=user.role)
    token = create_access_token(user)
    set_auth_cookies(response, token)
    return AuthResponse(access_token=token, user=user)


@app.post("/auth/logout", tags=["Auth"])
def logout_current_session(response: Response):
    """Clear HttpOnly session & CSRF cookies for the current browser."""
    clear_auth_cookies(response)
    return {"message": "Signed out."}


@app.post("/auth/change-password", response_model=AuthResponse, tags=["Auth"])
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change your own password. Revokes every other session and returns a fresh token for this one."""
    ip = client_ip(request)
    key = f"pwchange:{current_user.id}"
    wait = login_pair_lock.remaining_lock(key)
    if wait:
        raise too_many("Too many failed attempts. Try again later.", wait)
    if not verify_password(payload.current_password, current_user.password_hash):
        login_pair_lock.fail(key)
        audit("password_change_failed", ip=ip, actor_id=current_user.id, actor_role=current_user.role, outcome="denied")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Current password is incorrect.")
    login_pair_lock.success(key)
    problem = password_problem(payload.new_password, email=current_user.email, name=current_user.name)
    if problem:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)
    if verify_password(payload.new_password, current_user.password_hash):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="New password must differ from the current one.")
    current_user.password_hash = hash_password(payload.new_password)
    current_user.token_version = int(current_user.token_version or 0) + 1
    current_user.invite_token_hash = None  # also cancels any outstanding reset code
    current_user.invite_expires_at = None
    db.commit()
    db.refresh(current_user)
    audit("password_changed", ip=ip, actor_id=current_user.id, actor_role=current_user.role)
    token = create_access_token(current_user)
    set_auth_cookies(response, token)
    return AuthResponse(access_token=token, user=current_user)


@app.post("/auth/logout-all", tags=["Auth"])
def logout_all_sessions(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Revoke every access token issued to you (all devices, including this one)."""
    current_user.token_version = int(current_user.token_version or 0) + 1
    db.commit()
    clear_auth_cookies(response)
    audit("sessions_revoked", ip=client_ip(request), actor_id=current_user.id, actor_role=current_user.role)
    return {"message": "All sessions have been signed out."}


@app.post("/auth/reset-password", response_model=AuthResponse, tags=["Auth"])
def reset_password(payload: ResetPasswordRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """Complete a password reset with a one-time code issued by a teacher/admin (or the operator CLI)."""
    _require_local_auth()
    ip = client_ip(request)
    email = _normalize_email(payload.email)
    key = f"reset:{ip}|{email}"
    wait = register_ip_window.hit(f"reset:{ip}")
    if wait:
        raise too_many("Too many attempts. Please try again later.", wait)
    wait = register_claim_lock.remaining_lock(key)
    if wait:
        raise too_many("Too many invalid reset codes. Try again later.", wait)

    user = db.query(User).filter(func.lower(User.email) == email).first()
    valid = bool(
        user
        and user.is_active is not False
        and user.password_hash
        and user.invite_token_hash
        and not (user.invite_expires_at and user.invite_expires_at < datetime.utcnow())
        and verify_invite_code(payload.reset_code, user.invite_token_hash)
    )
    if not valid:
        register_claim_lock.fail(key)
        audit("password_reset_failed", ip=ip, outcome="denied", email=email)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or expired reset code.")
    problem = password_problem(payload.new_password, email=user.email, name=user.name)
    if problem:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)

    user.password_hash = hash_password(payload.new_password)
    user.invite_token_hash = None  # one-time
    user.invite_expires_at = None
    user.token_version = int(user.token_version or 0) + 1  # kills sessions an attacker may hold
    db.commit()
    db.refresh(user)
    register_claim_lock.success(key)
    login_pair_lock.success(f"{ip}|{email}")
    login_email_lock.success(email)
    audit("password_reset", ip=ip, actor_id=user.id, actor_role=user.role)
    token = create_access_token(user)
    set_auth_cookies(response, token)
    return AuthResponse(access_token=token, user=user)


@app.get("/auth/me", response_model=UserResponse, tags=["Auth"])
def read_current_user(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.services.roll_numbers import get_student_roll_map

    rmap = get_student_roll_map(db, [current_user.id]).get(current_user.id, {}) if current_user.role == "student" else {}
    return UserResponse(
        id=current_user.id,
        name=current_user.name,
        email=current_user.email,
        role=current_user.role,
        created_at=current_user.created_at,
        roll_number=rmap.get("roll_number"),
        course_name=rmap.get("course_name"),
        academic_year=rmap.get("academic_year"),
        division=rmap.get("division"),
    )


# =========================================================
# USER ENDPOINTS
# =========================================================

def _is_staff(user: User) -> bool:
    return user.role in ("teacher", "admin")


def _issue_invite(target: User) -> str:
    """Create a fresh one-time invite code for `target`; returns the plaintext code (shown once)."""
    code = generate_invite_code()
    target.invite_token_hash = hash_invite_code(code)
    target.invite_expires_at = datetime.utcnow() + timedelta(hours=INVITE_TTL_HOURS)
    return code


def _provision_response(
    user: User,
    code: Optional[str],
    delivery: Optional[EmailDeliveryResult] = None,
) -> UserProvisionResponse:
    return UserProvisionResponse(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        created_at=user.created_at,
        invite_code=code,
        invite_expires_at=user.invite_expires_at if code else None,
        email_sent=delivery.sent if delivery else False,
        email_status=delivery.status if delivery else "not_configured",
        email_message=delivery.message if delivery else None,
    )


@app.post("/users", response_model=UserProvisionResponse, status_code=status.HTTP_201_CREATED, tags=["Users"])
def create_user(
    user: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """
    Account provisioning.

    POLICY: only admins may create teacher or admin accounts. Teachers may provision students.
    The account is created WITHOUT a password and can only be activated with the returned
    one-time invite code (shown once).
    """
    if user.role in ("teacher", "admin") and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin can create teacher or admin accounts.",
        )

    email = _normalize_email(user.email)
    existing_user = db.query(User).filter(func.lower(User.email) == email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email address already exists.",
        )

    raw_roll = (user.roll_number or "").strip()
    if user.course_id is not None:
        if user.role != "student":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Course enrollment and roll numbers apply to student accounts only.",
            )
        if not raw_roll:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Official roll number is required when enrolling a student into an academic class.",
            )
        from app.services.courses import require_course_teacher
        require_course_teacher(db, user.course_id, current_user, require_edit=True)
    elif raw_roll:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please select a course/class when assigning a roll number.",
        )

    new_user = User(
        name=user.name.strip(),
        email=email,
        role=user.role,
    )
    code = _issue_invite(new_user)
    db.add(new_user)
    db.flush()

    roll_meta = {}
    if user.course_id is not None:
        from app.services.courses import enroll_students_in_course, get_course_or_404
        from app.services.roll_numbers import assign_student_roll_number

        course_obj = get_course_or_404(db, user.course_id)
        enroll_students_in_course(db, user.course_id, [new_user.id])
        r_res = assign_student_roll_number(
            db,
            course_id=user.course_id,
            student_id=new_user.id,
            roll_number=raw_roll,
        )
        roll_meta = {
            "roll_number": r_res["roll_number"],
            "course_id": course_obj.id,
            "course_name": course_obj.name,
            "academic_year": course_obj.academic_year,
            "division": course_obj.division,
        }

    db.commit()
    db.refresh(new_user)
    delivery = send_invite_email(new_user.email, new_user.name, new_user.role, code, new_user.invite_expires_at)
    audit(
        "user_provisioned",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=new_user.id,
        target_role=new_user.role,
        email_status=delivery.status,
    )
    resp = _provision_response(new_user, code, delivery)
    for k, v in roll_meta.items():
        setattr(resp, k, v)
    return resp


@app.post("/users/{user_id}/invite", response_model=UserProvisionResponse, tags=["Users"])
def reissue_user_invite(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """
    Issue a new one-time activation code for an existing account that has no password yet
    (safe migration path for pre-seeded accounts). Accounts that already have a password are
    never touched. Only admins can invite admin/teacher accounts' elevated roles.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if target.role != "student" and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an admin can invite teacher or admin accounts.",
        )
    if target.password_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account is already activated.",
        )
    code = _issue_invite(target)
    db.commit()
    db.refresh(target)
    delivery = send_invite_email(target.email, target.name, target.role, code, target.invite_expires_at)
    audit(
        "user_invite_reissued",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=target.id,
        target_role=target.role,
        email_status=delivery.status,
    )
    return _provision_response(target, code, delivery)


@app.post("/users/{user_id}/reset-code", response_model=UserProvisionResponse, tags=["Users"])
def issue_user_reset_code(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """
    Issue a one-time password-reset code for an already-activated account.
    Teachers may only issue reset codes for students; admins may issue for any role.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if current_user.role != "admin" and target.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teachers may only issue password reset codes for students.",
        )
    if not target.password_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account is not activated yet; issue an invite instead.",
        )
    code = _issue_invite(target)
    db.commit()
    db.refresh(target)
    delivery = send_password_reset_email(target.email, target.name, code, target.invite_expires_at)
    audit(
        "user_reset_code_issued",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=target.id,
        target_role=target.role,
        email_status=delivery.status,
    )
    return _provision_response(target, code, delivery)


def _account_status(u: User) -> str:
    """active | invited | invite_expired | not_invited (derived from password/invite columns)."""
    if u.password_hash:
        return "active"
    if not u.invite_token_hash:
        return "not_invited"
    if u.invite_expires_at and u.invite_expires_at < datetime.utcnow():
        return "invite_expired"
    return "invited"


@app.get("/users/management", response_model=List[UserManagementEntry], tags=["Users"])
def list_users_for_management(
    role: Optional[str] = Query(None, pattern="^(student|teacher|admin)$"),
    status_filter: Optional[str] = Query(None, alias="status", pattern="^(active|invited|invite_expired|not_invited)$"),
    search: Optional[str] = Query(None, max_length=100),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """
    Users & Invites directory with activation status. Admins see every account; teachers only
    see (and manage) students. Never returns password hashes or invite codes.
    """
    query = db.query(User)
    if current_user.role != "admin":
        if role in ("teacher", "admin"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can list teacher or admin accounts.")
        query = query.filter(User.role == "student")
    elif role:
        query = query.filter(User.role == role)
    if search and search.strip():
        like = f"%{search.strip()}%"
        query = query.filter((User.name.ilike(like)) | (User.email.ilike(like)))
    rows = query.order_by(User.id.asc()).all()
    entries = []
    for u in rows:
        st = _account_status(u)
        if status_filter and st != status_filter:
            continue
        entries.append(
            UserManagementEntry(
                id=u.id,
                name=u.name,
                email=u.email,
                role=u.role,
                created_at=u.created_at,
                status=st,
                invite_expires_at=u.invite_expires_at if st in ("invited", "invite_expired") else None,
                reset_pending=bool(u.password_hash and u.invite_token_hash),
            )
        )
    return entries[skip : skip + limit]


@app.get("/users", response_model=List[UserResponse], tags=["Users"])
def list_users(
    role: Optional[str] = Query(None, pattern="^(student|teacher|admin)$"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """
    Teacher/admin only. Teachers see the student roster (what their duties require);
    only admins can enumerate teacher/admin accounts.
    """
    if current_user.role != "admin":
        if role in ("teacher", "admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an admin can list teacher or admin accounts.",
            )
        role = "student"
    query = db.query(User)
    if role:
        query = query.filter(User.role == role)
    return query.order_by(User.id.asc()).offset(skip).limit(limit).all()


@app.get("/users/{user_id}", response_model=UserResponse, tags=["Users"])
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Self, or a student record for teachers/admins. Admins can view anyone."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is not None and user.id == current_user.id:
        return user
    if not _is_staff(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only view your own profile.")
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if current_user.role != "admin" and user.role != "student":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted to view this account.")
    return user


# =========================================================
# PROBLEM & DATASET ENDPOINTS (WITH HIDDEN TEST/DATASET PROTECTION)
# =========================================================

MAX_DATASET_FILE_BYTES = 2 * 1024 * 1024  # 2 MB per dataset file


def _sanitize_dataset_filename(name: str) -> str:
    clean = (name or "").replace("\\", "/").strip().lstrip("/")
    norm = posixpath.normpath(clean)
    if not norm or norm.startswith("..") or "/.." in norm or norm.startswith("/"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid dataset filename.")
    return norm


def _dataset_to_public_response(ds: ProblemDataset, include_content: bool = False) -> DatasetPublicResponse:
    preview: Optional[str] = None
    if ds.mime_type.startswith("text/") or ds.filename.endswith((".csv", ".json", ".txt", ".tsv", ".md")):
        try:
            raw = base64.b64decode(ds.content_b64 or "")
            preview = raw[:1200].decode("utf-8", errors="replace")
        except Exception:
            preview = None
    return DatasetPublicResponse(
        id=ds.id,
        problem_id=ds.problem_id,
        filename=ds.filename,
        visibility=ds.visibility,
        mime_type=ds.mime_type,
        size_bytes=ds.size_bytes,
        description=ds.description,
        preview_text=preview,
        content_b64=ds.content_b64 if include_content else None,
        created_at=ds.created_at,
    )


def _safe_json_loads(raw: Optional[str], default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _active_test_cases(p: Optional[Problem]) -> List[TestCase]:
    """Return active (non-archived) test cases for a problem ordered by id."""
    if not p or not getattr(p, "test_cases", None):
        return []
    return sorted(
        [tc for tc in p.test_cases if getattr(tc, "archived_at", None) is None],
        key=lambda tc: tc.id or 0,
    )


def _build_public_problem_response(p: Problem) -> ProblemResponse:
    """
    Build a ProblemResponse containing ONLY active public (`is_hidden == False`) test cases
    and public (`visibility == 'public'`) datasets.
    Hidden test case inputs/outputs, hidden datasets, and custom teacher evaluator scripts
    are never exposed to students.
    """
    active_tcs = _active_test_cases(p)
    public_tcs = [
        TestCasePublic(
            id=tc.id,
            problem_id=tc.problem_id,
            input=tc.input,
            expected_output=tc.expected_output,
            is_hidden=False,
        )
        for tc in active_tcs
        if not tc.is_hidden
    ]
    hidden_count = sum(1 for tc in active_tcs if tc.is_hidden)

    all_datasets = list(getattr(p, "datasets", []) or [])
    public_ds = [
        _dataset_to_public_response(ds, include_content=False)
        for ds in all_datasets
        if ds.visibility == "public"
    ]
    hidden_ds_count = sum(1 for ds in all_datasets if ds.visibility != "public")

    env_id = getattr(p, "environment_id", None) or "cp"
    try:
        env_obj = get_environment(env_id)
    except ValueError:
        env_obj = get_environment("cp")

    eval_cfg = _safe_json_loads(getattr(p, "evaluation_config", None), {})
    if isinstance(eval_cfg, dict):
        # Never expose custom teacher evaluator script source on public problem endpoint
        public_eval_cfg = {
            k: v
            for k, v in eval_cfg.items()
            if k not in {"custom_evaluator_script", "script"}
        }
        if "custom_evaluator_script" in eval_cfg or "script" in eval_cfg:
            public_eval_cfg["has_custom_script"] = True
    else:
        public_eval_cfg = {}

    res_ovr = _safe_json_loads(getattr(p, "resource_overrides", None), {})
    starter = _safe_json_loads(getattr(p, "starter_files", None), None)

    return ProblemResponse(
        id=p.id,
        title=p.title,
        description=p.description,
        difficulty=p.difficulty,
        topic=p.topic,
        input_format=p.input_format,
        output_format=p.output_format,
        constraints=p.constraints,
        examples=p.examples,
        environment_id=env_obj.id,
        problem_type=getattr(p, "problem_type", None) or "competitive",
        evaluation_type=getattr(p, "evaluation_type", None) or "exact",
        evaluation_config=public_eval_cfg,
        resource_overrides=effective_profile(env_obj, res_ovr if isinstance(res_ovr, dict) else None),
        starter_files=starter,
        entry_point=getattr(p, "entry_point", None),
        max_score=float(getattr(p, "max_score", None) or 10.0),
        created_by=p.created_by,
        created_at=p.created_at,
        updated_at=p.updated_at,
        test_cases=public_tcs,
        hidden_test_count=hidden_count,
        datasets=public_ds,
        hidden_dataset_count=hidden_ds_count,
        environment_info=env_obj.to_public_dict(),
    )


def _serialize_json_field(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val)


@app.post("/problems", response_model=ProblemResponse, status_code=status.HTTP_201_CREATED, tags=["Problems"])
def create_problem(
    problem: ProblemCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    problem.created_by = current_user.id

    env_id = (problem.environment_id or "cp").strip()
    try:
        env_obj = get_environment(env_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    eval_type = (problem.evaluation_type or "exact").strip()
    if eval_type not in SUPPORTED_EVALUATION_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported evaluation_type '{eval_type}'. Allowed: {', '.join(SUPPORTED_EVALUATION_TYPES)}.",
        )

    new_problem = Problem(
        title=problem.title,
        description=problem.description,
        difficulty=problem.difficulty,
        topic=problem.topic,
        input_format=problem.input_format,
        output_format=problem.output_format,
        constraints=problem.constraints,
        examples=problem.examples,
        environment_id=env_obj.id,
        problem_type=problem.problem_type or "competitive",
        evaluation_type=eval_type,
        evaluation_config=_serialize_json_field(problem.evaluation_config),
        resource_overrides=_serialize_json_field(problem.resource_overrides),
        starter_files=_serialize_json_field(problem.starter_files),
        entry_point=problem.entry_point,
        max_score=float(problem.max_score or 10.0),
        created_by=current_user.id,
    )
    db.add(new_problem)
    db.flush()

    if problem.test_cases:
        for tc in problem.test_cases:
            if not (tc.input or "").strip() and not (tc.expected_output or "").strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Test cases cannot have both empty input and empty expected output.",
                )
            new_tc = TestCase(
                problem_id=new_problem.id,
                input=tc.input,
                expected_output=tc.expected_output,
                is_hidden=tc.is_hidden,
            )
            db.add(new_tc)

    if problem.additional_test_cases:
        for atc in problem.additional_test_cases:
            db.add(
                TestCase(
                    problem_id=new_problem.id,
                    input=atc.input,
                    expected_output=atc.expected_output,
                    is_hidden=bool(atc.is_hidden),
                )
            )

    if problem.datasets:
        for ds in problem.datasets:
            fname = _sanitize_dataset_filename(ds.filename)
            if ds.content_b64:
                try:
                    raw_bytes = base64.b64decode(ds.content_b64)
                except Exception:
                    raise HTTPException(status_code=400, detail=f"Invalid base64 dataset '{fname}'.")
                b64_str = ds.content_b64
            else:
                raw_bytes = (ds.content_text or "").encode("utf-8")
                b64_str = base64.b64encode(raw_bytes).decode("ascii")
            if len(raw_bytes) > MAX_DATASET_FILE_BYTES:
                raise HTTPException(status_code=400, detail=f"Dataset '{fname}' exceeds 2 MB limit.")
            db.add(
                ProblemDataset(
                    problem_id=new_problem.id,
                    filename=fname,
                    visibility=ds.visibility or "public",
                    mime_type=ds.mime_type or "text/plain",
                    size_bytes=len(raw_bytes),
                    content_b64=b64_str,
                    description=ds.description,
                )
            )

    db.commit()
    db.refresh(new_problem)
    return _build_public_problem_response(new_problem)


@app.post("/problems/{problem_id}/datasets", response_model=DatasetPublicResponse, status_code=status.HTTP_201_CREATED, tags=["Problems"])
def add_problem_dataset(
    problem_id: int,
    payload: DatasetCreate,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    if not problem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

    fname = _sanitize_dataset_filename(payload.filename)
    if payload.content_b64:
        try:
            raw_bytes = base64.b64decode(payload.content_b64)
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid base64 dataset content.")
        b64_str = payload.content_b64
    else:
        raw_bytes = (payload.content_text or "").encode("utf-8")
        b64_str = base64.b64encode(raw_bytes).decode("ascii")

    if len(raw_bytes) > MAX_DATASET_FILE_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Dataset exceeds 2 MB size limit.")

    ds = ProblemDataset(
        problem_id=problem.id,
        filename=fname,
        visibility=payload.visibility or "public",
        mime_type=payload.mime_type or "text/plain",
        size_bytes=len(raw_bytes),
        content_b64=b64_str,
        description=payload.description,
    )
    db.add(ds)
    db.commit()
    db.refresh(ds)
    return _dataset_to_public_response(ds, include_content=True)


@app.get("/problems/{problem_id}/datasets", response_model=List[DatasetPublicResponse], tags=["Problems"])
def list_problem_datasets(
    problem_id: int,
    include_content: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    if not problem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

    is_teacher = current_user.role in ("teacher", "admin")
    if not is_teacher and problem_id in _hidden_problem_ids_for_student(db, current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
    rows = (
        db.query(ProblemDataset)
        .filter(ProblemDataset.problem_id == problem_id)
        .order_by(ProblemDataset.id.asc())
        .all()
    )
    visible = rows if is_teacher else [r for r in rows if r.visibility == "public"]
    return [_dataset_to_public_response(r, include_content=include_content) for r in visible]


@app.delete("/problems/{problem_id}/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["Problems"])
def delete_problem_dataset(
    problem_id: int,
    dataset_id: int,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    ds = (
        db.query(ProblemDataset)
        .filter(ProblemDataset.id == dataset_id, ProblemDataset.problem_id == problem_id)
        .first()
    )
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
    db.delete(ds)
    db.commit()
    return None


def _as_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is not None and dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _coding_test_has_started(t: CodingTest) -> bool:
    start = _as_naive_utc(t.start_time)
    return start is None or start <= datetime.utcnow()


def _hidden_problem_ids_for_student(db: Session, student: User) -> set:
    """
    Problem IDs a student may NOT see yet: problems that belong to a coding test that has not
    started, and that are not exposed through any started test or the student's own assignments.
    """
    rows = (
        db.query(CodingTestProblem.problem_id, CodingTest.start_time)
        .join(CodingTest, CodingTest.id == CodingTestProblem.coding_test_id)
        .all()
    )
    now = datetime.utcnow()
    in_tests, started = set(), set()
    for pid, start in rows:
        in_tests.add(pid)
        start = _as_naive_utc(start)
        if start is None or start <= now:
            started.add(pid)
    hidden = in_tests - started
    if hidden:
        assigned = {
            pid
            for (pid,) in db.query(AssignmentProblem.problem_id)
            .join(AssignmentStudent, AssignmentStudent.assignment_id == AssignmentProblem.assignment_id)
            .filter(AssignmentStudent.student_id == student.id)
            .all()
        }
        hidden -= assigned
    return hidden


@app.get("/problems", response_model=List[ProblemResponse], tags=["Problems"])
def list_problems(
    difficulty: Optional[str] = Query(None, pattern="^(Easy|Medium|Hard)$"),
    topic: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Problem).filter(Problem.archived_at.is_(None))
    if difficulty:
        query = query.filter(Problem.difficulty == difficulty)
    if topic:
        query = query.filter(Problem.topic.ilike(f"%{topic}%"))
    if search:
        pattern = f"%{search}%"
        query = query.filter(
            or_(
                Problem.title.ilike(pattern),
                Problem.topic.ilike(pattern),
                Problem.description.ilike(pattern),
            )
        )
    if not _is_staff(current_user):
        hidden_ids = _hidden_problem_ids_for_student(db, current_user)
        if hidden_ids:
            query = query.filter(~Problem.id.in_(hidden_ids))

    problems = query.order_by(Problem.id.desc()).offset(skip).limit(limit).all()
    return [_build_public_problem_response(p) for p in problems]


@app.get("/problems/{problem_id}", response_model=ProblemResponse, tags=["Problems"])
def get_problem(
    problem_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    if not problem or (
        not _is_staff(current_user)
        and (problem.archived_at is not None or problem_id in _hidden_problem_ids_for_student(db, current_user))
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
    return _build_public_problem_response(problem)


@app.get("/problems/{problem_id}/test-cases", response_model=List[TestCaseResponse], tags=["Problems"])
def list_problem_test_cases_for_teacher(
    problem_id: int,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    """Teacher-only endpoint returning active public and hidden test cases for a problem."""
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    if not problem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")
    return _active_test_cases(problem)


@app.post("/problems/{problem_id}/test-cases", response_model=TestCaseResponse, status_code=status.HTTP_201_CREATED, tags=["Problems"])
def add_test_case(
    problem_id: int,
    test_case: TestCaseCreate,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    problem = db.query(Problem).filter(Problem.id == problem_id).first()
    if not problem:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

    new_tc = TestCase(
        problem_id=problem_id,
        input=test_case.input,
        expected_output=test_case.expected_output,
        is_hidden=test_case.is_hidden,
    )
    db.add(new_tc)
    db.commit()
    db.refresh(new_tc)
    return new_tc


# =========================================================
# SAMPLE EXECUTION & SUBMISSION ENDPOINTS
# =========================================================

def _submission_to_response(
    s: Submission,
    db: Session,
    include_details: bool = False,
    is_teacher: bool = False,
) -> SubmissionResponse:
    p_title = s.problem.title if s.problem else "Unknown Problem"
    u_name = s.user.name if s.user else f"User #{s.user_id}"
    max_score = get_submission_max_score(s, db, problem=s.problem)

    total_count = s.total_count or len(_active_test_cases(s.problem))
    passed_count = s.passed_count or 0

    public_results: Optional[List[PublicSubmissionCaseResult]] = None
    hidden_summary: Optional[HiddenTestsSummary] = None
    teacher_hidden_results: Optional[List[PublicSubmissionCaseResult]] = None

    if include_details:
        pub_list: List[PublicSubmissionCaseResult] = []
        tch_hidden_list: List[PublicSubmissionCaseResult] = []
        hidden_total = 0
        hidden_passed = 0

        # Order results by testcase id
        sorted_results = sorted(s.results, key=lambda r: r.test_case_id)
        pub_idx = 0
        hid_idx = 0
        for r in sorted_results:
            tc = r.test_case
            is_hidden = bool(tc.is_hidden) if tc else False
            passed = r.status == STATUS_ACCEPTED
            if is_hidden:
                hid_idx += 1
                hidden_total += 1
                if passed:
                    hidden_passed += 1
                if is_teacher and tc:
                    tch_hidden_list.append(
                        PublicSubmissionCaseResult(
                            test_case_number=hid_idx,
                            test_case_id=r.test_case_id,
                            is_hidden=True,
                            input=tc.input,
                            expected_output=tc.expected_output,
                            actual_output=r.actual_output,
                            passed=passed,
                            status=r.status,
                            execution_time=r.execution_time,
                            memory_used=r.memory_used,
                            error_message=r.error_message,
                        )
                    )
            else:
                pub_idx += 1
                pub_list.append(
                    PublicSubmissionCaseResult(
                        test_case_number=pub_idx,
                        test_case_id=r.test_case_id,
                        is_hidden=False,
                        input=tc.input if tc else "",
                        expected_output=tc.expected_output if tc else "",
                        actual_output=r.actual_output or "",
                        passed=passed,
                        status=r.status,
                        execution_time=r.execution_time,
                        memory_used=r.memory_used,
                        error_message=r.error_message,
                    )
                )

        # If compilation failed or not yet evaluated, still report total hidden test count
        if hidden_total == 0 and s.problem:
            hidden_total = sum(1 for tc in _active_test_cases(s.problem) if tc.is_hidden)

        public_results = pub_list
        hidden_summary = HiddenTestsSummary(
            total=hidden_total,
            passed=hidden_passed,
            failed=max(0, hidden_total - hidden_passed) if s.status in TERMINAL_STATUSES else 0,
        )
        if is_teacher:
            teacher_hidden_results = tch_hidden_list

    files_dict = _safe_json_loads(getattr(s, "files_json", None), None)
    metrics_dict = _safe_json_loads(getattr(s, "metrics_json", None), None)
    env_id = (getattr(s.problem, "environment_id", None) if s.problem else None) or "cp"
    eval_type = (getattr(s.problem, "evaluation_type", None) if s.problem else None) or "exact"

    prac_id = getattr(s, "practical_id", None)
    if s.submission_type == "assignment" and s.assignment_id:
        asgn_title = s.assignment.title if getattr(s, "assignment", None) else f"#{s.assignment_id}"
        ctx_label = f"Assignment: {asgn_title}"
    elif s.submission_type == "coding_test" and s.coding_test_id:
        test_title = s.coding_test.title if getattr(s, "coding_test", None) else f"#{s.coding_test_id}"
        ctx_label = f"Coding Test: {test_title}"
    elif s.submission_type == "practical" and prac_id:
        prac_obj = getattr(s, "practical", None)
        ctx_label = (
            f"Practical #{prac_obj.practical_number}: {prac_obj.title}"
            if prac_obj
            else f"Practical #{prac_id}"
        )
    else:
        ctx_label = "Practice"

    return SubmissionResponse(
        id=s.id,
        user_id=s.user_id,
        user_name=u_name,
        problem_id=s.problem_id,
        code=s.code,
        files=files_dict if isinstance(files_dict, dict) else None,
        entry_point=getattr(s, "entry_point", None),
        language=s.language,
        environment_id=env_id,
        evaluation_type=eval_type,
        status=s.status,
        score=round(float(s.score or 0.0), 2),
        max_score=max_score,
        passed_count=passed_count,
        total_count=total_count,
        execution_time=s.execution_time,
        memory_used=s.memory_used,
        error_message=s.error_message,
        metrics=metrics_dict if isinstance(metrics_dict, dict) else None,
        submitted_at=s.submitted_at,
        evaluated_at=s.evaluated_at,
        attempt_count=s.attempt_count or 0,
        submission_type=s.submission_type,
        assignment_id=s.assignment_id,
        coding_test_id=s.coding_test_id,
        practical_id=prac_id,
        context_label=ctx_label,
        problem_title=p_title,
        public_results=public_results,
        hidden_summary=hidden_summary,
        teacher_hidden_results=teacher_hidden_results,
    )


def _validate_and_normalize_files(
    code: str,
    files: Optional[Dict[str, str]],
) -> tuple[str, Optional[Dict[str, str]]]:
    """Validate single-file code or multi-file dict; return (primary_code, sanitized_files_dict)."""
    if files:
        if len(files) > 25:
            raise HTTPException(status_code=400, detail="Maximum 25 source files allowed per submission.")
        sanitized: Dict[str, str] = {}
        total_bytes = 0
        for raw_name, content in files.items():
            clean = (raw_name or "").replace("\\", "/").strip().lstrip("/")
            norm = posixpath.normpath(clean)
            if not norm or norm.startswith("..") or "/.." in norm or norm.startswith("/"):
                raise HTTPException(status_code=400, detail=f"Invalid file path '{raw_name}'.")
            if not isinstance(content, str):
                raise HTTPException(status_code=400, detail=f"Invalid file content for '{norm}'.")
            total_bytes += len(content.encode("utf-8"))
            if total_bytes > 512 * 1024:
                raise HTTPException(status_code=400, detail="Total multi-file source size exceeds 512 KB.")
            sanitized[norm] = content
        if not sanitized:
            raise HTTPException(status_code=400, detail="Submission must include at least one non-empty file.")
        primary_code = code.strip() if code and code.strip() else next(iter(sanitized.values()))
        return primary_code, sanitized

    if not code or not code.strip():
        raise HTTPException(status_code=422, detail="Source code cannot be empty.")
    return code, None


@app.post("/submissions/run-samples", response_model=RunSamplesResponse, tags=["Submissions"])
def run_problem_samples(
    payload: RunSamplesRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Execute student code against ONLY the public sample test cases and public datasets
    of a problem. Never loads or executes hidden test cases or hidden datasets,
    never creates a graded submission, and never awards XP.
    """
    _check_sample_rate_limit(current_user.id)

    norm_lang = normalize_language(payload.language)
    if not norm_lang:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported language '{payload.language}'. Supported: {', '.join(SUPPORTED_LANGUAGES)}.",
        )

    primary_code, files_dict = _validate_and_normalize_files(payload.code, payload.files)

    problem = db.query(Problem).filter(Problem.id == payload.problem_id).first()
    if not problem or (
        not _is_staff(current_user) and problem.id in _hidden_problem_ids_for_student(db, current_user)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

    public_tcs = (
        db.query(TestCase)
        .filter(
            TestCase.problem_id == problem.id,
            TestCase.is_hidden == False,  # noqa: E712
            TestCase.archived_at.is_(None),
        )
        .order_by(TestCase.id.asc())
        .all()
    )
    if not public_tcs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No public sample test cases are configured for this problem.",
        )

    public_ds = (
        db.query(ProblemDataset)
        .filter(ProblemDataset.problem_id == problem.id, ProblemDataset.visibility == "public")
        .order_by(ProblemDataset.id.asc())
        .all()
    )
    public_ds_dicts = [
        {"filename": ds.filename, "content_b64": ds.content_b64}
        for ds in public_ds
    ]

    tc_dicts = [
        {"id": tc.id, "input": tc.input, "expected_output": tc.expected_output}
        for tc in public_tcs
    ]

    env_id = getattr(problem, "environment_id", None) or "cp"
    eval_type = getattr(problem, "evaluation_type", None) or "exact"
    eval_cfg = _safe_json_loads(getattr(problem, "evaluation_config", None), {})
    res_ovr = _safe_json_loads(getattr(problem, "resource_overrides", None), {})
    entry_pt = payload.entry_point or getattr(problem, "entry_point", None)

    # Delegate execution to the isolated grader worker over internal network when configured
    if GRADER_URL:
        try:
            req_body = json.dumps(
                {
                    "problem_id": problem.id,
                    "language": norm_lang,
                    "code": primary_code,
                    "files": files_dict,
                    "entry_point": entry_pt,
                    "environment_id": env_id,
                    "evaluation_type": eval_type,
                    "evaluation_config": eval_cfg,
                    "resource_overrides": res_ovr,
                    "public_datasets": public_ds_dicts,
                    "public_test_cases": tc_dicts,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{GRADER_URL.rstrip('/')}/internal/run-samples",
                data=req_body,
                headers={
                    "Content-Type": "application/json",
                    "X-Internal-Token": INTERNAL_TOKEN,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=65) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return RunSamplesResponse(**data)
        except urllib.error.URLError as exc:
            if not INLINE_GRADING_FALLBACK:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Code execution worker is temporarily unavailable: {exc}",
                )

    data = execute_sample_cases(
        problem_id=problem.id,
        language=norm_lang,
        code=primary_code,
        public_test_cases=tc_dicts,
        files=files_dict,
        entry_point=entry_pt,
        environment_id=env_id,
        evaluation_type=eval_type,
        evaluation_config=eval_cfg,
        resource_overrides=res_ovr,
        public_datasets=public_ds_dicts,
    )
    return RunSamplesResponse(**data)


SUBMISSION_END_GRACE_SECONDS = int(os.getenv("SUBMISSION_END_GRACE_SECONDS", "60"))


def _enforce_submission_limits(db: Session, current_user: User) -> None:
    """Per-user throttle plus a cap on unfinished submissions, so one account can't flood the grader."""
    if _is_staff(current_user):
        return
    wait = submission_window.hit(f"user:{current_user.id}")
    if wait:
        raise too_many("Too many submissions. Please wait a moment before submitting again.", wait)
    unfinished = (
        db.query(Submission)
        .filter(Submission.user_id == current_user.id, ~Submission.status.in_(TERMINAL_STATUSES))
        .count()
    )
    if unfinished >= MAX_UNFINISHED_SUBMISSIONS:
        raise too_many("You have too many submissions still being graded. Wait for them to finish.", 10)


def _validate_submission_context(
    db: Session, sub: SubmissionCreate, target_user_id: int, problem: Problem, actor: User
) -> None:
    """
    A submission's assignment / coding-test / practical context must be real, must contain the
    submitted problem, and (for students) must actually belong to / be open for that student.
    """
    actor_is_staff = _is_staff(actor)

    if sub.submission_type == "assignment":
        a = db.query(Assignment).filter(Assignment.id == sub.assignment_id).first()
        if not a:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
        if not any(st.student_id == target_user_id for st in a.students) and not actor_is_staff:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This assignment is not assigned to you.")
        if a.problems and problem.id not in {ap.problem_id for ap in a.problems}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Problem is not part of this assignment.")
        if not actor_is_staff:
            allowed, reason = _check_late_submission_allowed(db, "assignment", a.id, a.deadline)
            if not allowed:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)

    elif sub.submission_type == "coding_test":
        t = db.query(CodingTest).filter(CodingTest.id == sub.coding_test_id).first()
        if not t:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")
        if problem.id not in {ctp.problem_id for ctp in t.problems}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Problem is not part of this coding test.")
        if not actor_is_staff:
            if not _is_coding_test_visible_to_student(db, t.id, target_user_id):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This coding test is not assigned to your enrolled courses.")
            now = datetime.utcnow()
            start, end = _as_naive_utc(t.start_time), _as_naive_utc(t.end_time)
            if start and now < start:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This coding test is not currently open.")
            if end and now > end + timedelta(seconds=SUBMISSION_END_GRACE_SECONDS):
                pol = _get_penalty_policy(db, "coding_test", t.id)
                if pol and pol.enabled and pol.allow_late_submission:
                    allowed, reason = _check_late_submission_allowed(db, "coding_test", t.id, end, now=now)
                    if not allowed:
                        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)
                else:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This coding test is not currently open.")

    elif sub.submission_type == "practical":
        prac = db.query(AcademicPractical).filter(AcademicPractical.id == sub.practical_id).first()
        if not prac:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")
        if prac.problem_id and prac.problem_id != problem.id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Problem does not match this practical.")
        if not actor_is_staff:
            assigned = (
                db.query(AcademicPracticalStudent)
                .filter(
                    AcademicPracticalStudent.practical_id == prac.id,
                    AcademicPracticalStudent.student_id == target_user_id,
                )
                .first()
            )
            if not assigned:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This practical is not assigned to you.")
            allowed, reason = _check_late_submission_allowed(db, "practical", prac.id, prac.deadline)
            if not allowed:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)


@app.post("/submissions", response_model=SubmissionResponse, status_code=status.HTTP_201_CREATED, tags=["Submissions"])
def create_submission(
    sub: SubmissionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _enforce_submission_limits(db, current_user)

    # Prevent student impersonation
    if sub.user_id is not None and sub.user_id != current_user.id:
        if current_user.role not in ("teacher", "admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You cannot submit solutions on behalf of another user.",
            )
        target_user_id = sub.user_id
    else:
        target_user_id = current_user.id

    norm_lang = normalize_language(sub.language)
    if not norm_lang:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported language '{sub.language}'. Supported: {', '.join(SUPPORTED_LANGUAGES)}.",
        )

    primary_code, files_dict = _validate_and_normalize_files(sub.code, sub.files)

    user = db.query(User).filter(User.id == target_user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    problem = db.query(Problem).filter(Problem.id == sub.problem_id).first()
    if not problem or (
        not _is_staff(current_user) and problem.id in _hidden_problem_ids_for_student(db, current_user)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Problem not found.")

    context_count = sum(
        [
            1 if sub.assignment_id is not None else 0,
            1 if sub.coding_test_id is not None else 0,
            1 if sub.practical_id is not None else 0,
        ]
    )

    if sub.submission_type == "practice":
        if context_count > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Practice submissions must not have assignment, coding test, or practical context IDs.",
            )
    elif sub.submission_type == "assignment":
        if sub.assignment_id is None or context_count != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Assignment submission requires an assignment_id and no other context IDs.",
            )
    elif sub.submission_type == "coding_test":
        if sub.coding_test_id is None or context_count != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Coding test submission requires a coding_test_id and no other context IDs.",
            )
    elif sub.submission_type == "practical":
        if sub.practical_id is None or context_count != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Academic practical submission requires a practical_id and no other context IDs.",
            )

    total_tcs = len(_active_test_cases(problem))

    _validate_submission_context(db, sub, target_user_id, problem, current_user)

    new_sub = Submission(
        user_id=target_user_id,
        problem_id=sub.problem_id,
        code=primary_code,
        files_json=json.dumps(files_dict) if files_dict else None,
        entry_point=sub.entry_point or getattr(problem, "entry_point", None),
        language=norm_lang,
        status=STATUS_PENDING,
        score=0.0,
        passed_count=0,
        total_count=total_tcs,
        submission_type=sub.submission_type,
        assignment_id=sub.assignment_id,
        coding_test_id=sub.coding_test_id,
        practical_id=sub.practical_id,
    )
    db.add(new_sub)
    db.flush()

    # Track participation in CodingTestStudent without awarding unearned points
    if sub.submission_type == "coding_test" and sub.coding_test_id:
        record = (
            db.query(CodingTestStudent)
            .filter(
                CodingTestStudent.coding_test_id == sub.coding_test_id,
                CodingTestStudent.student_id == target_user_id,
            )
            .first()
        )
        if not record:
            record = CodingTestStudent(
                coding_test_id=sub.coding_test_id,
                student_id=target_user_id,
                started_at=datetime.utcnow(),
                status="in_progress",
                score=0.0,
                xp_awarded=False,
                xp_awarded_amount=0,
            )
            db.add(record)

    # Track AcademicPracticalStudent submission status automatically when linked to a coding problem
    if sub.submission_type == "practical" and sub.practical_id:
        prac = db.query(AcademicPractical).filter(AcademicPractical.id == sub.practical_id).first()
        if prac:
            now_dt = datetime.utcnow()
            is_late = bool(prac.deadline and now_dt > prac.deadline)
            prac_status = "Late Submission" if is_late else "Submitted"
            ps_rec = (
                db.query(AcademicPracticalStudent)
                .filter(
                    AcademicPracticalStudent.practical_id == sub.practical_id,
                    AcademicPracticalStudent.student_id == target_user_id,
                )
                .first()
            )
            if ps_rec:
                ps_rec.submission_id = new_sub.id
                ps_rec.submitted_at = now_dt
                ps_rec.status = prac_status
            else:
                ps_rec = AcademicPracticalStudent(
                    practical_id=sub.practical_id,
                    student_id=target_user_id,
                    assigned_at=now_dt,
                    submitted_at=now_dt,
                    status=prac_status,
                    submission_id=new_sub.id,
                )
                db.add(ps_rec)

    if sub.submission_type == "assignment" and sub.assignment_id:
        _sync_activity_penalties(db, "assignment", sub.assignment_id, student_id=target_user_id)
    elif sub.submission_type == "practical" and sub.practical_id:
        _sync_activity_penalties(db, "practical", sub.practical_id, student_id=target_user_id)
    elif sub.submission_type == "coding_test" and sub.coding_test_id:
        _sync_activity_penalties(db, "coding_test", sub.coding_test_id, student_id=target_user_id)

    db.commit()
    db.refresh(new_sub)

    # When running outside Docker without a separate `grader` service, optionally
    # trigger background evaluation so non-Docker local runs also evaluate automatically.
    if not GRADER_URL and INLINE_GRADING_FALLBACK:
        threading.Thread(target=evaluate_submission_by_id, args=(new_sub.id,), daemon=True).start()

    return _submission_to_response(new_sub, db, include_details=True, is_teacher=current_user.role in ("teacher", "admin"))


def _apply_submission_filters(
    query,
    *,
    user_id: Optional[int] = None,
    problem_id: Optional[int] = None,
    submission_type: Optional[str] = None,
    student_search: Optional[str] = None,
    problem_search: Optional[str] = None,
    language: Optional[str] = None,
    status_filter: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    if user_id is not None:
        query = query.filter(Submission.user_id == user_id)
    if problem_id is not None:
        query = query.filter(Submission.problem_id == problem_id)
    if submission_type:
        query = query.filter(Submission.submission_type == submission_type.strip().lower())
    if language:
        norm_l = normalize_language(language) or language.strip().lower()
        query = query.filter(func.lower(Submission.language) == norm_l)
    if status_filter:
        sf = status_filter.strip()
        if sf.lower() == "pending_or_failed":
            query = query.filter(Submission.status != STATUS_ACCEPTED)
        else:
            query = query.filter(Submission.status == sf)
    if student_search and student_search.strip():
        sq = f"%{student_search.strip()}%"
        query = query.join(User, Submission.user_id == User.id).filter(
            (User.name.ilike(sq)) | (User.email.ilike(sq))
        )
    if problem_search and problem_search.strip():
        pq = f"%{problem_search.strip()}%"
        query = query.join(Problem, Submission.problem_id == Problem.id).filter(
            Problem.title.ilike(pq)
        )
    if date_from and date_from.strip():
        try:
            dt_from = datetime.fromisoformat(date_from.strip().replace("Z", ""))
            query = query.filter(Submission.submitted_at >= dt_from)
        except ValueError:
            pass
    if date_to and date_to.strip():
        try:
            raw_to = date_to.strip().replace("Z", "")
            dt_to = datetime.fromisoformat(raw_to)
            if len(raw_to) <= 10:
                dt_to = dt_to + timedelta(days=1) - timedelta(microseconds=1)
            query = query.filter(Submission.submitted_at <= dt_to)
        except ValueError:
            pass
    return query


@app.get("/submissions", response_model=List[SubmissionResponse], tags=["Submissions"])
def list_submissions(
    user_id: Optional[int] = Query(None),
    problem_id: Optional[int] = Query(None),
    submission_type: Optional[str] = Query(None),
    student_search: Optional[str] = Query(None),
    problem_search: Optional[str] = Query(None),
    language: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    sort_by: Optional[str] = Query("latest", pattern="^(latest|highest_score|execution_time)$"),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_teacher = current_user.role in ("teacher", "admin")
    query = db.query(Submission)

    if not is_teacher:
        if user_id is not None and user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Students may only view their own submissions.",
            )
        target_uid = current_user.id
    else:
        target_uid = user_id

    query = _apply_submission_filters(
        query,
        user_id=target_uid,
        problem_id=problem_id,
        submission_type=submission_type,
        student_search=student_search if is_teacher else None,
        problem_search=problem_search,
        language=language,
        status_filter=status_filter,
        date_from=date_from,
        date_to=date_to,
    )

    if sort_by == "highest_score":
        query = query.order_by(desc(Submission.score), desc(Submission.submitted_at), desc(Submission.id))
    elif sort_by == "execution_time":
        query = query.order_by(
            Submission.execution_time.is_(None),
            Submission.execution_time.asc(),
            desc(Submission.submitted_at),
            desc(Submission.id),
        )
    else:
        query = query.order_by(desc(Submission.submitted_at), desc(Submission.id))

    submissions = query.offset(skip).limit(limit).all()
    return [_submission_to_response(s, db, include_details=False, is_teacher=is_teacher) for s in submissions]


@app.get(
    "/submissions/grouped/by-student",
    response_model=List[TeacherGroupedStudentSubmission],
    tags=["Submissions"],
)
def list_grouped_submissions_by_student(
    student_search: Optional[str] = Query(None),
    problem_search: Optional[str] = Query(None),
    problem_id: Optional[int] = Query(None),
    submission_type: Optional[str] = Query(None),
    language: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    sort_by: Optional[str] = Query("latest", pattern="^(latest|highest_score|execution_time|total_submissions)$"),
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    """
    Consolidated student submission records for the Teacher Class Submissions view.
    Groups all historical attempts by student without deleting or merging distinct student records.
    """
    query = db.query(Submission)
    query = _apply_submission_filters(
        query,
        problem_id=problem_id,
        submission_type=submission_type,
        student_search=student_search,
        problem_search=problem_search,
        language=language,
        status_filter=status_filter,
        date_from=date_from,
        date_to=date_to,
    )
    subs = query.order_by(desc(Submission.submitted_at), desc(Submission.id)).all()

    by_student: Dict[int, List[Submission]] = defaultdict(list)
    for s in subs:
        by_student[s.user_id].append(s)

    user_ids = list(by_student.keys())
    users_map = (
        {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}
        if user_ids
        else {}
    )

    grouped: List[TeacherGroupedStudentSubmission] = []
    for uid, student_subs in by_student.items():
        u = users_map.get(uid)
        s_name = u.name if u else f"User #{uid}"
        s_email = u.email if u else ""
        total_cnt = len(student_subs)
        distinct_probs = len({s.problem_id for s in student_subs})
        accepted_cnt = sum(1 for s in student_subs if s.status == STATUS_ACCEPTED)
        pending_cnt = sum(1 for s in student_subs if s.status in (STATUS_PENDING, STATUS_RUNNING))
        failed_cnt = total_cnt - accepted_cnt - pending_cnt
        pending_or_failed = total_cnt - accepted_cnt
        best_sc = round(max((float(s.score or 0.0) for s in student_subs), default=0.0), 2)
        latest = student_subs[0]

        grouped.append(
            TeacherGroupedStudentSubmission(
                user_id=uid,
                student_name=s_name,
                student_email=s_email,
                total_submissions=total_cnt,
                problems_attempted=distinct_probs,
                accepted_count=accepted_cnt,
                pending_or_failed_count=pending_or_failed,
                pending_count=pending_cnt,
                failed_count=failed_cnt,
                best_score=best_sc,
                latest_submitted_at=latest.submitted_at,
                latest_verdict=latest.status,
            )
        )

    if sort_by == "highest_score":
        grouped.sort(key=lambda g: (g.best_score, g.accepted_count, g.total_submissions), reverse=True)
    elif sort_by == "total_submissions":
        grouped.sort(key=lambda g: (g.total_submissions, g.accepted_count), reverse=True)
    else:
        grouped.sort(
            key=lambda g: (g.latest_submitted_at is not None, g.latest_submitted_at or datetime.min),
            reverse=True,
        )

    return grouped


@app.get(
    "/submissions/grouped/by-problem",
    response_model=List[StudentGroupedProblemSubmission],
    tags=["Submissions"],
)
def list_grouped_submissions_by_problem(
    user_id: Optional[int] = Query(None),
    submission_type: Optional[str] = Query(None),
    problem_search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Consolidated submission history grouped by unique (problem_id, context) for the Student
    My Submission History view. Preserves every historical attempt in MySQL.
    """
    is_teacher = current_user.role in ("teacher", "admin")
    if not is_teacher:
        if user_id is not None and user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Students may only view their own submission history.",
            )
        target_uid = current_user.id
    else:
        target_uid = user_id or current_user.id

    query = db.query(Submission).filter(Submission.user_id == target_uid)
    query = _apply_submission_filters(
        query,
        submission_type=submission_type,
        problem_search=problem_search,
    )
    subs = query.order_by(desc(Submission.submitted_at), desc(Submission.id)).all()

    # Group by (problem_id, submission_type, assignment_id, coding_test_id, practical_id)
    groups: Dict[tuple, List[Submission]] = defaultdict(list)
    for s in subs:
        prac_id = getattr(s, "practical_id", None)
        key = (
            s.problem_id,
            s.submission_type or "practice",
            s.assignment_id,
            s.coding_test_id,
            prac_id,
        )
        groups[key].append(s)

    result: List[StudentGroupedProblemSubmission] = []
    for key, attempts in groups.items():
        pid, stype, aid, ctid, prac_id = key
        latest = attempts[0]
        p_title = latest.problem.title if latest.problem else f"Problem #{pid}"
        max_sc = get_submission_max_score(latest, db, problem=latest.problem)
        best_sc = round(max((float(a.score or 0.0) for a in attempts), default=0.0), 2)
        best_passed = max((int(a.passed_count or 0) for a in attempts), default=0)
        total_tcs = max(
            (int(a.total_count or 0) for a in attempts),
            default=len(_active_test_cases(latest.problem)),
        )
        exec_times = [float(a.execution_time) for a in attempts if a.execution_time is not None]
        best_exec = round(min(exec_times), 2) if exec_times else None

        if stype == "assignment" and aid:
            asgn_title = latest.assignment.title if getattr(latest, "assignment", None) else f"#{aid}"
            ctx_label = f"Assignment: {asgn_title}"
        elif stype == "coding_test" and ctid:
            test_title = latest.coding_test.title if getattr(latest, "coding_test", None) else f"#{ctid}"
            ctx_label = f"Coding Test: {test_title}"
        elif stype == "practical" and prac_id:
            prac_obj = getattr(latest, "practical", None)
            ctx_label = (
                f"Practical #{prac_obj.practical_number}: {prac_obj.title}"
                if prac_obj
                else f"Practical #{prac_id}"
            )
        else:
            ctx_label = "Practice"

        g_key = f"{pid}:{stype}:{aid or 0}:{ctid or 0}:{prac_id or 0}"
        result.append(
            StudentGroupedProblemSubmission(
                group_key=g_key,
                problem_id=pid,
                problem_title=p_title,
                submission_type=stype,
                context_label=ctx_label,
                assignment_id=aid,
                coding_test_id=ctid,
                practical_id=prac_id,
                total_attempts=len(attempts),
                latest_submission_id=latest.id,
                latest_verdict=latest.status,
                latest_language=latest.language,
                latest_submitted_at=latest.submitted_at,
                best_score=best_sc,
                max_score=max_sc,
                best_passed_count=best_passed,
                total_test_cases=total_tcs,
                best_execution_time=best_exec,
            )
        )

    result.sort(
        key=lambda r: (r.latest_submitted_at is not None, r.latest_submitted_at or datetime.min),
        reverse=True,
    )
    return result


@app.get("/submissions/{submission_id}", response_model=SubmissionResponse, tags=["Submissions"])
def get_submission(
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sub = db.query(Submission).filter(Submission.id == submission_id).first()
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    is_teacher = current_user.role in ("teacher", "admin")
    if not is_teacher and sub.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access another student's submission.",
        )

    return _submission_to_response(sub, db, include_details=True, is_teacher=is_teacher)


# =========================================================
# ASSIGNMENT ENDPOINTS
# =========================================================

def _compute_student_assignment_status(
    a: Assignment,
    student_id: int,
    db: Session,
) -> dict:
    """
    Determine a student's status on an assignment from actual database records:
      - Pending: student has not submitted anything for this assignment.
      - In Progress: student has submitted some (but not all) required problems, or started working.
      - Late: all required problems submitted, and submitted after the assignment deadline.
      - Submitted: all required problems submitted on time, but evaluation is still pending/running.
      - Evaluated: all required problems have been submitted and evaluated on time.
    """
    required_pids = [ap.problem_id for ap in a.problems if ap.problem]
    total_probs = len(required_pids)

    subs = (
        db.query(Submission)
        .filter(
            Submission.assignment_id == a.id,
            Submission.user_id == student_id,
            Submission.submission_type == "assignment",
        )
        .order_by(desc(Submission.submitted_at), desc(Submission.id))
        .all()
    )

    submitted_pids = {s.problem_id for s in subs if s.problem_id in required_pids} if required_pids else {s.problem_id for s in subs}
    evaluated_pids = {
        s.problem_id
        for s in subs
        if s.status in TERMINAL_STATUSES and (not required_pids or s.problem_id in required_pids)
    }
    sub_count = len(submitted_pids)
    eval_count = len(evaluated_pids)
    latest_sub_at = subs[0].submitted_at if subs else None

    ast_rec = next((st for st in a.students if st.student_id == student_id), None)
    ast_raw_status = (ast_rec.status or "assigned").lower() if ast_rec else "assigned"

    if total_probs == 0:
        if not subs:
            status_label = "In Progress" if ast_raw_status == "in_progress" else "Pending"
        else:
            is_late = bool(a.deadline and latest_sub_at and latest_sub_at > a.deadline)
            if is_late:
                status_label = "Late"
            elif any(s.status in TERMINAL_STATUSES for s in subs):
                status_label = "Evaluated"
            else:
                status_label = "Submitted"
        progress_txt = "Submitted" if subs else "No problems attached"
    else:
        if sub_count == 0:
            status_label = "In Progress" if ast_raw_status == "in_progress" else "Pending"
        elif sub_count < total_probs:
            status_label = "In Progress"
        else:
            # All required problems have at least one submission
            is_late = bool(a.deadline and latest_sub_at and latest_sub_at > a.deadline)
            if is_late:
                status_label = "Late"
            elif eval_count >= total_probs:
                status_label = "Evaluated"
            else:
                status_label = "Submitted"
        progress_txt = f"{sub_count} of {total_probs} problem{'s' if total_probs != 1 else ''} submitted"

    return {
        "my_status": status_label,
        "submitted_problems_count": sub_count,
        "evaluated_problems_count": eval_count,
        "total_problems_count": total_probs,
        "progress_text": progress_txt,
        "my_submitted_at": latest_sub_at,
    }


def _build_assignment_response(
    a: Assignment,
    db: Optional[Session] = None,
    student_id: Optional[int] = None,
    include_students: bool = True,
) -> AssignmentResponse:
    prob_list = [
        AssignedProblemInfo(
            problem_id=ap.problem.id,
            title=ap.problem.title,
            difficulty=ap.problem.difficulty,
            topic=ap.problem.topic,
            marks=ap.marks,
        )
        for ap in a.problems
        if ap.problem
    ]
    from app.services.roll_numbers import get_student_roll_map, roll_number_sort_key

    stud_list = []
    if include_students and a.students:
        stu_ids_for_roll = [ast.student.id for ast in a.students if ast.student]
        roll_map = get_student_roll_map(db, stu_ids_for_roll) if db is not None else {}
        for ast in a.students:
            if not ast.student:
                continue
            computed_st = ast.status
            if db is not None:
                st_info = _compute_student_assignment_status(a, ast.student.id, db)
                computed_st = st_info["my_status"]
            stud_list.append(
                AssignedStudentInfo(
                    id=ast.id,
                    student_id=ast.student.id,
                    name=ast.student.name,
                    email=ast.student.email,
                    roll_number=roll_map.get(ast.student.id, {}).get("roll_number"),
                    status=computed_st,
                    assigned_at=ast.assigned_at,
                )
            )
        stud_list.sort(key=lambda s: (roll_number_sort_key(s.roll_number), s.name.lower()))

    my_info = (
        _compute_student_assignment_status(a, student_id, db)
        if (db is not None and student_id is not None)
        else {
            "my_status": None,
            "submitted_problems_count": 0,
            "evaluated_problems_count": 0,
            "total_problems_count": len(prob_list),
            "progress_text": f"0 of {len(prob_list)} problems submitted",
            "my_submitted_at": None,
        }
    )

    pol_dict = None
    my_pen_dict = None
    if db is not None:
        pol = _get_penalty_policy(db, "assignment", a.id)
        pol_dict = _penalty_policy_to_dict(pol, "assignment", a.id)
        if student_id is not None:
            sp = (
                db.query(StudentPenalty)
                .filter(
                    StudentPenalty.activity_type == "assignment",
                    StudentPenalty.activity_id == a.id,
                    StudentPenalty.student_id == student_id,
                    StudentPenalty.status != "cleared",
                )
                .first()
            )
            if sp:
                my_pen_dict = _serialize_student_penalty(sp, activity_title=a.title)

    return AssignmentResponse(
        id=a.id,
        title=a.title,
        description=a.description,
        created_by=a.created_by,
        creator_name=a.creator.name if a.creator else "Instructor",
        start_date=a.start_date,
        deadline=a.deadline,
        allow_copy_paste=bool(getattr(a, "allow_copy_paste", True) if getattr(a, "allow_copy_paste", None) is not None else True),
        created_at=a.created_at,
        problems=prob_list,
        students=stud_list,
        my_status=my_info["my_status"],
        submitted_problems_count=my_info["submitted_problems_count"],
        evaluated_problems_count=my_info["evaluated_problems_count"],
        total_problems_count=my_info["total_problems_count"],
        progress_text=my_info["progress_text"],
        my_submitted_at=my_info["my_submitted_at"],
        penalty_policy=pol_dict,
        my_penalty=my_pen_dict,
    )


@app.post("/assignments", response_model=AssignmentResponse, status_code=status.HTTP_201_CREATED, tags=["Assignments"])
def create_assignment(
    payload: AssignmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    payload.created_by = current_user.id

    new_assignment = Assignment(
        title=payload.title,
        description=payload.description,
        created_by=current_user.id,
        start_date=payload.start_date,
        deadline=payload.deadline,
        allow_copy_paste=bool(payload.allow_copy_paste if payload.allow_copy_paste is not None else True),
    )
    db.add(new_assignment)
    db.flush()

    seen_pids: set[int] = set()
    for pid in payload.problem_ids:
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        prob = db.query(Problem).filter(Problem.id == pid).first()
        if prob:
            ap = AssignmentProblem(assignment_id=new_assignment.id, problem_id=prob.id, marks=10.0)
            db.add(ap)

    seen_sids: set[int] = set()
    target_student_ids: List[int] = list(payload.student_ids or [])

    if payload.roll_number_selection is not None:
        from app.services.courses import require_course_teacher
        from app.services.roll_numbers import resolve_roll_number_selection

        rns = payload.roll_number_selection
        require_course_teacher(db, rns.course_id, current_user, require_edit=True)
        resolved = resolve_roll_number_selection(
            db,
            course_id=rns.course_id,
            mode=rns.mode,
            student_ids=rns.student_ids,
            roll_numbers=rns.roll_numbers if rns.roll_numbers is not None else rns.roll_numbers_text,
            range_start=rns.range_start,
            range_end=rns.range_end,
            activity_type="assignment",
        )
        if not resolved["eligible_student_ids"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No eligible students matched the selected roll number criteria in this class/division.",
            )
        target_student_ids = resolved["eligible_student_ids"]

    for sid in target_student_ids:
        if sid in seen_sids:
            continue
        seen_sids.add(sid)
        student = db.query(User).filter(User.id == sid, User.role == "student").first()
        if student:
            ast = AssignmentStudent(assignment_id=new_assignment.id, student_id=student.id, status="assigned")
            db.add(ast)

    # Link to courses for organizational context. If roll_number_selection was used, do NOT auto-assign
    # unselected students in the same course!
    if payload.course_ids and payload.roll_number_selection is None:
        _attach_activity_to_courses(
            db,
            course_ids=payload.course_ids,
            activity_type="assignment",
            activity_id=new_assignment.id,
            actor=current_user,
        )
    elif payload.roll_number_selection is not None:
        from app.models import CourseActivity
        cids_to_link = list(dict.fromkeys([payload.roll_number_selection.course_id] + list(payload.course_ids or [])))
        for cid in cids_to_link:
            exists = db.query(CourseActivity.id).filter(
                CourseActivity.course_id == cid,
                CourseActivity.activity_type == "assignment",
                CourseActivity.activity_id == new_assignment.id,
            ).first()
            if not exists:
                db.add(CourseActivity(
                    course_id=cid,
                    activity_type="assignment",
                    activity_id=new_assignment.id,
                    assigned_by=current_user.id,
                ))

    if isinstance(payload.penalty_policy, dict):
        _upsert_penalty_policy(db, "assignment", new_assignment.id, payload.penalty_policy, actor_id=current_user.id)

    db.commit()
    db.refresh(new_assignment)
    return _build_assignment_response(new_assignment, db=db)


@app.get("/assignments", response_model=List[AssignmentResponse], tags=["Assignments"])
def list_assignments(
    student_id: Optional[int] = Query(None),
    created_by: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_staff = _is_staff(current_user)
    if not is_staff:
        # Students only ever see their own assignments; any supplied student_id is ignored.
        student_id = current_user.id
        created_by = None

    query = db.query(Assignment).filter(Assignment.archived_at.is_(None))
    if created_by:
        query = query.filter(Assignment.created_by == created_by)
    if student_id:
        query = query.join(AssignmentStudent).filter(AssignmentStudent.student_id == student_id)

    assignments = query.order_by(desc(Assignment.created_at)).all()
    responses = [
        _build_assignment_response(a, db=db, student_id=student_id, include_students=is_staff)
        for a in assignments
    ]

    if search and search.strip():
        q = search.strip().lower().lstrip("#")
        filtered = []
        for r in responses:
            haystack = " ".join(
                [
                    str(r.id),
                    r.title or "",
                    r.description or "",
                    r.creator_name or "",
                    " ".join(p.title or "" for p in r.problems),
                    " ".join(p.topic or "" for p in r.problems),
                    " ".join(s.name or "" for s in r.students),
                    " ".join(s.email or "" for s in r.students),
                    " ".join(s.roll_number or "" for s in r.students),
                ]
            ).lower()
            if q in haystack:
                filtered.append(r)
        return filtered

    return responses


@app.get("/assignments/{assignment_id}", response_model=AssignmentResponse, tags=["Assignments"])
def get_assignment(
    assignment_id: int,
    student_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    a = db.query(Assignment).filter(Assignment.id == assignment_id).first()
    if not a or (not _is_staff(current_user) and a.archived_at is not None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    if _is_staff(current_user):
        return _build_assignment_response(a, db=db, student_id=student_id)
    # Student: must be assigned; progress is always their own (student_id param ignored).
    if not any(st.student_id == current_user.id for st in a.students):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")
    return _build_assignment_response(a, db=db, student_id=current_user.id, include_students=False)


# =========================================================
# ACADEMIC PRACTICALS ENDPOINTS (Curriculum Practical Tracking)
# =========================================================

def _refresh_practical_student_status_from_submissions(
    p: AcademicPractical,
    ps: AcademicPracticalStudent,
    db: Session,
) -> None:
    """
    Ensure student practical status stays synchronized if they submitted a coding solution
    for the linked problem.
    """
    if not p.problem_id:
        return

    sub = None
    if ps.submission_id:
        sub = db.query(Submission).filter(Submission.id == ps.submission_id).first()
    if not sub:
        sub = (
            db.query(Submission)
            .filter(
                Submission.user_id == ps.student_id,
                Submission.problem_id == p.problem_id,
                (Submission.practical_id == p.id) | (Submission.submission_type == "practical"),
            )
            .order_by(desc(Submission.submitted_at), desc(Submission.id))
            .first()
        )
    if not sub:
        return

    changed = False
    if ps.submission_id != sub.id:
        ps.submission_id = sub.id
        changed = True
    if not ps.submitted_at and sub.submitted_at:
        ps.submitted_at = sub.submitted_at
        changed = True

    is_late = bool(p.deadline and ps.submitted_at and ps.submitted_at > p.deadline)
    if sub.status in TERMINAL_STATUSES:
        sub_max = get_submission_max_score(sub, db, problem=p.problem)
        scaled_marks = round((float(sub.score or 0.0) / max(sub_max, 1.0)) * float(p.max_marks or 10.0), 2)
        if ps.marks_obtained is None or scaled_marks > float(ps.marks_obtained or 0.0):
            ps.marks_obtained = scaled_marks
            changed = True
        if not ps.evaluated_at:
            ps.evaluated_at = sub.evaluated_at or datetime.utcnow()
            changed = True
        target_st = "Late Submission" if is_late else "Evaluated"
        if ps.status in ("Not Started", "In Progress", "Submitted"):
            ps.status = target_st
            changed = True
    else:
        target_st = "Late Submission" if is_late else "Submitted"
        if ps.status in ("Not Started", "In Progress"):
            ps.status = target_st
            changed = True

    if changed:
        db.flush()


def _build_practical_response(
    p: AcademicPractical,
    db: Session,
    *,
    student_id: Optional[int] = None,
    include_student_list: bool = True,
) -> AcademicPracticalResponse:
    stud_infos: List[AcademicPracticalStudentInfo] = []
    submitted_cnt = 0
    evaluated_cnt = 0
    late_cnt = 0
    pending_cnt = 0

    from app.services.roll_numbers import get_student_roll_map, roll_number_sort_key

    roll_map = (
        get_student_roll_map(db, [ps.student_id for ps in p.students if ps.student])
        if include_student_list and p.students
        else {}
    )

    for ps in p.students:
        if not ps.student:
            continue
        _refresh_practical_student_status_from_submissions(p, ps, db)
        st = ps.status or "Not Started"
        if st in ("Submitted", "Evaluated", "Late Submission"):
            submitted_cnt += 1
        else:
            pending_cnt += 1
        if st == "Evaluated":
            evaluated_cnt += 1
        if st == "Late Submission":
            late_cnt += 1

        if include_student_list:
            stud_infos.append(
                AcademicPracticalStudentInfo(
                    id=ps.id,
                    practical_id=ps.practical_id,
                    student_id=ps.student_id,
                    student_name=ps.student.name,
                    student_email=ps.student.email,
                    roll_number=roll_map.get(ps.student_id, {}).get("roll_number"),
                    assigned_at=ps.assigned_at,
                    submitted_at=ps.submitted_at,
                    evaluated_at=ps.evaluated_at,
                    status=st,
                    submission_id=ps.submission_id,
                    submission_notes=ps.submission_notes,
                    attachment_filename=ps.attachment_filename,
                    attachment_content_b64=None,
                    marks_obtained=ps.marks_obtained,
                    teacher_feedback=ps.teacher_feedback,
                )
            )

    stud_infos.sort(key=lambda x: (roll_number_sort_key(x.roll_number), x.student_name.lower()))

    my_status = None
    my_submitted_at = None
    my_marks = None
    my_feedback = None
    my_sub_id = None
    my_notes = None
    my_fname = None

    if student_id is not None:
        mine = next((ps for ps in p.students if ps.student_id == student_id), None)
        if mine:
            my_status = mine.status or "Not Started"
            my_submitted_at = mine.submitted_at
            my_marks = mine.marks_obtained
            my_feedback = mine.teacher_feedback
            my_sub_id = mine.submission_id
            my_notes = mine.submission_notes
            my_fname = mine.attachment_filename
        else:
            my_status = "Not Started"

    pol_dict = _penalty_policy_to_dict(_get_penalty_policy(db, "practical", p.id), "practical", p.id)
    my_pen_dict = None
    if student_id is not None:
        sp = (
            db.query(StudentPenalty)
            .filter(
                StudentPenalty.activity_type == "practical",
                StudentPenalty.activity_id == p.id,
                StudentPenalty.student_id == student_id,
                StudentPenalty.status != "cleared",
            )
            .first()
        )
        if sp:
            my_pen_dict = _serialize_student_penalty(sp, activity_title=f"Practical #{p.practical_number}: {p.title}")

    return AcademicPracticalResponse(
        id=p.id,
        practical_number=p.practical_number,
        title=p.title,
        subject_name=p.subject_name,
        subject_code=p.subject_code,
        semester=p.semester,
        description=p.description,
        objectives=p.objectives,
        problem_id=p.problem_id,
        problem_title=p.problem.title if p.problem else None,
        problem_difficulty=p.problem.difficulty if p.problem else None,
        problem_topic=p.problem.topic if p.problem else None,
        start_date=p.start_date,
        deadline=p.deadline,
        max_marks=float(p.max_marks or 10.0),
        created_by=p.created_by,
        creator_name=p.creator.name if p.creator else "Faculty",
        created_at=p.created_at,
        updated_at=p.updated_at,
        assigned_count=len(p.students),
        submitted_count=submitted_cnt,
        evaluated_count=evaluated_cnt,
        pending_count=pending_cnt,
        late_count=late_cnt,
        students=stud_infos if include_student_list else [],
        my_status=my_status,
        my_submitted_at=my_submitted_at,
        my_marks_obtained=my_marks,
        my_teacher_feedback=my_feedback,
        my_submission_id=my_sub_id,
        my_submission_notes=my_notes,
        my_attachment_filename=my_fname,
        penalty_policy=pol_dict,
        my_penalty=my_pen_dict,
    )


@app.post("/practicals", response_model=AcademicPracticalResponse, status_code=status.HTTP_201_CREATED, tags=["Academic Practicals"])
def create_academic_practical(
    payload: AcademicPracticalCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    if payload.problem_id is not None:
        prob = db.query(Problem).filter(Problem.id == payload.problem_id).first()
        if not prob:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated coding problem not found.")

    prac = AcademicPractical(
        practical_number=payload.practical_number,
        title=payload.title.strip(),
        subject_name=payload.subject_name.strip(),
        subject_code=payload.subject_code.strip() if payload.subject_code else None,
        semester=payload.semester.strip() if payload.semester else None,
        description=payload.description.strip() if payload.description else None,
        objectives=payload.objectives.strip() if payload.objectives else None,
        problem_id=payload.problem_id,
        start_date=payload.start_date,
        deadline=payload.deadline,
        max_marks=float(payload.max_marks or 10.0),
        created_by=current_user.id,
    )
    db.add(prac)
    db.flush()

    seen_sids: set[int] = set()
    target_student_ids: List[int] = list(payload.student_ids or [])

    if payload.roll_number_selection is not None:
        from app.services.courses import require_course_teacher
        from app.services.roll_numbers import resolve_roll_number_selection

        rns = payload.roll_number_selection
        require_course_teacher(db, rns.course_id, current_user, require_edit=True)
        resolved = resolve_roll_number_selection(
            db,
            course_id=rns.course_id,
            mode=rns.mode,
            student_ids=rns.student_ids,
            roll_numbers=rns.roll_numbers if rns.roll_numbers is not None else rns.roll_numbers_text,
            range_start=rns.range_start,
            range_end=rns.range_end,
            activity_type="practical",
        )
        if not resolved["eligible_student_ids"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No eligible students matched the selected roll number criteria in this class/division.",
            )
        target_student_ids = resolved["eligible_student_ids"]

    for sid in target_student_ids:
        if sid in seen_sids:
            continue
        seen_sids.add(sid)
        stu = db.query(User).filter(User.id == sid, User.role == "student").first()
        if stu:
            db.add(
                AcademicPracticalStudent(
                    practical_id=prac.id,
                    student_id=stu.id,
                    status="Not Started",
                )
            )

    if payload.course_ids and payload.roll_number_selection is None:
        _attach_activity_to_courses(
            db,
            course_ids=payload.course_ids,
            activity_type="practical",
            activity_id=prac.id,
            actor=current_user,
        )
    elif payload.roll_number_selection is not None:
        from app.models import CourseActivity
        cids_to_link = list(dict.fromkeys([payload.roll_number_selection.course_id] + list(payload.course_ids or [])))
        for cid in cids_to_link:
            exists = db.query(CourseActivity.id).filter(
                CourseActivity.course_id == cid,
                CourseActivity.activity_type == "practical",
                CourseActivity.activity_id == prac.id,
            ).first()
            if not exists:
                db.add(CourseActivity(
                    course_id=cid,
                    activity_type="practical",
                    activity_id=prac.id,
                    assigned_by=current_user.id,
                ))

    if isinstance(payload.penalty_policy, dict):
        _upsert_penalty_policy(db, "practical", prac.id, payload.penalty_policy, actor_id=current_user.id)

    db.commit()
    db.refresh(prac)
    return _build_practical_response(prac, db, include_student_list=True)


@app.post("/practicals/assign", response_model=List[AcademicPracticalResponse], tags=["Academic Practicals"])
def bulk_assign_practicals(
    payload: AcademicPracticalBulkAssign,
    db: Session = Depends(get_db),
    _teacher: User = Depends(require_teacher),
):
    """
    Assign one or more existing academic practicals to selected students (or all enrolled students),
    optionally updating deadline and instructions, while preventing duplicate student assignments.
    """
    updated_practicals: List[AcademicPractical] = []
    target_student_ids: List[int] = list(payload.student_ids or [])
    if payload.roll_number_selection is not None:
        from app.services.courses import require_course_teacher
        from app.services.roll_numbers import resolve_roll_number_selection

        rns = payload.roll_number_selection
        require_course_teacher(db, rns.course_id, _teacher, require_edit=True)
        resolved = resolve_roll_number_selection(
            db,
            course_id=rns.course_id,
            mode=rns.mode,
            student_ids=rns.student_ids,
            roll_numbers=rns.roll_numbers if rns.roll_numbers is not None else rns.roll_numbers_text,
            range_start=rns.range_start,
            range_end=rns.range_end,
            activity_type="practical",
        )
        target_student_ids = resolved["eligible_student_ids"]

    if not target_student_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid student IDs or roll numbers matched.")

    valid_students = (
        db.query(User)
        .filter(User.id.in_(target_student_ids), User.role == "student")
        .all()
    )
    if not valid_students:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid student IDs supplied.")

    for pid in payload.practical_ids:
        prac = db.query(AcademicPractical).filter(AcademicPractical.id == pid).first()
        if not prac:
            continue
        if payload.deadline is not None:
            prac.deadline = payload.deadline
        if payload.objectives is not None and payload.objectives.strip():
            prac.objectives = payload.objectives.strip()

        existing_sids = {ps.student_id for ps in prac.students}
        for stu in valid_students:
            if stu.id not in existing_sids:
                db.add(
                    AcademicPracticalStudent(
                        practical_id=prac.id,
                        student_id=stu.id,
                        status="Not Started",
                    )
                )
                existing_sids.add(stu.id)
        updated_practicals.append(prac)

    db.commit()
    for p in updated_practicals:
        db.refresh(p)
    return [_build_practical_response(p, db, include_student_list=True) for p in updated_practicals]


@app.get("/practicals", response_model=List[AcademicPracticalResponse], tags=["Academic Practicals"])
def list_academic_practicals(
    student_id: Optional[int] = Query(None),
    subject_name: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_teacher = current_user.role in ("teacher", "admin")
    query = db.query(AcademicPractical).filter(AcademicPractical.archived_at.is_(None))

    if not is_teacher:
        target_sid = current_user.id
        query = query.join(AcademicPracticalStudent).filter(AcademicPracticalStudent.student_id == target_sid)
    elif student_id is not None:
        target_sid = student_id
        query = query.join(AcademicPracticalStudent).filter(AcademicPracticalStudent.student_id == target_sid)
    else:
        target_sid = None

    if subject_name and subject_name.strip():
        query = query.filter(AcademicPractical.subject_name.ilike(f"%{subject_name.strip()}%"))

    practicals = query.order_by(AcademicPractical.practical_number.asc(), desc(AcademicPractical.created_at)).all()
    responses = [
        _build_practical_response(
            p,
            db,
            student_id=target_sid,
            include_student_list=is_teacher,
        )
        for p in practicals
    ]
    db.commit()

    if search and search.strip():
        q = search.strip().lower().lstrip("#")
        filtered = []
        for r in responses:
            haystack = " ".join(
                [
                    str(r.id),
                    f"practical {r.practical_number}",
                    str(r.practical_number),
                    r.title or "",
                    r.subject_name or "",
                    r.subject_code or "",
                    r.semester or "",
                    r.description or "",
                    r.objectives or "",
                    r.problem_title or "",
                    " ".join(s.student_name or "" for s in r.students),
                ]
            ).lower()
            if q in haystack:
                filtered.append(r)
        return filtered

    return responses


def _student_assigned_to_practical(db: Session, practical_id: int, student_id: int) -> bool:
    return (
        db.query(AcademicPracticalStudent.id)
        .filter(
            AcademicPracticalStudent.practical_id == practical_id,
            AcademicPracticalStudent.student_id == student_id,
        )
        .first()
        is not None
    )


@app.get("/practicals/{practical_id}", response_model=AcademicPracticalResponse, tags=["Academic Practicals"])
def get_academic_practical(
    practical_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    prac = db.query(AcademicPractical).filter(AcademicPractical.id == practical_id).first()
    if not prac or (not (current_user.role in ("teacher", "admin")) and prac.archived_at is not None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")
    is_teacher = current_user.role in ("teacher", "admin")
    if not is_teacher and not _student_assigned_to_practical(db, practical_id, current_user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")
    res = _build_practical_response(
        prac,
        db,
        student_id=None if is_teacher else current_user.id,
        include_student_list=is_teacher,
    )
    db.commit()
    return res


@app.post("/practicals/{practical_id}/start", response_model=AcademicPracticalResponse, tags=["Academic Practicals"])
def start_academic_practical(
    practical_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    prac = db.query(AcademicPractical).filter(AcademicPractical.id == practical_id).first()
    if not prac or (not (current_user.role in ("teacher", "admin")) and prac.archived_at is not None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")

    rec = (
        db.query(AcademicPracticalStudent)
        .filter(
            AcademicPracticalStudent.practical_id == practical_id,
            AcademicPracticalStudent.student_id == current_user.id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This practical is not assigned to you.")
    if rec.status == "Not Started":
        rec.status = "In Progress"

    db.commit()
    db.refresh(prac)
    return _build_practical_response(prac, db, student_id=current_user.id, include_student_list=False)


@app.post("/practicals/{practical_id}/submit", response_model=AcademicPracticalResponse, tags=["Academic Practicals"])
def submit_academic_practical(
    practical_id: int,
    payload: AcademicPracticalStudentSubmit,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Submit an academic practical (manual completion report / file attachment or linked coding submission).
    """
    prac = db.query(AcademicPractical).filter(AcademicPractical.id == practical_id).first()
    if not prac or (not (current_user.role in ("teacher", "admin")) and prac.archived_at is not None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")

    rec = (
        db.query(AcademicPracticalStudent)
        .filter(
            AcademicPracticalStudent.practical_id == practical_id,
            AcademicPracticalStudent.student_id == current_user.id,
        )
        .first()
    )
    now = datetime.utcnow()
    is_late = bool(prac.deadline and now > prac.deadline)

    if not rec:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This practical is not assigned to you.")

    if not _is_staff(current_user):
        allowed, reason = _check_late_submission_allowed(db, "practical", prac.id, prac.deadline, now=now)
        if not allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)

    if payload.submission_notes is not None:
        rec.submission_notes = payload.submission_notes.strip()
    if payload.attachment_filename:
        rec.attachment_filename = _sanitize_dataset_filename(payload.attachment_filename)
    if payload.attachment_content_b64:
        rec.attachment_content_b64 = payload.attachment_content_b64
    if payload.submission_id is not None:
        sub = (
            db.query(Submission)
            .filter(Submission.id == payload.submission_id, Submission.user_id == current_user.id)
            .first()
        )
        if sub:
            rec.submission_id = sub.id
            sub.practical_id = prac.id
            if sub.status in TERMINAL_STATUSES:
                sub_max = get_submission_max_score(sub, db, problem=prac.problem)
                rec.marks_obtained = round((float(sub.score or 0.0) / max(sub_max, 1.0)) * float(prac.max_marks or 10.0), 2)
                rec.evaluated_at = sub.evaluated_at or now

    rec.submitted_at = now
    if is_late:
        rec.status = "Late Submission"
    elif rec.evaluated_at is not None:
        rec.status = "Evaluated"
    else:
        rec.status = "Submitted"

    _sync_activity_penalties(db, "practical", prac.id, student_id=current_user.id, now=now)
    db.commit()
    db.refresh(prac)
    return _build_practical_response(prac, db, student_id=current_user.id, include_student_list=False)


@app.post(
    "/practicals/{practical_id}/students/{student_id}/evaluate",
    response_model=AcademicPracticalResponse,
    tags=["Academic Practicals"],
)
def evaluate_student_practical(
    practical_id: int,
    student_id: int,
    payload: AcademicPracticalEvaluateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    prac = db.query(AcademicPractical).filter(AcademicPractical.id == practical_id).first()
    if not prac or (not (current_user.role in ("teacher", "admin")) and prac.archived_at is not None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Academic practical not found.")

    rec = (
        db.query(AcademicPracticalStudent)
        .filter(
            AcademicPracticalStudent.practical_id == practical_id,
            AcademicPracticalStudent.student_id == student_id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student assignment record not found for this practical.")

    rec.status = payload.status
    if payload.marks_obtained is not None:
        rec.marks_obtained = min(float(payload.marks_obtained), float(prac.max_marks or 100.0))
    if payload.teacher_feedback is not None:
        rec.teacher_feedback = payload.teacher_feedback.strip()
    if payload.status == "Evaluated":
        rec.evaluated_at = datetime.utcnow()

    _sync_activity_penalties(db, "practical", prac.id, student_id=student_id)
    db.commit()
    db.refresh(prac)
    audit(
        "practical_evaluated",
        ip=client_ip(request),
        actor_id=current_user.id,
        actor_role=current_user.role,
        target_id=student_id,
        practical_id=practical_id,
        status=rec.status,
        marks=rec.marks_obtained,
    )
    return _build_practical_response(prac, db, include_student_list=True)


# =========================================================
# CODING TEST ENDPOINTS
# =========================================================

def _build_coding_test_response(
    t: CodingTest,
    student_id: Optional[int] = None,
    hide_problems_before_start: bool = False,
    db: Optional[Session] = None,
) -> CodingTestResponse:
    # Students must not see question titles/topics before the test's start time.
    reveal_problems = not (hide_problems_before_start and not _coding_test_has_started(t))
    prob_list = [
        AssignedProblemInfo(
            problem_id=ctp.problem.id,
            title=ctp.problem.title,
            difficulty=ctp.problem.difficulty,
            topic=ctp.problem.topic,
            marks=ctp.marks,
        )
        for ctp in t.problems
        if ctp.problem and reveal_problems
    ]
    enrolled = len(t.students)
    completed = sum(1 for s in t.students if s.status in ("submitted", "completed"))
    my_status = None
    my_score = None
    xp_awarded = False
    xp_awarded_amount = 0
    xp_awarded_at = None

    if student_id is not None:
        mine = next((s for s in t.students if s.student_id == student_id), None)
        my_status = mine.status if mine else "not_started"
        my_score = round(float(mine.score or 0.0), 2) if mine else 0.0
        if mine:
            xp_awarded = bool(getattr(mine, "xp_awarded", False))
            xp_awarded_amount = int(getattr(mine, "xp_awarded_amount", 0) or 0)
            xp_awarded_at = getattr(mine, "xp_awarded_at", None)

    pol_dict = None
    my_pen_dict = None
    if db is not None:
        pol_dict = _penalty_policy_to_dict(_get_penalty_policy(db, "coding_test", t.id), "coding_test", t.id)
        if student_id is not None:
            sp = (
                db.query(StudentPenalty)
                .filter(
                    StudentPenalty.activity_type == "coding_test",
                    StudentPenalty.activity_id == t.id,
                    StudentPenalty.student_id == student_id,
                    StudentPenalty.status != "cleared",
                )
                .first()
            )
            if sp:
                my_pen_dict = _serialize_student_penalty(sp, activity_title=t.title)

    return CodingTestResponse(
        id=t.id,
        title=t.title,
        description=t.description,
        created_by=t.created_by,
        creator_name=t.creator.name if t.creator else "Faculty",
        duration=t.duration or 60,
        start_time=t.start_time,
        end_time=t.end_time,
        allow_copy_paste=bool(getattr(t, "allow_copy_paste", False) if getattr(t, "allow_copy_paste", None) is not None else False),
        is_restricted_assignment=bool(getattr(t, "is_restricted_assignment", False)),
        created_at=t.created_at,
        problems=prob_list,
        enrolled_count=enrolled,
        completed_count=completed,
        my_status=my_status,
        my_score=my_score,
        xp_reward=10,
        xp_awarded=xp_awarded,
        xp_awarded_amount=xp_awarded_amount,
        xp_awarded_at=xp_awarded_at,
        penalty_policy=pol_dict,
        my_penalty=my_pen_dict,
    )


@app.post("/coding-tests", response_model=CodingTestResponse, status_code=status.HTTP_201_CREATED, tags=["Coding Tests"])
def create_coding_test(
    payload: CodingTestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    payload.created_by = current_user.id

    new_test = CodingTest(
        title=payload.title,
        description=payload.description,
        created_by=current_user.id,
        duration=payload.duration,
        start_time=payload.start_time,
        end_time=payload.end_time,
        allow_copy_paste=bool(payload.allow_copy_paste if payload.allow_copy_paste is not None else False),
    )
    db.add(new_test)
    db.flush()

    for pid in payload.problem_ids:
        prob = db.query(Problem).filter(Problem.id == pid).first()
        if prob:
            ctp = CodingTestProblem(coding_test_id=new_test.id, problem_id=prob.id, marks=10.0)
            db.add(ctp)

    if payload.custom_problems:
        for cp in payload.custom_problems:
            if not cp.title or not cp.description:
                continue
            new_custom_prob = Problem(
                title=cp.title.strip(),
                description=cp.description.strip(),
                difficulty=cp.difficulty or "Medium",
                topic=cp.topic.strip() if cp.topic else "Assessment",
                constraints=cp.constraints.strip() if cp.constraints else None,
                examples=cp.examples.strip() if cp.examples else None,
                created_by=current_user.id,
            )
            db.add(new_custom_prob)
            db.flush()

            if cp.sample_input or cp.sample_output:
                new_tc = TestCase(
                    problem_id=new_custom_prob.id,
                    input=cp.sample_input.strip() if cp.sample_input else "",
                    expected_output=cp.sample_output.strip() if cp.sample_output else "",
                    is_hidden=False,
                )
                db.add(new_tc)

            if cp.hidden_input or cp.hidden_output:
                hidden_tc = TestCase(
                    problem_id=new_custom_prob.id,
                    input=cp.hidden_input.strip() if cp.hidden_input else "",
                    expected_output=cp.hidden_output.strip() if cp.hidden_output else "",
                    is_hidden=True,
                )
                db.add(hidden_tc)

            if cp.additional_test_cases:
                for atc in cp.additional_test_cases:
                    db.add(
                        TestCase(
                            problem_id=new_custom_prob.id,
                            input=atc.input,
                            expected_output=atc.expected_output,
                            is_hidden=bool(atc.is_hidden),
                        )
                    )

            ctp = CodingTestProblem(coding_test_id=new_test.id, problem_id=new_custom_prob.id, marks=10.0)
            db.add(ctp)

    explicit_sids: List[int] = list(dict.fromkeys(payload.student_ids or []))
    if payload.roll_number_selection is not None:
        from app.services.courses import require_course_teacher
        from app.services.roll_numbers import resolve_roll_number_selection

        rns = payload.roll_number_selection
        require_course_teacher(db, rns.course_id, current_user, require_edit=True)
        resolved = resolve_roll_number_selection(
            db,
            course_id=rns.course_id,
            mode=rns.mode,
            student_ids=rns.student_ids,
            roll_numbers=rns.roll_numbers if rns.roll_numbers is not None else rns.roll_numbers_text,
            range_start=rns.range_start,
            range_end=rns.range_end,
            activity_type="coding_test",
        )
        if not resolved["eligible_student_ids"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No eligible students matched the selected roll number criteria in this class/division.",
            )
        explicit_sids = resolved["eligible_student_ids"]

    if explicit_sids:
        new_test.is_restricted_assignment = True
        now_assign = datetime.utcnow()
        valid_stu_ids = [
            uid
            for (uid,) in db.query(User.id)
            .filter(User.id.in_(explicit_sids), User.role == "student")
            .all()
        ]
        for sid in dict.fromkeys(valid_stu_ids):
            db.add(
                CodingTestStudent(
                    coding_test_id=new_test.id,
                    student_id=sid,
                    assigned_at=now_assign,
                    status="not_started",
                    score=0.0,
                    xp_awarded=False,
                    xp_awarded_amount=0,
                )
            )

    if payload.course_ids or payload.roll_number_selection is not None:
        cids_to_link = list(
            dict.fromkeys(
                list(payload.course_ids or [])
                + ([payload.roll_number_selection.course_id] if payload.roll_number_selection is not None else [])
            )
        )
        _attach_activity_to_courses(
            db,
            course_ids=cids_to_link,
            activity_type="coding_test",
            activity_id=new_test.id,
            actor=current_user,
        )

    if isinstance(payload.penalty_policy, dict):
        _upsert_penalty_policy(db, "coding_test", new_test.id, payload.penalty_policy, actor_id=current_user.id)

    db.commit()
    db.refresh(new_test)
    return _build_coding_test_response(new_test, db=db)


@app.post("/coding-tests/{test_id}/assign", response_model=CodingTestResponse, tags=["Coding Tests"])
def assign_coding_test_students(
    test_id: int,
    payload: CodingTestAssignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_teacher),
):
    """Assign an existing coding test to students via individual IDs or roll-number selection."""
    test = db.query(CodingTest).filter(CodingTest.id == test_id, CodingTest.archived_at.is_(None)).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")

    target_sids: List[int] = list(payload.student_ids or [])
    if payload.roll_number_selection is not None:
        from app.services.courses import require_course_teacher
        from app.services.roll_numbers import resolve_roll_number_selection

        rns = payload.roll_number_selection
        require_course_teacher(db, rns.course_id, current_user, require_edit=True)
        resolved = resolve_roll_number_selection(
            db,
            course_id=rns.course_id,
            mode=rns.mode,
            student_ids=rns.student_ids,
            roll_numbers=rns.roll_numbers if rns.roll_numbers is not None else rns.roll_numbers_text,
            range_start=rns.range_start,
            range_end=rns.range_end,
            activity_type="coding_test",
            activity_id=test.id,
        )
        target_sids = resolved["eligible_student_ids"]

    if not target_sids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No new eligible students matched the selection (duplicates are skipped).",
        )

    existing_sids = {
        sid
        for (sid,) in db.query(CodingTestStudent.student_id)
        .filter(CodingTestStudent.coding_test_id == test.id)
        .all()
    }
    valid_sids = {
        uid for (uid,) in db.query(User.id).filter(User.id.in_(target_sids), User.role == "student").all()
    }
    test.is_restricted_assignment = True
    now_assign = datetime.utcnow()
    for sid in dict.fromkeys(target_sids):
        if sid in valid_sids and sid not in existing_sids:
            db.add(
                CodingTestStudent(
                    coding_test_id=test.id,
                    student_id=sid,
                    assigned_at=now_assign,
                    status="not_started",
                    score=0.0,
                    xp_awarded=False,
                    xp_awarded_amount=0,
                )
            )
            existing_sids.add(sid)

    if payload.roll_number_selection is not None:
        from app.models import CourseActivity
        exists = db.query(CourseActivity.id).filter(
            CourseActivity.course_id == payload.roll_number_selection.course_id,
            CourseActivity.activity_type == "coding_test",
            CourseActivity.activity_id == test.id,
        ).first()
        if not exists:
            db.add(CourseActivity(
                course_id=payload.roll_number_selection.course_id,
                activity_type="coding_test",
                activity_id=test.id,
                assigned_by=current_user.id,
            ))

    db.commit()
    db.refresh(test)
    return _build_coding_test_response(test, db=db)


@app.get("/coding-tests", response_model=List[CodingTestResponse], tags=["Coding Tests"])
def list_coding_tests(
    student_id: Optional[int] = Query(None, description="Include this student's status as my_status"),
    search: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_staff = _is_staff(current_user)
    if not is_staff:
        student_id = current_user.id  # students only see their own progress
    tests = db.query(CodingTest).filter(CodingTest.archived_at.is_(None)).order_by(desc(CodingTest.created_at)).all()
    if not is_staff:
        tests = [t for t in tests if _is_coding_test_visible_to_student(db, t.id, current_user.id)]
    responses = [
        _build_coding_test_response(t, student_id, hide_problems_before_start=not is_staff, db=db) for t in tests
    ]

    if search and search.strip():
        q = search.strip().lower().lstrip("#")
        filtered = []
        for r in responses:
            haystack = " ".join(
                [
                    str(r.id),
                    r.title or "",
                    r.description or "",
                    r.creator_name or "",
                    " ".join(p.title or "" for p in r.problems),
                    " ".join(p.topic or "" for p in r.problems),
                ]
            ).lower()
            if q in haystack:
                filtered.append(r)
        return filtered

    return responses


@app.get("/coding-tests/{test_id}", response_model=CodingTestResponse, tags=["Coding Tests"])
def get_coding_test(
    test_id: int,
    student_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    t = db.query(CodingTest).filter(CodingTest.id == test_id).first()
    if not t or (not _is_staff(current_user) and t.archived_at is not None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")
    if _is_staff(current_user):
        return _build_coding_test_response(t, student_id=student_id, db=db)
    if not _is_coding_test_visible_to_student(db, t.id, current_user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")
    return _build_coding_test_response(t, student_id=current_user.id, hide_problems_before_start=True, db=db)


@app.post("/coding-tests/{test_id}/complete", tags=["Coding Tests"])
def complete_coding_test(
    test_id: int,
    student_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Finalize a coding test session for the authenticated student.
    Awards the +10 XP test completion reward exactly once per student per test
    when completion criteria are met, preventing duplicate awards on retries/refreshes.
    """
    if student_id is not None and student_id != current_user.id:
        if current_user.role not in ("teacher", "admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You cannot complete a coding test on behalf of another student.",
            )
        target_student_id = student_id
    else:
        target_student_id = current_user.id

    test = db.query(CodingTest).filter(CodingTest.id == test_id).first()
    if not test:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coding test not found.")

    evaluated_score = recompute_coding_test_student_score(test_id, target_student_id, db)

    pending_count = (
        db.query(Submission)
        .filter(
            Submission.coding_test_id == test_id,
            Submission.user_id == target_student_id,
            Submission.submission_type == "coding_test",
            ~Submission.status.in_(TERMINAL_STATUSES),
        )
        .count()
    )

    record = (
        db.query(CodingTestStudent)
        .filter(
            CodingTestStudent.coding_test_id == test_id,
            CodingTestStudent.student_id == target_student_id,
        )
        .first()
    )
    now = datetime.utcnow()
    already_awarded = bool(record and getattr(record, "xp_awarded", False))

    if record:
        record.status = "completed"
        if not record.submitted_at:
            record.submitted_at = now
        record.score = evaluated_score
    else:
        record = CodingTestStudent(
            coding_test_id=test_id,
            student_id=target_student_id,
            started_at=now,
            submitted_at=now,
            status="completed",
            score=evaluated_score,
            xp_awarded=False,
            xp_awarded_amount=0,
        )
        db.add(record)

    # Award +10 XP exactly once, only when the student actually submitted something for this test
    # (prevents farming XP by calling /complete on tests that were never attempted) and nothing is pending.
    has_submission = (
        db.query(Submission)
        .filter(
            Submission.coding_test_id == test_id,
            Submission.user_id == target_student_id,
            Submission.submission_type == "coding_test",
        )
        .first()
        is not None
    )
    if not already_awarded and pending_count == 0 and has_submission:
        record.xp_awarded = True
        record.xp_awarded_amount = 10
        record.xp_awarded_at = now

    max_test_score = round(sum(float(ctp.marks or 10.0) for ctp in test.problems), 2)
    _sync_activity_penalties(db, "coding_test", test_id, student_id=target_student_id, now=now)
    db.commit()
    db.refresh(record)
    student_stats = _compute_student_xp_and_stats(target_student_id, db)
    return {
        "message": (
            f"Test submitted! Evaluated score so far: {evaluated_score}/{max_test_score} pts "
            f"({pending_count} submission(s) still being graded)."
            if pending_count > 0
            else f"Test completed! +10 XP Awarded • Final evaluated score: {evaluated_score}/{max_test_score} pts."
        ),
        "test_id": test_id,
        "student_id": target_student_id,
        "status": record.status,
        "score": evaluated_score,
        "max_score": max_test_score,
        "xp_awarded": bool(record.xp_awarded),
        "xp_awarded_amount": int(record.xp_awarded_amount or 0),
        "xp_awarded_at": record.xp_awarded_at,
        "test_xp": int(record.xp_awarded_amount or round(evaluated_score)),
        "xp": student_stats["xp"],
        "pending_submissions": pending_count,
    }


