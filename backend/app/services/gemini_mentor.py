"""Phase 6: Google Gemini Flash educational AI Mentor service.

Completely separate from the Docker Grading Engine (zero Docker or sandbox access).
API key and model ID are read strictly from backend environment variables.
"""
from __future__ import annotations

import logging
import os
from typing import List, Optional, Tuple

logger = logging.getLogger("codeclan.mentor")

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

SYSTEM_INSTRUCTION = (
    "You are CodeClan AI Mentor, an educational programming assistant. Your goal is to help "
    "students learn programming through explanations, hints, examples and debugging guidance.\n\n"
    "Prefer explaining concepts and giving incremental hints rather than immediately providing "
    "complete assignment solutions. However, if a student explicitly asks for a full explanation "
    "or complete solution after trying, provide a clear, well-commented walkthrough.\n\n"
    "Explain technical concepts in simple language. Support Python, Java, C, C++, JavaScript, "
    "data structures, algorithms, compiler errors, and runtime errors. When students submit code, "
    "explain what is correct, identify mistakes line by line, and suggest concrete debugging steps "
    "and improvements.\n\n"
    "Never claim that code has been executed unless it has actually been executed by the CodeClan "
    "Grading Engine."
)


class MentorError(RuntimeError):
    """Base error for AI Mentor calls."""


class MentorNotConfiguredError(MentorError):
    pass


class MentorQuotaError(MentorError):
    pass


class MentorTimeoutError(MentorError):
    pass


class MentorUnavailableError(MentorError):
    pass


def get_gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL


def is_gemini_configured() -> bool:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return False
    low = key.lower()
    if low.startswith("your_") or low.startswith("change-me") or "placeholder" in low:
        return False
    return True


def get_gemini_health() -> dict:
    """Return safe, secret-free Gemini AI Mentor integration status for admin diagnostics."""
    configured = is_gemini_configured()
    model = get_gemini_model()
    warnings = []
    if not configured:
        warnings.append("GEMINI_API_KEY is not set; AI Mentor will return 503 while the rest of CodeClan operates normally.")
    return {
        "configured": configured,
        "model": model,
        "timeout_seconds": get_timeout_seconds(),
        "max_output_tokens": get_max_output_tokens(),
        "max_prompt_chars": get_max_prompt_chars(),
        "warnings": warnings,
    }


def test_gemini_connection() -> dict:
    """
    Perform a minimal live check against the configured Gemini API key and model.
    Never logs or returns GEMINI_API_KEY.
    """
    if not is_gemini_configured():
        return {
            "ok": False,
            "status": "not_configured",
            "model": get_gemini_model(),
            "message": "GEMINI_API_KEY is not configured. Set a department-owned key in .env.",
        }
    try:
        reply = generate_mentor_reply(
            [("user", "Reply with exactly the word READY.")],
            level="beginner",
            language=None,
        )
        return {
            "ok": True,
            "status": "ok",
            "model": get_gemini_model(),
            "message": f"Gemini API key and model '{get_gemini_model()}' responded successfully ({len(reply)} chars).",
        }
    except MentorQuotaError as exc:
        return {"ok": False, "status": "quota_exceeded", "model": get_gemini_model(), "message": str(exc)}
    except MentorTimeoutError as exc:
        return {"ok": False, "status": "timeout", "model": get_gemini_model(), "message": str(exc)}
    except MentorUnavailableError as exc:
        return {"ok": False, "status": "unavailable", "model": get_gemini_model(), "message": str(exc)}
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "model": get_gemini_model(),
            "message": f"Gemini check failed ({type(exc).__name__}).",
        }


def get_max_prompt_chars() -> int:
    return max(500, int(os.getenv("GEMINI_MAX_PROMPT_CHARS", "8000")))


def get_max_output_tokens() -> int:
    return max(128, min(4096, int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "1536"))))


def get_timeout_seconds() -> float:
    return max(5.0, min(120.0, float(os.getenv("GEMINI_TIMEOUT_SECONDS", "30"))))


def _build_system_prompt(level: str, language: Optional[str]) -> str:
    extra = [f"Adapt your explanation depth for a {level.capitalize()}-level student."]
    if language and language.strip():
        extra.append(f"The student is working in {language.strip()}.")
    return SYSTEM_INSTRUCTION + "\n\n" + " ".join(extra)


def generate_mentor_reply(
    history: List[Tuple[str, str]],
    level: str = "beginner",
    language: Optional[str] = None,
) -> str:
    """
    Send conversation history [(role, content), ...] to Google Gemini Flash via `google-genai`.
    Roles are "user" or "model". Never logs GEMINI_API_KEY.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key.lower().startswith("your_"):
        raise MentorNotConfiguredError(
            "AI Mentor is not configured yet. Ask your administrator to set GEMINI_API_KEY on the backend."
        )

    model_id = get_gemini_model()
    timeout_ms = int(get_timeout_seconds() * 1000)

    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        logger.error("mentor_sdk_missing error=%s", type(exc).__name__)
        raise MentorUnavailableError("Google GenAI SDK is not installed on the server.") from exc

    contents = [
        types.Content(
            role="model" if role == "model" else "user",
            parts=[types.Part.from_text(text=text)],
        )
        for role, text in history[-20:]
        if text
    ]

    config = types.GenerateContentConfig(
        system_instruction=_build_system_prompt(level, language),
        max_output_tokens=get_max_output_tokens(),
        temperature=0.4,
    )

    try:
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        response = client.models.generate_content(
            model=model_id,
            contents=contents,
            config=config,
        )
        reply = (getattr(response, "text", None) or "").strip()
        if not reply:
            raise MentorUnavailableError("AI Mentor returned an empty response. Please rephrase and try again.")
        logger.info("mentor_reply_ok model=%s turns=%d reply_chars=%d", model_id, len(contents), len(reply))
        return reply
    except MentorError:
        raise
    except TimeoutError as exc:
        logger.warning("mentor_timeout model=%s", model_id)
        raise MentorTimeoutError("The AI Mentor took too long to respond. Please try again.") from exc
    except Exception as exc:
        status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
        msg_lower = str(exc).lower()
        logger.warning("mentor_api_error model=%s error_type=%s status=%s", model_id, type(exc).__name__, status_code)
        if status_code in (401, 403) or "api_key_invalid" in msg_lower or "api key not valid" in msg_lower or "permission_denied" in msg_lower:
            raise MentorUnavailableError(
                "Configured GEMINI_API_KEY was rejected by Google Gemini (invalid key or insufficient permissions). Update GEMINI_API_KEY in .env."
            ) from exc
        if status_code == 404 or "not_found" in msg_lower:
            raise MentorUnavailableError(
                f"Configured Gemini model '{model_id}' is not available for this API key. Update GEMINI_MODEL in .env."
            ) from exc
        if status_code == 429 or "429" in msg_lower or "resource_exhausted" in msg_lower or "quota" in msg_lower or "rate limit" in msg_lower:
            raise MentorQuotaError(
                "The Gemini API free-tier rate limit or daily quota has been reached. Please wait a minute or try again later."
            ) from exc
        if "timeout" in msg_lower or "timed out" in msg_lower or "deadline" in msg_lower:
            raise MentorTimeoutError("The AI Mentor request timed out. Please try again.") from exc
        raise MentorUnavailableError(
            "AI Mentor is temporarily unavailable. Please try again in a moment."
        ) from exc
