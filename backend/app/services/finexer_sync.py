"""Finexer open-banking sync — HTTP Basic auth, consent-based flow."""
import asyncio
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.services.account_kinds import finexer_account_kind
from app.services.finexer_coverage import is_balance_only, is_pot_account
from app.services.sync_freshness import (
    begin_first_sync, complete_first_sync, fail_first_sync,
    mark_first_sync_computing, sync_error_code, sync_in_progress,
)

logger = logging.getLogger(__name__)

from app.core.config import (
    FINEXER_API_KEY, FINEXER_API_URL, FINEXER_RETURN_URL, FINEXER_PROVIDERS_TTL_HOURS,
)
from app.db.collections import (
    finexer_consents_col, finexer_customers_col, finexer_providers_col,
    accounts_col, transactions_col,
)
from app.db.scoped import include_duplicates
from app.services.categorisation import rule_categorise_directed, user_identity, is_own_transfer, canonical_merchant_key
from app.services import looks_paid, txn_dedupe
from app.services.notifications import notify_after_sync
from app.services.pending_transactions import (
    drop_handed_over, remove_handed_over_pending, replace_pending_for_account,
)
from app.services.own_account_transfers import (
    counterparty_category, counterparty_key, load_own_account_index, resolve_own_account,
    normalise_account_number, normalise_sort_code,
)
from app.services.derived_caches import TXN_MATERIAL_PROJECTION, mark_stale, txn_materially_changed
from pymongo import ReturnDocument


def _client() -> httpx.AsyncClient:
    """Authenticated Finexer HTTP client (HTTP Basic: key as username, empty password)."""
    return httpx.AsyncClient(
        base_url=FINEXER_API_URL,
        auth=(FINEXER_API_KEY, ""),
        timeout=30,
    )


def _request_id(resp) -> Optional[str]:
    """Finexer's `fx-request-id` response header, for support tickets. Masked
    to [redacted] only when it looks like a key or token (the same shapes
    `_scrub_reason` removes); an ordinary request id is logged as is."""
    try:
        raw = resp.headers.get("fx-request-id")
    except Exception:
        return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    value = raw.strip()[:120]
    if (FINEXER_API_KEY and FINEXER_API_KEY in value) or _SCRUB_SECRET.search(value):
        return "[redacted]"
    return value


def log_finexer_error(resp, where: str) -> None:
    """One warning line for a failed Finexer call: where, status and the
    fx-request-id header. Never the body (see `_scrub_reason` for that) and
    never raises."""
    try:
        status = resp.status_code
        logger.warning("Finexer error on %s: status=%s fx-request-id=%s", where, status, _request_id(resp))
    except Exception:
        pass


# E2: Finexer's documented rate limit is unknown (see DEPLOY.md's "Railway
# Pro and replicas (E2)" section), so a real 429 is the ground truth. Rather
# than fail a whole sync the first time the API pushes back, this backs off
# and retries a bounded number of times before giving up on just that GET.
_MAX_429_RETRIES = 3
# Cap on how long any single sleep (whether honouring Finexer's own
# Retry-After header or our own backoff) is allowed to run — a huge or
# malformed Retry-After value must not stall a worker job anywhere near its
# 600s job_timeout (app.workers.sync_worker.WorkerSettings).
_MAX_RETRY_AFTER_SECONDS = 30.0


async def _get(
    client: httpx.AsyncClient,
    url: str,
    params: Optional[dict] = None,
    *,
    counter: Optional[dict] = None,
) -> httpx.Response:
    """GET through Finexer's rate limit.

    Counts every attempt (including retries) in `counter["requests"]` and
    every 429 seen in `counter["429s"]`, when a counter dict is passed, so
    the real per-sync request volume becomes visible (see
    sync_finexer_consent's `last_sync_requests`/`last_sync_429s` and
    GET /admin/sync-stats). `counter` is optional so callers outside a sync
    (e.g. the standalone /finexer/providers route) can skip it.

    On a 429, sleeps for the response's `Retry-After` header (falling back
    to exponential backoff if absent/unparseable, both capped at
    `_MAX_RETRY_AFTER_SECONDS`) and retries, up to `_MAX_429_RETRIES` times.
    If still 429 after the last retry, gives up and returns that response —
    the caller's existing non-200 handling takes it from there; this
    function only logs the retry/give-up, not the final failure.
    """
    attempt = 0
    resp: httpx.Response
    while True:
        if counter is not None:
            counter["requests"] = counter.get("requests", 0) + 1
        resp = await client.get(url, params=params)
        # A167: per-day API-call counter (before/after measurement).
        from app.services.finexer_webhooks import bump_daily_counters
        await bump_daily_counters(requests=1, rate_limited=1 if resp.status_code == 429 else 0)
        if isinstance(resp.status_code, int) and resp.status_code >= 400:
            log_finexer_error(resp, f"GET {url.split('?')[0]}")
        if resp.status_code != 429:
            return resp
        if counter is not None:
            counter["429s"] = counter.get("429s", 0) + 1
        attempt += 1
        if attempt > _MAX_429_RETRIES:
            logger.warning(
                "Finexer 429 on %s: giving up after %d retries", url, _MAX_429_RETRIES,
            )
            return resp
        retry_after = resp.headers.get("Retry-After")
        try:
            sleep_s = float(retry_after) if retry_after is not None else float(2 ** attempt)
        except (TypeError, ValueError):
            sleep_s = float(2 ** attempt)
        sleep_s = max(0.0, min(sleep_s, _MAX_RETRY_AFTER_SECONDS))
        logger.warning(
            "Finexer 429 on %s: retrying in %.1fs (attempt %d/%d)",
            url, sleep_s, attempt, _MAX_429_RETRIES,
        )
        await asyncio.sleep(sleep_s)


# ── A176: Bank Account Sync (ask Finexer to refresh from the bank) ──────────
#
# Contract known only from Kevin's reading of Finexer's API reference on
# 2026-10-31 (the reference sits behind the dashboard login, and the discovery
# GET with the key available on this host was refused with HTTP 401, so the
# real field names are NOT yet confirmed against a live response):
#   POST /bank_accounts/{id}/sync   triggers a sync with the bank. Short periods
#                                   finish at once (status "idle", synced_from
#                                   and synced_to updated); long ones return
#                                   "running" and are polled with
#   GET  /bank_accounts/{id}/sync   until "idle".
#   One POST per bank account per 60 minutes, else HTTP 429.
# The reconcile cron and webhook-driven syncs never POST (Finexer's automatic
# sync and the bank_account.synced webhook cover them, and the PSD2 four a day
# unattended limit must not be spent there). Only a user-present refresh and
# the first sync after connect do.
BANK_SYNC_MIN_GAP = timedelta(minutes=60)
# Bounded backoff while a sync reads "running": 2 + 4 + 8 + 16 = 30 seconds.
BANK_SYNC_POLL_DELAYS: tuple = (2.0, 4.0, 8.0, 16.0)
# Overall wait across one consent so many accounts cannot stall a request.
BANK_SYNC_CONSENT_BUDGET_S = 60.0

# All A176 assumptions are listed in one place for Kevin to confirm:
# docs/ops/FINEXER_TRANSACTIONS.md, "A176 assumptions to confirm".
#
# ASSUMPTION (confirm against the dashboard reference): the transactions
# endpoint's event filter is a query parameter with this name, taking the
# bank_account.synced event id. Off by default: the full walk stays the path
# until both the name and the webhook payload shape are confirmed.
TXN_EVENT_FILTER_PARAM = "event"
USE_TXN_EVENT_FILTER = False
# More pending rows than this for one account means the filter was ignored.
PENDING_MAX_ROWS = 200

_auto_sync_warned = False


def _utcnow() -> datetime:
    return datetime.utcnow()  # naive-ok: matches last_synced convention


async def _post(
    client: httpx.AsyncClient,
    url: str,
    data: Optional[dict] = None,
    *,
    counter: Optional[dict] = None,
) -> httpx.Response:
    """POST through the same counters as `_get`, with NO retry on 429.

    For the bank sync a 429 means the per-account hourly limit, so waiting
    seconds would not help: the caller records it and moves on."""
    if counter is not None:
        counter["requests"] = counter.get("requests", 0) + 1
    resp = await client.post(url, data=data)
    from app.services.finexer_webhooks import bump_daily_counters
    limited = resp.status_code == 429
    await bump_daily_counters(requests=1, rate_limited=1 if limited else 0)
    if limited and counter is not None:
        counter["429s"] = counter.get("429s", 0) + 1
    if isinstance(resp.status_code, int) and resp.status_code >= 400:
        log_finexer_error(resp, f"POST {url.split('?')[0]}")
    return resp


def _retry_after_delta(resp: httpx.Response) -> timedelta:
    """Retry-After (seconds) as a delta, capped at the 60-minute rule; the
    full hour when absent or unparseable."""
    try:
        secs = float(resp.headers.get("Retry-After"))
        return min(max(timedelta(seconds=secs), timedelta(0)), BANK_SYNC_MIN_GAP)
    except (TypeError, ValueError):
        return BANK_SYNC_MIN_GAP


# A184: the LOCAL account id stays stable across a reconnect. A Finexer bank
# account id is new for every consent, but `fingerprint` identifies the same
# underlying account across consents. An account doc's `_id` is the local id
# every reference in the app points at (transactions, commitments, allocations,
# learned transfers, income streams, confirmations); `finexer_account_id` is
# the id Finexer knows it by NOW. Every Finexer API call for an account uses
# `finexer_remote_id(doc)`; every local read and write uses `doc["_id"]`.
FINGERPRINT_RE = re.compile(r"^[A-Za-z0-9]{24}$")
try:
    RECONNECT_DEDUPE_DAYS = int(os.getenv("FINEXER_RECONNECT_DEDUPE_DAYS", "90"))
except ValueError:
    RECONNECT_DEDUPE_DAYS = 90
DEDUPE_SKIPPED_CAP = 5000
# The overlap window should follow A182's `retro_date` (days of history asked
# for, at least 90) once that lands: max(90, days back to retro_date).


def finexer_remote_id(doc: dict) -> str:
    """The id Finexer knows this account by: `finexer_account_id` when the doc
    was re-keyed onto a later consent, else the local `_id` (every account
    created before A184, and every first connect)."""
    return doc.get("finexer_account_id") or doc["_id"]


def _clean_fingerprint(value) -> Optional[str]:
    return value if isinstance(value, str) and FINGERPRINT_RE.match(value) else None


async def resolve_local_account(
    user_id: str, finexer_id: str, fingerprint: Optional[str], finexer_class: Optional[str] = None,
) -> Optional[dict]:
    """The existing account doc of THIS user that `finexer_id` (with its
    `fingerprint`) belongs to, or None for a genuinely new account.

    Matching is by fingerprint first, across every consent the user ever had
    (connected, expired or revoked), and never across users. Several docs
    sharing one fingerprint prefer the one already on this Finexer id, then the
    most recently synced; the ambiguity is logged without ids."""
    if fingerprint:
        cands = [d async for d in accounts_col.find({"user_id": user_id, "fingerprint": fingerprint})]
        if finexer_class:
            # A cheap guard: a fingerprint match whose stored class differs
            # from the incoming one (both set) is refused, a new doc is made.
            kept = [d for d in cands if not d.get("finexer_class") or d["finexer_class"] == finexer_class]
            if len(kept) != len(cands):
                logger.warning("Finexer: refused a fingerprint match with a different account class")
                if not kept:
                    return None
            cands = kept
        if cands:
            if len(cands) > 1:
                logger.warning(
                    "Finexer: %d accounts share one fingerprint for a user; using the one on this "
                    "bank account id, else the most recently synced", len(cands),
                )
                for d in cands:
                    if finexer_remote_id(d) == finexer_id or d["_id"] == finexer_id:
                        return d
                return max(cands, key=lambda d: d.get("updated_at") or datetime.min)
            return cands[0]
    by_remote = await accounts_col.find_one({"user_id": user_id, "finexer_account_id": finexer_id})
    if by_remote:
        return by_remote
    direct = await accounts_col.find_one({"_id": finexer_id})
    if direct and direct.get("user_id") == user_id:
        return direct
    return None


def _sync_object(body) -> dict:
    """The sync object, tolerating a `data` envelope (shape unconfirmed)."""
    if isinstance(body, dict) and isinstance(body.get("data"), dict) and "status" not in body:
        return body["data"]
    return body if isinstance(body, dict) else {}


def _sync_fields(obj: dict, requested_at: Optional[datetime] = None) -> dict:
    """Account-doc `$set` fields from a sync object: the bank's own as-of
    window (synced_from/synced_to) and the status word. `requested_at` is our
    own naive-UTC request stamp for the future-clamp check (default: now)."""
    fields: dict = {}
    status = obj.get("status")
    if isinstance(status, str) and status:
        fields["bank_sync_status"] = status[:40]
    _log_timestamp_shape("synced_to", obj.get("synced_to"))
    frm = parse_finexer_timestamp(obj.get("synced_from"))
    to = parse_finexer_timestamp(obj.get("synced_to"))
    if to is not None:
        _check_not_in_future("synced_to", to, obj.get("synced_to"), requested_at)
    if frm:
        fields["bank_synced_from"] = frm
    if to:
        fields["bank_synced_to"] = to
    return fields


async def _write_account_fields(account_id: str, set_fields: dict, unset_fields: Optional[dict] = None) -> None:
    """Best effort, no upsert (the account doc may not exist yet on the very
    first sync: the caller merges the same fields into its own upsert)."""
    update: dict = {}
    if set_fields:
        update["$set"] = set_fields
    if unset_fields:
        update["$unset"] = unset_fields
    if not update:
        return
    try:
        await accounts_col.update_one({"_id": account_id}, update)
    except Exception:
        logger.exception("Finexer bank sync field write failed for %s", account_id)


def bank_sync_next_allowed(doc: Optional[dict], now: Optional[datetime] = None) -> Optional[datetime]:
    """A179: when the stored 60-minute rule next allows a POST /sync for this
    account doc (naive UTC), or None when one is allowed now. The single
    source for `trigger_bank_sync` and the per-account refresh route."""
    now = now or _utcnow()
    doc = doc or {}
    last = doc.get("bank_sync_requested_at")
    nxt = doc.get("bank_sync_next_at")
    next_at = None
    if isinstance(last, datetime) and now - last < BANK_SYNC_MIN_GAP:
        next_at = last + BANK_SYNC_MIN_GAP
    if isinstance(nxt, datetime) and nxt > now and (next_at is None or nxt > next_at):
        next_at = nxt
    return next_at


