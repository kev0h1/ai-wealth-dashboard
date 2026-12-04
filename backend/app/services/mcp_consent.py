"""F40: which of a user's accounts the MCP connector must not show.

An account is ENDED when its bank consent is withdrawn, expired or lapsed. The
test runs at request time (on every /mcp tools/call), not only at sync, so a
consent that expires between a sync and the request is excluded straight away:

- account status is "expired" (what the sync, webhooks and the A189 sweep set);
- Finexer: the consent (accounts.connection_id) has status other than
  "authorized", or its expiry_date is not in the future;
- TrueLayer: the connection has consent_expires_at not in the future, or
  needs_reauth set;
- Yapily: the consent (account.consent) is not AUTHORIZED;
- the account names a consent that no longer exists (withdrawn and deleted).

Offline, manual and statement accounts carry no consent id and are never ended.
While any account is ended, `mcp_scope` activates `app.db.scoped`, which hides
those accounts and their transactions from every read and bypasses stored
summaries (see that module). Nothing is written to the database.
"""
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from app.db import scoped
from app.db.collections import (
    accounts_col, connections_col, finexer_consents_col,
    yapily_accounts_col, yapily_consents_col,
)


def _naive_utc(v):
    if not isinstance(v, datetime):
        return None
    if v.tzinfo is not None:
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
    return v


def _utcnow() -> datetime:
    return datetime.utcnow()  # naive-ok: compared with Mongo's naive UTC datetimes


def finexer_consent_live(doc: dict | None, now: datetime) -> bool:
    if not doc or doc.get("status") != "authorized":
        return False
    exp = _naive_utc(doc.get("expiry_date"))
    return exp is None or exp > now


def truelayer_connection_live(doc: dict | None, now: datetime) -> bool:
    if not doc or doc.get("needs_reauth"):
        return False
    exp = _naive_utc(doc.get("consent_expires_at"))
    return exp is None or exp > now


async def ended_account_ids_now(uid: str, now: datetime | None = None) -> set[str]:
    """Ids of the user's bank accounts whose consent has ended as of `now`."""
    now = now or _utcnow()
    ended: set[str] = set()
    rows = await accounts_col.find(
        {"user_id": uid}, {"status": 1, "connection_id": 1}
    ).to_list(None)
    conn_ids = {r["connection_id"] for r in rows if r.get("connection_id")}
    fx = {d["_id"]: d async for d in finexer_consents_col.find({"_id": {"$in": list(conn_ids)}})} if conn_ids else {}
    tl = {d["_id"]: d async for d in connections_col.find({"_id": {"$in": list(conn_ids)}})} if conn_ids else {}
    for r in rows:
        cid = r.get("connection_id")
        if r.get("status") == "expired":
            ended.add(str(r["_id"]))
        elif cid:
            if cid in fx:
                live = finexer_consent_live(fx[cid], now)
            elif cid in tl:
                live = truelayer_connection_live(tl[cid], now)
            else:
                live = False  # consent withdrawn and removed
            if not live:
                ended.add(str(r["_id"]))
    yrows = await yapily_accounts_col.find(
        {"user_id": uid}, {"status": 1, "consent": 1}
    ).to_list(None)
    if yrows:
        yconsents = {
            d["_id"]: d
            async for d in yapily_consents_col.find({"user_id": uid}, {"status": 1})
        }
        for r in yrows:
            cons = r.get("consent")
            if r.get("status") == "expired" or (
                cons and (cons not in yconsents or yconsents[cons].get("status") != "AUTHORIZED")
            ):
                ended.add(str(r["_id"]))
    return ended


@asynccontextmanager
async def mcp_scope(uid: str):
    """Hold the ended-account scope for one tool call."""
    ids = await ended_account_ids_now(uid)
    token = scoped.set_ended(ids)
    try:
        yield ids
    finally:
        scoped.reset_ended(token)


async def run_scoped(uid: str, fn, *args, **kwargs):
    """Run one tool call with the ended-account scope held (F40)."""
    async with mcp_scope(uid):
        return await fn(*args, **kwargs)
