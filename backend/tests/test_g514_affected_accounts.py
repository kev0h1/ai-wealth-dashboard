"""G514: edit and dismiss receipts list the accounts whose figures can move.

Stored results only (H145): no cashflow build and no cover-plan build on the
request path, proved by stubs that fail the test if they are called. No database."""
import asyncio

import pytest

import app.routers.analytics as analytics
import app.routers.card_terms as card_terms
import app.routers.companion as companion
import app.services.affected_accounts as aa
import app.services.warmup as warmup

UID = "fixture-user@example.com"
USER = {"email": UID}
CHECKING, SAVINGS, JOINT, CARD, FOREIGN, OTHER = "a1", "a2", "a3", "a4", "zz9", "a5"
OWNED = [CHECKING, SAVINGS, JOINT, CARD, OTHER]


class _Cur:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, n):
        return list(self.docs)


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])

    async def find_one(self, q=None, projection=None):
        return self.docs[0] if self.docs else None

    def find(self, q=None, projection=None):
        return _Cur(self.docs)

    async def update_one(self, filt, update, upsert=False):
        pass

    async def delete_many(self, q):
        pass


def _patterns():
    return {"_id": UID, "recurring_spend": [
        {"key": "RENT", "account_id": CHECKING},
        {"key": "SUB", "account_id": OTHER},
        {"key": "CARD PAY", "account_id": CHECKING, "card_dest_account_id": CARD},
    ], "recurring_income": []}


@pytest.fixture
def h(monkeypatch):
    s = type("S", (), {})()
    s.plan = {"items": [], "account_eligibility": {}}
    s.version = 1
    s.terms = {}
    monkeypatch.setattr(aa, "cashflow_cache_col", _Col([_patterns()]))
    monkeypatch.setattr(aa, "accounts_col", _Col([{"_id": i} for i in OWNED]))
    monkeypatch.setattr(aa, "yapily_accounts_col", _Col([]))
    monkeypatch.setattr(aa, "card_terms_col", _Col([]))

    async def aget(name, uid, ttl=None):
        assert name == "cover_plan"
        return s.plan

    async def ainvalidate(uid):
        s.version += 1
        return s.version

    async def boom(*a, **k):
        raise AssertionError("a full build ran on the request path")

    async def warm(uid, include_cover_plan=True):
        return {}

    monkeypatch.setattr(aa.response_cache, "aget", aget)
    monkeypatch.setattr(analytics.response_cache, "ainvalidate", ainvalidate)
    monkeypatch.setattr(analytics, "_build_cashflow_response", boom)
    monkeypatch.setattr(companion, "build_cover_plan_payload", boom)
    monkeypatch.setattr(companion, "compute_today_items", boom)
    monkeypatch.setattr(warmup, "warm_user", warm)
    monkeypatch.setattr(analytics, "upcoming_overrides_col", _Col())
    monkeypatch.setattr(analytics, "upcoming_rules_col", _Col())
    monkeypatch.setattr(analytics, "preferences_col", _Col([{"user_id": UID}]))
    monkeypatch.setattr(analytics, "cashflow_cache_col", _Col([_patterns()]))
    analytics._override_warm.clear()

    async def stored_rows(uid, key, cached):
        return []
    monkeypatch.setattr(analytics, "_series_rows", stored_rows)
    return s


def _run(coro):
    async def go():
        out = await coro
        await analytics._drain_override_warm()
        return out
    return asyncio.run(go())


def _move(src, dst):
    return {"type": "move", "moves": [{"move_map": {"from": {"account_id": src}, "to": {"account_id": dst}}}]}


def test_account_with_no_moves_affects_only_itself(h):
    out = _run(analytics.skip_occurrence({"key": "SUB", "date": "2026-12-11"}, USER))
    assert out["affected_account_ids"] == [OTHER]
    assert out["data_version"] == 2 and out["refreshing"] is True


def test_cover_move_lists_source_and_destination(h):
    h.plan = {"items": [_move(SAVINGS, CHECKING)], "account_eligibility": {}}
    out = _run(analytics.edit_upcoming({"key": "RENT", "date": "2026-12-11", "new_amount": 9}, USER))
    assert out["affected_account_ids"] == sorted([CHECKING, SAVINGS])


def test_move_from_the_paying_account_lists_its_destination(h):
    h.plan = {"items": [_move(CHECKING, JOINT), _move(SAVINGS, OTHER)], "account_eligibility": {}}
    out = _run(analytics.clear_override({"key": "RENT", "date": "2026-12-11"}, USER))
    assert out["affected_account_ids"] == sorted([CHECKING, JOINT])


