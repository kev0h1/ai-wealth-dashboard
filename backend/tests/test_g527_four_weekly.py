"""G527: four-weekly pay periods and the payday-moved note.

Four-weekly is a strict 28-day cycle counted from a known payday (13 periods a
year, 364 days, so the payday slides one day earlier each year). It follows the
biweekly implementation and is computed by ONE function,
`pay_period.get_pay_period_for_date`, which every consumer reads (Left to spend,
Upcoming, the payday plan, shortfall and move sims, Penny). The H140 scenarios
`g527-*` pin the figures; this file pins the boundaries, the lockstep between
Left to spend and Upcoming, the payday roll and the Penny tool output.
"""
import asyncio
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.services import pay_period as pp
from app.services.penny_tools import (
    _describe_pay_period_config, _exec_get_safe_to_spend, _validate_pay_period_config,
)

CFG = {"type": "four_weekly", "weekday": 5, "referenceDate": "2026-01-02"}


def test_four_weekly_boundaries_across_a_year():
    starts = set()
    d = date(2026, 1, 2)
    while d <= date(2027, 1, 31):
        start, end = pp.get_pay_period_for_date(d, CFG)
        assert (end - start).days == 27, d
        assert (start - date(2026, 1, 2)).days % 28 == 0, d
        assert start <= d <= end
        starts.add(start)
        d += timedelta(days=1)
    in_2026 = sorted(s for s in starts if s.year == 2026)
    # 13 periods start in 2026, every 28 days from 2 Jan: the 13th is 4 Dec, and the next
    # boundary, 1 Jan 2027, is the 14th payday counted from the reference.
    assert len(in_2026) == 13
    assert in_2026[0] == date(2026, 1, 2) and in_2026[-1] == date(2026, 12, 4)
    assert date(2027, 1, 1) in starts
    # 13 x 28 = 364: 2 Jan 2026 + 364 days is 1 Jan 2027, one day earlier than a year before.
    assert date(2026, 1, 2) + timedelta(days=364) == date(2027, 1, 1)
    assert pp.get_pay_period_for_date(date(2027, 1, 5), CFG) == (date(2027, 1, 1), date(2027, 1, 28))


def test_four_weekly_dates_before_the_reference_stay_on_the_grid():
    assert pp.get_pay_period_for_date(date(2025, 12, 31), CFG) == (date(2025, 12, 5), date(2026, 1, 1))
    assert pp.prev_pay_period(date(2026, 1, 30), CFG) == (date(2026, 1, 2), date(2026, 1, 29))
    assert pp._next_payday(date(2026, 1, 2), CFG) == date(2026, 1, 30)


def test_four_weekly_period_spanning_a_month_end():
    start, end = pp.get_pay_period_for_date(date(2026, 12, 30), {**CFG, "referenceDate": "2026-12-18"})
    assert (start, end) == (date(2026, 12, 18), date(2027, 1, 14))
    assert pp.period_facts(start, end, date(2026, 12, 30))["length_days"] == 28


def test_rhythm_label_is_every_four_weeks_not_monthly():
    assert pp.period_rhythm_label(CFG) == "every 4 weeks"
    assert pp.period_rhythm_label({"type": "biweekly"}) == "every 2 weeks"


def test_commitments_and_steady_salary_follow_the_new_rhythm():
    from app.routers.analytics import _STEADY_INTERVAL_DAYS
    from app.routers.commitments import _periods_per_month
    assert _periods_per_month(CFG) == pytest.approx(_periods_per_month({"type": "biweekly"}) / 2)
    assert _STEADY_INTERVAL_DAYS["every 4 weeks"] == (25, 31)


def test_penny_validates_and_describes_four_weekly():
    clean, err = _validate_pay_period_config({"type": "four_weekly", "weekday": "5", "referenceDate": "2026-08-14", "junk": 1})
    assert err is None and clean == {"type": "four_weekly", "weekday": 5, "referenceDate": "2026-08-14"}
    assert _validate_pay_period_config({"type": "four_weekly", "weekday": 5, "referenceDate": "nope"})[1]
    assert _validate_pay_period_config({"type": "four_weekly", "referenceDate": "2026-08-14"})[1]
    assert _describe_pay_period_config(clean) == "every four weeks, paid on Fridays, from 14 Aug 2026"


# ── the payday roll ─────────────────────────────────────────────────────────

def test_payday_roll_working_day_is_not_rolled():
    r = pp.payday_roll(date(2026, 12, 18))  # Friday
    assert r["payday_rolled"] is False and r["payday_original_date"] is None and r["payday_roll_note"] is None
    assert pp.payday_roll(None)["payday_rolled"] is False


def test_payday_roll_weekend_goes_back_to_the_previous_working_day():
    r = pp.payday_roll(date(2026, 12, 20))  # Sunday
    assert r["payday_rolled"] is True
    assert r["payday_original_date"] == "2026-12-20"
    assert r["payday_rolled_date"] == "2026-12-18"
    assert r["payday_roll_reason"] == "weekend"
    assert r["payday_roll_note"] == "Pay usually lands on Friday 18 Dec because the 20th is a Sunday."
    assert pp.payday_roll(date(2026, 12, 19))["payday_rolled_date"] == "2026-12-18"  # Saturday


def test_payday_roll_christmas_and_boxing_day_chain_back_past_the_holidays():
    r = pp.payday_roll(date(2026, 12, 25))  # Friday bank holiday
    assert r["payday_roll_reason"] == "bank_holiday"
    assert r["payday_rolled_date"] == "2026-12-24"
    assert r["payday_roll_note"] == "Pay usually lands on Thursday 24 Dec because Friday 25 Dec is a bank holiday."
    assert pp.payday_roll(date(2026, 12, 26))["payday_rolled_date"] == "2026-12-24"  # Boxing Day, a Saturday
    assert pp.payday_roll(date(2026, 12, 28))["payday_rolled_date"] == "2026-12-24"  # substitute holiday, past the weekend
    assert pp.payday_roll(date(2027, 1, 1))["payday_rolled_date"] == "2026-12-31"
    assert "\u2014" not in r["payday_roll_note"]


