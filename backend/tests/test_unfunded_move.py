"""Unit tests for the `unfunded_move` companion item — a deliberate, narrow
owner extension of the movement doctrine (Kevin, 2026-08-27; see
app/services/companion.py section 5d).

Standing doctrine (untouched everywhere else): a movement bounce never
counts as at-risk/RED and never resurrects the "move money" recommendation
(`_gate_recommendation` gate (b)) — a bounced own-transfer has no fee and no
credit damage. What's new is narrower: a movement that is BOTH pending
(due date arrived/passed, nothing observed) AND unfundable per the SAME
conservative walk (present in `bounced_bills`) is a genuine call to
action — fund it, do it anyway, or skip it — surfaced as one aggregated
QUIET card with a per-move SKIP that reuses the existing
`/cashflow/skip-occurrence` per-occurrence override endpoint.

No mongomock is available in this environment, so DB-touching collections
are replaced with tiny in-memory fakes, following the same local-copy
convention `test_internal_inflows.py` already established for this file's
neighbours (`FakeCol` / `_match` / `_FakeCursor` are NOT shared across test
files by convention here).
"""
import asyncio
from datetime import date, timedelta

import app.services.companion as companion
import app.db.collections as db_collections
from app.services.categories import MOVEMENT

UID = "kevin"


# ── Generic fake-Mongo plumbing (subset matcher + collection) ───────────────

def _match(doc: dict, query: dict) -> bool:
    for key, cond in query.items():
        if key == "$or":
            if not any(_match(doc, sub) for sub in cond):
                return False
            continue
        val = doc.get(key)
        if isinstance(cond, dict):
            if "$in" in cond and val not in cond["$in"]:
                return False
            if "$ne" in cond and val == cond["$ne"]:
                return False
            if "$exists" in cond and (key in doc) != cond["$exists"]:
                return False
        else:
            if val != cond:
                return False
    return True


class _FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    async def to_list(self, n):
        return list(self._docs)

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for d in self._docs:
            yield d


class _ModifiedResult:
    def __init__(self, n):
        self.modified_count = n


class FakeCol:
    """Stand-in for a Motor collection — enough of `.find()`/`.find_one()`/
    `.update_one()`/`.update_many()` to drive the real code under test."""

    def __init__(self, docs=None):
        self.docs = list(docs or [])

    def find(self, query=None, projection=None):
        query = query or {}
        return _FakeCursor([d for d in self.docs if _match(d, query)])

    async def find_one(self, query=None, projection=None):
        query = query or {}
        for d in self.docs:
            if _match(d, query):
                return d
        return None

    async def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if _match(d, filt):
                self._apply(d, update)
                return
        if upsert:
            new_doc = dict(filt)
            self._apply(new_doc, update)
            self.docs.append(new_doc)

    async def update_many(self, filt, update):
        n = 0
        for d in self.docs:
            if _match(d, filt):
                self._apply(d, update)
                n += 1
        return _ModifiedResult(n)

    @staticmethod
    def _apply(d, update):
        for k, v in (update.get("$set") or {}).items():
            d[k] = v
        for k, v in (update.get("$setOnInsert") or {}).items():
            d.setdefault(k, v)
        for k, v in (update.get("$addToSet") or {}).items():
            d.setdefault(k, [])
            if v not in d[k]:
                d[k].append(v)


TODAY = date.today()


def _mv_bill(name, amount, account_id, *, pending, days_away=0, days_past_due=0,
             dest_account_id=None, original_date=None):
    """A movement-kind bill dict shaped like analytics.py's raw_bills entries
    — the only fields companion.py's unfunded_move branch reads."""
    disp = TODAY + timedelta(days=days_away)
    return {
        "name": name, "amount": amount, "days_away": days_away,
        "account_id": account_id, "account_name": account_id, "account_bank": "Bank",
        "account_balance": 100.0, "is_credit_card": False, "kind": MOVEMENT,
        "category": "Transfer", "edited": False, "rule_label": None,
        "pending": pending, "days_past_due": days_past_due,
        "expected_date": disp.isoformat(),
        "original_date": original_date,
        "dest_account_id": dest_account_id,
        "dest_account_spendable": True,
    }


def _commitment_bill(name, amount, account_id, days_away):
    """A plain (non-movement) bill — used to give a payday-plan destination
    something to fund, and as the "real bill" control in the movement-only
    doctrine check."""
    disp = TODAY + timedelta(days=days_away)
    return {
        "name": name, "amount": amount, "days_away": days_away,
        "account_id": account_id, "account_name": account_id, "account_bank": "Bank",
        "account_balance": 100.0, "is_credit_card": False, "kind": "commitment",
        "category": "Bills", "edited": False, "rule_label": None,
        "pending": days_away <= 0, "days_past_due": 0,
        "expected_date": disp.isoformat(), "original_date": None,
        "dest_account_id": None, "dest_account_spendable": None,
    }


def _account(acct_id, balance, provider="barclays", name=None, subtype="TRANSACTION", atype="BANK"):
    return {
        "_id": acct_id, "user_id": UID, "name": name or acct_id, "balance": balance,
        "subtype": subtype, "type": atype, "provider": provider,
    }


