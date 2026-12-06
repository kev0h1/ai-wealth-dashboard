"""G518: a per-user ledger proving which data-version bumps were reduce-only edits.

`affected_accounts` may reuse a stored cover plan whose version is behind the
live one only if EVERY bump since was a reduce-only Upcoming edit (skip,
dismiss, lower amount, later date). The proof is positive: a bump counts as
reduce-only only when this module recorded it, with the seeds (paying accounts)
of that edit. Every other bump source (sync, webhook, rules, settings, warm,
all other `_refresh_after_override` callers, admin) records nothing, so it leaves
a gap and the proof fails. The default is therefore non-reduce.

Recording happens in `data_version.bump_confirmed`, the single chokepoint every
bump goes through, and only when the bumping task is the task that armed it
(`arm` is called by `affected_for_series` on the reduce edit's own request task),
so a child task or another request never inherits it.

The ledger is `reduce_log` on the user's `user_data_version` doc: {"<version>":
[account ids]}, written AFTER the bump, so a crash between the two reads as a gap.
Entries older than _KEEP versions are dropped; a plan that far behind means null.
"""
from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar

from app.db.collections import user_data_version_col

logger = logging.getLogger(__name__)

_KEEP = 64
_armed: ContextVar[tuple[int, frozenset[str]] | None] = ContextVar("g518_reduce_armed", default=None)


def arm(seeds) -> None:
    """Mark bumps made by the CURRENT task as reduce-only edits of these accounts."""
    try:
        task = asyncio.current_task()
        ids = frozenset(str(s) for s in seeds or () if s not in (None, ""))
        _armed.set((id(task), ids) if task is not None and ids else None)
    except Exception:
        _armed.set(None)


def disarm() -> None:
    _armed.set(None)


def _armed_seeds() -> frozenset[str] | None:
    state = _armed.get()
    if state is None:
        return None
    task = asyncio.current_task()
    return state[1] if task is not None and id(task) == state[0] else None


async def record_if_armed(uid: str, version: int) -> None:
    """Called by data_version.bump_confirmed after a successful bump. Never raises."""
    seeds = _armed_seeds()
    if not seeds or type(version) is not int or version <= 0:
        return
    try:
        update: dict = {"$set": {f"reduce_log.{version}": sorted(seeds)}}
        if version - _KEEP > 0:
            update["$unset"] = {f"reduce_log.{version - _KEEP}": ""}
        await user_data_version_col.update_one({"_id": uid}, update)
    except Exception:
        logger.warning("reduce ledger write failed for %s", uid, exc_info=True)


async def seeds_between(uid: str, after: int, upto: int) -> set[str] | None:
    """Union of the seeds of every bump in (after, upto], or None unless EVERY
    one of those versions is recorded as a reduce-only edit (any gap, bad
    shape or error is None)."""
    try:
        if type(after) is not int or type(upto) is not int or after > upto:
            return None
        if after == upto:
            return set()
        doc = await user_data_version_col.find_one({"_id": uid}, {"reduce_log": 1}) or {}
        log = doc.get("reduce_log")
        if not isinstance(log, dict):
            return None
        out: set[str] = set()
        for v in range(after + 1, upto + 1):
            entry = log.get(str(v))
            if not isinstance(entry, list) or not entry:
                return None
            out.update(str(s) for s in entry)
        return out
    except Exception:
        logger.warning("reduce ledger read failed for %s", uid, exc_info=True)
        return None
