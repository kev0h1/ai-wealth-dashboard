"""Per-user, two-layer response cache: a version-pinned write contract, a
local calendar day, and a 6h safety-bound TTL.

Layer 1 is an in-process memory dict (`_caches`), keyed (name, uid) — most
requests are served from here, no I/O at all. Layer 2 is a Mongo-backed
`response_cache` collection (see `app.db.collections.response_cache_col`),
so a cache warmed by ONE process (typically the worker, right after a sync
— see `app.services.warmup.warm_user`) is visible to every OTHER process
(the API, serving the next page load) without waiting out a TTL, and
survives an API process restart, which the old pure in-memory cache never
could.

An entry is valid when ALL of:
  - `entry["version"]` equals the user's CURRENT data version
    (`app.services.data_version`) — bumped by every write path that changes
    something a cached response depends on, so invalidation is EXACT
    instead of purely time-based;
  - `entry["day"]` equals today's local calendar date (see `local_day()`
    below); a response computed yesterday must never survive into today
    even if nothing else changed;
  - it is younger than `TTL_SECONDS` (6 hours) — a safety BOUND, not the
    primary invalidation mechanism.

WRITE CONTRACT — version pinning (`aput` requires `version=`):
    A naive "read version, compute, write version" `aput` has a race: if
    something bumps the version WHILE the (often slow — network calls, many
    Mongo reads) compute is running, the payload was actually computed
    under the OLD version but would get written stamped with the NEW one,
    making a STALE result look fresh for up to 6 hours. To close this,
    every caller must:
        1. `v = await response_cache.snapshot(uid)`   — BEFORE computing
        2. `payload = await compute(...)`             — the (possibly slow)
                                                          compute
        3. `await response_cache.aput(name, uid, payload, version=v)`
    `aput` re-reads the version FRESH (bypassing the 1 s memo) at write
    time; if it no longer matches the pinned `v`, the write (both layers)
    is skipped and logged at DEBUG — the entry that would have been
    written is simply not needed anymore: whatever bumped the version will
    have its own fresher compute in flight (or already cached) very soon.

`aget`/`snapshot` are the read half — `aget` checks memory then Mongo;
`snapshot(uid)` is `data_version.current(uid, fresh=True)`, a live,
un-memoised version read for the write-time pin.

Every Mongo touch is defensive (try/except, log-and-degrade): a cache-layer
hiccup must never surface as a 500 on an otherwise-working endpoint. Reads
are also bounded (`max_time_ms`) so an unreachable/slow Mongo degrades to a
miss quickly rather than hanging a request.

`invalidate`/`ainvalidate` are unchanged in spirit from phase 1: they drop
the memory layer and bump the version (fire-and-forget / awaited,
respectively) so every process's next `aget`/`aput` sees the new version.
"""
import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.core import timeutil
from app.db.collections import response_cache_col
from app.db.scoped import ended_in_scope
from app.services import data_version

logger = logging.getLogger(__name__)

TTL_SECONDS = 6 * 3600.0
_MAX_TIME_MS = 500