def _run(monkeypatch, bills, *, accounts=None, payday_window=False,
         income_streams=None, window_income=None, companion_items=None,
         late_income=None, show_regular_card=True):
    """Full-stack harness: patches every collection compute_today_items
    touches and calls it for real, following test_internal_inflows.py's
    `_run_compute_today_items` pattern (extended with `accounts_col` so the
    payday-plan / account-lookup branches this item interacts with can be
    driven from a test)."""
    import app.services.pay_period as pay_period
    import app.services.income as income

    monkeypatch.setattr(income, "get_confirmed_payday", lambda prefs, today_d: None)
    monkeypatch.setattr(pay_period, "_next_payday", lambda today_d, pay_cfg: today_d + timedelta(days=10))
    if payday_window:
        monkeypatch.setattr(
            pay_period, "get_pay_period_for_date",
            lambda today_d, pay_cfg: (today_d, today_d + timedelta(days=27)),
        )
    else:
        monkeypatch.setattr(
            pay_period, "get_pay_period_for_date",
            lambda today_d, pay_cfg: (today_d - timedelta(days=10), today_d + timedelta(days=17)),
        )

    monkeypatch.setattr(companion, "accounts_col", FakeCol(accounts or []))
    monkeypatch.setattr(companion, "yapily_accounts_col", FakeCol([]))
    monkeypatch.setattr(companion, "manual_accounts_col", FakeCol([]))
    monkeypatch.setattr(companion, "companion_items_col", FakeCol(companion_items or []))
    monkeypatch.setattr(companion, "behaviour_portrait_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "savings_insights_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "card_terms_col", FakeCol([]))
    monkeypatch.setattr(companion, "cashflow_cache_col", FakeCol([{"_id": UID}]))
    monkeypatch.setattr(companion, "preferences_col", FakeCol([
        {"user_id": UID, "income_streams": income_streams or []}
    ]))
    monkeypatch.setattr(companion, "transactions_col", FakeCol([]))
    # Cover-plan source safety reads active allocations before it evaluates
    # any movement. Keep this focused suite hermetic instead of allowing the
    # imported router helper to reach the configured Mongo client.
    async def no_active_allocations(uid):
        return []
    monkeypatch.setattr(companion, "list_active_allocations", no_active_allocations)
    # app.services.pace imports its OWN module-level cashflow_cache_col /
    # transactions_col / yapily_transactions_col / preferences_col (from
    # app.db.collections, at import time), read/written by
    # compute_today_items's rhythm-checkpoint pass via
    # pace._read_cached_baseline / _write_cached_baseline. Patching only
    # `companion`'s names left this write path pointed at the REAL database
    # (root cause of a "kevin" fixture doc found polluting the live
    # cashflow_cache collection, 2026-08-28) — patch pace's own references
    # too so this suite never touches Mongo.
    import app.services.pace as pace_module
    import app.services.categories as categories_module
    import app.services.checkpoints as checkpoints_module
    import app.services.debt_plan as debt_plan_module
    monkeypatch.setattr(pace_module, "cashflow_cache_col", FakeCol([{"_id": UID}]))
    monkeypatch.setattr(pace_module, "preferences_col", FakeCol([{"user_id": UID}]))
    monkeypatch.setattr(pace_module, "transactions_col", FakeCol([]))
    monkeypatch.setattr(pace_module, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(categories_module, "user_categories_col", FakeCol([]))
    monkeypatch.setattr(checkpoints_module, "preferences_col", FakeCol([{"user_id": UID}]))
    monkeypatch.setattr(checkpoints_module, "checkpoints_col", FakeCol([]))
    monkeypatch.setattr(checkpoints_module, "category_intent_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "transactions_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "commitments_col", FakeCol([]))
    async def no_debt_plan(uid):
        return {"totals": {"verdict": "good"}, "cards": []}
    monkeypatch.setattr(debt_plan_module, "get_debt_plan_cached", no_debt_plan)

    async def fake_resp(cached, uid=None, prefs=None):
        return {
            "upcoming_bills": bills,
            "upcoming_income": window_income or [],
            "internal_inflows": [],
            # G163/G167 interim lapse signal — see analytics._late_reliable_income.
            "late_income": late_income or [],
        }

    monkeypatch.setattr(companion, "_build_cashflow_response", fake_resp)

    if not show_regular_card:
        # G438: with no own-account exemption a bounced own transfer gets the
        # regular move card. The quiet `unfunded_move` item now fires only when
        # that card is not shown (dismissed or capped), so these tests force
        # exactly that state with the gate's own empty fallback.
        monkeypatch.setattr(companion, "_gate_regular_move_cards", _no_regular_cards)

    items = asyncio.run(companion.compute_today_items(UID, persist=True))
    return items, companion.companion_items_col


async def _no_regular_cards(**_kwargs):
    return companion._RegularMoveCardGate({}, {}, 0)


def _find(items, item_type):
    return next((i for i in items if i["type"] == item_type), None)


# ── Trigger: all four quadrants (pending × bounced) ─────────────────────────

def test_pending_and_bounced_fires():
    """Both conditions true: overdue movement, walk says the source can't
    fund it — the exact Kevin scenario (HSBC/Monzo transfers, short account)."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_past_due=9, original_date="2026-08-18")]
        items, _ = _run(mp, bills, accounts=accounts, show_regular_card=False)
        item = _find(items, "unfunded_move")
        assert item is not None
        assert item["moves"][0]["key"] == "KEVIN MAINGI HSBC FT"
        assert item["moves"][0]["source_account_id"] == "barclays"
        assert item["estimated"] is False
    finally:
        mp.undo()


def test_pending_but_fundable_does_not_fire():
    """Overdue, but the account genuinely holds enough — Planning's own
    pending copy already covers "late", this must not also fire."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 500.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_past_due=9, original_date="2026-08-18")]
        items, _ = _run(mp, bills, accounts=accounts)
        assert _find(items, "unfunded_move") is None
    finally:
        mp.undo()


def test_bounced_but_not_yet_due_does_not_fire():
    """Unfundable per the walk, but not due yet — payday may still fund it;
    the sims already reason about that, so this must not jump the gun."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 5.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=False, days_away=3)]
        items, _ = _run(mp, bills, accounts=accounts)
        assert _find(items, "unfunded_move") is None
    finally:
        mp.undo()


def test_neither_pending_nor_bounced_does_not_fire(monkeypatch):
    mp = monkeypatch
    accounts = [_account("barclays", 500.0)]
    bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                       pending=False, days_away=5)]
    items, _ = _run(mp, bills, accounts=accounts)
    assert _find(items, "unfunded_move") is None


# ── G163: confirmed same-day income covers a pending move; lapsed income
# names itself on the card ───────────────────────────────────────────────

def test_pending_move_covered_by_same_day_confirmed_income_does_not_fire():
    """G481 (Kevin 2026-11-20): money in only offsets payments and no timing is involved, so a confirmed
    income expected TOMORROW covers a movement due today and nothing fires; income dated TODAY counts on no
    walk until it has posted (it may already be in the balance), so it no longer covers one (see the sibling
    test below). Original G163 note, Kevin, 2026-09-24: "the AI should know money is coming in so perhaps
    I shouldn't flag this, it only becomes a problem the day after." A
    movement due TODAY on a source account that's short on its own, but a
    confirmed income stream is ALSO expected into that exact account today
    — the single G163 walk (credits before debits on a shared day) covers
    it, so it never lands in `bounced_bills` and `unfunded_move` never
    fires. Before G163 this was indistinguishable from a genuine bounce,
    since the walk always processed the bill first."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_away=0)]
        window_income = [{
            "name": "Salary", "amount": 200.0, "days_away": 1, "account_id": "barclays",
            "account_name": "Barclays Current", "expected_date": "2030-01-01",
        }]
        items, _ = _run(
            mp, bills, accounts=accounts,
            income_streams=[{"key": "Salary", "status": "confirmed"}],
            window_income=window_income,
        )
        assert _find(items, "unfunded_move") is None
    finally:
        mp.undo()


def test_income_dated_today_no_longer_covers_a_pending_move_due_today():
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays", pending=True, days_away=0)]
        window_income = [{
            "name": "Salary", "amount": 200.0, "days_away": 0, "account_id": "barclays",
            "account_name": "Barclays Current", "expected_date": "2030-01-01",
        }]
        items, _ = _run(
            mp, bills, accounts=accounts,
            income_streams=[{"key": "Salary", "status": "confirmed"}],
            window_income=window_income,
        )
        # 20 cash, 81.67 due today, the 200 dated today is not money in until it has posted: the account is
        # short (62 after rounding), so the cover plan speaks for it with a move card.
        assert _find(items, "move") is not None and "short" in _find(items, "move")["headline"]
    finally:
        mp.undo()


def test_lapsed_income_names_the_late_pay():
    """Same shortfall shape as `test_pending_and_bounced_fires` (no income
    at all covers it this time, so the card fires as usual), but
    `resp["late_income"]` (the G163 interim lapse signal — see
    `analytics._late_reliable_income`) carries an entry for this exact
    source account. The card's body must name the late pay, not just say
    the move "may not have the funds"."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_past_due=9, original_date="2026-08-18")]
        late_income = [{
            "key": "Salary", "label": "Salary", "amount": 2000.0,
            "expected_date": "2026-08-20", "days_late": 3, "account_id": "barclays",
        }]
        items, _ = _run(mp, bills, accounts=accounts, late_income=late_income, show_regular_card=False)
        item = _find(items, "unfunded_move")
        assert item is not None
        assert "Salary pay was expected" in item["body"]
        assert "has not arrived yet" in item["body"]
        assert "~£2,000" in item["body"]
        assert "—" not in item["body"]  # house style: no em-dashes in user-facing copy
    finally:
        mp.undo()


def test_lapsed_detected_income_names_it_without_calling_it_pay():
    """G167: a merely DETECTED (unconfirmed) reliable pattern gets the same
    treatment as a confirmed stream, but the sentence must not call it
    "pay" — the user never confirmed it as income, only Sorted noticed the
    pattern. `source: "detected"` selects the "from {label}" wording."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_past_due=9, original_date="2026-08-18")]
        late_income = [{
            "key": "FREELANCE CLIENT", "label": "Freelance Client", "amount": 800.0,
            "expected_date": "2026-08-20", "days_late": 3, "account_id": "barclays",
            "source": "detected",
        }]
        items, _ = _run(mp, bills, accounts=accounts, late_income=late_income, show_regular_card=False)
        item = _find(items, "unfunded_move")
        assert item is not None
        assert "Freelance Client pay was expected" not in item["body"]
        assert "from Freelance Client was expected" in item["body"]
        assert "has not arrived yet" in item["body"]
        assert "~£800" in item["body"]
        assert "—" not in item["body"]  # house style: no em-dashes in user-facing copy
    finally:
        mp.undo()


# ── Aggregation ───────────────────────────────────────────────────────────

def test_two_qualifying_moves_aggregate_into_one_item(monkeypatch):
    mp = monkeypatch
    accounts = [_account("barclays", 20.0)]
    bills = [
        _mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                 pending=True, days_past_due=9, original_date="2026-08-18"),
        _mv_bill("K MONZO TEST FT", 77.0, "barclays",
                 pending=True, days_past_due=1, original_date="2026-08-26"),
    ]
    items, _ = _run(mp, bills, accounts=accounts, show_regular_card=False)
    unfunded = [i for i in items if i["type"] == "unfunded_move"]
    assert len(unfunded) == 1
    assert len(unfunded[0]["moves"]) == 2
    assert "2 planned moves" in unfunded[0]["headline"]
    # Soonest-due first.
    assert unfunded[0]["moves"][0]["key"] == "KEVIN MAINGI HSBC FT"


