"""G502: edited predicted payments keep one identity (raw predicted date as the stable id)."""
from datetime import date

from app.services.occurrence_overrides import edit_collision_reason, resolve_clear_dates, resolve_series_occurrences
from app.services.own_account_transfers import saved_key_applies

KEY = "MAIN G TO REGULAR SAVER"
EOM = [date(2026, 11, 30), date(2026, 12, 31), date(2027, 1, 31)]


def _ov(**kw):
    return {"key": KEY, "scope": "one", "skip": False, "new_date": None, "new_amount": None, **kw}


def _run(raws, ovs, interval=30):
    return resolve_series_occurrences(raws, 500.0, interval, ovs, saved_key_applies, KEY)


def _finals(out):
    return [o["final"] for o in out]


def test_no_overrides_is_the_learned_cadence():
    out = _run(EOM, [])
    assert _finals(out) == ["2026-11-30", "2026-12-31", "2027-01-31"]
    assert [o["raw"] for o in out] == _finals(out)
    assert not any(o["edited"] for o in out)


def test_this_and_future_reanchors_to_the_first_and_shows_once_per_month():
    # Kevin's case: the end-of-month payment edited from 30 Oct to the 1st, "this and future".
    out = _run(EOM, [_ov(scope="future", date="2026-10-30", new_date="2026-11-01")])
    assert _finals(out) == ["2026-12-01", "2027-01-01", "2027-02-01"]
    assert all(o["edited"] for o in out)


def test_this_and_future_anchored_on_a_present_occurrence_moves_it_and_the_rest():
    out = _run(EOM, [_ov(scope="future", date="2026-11-30", new_date="2026-12-01")])
    assert _finals(out) == ["2026-12-01", "2027-01-01", "2027-02-01"]


def test_this_and_future_weekly_keeps_the_day_shift():
    raws = [date(2026, 12, 4), date(2026, 12, 11), date(2026, 12, 18)]
    out = _run(raws, [_ov(scope="future", date="2026-12-11", new_date="2026-12-12")], interval=7)
    assert _finals(out) == ["2026-12-04", "2026-12-12", "2026-12-19"]


def test_just_this_payment_touches_only_that_occurrence():
    out = _run(EOM, [_ov(date="2026-11-30", new_date="2026-12-02", new_amount=250.0)])
    assert [(o["raw"], o["final"], o["amount"]) for o in out] == [
        ("2026-11-30", "2026-12-02", 250.0), ("2026-12-31", "2026-12-31", 500.0), ("2027-01-31", "2027-01-31", 500.0)]


def test_dismissing_one_row_hides_only_that_row():
    out = _run(EOM, [_ov(date="2026-12-31", skip=True)])
    assert [o["raw"] for o in out] == ["2026-11-30", "2027-01-31"]


def test_dismissing_a_moved_row_by_its_id_hides_it_and_nothing_else():
    ovs = [_ov(date="2026-11-30", new_date="2026-12-01"), _ov(date="2026-11-30", skip=True)]
    out = _run(EOM, ovs)
    assert [o["raw"] for o in out] == ["2026-12-31", "2027-01-31"]


def test_edit_landing_near_a_neighbour_never_hides_it():
    # G503: 31 Dec edited to 29 Nov sits next to the unedited 30 Nov; both stay visible.
    out = _run(EOM, [_ov(date="2026-12-31", new_date="2026-11-29")])
    assert sorted(_finals(out)) == ["2026-11-29", "2026-11-30", "2027-01-31"]


def test_dismissing_the_edited_row_leaves_its_neighbour_alone():
    ovs = [_ov(date="2026-12-31", new_date="2026-11-29"), _ov(date="2026-12-31", skip=True)]
    out = _run(EOM, ovs)
    assert [o["raw"] for o in out] == ["2026-11-30", "2027-01-31"]


def test_legacy_override_saved_under_a_display_date_still_applies():
    # Saturday 28 Nov raw, shown (and dismissed) under Monday 30 Nov before stable ids existed.
    raws = [date(2026, 11, 28), date(2026, 12, 28)]
    out = _run(raws, [_ov(date="2026-11-30", skip=True)])
    assert [o["raw"] for o in out] == ["2026-12-28"]