async def trigger_bank_sync(
    client: httpx.AsyncClient,
    account_id: str,
    counter: Optional[dict] = None,
    *,
    now: Optional[datetime] = None,
    finexer_id: Optional[str] = None,
) -> dict:
    """POST /bank_accounts/{id}/sync, honouring the 60-minute rule locally.

    Never raises for Finexer's answer and never surfaces a raw 429. Returns
    {"outcome": "requested" | "skipped_local" | "rate_limited" | "error",
     "status": <sync status or None>, "next_request_at": <naive UTC or None>,
     "set": <fields written, for the caller's own upsert>,
     "unset": <fields cleared>}."""
    now = now or _utcnow()
    try:
        doc = await accounts_col.find_one(
            {"_id": account_id}, {"bank_sync_requested_at": 1, "bank_sync_next_at": 1},
        ) or {}
    except Exception:
        doc = {}
    next_at = bank_sync_next_allowed(doc, now)
    if next_at is not None:
        return {"outcome": "skipped_local", "status": None, "next_request_at": next_at, "set": {}, "unset": {}}

    try:
        resp = await _post(client, f"/bank_accounts/{finexer_id or account_id}/sync", counter=counter)
    except httpx.HTTPError:
        logger.warning("Finexer POST bank sync transport error for %s", account_id)
        sets = {"bank_sync_error": "request_failed", "bank_sync_error_at": now}
        await _write_account_fields(account_id, sets)
        return {"outcome": "error", "status": None, "next_request_at": None, "set": sets, "unset": {}}

    if resp.status_code == 429:
        next_at = now + _retry_after_delta(resp)
        sets = {
            "bank_sync_last_429_at": now, "bank_sync_error": "rate_limited",
            "bank_sync_error_at": now, "bank_sync_next_at": next_at,
        }
        logger.info("Finexer bank sync rate limited for an account; next request possible later")
        await _write_account_fields(account_id, sets)
        return {"outcome": "rate_limited", "status": None, "next_request_at": next_at, "set": sets, "unset": {}}

    if resp.status_code not in (200, 201, 202):
        logger.warning("Finexer POST bank sync failed for %s: HTTP %s", account_id, resp.status_code)
        sets = {"bank_sync_error": f"http_{resp.status_code}", "bank_sync_error_at": now}
        await _write_account_fields(account_id, sets)
        return {"outcome": "error", "status": None, "next_request_at": None, "set": sets, "unset": {}}

    try:
        obj = _sync_object(resp.json())
    except ValueError:
        obj = {}
    sets = {
        "bank_sync_requested_at": now,
        "bank_sync_next_at": now + BANK_SYNC_MIN_GAP,
        **_sync_fields(obj),
    }
    unsets = {"bank_sync_error": "", "bank_sync_error_at": ""}
    await _write_account_fields(account_id, sets, unsets)
    return {
        "outcome": "requested", "status": sets.get("bank_sync_status"),
        "next_request_at": None, "set": sets, "unset": unsets,
    }


async def read_bank_sync(
    client: httpx.AsyncClient,
    account_id: str,
    counter: Optional[dict] = None,
    *,
    finexer_id: Optional[str] = None,
) -> Optional[dict]:
    """GET /bank_accounts/{id}/sync and store its status and as-of window.
    Returns the `$set` fields written, or None when the read failed."""
    try:
        resp = await _get(client, f"/bank_accounts/{finexer_id or account_id}/sync", counter=counter)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        logger.warning("Finexer GET bank sync failed for %s: HTTP %s", account_id, resp.status_code)
        return None
    try:
        obj = _sync_object(resp.json())
    except ValueError:
        return None
    fields = _sync_fields(obj)
    await _write_account_fields(account_id, fields)
    return fields


async def wait_bank_sync_idle(
    client: httpx.AsyncClient,
    account_id: str,
    counter: Optional[dict],
    result: dict,
    *,
    budget: Optional[dict] = None,
    sleep=None,
    finexer_id: Optional[str] = None,
) -> dict:
    """Poll GET /sync with bounded backoff while `result["status"]` reads
    running. Returns when idle, when the bound or the consent-wide budget is
    hit, or when a read fails: the caller fetches anyway and the
    bank_account.synced webhook delivers the rest. `result["set"]` collects
    every field written."""
    sleep = sleep or asyncio.sleep
    status = (result.get("status") or "").lower()
    for delay in BANK_SYNC_POLL_DELAYS:
        if status != "running":
            break
        if budget is not None:
            if budget.get("remaining", 0) < delay:
                break
            budget["remaining"] = budget["remaining"] - delay
        await sleep(delay)
        fields = await read_bank_sync(client, account_id, counter, finexer_id=finexer_id)
        if fields is None:
            break
        result["set"].update(fields)
        status = (fields.get("bank_sync_status") or "").lower()
    result["status"] = status or result.get("status")
    return result


async def request_and_wait_bank_sync(
    client: httpx.AsyncClient,
    account_id: str,
    counter: Optional[dict] = None,
    *,
    budget: Optional[dict] = None,
    sleep=None,
    finexer_id: Optional[str] = None,
) -> dict:
    """Trigger a bank sync and poll until idle (see `wait_bank_sync_idle`)."""
    result = await trigger_bank_sync(client, account_id, counter, finexer_id=finexer_id)
    if result["outcome"] != "requested":
        return result
    return await wait_bank_sync_idle(
        client, account_id, counter, result, budget=budget, sleep=sleep, finexer_id=finexer_id,
    )


def _echoes_interval(obj: dict, hours: int) -> bool:
    try:
        return int(obj.get("auto_sync_interval")) == hours
    except (TypeError, ValueError):
        return False


def _looks_like_sync_object(obj: dict) -> bool:
    return str(obj.get("status") or "").strip().lower() in ("idle", "running")


# A185: the ONE definition of "this account still needs its automatic sync
# set": it carries neither bank_auto_sync_hours (Finexer echoed it) nor
# bank_auto_sync_refused_at (Finexer refused the setter). The sync pass and the
# A176 backfill script both select with this, so the two always agree.
# A185 review: a setter response that does not echo the interval is stamped
# (bank_auto_sync_requested_at) and not retried for this long.
AUTO_SYNC_NO_ECHO_RETRY = timedelta(hours=24)
AUTO_SYNC_MISSING_QUERY: dict = {
    "bank_auto_sync_hours": {"$exists": False},
    "bank_auto_sync_refused_at": {"$exists": False},
}


def account_needs_auto_sync(doc: Optional[dict], now: Optional[datetime] = None) -> bool:
    """A185: True for an account doc with neither bank_auto_sync_hours nor
    bank_auto_sync_refused_at (a missing doc is a new account, so True), and
    no no-echo attempt within AUTO_SYNC_NO_ECHO_RETRY. Mirrors
    AUTO_SYNC_MISSING_QUERY plus the no-echo window."""
    doc = doc or {}
    if "bank_auto_sync_hours" in doc or "bank_auto_sync_refused_at" in doc:
        return False
    last = doc.get("bank_auto_sync_requested_at")
    if isinstance(last, datetime) and (now or _utcnow()) - last < AUTO_SYNC_NO_ECHO_RETRY:
        return False
    return True


def auto_sync_blocked_until(doc: Optional[dict], now: datetime) -> Optional[datetime]:
    """A185: the stored 60-minute rule for the setter, shared with the backfill
    script. Returns when the setter may next POST for this doc (naive UTC), or
    None when it may go now. An account asked or refused within the hour, or
    with a stored next-request time still ahead, is blocked."""
    doc = doc or {}
    until = None
    for key in ("bank_sync_requested_at", "bank_auto_sync_refused_at"):
        last = doc.get(key)
        if isinstance(last, datetime) and now - last < BANK_SYNC_MIN_GAP:
            cand = last + BANK_SYNC_MIN_GAP
            until = cand if until is None or cand > until else until
    noecho = doc.get("bank_auto_sync_requested_at")
    if isinstance(noecho, datetime) and now - noecho < AUTO_SYNC_NO_ECHO_RETRY:
        cand = noecho + AUTO_SYNC_NO_ECHO_RETRY
        until = cand if until is None or cand > until else until
    nxt = doc.get("bank_sync_next_at")
    if isinstance(nxt, datetime) and nxt > now and (until is None or nxt > until):
        until = nxt
    return until


async def ensure_auto_sync(
    client: httpx.AsyncClient,
    account_id: str,
    hours: int,
    counter: Optional[dict] = None,
    *,
    now: Optional[datetime] = None,
    finexer_id: Optional[str] = None,
) -> dict:
    """Set the account's automatic sync interval (hours, 1 to 720).

    ASSUMPTION, to confirm against the dashboard reference: the note says the
    sync object carries auto_sync_interval (hours, null disables) but not the
    verb or body that sets it. This sends POST /bank_accounts/{id}/sync with
    the form field auto_sync_interval. That POST may ALSO trigger a bank sync,
    so the response is read to tell the cases apart:
      - it echoes auto_sync_interval: bank_auto_sync_hours is recorded (and
        only then, never on a bare 2xx);
      - it looks like a sync object (status idle or running): it also
        triggered a sync, so bank_sync_requested_at and the as-of window are
        stamped from it and the caller skips its own manual trigger;
      - 429: recorded like any other bank sync 429.
    The same 60-minute rule as the manual trigger applies (a skip inside the
    hour is logged at debug). A 4xx stamps bank_auto_sync_refused_at, is logged
    once per process and tolerated, and a failure never fails the sync.
    `hours` of 0 means off here and nothing is sent.

    Returns {"ok": bool (the interval was echoed), "triggered": bool (the
    response was a sync object), "outcome": str, "status": str | None,
    "set": fields written, for the caller's own upsert}."""
    global _auto_sync_warned
    now = now or _utcnow()
    res: dict = {"ok": False, "triggered": False, "outcome": "skipped", "status": None, "set": {}}
    if not isinstance(hours, int) or isinstance(hours, bool) or hours < 1 or hours > 720:
        return res
    try:
        doc = await accounts_col.find_one(
            {"_id": account_id},
            {"bank_sync_requested_at": 1, "bank_sync_next_at": 1, "bank_auto_sync_refused_at": 1,
             "bank_auto_sync_requested_at": 1},
        ) or {}
    except Exception:
        doc = {}
    if auto_sync_blocked_until(doc, now) is not None:
        logger.debug("Finexer auto sync setter skipped: inside the 60-minute rule")
        res["outcome"] = "skipped_local"
        return res
    try:
        resp = await _post(
            client, f"/bank_accounts/{finexer_id or account_id}/sync",
            data={"auto_sync_interval": str(hours)}, counter=counter,
        )
    except httpx.HTTPError:
        logger.warning("Finexer auto sync request transport error")
        res["outcome"] = "error"
        return res
    if resp.status_code == 429:
        sets = {
            "bank_sync_last_429_at": now, "bank_sync_error": "rate_limited",
            "bank_sync_error_at": now, "bank_sync_next_at": now + _retry_after_delta(resp),
        }
        await _write_account_fields(account_id, sets)
        res.update(outcome="rate_limited", set=sets)
        return res
    if not (200 <= resp.status_code < 300):
        sets = {"bank_auto_sync_refused_at": now}
        await _write_account_fields(account_id, sets)
        res.update(outcome="refused", set=sets)
        if not _auto_sync_warned:
            _auto_sync_warned = True
            logger.warning(
                "Finexer refused the auto_sync_interval request (HTTP %s); the verb or body is an "
                "unconfirmed assumption. Continuing without it.", resp.status_code,
            )
        return res
    try:
        obj = _sync_object(resp.json())
    except ValueError:
        obj = {}
    sets: dict = {}
    unsets: dict = {}
    if _echoes_interval(obj, hours):
        sets["bank_auto_sync_hours"] = hours
        res["ok"] = True
    else:
        # No echo (bare 2xx or a different interval): stamp it so the account
        # is not re-POSTed on every pass; retried after AUTO_SYNC_NO_ECHO_RETRY.
        sets["bank_auto_sync_requested_at"] = now
    if _looks_like_sync_object(obj):
        sets.update({"bank_sync_requested_at": now, "bank_sync_next_at": now + BANK_SYNC_MIN_GAP, **_sync_fields(obj)})
        unsets = {"bank_sync_error": "", "bank_sync_error_at": ""}
        res["triggered"] = True
        res["status"] = sets.get("bank_sync_status")
    res["outcome"] = "accepted" if (res["ok"] or res["triggered"]) else "no_echo"
    res["set"] = sets
    await _write_account_fields(account_id, sets, unsets)
    return res


# H19: the provider list is effectively static reference data (the banks
# Finexer supports), so re-walking every /providers page on every consent
# sync is pure waste against the same per-minute request budget E2's
# RECONCILE_MAX_PER_MINUTE is sized against. Two layers on top of the live
# walk, both optional (a cache problem must never break a sync — same
# doctrine as app.services.response_cache / app.core.allowlist):
#   - Mongo (`finexer_providers_col`), one doc, shared by every process
#     (API + worker) and surviving restarts.
#   - An in-process memo on top, so a worker process syncing many consents
#     back to back doesn't even re-read Mongo for each one.
_PROVIDERS_MAX_TIME_MS = 3000
_providers_memo: Optional[dict] = None  # {"providers": [...], "fetched_at": datetime}


def provider_health(value) -> str:
    """A183: Finexer's provider health as one of operational, degraded, down.
    An absent or unrecognised value reads as operational: a bank is only
    flagged when Finexer says so."""
    v = str(value or "").strip().lower()
    if v in ("degraded", "down"):
        return v
    if v in ("unavailable", "outage", "offline", "major_outage"):
        return "down"
    if v in ("partial_outage", "partial", "issues", "impaired"):
        return "degraded"
    return "operational"


_HEALTH_TTL_SECONDS = 600  # A183: provider health refreshes far faster than the 24h list
_health_memo: Optional[dict] = None  # {"map": {id: status}, "at": monotonic seconds}


async def provider_health_map(counter: Optional[dict] = None) -> dict:
    """A183: provider id -> health_status, re-read from GET /providers at most
    every 10 minutes (health only; the 24h list cache is untouched). A failed
    read serves the last map, or {} when there is none, never an error."""
    global _health_memo
    now = time.monotonic()
    if _health_memo is not None and now - _health_memo["at"] < _HEALTH_TTL_SECONDS:
        return dict(_health_memo["map"])
    fresh: dict = {}
    ok = True
    try:
        async with _client() as client:
            offset = 0
            while True:
                r = await _get(client, "/providers", params={"offset": offset}, counter=counter)
                if r.status_code != 200:
                    ok = False
                    break
                data = r.json()
                items = data.get("data") or []
                if items and offset == 0 and isinstance(items[0], dict):
                    # A186: key names only, never values, so production shows whether
                    # GET /providers already exposes account type support.
                    logger.info("Finexer GET /providers item keys: %s",
                                sorted(str(k)[:30] for k in items[0].keys())[:40])
                for p in items:
                    if p.get("id"):
                        fresh[p["id"]] = provider_health(p.get("health_status"))
                if not (data.get("paging") or {}).get("next") or not items:
                    break
                offset += len(items)
    except Exception:
        ok = False
    if ok and fresh:
        _health_memo = {"map": fresh, "at": now}
        return dict(fresh)
    if _health_memo is not None:
        # Retry after a short pause rather than on every request.
        _health_memo = {"map": _health_memo["map"], "at": now - _HEALTH_TTL_SECONDS + 60}
        return dict(_health_memo["map"])
    return {}