# ── Fingerprint stability across runs ────────────────────────────────────

def test_fingerprint_stable_across_runs_upserts_not_duplicates(monkeypatch):
    mp = monkeypatch
    accounts = [_account("barclays", 20.0)]
    bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                       pending=True, days_past_due=9, original_date="2026-08-18")]
    items1, col = _run(mp, bills, accounts=accounts, show_regular_card=False)
    first_id = _find(items1, "unfunded_move")["id"]
    # Second run reuses whatever the first run persisted.
    stored_docs = list(col.docs)
    items2, col2 = _run(mp, bills, accounts=accounts, companion_items=stored_docs, show_regular_card=False)
    second_id = _find(items2, "unfunded_move")["id"]
    assert first_id == second_id
    unfunded_docs = [d for d in col2.docs if d.get("type") == "unfunded_move"]
    assert len(unfunded_docs) == 1


# ── Resolution when skipped/observed ─────────────────────────────────────

def test_resolves_when_the_move_no_longer_qualifies():
    """Simulates the per-occurrence skip endpoint's effect (the skipped
    occurrence simply stops appearing in upcoming_bills, exactly like
    `_apply_overrides_to_occurrence`'s skip branch does upstream): the next
    compute must not linger on the old card, and the stale doc must not
    stay "active"."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_past_due=9, original_date="2026-08-18")]
        items1, col = _run(mp, bills, accounts=accounts, show_regular_card=False)
        assert _find(items1, "unfunded_move") is not None
        stored_docs = list(col.docs)

        # The move is now gone from upcoming_bills (skipped or observed).
        items2, col2 = _run(mp, [], accounts=accounts, companion_items=stored_docs, show_regular_card=False)
        assert _find(items2, "unfunded_move") is None
        stale = [d for d in col2.docs if d.get("type") == "unfunded_move"]
        assert stale and all(d["status"] != "active" for d in stale)
    finally:
        mp.undo()


def test_reopens_under_a_new_id_after_dismissal():
    """A genuinely NEW unfunded move (different account+name+amount set)
    after an old one was dismissed must still raise — dismissal is
    permanent by id, per this file's existing convention (see
    `_get_dismissed`/`dismiss_item`), and the fingerprint changing for a
    materially different move set is what makes that work here."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills1 = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                            pending=True, days_past_due=9, original_date="2026-08-18")]
        items1, col = _run(mp, bills1, accounts=accounts, show_regular_card=False)
        old_id = _find(items1, "unfunded_move")["id"]

        # Dismiss it.
        dismissed_doc = {"_id": f"dismissed:{UID}", "ids": [old_id]}
        stored_docs = list(col.docs) + [dismissed_doc]

        # A different movement now qualifies.
        bills2 = [_mv_bill("K MONZO TEST FT", 77.0, "barclays",
                            pending=True, days_past_due=1, original_date="2026-08-26")]
        items2, _ = _run(mp, bills2, accounts=accounts, companion_items=stored_docs, show_regular_card=False)
        new_item = _find(items2, "unfunded_move")
        assert new_item is not None
        assert new_item["id"] != old_id
    finally:
        mp.undo()


# ── Payday-plan overlap exclusion ────────────────────────────────────────

