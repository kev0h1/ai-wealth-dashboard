"""Pay period date math — mirrors frontend payPeriod.ts."""
import calendar as _calendar
from datetime import date as _date, timedelta


def _js_to_py_weekday(js_weekday: int) -> int:
    return (js_weekday - 1) % 7


def _last_py_weekday_of_month(year: int, month: int, py_weekday: int) -> _date:
    last = _date(year, month, _calendar.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - py_weekday) % 7)


def _period_last_weekday(ref: _date, py_weekday: int) -> tuple[_date, _date]:
    y, m = ref.year, ref.month
    this_pay = _last_py_weekday_of_month(y, m, py_weekday)
    if ref >= this_pay:
        nm = m % 12 + 1; ny = y + (1 if m == 12 else 0)
        return this_pay, _last_py_weekday_of_month(ny, nm, py_weekday) - timedelta(days=1)
    pm = 12 if m == 1 else m - 1; py_ = y - 1 if m == 1 else y
    return _last_py_weekday_of_month(py_, pm, py_weekday), this_pay - timedelta(days=1)


def _period_calendar_month(ref: _date) -> tuple[_date, _date]:
    y, m = ref.year, ref.month
    return _date(y, m, 1), _date(y, m, _calendar.monthrange(y, m)[1])


def _period_monthly_pay_date(ref: _date, pay_day: int) -> tuple[_date, _date]:
    def clamp(yr, mo, d): return min(d, _calendar.monthrange(yr, mo)[1])
    y, m, d = ref.year, ref.month, ref.day
    tp = clamp(y, m, pay_day)
    if d >= tp:
        nm = m % 12 + 1; ny = y + (1 if m == 12 else 0)
        np = clamp(ny, nm, pay_day)
        return _date(y, m, tp), _date(ny, nm, np) - timedelta(days=1)
    pm = 12 if m == 1 else m - 1; py_ = y - 1 if m == 1 else y
    pp = clamp(py_, pm, pay_day)
    return _date(py_, pm, pp), _date(y, m, tp) - timedelta(days=1)


def _period_weekly(ref: _date, js_weekday: int) -> tuple[_date, _date]:
    py_wd = _js_to_py_weekday(js_weekday)
    start = ref - timedelta(days=(ref.weekday() - py_wd) % 7)
    return start, start + timedelta(days=6)


def _period_cycle(ref: _date, reference_date_str: str, cycle_days: int) -> tuple[_date, _date]:
    """A strict `cycle_days` cycle counted from a known payday. Floor division
    keeps dates before the reference on the same grid."""
    ref_start = _date.fromisoformat(reference_date_str)
    n = (ref - ref_start).days // cycle_days
    start = ref_start + timedelta(days=n * cycle_days)
    return start, start + timedelta(days=cycle_days - 1)


def _period_biweekly(ref: _date, reference_date_str: str) -> tuple[_date, _date]:
    return _period_cycle(ref, reference_date_str, 14)


def _period_four_weekly(ref: _date, reference_date_str: str) -> tuple[_date, _date]:
    """G527: every four weeks (28 days, 13 periods a year), anchored on a known
    payday. Unlike a monthly rhythm it drifts against the calendar, so a period
    can span a month end and the payday slides earlier in the month each year."""
    return _period_cycle(ref, reference_date_str, 28)


def get_pay_period_for_date(ref: _date, config: dict) -> tuple[_date, _date]:
    t = config.get("type", "calendar_month")
    if t == "calendar_month":        return _period_calendar_month(ref)
    if t == "last_friday":           return _period_last_weekday(ref, 4)
    if t == "last_weekday_of_month": return _period_last_weekday(ref, _js_to_py_weekday(config.get("weekday", 4)))
    if t == "monthly_pay_date":      return _period_monthly_pay_date(ref, config.get("day", 1))
    if t == "weekly":                return _period_weekly(ref, config.get("weekday", 1))
    if t == "biweekly":              return _period_biweekly(ref, config.get("referenceDate", "2024-01-01"))
    if t == "four_weekly":           return _period_four_weekly(ref, config.get("referenceDate", "2024-01-01"))
    return _period_calendar_month(ref)


