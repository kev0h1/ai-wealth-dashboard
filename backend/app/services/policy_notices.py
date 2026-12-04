"""F45: customer notice of material policy changes.

A notice is composed by the owner (draft, never shown), then published. Publish
makes the in-app notice visible and emails eligible users in capped batches.
Nothing sends automatically; POLICY_NOTICE_ENABLED gates every real publish.

Legal basis assumption (for Kevin to confirm): a material change to the Privacy
Policy or Terms is a service message about the contract, not marketing, so
marketing and offer opt-outs do not suppress it. Recipients are limited to
signed-up users (a user profile) with an email-shaped id (the user id is
their verified sign-in email); F47: every live account holder with a profile,
bank connected or not; revoked users, the demo identity and erased accounts are skipped. No tracking, no sign-in link, public links only.

Idempotency: a receipt `_id` = "{notice_id}:{user_id}" is claimed before the send.
A claimed-but-unconfirmed ("pending") receipt is never re-sent (at most once);
a "failed" one is retried on the next publish call.
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from app.core import config
from app.core.demo import is_demo_user
from app.db.collections import policy_notice_receipts_col, policy_notices_col, user_profiles_col
from app.services import email_provider
from app.services.email_templates import policy_notice_html

logger = logging.getLogger(__name__)

DOCUMENT_LINKS = {
    "privacy": ("Privacy Policy", "/privacy"),
    "terms": ("Terms of Service", "/terms"),
}
MAX_EMAILS_PER_CALL = 200
BATCH_SIZE = 20
BATCH_PAUSE_SECONDS = 1.0
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class NoticeError(Exception):
    """Invalid notice input."""


class NoticeNotFound(NoticeError):
    pass


class NoticeDisabled(NoticeError):
    pass


def links_for(documents: list[str]) -> list[dict]:
    return [
        {"document": d, "label": DOCUMENT_LINKS[d][0], "url": config.APP_URL.rstrip("/") + DOCUMENT_LINKS[d][1]}
        for d in documents
    ]


def _now() -> datetime:
    return datetime.now(timezone.utc)  # naive-ok: aware UTC persisted timestamp, never user-facing day copy


async def create_notice(*, documents: list[str], version: str, effective_date: str, summary: str, created_by: str) -> dict:
    docs = list(dict.fromkeys(documents))
    if not docs or any(d not in DOCUMENT_LINKS for d in docs):
        raise NoticeError("documents must be privacy and/or terms")
    version = (version or "").strip()
    summary = (summary or "").strip()
    if not version or len(version) > 40:
        raise NoticeError("version is required (40 characters at most)")
    if not summary or len(summary) > 1000:
        raise NoticeError("summary is required (1000 characters at most)")
    if not _ISO_DATE.match(effective_date or ""):
        raise NoticeError("effective_date must be YYYY-MM-DD")
    doc = {
        "_id": uuid.uuid4().hex, "documents": docs, "version": version,
        "effective_date": effective_date, "summary": summary,
        "created_at": _now(), "created_by": created_by, "published_at": None,
        "emails_sent": 0, "emails_failed": 0,
    }
    await policy_notices_col.insert_one(doc)
    return doc


async def get_notice(notice_id: str) -> dict | None:
    return await policy_notices_col.find_one({"_id": notice_id})


def public_notice(doc: dict) -> dict:
    return {
        "id": doc["_id"], "documents": doc["documents"], "version": doc["version"],
        "effective_date": doc["effective_date"], "summary": doc["summary"],
        "links": links_for(doc["documents"]),
    }


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


async def _is_erased(uid: str, profile: dict) -> bool:
    """True while a deletion/sweep session tombstone covers this id and the
    profile shows no activity since (a later re-signup is a live account)."""
    from app.core.session_revocation import _key
    from app.core.timeutil import as_utc
    from app.db import collections as _cols

    tomb = await _cols.session_tombstones_col.find_one({"_id": _key(uid)})
    if not tomb:
        return False
    not_before = as_utc(tomb.get("not_before"))
    if not_before is None:
        return True
    seen = as_utc(profile.get("last_active_at"))
    return seen is None or seen < not_before


async def live_account_holder_ids() -> list[str]:
    """F47: every live Sorted account holder, whether or not a bank is
    connected. A user_profiles doc exists once someone has signed in; the id
    is their email. Excludes the demo identity, revoked users and erased
    accounts (fail closed on any unreadable state). Bots have no email or
    profile so never qualify. Deliberately separate from
    broadcast._real_user_ids (offers), which other features rely on."""
    from app.core.allowlist import is_access_revoked

    out: list[str] = []
    async for doc in user_profiles_col.find({}, {"_id": 1, "last_active_at": 1}):
        uid = doc.get("_id")
        if not isinstance(uid, str) or not _EMAIL_RE.match(uid) or is_demo_user(uid):
            continue
        try:
            if await is_access_revoked(uid) or await _is_erased(uid, doc):
                continue
        except Exception:
            continue
        out.append(uid)
    return sorted(out)


async def _candidate_ids() -> list[str]:
    return await live_account_holder_ids()


def _email_content(doc: dict) -> tuple[str, str, str]:
    heading = "We are updating our " + " and ".join(DOCUMENT_LINKS[d][0] for d in doc["documents"])
    links = links_for(doc["documents"])
    text = (
        f"{heading}\n\n{doc['summary']}\n\n"
        f"The change takes effect on {doc['effective_date']}. You do not need to do anything. "
        "If you would rather not continue under the updated terms, you can close your account "
        "from Settings before then.\n\n"
        + "\n".join(f"{l['label']}: {l['url']}" for l in links)
        + "\n\nWe send this because the change affects your account. It is a service message, not marketing.\n\n"
        "Sorted, by Auriq\n"
    )
    html = policy_notice_html(
        heading=heading, summary=doc["summary"], effective=doc["effective_date"],
        links=[(l["label"], l["url"]) for l in links],
    )
    return heading, text, html


async def _claim(notice_id: str, uid: str) -> bool:
    rid = f"{notice_id}:{uid}"
    try:
        await policy_notice_receipts_col.insert_one(
            {"_id": rid, "notice_id": notice_id, "user_id": uid, "email_status": "pending",
             "email_sent_at": None, "acknowledged_at": None}
        )
        return True
    except DuplicateKeyError:
        won = await policy_notice_receipts_col.find_one_and_update(
            {"_id": rid, "email_status": "failed"}, {"$set": {"email_status": "pending"}}
        )
        if won is not None:
            return True
        # An in-app acknowledgement receipt exists with no email yet: claim it.
        won = await policy_notice_receipts_col.find_one_and_update(
            {"_id": rid, "email_status": None}, {"$set": {"email_status": "pending"}}
        )
        return won is not None


async def _already_emailed(notice_id: str, uid: str) -> bool:
    r = await policy_notice_receipts_col.find_one({"_id": f"{notice_id}:{uid}"})
    return bool(r) and r.get("email_status") in ("pending", "sent")


async def publish(notice_id: str, *, dry_run: bool, max_emails: int = MAX_EMAILS_PER_CALL,
                  batch_size: int = BATCH_SIZE, pause: float = BATCH_PAUSE_SECONDS) -> dict:
    doc = await get_notice(notice_id)
    if doc is None:
        raise NoticeNotFound("not found")
    candidates = await _candidate_ids()
    todo = [u for u in candidates if not await _already_emailed(notice_id, u)]
    if dry_run:
        return {"dry_run": True, "recipients": len(candidates), "to_email": len(todo),
                "already_emailed": len(candidates) - len(todo)}
    if not config.POLICY_NOTICE_ENABLED:
        raise NoticeDisabled("policy notices are switched off (POLICY_NOTICE_ENABLED)")
    if doc.get("published_at") is None:
        await policy_notices_col.update_one({"_id": notice_id}, {"$set": {"published_at": _now()}})
    provider = email_provider.get_provider()
    if provider is None:
        return {"dry_run": False, "published": True, "emailed": 0, "failed": 0,
                "remaining": len(todo), "email": "no provider configured"}
    subject, text, html = _email_content(doc)
    sent = failed = 0
    batch = todo[:max_emails]
    for i, uid in enumerate(batch):
        if i and i % batch_size == 0 and pause:
            await asyncio.sleep(pause)
        if not await _claim(notice_id, uid):
            continue
        rid = f"{notice_id}:{uid}"
        try:
            await provider.send(to=uid, subject=subject, text=text, html=html)
        except Exception as exc:  # never log the address
            logger.warning("policy notice email failed: %s", type(exc).__name__)
            await policy_notice_receipts_col.update_one({"_id": rid}, {"$set": {"email_status": "failed"}})
            failed += 1
            continue
        await policy_notice_receipts_col.update_one(
            {"_id": rid}, {"$set": {"email_status": "sent", "email_sent_at": _now()}}
        )
        sent += 1
    await policy_notices_col.update_one(
        {"_id": notice_id},
        {"$inc": {"emails_sent": sent, "emails_failed": failed}},
    )
    return {"dry_run": False, "published": True, "emailed": sent, "failed": failed,
            "remaining": len(todo) - len(batch) + failed}


async def active_notice_for(uid: str) -> dict | None:
    """Newest published notice if this user has not acknowledged it, else None.
    Older notices are superseded by the newest."""
    if is_demo_user(uid):
        return None
    docs = await policy_notices_col.find({"published_at": {"$ne": None}}).sort("published_at", -1).to_list(1)
    if not docs:
        return None
    r = await policy_notice_receipts_col.find_one({"_id": f"{docs[0]['_id']}:{uid}"})
    if r and r.get("acknowledged_at"):
        return None
    return public_notice(docs[0])


async def acknowledge(uid: str, notice_id: str) -> bool:
    doc = await get_notice(notice_id)
    if doc is None or doc.get("published_at") is None:
        return False
    rid = f"{notice_id}:{uid}"
    try:
        await policy_notice_receipts_col.insert_one(
            {"_id": rid, "notice_id": notice_id, "user_id": uid, "email_status": None,
             "email_sent_at": None, "acknowledged_at": _now()}
        )
    except DuplicateKeyError:
        r = await policy_notice_receipts_col.find_one({"_id": rid})
        if r and not r.get("acknowledged_at"):
            await policy_notice_receipts_col.update_one({"_id": rid}, {"$set": {"acknowledged_at": _now()}})
    return True