# ── Response SHAPE version (G148, 2026-09-23) ────────────────────────────────
# The three checks above all answer "is this payload out of date for this
# USER?". None of them answers "was this payload built by code that emitted
# the same FIELDS?" — and that is a different question with the same
# symptom. G110 added `account_eligibility` to GET /today; every entry
# already in Mongo stayed version-current and day-current for its user, so
# it kept being served with the old shape, and Home's spend-from rail
# rendered nothing at all because a missing field is indistinguishable from
# a request that never happened. (The companion defect, a warm-up that built
# its own payload literal, is fixed in app/services/warmup.py; this closes
# the class.)
#
# Every entry `aput` writes carries this stamp in BOTH layers, and every
# read requires it to match. Bump it in the same commit as any change to
# what a cached response contains: that is a one-line, whole-population
# invalidation at deploy time, immediate for every user, with no TTL to
# wait out, no calendar day to roll and no per-user data-version bump.
#
# Entries written before this existed carry no `shape` key at all, so
# `.get("shape")` is None and they are rejected by the same comparison with
# no migration step — which is exactly what should happen to them.
# 2: G234 caps spend_from_headroom at the pooled Safe to Spend and adds
# account_headroom_raw / spend_from_capped to each account_eligibility entry.
# 3: G238 re-bases spend_from_headroom on the shared per-account position and
# adds after_payments / plans_reserved / after_payments_and_plans / uncertain /
# estimated to each account_eligibility entry.
# 4: G238 clamp: entries gain low_point / low_point_and_plans and spend_from_headroom
# is min(after payments and plans, low point and plans) before the pool cap.
# 5: G268 spending definition: Out, pace, notables and category totals now follow
# app.services.spending (own-account moves and card repayments out, refunds netted).
# 6: G280 category kinds reclassified (Rent added; Cash, Charity, Other free).
# 7: G412 optional dated card payments replace one learned occurrence and
# expose their common statement evidence to every forecast consumer.
# 8: G414 makes account spend-from figures an additive allocation of Left to
# spend, including any conditional surplus from an earmarked cover move.
# 9: G419 exact-description attribution and settled GBP-only repayment
# evidence; discard older bill/forecast responses that could claim a paid bill.
# 10: G434 account_eligibility gained savings_at_risk, savings-source cover legs (G422,
# G426, G428) and Savings-category standing orders without a learned destination;
# none of G421-G428 bumped this, so a pre-release /today could be served until TTL.
# 11: G436 Left to spend and each account's Available are account by account:
# spend_from_headroom is the account's own signed figure (moves in added, negative
# when short), the preference-filled allocation and its allocation_order,
# allocation_unassigned, spend_from_capped and (current accounts') account_headroom_raw
# are gone, moves_in_total is new, and the Left to spend payload gained
# left_to_spend_lines and a new lowest_projected_balance basis.
# 12: G438 removed the savings at risk state (account_eligibility no longer carries
# savings_at_risk, bills no longer carry savings or own_savings_elsewhere); an own-account
# transfer that bounces is an ordinary shortfall with a normal cover move.
# 13: G479 (superseded by 14) Left to spend followed each account's day-by-day timing.
# 14: G481 (Kevin 2026-11-20) each account's Available is cash now less max(0, bills before payday -
# money in before payday); the G479 fields (lowest_after_money_in, contribution, uncovered_shortfall,
# the full dips_below_zero reading, left_to_spend_lines basis and dips) are gone.
SHAPE_VERSION = 14

# UK users; this cache pins its day boundary to Europe/London (DST-aware,
# via app.core.timeutil) so the API and worker processes, even if their
# host clocks/TZ ever diverge, can never disagree about whether "today"
# has rolled over.


def local_day() -> str:
    """Today's calendar date in Europe/London, as an ISO string."""
    return timeutil.user_today().isoformat()


def _stringify_keys(obj: Any) -> Any:
    """`jsonable_encoder` converts VALUES to JSON-native types but leaves
    dict KEYS as-is (an int-keyed dict stays int-keyed) — fine for
    `json.dumps` later (which stringifies keys itself) but not for a direct
    BSON write: pymongo requires every Mongo document key to be a string
    and raises InvalidDocument otherwise. Recursively stringify keys AFTER
    jsonable_encoder so the exact same structure is safe to store in Mongo
    and identical to what the memory layer holds (see aput's docstring)."""
    if isinstance(obj, dict):
        return {str(k): _stringify_keys(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_stringify_keys(v) for v in obj]
    return obj


# {cache_name: {uid: {"version": int, "day": str, "shape": int, "ts": float,
#                     "payload": Any}}}
_caches: dict[str, dict[str, dict]] = {}


def _is_versioned_api_cache(name: str) -> bool:
    """Whether this cache's HTTP response may expose its build version.

    Cache payloads are deliberately generic: several are internal maps rather
    than HTTP objects.  Keep the additive response field to the four public
    financial reads which contract it, rather than changing every cached
    dictionary (notably ``upcoming_series_rows``).
    """
    return name in {"today", "safe_to_spend", "safe_to_spend_series"} or name.startswith("spend_verdict:")


def with_data_version(payload: Any, version: Any) -> Any:
    """Return a copied HTTP object with a verified non-negative build version.

    ``0`` is a real initial version, so it is retained.  Unknown/malformed
    values are intentionally omitted rather than presented as zero.
    """
    if not isinstance(payload, dict) or type(version) is not int or version < 0:
        return payload
    return {**payload, "data_version": version}


async def strict_snapshot(uid: str) -> int | None:
    """A live, presentation-safe build-version pin, or None when unavailable."""
    return await data_version.current_strict(uid)


def _memory_fresh(entry: dict | None, *, version: int, ttl: float) -> bool:
    if entry is None:
        return False
    if time.monotonic() - entry["ts"] > ttl:
        return False
    if entry["day"] != local_day():
        return False
    # `.get`, not `[...]`: `_caches` is per-process, so no other process can
    # have written this entry, but an entry put there by an older build of
    # THIS module (a dev reload, a future partial hot-swap) would have no
    # `shape` key, and that must read as a mismatch rather than a KeyError.
    if entry.get("shape") != SHAPE_VERSION:
        return False
    return entry["version"] == version


async def snapshot(uid: str) -> int:
    """Live (un-memoised) read of uid's current data version — pin this
    BEFORE starting a compute that will later be `aput` (see module
    docstring's write contract)."""
    return await data_version.current(uid, fresh=True)


async def aget(name: str, uid: str, ttl: float = TTL_SECONDS) -> Any | None:
    """Memory, then Mongo. Populates memory on a Mongo hit so a repeat call
    in the same process is free.

    F40: inside /mcp while any of the user's accounts has an ended consent, a
    stored response was built from all of them, so it is never served."""
    if ended_in_scope():
        return None
    # Financial response caches are read immediately after acknowledged
    # writes.  They must not accept the ordinary one-second memo/fallback as
    # proof an entry is current; other cache users retain that cheaper legacy
    # behaviour.
    version = (await data_version.current_strict(uid)) if _is_versioned_api_cache(name) else await data_version.current(uid)
    if version is None:
        return None
    entry = _caches.get(name, {}).get(uid)
    if _memory_fresh(entry, version=version, ttl=ttl):
        payload = entry["payload"]
        return with_data_version(payload, entry.get("version")) if _is_versioned_api_cache(name) else payload
    if entry is not None:
        _caches[name].pop(uid, None)

    try:
        doc = await response_cache_col.find_one(
            {"user_id": uid, "name": name}, max_time_ms=_MAX_TIME_MS
        )
    except Exception:
        logger.exception("response_cache.aget(%s, %s): Mongo read failed", name, uid)
        return None
    if not doc:
        return None
    if doc.get("version") != version or doc.get("day") != local_day():
        return None
    # G148: built by code that emitted a different set of fields — a hit
    # here would hand the caller a payload silently missing keys it now
    # depends on, which is how Home lost its spend-from rail for a week.
    if doc.get("shape") != SHAPE_VERSION:
        return None
    computed_at = doc.get("computed_at")
    if isinstance(computed_at, datetime):
        if computed_at.tzinfo is None:
            computed_at = computed_at.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - computed_at).total_seconds() > ttl:
            return None

    payload = doc.get("payload")
    _caches.setdefault(name, {})[uid] = {
        # The doc's shape was checked against SHAPE_VERSION above, so the
        # promoted memory entry carries the same stamp — without it the
        # promotion would write an entry `_memory_fresh` immediately
        # rejects, turning every Mongo hit into a one-shot read.
        "version": version, "day": doc.get("day"), "shape": SHAPE_VERSION,
        "ts": time.monotonic(), "payload": payload,
    }
    return with_data_version(payload, doc.get("version")) if _is_versioned_api_cache(name) else payload