def test_excluded_when_its_destination_is_funded_by_the_live_payday_plan():
    """The transfer's learned destination is already getting money from the
    live payday plan this window (move > 0 in `dests`) — describing the
    same move twice would double-describe it, so unfunded_move must yield."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0), _account("hsbc_dest", 0.0, provider="hsbc")]
        bills = [
            _mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                     pending=True, days_past_due=9, dest_account_id="hsbc_dest",
                     original_date="2026-08-18"),
            # A real bill on hsbc_dest guarantees the plan gives it a
            # positive move (via the trim's own bills-floor) regardless of
            # how tight the salary account's distributable is — isolates
            # this test to the overlap exclusion itself, not trim edge cases.
            _commitment_bill("Council Tax", 40.0, "hsbc_dest", days_away=5),
        ]
        window_income = [{
            "name": "Salary", "amount": 2000.0, "days_away": 10, "account_id": "barclays",
            "account_name": "Barclays Current",
        }]
        items, _ = _run(
            mp, bills, accounts=accounts, payday_window=True,
            income_streams=[{"key": "Salary", "status": "confirmed"}],
            window_income=window_income,
        )
        # The plan card fired and IS funding hsbc_dest.
        plan = _find(items, "payday_plan")
        assert plan is not None
        assert any(d["account_id"] == "hsbc_dest" and d["move"] > 0 for d in plan["dests"])
        # unfunded_move must not double-describe the same move.
        assert _find(items, "unfunded_move") is None
    finally:
        mp.undo()


# ── Movement red-path suppression untouched ──────────────────────────────

def test_a_bounced_own_transfer_gets_an_ordinary_move_card():
    """G438 (Kevin 2026-11-07): there is no own-account exemption. A pending
    own transfer its account cannot fund is an ordinary shortfall: the regular
    move card speaks for it (with the per-occurrence skip on its row), and the
    quiet unfunded_move item stays out because that card is shown."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 5.0)]
        bills = [_mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                           pending=True, days_past_due=9, original_date="2026-08-18")]
        items, _ = _run(mp, bills, accounts=accounts)
        assert _find(items, "move") is not None
        assert _find(items, "unfunded_move") is None
    finally:
        mp.undo()