def prev_pay_period(start: _date, config: dict) -> tuple[_date, _date]:
    return get_pay_period_for_date(start - timedelta(days=1), config)


def _next_payday(today: _date, config: dict) -> _date:
    """Return the first day of the next pay period strictly after today."""
    _start, end = get_pay_period_for_date(today, config)
    return end + timedelta(days=1)


def period_rhythm_label(config: dict) -> str | None:
    """Human-readable pay-period rhythm, or None when it doesn't map to a
    clean cadence (e.g. "custom") — callers should fall back to a concrete
    date in that case rather than saying "/period" with no qualifier.

    Mirrors the `type` values in `get_pay_period_for_date` above and the
    frontend's PayPeriodConfig (lib/payPeriod.ts): the four month-anchored
    types ("calendar_month", "monthly_pay_date", "last_friday",
    "last_weekday_of_month") are all a once-a-month rhythm; "weekly" is
    self-explanatory; "biweekly" is a strict 14-day cycle from a reference
    date (labelled "Every two weeks" in the pay-period picker) — NOT a
    twice-a-month cadence, so it's labelled accordingly; "four_weekly" (G527)
    is the same idea on a 28-day cycle (13 paydays a year), NOT monthly.
    """
    t = (config or {}).get("type", "calendar_month")
    if t in ("calendar_month", "monthly_pay_date", "last_friday", "last_weekday_of_month"):
        return "monthly"
    if t == "weekly":
        return "weekly"
    if t == "biweekly":
        return "every 2 weeks"
    if t == "four_weekly":
        return "every 4 weeks"
    return None  # "custom" — irregular, no clean rhythm to name


# ── G527: a payday that falls on a weekend or UK bank holiday ───────────────
#
# The period engine's payday is a plain calendar date. Employers cannot pay on
# a weekend or an England and Wales bank holiday, so (Kevin 2026-12-09) pay
# usually lands on the PREVIOUS working day, chaining back across weekends and
# holidays (Easter, Christmas). This is the opposite direction to bill dates,
# which roll FORWARD (`analytics._next_working_day`, unchanged). Informational
# only: no figure, window or boundary uses the rolled date (the period walk,
# Left to spend, Upcoming and the payday plan all keep the calendar payday),
# and the wording is hedged ("usually lands").
_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _ordinal_day(n: int) -> str:
    if 11 <= n % 100 <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _previous_working_day(d: _date) -> _date:
    """The latest working day on or before `d` (weekends and England and Wales
    bank holidays skipped, chaining back as far as needed)."""
    from app.routers.analytics import UK_BANK_HOLIDAYS_EW
    while d.weekday() >= 5 or d.isoformat() in UK_BANK_HOLIDAYS_EW:
        d -= timedelta(days=1)
    return d


def payday_roll(payday: _date | None) -> dict:
    """Roll facts for a payday date: `payday_rolled` False (and the rest None)
    when it is a working day; else the original date, the date it is expected
    to land (previous working day), the reason ("weekend" or "bank_holiday") and a
    plain-English note."""
    none = {"payday_rolled": False, "payday_original_date": None, "payday_rolled_date": None,
            "payday_roll_reason": None, "payday_roll_note": None}
    if payday is None:
        return none
    from app.routers.analytics import UK_BANK_HOLIDAYS_EW
    if payday.weekday() >= 5:
        reason = "weekend"
    elif payday.isoformat() in UK_BANK_HOLIDAYS_EW:
        reason = "bank_holiday"
    else:
        return none
    landed = _previous_working_day(payday)
    why = (f"the {_ordinal_day(payday.day)} is a {_WEEKDAY_NAMES[payday.weekday()]}"
           if reason == "weekend" else f"{_WEEKDAY_NAMES[payday.weekday()]} {payday.day} {_MONTHS[payday.month - 1]} is a bank holiday")
    return {
        "payday_rolled": True,
        "payday_original_date": payday.isoformat(),
        "payday_rolled_date": landed.isoformat(),
        "payday_roll_reason": reason,
        "payday_roll_note": f"Pay usually lands on {_WEEKDAY_NAMES[landed.weekday()]} {landed.day} {_MONTHS[landed.month - 1]} because {why}.",
    }