def _providers_fresh(fetched_at, ttl_hours: float) -> bool:
    if not isinstance(fetched_at, datetime):
        return False
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - fetched_at < timedelta(hours=ttl_hours)


async def list_providers(counter: Optional[dict] = None, *, force: bool = False) -> list[dict]:
    """Return all AIS-capable providers from GET /providers (paginated),
    cached for FINEXER_PROVIDERS_TTL_HOURS (default 24h) so a normal call
    costs nothing beyond a memo/Mongo lookup — see the cache-layer comment
    above.

    `counter`: optional request/429 tally shared with the calling sync (see
    `_get`'s docstring) — passed through by sync_finexer_consent since this
    opens its own client but still counts against the same sync's Finexer
    request budget. None for standalone callers (e.g. the providers route).
    A cache hit (memo or Mongo) makes zero Finexer requests, so `counter` is
    left untouched; only a real walk increments it, exactly as before.

    `force`: skip both cache layers and walk the API regardless of freshness
    (used by the admin refresh endpoint only — see
    app/routers/admin_usage.py's POST /admin/finexer/providers/refresh).
    Even when forced, a STALE cached doc is still read up front so a failed
    forced walk still has something to fall back to.

    Correctness rules: a walk that hit a non-200 partway through is NEVER
    written to the cache (a partial list would poison it for the full TTL
    on a Finexer outage). If the walk fails (or comes back empty) and a
    stale cached doc exists, that stale list is returned and logged at
    WARNING rather than an empty result — slightly old reference data beats
    losing the sync's account/provider names entirely.
    """
    global _providers_memo

    if not force and _providers_memo is not None and _providers_fresh(
        _providers_memo["fetched_at"], FINEXER_PROVIDERS_TTL_HOURS
    ):
        return list(_providers_memo["providers"])

    cached_doc = None
    try:
        cached_doc = await finexer_providers_col.find_one(
            {"_id": "providers"}, max_time_ms=_PROVIDERS_MAX_TIME_MS,
        )
    except Exception:
        logger.exception("list_providers: Mongo read failed, falling through to a live walk")
        cached_doc = None

    if not force and cached_doc is not None and _providers_fresh(
        cached_doc.get("fetched_at"), FINEXER_PROVIDERS_TTL_HOURS
    ):
        providers = list(cached_doc.get("providers") or [])
        _providers_memo = {"providers": providers, "fetched_at": cached_doc.get("fetched_at")}
        return providers

    # Cache miss (or forced refresh): walk the API for real.
    providers = []
    offset = 0
    walk_ok = True
    async with _client() as client:
        while True:
            r = await _get(client, "/providers", params={"offset": offset}, counter=counter)
            if r.status_code != 200:
                logger.warning("Finexer /providers failed: HTTP %s (upstream error)", r.status_code)
                logger.debug("Finexer /providers failed body: %.400s", r.text)
                walk_ok = False
                break
            data = r.json()
            items = data.get("data") or []
            for p in items:
                if "ais" in (p.get("roles") or []):
                    providers.append({
                        "id":       p["id"],
                        "name":     p.get("name", p["id"]),
                        "logo":     p.get("logo_url", ""),
                        # A183: the rest of what Finexer says about a provider.
                        "logo_url": p.get("logo_url", ""),
                        "bg_colors": p.get("bg_colors") or [],
                        "roles":    list(p.get("roles") or []),
                        "health_status": provider_health(p.get("health_status")),
                    })
            paging = data.get("paging") or {}
            if not paging.get("next"):
                break
            offset += len(items)
            if not items:
                break

    if walk_ok and providers:
        now = datetime.now(timezone.utc)
        try:
            await finexer_providers_col.replace_one(
                {"_id": "providers"},
                {"_id": "providers", "providers": providers, "fetched_at": now, "count": len(providers)},
                upsert=True,
            )
        except Exception:
            logger.exception("list_providers: Mongo write failed, continuing with the fresh in-memory list")
        _providers_memo = {"providers": providers, "fetched_at": now}
        return providers

    # Walk failed (or came back empty) — serve stale cached data rather than
    # an empty list, if we have any.
    stale_providers = list((cached_doc or {}).get("providers") or [])
    if stale_providers:
        logger.warning(
            "list_providers: live walk %s, serving %d stale cached providers instead",
            "failed" if not walk_ok else "returned no ais providers", len(stale_providers),
        )
        return stale_providers

    return providers


class FinexerConsentError(Exception):
    """A178: Finexer would not create a consent (or the customer it needs).

    `status` is Finexer's HTTP status (None when the request never got an
    answer), `code` a fixed app-side code the route and client can rely on,
    `provider` the bank id asked for. `message` is plain and safe to show; the
    upstream body never rides on the exception."""

    CODE_UNAVAILABLE = "BANK_LINK_UNAVAILABLE"
    CODE_PROVIDER_REJECTED = "BANK_PROVIDER_REJECTED"

    def __init__(self, status: Optional[int], code: str, provider: Optional[str], message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.provider = provider
        self.message = message


_CONSENT_FAILED_MESSAGE = "We could not start the bank connection. Try again in a moment."
_PROVIDER_REJECTED_MESSAGE = "This bank is not available right now. Try another bank or try again later."

_SCRUB_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SCRUB_SECRET = re.compile(r"\b(?:sk|pk|rk|key|tok|token|secret)_[A-Za-z0-9_\-]{6,}\b", re.IGNORECASE)
_SCRUB_LONG = re.compile(r"\b[A-Za-z0-9_\-]{24,}\b")


def _scrub_reason(text: str, limit: int = 200) -> str:
    """Log-safe form of an upstream error body: emails masked, key and token
    shaped strings removed, truncated. Only ever applied to a short upstream
    error envelope."""
    from app.core.config import mask_email
    out = _SCRUB_EMAIL.sub(lambda m: mask_email(m.group(0)), text or "")
    if FINEXER_API_KEY:
        import base64
        out = out.replace(FINEXER_API_KEY, "[redacted]")
        basic = base64.b64encode(f"{FINEXER_API_KEY}:".encode()).decode()
        out = out.replace(basic, "[redacted]").replace(basic.rstrip("="), "[redacted]")
    out = _SCRUB_SECRET.sub("[redacted]", out)
    out = _SCRUB_LONG.sub("[redacted]", out)
    return " ".join(out.split())[:limit]


def _error_envelope(resp) -> dict:
    """Finexer's `{error: {type, code, message, param}}`, or {} if not that."""
    try:
        body = resp.json()
    except Exception:
        return {}
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, dict) else {}


_CUSTOMER_GONE_WORDS = ("no such", "not found", "does not exist", "doesn't exist", "unknown",
                        "invalid", "deleted", "missing")


def _is_unknown_customer(resp) -> bool:
    """True when a POST /consents 400/404 says the customer is the problem:
    the envelope's `param` or `code` names the customer, or its message talks
    about a missing or invalid customer. An unrelated 400 never matches."""
    if resp.status_code not in (400, 404):
        return False
    err = _error_envelope(resp)
    param = str(err.get("param") or "").lower()
    code = str(err.get("code") or "").lower()
    message = str(err.get("message") or "").lower()
    if "customer" in param or "customer" in code:
        return True
    return "customer" in message and any(w in message for w in _CUSTOMER_GONE_WORDS)


def _names_provider(resp) -> bool:
    err = _error_envelope(resp)
    return any("provider" in str(err.get(k) or "").lower() for k in ("param", "code", "message"))


async def _create_customer(user: dict) -> str:
    name = user.get("name") or user["email"]
    email = user["email"]
    async with _client() as client:
        r = await client.post(
            "/customers",
            data={
                "name":             name,
                "email":            email,
                "metadata[app_user]": email,
            },
        )
    from app.services.finexer_webhooks import bump_daily_counters
    await bump_daily_counters(requests=1)
    if r.status_code not in (200, 201):
        log_finexer_error(r, "POST /customers")
        logger.error("Finexer POST /customers failed: HTTP %s (upstream error)", r.status_code)
        logger.warning("Finexer POST /customers failed: status=%s reason=%s", r.status_code, _scrub_reason(r.text))
        raise FinexerConsentError(r.status_code, FinexerConsentError.CODE_UNAVAILABLE, None,
                                  _CONSENT_FAILED_MESSAGE)
    return r.json()["id"]


async def get_or_create_customer(user: dict, *, force_new: bool = False) -> str:
    """Look up or create a Finexer customer record for this app user.

    `force_new` (A178) ignores and replaces the cached record: used when
    Finexer says the cached customer no longer exists."""
    user_id = user["email"]
    from app.core.demo import assert_not_demo  # C43: the demo identity never reaches a bank provider
    assert_not_demo(user_id)
    if not force_new:
        doc = await finexer_customers_col.find_one({"_id": user_id})
        if doc:
            return doc["customer_id"]

    customer_id = await _create_customer(user)
    await finexer_customers_col.update_one(
        {"_id": user_id},
        {"$set": {"customer_id": customer_id, "created_at": datetime.utcnow()}},
        upsert=True,
    )
    return customer_id


async def _post_consent(customer_id: str, provider: Optional[str], state: str,
                        retro_date: Optional[str] = None) -> httpx.Response:
    data: dict = {
        "customer":   customer_id,
        "return_url": f"{FINEXER_RETURN_URL}?state={state}",
    }
    if provider:
        data["provider"] = provider
    # A182: how far back the consent may read. Finexer's default is 90 days
    # before today, which is all a rebuilt account would otherwise get (G359).
    if retro_date:
        data["retro_date"] = retro_date
    # A182 scopes: NOT sent. The 2026-07-23 contract recorded `scopes` being
    # rejected as invalid_parameter, and no documented shape has been seen since
    # (the saved API reference is not in the repo), so the default scopes stay
    # (accounts, balance and transactions are what the default consent grants).
    # Do not guess a shape here: confirm it against Finexer's reference first.
    async with _client() as client:
        r = await client.post("/consents", data=data)
    from app.services.finexer_webhooks import bump_daily_counters
    await bump_daily_counters(requests=1)
    return r


class ConsentDict(dict):
    """The consent object Finexer returned. Equal to the plain dict; also
    carries what we asked for (A182) so the caller can store it."""
    retro_date_requested: Optional[str] = None
    # A191: the Finexer customer the consent was actually created under. After an
    # A178 unknown-customer retry this is the fresh customer, not the id passed in.
    customer_id_used: Optional[str] = None


def _rejected_first_attempt(resp) -> bool:
    """Any 400 or 422 on an attempt that carried retro_date, except the unknown
    customer case (A178 handles that one and keeps the date). The contract for
    retro_date is unconfirmed, so a rejection of any kind retries without it."""
    return resp.status_code in (400, 422) and not _is_unknown_customer(resp)


async def create_consent(
    user_id: str,
    customer_id: str,
    provider: Optional[str],
    state: str,
    *,
    user: Optional[dict] = None,
) -> dict:
    """Create a Finexer consent and return the full consent dict.

    A178: when Finexer answers 400/404 saying the customer is unknown (it was
    deleted in the Finexer dashboard while we still cache its id), the cached
    record is dropped, a fresh customer is created and the consent retried
    exactly once. Any other failure raises FinexerConsentError (never a bare
    RuntimeError), after logging provider, status and a scrubbed reason.

    A182: sends `retro_date` (FINEXER_RETRO_MONTHS months back, default 0 = none
    until the contract is confirmed against the sandbox) so a connection can read more than the default 90 days; the
    bank's own maximum still applies. If Finexer answers the first attempt with a
    400 or 422 the consent is retried once without it. The date asked for rides on the
    returned dict as `.retro_date_requested`."""
    from app.core.demo import assert_not_demo  # C43: the demo identity never reaches a bank provider
    assert_not_demo(user_id)
    from app.services.finexer_consent import retro_date_for, retro_months_setting
    retro = retro_date_for(await retro_months_setting())

    used_customer = customer_id
    r = await _post_consent(customer_id, provider, state, retro)
    if r.status_code not in (200, 201) and retro and _rejected_first_attempt(r):
        log_finexer_error(r, "POST /consents (first attempt rejected, retrying without retro_date)")
        logger.warning("Finexer POST /consents: retro_date rejected, retrying without it (reason=%s)",
                       _scrub_reason(r.text))
        retro = None
        r = await _post_consent(customer_id, provider, state, None)
    if r.status_code in (200, 201):
        return _consent_result(r, retro, used_customer)

    if _is_unknown_customer(r):
        log_finexer_error(r, "POST /consents (unknown customer)")
        logger.warning(
            "Finexer POST /consents: customer rejected as unknown (provider=%s status=%s reason=%s); "
            "dropping the cached customer and retrying once",
            provider, r.status_code, _scrub_reason(r.text),
        )
        new_customer = await get_or_create_customer(user or {"email": user_id}, force_new=True)
        used_customer = new_customer
        r = await _post_consent(new_customer, provider, state, retro)
        if r.status_code in (200, 201):
            return _consent_result(r, retro, used_customer)

    log_finexer_error(r, "POST /consents")
    logger.warning(
        "Finexer POST /consents failed: provider=%s status=%s reason=%s",
        provider, r.status_code, _scrub_reason(r.text),
    )
    if provider and r.status_code in (400, 404, 422) and _names_provider(r):
        raise FinexerConsentError(r.status_code, FinexerConsentError.CODE_PROVIDER_REJECTED, provider,
                                  _PROVIDER_REJECTED_MESSAGE)
    raise FinexerConsentError(r.status_code, FinexerConsentError.CODE_UNAVAILABLE, provider,
                              _CONSENT_FAILED_MESSAGE)


def _consent_result(r, retro: Optional[str], customer_id: Optional[str] = None) -> dict:
    out = ConsentDict(r.json())
    out.retro_date_requested = retro
    out.customer_id_used = customer_id
    return out


def _infer_transaction_type(txn: dict) -> str:
    """Infer 'credit' or 'debit' from amount sign or a type field."""
    # Finexer field names not yet confirmed — check common candidates defensively
    txn_type = (txn.get("type") or txn.get("transaction_type") or "").lower()
    if txn_type in ("credit", "debit"):
        return txn_type
    amount = txn.get("amount", 0)
    try:
        return "credit" if float(amount) > 0 else "debit"
    except (TypeError, ValueError):
        return "debit"


