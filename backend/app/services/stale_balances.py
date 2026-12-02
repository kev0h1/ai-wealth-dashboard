"""G506: which counted accounts have a balance Left to spend cannot trust.

Finexer hands back the last synced balance without complaint when a consent is
expired or the bank has not refreshed, so the engine has to ask. Per account,
counted current accounts only (GBP, not a card, not savings, not turned off by
the user), bank-linked only (offline, manual and statement accounts have no
connection and are never flagged).

Kevin 2026-12-01: a fixed 12h rule would flag quiet accounts every day, because
with webhooks healthy a quiet consent is re-synced only about every 23.5h. So an
account is flagged only when:
  - consent_expired: its status is "expired" (set by sync, the consent webhooks
    and the A189 sweep), or
  - sync_failed: its connection carries `last_sync_error_at` (stamped on a failed sync,
    cleared on the next success) that is older than the margin with no success since, or
  - sync_overdue: its connection's own scheduled sync is overdue by more than
    STALE_SYNC_MARGIN_HOURS. "Overdue" is `finexer_poll_due` itself, asked at
    (now - margin): a connection that was already due that long ago and has still
    not synced. That is the real cadence (24h poll while webhooks are healthy,
    the tier window otherwise), not a constant, so a normal quiet day never trips it.
A connection that has never synced, or that cannot be found, is not judged.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import logging

from app.core import timeutil
from app.services.finexer_webhooks import finexer_poll_due

logger = logging.getLogger(__name__)

# The tier window every paid tier uses (sync_worker._DEFAULT_REFRESH_WINDOW).
TIER_WINDOW = timedelta(hours=3, minutes=30)


def _is_bank_linked(acc: dict) -> bool:
    if acc.get("manual"):
        return False
    return str(acc.get("provider") or "").strip().lower() != "offline"


def _counted_current(acc: dict) -> bool:
    """Structurally a counted current account, ignoring a dead connection (an
    expired account is left out of the pool by A192 but must still be flagged)."""
    from app.routers.analytics import _account_pool_kind
    from app.services.counted_accounts import user_excluded

    if user_excluded(acc):
        return False
    return _account_pool_kind({**acc, "status": "connected"}) == "spendable"


def _naive_utc(dt: Any) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    a = timeutil.as_utc(dt)
    return a.replace(tzinfo=None)


def connection_state(conn: dict | None, now: datetime, margin_hours: float,
                     tier_window: timedelta | None = TIER_WINDOW, sync_poll_hours: float = 4.0,
                     safety_net_hours: float = 0.0) -> str | None:
    """"sync_failed", "sync_overdue" or None for one connection doc (naive-UTC `now`).
    The window is the one the sync worker really uses (`_kind` "truelayer" takes the tier
    window as is; a Finexer consent also gets SYNC_POLL_HOURS and the webhook safety net)."""
    if not conn:
        return None
    last_synced = _naive_utc(conn.get("last_synced"))
    # A failure counts only once it has persisted: the error is older than the margin and no
    # sync has succeeded since (a success clears the stamp; last_synced is checked as well).
    # One transient failure just after a good sync never withholds the figure. No failure
    # count is stored, so only the age counts.
    err_at = _naive_utc(conn.get("last_sync_error_at"))
    if err_at is not None and err_at < now - timedelta(hours=margin_hours) and (last_synced is None or last_synced < err_at):
        return "sync_failed"
    if last_synced is None or tier_window is None:
        return None
    asked_at = now - timedelta(hours=margin_hours)
    if conn.get("_kind") == "truelayer":
        return "sync_overdue" if last_synced < asked_at - tier_window else None
    from app.services.finexer_webhooks import effective_poll_window

    fx = {"last_synced": last_synced, "last_webhook_at": _naive_utc(conn.get("last_webhook_at"))}
    window = effective_poll_window(tier_window, sync_poll_hours)
    if finexer_poll_due(fx, asked_at, window, safety_net_hours=safety_net_hours):
        return "sync_overdue"
    return None


def stale_accounts(accounts: list[dict], connections: dict[str, dict] | None = None,
                   margin_hours: float | None = None, tier_window: timedelta | None = TIER_WINDOW,
                   sync_poll_hours: float = 4.0, safety_net_hours: float = 0.0) -> list[dict]:
    """`[{id, name, reason, as_of}]` for each stale counted account, in input order.
    `connections` maps a connection id to its consent or connection doc."""
    if margin_hours is None:
        from app.core.config import STALE_SYNC_MARGIN_HOURS
        margin_hours = STALE_SYNC_MARGIN_HOURS
    connections = connections or {}
    now = timeutil.as_utc(timeutil.user_now()).replace(tzinfo=None)
    out: list[dict] = []
    for acc in accounts:
        if acc.get("_id") is None or not _is_bank_linked(acc) or not _counted_current(acc):
            continue
        reason: str | None = None
        conn = connections.get(str(acc.get("connection_id") or ""))
        if acc.get("status") == "expired":
            reason = "consent_expired"
        else:
            reason = connection_state(conn, now, margin_hours, tier_window, sync_poll_hours, safety_net_hours)
        if reason:
            ls = _naive_utc((conn or {}).get("last_synced"))
            out.append({
                "id": str(acc["_id"]),
                "name": acc.get("name") or "Account",
                "reason": reason,
                "as_of": ls.isoformat() + "Z" if ls else None,
            })
    return out


async def _real_cadence(uid: str) -> tuple[timedelta | None, float, float]:
    """The user's tier window and the runtime polling settings, as the sync worker reads
    them. Falls back to the default 3h30 / 4h / off if any lookup fails."""
    tier_window: timedelta | None = TIER_WINDOW
    sync_poll_hours, safety_net_hours = 4.0, 0.0
    try:
        from app.core.subscription import get_subscription
        from app.workers.sync_worker import _refresh_window

        sub = await get_subscription(uid)
        tier_window = _refresh_window(sub.limit("refresh"))
    except Exception:
        logger.exception("stale balances: cadence lookup failed, using the default window")
    try:
        from app.services import runtime_settings

        await runtime_settings.ensure_fresh()
        sync_poll_hours = float(runtime_settings.setting("SYNC_POLL_HOURS"))
        safety_net_hours = float(runtime_settings.setting("SYNC_WEBHOOK_SAFETY_NET_HOURS"))
    except Exception:
        logger.exception("stale balances: cadence lookup failed, using the default window")
    return tier_window, sync_poll_hours, safety_net_hours


async def stale_accounts_for(uid: str, accounts: list[dict]) -> list[dict]:
    """As `stale_accounts`, reading the connection docs of the accounts once."""
    from app.db.collections import connections_col, finexer_consents_col

    ids = sorted({str(a["connection_id"]) for a in accounts if a.get("connection_id")})
    conns: dict[str, dict] = {}
    if ids:
        proj = {"last_synced": 1, "last_webhook_at": 1, "last_sync_error_at": 1}
        for col, kind in ((finexer_consents_col, "finexer"), (connections_col, "truelayer")):
            async for d in col.find({"_id": {"$in": ids}, "user_id": uid}, proj):
                conns.setdefault(str(d["_id"]), {**d, "_kind": kind})
    tier_window, poll_h, net_h = await _real_cadence(uid)
    return stale_accounts(accounts, conns, tier_window=tier_window, sync_poll_hours=poll_h, safety_net_hours=net_h)