# ── Current-period window boundary (2026-08-28 decision) ────────────────────
#
# Owner decision, verbatim (2026-08-28): "we still want to have some
# visibility over the next pay period but I don't think it should count in
# the existing one." A bill/income/inflow scheduled ON payday itself
# (days_away == days_to_pay) belongs to the pay period that's about to
# START, not the one ending today — it must stop counting in the current
# period's at-risk/shortfall/to-last arithmetic, while staying VISIBLE as a
# distinct "payday split" (see companion.py's `payday_split` payload).
#
# This makes the EXCLUSIVE boundary (`0 <= days_away < days_to_pay`) the one
# true current-window boundary, used everywhere the window is computed:
# companion.py's payday plan + shortfall/move-rec engine, spend_impact.py's
# bills-risk walk, and analytics.py's at_risk_count. It was already, and
# independently, the boundary `compute_safe_to_spend` (app/routers/
# analytics.py) uses for its own event-timeline walk — that function is the
# precedent this decision aligns the other three sites to, and it is NOT
# changed by this decision.
#
# G360 (2026-10-29): the former LAST-DAY LOOKAHEAD (window widened to
# `days_to_pay + 5` when `days_to_pay <= 1`) is REMOVED. It pulled the next
# period's bills (and a negative pooled Left to spend) into the period that
# was ending, so an account read short on payday eve for bills the next pay
# funds. The period now always ends the day before the next payday, for every
# `days_to_pay` including 0 (where the ordinary window is empty and today's
# items read as "payday day"). Anything needing payday-day visibility keeps
# reading the `payday_day_*` slices.
def in_current_window(days_away: int, days_to_pay: int) -> bool:
    """True when an item at `days_away` counts in the CURRENT pay period's
    arithmetic: strictly before payday, for every `days_to_pay` (G360)."""
    return 0 <= days_away < days_to_pay


def is_payday_day(days_away: int, days_to_pay: int) -> bool:
    """True when an item falls exactly ON payday: visible (e.g. in
    companion.py's `payday_split`) but excluded from `in_current_window`.
    The two helpers partition current / payday-day / after in every regime."""
    return days_away == days_to_pay


# ── G327: ONE period-facts definition shared by Spend and Upcoming ───────────
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _short_date(d: _date, with_year: bool) -> str:
    return f"{d.day} {_MONTHS[d.month - 1]}" + (f" {d.year}" if with_year else "")


def period_facts(start: _date, end: _date, today: _date, closed: bool = False) -> dict:
    """start/end/length_days/day_number/payday/label for a period. The single
    builder behind the Spend verdict's `period` (spend_verdict.build_period_payload)
    and the cashflow payload's `period`, so the two surfaces can never disagree.
    `payday` is the next period's first day (end + 1)."""
    length_days = (end - start).days + 1
    if closed:
        day_number = length_days
    else:
        day_number = max(1, min(length_days, (today - start).days + 1))
    with_year = start.year != end.year
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "length_days": length_days,
        "day_number": day_number,
        "payday": (end + timedelta(days=1)).isoformat(),
        "label": f"{_short_date(start, with_year)} to {_short_date(end, with_year)}",
    }


def current_period_facts(today: _date, config: dict, confirmed_payday: _date | None = None) -> dict:
    """The current pay period's facts for `today` under `config`, plus
    `payday_observed`: the confirmed salary date and its source when it
    differs from the period's own payday (end + 1), else None. `type` is the
    pay-period config type, so the client never reads its own copy of it."""
    start, end = get_pay_period_for_date(today, config)
    facts = period_facts(start, end, today)
    observed = None
    if confirmed_payday is not None and confirmed_payday.isoformat() != facts["payday"]:
        observed = {"date": confirmed_payday.isoformat(), "source": "confirmed"}
    facts["payday_observed"] = observed
    facts["type"] = config.get("type", "calendar_month")
    return facts
