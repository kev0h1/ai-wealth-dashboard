"""A201: approved Quiet card sign-in email and multipart provider payloads."""
from __future__ import annotations

import asyncio
import re

import pytest

from app.services import email_provider, email_templates


def _run(coro):
    return asyncio.run(coro)


def test_quiet_card_renders_the_live_code_and_actual_expiry_without_losing_leading_zeroes():
    html = email_templates.signin_code_html("004207", 17)

    assert ">004207<" in html
    assert "expires in 17 minutes" in html
    assert "Your Sorted sign-in code is" in html
    assert "Sorted, by Auriq" in html
    assert "https://wealth.auriqltd.co.uk/icons/icon-192.png" in html
    assert html.count("<img ") == 1
    assert 'alt=""' in html


def test_quiet_card_has_no_tracking_or_unapproved_remote_content():
    html = email_templates.signin_code_html("418207", 10)

    assert "<script" not in html.lower()
    assert "@font-face" not in html.lower()
    assert "<a " not in html.lower()
    assert "track" not in html.lower()
    urls = re.findall(r"https?://[^\"'<>\s]+", html)
    assert urls == ["https://wealth.auriqltd.co.uk/icons/icon-192.png"]


@pytest.mark.parametrize("code", ["41820", "4182070", "41820x", "１２３４５６", "<script>"])
def test_quiet_card_refuses_non_six_ascii_digit_codes_without_echoing_them(code):
    with pytest.raises(ValueError) as excinfo:
        email_templates.signin_code_html(code, 10)

    assert code not in str(excinfo.value)


@pytest.mark.parametrize("minutes", [0, -1, True, False, "10", 10.0])
def test_quiet_card_refuses_invalid_expiry_without_echoing_it(minutes):
    with pytest.raises(ValueError) as excinfo:
        email_templates.signin_code_html("418207", minutes)

    assert str(minutes) not in str(excinfo.value)


def test_providers_keep_plain_text_and_add_html_only_when_given(monkeypatch):
    sent = []

    async def fake_post(url, payload, headers):
        sent.append((url, payload, headers))

    monkeypatch.setattr(email_provider, "_post", fake_post)
    _run(email_provider.PostmarkProvider("key", "Sorted <signin@example.com>", "info@example.com").send(
        to="person@example.com", subject="Your Sorted sign-in code", text="plain", html="<html>quiet card</html>"
    ))
    _run(email_provider.ResendProvider("key", "Sorted <signin@example.com>", "info@example.com").send(
        to="person@example.com", subject="Your Sorted sign-in code", text="plain", html="<html>quiet card</html>"
    ))

    postmark, resend = sent
    assert postmark[1] == {
        "From": "Sorted <signin@example.com>", "To": "person@example.com",
        "Subject": "Your Sorted sign-in code", "TextBody": "plain",
        "HtmlBody": "<html>quiet card</html>", "MessageStream": "outbound",
        "TrackOpens": False, "TrackLinks": "None", "ReplyTo": "info@example.com",
    }
    assert resend[1] == {
        "from": "Sorted <signin@example.com>", "to": ["person@example.com"],
        "subject": "Your Sorted sign-in code", "text": "plain", "html": "<html>quiet card</html>",
        "reply_to": "info@example.com",
    }


def test_providers_do_not_add_an_empty_html_part(monkeypatch):
    sent = []

    async def fake_post(url, payload, headers):
        sent.append(payload)

    monkeypatch.setattr(email_provider, "_post", fake_post)
    _run(email_provider.PostmarkProvider("key", "Sorted <signin@example.com>").send(
        to="person@example.com", subject="s", text="plain"
    ))
    _run(email_provider.ResendProvider("key", "Sorted <signin@example.com>").send(
        to="person@example.com", subject="s", text="plain"
    ))

    assert "HtmlBody" not in sent[0]
    assert "html" not in sent[1]


def test_send_code_email_supplies_matching_plain_text_and_html_without_network(monkeypatch):
    sent = []

    class FakeProvider:
        async def send(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(email_provider, "_provider_override", FakeProvider())
    assert _run(email_provider.send_code_email("person@example.com", "004207", 10)) is True

    assert sent == [{
        "to": "person@example.com", "subject": "Your Sorted sign-in code",
        "text": (
            "Your Sorted sign-in code is 004207.\n\n"
            "It works once and expires in 10 minutes. Type it into the app to sign in.\n\n"
            "If you did not ask for this, you can ignore this email. Nobody can sign in without the code.\n\n"
            "Sorted, by Auriq\n"
        ),
        "html": email_templates.signin_code_html("004207", 10),
    }]


def test_send_code_email_refuses_bad_rendering_without_sending_or_logging_inputs(monkeypatch, caplog):
    sent = []

    class FakeProvider:
        async def send(self, **kwargs):
            sent.append(kwargs)

    bad_code = "<script>"
    recipient = "person@example.com"
    monkeypatch.setattr(email_provider, "_provider_override", FakeProvider())
    assert _run(email_provider.send_code_email(recipient, bad_code, 10)) is False

    assert sent == []
    assert bad_code not in caplog.text
    assert recipient not in caplog.text
    assert "ValueError" in caplog.text
