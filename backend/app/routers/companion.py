"""Companion spine — today-engine router."""
import logging
from datetime import timedelta
from fastapi import APIRouter, Depends

from app.core.auth import current_user
from app.core import timeutil
from app.services import response_cache
from app.services.companion import compute_today_items, dismiss_item
from app.db.collections import needle_history_col, preferences_col
from app.services.pay_period import get_pay_period_for_date
from app.services.needle import (
    _credit_card_account_ids,
    _current_account_ids,
    _txns_for_period,
    _card_delta,
)

router = APIRouter(tags=["companion"])
log = logging.getLogger(__name__)


async def build_today_payload(uid: str, *, payday_preview: bool = False) -> dict:
    """The ONE definition of `GET /today`'s response body.

    G110 (2026-09-16): Home's Safe-to-Spend card names the best account to
    spend from, straight from the SAME `account_eligibility` snapshot
    `/today/cover-plan` already exposes to Settings (see that handler's
    own docstring) — a pure, non-mutating read `compute_today_items`
    already does on every call, so this adds no extra computation, only
    one more key on a response Home already fetches every load.

    G148 (2026-09-23) is why it lives in its own function instead of inline
    in the handler. `app.services.warmup._compute_today` had its OWN copy of
    this literal (`{"status": "ok", "items": items}`), written before G110
    and never updated, and the warm-up's copy is what gets persisted into
    the response cache after every sync. The handler returns a cache hit
    verbatim, so from the first warm-up after G110 shipped, Home was served
    a today payload with no `account_eligibility` in it and the spend-from
    rail silently vanished — verified live against Kevin's own user, whose
    persisted entry that morning had exactly the keys `items` and `status`
    while a live compute of the same engine returned 13 eligible accounts.

    Both call sites now build the payload here, the same reason
    `build_safe_to_spend_response` was extracted out of
    `app.routers.analytics` for `_compute_safe_to_spend` to share (see
    warmup.py's own docstring). Adding a key here reaches the warm-up by
    construction; there is no second literal that can drift from it.

    Deliberately does NOT read or write the response cache: the handler
    below owns that (and pins its version snapshot around it), and
    `warm_user` owns its own pinned write. A self-caching builder would
    give warm_user no way to stamp its own bumped version onto the entry.
    """
    account_eligibility: dict = {}
    items = await compute_today_items(
        uid, payday_preview=payday_preview, account_eligibility_out=account_eligibility,
    )
    # G436: every shown figure is an account's own Available, computed in
    # `compute_today_items` (`finalise_account_available`): no cap, no allocation.
    # Fail closed on the headline's own health, as before: if it cannot be read,
    # or is still syncing, the field is absent (the client says "not available");
    # if it is degraded the positive figures are held at zero, never shown as
    # spendable while a reserve could not be loaded.
    sts = await _cached_left_to_spend(uid)
    if sts is None:
        log.warning("spend-from: pooled left to spend unavailable for %s", uid)
        return {"status": "ok", "items": items, "account_eligibility": None}
    if sts.get("calculation_status") == "degraded":
        for entry in account_eligibility.values():
            if float(entry.get("spend_from_headroom") or 0.0) > 0:
                entry["spend_from_headroom"] = 0.0
                entry.pop("spend_from_requires_move", None)
    return {"status": "ok", "items": items, "account_eligibility": account_eligibility}


async def _cached_left_to_spend(uid: str) -> dict | None:
    """The cached Left to spend payload when it is readable and settled, else
    None. Used only for its health (syncing or unreadable: no per-account
    figures; degraded: positive figures held at zero). The figures themselves
    never come from it any more (G436)."""
    try:
        from app.routers.analytics import get_cached_safe_to_spend
        sts = await get_cached_safe_to_spend(uid)
    except Exception:
        return None
    if not isinstance(sts, dict) or sts.get("status") != "ok":
        return None
    if sts.get("calculation_status") == "syncing":
        return None
    if sts.get("safe_to_spend") is None:
        return None
    return sts


async def _pooled_safe_to_spend(uid: str) -> float | None:
    """The cached Left to spend headline, or None when unknown (unreadable or
    still syncing). A `degraded` result is already clamped to 0 or below."""
    sts = await _cached_left_to_spend(uid)
    if sts is None:
        return None
    try:
        return float(sts["safe_to_spend"])
    except (TypeError, ValueError):
        return None


@router.get("/today")
async def get_today(payday_preview: int = 0, user: dict = Depends(current_user)):
    uid = user["email"]
    preview = bool(payday_preview)
    # Mongo-backed response cache (6h safety bound; exact invalidation via
    # the per-user data version, plus a response SHAPE version so a payload
    # built by code that emitted different fields is a miss rather than a
    # silently-truncated hit — see app/services/response_cache.py).
    # Invalidated on dismiss and after sync. Preview requests never read
    # from or write to it — they're a one-off design/QA look at the Payday
    # Plan card, not the live today-state.
    if not preview:
        cached = await response_cache.aget("today", uid)
        if cached is not None:
            return await _with_overspending(cached, uid)
    # The response version describes this build, so acquire it before the
    # builder's reads.  An unavailable version is not represented as zero.
    v = await response_cache.strict_snapshot(uid)
    payload = await build_today_payload(uid, payday_preview=preview)
    if not preview and v is not None and payload.get("account_eligibility") is not None:
        await response_cache.aput("today", uid, payload, version=v)
    return await _with_overspending(response_cache.with_data_version(payload, v), uid)