def _parse_iso_utc(s) -> Optional[datetime]:
    """Parse an ISO 8601 timestamp (optionally trailing 'Z') to a NAIVE UTC
    datetime, matching this codebase's convention of storing naive UTC in
    Mongo. Returns None if absent or unparseable."""
    if not s or not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except (ValueError, TypeError):
        return None


def timestamp_shape(s) -> str:
    """The SHAPE of a raw timestamp string, never its value: whether it ends
    in Z, carries an explicit offset or is naive, and its length."""
    if not isinstance(s, str):
        return "type=" + type(s).__name__
    t = s.strip()
    if t.endswith(("Z", "z")):
        kind = "z"
    elif re.search(r"[+-]\d{2}:?\d{2}$", t) and ("T" in t or " " in t):
        kind = "offset"
    else:
        kind = "naive"
    return f"{kind} len={len(t)}"


_shape_logged = False
_future_warned = False


def _log_timestamp_shape(field: str, raw) -> None:
    """INFO shape line, once per process."""
    global _shape_logged
    if _shape_logged:
        return
    _shape_logged = True
    logger.info("Finexer %s timestamp shape: %s", field, timestamp_shape(raw))


def _check_not_in_future(field: str, parsed: datetime, raw, requested_at: Optional[datetime]) -> None:
    """A187: a parsed Finexer time more than five minutes after our own request
    stamp is suspicious (the zone may be wrong). Log the shape once per process, never the
    value, and keep the data regardless."""
    global _future_warned
    ref = requested_at or _utcnow()
    if parsed - ref > timedelta(minutes=5) and not _future_warned:
        _future_warned = True  # once per process; no await between check and set
        logger.warning(
            "Finexer %s parsed more than 5 minutes after our request stamp (shape: %s); stored anyway",
            field, timestamp_shape(raw),
        )


_LONDON = ZoneInfo("Europe/London")


def parse_finexer_timestamp(s) -> Optional[datetime]:
    """Parse a Finexer-provided ISO 8601 timestamp to NAIVE UTC.

    Evidence (production, 2026-11-02, A187): every account refreshed at
    06:25 UTC carried bank_synced_to exactly one hour after our own request
    stamp, in BST. Finexer appears to send synced_from/synced_to without a
    zone offset, on a Europe/London clock. Assumption: a NAIVE Finexer
    timestamp is London local time, converted to UTC (BST in summer, GMT in
    winter). A trailing Z or an explicit offset is honoured as given. Our own
    stamps never go through here; they stay UTC via _parse_iso_utc."""
    if not s or not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        # fold=0: an ambiguous autumn hour resolves to BST; a nonexistent spring-gap
        # time resolves with the pre-transition GMT offset. A date-only string reads
        # as London midnight (deliberate, harmless for expiry_date).
        dt = dt.replace(tzinfo=_LONDON)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _parse_date(txn: dict) -> datetime:
    """Parse transaction date from possible field names."""
    raw = (
        txn.get("date")
        or txn.get("timestamp")
        or txn.get("created_at")
        or txn.get("booking_date")
        or txn.get("value_date")
    )
    if not raw:
        return datetime.utcnow()
    if isinstance(raw, datetime):
        return raw
    return _parse_iso_utc(str(raw)) or datetime.utcnow()  # naive-ok: fallback bank timestamp uses Mongo UTC convention


def _shape(obj) -> str:
    """Keys only: the sorted top-level keys plus the keys of a nested metadata
    or identification dict. Never a value (A183 privacy fix)."""
    if not isinstance(obj, dict):
        return "type=" + type(obj).__name__
    parts = ["keys=" + ",".join(sorted(str(k)[:30] for k in obj)[:40])]
    for nested in ("metadata", "identification"):
        if isinstance(obj.get(nested), dict):
            parts.append(nested + "_keys=" + ",".join(sorted(str(k)[:30] for k in obj[nested])[:40]))
    return " ".join(parts)


def _clean_str(value, limit: int = 200) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("display_name") or ""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _txn_fields(txn: dict) -> dict:
    """A183: the optional bank-supplied metadata on a Finexer transaction, read
    from the top level first and then a nested `metadata` object. Returns only
    the keys that are present: `merchant` (the clean name), `party_name`,
    `party_sort_code` (six digits), `party_number` (eight digits) and
    `category_group`. A sort code or number that does not normalise is
    treated as absent."""
    meta = txn.get("metadata") if isinstance(txn.get("metadata"), dict) else {}

    def pick(*names):
        for source in (txn, meta):
            for name in names:
                if source.get(name) not in (None, "", {}, []):
                    return source.get(name)
        return None

    out: dict = {}
    merchant = _clean_str(pick("merchant", "merchant_name", "counterparty_name"))
    if merchant:
        out["merchant"] = merchant
    party_name = _clean_str(pick("party_name"))
    if party_name:
        out["party_name"] = party_name
    sort_code = normalise_sort_code(pick("party_sort_code"))
    if sort_code:
        out["party_sort_code"] = sort_code
    number = normalise_account_number(pick("party_number"))
    if number:
        out["party_number"] = number
    group = _clean_str(pick("category_group"), 60)
    if group:
        out["category_group"] = group
    # A194: the bank's own rail code, its transaction id and the booked/pending
    # status. bank_code and the bank's id live in `metadata` only (the top-level
    # `id` is Finexer's own and must never be mistaken for the bank's); absent
    # metadata means absent fields, never a guess.
    bank_code = _clean_str(meta.get("bank_code"), 12).upper()
    if bank_code:
        out["bank_code"] = bank_code
    bank_txn_id = _clean_str(meta.get("id"), 120)
    if bank_txn_id:
        out["bank_txn_id"] = bank_txn_id
    status = _clean_str(txn.get("status"), 20).lower()
    if status:
        out["status"] = status
    return out


def _count_fields(txns: list) -> dict:
    """A183: counts only (never values) of rows carrying each optional field."""
    counts = {"rows": 0, "party": 0, "party_account": 0, "merchant": 0, "category_group": 0, "bank_code": 0}
    for t in txns:
        if not isinstance(t, dict):
            continue
        f = _txn_fields(t)
        counts["rows"] += 1
        counts["party"] += 1 if (f.get("party_name") or f.get("party_sort_code") or f.get("party_number")) else 0
        counts["party_account"] += 1 if (f.get("party_sort_code") and f.get("party_number")) else 0
        counts["merchant"] += 1 if f.get("merchant") else 0
        counts["category_group"] += 1 if f.get("category_group") else 0
        counts["bank_code"] += 1 if f.get("bank_code") else 0
    return counts


def _tally_fields(per_provider: dict, provider: Optional[str], walk: dict) -> None:
    """A183: add one walk's field counts to the per-provider tally."""
    fields = (walk or {}).get("fields")
    if not fields:
        return
    bucket = per_provider.setdefault(
        str(provider or "unknown")[:60],
        {"rows": 0, "party": 0, "party_account": 0, "merchant": 0, "category_group": 0, "bank_code": 0},
    )
    for key in bucket:
        bucket[key] += int(fields.get(key, 0))


def _log_field_counts(per_provider: dict) -> None:
    """A183: one INFO line per provider per sync, so production shows which
    banks populate counterparty and merchant fields. Counts only."""
    for provider, c in sorted(per_provider.items()):
        logger.info(
            "Finexer transaction fields: provider=%s rows=%d with_party=%d with_party_account=%d "
            "with_merchant=%d with_category_group=%d with_bank_code=%d",
            provider, c["rows"], c["party"], c["party_account"], c["merchant"], c["category_group"],
            c.get("bank_code", 0),
        )


def listing_groups(txns: list) -> tuple:
    """A207: Finexer's own count of booked rows per (day, amount, direction)
    from a transaction listing, and the ids it lists. Pure."""
    groups: dict = {}
    ids: set = set()
    for t in txns:
        if not isinstance(t, dict) or (t.get("status") or "").strip().lower() == "pending":
            continue
        key = txn_dedupe.group_key({
            "date": _parse_date(t), "transaction_type": _infer_transaction_type(t),
            "amount": abs(_num(t.get("amount"))),
        })
        if key is None:
            continue
        groups[key] = groups.get(key, 0) + 1
        tid = t.get("id") or t.get("transaction_id")
        if tid:
            ids.add(tid)
    return groups, ids


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


async def _apply_count_rule(
    account_id: str, consent_id: str, listing_rows: list, walk_started: datetime, *,
    rechecked_groups: frozenset | set = frozenset(),
) -> int:
    """A207 rule 2 at ingest. The full, unfiltered walk of one consent IS
    Finexer's own count (a plain GET listing, no bank refresh), so no extra
    request is made. Only groups with a row first seen in THIS walk are
    considered (older duplicates belong to the clean-up script's dry run), and
    only rows with no running_balance are ever marked. Returns rows marked."""
    groups, ids = listing_groups(listing_rows)
    if not groups:
        return 0
    rows = await transactions_col.find({"account_id": account_id}, txn_dedupe.ROW_FIELDS).to_list(None)
    fresh = {txn_dedupe.group_key(r) for r in rows if (r.get("first_seen") or datetime.min) >= walk_started}
    fresh.discard(None)
    scoped = [
        row for row in rows
        if txn_dedupe.group_key(row) in fresh
        and (not rechecked_groups or _backfill_group(row) not in rechecked_groups)
    ]
    result = txn_dedupe.analyse_account(scoped, [{"consent_id": consent_id, "groups": groups, "ids": ids}])
    marked = 0
    for kept_id, dup_id, reason in result["plan"]:
        if reason != "finexer_count":
            continue
        res = await transactions_col.update_one(
            {"_id": dup_id, "duplicate_of": {"$exists": False}},
            {"$set": {"duplicate_of": kept_id, "duplicate_reason": reason,
                      "duplicate_marked_at": datetime.utcnow()}},  # naive-ok: persisted audit stamp
        )
        marked += getattr(res, "modified_count", 0) or 0
    if marked:
        logger.info("A207: marked %d copy(ies) beyond Finexer's own count for one account", marked)
    if result["undecided"]:
        logger.info("A207: %d same-slot group(s) left whole (no running balance, no count decision)", len(result["undecided"]))
    return marked


def _backfill_group(doc: dict):
    """A208's account-local candidate group, with a conservative currency boundary."""
    key = txn_dedupe.group_key(doc)
    if key is None:
        return None
    return (*key, str(doc.get("currency") or "GBP").upper())


async def _recheck_backfilled_groups(
    account_id: str, user_id: str, consent_id: Optional[str], listing_rows: Optional[list], groups: set,
) -> int:
    """Apply A207 to the booked groups that gained identifying fields.

    Only a complete, unfiltered listing can supply count evidence.
    """
    if not groups:
        return 0
    by_currency: dict[str, list] = {}
    for raw in listing_rows or []:
        by_currency.setdefault(str(raw.get("currency") or "GBP").upper(), []).append(raw)
    listings = {}
    for currency, raw_rows in by_currency.items():
        counts, ids = listing_groups(raw_rows)
        listings[currency] = [{"consent_id": consent_id, "groups": counts, "ids": ids}]

    marked = 0
    try:
        for group in groups:
            day, _, direction, currency = group
            start = datetime.combine(day, datetime.min.time())
            query = {
                "user_id": user_id, "account_id": account_id, "transaction_type": direction,
                "date": {"$gte": start, "$lt": start + timedelta(days=1)},
            }
            for attempt in range(2):
                try:
                    # Flagged rows preserve the pairwise claim and balance evidence on retries.
                    with include_duplicates():
                        rows = await transactions_col.find(query, txn_dedupe.ROW_FIELDS).to_list(None)
                    rows = [row for row in rows if _backfill_group(row) == group]
                    result = txn_dedupe.analyse_account(rows, listings.get(currency))
                    by_id = {row["_id"]: row for row in rows}
                    for kept_id, dup_id, reason in result["plan"]:
                        row = by_id[dup_id]
                        evidence = {key: row.get(key) for key in ("bank_txn_id", "running_balance", "date", "amount", "currency")}
                        changed = await transactions_col.update_one(
                            {"_id": dup_id, "user_id": user_id, "account_id": account_id,
                             "transaction_type": direction, "duplicate_of": {"$exists": False}, **evidence},
                            {"$set": {"duplicate_of": kept_id, "duplicate_reason": reason,
                                      "duplicate_marked_at": datetime.utcnow()}},  # naive-ok: persisted audit stamp
                        )
                        marked += changed.modified_count
                    break
                except Exception:
                    if attempt:
                        logger.exception("A208: duplicate recheck failed twice for one affected group")
    finally:
        if marked:
            logger.info("A208: marked %d duplicate(s) after a transaction field backfill", marked)
            await mark_stale(user_id)
    return marked


async def listings_for_local_account(user_id: str, account_doc: dict) -> list:
    """A207 clean-up script: Finexer's own transaction count for ONE local
    account under each live (authorised) consent, newest consent first. Only
    GET /bank_accounts?consent= and GET /bank_accounts/{id}/transactions are
    called; the bank-sync routes (A176 /sync) are never touched, so no bank
    refresh is requested."""
    out: list = []
    consents = await finexer_consents_col.find({"user_id": user_id, "status": "authorized"}).to_list(None)
    consents.sort(key=lambda c: (c.get("created_at") or datetime.min, str(c["_id"])), reverse=True)
    fingerprint = account_doc.get("fingerprint")
    async with _client() as client:
        for c in consents:
            r = await _get(client, "/bank_accounts", params={"consent": c["_id"]})
            if r.status_code != 200:
                continue
            body = r.json()
            match = next((a for a in (body.get("data") or body.get("results") or [])
                          if (fingerprint and _clean_fingerprint(a.get("fingerprint")) == fingerprint)
                          or a.get("id") == account_doc.get("finexer_account_id")), None)
            if not match:
                continue
            rows: list = []
            url: Optional[str] = f"/bank_accounts/{match['id']}/transactions"
            params = None
            ok = True
            while url:
                tr = await _get(client, url, params)
                if tr.status_code != 200:
                    ok = False
                    break
                data = tr.json()
                rows.extend(data.get("data") or data.get("results") or [])
                nxt = (data.get("paging") or {}).get("next")
                url, params = (nxt, None) if nxt else (None, None)
            if ok:
                groups, ids = listing_groups(rows)
                out.append({"consent_id": c["_id"], "groups": groups, "ids": ids})
    return out