def test_movement_and_real_bill_share_one_canonical_move_card():
    """A bounced overdue movement plus real period payments on one account
    is one funding problem, not two competing transfers. The regular card
    owns the arithmetic and carries the movement occurrence for skipping."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [
            _account("barclays", 20.0),
            _account("hsbc", 500.0, name="HSBC Current", provider="hsbc"),
        ]
        bills = [
            _mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                     pending=True, days_past_due=9, original_date="2026-08-18"),
            _commitment_bill("Council Tax", 50.0, "barclays", days_away=0),
        ]
        items, _ = _run(mp, bills, accounts=accounts)
        moves = [item for item in items if item["type"] == "move"]
        assert len(moves) == 1
        move = moves[0]
        assert _find(items, "unfunded_move") is None
        assert move["amount"] == 125  # £20 held against £131.67 due, plus £10 buffer.
        assert move["moves"][0]["amount"] == 125
        rows = {row["label"]: row for row in move["plan_dest"]["bills"]}
        overdue = rows["Kevin Maingi Hsbc"]
        assert overdue == {
            "label": "Kevin Maingi Hsbc",
            "amount": 82,
            "key": "KEVIN MAINGI HSBC FT",
            "occurrence_id": "2026-08-18",
            "expected_date": "2026-08-18",
            "days_past_due": 9,
            "can_skip": True,
        }
        assert rows["Council Tax"]["expected_date"] == TODAY.isoformat()
        assert "can_skip" not in rows["Council Tax"]
    finally:
        mp.undo()


def test_multiple_overdue_movements_and_future_bill_stay_on_one_card(monkeypatch):
    accounts = [
        _account("premier", 10.0, name="Premier Current"),
        _account("hsbc", 1_000.0, name="HSBC Current", provider="hsbc"),
    ]
    bills = [
        _mv_bill("FIRST MOVE", 40.0, "premier", pending=True,
                 days_past_due=4, original_date="2026-09-01"),
        _mv_bill("SECOND MOVE", 30.0, "premier", pending=True,
                 days_past_due=2, original_date="2026-09-03"),
        _commitment_bill("Broadband", 50.0, "premier", days_away=3),
    ]
    items, _ = _run(monkeypatch, bills, accounts=accounts)
    moves = [item for item in items if item["type"] == "move"]
    assert len(moves) == 1
    assert _find(items, "unfunded_move") is None
    payments = moves[0]["plan_dest"]["bills"]
    skippable = {row["key"]: row for row in payments if row.get("can_skip")}
    assert set(skippable) == {"FIRST MOVE", "SECOND MOVE"}
    assert skippable["FIRST MOVE"]["expected_date"] == "2026-09-01"
    assert skippable["SECOND MOVE"]["expected_date"] == "2026-09-03"
    assert all(row["can_skip"] is True for row in skippable.values())
    ordinary = next(row for row in payments if row["label"] == "Broadband")
    assert ordinary["expected_date"] == (TODAY + timedelta(days=3)).isoformat()
    assert "can_skip" not in ordinary


def test_due_today_movement_keeps_skip_on_canonical_card(monkeypatch):
    """The existing due-or-overdue skip contract survives consolidation."""
    accounts = [
        _account("premier", 10.0, name="Premier Current"),
        _account("hsbc", 1_000.0, name="HSBC Current", provider="hsbc"),
    ]
    bills = [
        _mv_bill("MOVE TODAY", 40.0, "premier", pending=True,
                 days_away=0, days_past_due=0),
        _commitment_bill("Broadband", 50.0, "premier", days_away=3),
    ]

    items, _ = _run(monkeypatch, bills, accounts=accounts)
    moves = [item for item in items if item["type"] == "move"]
    assert len(moves) == 1
    assert _find(items, "unfunded_move") is None
    due_today = next(
        row for row in moves[0]["plan_dest"]["bills"]
        if row["label"] == "Move Today"
    )
    assert due_today["expected_date"] == TODAY.isoformat()
    assert due_today["days_past_due"] == 0
    assert due_today["can_skip"] is True


def test_mixed_account_without_a_safe_source_still_has_one_skippable_card(monkeypatch):
    accounts = [_account("premier", 10.0, name="Premier Current")]
    bills = [
        _mv_bill("PREMIER MOVE", 40.0, "premier", pending=True,
                 days_past_due=2, original_date="2026-09-02"),
        _commitment_bill("Council Tax", 50.0, "premier", days_away=1),
    ]
    items, _ = _run(monkeypatch, bills, accounts=accounts)
    moves = [item for item in items if item["type"] == "move"]
    assert len(moves) == 1
    assert _find(items, "unfunded_move") is None
    assert moves[0]["action"] is None
    skippable = [row for row in moves[0]["plan_dest"]["bills"] if row.get("can_skip")]
    assert [(row["key"], row["expected_date"]) for row in skippable] == [
        ("PREMIER MOVE", "2026-09-02"),
    ]


# ── G71: the shadow simulation and the real emission gate must be ONE
# decision, not two hand-aligned copies (backend/app/services/companion.py
# section 5d vs section 6). Before the fix, each ran its OWN independent
# `companion_items_col.find_one` probe for the SAME `_id` — one from the
# unfunded_move shadow in 5d, a second later from the real gate in 6. On a
# single-worker event loop a concurrent write (another request marking the
# card auto-verified/dismissed) can land between those two awaits, so the
# two probes can observe two different answers to the same question.
# `_FlippingCol` reproduces that race deterministically: the FIRST find_one
# for a `move:`/`plan:` item id sees "not done" (nothing stored yet — this
# is exactly the shadow's own probe in 5d, which runs first), every
# SUBSEQUENT find_one for that same id sees "done" (a concurrent write
# landed) — this is the real gate's probe in section 6, which runs after.
class _FlippingCol(FakeCol):
    def __init__(self, docs=None):
        super().__init__(docs)
        self._calls_by_id: dict = {}

    async def find_one(self, query=None, projection=None):
        query = query or {}
        _id = query.get("_id")
        if isinstance(_id, str) and (_id.startswith("move:") or _id.startswith("plan:")):
            n = self._calls_by_id.get(_id, 0)
            self._calls_by_id[_id] = n + 1
            if n >= 1:
                return {"_id": _id, "uid": query.get("uid"), "status": "done"}
        return await super().find_one(query, projection)


def test_shadow_and_real_gate_cannot_disagree_under_a_racing_probe(monkeypatch):
    """Regression for G71. Two destinations qualify for BOTH the regular
    cover-plan card and the unfunded_move shadow's suppression check: one
    plain movement-only account (barclays, item id `move:...`) and one
    account with a real bill alongside the movement (hsbc, item id
    `plan:...`) so both `_id` prefixes the gate produces are exercised.
    Under the racing collection, the OLD two-probe code silently dropped
    BOTH the regular card and the standalone skip for at least one of these
    destinations (the shadow's probe said "will emit" so it suppressed
    itself, then the real gate's own later probe saw the same id as
    already "done" and skipped emitting it too) — neither card is shown,
    which is the exact "moved money it didn't need to, or wasn't told
    about a move it did need to make" failure class G70 exists to catch.
    The fix makes both call sites share ONE precomputed decision (one
    find_one per destination, not two), so they cannot see different
    answers to the same question regardless of what the store does
    concurrently: for every qualifying destination, EXACTLY ONE of
    {regular card, standalone unfunded_move mention} is present, never
    neither and never both."""
    accounts = [
        _account("barclays", 20.0),
        _account("hsbc", 500.0, name="HSBC Current", provider="hsbc"),
        _account("premier", 10.0, name="Premier Current"),
    ]
    bills = [
        # barclays: movement-only, no other bill on the account — a plain
        # `move:{dest}:...` id (no legs -> "no viable source" branch, since
        # 20.0 alone doesn't cover a fresh moved-money computation here;
        # what matters is the item id prefix and the race, not the amount).
        _mv_bill("BARCLAYS MOVE", 40.0, "premier", pending=True,
                 days_past_due=2, original_date="2026-09-02"),
        _commitment_bill("Council Tax", 50.0, "premier", days_away=1),
        # hsbc: movement + real bill on a funded account -> a `plan:...` id
        # (dest_legs branch), the other id prefix the gate produces.
        _mv_bill("HSBC MOVE", 81.67, "barclays",
                 pending=True, days_past_due=9, original_date="2026-08-18"),
        _commitment_bill("HSBC Bill", 50.0, "barclays", days_away=0),
    ]

    import app.services.pay_period as pay_period
    import app.services.income as income
    import app.db.collections as db_collections

    monkeypatch.setattr(income, "get_confirmed_payday", lambda prefs, today_d: None)
    monkeypatch.setattr(pay_period, "_next_payday", lambda today_d, pay_cfg: today_d + timedelta(days=10))
    monkeypatch.setattr(
        pay_period, "get_pay_period_for_date",
        lambda today_d, pay_cfg: (today_d - timedelta(days=10), today_d + timedelta(days=17)),
    )
    monkeypatch.setattr(companion, "accounts_col", FakeCol(accounts))
    monkeypatch.setattr(companion, "yapily_accounts_col", FakeCol([]))
    monkeypatch.setattr(companion, "manual_accounts_col", FakeCol([]))
    racing_items_col = _FlippingCol([])
    monkeypatch.setattr(companion, "companion_items_col", racing_items_col)
    monkeypatch.setattr(companion, "behaviour_portrait_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "savings_insights_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "card_terms_col", FakeCol([]))
    monkeypatch.setattr(companion, "cashflow_cache_col", FakeCol([{"_id": UID}]))
    monkeypatch.setattr(companion, "preferences_col", FakeCol([{"user_id": UID, "income_streams": []}]))
    monkeypatch.setattr(companion, "transactions_col", FakeCol([]))

    async def no_active_allocations(uid):
        return []
    monkeypatch.setattr(companion, "list_active_allocations", no_active_allocations)

    import app.services.pace as pace_module
    import app.services.categories as categories_module
    import app.services.checkpoints as checkpoints_module
    import app.services.debt_plan as debt_plan_module
    monkeypatch.setattr(pace_module, "cashflow_cache_col", FakeCol([{"_id": UID}]))
    monkeypatch.setattr(pace_module, "preferences_col", FakeCol([{"user_id": UID}]))
    monkeypatch.setattr(pace_module, "transactions_col", FakeCol([]))
    monkeypatch.setattr(pace_module, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(categories_module, "user_categories_col", FakeCol([]))
    monkeypatch.setattr(checkpoints_module, "preferences_col", FakeCol([{"user_id": UID}]))
    monkeypatch.setattr(checkpoints_module, "checkpoints_col", FakeCol([]))
    monkeypatch.setattr(checkpoints_module, "category_intent_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "transactions_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(db_collections, "commitments_col", FakeCol([]))

    async def no_debt_plan(uid):
        return {"totals": {"verdict": "good"}, "cards": []}
    monkeypatch.setattr(debt_plan_module, "get_debt_plan_cached", no_debt_plan)

    async def fake_resp(cached, uid=None, prefs=None):
        return {"upcoming_bills": bills, "upcoming_income": [], "internal_inflows": []}
    monkeypatch.setattr(companion, "_build_cashflow_response", fake_resp)

    # G438: this scenario is the pre-G438 movement-only doctrine; pin the state in
    # which the regular card is not shown so the quiet item is what is exercised.
    monkeypatch.setattr(companion, "_gate_regular_move_cards", _no_regular_cards)

    items = asyncio.run(companion.compute_today_items(UID, persist=True))

    move_dest_accts = {i["plan_dest"]["account_id"] for i in items if i["type"] == "move"}
    unfunded = _find(items, "unfunded_move")
    skip_keys = {row["key"] for row in (unfunded["moves"] if unfunded else [])}

    # premier's movement is carried on its own regular card (it shares the
    # account with a real bill), so it must be spoken for EXACTLY once:
    # either the regular card names it as skippable, or the standalone
    # unfunded_move card does — never neither.
    premier_spoken_for = "premier" in move_dest_accts or "BARCLAYS MOVE" in skip_keys
    assert premier_spoken_for, (
        "premier's overdue movement vanished from BOTH the regular card and "
        "the standalone skip card — the exact silent-gap G71 exists to prevent"
    )
    # barclays' HSBC-bound movement, likewise.
    barclays_spoken_for = "barclays" in move_dest_accts or "HSBC MOVE" in skip_keys
    assert barclays_spoken_for, (
        "barclays's overdue movement vanished from BOTH the regular card and "
        "the standalone skip card — the exact silent-gap G71 exists to prevent"
    )


def test_dismissed_regular_card_does_not_swallow_standalone_skip(monkeypatch):
    accounts = [
        _account("premier", 10.0, name="Premier Current"),
        _account("hsbc", 1_000.0, name="HSBC Current", provider="hsbc"),
    ]
    bills = [
        _mv_bill("PREMIER MOVE", 40.0, "premier", pending=True,
                 days_past_due=2, original_date="2026-09-02"),
        _commitment_bill("Council Tax", 50.0, "premier", days_away=1),
    ]
    first_items, first_col = _run(monkeypatch, bills, accounts=accounts)
    regular_id = _find(first_items, "move")["id"]
    stored = list(first_col.docs) + [{
        "_id": f"dismissed:{UID}",
        "uid": UID,
        "ids": [regular_id],
    }]

    second_items, _ = _run(
        monkeypatch,
        bills,
        accounts=accounts,
        companion_items=stored,
    )
    assert _find(second_items, "move") is None
    standalone = _find(second_items, "unfunded_move")
    assert standalone is not None
    assert [row["key"] for row in standalone["moves"]] == ["PREMIER MOVE"]


# ── G42: source finder wired into unfunded_move ──────────────────────────
# Kevin, 2026-09-11: the card previously ended in a fixed notice sentence and
# never offered a source, even though the sibling cover-plan "move" card
# already knows how to say "move £X from A to B". These reuse the exact same
# `_find_legs_for_destination` ranking (current accounts, then savings, an
# offline account ranking within whichever class it actually is — G47,
# 2026-09-13 — each capped by its own remaining `source_capacity`, which
# already reserves that source's own obligations) rather than a second
# implementation — see companion.py section 5d.

def test_gap_arithmetic():
    """The ticket's own numbers, verbatim: £100 due, £44.68 held, £55.32
    gap. Never negative when the balance already covers the amount."""
    import pytest
    assert companion._um_topup_gap(100.0, 44.68) == pytest.approx(55.32)
    assert companion._um_topup_gap(50.0, 80.0) == 0.0
    assert companion._um_topup_gap(50.0, 50.0) == 0.0


def test_viable_current_account_chosen_over_savings_pot(monkeypatch):
    """Kevin's exact shape: Premier holds £44.68, owes £100 to American
    Express. HSBC (current) and Halifax (savings) can both cover the gap —
    the ranking must pick HSBC first, never touching the savings pot, per
    the owner's 'moving money out of savings to pay a card is a different
    decision' instruction."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("hsbc", 500.0, name="HSBC Current", provider="hsbc"),
        _account("halifax", 5000.0, name="Halifax Savings", provider="halifax", subtype="SAVINGS"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    assert item is not None
    move = item["moves"][0]
    # Gap = 100 - 44.68 = 55.32; buffered sizing = ceil5(55.32) + 10 = 70,
    # same convention the cover-plan card uses, and HSBC's £500 easily
    # covers the whole £70 in one leg.
    assert move["suggested_amount"] == 70
    assert move["suggested_from_name"] == "HSBC Current"
    assert move["suggested_from_count"] == 1
    assert move["suggested_covers_all"] is True
    assert item["brief_lead"] == {
        "value": "£70",
        "companion": "suggested from HSBC Current",
    }
    assert "Halifax" not in item["body"]
    assert "Moving £70 from HSBC Current" in item["body"]
    # The old fixed notice must not still be tacked on once a source is found.
    assert "Top up the account, make the move if you already have" not in item["body"]


def test_savings_offered_only_when_nothing_else_covers(monkeypatch):
    """Same shape, but the only OTHER current account is itself short (its
    own live balance is negative, so the walk's `min_running` for it is
    negative) — with no viable current account, the savings pot is the
    right call, not a card that silently ignores the gap."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("hsbc", -5.0, name="HSBC Current", provider="hsbc"),
        _account("halifax", 5000.0, name="Halifax Savings", provider="halifax", subtype="SAVINGS"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    move = item["moves"][0]
    assert move["suggested_from_name"] == "Halifax Savings"
    assert move["suggested_amount"] == 70


def test_lead_counts_one_source_account_across_two_destinations(monkeypatch):
    """The same source can fund separate overdue destinations in two legs.
    The Lead caption names that one account rather than calling two legs two
    accounts, while its value still totals both truthful suggestions."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("bills", 44.68, name="Bills Current Account", provider="barclays"),
        _account("hsbc", 500.0, name="HSBC Current", provider="hsbc"),
    ]
    bills = [
        _mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                 pending=True, days_past_due=2, original_date="2026-09-09"),
        _mv_bill("BARCLAYCARD", 100.0, "bills",
                 pending=True, days_past_due=1, original_date="2026-09-10"),
    ]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    assert item is not None
    assert len(item["moves"]) == 2
    assert item["brief_lead"] == {
        "value": "£140",
        "companion": "suggested from HSBC Current",
    }