def test_legacy_date_far_from_every_occurrence_is_ignored():
    out = _run(EOM, [_ov(date="2026-11-12", skip=True)])
    assert len(out) == 3


def test_exact_id_wins_over_a_legacy_neighbour_claim():
    raws = [date(2026, 12, 4), date(2026, 12, 11)]
    out = _run(raws, [_ov(date="2026-12-04", skip=True), _ov(date="2026-12-05", new_amount=9.0)], interval=7)
    assert [(o["raw"], o["amount"]) for o in out] == [("2026-12-11", 500.0)]


def test_other_series_overrides_are_ignored():
    other = {**_ov(date="2026-11-30", skip=True), "key": "SOMETHING ELSE"}
    assert len(_run(EOM, [other])) == 3


def test_clear_dates_include_legacy_neighbours_only():
    dates = resolve_clear_dates("2026-11-28")
    assert "2026-11-28" in dates and "2026-11-30" in dates and "2026-12-28" not in dates


def test_two_deliberate_edits_close_together_are_both_kept():
    out = _run(EOM, [_ov(date="2026-12-31", new_date="2026-11-29"), _ov(date="2026-11-30", new_amount=1.0)])
    assert [o["raw"] for o in out][:2] == ["2026-11-30", "2026-12-31"]


def test_two_legacy_overrides_cannot_attach_to_one_row():
    raws = [date(2026, 12, 4), date(2026, 12, 11)]
    ovs = [_ov(date="2026-12-05", new_amount=50.0), _ov(date="2026-12-07", skip=True)]
    out = _run(raws, ovs, interval=7)
    assert [(o["raw"], o["amount"]) for o in out] == [("2026-12-04", 50.0), ("2026-12-11", 500.0)]


def test_legacy_override_falls_to_next_nearest_unclaimed_row():
    raws = [date(2026, 12, 4), date(2026, 12, 8)]
    ovs = [_ov(date="2026-12-04", new_amount=1.0), _ov(date="2026-12-05", skip=True)]
    out = _run(raws, ovs, interval=7)
    assert [(o["raw"], o["amount"]) for o in out] == [("2026-12-04", 1.0)]


WEEKLY_ROWS = [
    {"occurrence_id": "2026-12-04", "date": "2026-12-04", "edited": False},
    {"occurrence_id": "2026-12-11", "date": "2026-12-11", "edited": False},
    {"occurrence_id": "2026-12-18", "date": "2026-12-18", "edited": False},
]


def test_edit_within_half_an_interval_of_a_neighbour_is_refused():
    reason = edit_collision_reason(WEEKLY_ROWS, "2026-12-11", "2026-12-07", "one", 7)
    assert reason and "\u2014" not in reason and "this and future" in reason
    assert "this and future" not in edit_collision_reason(WEEKLY_ROWS, "2026-12-11", "2026-12-07", "future", 7)


def test_edit_outside_half_an_interval_is_allowed():
    assert edit_collision_reason(WEEKLY_ROWS, "2026-12-11", "2026-12-08", "one", 7) is None


def test_future_scope_only_counts_earlier_neighbours():
    # 11 Dec to 17 Dec is next to 18 Dec, which moves with the anchor, so it is fine.
    assert edit_collision_reason(WEEKLY_ROWS, "2026-12-11", "2026-12-17", "future", 7) is None
    assert edit_collision_reason(WEEKLY_ROWS, "2026-12-11", "2026-12-07", "future", 7)


def test_edited_neighbour_does_not_block():
    rows = [{**WEEKLY_ROWS[0], "edited": True}, WEEKLY_ROWS[1]]
    assert edit_collision_reason(rows, "2026-12-11", "2026-12-07", "one", 7) is None


def test_month_end_to_first_reanchor_is_allowed():
    rows = [{"occurrence_id": d, "date": d, "edited": False} for d in ("2026-10-30", "2026-11-30", "2026-12-31")]
    assert edit_collision_reason(rows, "2026-11-30", "2026-12-01", "future", 30) is None
    assert edit_collision_reason(rows, "2026-11-30", "2026-12-01", "one", 30) is None