async def _upsert_finexer_transactions(
    txns: list,
    account_id: str,
    user_id: str,
    identity: dict | None = None,
    dedupe: dict | None = None,
    consent_id: str | None = None,
    backfill_groups: Optional[set] = None,
) -> tuple[list, list]:
    """Walk and upsert (see `_upsert_finexer_walk`); G177: if the walk raises
    part way, rows already written still mark the cashflow cache stale.
    `dedupe` (A184) is set only for an account re-keyed onto a new consent."""
    state = {"changed": False, "dedupe": dedupe, "consent_id": consent_id,
             "backfill_groups": backfill_groups}
    try:
        return await _upsert_finexer_walk(txns, account_id, user_id, identity, state)
    finally:
        if state["changed"]:
            await mark_stale(user_id)


SUPERSEDE_FRESH_FOR = timedelta(hours=72)


async def _superseded_by_newer_consent(local_doc: dict, consent_id: str, this_consent: Optional[dict]) -> bool:
    """A207: ONE live consent ingests a bank account. When the account is
    currently owned by another consent that is still authorised and NEWER than
    this one, this (older) consent is superseded for it: skip ingest, its rows
    stay as they are. When this consent is the newer one, the account is
    taken over normally (the caller records the older one as superseded).
    Newer = later created_at, ties broken by consent id."""
    other_id = local_doc.get("connection_id")
    if not other_id or other_id == consent_id:
        return False
    other = await finexer_consents_col.find_one({"_id": other_id})
    if not other or other.get("status") != "authorized":
        return False
    # The newer consent must be actually serving the account: the account doc is
    # stamped on every pass of the consent that owns it, so a stale stamp means
    # that consent is failing or no longer lists it, and this one keeps ingesting.
    touched = local_doc.get("updated_at")
    if not isinstance(touched, datetime) or datetime.utcnow() - touched > SUPERSEDE_FRESH_FOR:  # naive-ok: Mongo UTC convention
        return False
    return _consent_order(other) > _consent_order(this_consent or {"_id": consent_id})


def _consent_order(c: dict):
    return (c.get("created_at") or datetime.min, str(c.get("_id")))


async def _reconnect_duplicate(txn_id: str, tdoc: dict, account_id: str, dedupe: dict) -> bool:
    """A184: True when `tdoc`, a row Finexer sent under a NEW transaction id
    after a reconnect, is the same bank transaction as a row stored under the
    old consent: same local account, same calendar day, same signed amount and
    same canonical merchant key, within the overlap window. Conservative:
    each old row can be claimed by ONE new id (so two genuine identical
    purchases are never both swallowed by one old row), only rows first seen
    before the reconnect are candidates, and nothing is ever deleted. A skipped
    id is remembered on the account so later syncs skip it silently instead of
    inserting it."""
    skipped: set = dedupe["skipped"]
    if txn_id in skipped:
        return True
    when = tdoc["date"]
    reconnected_at = dedupe["reconnected_at"]
    if when < reconnected_at - timedelta(days=RECONNECT_DEDUPE_DAYS):
        return False
    day = when.replace(hour=0, minute=0, second=0, microsecond=0)
    if day > reconnected_at.replace(hour=0, minute=0, second=0, microsecond=0):
        return False  # dated after the reconnect: not part of the overlap
    # Only rows inside the window reach a query.
    if await transactions_col.find_one({"_id": txn_id}, {"_id": 1}):
        return False
    claimed = await transactions_col.find_one_and_update(
        {
            "account_id": account_id,
            "date": {"$gte": day, "$lt": day + timedelta(days=1)},
            "amount": tdoc["amount"],
            "transaction_type": tdoc["transaction_type"],
            "merchant_key": tdoc["merchant_key"],
            "first_seen": {"$lt": reconnected_at},
            "dedupe_claimed_by": {"$exists": False},
            "_id": {"$ne": txn_id},
        },
        {"$set": {"dedupe_claimed_by": txn_id}},
        projection={"_id": 1},
    )
    if not claimed:
        return False
    skipped.add(txn_id)
    dedupe["count"] = dedupe.get("count", 0) + 1
    await accounts_col.update_one(
        {"_id": account_id},
        {"$push": {"dedupe_skipped_ids": {"$each": [txn_id], "$slice": -DEDUPE_SKIPPED_CAP}}},
    )
    if len(skipped) >= DEDUPE_SKIPPED_CAP:
        logger.warning("Finexer: the reconnect dedupe skip list reached its cap; the oldest ids are dropped")
    return True


async def _upsert_finexer_walk(
    txns: list,
    account_id: str,
    user_id: str,
    identity: dict | None,
    state: dict,
) -> tuple[list, list]:
    """Upsert SETTLED transactions into unified transactions_col; a row whose
    `status` field (UK Open Banking "Booked"/"Pending") reads "pending" is
    routed to the sibling pending collection instead — see
    app/services/pending_transactions.py's module docstring for why it must
    never enter transactions_col (recurring detection/categorisation
    learning/spend history would all treat a provisional debit as real).
    Any other/absent status (e.g. "booked") takes the existing settled path
    unchanged. Returns (new_txn_summaries, pending_rows) — `pending_rows` is
    the normalised shape `replace_pending_for_account` expects.

    A183: `category` is $set on every re-pull by design, so a re-pulled row's
    category is recomputed from the rules and, when the bank's counterparty
    sort code and account number equal one of the user's other connected
    accounts, from that evidence (this may re-label an existing row). The
    user's `custom_category` is never written here. `finexer_sync_pipeline`
    then runs `apply_rules_bulk(structural=True)`, which calls
    `reconcile_own_account_transfers` (categorisation.py), so a confirmed
    own-transfer match is reapplied after every sync."""
    new_txns = []
    pending_rows = []
    now = datetime.utcnow()  # naive-ok: persisted first-seen bank timestamp
    # A204: ids in this payload are distinct rows of one fetch; ids already
    # stored or aliased skip the match lookup entirely.
    payload_ids = [t.get("id") or t.get("transaction_id") or t.get("reference") for t in txns]
    payload_ids = [i for i in payload_ids if isinstance(i, str) and i]
    stored_ids, aliased_ids = await txn_dedupe.known_ids(transactions_col, account_id, payload_ids)
    for txn in txns:
        # Defensive field mapping — exact names TBD until first sandbox login
        txn_id = (
            txn.get("id")
            or txn.get("transaction_id")
            or txn.get("reference")
        )
        if not txn_id:
            logger.warning("Finexer transaction missing id: %s", txn)
            continue

        description  = txn.get("description") or txn.get("reference") or txn.get("narrative") or ""
        fields       = _txn_fields(txn)
        # A183: Finexer's own clean merchant name leads; the raw description
        # stays as the description. This is the stored display name source.
        merchant     = fields.get("merchant", "")
        party        = {k: v for k, v in fields.items() if k in ("party_name", "party_sort_code", "party_number")}

        if (txn.get("status") or "").strip().lower() == "pending":
            pending_rows.append({
                "transaction_id":   txn_id,
                "date":             _parse_date(txn),
                "amount":           txn.get("amount", 0),
                "description":      description,
                "merchant_name":    merchant,
                "currency":         txn.get("currency"),
                "transaction_type": _infer_transaction_type(txn),
                **party,
            })
            continue

        raw_amount   = txn.get("amount", 0)
        try:
            amount = abs(float(raw_amount))
        except (TypeError, ValueError):
            amount = 0.0
        currency = (txn.get("currency") or "GBP").upper()
        txn_type = _infer_transaction_type(txn)
        running_balance = txn.get("balance")

        is_credit = txn_type == "credit"
        if is_credit:
            # Incoming money: try user rules first, then account corroboration.
            # G438: a credit is a Transfer only when its text carries another of
            # the user's accounts' sort code AND number (or the A183 counterparty
            # fields below match); the owner's name alone is a question for the
            # transfers review, not a decision.
            category = rule_categorise_directed(merchant, description, is_credit=True, identity=identity) or (
                "Transfer" if identity is not None and fields.get("bank_code") != "DD" and is_own_transfer(f"{merchant} {description}", identity, own_account_id=account_id)
                else "Income"
            )
        else:
            category = rule_categorise_directed(merchant, description, is_credit=False) or None

        # A183: the counterparty's sort code and account number equal one of
        # the user's own connected accounts: an own-account transfer, decided
        # from the bank's data and not from the narrative.
        own_account = None
        own_key = counterparty_key(party.get("party_sort_code"), party.get("party_number"))
        # A194: a bank-coded direct debit is never an own-account transfer.
        if own_key is not None and fields.get("bank_code") != "DD":
            if "own_index" not in state:
                state["own_index"] = await load_own_account_index(user_id)
            candidate = resolve_own_account(state["own_index"], own_key, account_id)
            if candidate is not None:
                own_account = candidate
                # G456: the paying leg's category depends on BOTH account types; the
                # walking account's doc is in the same index when it has a sort code.
                source_account = next((d for docs in state["own_index"].values() for d in docs
                                       if d.get("_id") == account_id), None)
                category = counterparty_category(own_account, txn_type, source_account)

        tdoc: dict = {
            "account_id":       account_id,
            "user_id":          user_id,
            "date":             _parse_date(txn),
            "amount":           amount,
            "currency":         currency,
            "description":      description,
            "merchant_name":    merchant or None,
            "category":         category,
            "transaction_type": txn_type,
            "provider":         "Finexer",
            "merchant_key":     canonical_merchant_key(merchant, description),
        }
        tdoc.update(party)
        if state.get("consent_id"):
            tdoc["consent_id"] = state["consent_id"]  # A207: the live consent this row was read through
        if fields.get("category_group"):
            tdoc["category_group"] = fields["category_group"]
        # A194: bank rail code, bank transaction id and status, $set on every
        # re-pull when present (a re-sync fills them in on an older row); absent
        # fields write nothing, so an existing value is never blanked.
        for key in ("bank_code", "bank_txn_id", "status"):
            if fields.get(key):
                tdoc[key] = fields[key]
        if running_balance is not None:
            try:
                tdoc["running_balance"] = float(running_balance)
            except (TypeError, ValueError):
                pass

        if state.get("dedupe") and await _reconnect_duplicate(txn_id, tdoc, account_id, state["dedupe"]):
            continue

        # A204: Finexer re-issued this transaction under a new id. Match the
        # bank's own id (any date, any consent) or the payment-reference
        # fallback against a kept row and record the alias instead of inserting.
        refs = sorted(txn_dedupe.reference_tokens(txn.get("reference"), description))
        if refs:
            tdoc["payment_ref"] = refs[0]
        if txn_id in aliased_ids and txn_id not in stored_ids:
            continue
        if txn_id not in stored_ids:
            kept = await txn_dedupe.find_existing_match(transactions_col, account_id, tdoc, txn_id, payload_ids)
            if kept is not None:
                gained = await txn_dedupe.record_alias(transactions_col, kept, txn_id, tdoc)
                if gained and state.get("backfill_groups") is not None:
                    key = _backfill_group(kept)
                    if key is not None:
                        state["backfill_groups"].add(key)
                state["aliased"] = state.get("aliased", 0) + 1
                continue

        # BEFORE image (None on insert) so a material update to an existing
        # row is told apart from a no-op re-pull (G177).
        before = await transactions_col.find_one_and_update(
            {"_id": txn_id},
            {"$set": tdoc, "$setOnInsert": {
                "_id": txn_id, "custom_category": None,
                "first_seen": now,
                "activity_date": min(tdoc["date"], now),
            }},
            upsert=True,
            projection={**TXN_MATERIAL_PROJECTION, "bank_txn_id": 1, "running_balance": 1},
            return_document=ReturnDocument.BEFORE,
        )
        if before is not None and state.get("backfill_groups") is not None:
            gained_bank_id = tdoc.get("bank_txn_id") and not before.get("bank_txn_id")
            gained_balance = tdoc.get("running_balance") is not None and before.get("running_balance") is None
            if gained_bank_id or gained_balance:
                key = _backfill_group(tdoc)
                if key is not None:
                    state["backfill_groups"].add(key)
        if txn_materially_changed(before, tdoc):
            state["changed"] = True
        if before is None:
            new_txns.append({
                "description":   description,
                "merchant_name": merchant or None,
                "amount":        amount,
                "currency":      currency,
                # A183: what the pending handover needs to recognise this
                # booked row as the settled version of a pending one.
                "date":             tdoc["date"],
                "transaction_type": txn_type,
                "merchant_key":     tdoc["merchant_key"],
                **party,
            })
    return new_txns, pending_rows


async def _mark_finexer_accounts_expired(consent_id: str) -> None:
    """Flag every account on this consent so the existing "needs reconnecting"
    banner fires (the UI reads status), mirroring truelayer_sync.py."""
    await accounts_col.update_many(
        {"connection_id": consent_id},
        {"$set": {"status": "expired"}},
    )


async def expire_accounts_on_dead_consents() -> dict:
    """A189 repair sweep: for every Finexer consent whose status is not
    "authorized", set status expired on its accounts that are not already
    expired. Idempotent; returns counts only."""
    consents_scanned = 0
    accounts_flipped = 0
    async for c in finexer_consents_col.find(
        {"status": {"$ne": "authorized"}}, {"_id": 1}
    ):
        consents_scanned += 1
        res = await accounts_col.update_many(
            {"connection_id": c["_id"], "status": {"$ne": "expired"}},
            {"$set": {"status": "expired"}},
        )
        accounts_flipped += int(getattr(res, "modified_count", 0) or 0)
    return {"consents_scanned": consents_scanned, "accounts_flipped": accounts_flipped}