def test_candidate_source_excluded_when_its_own_obligations_consume_it(monkeypatch):
    """A candidate current account that looks flush on balance alone but
    has its own upcoming bill eating almost all of it must not be offered —
    "a source must still reserve its own obligations first." A second,
    genuinely spare current account is offered instead."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("tight", 200.0, name="Tight Current", provider="natwest"),
        _account("spare", 200.0, name="Spare Current", provider="monzo"),
    ]
    bills = [
        _mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                 pending=True, days_past_due=2, original_date="2026-09-09"),
        # Tight's own bill: 200 balance - 195 bill leaves only £5 headroom,
        # well under the £10 safety buffer every source must keep.
        _commitment_bill("Council Tax", 195.0, "tight", days_away=5),
    ]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    move = item["moves"][0]
    assert move["suggested_from_name"] == "Spare Current"
    assert "Tight" not in item["body"]


def test_no_viable_source_falls_back_to_todays_notice(monkeypatch):
    """Other accounts exist, but none are viable (the only other one is
    itself short and there is no savings pot) — must fall back to exactly
    today's fixed notice wording, unchanged, the same way the cover-plan
    card's own no-viable-source branch does."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("hsbc", -5.0, name="HSBC Current", provider="hsbc"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    move = item["moves"][0]
    assert move["suggested_amount"] is None
    assert move["suggested_from_name"] is None
    assert item["brief_lead"] == {
        "value": "£100",
        "companion": "planned move still needs funding",
    }
    assert (
        "Top up the account, make the move if you already have, or skip it for this month."
        in item["body"]
    )


