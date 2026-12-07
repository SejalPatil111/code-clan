"""Phase 6: AI Mentor API router with strict per-user privacy and usage limits.

Privacy guarantee: every conversation belongs to `current_user.id`. Teachers and admins NEVER
automatically gain access to another user's private AI Mentor conversations.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import os
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import get_current_user
from app.database import get_db
from app.models import MentorConversation, MentorMessage, User
from app.rate_limit import SlidingWindow, client_ip, too_many
from app.services.gemini_mentor import (
    MentorNotConfiguredError,
    MentorQuotaError,
    MentorTimeoutError,
    MentorUnavailableError,
    generate_mentor_reply,
    get_gemini_model,
    get_max_prompt_chars,
    is_gemini_configured,
)

router = APIRouter(prefix="/ai-mentor", tags=["AI Mentor"])

MENTOR_RATE_LIMIT_PER_MIN = int(os.getenv("MENTOR_RATE_LIMIT_PER_MIN", "10"))
MENTOR_DAILY_LIMIT_PER_USER = int(os.getenv("MENTOR_DAILY_LIMIT_PER_USER", "60"))
mentor_user_window = SlidingWindow(MENTOR_RATE_LIMIT_PER_MIN, 60, name="mentor_user")


class ConversationCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)


class MessageSendRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=12000)
    level: str = Field("beginner", pattern="^(beginner|intermediate|advanced)$")
    language: Optional[str] = Field(None, max_length=40)
    code: Optional[str] = Field(None, max_length=12000)


class MentorMessageResponse(BaseModel):
    id: int
    role: str
    content: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class MentorConversationSummary(BaseModel):
    id: int
    title: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    message_count: int = 0


class MentorConversationDetail(MentorConversationSummary):
    messages: List[MentorMessageResponse] = []


class MessageSendResponse(BaseModel):
    conversation_id: int
    title: str
    user_message: MentorMessageResponse
    assistant_message: MentorMessageResponse
    daily_used: int
    daily_limit: int


class MentorStatusResponse(BaseModel):
    configured: bool
    model: str
    daily_used: int
    daily_limit: int
    rate_limit_per_min: int
    max_prompt_chars: int


def _daily_usage_for_user(db: Session, user_id: int) -> int:
    since = datetime.utcnow() - timedelta(hours=24)
    return (
        db.query(MentorMessage.id)
        .join(MentorConversation, MentorConversation.id == MentorMessage.conversation_id)
        .filter(
            MentorConversation.user_id == user_id,
            MentorMessage.role == "user",
            MentorMessage.created_at >= since,
        )
        .count()
    )


def _get_owned_conversation(db: Session, conv_id: int, user_id: int) -> MentorConversation:
    conv = (
        db.query(MentorConversation)
        .filter(MentorConversation.id == conv_id, MentorConversation.user_id == user_id)
        .first()
    )
    if not conv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return conv


@router.get("/status", response_model=MentorStatusResponse)
def mentor_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return MentorStatusResponse(
        configured=is_gemini_configured(),
        model=get_gemini_model(),
        daily_used=_daily_usage_for_user(db, current_user.id),
        daily_limit=MENTOR_DAILY_LIMIT_PER_USER,
        rate_limit_per_min=MENTOR_RATE_LIMIT_PER_MIN,
        max_prompt_chars=get_max_prompt_chars(),
    )


@router.get("/conversations", response_model=List[MentorConversationSummary])
def list_conversations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    convs = (
        db.query(MentorConversation)
        .filter(MentorConversation.user_id == current_user.id)
        .order_by(desc(MentorConversation.updated_at), desc(MentorConversation.id))
        .limit(50)
        .all()
    )
    return [
        MentorConversationSummary(
            id=c.id,
            title=c.title,
            created_at=c.created_at,
            updated_at=c.updated_at,
            message_count=len(c.messages),
        )
        for c in convs
    ]


@router.post("/conversations", response_model=MentorConversationDetail, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    title = (payload.title or "").strip() or "New conversation"
    conv = MentorConversation(user_id=current_user.id, title=title[:200])
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return MentorConversationDetail(
        id=conv.id, title=conv.title, created_at=conv.created_at, updated_at=conv.updated_at, message_count=0, messages=[]
    )


@router.get("/conversations/{conv_id}", response_model=MentorConversationDetail)
def get_conversation(
    conv_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conv = _get_owned_conversation(db, conv_id, current_user.id)
    return MentorConversationDetail(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=len(conv.messages),
        messages=[MentorMessageResponse.model_validate(m) for m in conv.messages],
    )


@router.post("/conversations/{conv_id}/clear", response_model=MentorConversationDetail)
def clear_conversation(
    conv_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conv = _get_owned_conversation(db, conv_id, current_user.id)
    db.query(MentorMessage).filter(MentorMessage.conversation_id == conv.id).delete()
    conv.title = "New conversation"
    conv.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(conv)
    return MentorConversationDetail(
        id=conv.id, title=conv.title, created_at=conv.created_at, updated_at=conv.updated_at, message_count=0, messages=[]
    )


@router.delete("/conversations/{conv_id}")
def delete_conversation(
    conv_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conv = _get_owned_conversation(db, conv_id, current_user.id)
    db.delete(conv)
    db.commit()
    return {"deleted": True, "id": conv_id}


@router.post("/conversations/{conv_id}/messages", response_model=MessageSendResponse)
def send_message(
    conv_id: int,
    payload: MessageSendRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conv = _get_owned_conversation(db, conv_id, current_user.id)

    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Message cannot be empty.")

    combined = text
    if payload.code and payload.code.strip():
        lang_tag = (payload.language or "").strip().lower()
        combined = f"{text}\n\n```{lang_tag}\n{payload.code.strip()}\n```"

    max_chars = get_max_prompt_chars()
    if len(combined) > max_chars:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Prompt is too long ({len(combined)} chars). Maximum allowed is {max_chars} characters.",
        )

    # Per-student sliding window rate limit
    wait = mentor_user_window.hit(f"u:{current_user.id}")
    if wait:
        raise too_many(
            f"Too many AI Mentor requests ({MENTOR_RATE_LIMIT_PER_MIN}/min). Please wait {wait}s.",
            wait,
        )

    # Per-student 24-hour cap
    daily_used = _daily_usage_for_user(db, current_user.id)
    if daily_used >= MENTOR_DAILY_LIMIT_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily AI Mentor limit reached ({MENTOR_DAILY_LIMIT_PER_USER} messages / 24h). Please try again tomorrow.",
        )

    # Build history including the new prompt before saving so failed API calls don't pollute history
    history = [(m.role, m.content) for m in conv.messages] + [("user", combined)]

    try:
        reply_text = generate_mentor_reply(history, level=payload.level, language=payload.language)
    except MentorNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except MentorQuotaError as exc:
        audit("mentor_quota_exceeded", ip=client_ip(request), actor_id=current_user.id, outcome="denied")
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
    except MentorTimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc))
    except MentorUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))

    user_msg = MentorMessage(conversation_id=conv.id, role="user", content=combined)
    ai_msg = MentorMessage(conversation_id=conv.id, role="model", content=reply_text)
    db.add_all([user_msg, ai_msg])
    if conv.title == "New conversation":
        first_line = text.splitlines()[0].strip()
        conv.title = (first_line[:77] + "...") if len(first_line) > 80 else first_line
    conv.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(user_msg)
    db.refresh(ai_msg)
    db.refresh(conv)

    audit("mentor_message", ip=client_ip(request), actor_id=current_user.id, actor_role=current_user.role)
    return MessageSendResponse(
        conversation_id=conv.id,
        title=conv.title,
        user_message=MentorMessageResponse.model_validate(user_msg),
        assistant_message=MentorMessageResponse.model_validate(ai_msg),
        daily_used=daily_used + 1,
        daily_limit=MENTOR_DAILY_LIMIT_PER_USER,
    )
