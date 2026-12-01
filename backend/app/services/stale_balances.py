"""G506: which counted accounts have a balance Left to spend cannot trust.

Finexer hands back the last synced balance without complaint when a consent is
expired or the bank has not refreshed, so the engine has to ask. Per account,
counted current accounts only (GBP, not a card, not savings, not turned off by
the user). Bank-linked accounts only: offline, manual and statement accounts
carry no bank timestamps and are never flagged.

An account is stale when:
  - consent_expired: its status is "expired" (the one test `connection_ended`
    uses; sync, the consent webhooks and the A189 sweep set it), or
  - balance_old: `balance_as_of` (our own read time) is older than the limit, or
  - bank_sync_old: `bank_synced_to` (the bank's own as-of) is older than the limit.
The older timestamp wins, so a fresh read cannot hide an old bank sync. A missing
timestamp is ignored, so a legacy row is never flagged forever.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.core import timeutil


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


def stale_accounts(accounts: list[dict], limit_hours: float | None = None) -> list[dict]:
    """`[{id, name, reason, as_of}]` for each stale counted account, in input order."""
    if limit_hours is None:
        from app.core.config import STALE_BALANCE_HOURS
        limit_hours = STALE_BALANCE_HOURS
    now = timeutil.user_now()
    cutoff = now - timedelta(hours=limit_hours)
    out: list[dict] = []
    for acc in accounts:
        if acc.get("_id") is None or not _is_bank_linked(acc) or not _counted_current(acc):
            continue
        reason: str | None = None
        as_of: Any = None
        if acc.get("status") == "expired":
            reason = "consent_expired"
        else:
            candidates = []
            for key, why in (("balance_as_of", "balance_old"), ("bank_synced_to", "bank_sync_old")):
                v = acc.get(key)
                if isinstance(v, datetime):
                    candidates.append((timeutil.as_utc(v), why))
            if candidates:
                oldest, why = min(candidates, key=lambda c: c[0])
                if oldest < cutoff:
                    reason, as_of = why, oldest
        if reason:
            out.append({
                "id": str(acc["_id"]),
                "name": acc.get("name") or "Account",
                "reason": reason,
                "as_of": as_of.isoformat() if as_of else None,
            })
    return out