# ── G43 (Kevin, 2026-09-11): "fewest moves is better" ───────────────────────
# The picker in `_find_legs_for_destination` is shared by this card and the
# cover-plan "move" card (companion.py's Step 3) — these tests exercise it
# through the unfunded_move card, but the same fixture shapes prove the
# behaviour for both call sites since neither wraps the shared function with
# card-specific selection logic.

def test_single_source_chosen_over_a_valid_two_source_split(monkeypatch):
    """Two current accounts (£40 headroom each) could split the £70 need
    between them, but a third current account alone has £290 headroom — the
    picker must recognise the single-source solution and never touch the
    other two, even though they appear earlier in account list order and a
    naive "fill in rank order" picker would have reached for them first."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("accta", 50.0, name="Acct A", provider="natwest"),   # headroom 40
        _account("acctb", 50.0, name="Acct B", provider="monzo"),     # headroom 40
        _account("acctc", 300.0, name="Acct C", provider="hsbc"),     # headroom 290
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    move = item["moves"][0]
    assert move["suggested_from_count"] == 1
    assert move["suggested_from_name"] == "Acct C"
    assert move["suggested_amount"] == 70
    assert "Acct A" not in item["body"]
    assert "Acct B" not in item["body"]


def test_savings_pot_not_used_when_current_accounts_combined_cover_it(monkeypatch):
    """Reproduces Kevin's real account shape (2026-09-11): two current
    accounts individually fall short of the £70 need but together cover it
    (£40 + £40), while a savings pot could cover the whole £70 alone in a
    single leg. The class ranking (current before savings, savings only
    when NOTHING ELSE covers it) must still win: a two-leg current-only
    split is the right answer, not a one-leg dip into savings, because
    moving money out of savings is a different decision."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("accta", 50.0, name="Acct A", provider="natwest"),    # headroom 40
        _account("acctb", 50.0, name="Acct B", provider="monzo"),      # headroom 40
        _account("halifax", 5000.0, name="Halifax Savings", provider="halifax", subtype="SAVINGS"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    move = item["moves"][0]
    assert move["suggested_from_count"] == 2
    assert move["suggested_amount"] == 70
    assert "Halifax" not in item["body"]


# ── G44 (Kevin, 2026-09-11): "it's not telling me where to move it from" ────
# G42 wired the source finder in but discarded its legs down to a count
# (`suggested_from_count`) — these tests exercise the new `suggested_sources`
# field that carries the full per-leg list through instead, the thing the
# frontend renders as one row per source (HomeBrief.tsx's MoveCard-shared
# MoveSourcesLedger).

def test_single_source_suggestion_carries_one_leg_summing_to_the_total(monkeypatch):
    """Same shape as test_viable_current_account_chosen_over_savings_pot —
    one viable source — but this asserts on the NEW `suggested_sources`
    list rather than just the summary fields."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("hsbc", 500.0, name="HSBC Current", provider="hsbc"),
        _account("halifax", 5000.0, name="Halifax Savings", provider="halifax", subtype="SAVINGS"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    move = _find(items, "unfunded_move")["moves"][0]
    sources = move["suggested_sources"]
    assert len(sources) == 1
    leg = sources[0]
    assert leg["name"] == "HSBC Current"
    assert leg["provider"] == "hsbc"
    assert leg["account_id"] == "hsbc"
    assert leg["amount"] == 70
    # The leg(s) must sum to the total the card headlines — a breakdown that
    # doesn't add up to its own total is worse than no breakdown at all.
    assert sum(s["amount"] for s in sources) == move["suggested_amount"] == 70


def test_no_viable_source_suggestion_carries_no_sources(monkeypatch):
    """No-source fallback (same fixture as
    test_no_viable_source_falls_back_to_todays_notice) must carry an EMPTY
    `suggested_sources` list, not a null/missing field, matching
    `suggested_from_count`'s existing 0 convention — the frontend renders no
    ledger rows and falls back to the fixed notice sentence in `body`."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("hsbc", -5.0, name="HSBC Current", provider="hsbc"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    move = _find(items, "unfunded_move")["moves"][0]
    assert move["suggested_sources"] == []
    assert (
        "Top up the account, make the move if you already have, or skip it for this month."
        in _find(items, "unfunded_move")["body"]
    )


# ── G84: the single shared gate G71 introduced (`_gate_regular_move_cards`,
# section 5d) is called OUTSIDE any try/except of its own, whereas the two
# hand-aligned copies it replaced were not symmetric: section 5d's shadow
# copy used to sit INSIDE the unfunded_move try/except (so a transient
# failure there degraded only unfunded_move), while section 6's own probe
# was already uncaught (a failure there already failed the whole request,
# same as today). Because compute_today_items has many OTHER sections after
# this one, each wrapped in its own independent try/except (windows, needle,
# ask, cliff, trajectory, ...), an uncaught failure in the shared gate call
# now takes all of THOSE down too, not just section 5d's card — a strictly
# wider blast radius than existed before G71 for a transient error in this
# specific spot. Fixed by giving the shared gate call its own try/except,
# falling back to an empty gate (nothing emitted) on failure so both callers
# degrade together (a symmetric, honest "no cover-plan cards this compute"
# instead of one surviving by luck) without the exception propagating past
# this point and killing every unrelated section of the brief.
def test_regular_move_gate_failure_does_not_crash_the_whole_brief(monkeypatch):
    """A transient failure inside the shared `_gate_regular_move_cards` call
    must not raise out of `compute_today_items` — it must degrade (no
    regular move/plan cards this compute) rather than fail the entire Home
    brief, restoring the isolation section 5d's OWN try/except used to give
    a database hiccup here before G71 merged the two probes into one call
    sitting outside any try/except. Fails against the pre-G84 code (the bare
    `await _gate_regular_move_cards(...)` with no try/except around it): the
    injected RuntimeError propagates straight out of compute_today_items and
    asyncio.run(...) re-raises it, erroring this test instead of letting it
    reach the assertions below."""
    accounts = [_account("premier", 10.0, name="Premier Current")]
    bills = [
        _mv_bill("PREMIER MOVE", 40.0, "premier", pending=True,
                 days_past_due=2, original_date="2026-09-02"),
        _commitment_bill("Council Tax", 50.0, "premier", days_away=1),
    ]

    async def _boom(**kwargs):
        raise RuntimeError("transient companion_items_col failure")

    monkeypatch.setattr(companion, "_gate_regular_move_cards", _boom)

    # This fixture normally produces exactly one regular "move" card (see
    # test_mixed_account_without_a_safe_source_still_has_one_skippable_card,
    # same accounts/bills). If the gate failure were uncaught, the line
    # below would raise and this test would error before reaching a single
    # assertion.
    items, _ = _run(monkeypatch, bills, accounts=accounts)

    assert isinstance(items, list)
    moves = [item for item in items if item["type"] == "move"]
    assert moves == [], (
        "the regular move card must degrade to absent on a gate failure, "
        "not be emitted from a half-failed gate"
    )




def test_not_excluded_when_destination_is_outside_the_payday_plan():
    """Same payday window, but the transfer's destination is NOT one the
    live plan is funding this period (an unknown/untracked pot) — the
    overlap exclusion must not over-fire and swallow every movement during
    the payday window."""
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        accounts = [_account("barclays", 20.0)]
        bills = [
            _mv_bill("KEVIN MAINGI HSBC FT", 81.67, "barclays",
                     pending=True, days_past_due=9, dest_account_id="not_a_tracked_account",
                     original_date="2026-08-18"),
        ]
        window_income = [{
            "name": "Salary", "amount": 2000.0, "days_away": 10, "account_id": "barclays",
            "account_name": "Barclays Current",
        }]
        items, _ = _run(
            mp, bills, accounts=accounts, payday_window=True,
            income_streams=[{"key": "Salary", "status": "confirmed"}],
            window_income=window_income, show_regular_card=False,
        )
        assert _find(items, "unfunded_move") is not None
    finally:
        mp.undo()


def test_tie_break_is_deterministic_regardless_of_account_order(monkeypatch):
    """Two current accounts with EQUAL headroom can each cover the £70 need
    alone — the picker must resolve this the same way every time (headroom
    descending, then account id, so it never falls back on incidental dict/
    list ordering), regardless of which order the accounts happen to load
    in from the database."""
    def _accounts(order):
        base = {
            "hsbc": _account("hsbc", 500.0, name="HSBC Current", provider="hsbc"),
            "natwest": _account("natwest", 500.0, name="Natwest Current", provider="natwest"),
        }
        premier = _account("premier", 44.68, name="Premier Current Account")
        return [premier] + [base[k] for k in order]

    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]

    items_a, _ = _run(monkeypatch, bills, accounts=_accounts(["hsbc", "natwest"]))
    items_b, _ = _run(monkeypatch, bills, accounts=_accounts(["natwest", "hsbc"]))

    # G438: a bounced own transfer now gets the ordinary move card, so the
    # tie-break is read off its legs (the same source finder).
    legs_a = _find(items_a, "move")["moves"]
    legs_b = _find(items_b, "move")["moves"]
    assert len(legs_a) == 1
    name_a = legs_a[0]["move_map"]["from"]["name"]
    assert name_a == legs_b[0]["move_map"]["from"]["name"]
    # "hsbc" sorts before "natwest" by account id — the documented tie-break.
    assert name_a == "HSBC Current"


