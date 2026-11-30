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
4. A series never shows twice because of an edit: "this and future" re-anchors every later
   row together. G503: no row is ever dropped because of another row's edit (a hidden payment
   overstates Left to spend); an edit that would land within half an interval of a different,
   unedited occurrence is refused at the edit route instead.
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
            claimed.add(best)  # G503: a legacy match claims its row, a second old override cannot attach to it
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

    # G503: no occurrence is ever dropped because another row was edited. Each row is identified by its
    # own raw date, so a neighbour that an edit lands close to stays visible (a silently hidden payment
    # would overstate Left to spend). Saves that would land that close are refused at the edit route
    # (see edit_collision_reason); overrides saved before that keep both rows.
    return [
        {"raw": c["raw"].isoformat(), "final": c["final"].isoformat(), "amount": c["amount"], "edited": c["edited"]}
        for c in sorted(cands, key=lambda c: c["raw"]) if not c["skipped"]
    ]


def edit_collision_reason(
    rows: list[dict],
    occurrence_id: str,
    new_date: str,
    scope: str,
    interval: float | None = None,
) -> str | None:
    """G503: a reason to refuse a date edit, or None when it is safe.

    `rows` are the series' visible occurrences as {"occurrence_id", "date", "edited"} (date = where the
    row sits now). A move is refused when the new date lands closer than half the series interval
    (minimum two days) to a DIFFERENT, unedited occurrence. For "future" only occurrences before the
    anchor count, since later ones move with it."""
    target = _parse(new_date)
    anchor = _parse(occurrence_id)
    if target is None or anchor is None:
        return None
    dated = sorted(
        [(_parse(r.get("occurrence_id")), r) for r in rows if _parse(r.get("occurrence_id")) is not None],
        key=lambda p: p[0],
    )
    if interval is None or interval <= 0:
        raws = [d for d, _ in dated]
        gaps = [(b - a).days for a, b in zip(raws, raws[1:]) if (b - a).days > 0]
        interval = float(min(gaps)) if gaps else 30.0
    gap = max(2.0, float(interval) / 2.0)
    for raw, r in dated:
        if raw == anchor or r.get("edited"):
            continue
        if scope == "future" and raw >= anchor:
            continue
        cur = _parse(r.get("date")) or raw
        if abs((cur - target).days) < gap:
            hint = "choose a different day" if scope == "future" else "try 'this and future', or choose a different day"
            return f"That day is too close to another payment in this series, so it could hide it. Please {hint}."
    return None


def resolve_clear_dates(occurrence_id: str) -> list[str]:
    """Saved override dates that clear-override deletes for one occurrence: its exact id, plus
    the dates within the compatibility tolerance (saved before stable ids existed, under a
    working-day display date). No read is needed, the caller deletes with `$in`."""
    target = _parse(occurrence_id)
    if target is None:
        return [occurrence_id]
    return [(target + timedelta(days=n)).isoformat() for n in range(-LEGACY_TOLERANCE_DAYS, LEGACY_TOLERANCE_DAYS + 1)]