def test_earmark_links_are_listed(h):
    h.plan = {"items": [], "account_eligibility": {
        SAVINGS: {"earmarks_out": [{"to_account_id": CHECKING, "amount": 20}]},
        JOINT: {"covered_by_move": {"from": [{"account_id": CHECKING}]}},
        OTHER: {"earmarks_out": [{"to_account_id": SAVINGS}]},
    }}
    ids = _run(aa.affected_for_series(UID, "RENT"))
    assert ids == sorted([CHECKING, SAVINGS, JOINT])  # OTHER's earmark touches neither seed


def test_card_bill_edit_includes_payer_and_card(h, monkeypatch):
    monkeypatch.setattr(aa, "card_terms_col", _Col([{"payment_account_id": CHECKING}]))
    h.plan = {"items": [_move(SAVINGS, CHECKING)], "account_eligibility": {}}
    ids = _run(aa.affected_for_series(UID, f"card-statement:{CARD}:2026-12-01"))
    assert ids == sorted([CARD, CHECKING, SAVINGS])
    # a learned card repayment series names the card it pays as well
    assert _run(aa.affected_for_series(UID, "CARD PAY")) == sorted([CARD, CHECKING, SAVINGS])


def test_card_terms_receipt_carries_ids(h, monkeypatch):
    monkeypatch.setattr(aa, "card_terms_col", _Col([{"payment_account_id": CHECKING}]))
    monkeypatch.setattr(card_terms, "card_terms_col", _Col([{"payment_account_id": CHECKING}]))
    monkeypatch.setattr(card_terms, "_serialize_terms", lambda d: {})
    out = _run(card_terms._update_scoped_terms(UID, CARD, {"statement_amount_override": None}, {}))
    assert out["affected_account_ids"] == sorted([CARD, CHECKING])
    assert out["data_version"] == 2 and out["status"] == "ok"


def test_missing_stored_plan_falls_back_to_every_account(h):
    h.plan = None
    out = _run(analytics.skip_occurrence({"key": "RENT", "date": "2026-12-11"}, USER))
    assert out["affected_account_ids"] is None and out["ok"] is True


def test_unresolvable_payer_falls_back_to_every_account(h):
    assert _run(aa.affected_for_series(UID, "NOT A KNOWN SERIES")) is None
    assert _run(aa.affected_for_series(UID, f"card-statement:{CARD}:2026-12-01")) is None  # no payer stored


def test_failure_falls_back_to_every_account(h, monkeypatch):
    async def bad(*a, **k):
        raise RuntimeError("store down")
    monkeypatch.setattr(aa.response_cache, "aget", bad)
    assert _run(aa.affected_for_series(UID, "RENT")) is None


def test_foreign_account_is_never_listed(h):
    h.plan = {"items": [_move(FOREIGN, CHECKING)], "account_eligibility": {
        CHECKING: {"earmarks_out": [{"to_account_id": FOREIGN}]}}}
    ids = _run(aa.affected_for_series(UID, "RENT"))
    assert ids == [CHECKING] and FOREIGN not in ids


def test_no_full_build_on_any_route(h):
    # The stubs in the fixture raise if a cashflow or cover plan build runs.
    h.plan = {"items": [_move(SAVINGS, CHECKING)], "account_eligibility": {}}
    for coro in (
        analytics.edit_upcoming({"key": "RENT", "date": "2026-12-11", "new_amount": 5}, USER),
        analytics.clear_override({"key": "RENT", "date": "2026-12-11"}, USER),
        analytics.skip_occurrence({"key": "RENT", "date": "2026-12-11"}, USER),
    ):
        assert _run(coro)["affected_account_ids"] == sorted([CHECKING, SAVINGS])


def test_dismiss_reads_the_series_before_the_rebuild_removes_it(h, monkeypatch):
    h.plan = {"items": [_move(SAVINGS, CHECKING)], "account_eligibility": {}}
    calls = []

    async def rebuild(uid, clear_ai_cache=True):
        calls.append(uid)
        analytics.cashflow_cache_col.docs[0]["recurring_spend"] = []  # the dismissed series is gone afterwards
        aa.cashflow_cache_col.docs[0]["recurring_spend"] = []

    monkeypatch.setattr(analytics, "compute_and_cache_cashflow", rebuild)
    out = _run(analytics.dismiss_recurring({"key": "RENT"}, USER))
    assert calls == [UID]
    assert out["affected_account_ids"] == sorted([CHECKING, SAVINGS])