def test_g428_unfunded_move_reaches_one_savings_account_and_says_so(monkeypatch):
    """G428: two small current accounts (£25 headroom each) cannot cover the
    £70 need; one savings account covers the rest, is flagged savings and
    named in a plain cover note."""
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("accta", 35.0, name="Acct A", provider="natwest"),
        _account("acctb", 35.0, name="Acct B", provider="monzo"),
        _account("halifax", 5000.0, name="Halifax Savings", provider="halifax", subtype="SAVINGS"),
    ]
    bills = [_mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                       pending=True, days_past_due=2, original_date="2026-09-09")]
    # G438: the ordinary move card carries the cover (no own-account exemption).
    card = _find(_run(monkeypatch, bills, accounts=accounts)[0], "move")
    legs = card["moves"]
    assert [l["move_map"]["from"]["account_id"] for l in legs if l["move_map"]["from"].get("source_kind") == "savings"] == ["halifax"]
    assert sum(l["amount"] for l in legs) == card["amount"] == 70
    assert card["cover_note"].startswith("Your other accounts can cover £50. A move of £20 from ")
    assert card["cover_note"].endswith("would cover the rest.")


def test_g499_unfunded_move_destination_is_never_a_source(monkeypatch):
    """G499: an account that itself gets an unfunded_move top-up is a cover
    destination and so never a source, even when nothing else (no payment
    shortfall, no plan gap) puts it in G498's exclusion set. Here the pot's
    payment shortfall is suppressed (as when a payday plan funds it) and its
    source walk is forced positive so the usability check would pass it."""
    import dataclasses
    real_walk = companion._source_low_walk
    real_sf = companion._shortfall_for_destination

    def _walk(sid, wi, start_balance):
        walk = real_walk(sid, wi, start_balance)
        return dataclasses.replace(walk, low_point=500.0) if sid == "pot" else walk

    def _sf(dest_acct, *a, **k):
        return None if dest_acct == "pot" else real_sf(dest_acct, *a, **k)

    monkeypatch.setattr(companion, "_source_low_walk", _walk)
    monkeypatch.setattr(companion, "_shortfall_for_destination", _sf)
    accounts = [
        _account("premier", 44.68, name="Premier Current Account"),
        _account("pot", 44.68, name="Pot Savings", provider="halifax", subtype="SAVINGS"),
    ]
    bills = [
        _mv_bill("AMERICAN EXPRESS", 100.0, "premier",
                 pending=True, days_past_due=2, original_date="2026-09-09"),
        _mv_bill("BARCLAYCARD", 100.0, "pot",
                 pending=True, days_past_due=2, original_date="2026-09-09"),
    ]
    items, _ = _run(monkeypatch, bills, accounts=accounts, show_regular_card=False)
    item = _find(items, "unfunded_move")
    assert item is not None
    by_src = {m["source_account_id"]: m for m in item["moves"]}
    assert by_src["premier"]["suggested_from_name"] is None