async def astale(name: str, uid: str) -> Any | None:
    """G510: the stored payload of any version (same day and shape only), for
    a caller that re-derives the version-dependent parts itself. Never use it
    to serve a figure as current."""
    if ended_in_scope():
        return None
    try:
        doc = await response_cache_col.find_one({"user_id": uid, "name": name}, max_time_ms=_MAX_TIME_MS)
    except Exception:
        logger.exception("response_cache.astale(%s, %s): Mongo read failed", name, uid)
        return None
    if not doc or doc.get("day") != local_day() or doc.get("shape") != SHAPE_VERSION:
        return None
    return doc.get("payload")


async def astale_versioned(name: str, uid: str) -> tuple[Any, int] | None:
    """G518: like `astale`, but also returns the version the payload was stored
    under, so a caller can prove what changed since. Never serve it as current."""
    if ended_in_scope():
        return None
    try:
        doc = await response_cache_col.find_one({"user_id": uid, "name": name}, max_time_ms=_MAX_TIME_MS)
    except Exception:
        logger.exception("response_cache.astale_versioned(%s, %s): Mongo read failed", name, uid)
        return None
    if not doc or doc.get("day") != local_day() or doc.get("shape") != SHAPE_VERSION:
        return None
    version = doc.get("version")
    if type(version) is not int or version < 0:
        return None
    return doc.get("payload"), version