async def _with_overspending(payload, uid: str):
    """G493: the stored overspending result for Home, read from the stored doc
    only (never computed on load, H145; null when none). Added to a copy,
    outside the response cache, so an acknowledgement shows at once."""
    if not isinstance(payload, dict):
        return payload
    from app.services.overspending_moments import closed_period_observation, read_overspending_moment
    moment = await read_overspending_moment(uid)
    # Enrich the existing close invitation, outside the cached payload. History
    # is stored at sync; no closed-period calculation is done on a page load.
    items = []
    for item in payload.get("items") or []:
        observation = None
        if item.get("type") == "needle":
            observation = closed_period_observation(moment, str(item.get("id", "")).removeprefix("needle:"))
        items.append({**item, "body": observation} if observation else item)
    return {**payload, "items": items, "overspending": moment}


COVER_PLAN_CACHE = "cover_plan"


async def build_cover_plan_payload(uid: str) -> dict:
    """The ONE definition of `GET /today/cover-plan`'s body (shared with
    `app.services.warmup`). Read-only: persist=False. Does not touch the
    response cache; callers own the version-pinned write."""
    account_eligibility: dict = {}
    items = await compute_today_items(
        uid=uid, persist=False, account_eligibility_out=account_eligibility,
    )
    return {
        "status": "ok",
        "items": [item for item in items if item.get("type") == "move"],
        "account_eligibility": account_eligibility,
    }


@router.get("/today/cover-plan")
async def get_cover_plan(user: dict = Depends(current_user)):
    """Return the current cover-plan cards without advancing Home state.

    Settings uses this after a source exclusion changes. The companion
    engine's read-only mode preserves the exact source finder and returned
    route while preventing item lifecycle updates and one-time celebration
    stamps from being consumed outside Home.

    `account_eligibility` (G50, 2026-09-12): `{account_id: {"short": bool,
    "headroom": float}}` for every account the source finder could ever
    consider, straight from `compute_today_items`'s own headroom
    computation (`_account_headroom`) — not reconstructed from whatever
    move cards happen to be active this request. Settings uses this to
    show the Skipped state for an account that has no spare headroom even
    when no live move card names it. Read-only: the out-param is filled
    in memory only, nothing is written.
    """
    uid = user["email"]
    # E17: same version-pinned aget/aput contract as GET /today (snapshot
    # BEFORE the compute, aput pinned to it). Not shared with the `today`
    # entry: that one is computed with persist=True and capped to the pooled
    # Safe to Spend, this one is read-only and uncapped, so the two bodies
    # differ and each gets its own entry. No query parameters.
    cached = await response_cache.aget(COVER_PLAN_CACHE, uid)
    if cached is not None:
        return cached
    v = await response_cache.snapshot(uid)
    payload = await build_cover_plan_payload(uid)
    await response_cache.aput(COVER_PLAN_CACHE, uid, payload, version=v)
    return payload


@router.post("/today/dismiss")
async def dismiss_today_item(body: dict, user: dict = Depends(current_user)):
    uid = user["email"]
    item_id = (body.get("item_id") or "").strip()
    if not item_id:
        from fastapi import HTTPException
        raise HTTPException(400, "item_id required")
    await dismiss_item(uid, item_id)
    response_cache.invalidate(uid, "today")
    response_cache.invalidate(uid, COVER_PLAN_CACHE)
    return {"ok": True}


@router.get("/needle/summary")
async def needle_summary(user: dict = Depends(current_user)):
    uid = user["email"]

    # 1. Most recent closed needle doc
    last_closed_list = await needle_history_col.find(
        {"uid": uid}
    ).sort("period_end", -1).limit(1).to_list(1)
    last_closed = last_closed_list[0] if last_closed_list else None

    # 2. Current open pay period
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    pay_cfg = prefs.get("pay_period_config", {"type": "calendar_month"})
    today = timeutil.user_today()
    start, end = get_pay_period_for_date(today, pay_cfg)

    # 3. Card delta so far this period
    cc_ids = await _credit_card_account_ids(uid)
    cc_txns = await _txns_for_period(uid, start, today, cc_ids) if cc_ids else []
    delta = _card_delta(cc_txns)

    # 4. Cash now — live balances across current accounts
    current_accs = await _current_account_ids(uid)
    cash_now = sum(
        float(a.get("balance") or a.get("current_balance") or a.get("available_balance") or 0)
        for a in current_accs
    )

    # 5. Days to payday
    days_to_payday = ((end + timedelta(days=1)) - today).days
    days_into_period = (today - start).days + 1

    return {
        "status": "ok",
        "last_closed": last_closed,
        "current": {
            "card_delta_so_far": round(delta, 2),
            "cash_now": round(cash_now, 2),
            "days_to_payday": days_to_payday,
            "days_into_period": days_into_period,
        },
    }
