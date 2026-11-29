"""G502: one identity for an edited predicted payment.

Rule (see the G502 board note):

1. Every occurrence generated for a series is identified by its RAW predicted date
   (the date the learned cadence or rule produced, before any edit). That date is the
   occurrence id. Edit, dismiss and clear all send it, never the moved or working-day
   display date.
2. "Just this payment" stores the id with the new date and/or amount. It touches that
   occurrence only.
3. "This and future" stores the id as the anchor. The anchor occurrence takes the new
   date; each later occurrence is re-anchored to it: a monthly series keeps the new
   day of the month (clamped to short months), any other cadence keeps the same day
   shift. A later "this and future" supersedes an earlier one from its anchor on.
4. A series never shows twice because of an edit: two occurrences of one series that
   land closer together than half its interval collapse to one, the edited row winning.
   Dedupe runs BEFORE dismissals are applied, so dismissing the row that is shown never
   brings back a collapsed neighbour.
5. A dismissal removes only the occurrence whose id it carries.
6. Compatibility: overrides saved before this rule used whatever date the screen held
   (usually the working-day display date). A saved date that is not any occurrence id is
   matched at read time to the nearest unclaimed occurrence within three days (never more
   than half the interval apart), so old saved decisions keep working with no migration.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from typing import Any, Callable

LEGACY_TOLERANCE_DAYS = 3


def _parse(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _created_sort_key(ov: dict) -> str:
    return str(ov.get("created_at") or "")


def reanchor(raw: date, anchor: date, target: date, monthly: bool) -> date:
    """Where `raw` lands when the occurrence `anchor` was moved to `target`."""
    if monthly:
        offset = (raw.year * 12 + raw.month) - (anchor.year * 12 + anchor.month)
        idx = target.year * 12 + (target.month - 1) + offset
        year, month0 = divmod(idx, 12)
        month = month0 + 1
        return date(year, month, min(target.day, monthrange(year, month)[1]))
    return raw + (target - anchor)


def resolve_series_occurrences(
    raws: list[date],
    base_amount: float,
    interval: float,
    overrides: list[dict],
    key_applies: Callable[[Any, str], bool],
    series_key: str,
) -> list[dict]:
    """Return the surviving occurrences of one series after saved overrides.

    Each item: {"raw": iso, "final": iso, "amount": float, "edited": bool}.
    Dismissed occurrences are not returned.
    """
    interval = float(interval or 30)
    monthly = 28 <= interval <= 33
    relevant = [ov for ov in overrides if key_applies(ov.get("key"), series_key)]
    raw_set = set(raws)

    ones: list[tuple[date, dict]] = []
    futures: list[tuple[date, dict]] = []
    for ov in relevant:
        d = _parse(ov.get("date"))
        if d is None:
            continue
        (futures if ov.get("scope", "one") == "future" else ones).append((d, ov))
    ones.sort(key=lambda p: _created_sort_key(p[1]))
    futures.sort(key=lambda p: (p[0], _created_sort_key(p[1])))

    # Exact ids first, then legacy dates matched to the nearest unclaimed occurrence.
    claimed = {d for d, _ in ones if d in raw_set}
    tol = max(0, min(LEGACY_TOLERANCE_DAYS, int((interval - 1) // 2)))
    targets: dict[date, list[dict]] = {}
    for d, ov in ones:
        if d in raw_set:
            targets.setdefault(d, []).append(ov)
            continue
        best = None
        for raw in raws:
            if raw in claimed or abs((raw - d).days) > tol:
                continue
            if best is None or abs((raw - d).days) < abs((best - d).days):
                best = raw
        if best is not None:
            targets.setdefault(best, []).append(ov)

    cands: list[dict] = []
    for raw in raws:
        final = raw
        amount = float(base_amount)
        edited = False
        skipped = False
        # "This and future": the latest applicable anchor wins, separately for date and amount.
        date_anchor = None
        amount_anchor = None
        for fd, fov in futures:
            if raw < fd:
                continue
            if fov.get("new_amount") is not None:
                amount_anchor = fov
            if fov.get("new_date"):
                date_anchor = (fd, fov)
        if amount_anchor is not None:
            amount = float(amount_anchor["new_amount"])
            edited = True
        if date_anchor is not None:
            target = _parse(date_anchor[1]["new_date"])
            if target is not None:
                final = reanchor(raw, date_anchor[0], target, monthly)
                edited = True
        for ov in targets.get(raw, []):
            if ov.get("skip"):
                skipped = True
                continue
            if ov.get("new_date"):
                nd = _parse(ov["new_date"])
                if nd is not None:
                    final = nd
            if ov.get("new_amount") is not None:
                amount = float(ov["new_amount"])
            edited = True
        cands.append({"raw": raw, "final": final, "amount": amount, "edited": edited, "skipped": skipped})

    # One row per cycle: the edited row wins over a neighbour that landed too close.
    gap = max(2.0, interval / 2.0)
    kept: list[dict] = []
    for c in sorted(cands, key=lambda c: (c["final"], c["raw"])):
        if kept and (c["final"] - kept[-1]["final"]).days < gap:
            if c["edited"] and kept[-1]["edited"]:
                kept.append(c)  # two deliberate edits are both the user's: never drop one silently
            elif c["edited"]:
                kept[-1] = c
            continue
        kept.append(c)
    kept.sort(key=lambda c: c["raw"])
    return [
        {"raw": c["raw"].isoformat(), "final": c["final"].isoformat(), "amount": c["amount"], "edited": c["edited"]}
        for c in kept if not c["skipped"]
    ]


def resolve_clear_dates(occurrence_id: str) -> list[str]:
    """Saved override dates that clear-override deletes for one occurrence: its exact id, plus
    the dates within the compatibility tolerance (saved before stable ids existed, under a
    working-day display date). No read is needed, the caller deletes with `$in`."""
    target = _parse(occurrence_id)
    if target is None:
        return [occurrence_id]
    return [(target + timedelta(days=n)).isoformat() for n in range(-LEGACY_TOLERANCE_DAYS, LEGACY_TOLERANCE_DAYS + 1)]