async def aput(name: str, uid: str, payload: Any, *, version: int) -> None:
    """Writes memory AND Mongo — but only if `version` (pinned by the
    caller BEFORE it started computing `payload`, via `snapshot`) still
    matches uid's version right now. See module docstring's write contract
    for the race this closes. A version mismatch is not an error — it just
    means the write is stale before it happens, so it's silently skipped
    (logged at DEBUG).

    F40: never written inside /mcp while an account is ended, so a payload
    computed without it cannot reach the cache the app's own screens read."""
    if ended_in_scope():
        return
    fresh_version = (await data_version.current_strict(uid)) if _is_versioned_api_cache(name) else await data_version.current(uid, fresh=True)
    if fresh_version is None:
        logger.debug("response_cache.aput(%s, %s): verified version unavailable — write skipped", name, uid)
        return
    if fresh_version != version:
        logger.debug(
            "response_cache.aput(%s, %s): version raced (pinned=%s, now=%s) — write skipped",
            name, uid, version, fresh_version,
        )
        return

    today = local_day()
    # Encode ONCE and store the identical encoded value in BOTH layers, so
    # a memory-hit and a Mongo-hit can never return different shapes for
    # the same write (a plain dict of dict/list/str/number/bool/None/date
    # round-trips through jsonable_encoder unchanged; this only matters for
    # a payload carrying something less JSON-native, e.g. a Decimal/tuple).
    encoded = _stringify_keys(jsonable_encoder(payload))
    _caches.setdefault(name, {})[uid] = {
        "version": version, "day": today, "shape": SHAPE_VERSION,
        "ts": time.monotonic(), "payload": encoded,
    }
    try:
        await response_cache_col.replace_one(
            {"user_id": uid, "name": name},
            {
                "user_id": uid, "name": name, "version": version, "day": today,
                "shape": SHAPE_VERSION,
                "payload": encoded, "computed_at": datetime.now(timezone.utc),
            },
            upsert=True,
        )
    except Exception:
        logger.exception("response_cache.aput(%s, %s): Mongo persist failed", name, uid)


def invalidate(uid: str, name: str | None = None) -> None:
    """Drop cached responses for a user from the MEMORY layer — one named
    cache, or all of them — and bump the user's data version in the
    background (`data_version.bump_soon`) so every OTHER process's memory
    layer, and the Mongo layer, drop this uid too the next time they check.

    `name` also matches offset-keyed caches stored as "name:<offset>" (e.g.
    "miscategorised_count:0", "miscategorised_count:-1", ...) so a caller
    that just knows the logical cache name doesn't need to enumerate every
    offset variant.

    A name-scoped call still bumps the GLOBAL version — there is only one
    counter per user, not one per cache name — a deliberate trade-off: a
    targeted invalidation (e.g. just "today") also invalidates every OTHER
    cached response for this user a beat sooner than it strictly needed to,
    in exchange for one counter instead of dozens. Prefer `ainvalidate`
    where the caller is already async and wants the bump guaranteed to have
    landed before the response returns, rather than merely scheduled."""
    if name is None:
        for cache in _caches.values():
            cache.pop(uid, None)
    else:
        prefix = name + ":"
        for cache_name, cache in _caches.items():
            if cache_name == name or cache_name.startswith(prefix):
                cache.pop(uid, None)
    data_version.bump_soon(uid)


async def ainvalidate(uid: str) -> int | None:
    """Full wipe of the memory layer + an AWAITED version bump. Use at write
    paths where the caller is already async and the very next read (even
    from a different process) must be guaranteed-cold, not just
    eventually-cold — see the docstring trade-off above."""
    for cache in _caches.values():
        cache.pop(uid, None)
    return await data_version.bump_confirmed(uid)


async def adrop(name: str, uid: str) -> None:
    """Retire ONE named cache entry for a user WITHOUT bumping the data
    version — unlike `invalidate`/`ainvalidate`, which always take the
    version (and therefore every OTHER cached entry for this uid) down with
    them. Exists for a narrow case `invalidate` can't express: caller A just
    wrote a fresh entry (pinned to the CURRENT version) and needs caller B's
    STALE entry gone too, but bumping the version would immediately make
    caller A's own just-written entry stale as well, which defeats the
    write.

    Concretely (backlog B1): `GET /grow` derives its period gate from
    Safe-to-Spend and caches the whole derived payload under "grow"; `GET
    /safe-to-spend` caches its own payload under "safe_to_spend" /
    "safe_to_spend_series". Both entries carry the SAME data version and
    both respect the same 6h bound, so a plain version bump would only ever
    coincidentally line them up. Safe-to-Spend is additionally
    time-sensitive within one version (days-to-payday, bills settling,
    pending clearing), so two live reads hours apart with no intervening
    write can cache two different "moments" under "grow" and
    "safe_to_spend" — Home and Planning then disagree even though nothing
    the version tracks actually changed. `adrop("grow", uid)` right after a
    fresh Safe-to-Spend write forces the next `/grow` read to recompute
    against THAT moment instead of serving an older one for up to 6h.

    The memory-layer drop is process-local: this call only clears the
    calling process's copy of `_caches[name][uid]`. That is sufficient
    here because the API runs a single uvicorn worker process, and the arq
    worker process (which also writes cache entries after a sync) never
    serves `GET /grow` itself — so there is no second process holding a
    stale memory-layer "grow" entry that this call would need to reach. The
    Mongo layer is always cleared regardless of process."""
    cache = _caches.get(name)
    if cache is not None:
        cache.pop(uid, None)
    try:
        await response_cache_col.delete_one({"user_id": uid, "name": name})
    except Exception:
        logger.exception("response_cache.adrop(%s, %s): Mongo delete failed", name, uid)
