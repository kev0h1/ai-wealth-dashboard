"""A197: the one place Sorted sends email, behind a tiny provider interface.

Choosing Postmark or Resend is the single setting EMAIL_PROVIDER. Nothing here
ever logs or echoes a message body, a recipient address or the API key; a
failure surfaces as EmailSendError carrying only a short, non-sensitive reason.
"""
from __future__ import annotations

import logging
from typing import Protocol

import httpx

from app.core import config
from app.services.email_templates import signin_code_html

_TIMEOUT = 10.0


class EmailSendError(Exception):
    """The provider refused or could not be reached. Message is safe to log."""


class EmailProvider(Protocol):
    async def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None: ...


class PostmarkProvider:
    URL = "https://api.postmarkapp.com/email"

    def __init__(self, api_key: str, sender: str, reply_to: str = ""):
        self._key, self._from, self._reply_to = api_key, sender, reply_to

    async def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        payload = {
            "From": self._from, "To": to, "Subject": subject,
            "TextBody": text, "MessageStream": "outbound",
            "TrackOpens": False, "TrackLinks": "None",
        }
        if self._reply_to:
            payload["ReplyTo"] = self._reply_to
        if html is not None:
            payload["HtmlBody"] = html
        await _post(self.URL, payload, {"X-Postmark-Server-Token": self._key, "Accept": "application/json"})


class ResendProvider:
    URL = "https://api.resend.com/emails"

    def __init__(self, api_key: str, sender: str, reply_to: str = ""):
        self._key, self._from, self._reply_to = api_key, sender, reply_to

    async def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        payload = {"from": self._from, "to": [to], "subject": subject, "text": text}
        if self._reply_to:
            payload["reply_to"] = self._reply_to
        if html is not None:
            payload["html"] = html
        await _post(self.URL, payload, {"Authorization": f"Bearer {self._key}"})


async def _post(url: str, payload: dict, headers: dict) -> None:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(url, json=payload, headers=headers)
    except httpx.HTTPError:
        raise EmailSendError("transport error") from None
    if resp.status_code >= 300:
        raise EmailSendError(f"provider status {resp.status_code}")


_PROVIDERS = {"postmark": PostmarkProvider, "resend": ResendProvider}

# Tests install a fake here; production never sets it.
_provider_override: EmailProvider | None = None


def email_signin_configured() -> bool:
    """True only when the flag is on and every setting a send needs is present."""
    return bool(
        config.EMAIL_SIGNIN_ENABLED
        and config.EMAIL_PROVIDER in _PROVIDERS
        and config.EMAIL_PROVIDER_API_KEY
        and config.EMAIL_FROM
    )


def get_provider() -> EmailProvider | None:
    if _provider_override is not None:
        return _provider_override
    cls = _PROVIDERS.get(config.EMAIL_PROVIDER)
    if cls is None or not config.EMAIL_PROVIDER_API_KEY or not config.EMAIL_FROM:
        return None
    return cls(config.EMAIL_PROVIDER_API_KEY, config.EMAIL_FROM, config.EMAIL_REPLY_TO)


def code_email(code: str, minutes: int) -> tuple[str, str]:
    """Subject and plain-text body for a sign-in code. Code only, no links."""
    subject = "Your Sorted sign-in code"
    body = (
        f"Your Sorted sign-in code is {code}.\n\n"
        f"It works once and expires in {minutes} minutes. "
        "Type it into the app to sign in.\n\n"
        "If you did not ask for this, you can ignore this email. "
        "Nobody can sign in without the code.\n\n"
        "Sorted, by Auriq\n"
    )
    return subject, body


async def send_code_email(to: str, code: str, minutes: int) -> bool:
    """Send the code; never raises. Logs only the failure reason."""
    provider = get_provider()
    if provider is None:
        logging.warning("Email sign-in: no provider configured, code not sent")
        return False
    subject, body = code_email(code, minutes)
    try:
        await provider.send(to=to, subject=subject, text=body, html=signin_code_html(code, minutes))
        return True
    except EmailSendError as exc:
        logging.warning("Email sign-in: send failed (%s)", exc)
    except Exception as exc:  # a provider bug must never surface to the caller
        logging.warning("Email sign-in: send failed (%s)", type(exc).__name__)
    return False
