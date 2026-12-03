"""A197: one-time email sign-in codes.

Storage: one document per email in `email_signin_codes`, `_id` an HMAC of the
normalised address, holding only an HMAC of the code (never the code), so a new
request replaces and thereby invalidates any older code. A code lives 10
minutes, is consumed atomically (single use) and allows at most MAX_ATTEMPTS
guesses, counted atomically BEFORE the comparison so parallel guesses cannot
overshoot the cap.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core import config
from app.db.collections import email_signin_audit_col, email_signin_codes_col

CODE_TTL_MINUTES = 10
MAX_ATTEMPTS = 5

_EMAIL_RE = re.compile(r"^[^@\s<>,;:\"'\\()\[\]]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,}$")
_CODE_RE = re.compile(r"^[0-9]{6}$")


def normalise_email(value: object) -> str | None:
    """Trim and lowercase only (Gmail dot folding is the identity resolver's
    job, not ours). None when it is not a plausible single address."""
    if not isinstance(value, str):
        return None
    email = value.strip().lower()
    if len(email) > 254 or not _EMAIL_RE.match(email) or ".." in email:
        return None
    return email


def valid_code_format(value: object) -> bool:
    return isinstance(value, str) and bool(_CODE_RE.match(value.strip()))


def _key() -> bytes:
    return hashlib.sha256(("email-signin-v1|" + config.SESSION_SECRET).encode()).digest()


def email_hash(email: str) -> str:
    """Keyed hash of the normalised email: the code document id and audit id."""
    return hmac.new(_key(), b"email|" + email.encode(), hashlib.sha256).hexdigest()


def limit_hash(email: str) -> str:
    """Bucket key for the per-email rate limits: Gmail dot and googlemail
    variants share one bucket, so spelling variants cannot multiply the budget."""
    return email_hash(config._gmail_key(email))


def _code_hash(email: str, code: str) -> str:
    return hmac.new(_key(), f"code|{email}|{code}".encode(), hashlib.sha256).hexdigest()


def new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _now() -> datetime:
    return datetime.now(timezone.utc)  # naive-ok: aware UTC, stored and compared as such


async def audit(action: str, outcome: str, *, email: str | None, ip: str) -> None:
    """Append-only audit row: hashed email, IP, outcome. Never the code or the
    address. A failure here must never change the response."""
    try:
        await email_signin_audit_col.insert_one({
            "at": _now(), "action": action, "outcome": outcome,
            "email_hash": email_hash(email)[:16] if email else None, "ip": ip,
        })
    except Exception:
        import logging
        logging.warning("Email sign-in audit write failed")


async def issue_code(email: str) -> str:
    """Create a fresh code for `email`, replacing any earlier one. Returns the
    plaintext code, which only ever goes to the email provider."""
    code = new_code()
    now = _now()
    for attempt in (1, 2):
        try:
            await email_signin_codes_col.update_one(
                {"_id": email_hash(email)},
                {"$set": {
                    "code_hash": _code_hash(email, code),
                    "created_at": now,
                    "expires_at": now + timedelta(minutes=CODE_TTL_MINUTES),
                    "attempts": 0,
                    "used": False,
                }},
                upsert=True,
            )
            break
        except DuplicateKeyError:   # two first requests raced on the upsert; retry once
            if attempt == 2:
                raise
    return code


async def verify_code(email: str, code: str) -> str:
    """Return "ok", "wrong" or "none" (no live code: absent, expired, used or
    out of attempts). Callers show one generic message for every non-ok."""
    doc_id = email_hash(email)
    candidate = _code_hash(email, code.strip())
    # Count the attempt first, atomically, and only while the code is live.
    doc = await email_signin_codes_col.find_one_and_update(
        {"_id": doc_id, "used": False, "expires_at": {"$gt": _now()}, "attempts": {"$lt": MAX_ATTEMPTS}},
        {"$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:
        hmac.compare_digest(candidate, candidate)   # keep the work shape the same
        return "none"
    if not hmac.compare_digest(candidate, doc.get("code_hash", "")):
        return "wrong"
    # Single use: only one concurrent correct submission can flip `used`.
    res = await email_signin_codes_col.update_one(
        {"_id": doc_id, "code_hash": doc["code_hash"], "used": False},
        {"$set": {"used": True}},
    )
    return "ok" if res.modified_count == 1 else "none"