def _carry_params(next_url: str, params: Optional[dict]) -> str:
    """A `paging.next` path may drop the query filters of the first page, so
    re-add any that are missing (status=pending must survive paging). The
    query is parsed, not substring-matched."""
    if not params:
        return next_url
    parts = urlsplit(next_url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    present = {k for k, _ in query}
    missing = [(k, str(v)) for k, v in params.items() if k not in present]
    if not missing:
        return next_url
    return urlunsplit(parts._replace(query=urlencode(query + missing)))


def _sign_word(value) -> str:
    """A179: "positive" | "negative" | "zero" | "absent" for a balance value;
    the sign only, never the amount."""
    if value is None:
        return "absent"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return "absent"
    return "positive" if f > 0 else "negative" if f < 0 else "zero"


def card_balance_from_finexer(current, available=None, overdraft=None) -> float:
    """The stored balance for a card (credit_card or charge_card) from Finexer's
    balance entry. App convention is negative = owed, so the rule is
    -abs(current): a card never shows in credit when it is owed, whichever sign
    the bank sent. `available` and `overdraft` are accepted so a per-bank rule
    can use them, but they play no part today.

    Known limit: an overpaid card also reads as owed. The raw signs are logged
    per card (A179, `_log_card_balance_shape`) and stored as `card_current_sign`
    and `card_available_sign`; once those show each bank's real convention,
    per-bank conventions can replace this single rule here and nowhere else."""
    try:
        value = float(current or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return -abs(value)


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


_INTERIM_OWED_PROVIDERS = ("natwest", "rbs", "ulster", "barclaycard", "barclays")


def resolve_card_balance(entries, provider=None) -> dict:
    """A205: the stored balance and credit limit for a card from EVERY Finexer
    balance item. Returns {"balance", "credit_limit", "route", "notes", "items"}.

    owed (positive pounds) is taken, in order, from:
      1. limit_minus_available: the credit limit minus `available` on the item
         carrying that limit (credit_limit = overdraft.limit, type credit, from
         any item, actual preferred);
      2. interim_debit: an interim item whose current is NEGATIVE (a debit);
      3. interim_documented: a POSITIVE interim current, only for a documented
         provider (NatWest group, Barclaycard) and only when no limit is known
         (a positive interim is otherwise indistinguishable from available credit);
      4. previous: abs(current) of the first actual item, the pre-A205 rule,
         kept unchanged as the conservative fallback (cards with no limit and
         no usable interim behave exactly as before).
    Routes 1 and 2 must pass owed >= 0 and, with a limit, owed <= limit. A
    positive balance is never abs()-ed into owed on routes 1 to 3; when the
    interim and limit routes disagree by more than GBP 1, the limit route wins
    and the disagreement is noted. `notes` and `items` carry no amounts."""
    entries = [e for e in (entries or []) if isinstance(e, dict)]
    notes: list = []
    items = [
        {"type": str(e.get("type"))[:20] if e.get("type") is not None else None,
         "current": _sign_word(e.get("current")), "available": _sign_word(e.get("available")),
         "limit": _overdraft_parts(e.get("overdraft"))[0] is not None}
        for e in entries
    ]
    actual = next((e for e in entries if e.get("type") == "actual"), None) or (entries[0] if entries else None)
    interim = next((e for e in entries if e.get("type") == "interim" and _num(e.get("current")) is not None), None)

    carrier = None
    limit = None
    for e in ([actual] if actual else []) + entries:
        lim, typ = _overdraft_parts(e.get("overdraft"))
        if lim is not None and typ == "credit":
            carrier, limit = e, lim
            break

    def sane(owed):
        return owed is not None and owed >= 0 and (limit is None or owed <= limit + 0.01)

    cand_l = None
    if carrier is not None and _num(carrier.get("available")) is not None:
        cand_l = limit - _num(carrier.get("available"))
        if not sane(cand_l):
            notes.append("limit_minus_available_failed_sanity")
            cand_l = None
    icur = _num(interim.get("current")) if interim is not None else None
    cand_i = None
    if icur is not None and icur < 0:
        cand_i = -icur
        if not sane(cand_i):
            notes.append("interim_failed_sanity")
            cand_i = None
    elif icur is not None and icur > 0:
        notes.append("interim_positive")
    if cand_i is not None and cand_l is not None and abs(cand_i - cand_l) > 1.0:
        notes.append("interim_and_limit_disagree")

    if cand_l is not None:
        owed, route = cand_l, "limit_minus_available"
    elif cand_i is not None:
        owed, route = cand_i, "interim_debit"
    elif (icur is not None and icur > 0 and limit is None
          and str(provider or "").lower() in _INTERIM_OWED_PROVIDERS):
        owed, route = icur, "interim_documented"
    else:
        route = "previous"
        owed = abs(_num(actual.get("current")) or 0.0) if actual else 0.0
        if limit is None:
            notes.append("no_limit_unbounded")
        if actual is not None and _num(actual.get("current")) is not None \
                and _num(actual.get("current")) == _num(actual.get("available")) and owed > 0:
            notes.append("current_equals_available_suspect")
        if limit is not None and owed > limit + 0.01:
            notes.append("previous_exceeds_limit")
    return {"balance": -owed if owed else 0.0, "credit_limit": limit, "route": route,
            "notes": notes, "items": items}


def debt_balance_from_finexer(current) -> float:
    """The stored balance for a loan or mortgage: -abs(current), so owed is
    negative whichever sign the bank sent (net worth and the Owed lens then
    read it correctly). Same known limit as `card_balance_from_finexer`: an
    overpaid account also reads as owed, and per-bank conventions can replace
    this rule once the raw sign (stored as `debt_current_sign`) is known."""
    try:
        return -abs(float(current or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _overdraft_parts(overdraft) -> tuple:
    """(limit, type) from a Finexer balance `overdraft` object: limit as a
    positive float or None, type lower-cased or None. Never raises."""
    if not isinstance(overdraft, dict):
        return None, None
    try:
        limit = float(overdraft.get("limit"))
    except (TypeError, ValueError):
        limit = None
    if limit is not None and not limit > 0:
        limit = None
    otype = str(overdraft.get("type") or "").strip().lower() or None
    return limit, otype


def _log_card_balance_shape(acc_class: str, diag: dict, walk: dict) -> None:
    """A179: one INFO line per credit card sync that settles the card sign
    question in production: class, the chosen balance entry's type, the key
    names present, the RAW sign of current (as Finexer sent it, before the A180
    flip to negative = owed) and of available, and the debit and
    credit row counts from this account's walk. Never an amount or an id.
    A205: also every balance item's shape and which route chose the figure."""
    logger.info(
        "Finexer card balance shape: class=%s entry_type=%s keys=%s raw_current_sign=%s available_sign=%s "
        "debit_rows=%d credit_rows=%d",
        acc_class, diag.get("entry_type"), ",".join(diag.get("keys") or []),
        diag.get("current_sign"), diag.get("available_sign"),
        int(walk.get("debit", 0)), int(walk.get("credit", 0)),
    )
    if diag.get("route"):
        logger.info(
            "Finexer card balance rule (A205): class=%s route=%s notes=%s items=%s",
            acc_class, diag.get("route"), ",".join(diag.get("notes") or []) or "none",
            ";".join(
                "%s:cur=%s,avail=%s,limit=%s" % (i.get("type"), i.get("current"), i.get("available"),
                                                  "y" if i.get("limit") else "n")
                for i in diag.get("items") or []
            ),
        )


async def _walk_transactions(
    client: httpx.AsyncClient,
    account_id: str,
    user_id: str,
    identity: Optional[dict],
    counter: Optional[dict],
    *,
    params: Optional[dict] = None,
    force_pending: bool = False,
    finexer_id: Optional[str] = None,
    dedupe: Optional[dict] = None,
    consent_id: Optional[str] = None,
) -> dict:
    """Page through GET /bank_accounts/{id}/transactions. `account_id` is the
    LOCAL id rows are stored under; `finexer_id` (A184) is the id the URL uses.

    `force_pending` is for the status=pending fetch: a row whose status is
    absent or already pending is treated as pending, so it can never be written
    into the settled collection. A row with any other explicit status (booked,
    settled) is dropped and counted, never forced. Returns
    {"ok", "rows", "new", "pending", "dropped"};
    on a non-200 `ok` is False and the caller must not wipe stored state."""
    url: Optional[str] = f"/bank_accounts/{finexer_id or account_id}/transactions"
    first_page = True
    first_txn_logged = False
    walk_started = datetime.utcnow()  # naive-ok: Mongo UTC convention, compared with first_seen
    listing_rows: list = []  # A207: every booked row of this walk, for Finexer's own count
    backfill_groups: set = set()  # A208: existing rows that gained identity evidence
    out = {"ok": True, "rows": 0, "new": [], "pending": [], "dropped": 0, "debit": 0, "credit": 0,
           "fields": {"rows": 0, "party": 0, "party_account": 0, "merchant": 0, "category_group": 0, "bank_code": 0}}
    try:
        while url:
            tr = await _get(client, url, params if first_page else None, counter=counter)
            first_page = False
            if tr.status_code != 200:
                logger.warning("Finexer transactions failed for %s: HTTP %s", account_id, tr.status_code)
                out["ok"] = False
                break
            txn_data = tr.json()
            txns = txn_data.get("data") or txn_data.get("results") or []
            out["rows"] += len(txns)
            if txns and not first_txn_logged and not force_pending:
                logger.info("FINEXER first transaction shape for account %s: %s", account_id, _shape(txns[0]))
                first_txn_logged = True
            if force_pending:
                kept = []
                for t in txns:
                    if not isinstance(t, dict):
                        continue
                    st = str(t.get("status") or "").strip().lower()
                    if st in ("", "pending"):
                        kept.append({**t, "status": "pending"})
                    else:
                        out["dropped"] += 1
                txns = kept
            for t in txns:
                if isinstance(t, dict):
                    out["credit" if _infer_transaction_type(t) == "credit" else "debit"] += 1
            for key, n in _count_fields(txns).items():
                out["fields"][key] += n
            if not force_pending:
                listing_rows.extend(t for t in txns if isinstance(t, dict))
            extra = {"consent_id": consent_id} if consent_id else {}
            if dedupe is not None:
                extra["dedupe"] = dedupe
            if not force_pending:
                extra["backfill_groups"] = backfill_groups
            new, pending_rows = await _upsert_finexer_transactions(
                txns, account_id, user_id, identity=identity, **extra,
            )
            out["new"].extend(new)
            out["pending"].extend(pending_rows)
            next_url = (txn_data.get("paging") or {}).get("next")
            url = _carry_params(next_url, params) if next_url else None
    finally:
        if backfill_groups:
            try:
                full_listing = listing_rows if url is None and not params and consent_id else None
                await _recheck_backfilled_groups(account_id, user_id, consent_id, full_listing, backfill_groups)
            except Exception:
                logger.exception("A208: could not complete the affected groups' duplicate recheck")
    if out["ok"] and not force_pending and not params and consent_id:
        try:
            await _apply_count_rule(
                account_id, consent_id, listing_rows, walk_started, rechecked_groups=backfill_groups,
            )
        except Exception:
            logger.exception("A207 count rule failed; rows left as they are")
    return out


async def sync_finexer_consent(
    consent_id: str,
    user_id: str,
    *,
    request_bank_sync: bool = False,
    event_id: Optional[str] = None,
    event_account_id: Optional[str] = None,
    only_account_id: Optional[str] = None,
) -> tuple[list, int]:
    """
    Sync all accounts and transactions for one Finexer consent.
    Returns (account_ids_fetched, new_txn_count).

    A176: `request_bank_sync` asks Finexer to refresh each account from the
    bank first (POST /bank_accounts/{id}/sync, polled until idle within a
    bound). It is explicit and False by default: only a user-present refresh
    and the first sync after connect set it. The reconcile cron and
    webhook-driven syncs leave it off. `event_id` and `event_account_id` (a
    bank_account.synced event) narrow that one account's booked walk when
    USE_TXN_EVENT_FILTER is on; any failure falls back to the full walk.

    A179: `only_account_id` limits the walk to that one bank account (the
    per-account refresh); every other account on the consent is skipped and
    the consent's own `last_synced` bookkeeping is left alone. Default None
    leaves the consent path unchanged.
    """
    # C43: the demo identity has synthetic data only and never syncs from a bank.
    from app.core.demo import is_demo_user
    if is_demo_user(user_id):
        logger.warning("Finexer sync skipped for the demo identity")
        return [], 0

    # ── Guard: do not sync a consent that was locally deleted/revoked ────────
    local_consent = await finexer_consents_col.find_one({"_id": consent_id})
    if not local_consent or local_consent.get("status") != "authorized":
        logger.info(
            "Finexer consent %s is absent or non-authorized locally (status=%s) — skipping sync",
            consent_id,
            (local_consent or {}).get("status"),
        )
        return [], 0

    # Build exclusion set: consent-level exclusions ∪ user-level excluded_accounts
    from app.db.collections import excluded_accounts_col as _excl_col
    is_initial_sync = not local_consent.get("last_synced")
    consent_excluded: set[str] = set(local_consent.get("excluded_accounts") or [])
    user_excluded: set[str] = {
        d["account_id"]
        async for d in _excl_col.find({"user_id": user_id}, {"account_id": 1})
    }

    all_new_txns: list = []
    fetched_account_ids: list = []
    identity = await user_identity(user_id)
    # E2: tallies every HTTP request (incl. 429 retries) this sync makes
    # against Finexer, so the true per-connection request volume is
    # observable (see `_get`, `last_sync_requests`/`last_sync_429s` below,
    # and GET /admin/sync-stats).
    counter: dict = {"requests": 0, "429s": 0}
    field_counts: dict = {}  # A183: provider -> counts of rows carrying party/merchant fields
    bank_sync_budget: dict = {"remaining": BANK_SYNC_CONSENT_BUDGET_S}
    from app.services import runtime_settings
    try:
        auto_sync_hours = int(await runtime_settings.asetting("FINEXER_AUTO_SYNC_HOURS"))
    except Exception:
        auto_sync_hours = 6

    async with _client() as client:
        # Verify consent status remotely
        cr = await _get(client, f"/consents/{consent_id}", counter=counter)
        if cr.status_code == 200:
            consent_doc = cr.json()
            remote_status = consent_doc.get("status")
            # Always persist what the remote told us, even when we're about
            # to bail below — a stale local "authorized" must not linger.
            update_fields = {
                "status":      remote_status,
                "expiry_date": parse_finexer_timestamp(consent_doc.get("expiry_date")),
            }
            # A182: failure code and message, and the 90-day reconfirmation date.
            from app.services.finexer_consent import consent_sync_fields
            update_fields.update(consent_sync_fields(consent_doc, local_consent))
            # Stamp the moment the status actually changed away from
            # "authorized" (local_consent was verified authorized above), so
            # the retention sweep (app.services.retention) has a timestamp to
            # measure the 30-day grace period from.
            if remote_status != local_consent.get("status"):
                update_fields["status_changed_at"] = datetime.utcnow()
            if remote_status != "authorized":
                # This is the sync's final Finexer call — record the true
                # totals now rather than leaving them stale from a previous run.
                update_fields["last_sync_requests"] = counter["requests"]
                update_fields["last_sync_429s"] = counter["429s"]
            await finexer_consents_col.update_one(
                {"_id": consent_id},
                {"$set": update_fields},
            )
            if remote_status != "authorized":
                logger.warning(
                    "Finexer consent %s status is %s, marking its accounts expired",
                    consent_id, remote_status,
                )
                await _mark_finexer_accounts_expired(consent_id)
                return [], 0
        elif cr.status_code in (401, 403, 404):
            # Consent is gone remotely: revoke locally and flag its accounts.
            logger.warning(
                "Finexer consent %s no longer exists remotely (HTTP %s), marking revoked",
                consent_id, cr.status_code,
            )
            await finexer_consents_col.update_one(
                {"_id": consent_id},
                # status_changed_at: see the retention-sweep note above.
                # This is the sync's final Finexer call — record the true
                # totals, same as the not-authorized branch above.
                {"$set": {
                    "status": "revoked", "status_changed_at": datetime.utcnow(),
                    "last_sync_requests": counter["requests"], "last_sync_429s": counter["429s"],
                }},
            )
            await _mark_finexer_accounts_expired(consent_id)
            return [], 0
        else:
            # Transient/server error: leave local state untouched, retry next run.
            logger.error("Finexer GET /consents/%s failed: HTTP %s", consent_id, cr.status_code)
            return [], 0

        # Fetch accounts
        ar = await _get(client, "/bank_accounts", params={"consent": consent_id}, counter=counter)
        if ar.status_code != 200:
            logger.error("Finexer GET /bank_accounts failed: HTTP %s (upstream error)", ar.status_code)
            logger.debug("Finexer GET /bank_accounts failed body: %.400s", ar.text)
            # A178: stamp the failure so it is visible, without expiring accounts.
            await finexer_consents_col.update_one(
                {"_id": consent_id},
                {"$set": {
                    "last_sync_error": f"bank_accounts_http_{ar.status_code}",
                    "last_sync_error_at": datetime.utcnow(),  # naive-ok: matches last_synced convention
                }},
            )
            return [], 0

        acc_data = ar.json()
        accounts = acc_data.get("data") or acc_data.get("results") or []

        # Log raw shape of first account for field discovery
        if accounts:
            logger.info("FINEXER first account shape: %s", _shape(accounts[0]))

        # Build provider info map once (id → full provider dict with name, logo, bg_colors)
        provs = await list_providers(counter=counter)
        prov_map = {p["id"]: p for p in provs}

        for acc in accounts:
            finexer_id = acc.get("id")
            if not finexer_id:
                logger.warning("Finexer account missing id: %s", acc)
                continue
            # A184: the LOCAL id (`account_id`) is the existing doc's `_id` when
            # this bank account is one we already hold (matched by fingerprint
            # across consents, never across users); `finexer_id` is the id
            # Finexer knows it by under THIS consent and is the only one used
            # in Finexer URLs.
            fingerprint = _clean_fingerprint(acc.get("fingerprint"))
            local_doc = await resolve_local_account(
                user_id, finexer_id, fingerprint, (acc.get("class") or "").lower() or None,
            )
            account_id = local_doc["_id"] if local_doc else finexer_id
            previous_remote = finexer_remote_id(local_doc) if local_doc else None
            rekeyed = bool(local_doc) and previous_remote != finexer_id
            if only_account_id is not None and account_id != only_account_id:
                continue
            if local_doc is not None and await _superseded_by_newer_consent(local_doc, consent_id, local_consent):
                logger.info("Finexer: account skipped, a newer live consent already ingests it (A207)")
                continue
            if account_id in consent_excluded or finexer_id in consent_excluded:
                logger.info("Finexer: skipping consent-excluded account %s for consent %s", account_id, consent_id)
                continue
            if account_id in user_excluded or finexer_id in user_excluded:
                if is_initial_sync:
                    # Reconnect wins: a freshly authorized consent is the user
                    # explicitly asking for these accounts. Account ids are
                    # stable across consents, so this row is a stale guard from
                    # a source that no longer exists — clear it and sync.
                    await _excl_col.delete_many({"user_id": user_id, "account_id": account_id})
                    user_excluded.discard(account_id)
                    user_excluded.discard(finexer_id)
                    logger.info(
                        "Finexer reconnect-wins: cleared stale user-level exclusion for %s (new consent %s)",
                        account_id, consent_id,
                    )
                else:
                    logger.info("Finexer: skipping user-excluded account %s for consent %s", account_id, consent_id)
                    continue

            name = acc.get("nickname") or acc.get("holder_name") or "Account"

            acc_class = (acc.get("class") or "").lower()
            # A181: ONE mapping for every Finexer class (services/account_kinds.py).
            kind_info = finexer_account_kind(acc_class)
            if (
                kind_info["kind"] in ("current", "savings")
                and str(acc.get("type") or "").lower() != "business"
                and is_pot_account(acc.get("provider"), acc)
            ):
                # A188: a pot is savings whatever class Finexer sends (the payday
                # plan buffers any non-savings destination, so a class-current pot
                # was asked for the everyday spend buffer).
                kind_info = {**kind_info, "kind": "savings", "type": "bank", "subtype": "SAVINGS"}
            acc_type = kind_info["type"]
            subtype = kind_info["subtype"]
            is_card = kind_info["kind"] == "card"
            acc_holder_type = str(acc.get("type") or "").lower() or None

            ident = acc.get("identification") or {}
            account_number = (
                ident.get("account_number")
                or ident.get("number")
                or ident.get("pan")
                or ident.get("iban")
            )
            sort_code = ident.get("sort_code")

            provider_code = acc.get("provider")
            pinfo = prov_map.get(provider_code) or {}
            provider_name = pinfo.get("name") or (provider_code or "Bank").replace("_", " ").title()

            currency = (acc.get("currency") or "GBP").upper()

            # A186: accounts the provider does not share transactions for skip the
            # sync requests below (they only fail). Advisory: the balance is still
            # fetched and any transactions that return are still stored.
            balance_only, balance_only_reason = is_balance_only(
                provider_code, acc, display_name=pinfo.get("name"),
            )

            # A176: ask Finexer to refresh this account from the bank first, so
            # the balance and transactions below are the bank's current ones.
            bank_sync_set: dict = {}
            sync_current = False  # this pass already holds a fresh sync object
            setter_triggered = False
            # First consent sync: switch on Finexer's automatic sync FIRST. The
            # setter is a POST to the same path as the manual trigger and may
            # itself trigger a sync, in which case the manual trigger is
            # skipped for this account (one POST, not two within seconds).
            # A185: not only on the first sync. Accounts connected before A176
            # shipped never got the setter, so any account with neither
            # bank_auto_sync_hours nor bank_auto_sync_refused_at gets one
            # attempt per pass, on every path. That includes the reconcile cron
            # (request_bank_sync False): it is the only way those accounts ever
            # get automatic sync. The cron still never POSTs the manual trigger
            # itself (the `request_bank_sync` gate below); if the setter's own
            # response is a sync object that already counts as the refresh.
            # A185 review: on a user tap (request_bank_sync) that is not the
            # initial sync, the manual trigger goes FIRST and the setter is left
            # to the next cron pass (the trigger stamps requested_at, so the
            # setter is blocked for the hour anyway). Two POSTs to the same path
            # within seconds is avoided; setter-first stays on the initial sync.
            tap_trigger_first = request_bank_sync and not is_initial_sync
            if (auto_sync_hours and not balance_only and not tap_trigger_first
                    and (is_initial_sync or account_needs_auto_sync(local_doc))):
                try:
                    au = await ensure_auto_sync(client, account_id, auto_sync_hours, counter, finexer_id=finexer_id)
                    bank_sync_set.update(au.get("set") or {})
                    if au.get("triggered"):
                        setter_triggered = True
                        await wait_bank_sync_idle(
                            client, account_id, counter,
                            {"status": au.get("status"), "set": bank_sync_set}, budget=bank_sync_budget,
                            finexer_id=finexer_id,
                        )
                        sync_current = True
                except Exception:
                    logger.exception("Finexer auto sync setup failed for an account; continuing")
            if request_bank_sync and not setter_triggered and not balance_only:
                try:
                    bs = await request_and_wait_bank_sync(
                        client, account_id, counter, budget=bank_sync_budget, finexer_id=finexer_id,
                    )
                    bank_sync_set.update(bs.get("set") or {})
                    sync_current = bs.get("outcome") == "requested" and (bs.get("status") or "") != "running"
                except Exception:
                    logger.exception("Finexer bank sync request failed for an account; continuing")

            # Fetch balance via dedicated endpoint
            balance: float = 0.0
            available = None
            card_diag: dict = {}
            balance_seen = False  # a balance entry came back, so limits below are current
            credit_limit = None
            card_limit_resolved = None
            debt_sign = None
            overdraft_limit = None
            overdraft_type = None
            br = await _get(client, f"/bank_accounts/{finexer_id}/balance", counter=counter)
            if br.status_code == 200:
                bal_data = br.json()
                bal_entries = bal_data.get("data") or []
                chosen = next((e for e in bal_entries if e.get("type") == "actual"), None)
                if chosen is None and bal_entries:
                    chosen = bal_entries[0]
                if bal_entries and not is_card:
                    # A205: current and savings behaviour is unchanged; both
                    # items' shapes are logged (signs only) so a per-bank rule
                    # can be decided from the logs.
                    try:
                        logger.info(
                            "Finexer balance items (A205): class=%s items=%s", acc_class,
                            ";".join(
                                "%s:cur=%s,avail=%s" % (str(e.get("type"))[:20], _sign_word(e.get("current")),
                                                        _sign_word(e.get("available")))
                                for e in bal_entries if isinstance(e, dict)
                            ),
                        )
                    except Exception:
                        logger.exception("balance items log failed")
                if chosen:
                    if is_card:
                        card_diag = {
                            "entry_type": str(chosen.get("type"))[:30] if chosen.get("type") is not None else None,
                            "keys": sorted(str(k)[:30] for k in chosen.keys())[:20],
                            "current_sign": _sign_word(chosen.get("current")),
                            "available_sign": _sign_word(chosen.get("available")),
                        }
                    if is_card:
                        # A205: every item is read; owed comes from interim or
                        # limit minus available (see resolve_card_balance).
                        resolved = resolve_card_balance(bal_entries, provider_code)
                        balance = resolved["balance"]
                        card_limit_resolved = resolved["credit_limit"]
                        card_diag.update({"route": resolved["route"], "notes": resolved["notes"],
                                          "items": resolved["items"]})
                    elif kind_info["kind"] == "debt":
                        debt_sign = _sign_word(chosen.get("current"))
                        balance = debt_balance_from_finexer(chosen.get("current"))
                    else:
                        try:
                            balance = float(chosen.get("current") or 0.0)
                        except (TypeError, ValueError):
                            balance = 0.0
                    try:
                        available = float(chosen["available"]) if chosen.get("available") is not None else None
                    except (TypeError, ValueError):
                        available = None
                    balance_seen = True
                    od_limit, od_type = _overdraft_parts(chosen.get("overdraft"))
                    if is_card:
                        # A181/A205: a card's credit limit is overdraft.limit with
                        # type credit, from whichever item carries it.
                        credit_limit = card_limit_resolved
                    elif not is_card and od_limit is not None and od_type != "credit":
                        # A181: an arranged (or other non-credit) overdraft on a
                        # current-style account. Kept so the Accounts page can say
                        # what is available with it; never added to cash.
                        overdraft_limit = od_limit
                        overdraft_type = od_type
            else:
                logger.warning(
                    "Finexer GET /bank_accounts/%s/balance failed: HTTP %s",
                    finexer_id, br.status_code,
                )

            set_doc: dict = {
                "name":           name,
                "type":           acc_type,
                "subtype":        subtype,
                "currency":       currency,
                "provider":       provider_name,
                "provider_id":    provider_code,
                "connection_id":  consent_id,
                "status":         "connected",
                "account_number": account_number,
                "sort_code":      sort_code,
                "finexer":        True,
                "source":         "finexer",
                # A184: the id Finexer knows this account by under the current
                # consent; the doc's `_id` stays the local id.
                "finexer_account_id": finexer_id,
                # A181: the raw Finexer class and type, stored on every account.
                "finexer_class":  acc_class or None,
                "finexer_type":   acc_holder_type,
                "logo_url":       pinfo.get("logo") or None,
                "bg_colors":      pinfo.get("bg_colors") or [],
                "updated_at":     datetime.utcnow(),
                # A186: stamped every pass so a corrected map heals the flag.
                "balance_only":   bool(balance_only),
                "balance_only_reason": balance_only_reason if balance_only else None,
            }
            if fingerprint:
                set_doc["fingerprint"] = fingerprint
            if rekeyed:
                # The dedupe window opens only when the previous consent is no
                # longer authorised; with both consents live the same bank
                # transactions are not a reconnect overlap yet.
                prev_consent = await finexer_consents_col.find_one({"_id": local_doc.get("connection_id")}) \
                    if local_doc.get("connection_id") and local_doc.get("connection_id") != consent_id else None
                if prev_consent and prev_consent.get("status") == "authorized":
                    logger.warning("Finexer: a re-keyed account's previous consent is still authorised; dedupe not opened")
                else:
                    set_doc["reconnected_at"] = datetime.utcnow()  # naive-ok: Mongo UTC convention
                logger.info("Finexer: a reconnected account was matched by fingerprint and kept its local id")
            superseded_prev = None
            if local_doc is not None and local_doc.get("connection_id") and local_doc.get("connection_id") != consent_id:
                prev_c = await finexer_consents_col.find_one({"_id": local_doc["connection_id"]}, {"status": 1})
                if prev_c and prev_c.get("status") == "authorized":
                    superseded_prev = local_doc["connection_id"]  # A207: the older live consent stops ingesting
                    logger.warning("Finexer: a newer consent took over an account; the older one is superseded (A207)")
            if available is not None:
                set_doc["available"] = available
            if card_diag:
                # Sign only, for /ops/health (A179).
                set_doc["card_current_sign"] = card_diag["current_sign"]
                set_doc["card_available_sign"] = card_diag["available_sign"]
            set_doc.update(bank_sync_set)
            unset_doc: dict = {}
            if balance_seen:
                # G444: only a balance the bank actually returned is stored,
                # with the instant it was read. A failed or empty balance fetch
                # used to write 0.0 over the last good balance, and a stale
                # balance had no timestamp to tell it apart from a fresh one.
                set_doc["balance"] = balance
                set_doc["balance_as_of"] = datetime.now(timezone.utc)  # naive-ok: persisted UTC instant, not a calendar day
            if balance_seen and is_card and card_diag.get("entry_type"):
                set_doc["card_balance_entry_type"] = card_diag["entry_type"]
            if debt_sign is not None:
                set_doc["debt_current_sign"] = debt_sign  # raw sign only, for diagnostics
            if balance_seen and is_card:
                if credit_limit is not None:
                    set_doc["credit_limit"] = credit_limit
                else:
                    unset_doc["credit_limit"] = ""
            if balance_seen and not is_card:
                if overdraft_limit is not None:
                    set_doc["overdraft_limit"] = overdraft_limit
                    if overdraft_type:
                        set_doc["overdraft_type"] = overdraft_type
                    else:
                        unset_doc["overdraft_type"] = ""
                else:
                    unset_doc["overdraft_limit"] = ""
                    unset_doc["overdraft_type"] = ""
            if kind_info["class_unknown"]:
                set_doc["class_unknown"] = True
            else:
                unset_doc["class_unknown"] = ""

            update_ops: dict = {
                "$set": set_doc,
                "$setOnInsert": {
                    "_id":     account_id,
                    "user_id": user_id,
                    **({} if balance_seen else {"balance": 0.0}),
                },
            }
            if unset_doc:
                update_ops["$unset"] = unset_doc
            if superseded_prev:
                update_ops["$addToSet"] = {"superseded_consent_ids": superseded_prev}
            if acc_holder_type == "business" and kind_info["kind"] in ("current", "savings"):
                # A181: a business account starts out not counted in Left to
                # spend. $setOnInsert only, so a later sync, a reconnect or the
                # user's own switch is never overwritten.
                update_ops["$setOnInsert"]["include_in_safe_to_spend"] = False
            await accounts_col.update_one({"_id": account_id}, update_ops, upsert=True)
            fetched_account_ids.append(account_id)

            # Fetch transactions (paginated). A bank_account.synced event may
            # narrow this account's booked walk (off by default, see
            # USE_TXN_EVENT_FILTER); a failed filtered walk falls back to full.
            filtered = bool(USE_TXN_EVENT_FILTER and event_id and event_account_id in (account_id, finexer_id))
            booked = None
            # A184: for an account re-keyed onto a new consent, rows Finexer
            # resends under new transaction ids are matched against the rows
            # already stored (see `_reconnect_duplicate`).
            dedupe = None
            if local_doc is not None:
                reconnected_at = set_doc.get("reconnected_at") or local_doc.get("reconnected_at")
                if isinstance(reconnected_at, datetime):
                    dedupe = {
                        "reconnected_at": reconnected_at,
                        "skipped": set(local_doc.get("dedupe_skipped_ids") or []),
                        "count": 0,
                    }
            if filtered:
                booked = await _walk_transactions(
                    client, account_id, user_id, identity, counter,
                    params={TXN_EVENT_FILTER_PARAM: event_id},
                    finexer_id=finexer_id, dedupe=dedupe, consent_id=consent_id,
                )
                if not booked["ok"]:
                    filtered = False
                    booked = None
            if booked is None:
                booked = await _walk_transactions(
                    client, account_id, user_id, identity, counter, finexer_id=finexer_id, dedupe=dedupe,
                    consent_id=consent_id,
                )
            if dedupe and dedupe["count"]:
                logger.info("Finexer: skipped %d reconnect duplicate transaction(s) for one account", dedupe["count"])
            fetch_failed = not booked["ok"]
            if card_diag:
                try:
                    _log_card_balance_shape(acc_class, card_diag, booked)
                except Exception:
                    logger.exception("card balance shape log failed")
            walk_row_count = booked["rows"]
            all_new_txns.extend(booked["new"])
            _tally_fields(field_counts, provider_code, booked)

            # A176: pending rows come from GET ...?status=pending (the default
            # is booked only), merged with any pending rows the booked list
            # carried, de-duplicated on transaction id.
            pending_failed = False
            merged_pending: dict = {}
            if not fetch_failed:
                for row in booked["pending"]:
                    merged_pending[row.get("transaction_id") or row.get("id")] = row
                try:
                    pend = await _walk_transactions(
                        client, account_id, user_id, identity, counter,
                        params={"status": "pending"}, force_pending=True, finexer_id=finexer_id,
                    )
                except (httpx.HTTPError, ValueError):
                    logger.warning("Finexer pending walk failed for an account; keeping its stored pending set")
                    pend = {"ok": False}
                if pend["ok"] and pend["dropped"]:
                    logger.warning(
                        "Finexer pending walk dropped %d row(s) with an explicit booked status for an account",
                        pend["dropped"],
                    )
                if pend["ok"] and pend["rows"] > PENDING_MAX_ROWS:
                    # A pending list this long means the status filter was
                    # ignored (it is a booked list). Treat it as a failure.
                    logger.warning(
                        "Finexer pending walk returned %d rows for one account (over %d); treating as a filter failure",
                        pend["rows"], PENDING_MAX_ROWS,
                    )
                    pend = {"ok": False}
                if pend["ok"]:
                    _tally_fields(field_counts, provider_code, pend)
                    for row in pend["pending"]:
                        merged_pending.setdefault(row.get("transaction_id") or row.get("id"), row)
                    walk_row_count += pend["rows"]
                else:
                    pending_failed = True

            # Bank-side PENDING transactions (see app/services/
            # pending_transactions.py). The set is replaced wholesale, so it
            # is only replaced when BOTH walks succeeded: a failure partway
            # through must never wipe a genuinely pending set already stored
            # (same "never overwrite a known good value with a failure" rule
            # as the balance fetch above). A filtered booked walk is partial
            # for booked rows only; pending comes from its own full fetch.
            # A183 handover: a pending row a newly booked row has replaced is
            # removed by amount, account, counterparty (or merchant) and a
            # short date window, never by id (the ids differ). Only rows new
            # this sync count as the settled twin.
            if not fetch_failed and not pending_failed:
                kept_pending, handed_over = drop_handed_over(list(merged_pending.values()), booked["new"])
                if handed_over:
                    logger.info("Finexer pending handover: %d pending row(s) replaced by booked for an account", len(handed_over))
                await replace_pending_for_account(
                    kept_pending, account_id, user_id, provider="Finexer",
                    account_currency=currency,
                )
            elif not fetch_failed and pending_failed:
                try:
                    await remove_handed_over_pending(booked["new"], account_id, user_id, provider="Finexer")
                except Exception:
                    logger.exception("Finexer pending handover failed for an account; continuing")

            # G504: a balance newer than the stored transactions means a bill may
            # already have left the account. Current and savings accounts only.
            if balance_seen and not fetch_failed and kind_info["kind"] in ("current", "savings"):
                await looks_paid.refresh_account(
                    account_id, user_id, balance=balance,
                    prev_balance=(local_doc or {}).get("balance"), new_booked=booked["new"],
                )

            # A176 (F1): in EVERY sync path, read the sync object once after the
            # walk (a GET, no documented hourly limit) so bank_synced_to tracks
            # the bank's own freshness and not just the last manual refresh.
            # Skipped only when this pass already read a fresh idle one.
            if not sync_current:
                try:
                    await read_bank_sync(client, account_id, counter, finexer_id=finexer_id)
                except Exception:
                    logger.exception("Finexer bank sync read failed for an account; continuing")

            # A175: per-account transaction sync diagnostics. A 200 with no
            # rows used to leave no trace at all, so the account sheet could
            # not tell "the bank sent nothing" from "we never looked".
            # Success fields are only ever written on a successful walk, and
            # a failure leaves the last known good values untouched.
            if fetch_failed:
                diag_set = {"transactions_fetch_failed_at": datetime.utcnow()}  # naive-ok: matches last_synced convention
            else:
                diag_set = {"transactions_synced_at": datetime.utcnow()}  # naive-ok: matches last_synced convention
                if not filtered:
                    # A filtered walk only saw newly imported rows, so its
                    # count says nothing about whether the bank sent history.
                    diag_set["transactions_last_count"] = walk_row_count
                if walk_row_count == 0 and balance and not filtered:
                    logger.info(
                        "Finexer returned no transactions for a %s account with a non-zero balance (consent %s)",
                        acc_class or "unknown", consent_id,
                    )
            try:
                await accounts_col.update_one({"_id": account_id}, {"$set": diag_set})
            except Exception:
                logger.exception("Finexer transaction diagnostics write failed for %s", account_id)

    _log_field_counts(field_counts)

    # A renewed consent should clear the "needs reconnecting" banner on the
    # accounts we just fetched. Unlike truelayer_sync.py, there is no inverse
    # sweep here (unfetched accounts on this consent are left alone).
    if fetched_account_ids:
        # A189: a consent.canceled / consent.expired webhook can land while
        # this run is still writing accounts. Re-read the consent so a revoke
        # that arrived mid-sync is never overwritten, and scope the reset to
        # this consent's own accounts.
        current = await finexer_consents_col.find_one({"_id": consent_id}, {"status": 1})
        if current and current.get("status") == "authorized":
            await accounts_col.update_many(
                {"_id": {"$in": fetched_account_ids}, "connection_id": consent_id},
                {"$set": {"status": "connected"}},
            )
            # A189: close the last window, a revoke landing between the
            # re-read above and the write must still resolve to expired.
            after = await finexer_consents_col.find_one({"_id": consent_id}, {"status": 1})
            if not after or after.get("status") != "authorized":
                logger.info(
                    "Finexer consent %s was revoked during the end-of-sync reset, "
                    "marking its accounts expired",
                    consent_id,
                )
                await _mark_finexer_accounts_expired(consent_id)
        else:
            logger.info(
                "Finexer consent %s is no longer authorized at end of sync, "
                "leaving its accounts expired",
                consent_id,
            )
            await _mark_finexer_accounts_expired(consent_id)

    if only_account_id is not None:
        # A179: a one-account pass is not a consent sync; do not stamp it.
        return fetched_account_ids, len(all_new_txns)

    # Update last_synced on the consent record, alongside this sync's true
    # Finexer request volume (E2 — see `_get`'s docstring).
    await finexer_consents_col.update_one(
        {"_id": consent_id},
        {"$set": {
            "last_synced": datetime.utcnow(),
            "last_sync_requests": counter["requests"],
            "last_sync_429s": counter["429s"],
        }, "$unset": {"last_sync_error": "", "last_sync_error_at": ""}},
    )

    return fetched_account_ids, len(all_new_txns)


async def finexer_sync_pipeline(
    consent_id: str,
    user_id: str,
    *,
    trigger: str = "auto",
    recompute: bool = True,
    request_bank_sync: bool = False,
    event_id: Optional[str] = None,
    event_account_id: Optional[str] = None,
    only_account_id: Optional[str] = None,
) -> dict:
    """
    Full sync pipeline: sync consent → post-sync rules → notifications.
    Called from the OAuth callback (asyncio.create_task), the arq worker,
    and POST /accounts/sync.

    `trigger` is the G159 distinction (see app.services.derived_caches):
    "auto" (default: callback, worker reconcile, webhook) recomputes the
    derived caches only when this pull found new transactions or the cache
    doc is stale for a cheaper reason; "user" always recomputes.
    `recompute=False` leaves the recompute to the caller entirely, which is
    how POST /accounts/sync runs ONE recompute after every source has
    pulled rather than one per Finexer consent racing its own.

    A176: `request_bank_sync` is the explicit choice to ask Finexer to refresh
    from the bank first. POST /accounts/sync (trigger="user") and the first
    sync after the OAuth callback pass True; the worker's reconcile and
    webhook syncs keep the default False. `event_id`/`event_account_id` are
    passed on to sync_finexer_consent (see there).
    """
    from app.services.categorisation import apply_rules_bulk, categorise_others_bg
    from app.services.manual_account_rules import apply_rules as apply_mirror_rules
    from app.core.demo import is_demo_user  # C43: never sync the demo identity
    if is_demo_user(user_id):
        return {"ok": False, "skipped": "demo"}

    # A one-account refresh is deliberately not a consent-level first sync:
    # it may only fetch a subset and must never release the first figures.
    first_sync_run = None if only_account_id is not None else await begin_first_sync(
        finexer_consents_col, consent_id, user_id,
    )
    try:
        async with sync_in_progress(finexer_consents_col, consent_id):
            # only_account_id is passed only when set, so the consent path's
            # call shape is exactly what it was before A179.
            extra = {"only_account_id": only_account_id} if only_account_id is not None else {}
            fetched_ids, new_count = await sync_finexer_consent(
                consent_id, user_id, request_bank_sync=request_bank_sync,
                event_id=event_id, event_account_id=event_account_id, **extra,
            )
    except Exception as exc:
        logger.exception("finexer_sync_pipeline failed for consent %s user %s", consent_id, user_id)
        try:
            await finexer_consents_col.update_one(
                {"_id": consent_id},
                {"$set": {
                    "last_sync_error": sync_error_code(exc),
                    "last_sync_error_at": datetime.utcnow(),  # naive-ok: matches last_synced convention
                }},
            )
        except Exception:
            logger.exception("could not stamp last_sync_error for consent %s", consent_id)
        await fail_first_sync(finexer_consents_col, consent_id, first_sync_run, sync_error_code(exc))
        return {"ok": False, "error": "sync_failed"}

    await mark_first_sync_computing(finexer_consents_col, consent_id, first_sync_run)

    try:
        await apply_rules_bulk(user_id, structural=True)
        await categorise_others_bg(user_id)
        await apply_mirror_rules(user_id)
        # G442: judge the pairs no rule settles (the worker inline; the API enqueues it).
        from app.services import own_transfer_judge
        await own_transfer_judge.after_sync(user_id)
        # G390: decide at sync, serve from storage.
        from app.services import transfer_review_store
        await transfer_review_store.refresh(user_id)
        # G540: shadow payment_link records from the stamps just written. Nothing
        # reads them; payment_link.refresh never raises into the sync.
        from app.services import payment_link
        await payment_link.refresh(user_id)

        if recompute:
            from app.services.derived_caches import recompute_derived_caches
            # The first figures are a readiness boundary, not an ordinary
            # background refresh.  Force its forecast even when a stale
            # pre-bank cache happens to exist and this provider returns zero
            # booked rows on the first pull.
            result = await recompute_derived_caches(
                user_id, new_count=new_count,
                trigger="user" if first_sync_run else trigger,
                force=bool(first_sync_run),
            )
            if first_sync_run and result.get("recomputed") is not True:
                await fail_first_sync(finexer_consents_col, consent_id, first_sync_run)
                return {"ok": False, "error": "sync_failed", "first_sync_run": first_sync_run}
            await complete_first_sync(finexer_consents_col, consent_id, first_sync_run)
    except Exception:
        logger.exception("finexer post-sync calculation failed for consent %s user %s", consent_id, user_id)
        await fail_first_sync(finexer_consents_col, consent_id, first_sync_run)
        return {"ok": False, "error": "sync_failed", "first_sync_run": first_sync_run}
    if recompute:
        # Manual all-bank refreshes set recompute=False and own their shared
        # warm. Standalone callbacks and worker syncs finish the ordered
        # stored-reading refresh here, after first figures are complete.
        try:
            from app.services.warmup import warm_after_sync
            await warm_after_sync(user_id)
        except Exception:
            logger.exception("finexer post-sync warm failed for %s", user_id)
    if new_count > 0:
        asyncio.create_task(notify_after_sync(user_id, [], include_spending_pace=False))

    return {
        "ok": True, "accounts": len(fetched_ids), "new_transactions": new_count,
        # The manual all-connections route owns its one shared recompute and
        # finalises this exact token only after that work has succeeded.
        "first_sync_run": first_sync_run,
    }