def test_payday_roll_easter_monday_goes_back_past_good_friday_to_thursday():
    r = pp.payday_roll(date(2027, 3, 29))  # Easter Monday; Sun 28 weekend; Fri 26 Good Friday
    assert r["payday_roll_reason"] == "bank_holiday"
    assert r["payday_rolled_date"] == "2027-03-25"
    assert date.fromisoformat(r["payday_rolled_date"]).strftime("%A") == "Thursday"


def test_bill_dates_still_roll_forward():
    from app.routers.analytics import _next_working_day
    assert _next_working_day(date(2026, 12, 20)) == date(2026, 12, 21)


# ── lockstep between Left to spend and Upcoming, and the roll through them ──

def _both(spec: dict, monkeypatch):
    from app.core import timeutil
    from app.core.config import MONGO_URI
    from app.db.guard import make_guarded_client_class
    from tests.test_scenarios import LONDON, _freeze_clock, _rebind_collections, _seed, _uid

    uid = _uid("g527-lockstep")
    today_d = date.fromisoformat(spec["today"])
    fixed_now = datetime(today_d.year, today_d.month, today_d.day, 9, 0, tzinfo=LONDON)
    monkeypatch.setattr(timeutil, "user_now", lambda: fixed_now)
    monkeypatch.setattr(timeutil, "user_today", lambda: today_d)

    async def go():
        from app.routers import analytics
        client = make_guarded_client_class()(MONGO_URI, maxPoolSize=5, serverSelectionTimeoutMS=8000)
        restore = _rebind_collections(client)
        unfreeze = _freeze_clock(fixed_now)
        try:
            await _seed(spec, uid)
            cash = await analytics.get_cashflow({"email": uid})
            sts = await analytics.compute_safe_to_spend(uid)
            return cash, sts
        finally:
            unfreeze()
            restore()
            client.close()

    return asyncio.run(go())


def _spec(name: str) -> dict:
    return json.loads((Path(__file__).parent / "scenarios" / f"{name}.json").read_text())


@pytest.mark.parametrize("name", [
    "g527-four-weekly-period-spans-a-month-end-and-new-year",
    "g527-four-weekly-13-periods-a-year-payday-slides-a-day",
])
def test_left_to_spend_and_upcoming_share_one_four_weekly_period(name, monkeypatch):
    spec = _spec(name)
    cash, sts = _both(spec, monkeypatch)
    assert cash["period"] == sts["period"], "one period definition on both surfaces"
    assert sts["period"]["type"] == "four_weekly"
    assert sts["next_payday"] == cash["next_payday"] == sts["period"]["payday"]
    assert sts["days_until_payday"] == (date.fromisoformat(sts["next_payday"]) - date.fromisoformat(spec["today"])).days
    assert "payday_rolled" not in sts  # a Friday payday is not moved


def test_payday_on_a_bank_holiday_is_reported_by_left_to_spend(monkeypatch):
    # Reference 4 Dec 2026: the period 4 Dec to 31 Dec ends on a Thursday, so the next payday is
    # Fri 1 Jan 2027, a bank holiday. The figures do not move; only the note is added.
    spec = _spec("g527-four-weekly-period-spans-a-month-end-and-new-year")
    spec["today"] = "2026-12-16"
    spec["pay_period_config"] = {"type": "four_weekly", "weekday": 5, "referenceDate": "2026-12-04"}
    cash, sts = _both(spec, monkeypatch)
    assert sts["next_payday"] == "2027-01-01"
    assert sts["payday_rolled"] is True
    assert sts["payday_original_date"] == "2027-01-01"
    assert sts["payday_rolled_date"] == "2026-12-31"
    assert sts["payday_roll_reason"] == "bank_holiday"
    assert sts["payday_roll_note"] == "Pay usually lands on Thursday 31 Dec because Friday 1 Jan is a bank holiday."
    assert cash["next_payday"] == "2027-01-01"  # the window boundary is untouched


def test_penny_get_safe_to_spend_carries_the_roll_note(monkeypatch):
    import app.services.penny_tools as pt
    rolled = pp.payday_roll(date(2026, 12, 20))

    async def fake_sts(uid):
        return {"status": "ok", "safe_to_spend": 120.0, "safe_to_spend_cash": 120.0, "next_payday": "2026-12-20",
                "days_until_payday": 3, **rolled}

    async def no_extras(uid):
        return {}

    monkeypatch.setattr(pt, "compute_safe_to_spend", fake_sts)
    monkeypatch.setattr(pt, "_per_account_extras", no_extras)
    out = asyncio.run(_exec_get_safe_to_spend("u"))
    assert out["payday_rolled"] is True
    assert out["payday_original_date"] == "2026-12-20" and out["payday_rolled_date"] == "2026-12-18"
    assert out["payday_roll_reason"] == "weekend"
    assert out["payday_roll_note"].startswith("Pay usually lands on Friday 18 Dec")

    async def plain_sts(uid):
        return {"status": "ok", "safe_to_spend": 120.0, "safe_to_spend_cash": 120.0, "next_payday": "2026-12-18", "days_until_payday": 1}

    monkeypatch.setattr(pt, "compute_safe_to_spend", plain_sts)
    out = asyncio.run(_exec_get_safe_to_spend("u"))
    assert "payday_rolled" not in out and "payday_roll_note" not in out
