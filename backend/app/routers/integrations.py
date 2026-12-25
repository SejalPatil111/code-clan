"""Admin Integration Health & Validation Router (Phase 7: SMTP & Gemini).

Strictly Administrator-only (`require_admin`).
Never exposes SMTP_PASSWORD, GEMINI_API_KEY, or any other secret in responses or logs.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import require_admin
from app.database import get_db
from app.mailer import get_smtp_health, test_smtp_connection
from app.models import User
from app.rate_limit import client_ip
from app.services.gemini_mentor import get_gemini_health, test_gemini_connection

router = APIRouter(prefix="/admin/integrations", tags=["Admin Integrations"])


class SmtpTestRequest(BaseModel):
    send_test_email: bool = False
    recipient_email: Optional[str] = Field(None, max_length=150)


@router.get("/health")
def get_integrations_health(
    _admin: User = Depends(require_admin),
):
    """Return secret-free configuration status for SMTP email delivery and Gemini AI Mentor."""
    return {
        "smtp": get_smtp_health(),
        "gemini": get_gemini_health(),
    }


@router.post("/smtp/test")
def validate_smtp_config(
    payload: SmtpTestRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Test SMTP connectivity/auth and optionally send a verification email."""
    target = None
    if payload.send_test_email:
        target = (payload.recipient_email or admin.email or "").strip().lower()
    result = test_smtp_connection(send_test_to=target)
    audit(
        "admin_smtp_test",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        outcome="success" if result.get("ok") else "failed",
        db=db,
        status=result.get("status"),
        test_email_sent=bool(result.get("test_email_sent")),
    )
    db.commit()
    return result


@router.post("/gemini/test")
def validate_gemini_config(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Validate configured GEMINI_API_KEY and GEMINI_MODEL without exposing secrets."""
    result = test_gemini_connection()
    audit(
        "admin_gemini_test",
        ip=client_ip(request),
        actor_id=admin.id,
        actor_role=admin.role,
        outcome="success" if result.get("ok") else "failed",
        db=db,
        status=result.get("status"),
        model=result.get("model"),
    )
    db.commit()
    return result
