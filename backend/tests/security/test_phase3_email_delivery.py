"""Phase 3: SMTP email delivery for invitations & password resets, fallback, and secret hygiene."""
import logging
import smtplib

from .conftest import auth


class _FakeSMTP:
    sent_messages = []

    def __init__(self, host, port, timeout=10, context=None):
        self.host = host
        self.port = port
        self.logged_in = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        self.logged_in = (user, password)

    def send_message(self, msg):
        self.__class__.sent_messages.append(msg)


class _BrokenSMTP(_FakeSMTP):
    def send_message(self, msg):
        raise smtplib.SMTPException("simulated relay error")


def test_unconfigured_smtp_falls_back_cleanly(client, world, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    r = client.post(
        "/users",
        json={"name": "New Prof", "email": "newprof@example.edu", "role": "teacher"},
        headers=auth(world["ids"]["admin"]),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["invite_code"]
    assert body["email_sent"] is False
    assert body["email_status"] == "not_configured"


def test_configured_smtp_sends_invite_and_reset_without_logging_secrets(client, world, monkeypatch, caplog):
    _FakeSMTP.sent_messages = []
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "bot@example.test")
    monkeypatch.setenv("SMTP_PASSWORD", "SUPER-SECRET-SMTP-PW")
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)

    with caplog.at_level(logging.INFO, logger="codeclan.mailer"):
        r = client.post(
            "/users",
            json={"name": "Invited Teacher", "email": "invited@example.edu", "role": "teacher"},
            headers=auth(world["ids"]["admin"]),
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["email_sent"] is True
        assert body["email_status"] == "sent"
        invite_code = body["invite_code"]

        r2 = client.post(
            f"/users/{world['ids']['alice']}/reset-code",
            headers=auth(world["ids"]["admin"]),
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["email_sent"] is True
        reset_code = r2.json()["invite_code"]

    assert len(_FakeSMTP.sent_messages) == 2
    assert _FakeSMTP.sent_messages[0]["To"] == "invited@example.edu"
    assert invite_code in _FakeSMTP.sent_messages[0].get_body(preferencelist=("plain",)).get_content()
    assert _FakeSMTP.sent_messages[1]["To"] == world["emails"]["alice"]
    assert reset_code in _FakeSMTP.sent_messages[1].get_body(preferencelist=("plain",)).get_content()

    # Security check: logs must NEVER contain the SMTP password or one-time codes
    log_text = caplog.text
    assert "SUPER-SECRET-SMTP-PW" not in log_text
    assert invite_code not in log_text
    assert reset_code not in log_text


def test_smtp_failure_degrades_gracefully_with_manual_code(client, world, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(smtplib, "SMTP", _BrokenSMTP)
    r = client.post(
        f"/users/{world['ids']['alice']}/reset-code",
        headers=auth(world["ids"]["admin"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["invite_code"]
    assert body["email_sent"] is False
    assert body["email_status"] == "failed"
