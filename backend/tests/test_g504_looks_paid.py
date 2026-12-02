"""G504 "looks paid": scenarios for the unexplained-drop rule and the cashflow
build. Synthetic data only; fakes for Mongo, real functions otherwise."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import app.core.timeutil as timeutil
import app.routers.analytics as analytics
import app.services.looks_paid as lp
from app.services.categories import CategoryKinds, BUILTIN_CATEGORY_KINDS
from tests.test_pending_observed import FakeCol, _freeze, _pattern, _settled_txn, _fake_get_category_kinds, UID

NOW = datetime(2026, 6, 15, 9, 0, tzinfo=timezone.utc)


# ── the formula ─────────────────────────────────────────────────────────────

def test_drop_formula_worked_example():
    # running balance 500, bank now 450, nothing pending: drop 50
    assert lp.unexplained_drop(500, 450) == 50.0
    # a pending debit of 20 already explains part of it
    assert lp.unexplained_drop(500, 450, pending_debits=20) == 30.0
    # the balance rose: never negative
    assert lp.unexplained_drop(500, 520) == 0.0


def _c(key, amount, due, occ=None):
    return {"key": key, "occurrence_id": occ or due.isoformat(), "amount": amount, "due": due}


D = date(2026, 6, 15)


def test_clean_fit_marks_oldest_first():
    cands = [_c("WATER", 30, D - timedelta(days=1)), _c("GYM", 20, D - timedelta(days=2)), _c("LATER", 25, D)]
    got = lp.assign(50.0, cands, D)
    assert [g["key"] for g in got] == ["GYM", "WATER"]


def test_partial_or_overshoot_changes_nothing():
    assert lp.assign(50.0, [_c("A", 30, D)], D) == []            # only part of the drop
    assert lp.assign(50.0, [_c("A", 90, D)], D) == []            # overshoots
    assert lp.assign(50.0, [], D) == []


def test_ambiguous_same_day_fit_changes_nothing():
    assert lp.assign(30.0, [_c("A", 30, D, "a"), _c("B", 30, D, "b")], D) == []


def test_only_payments_due_on_or_before_detection_day():
    assert lp.assign(30.0, [_c("A", 30, D + timedelta(days=1))], D) == []


# ── lifecycle ───────────────────────────────────────────────────────────────

def test_state_reverts_after_three_days_and_on_balance_rise():
    st = lp._new(50.0, 450.0, NOW)
    assert lp.is_active(st, 450.0, NOW + timedelta(hours=71))
    assert not lp.is_active(st, 450.0, NOW + timedelta(hours=72))
    assert not lp.is_active(st, 450.01, NOW + timedelta(hours=1))      # balance rose
    assert lp.is_active(st, 440.0, NOW + timedelta(hours=1))            # fell further: still active


def test_expired_state_is_not_remarked_while_same_drop_persists():
    st = lp._new(50.0, 450.0, NOW)
    later = NOW + timedelta(hours=80)
    ended = lp.next_state(st, drop=50.0, basis="running", balance=450.0, now=later, debit_landed=False)
    assert ended["ended_at"] and ended["ended_reason"] == "expired"
    assert not lp.is_active(ended, 450.0, later)
    again = lp.next_state(ended, drop=50.0, basis="running", balance=450.0, now=later, debit_landed=False)
    assert again is ended
    # the transaction lands: the drop is explained and the state clears
    assert lp.next_state(ended, drop=0.0, basis="running", balance=450.0, now=later, debit_landed=False) is None


def test_balance_rise_ends_state_and_tombstone_blocks_remark():
    st = lp._new(50.0, 450.0, NOW)
    ended = lp.next_state(st, drop=30.0, basis="running", balance=470.0, now=NOW, debit_landed=False)
    assert ended["ended_reason"] == "balance_rose"


def test_fallback_basis_clears_when_a_debit_lands():
    st = lp._new(50.0, 450.0, NOW)
    assert lp.next_state(st, drop=None, basis="fallback", balance=450.0, now=NOW, debit_landed=True) is None
    assert lp.next_state(st, drop=None, basis="fallback", balance=450.0, now=NOW, debit_landed=False) is st


# ── cashflow build ──────────────────────────────────────────────────────────

class _Accounts:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query=None, projection=None):
        async def gen():
            for d in self.docs:
                if "looks_paid" in d:
                    yield d
        return gen()

    async def update_one(self, filt, update):
        for d in self.docs:
            if d["_id"] == filt["_id"]:
                for k, v in (update.get("$set") or {}).items():
                    d.setdefault("looks_paid", {})[k.split(".", 1)[1]] = v


def _cached(patterns):
    return {"recurring_spend": patterns, "recurring_income": [], "avg_daily_spend": 0,
            "available_balance": 450.0, "spendable_balance": 450.0, "savings_balance": 0}


def _build(monkeypatch, patterns, accounts, observed=None):
    monkeypatch.setattr(analytics, "transactions_col", FakeCol(observed or []))
    monkeypatch.setattr(analytics, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "pending_transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "upcoming_overrides_col", FakeCol([]))
    monkeypatch.setattr(analytics, "upcoming_rules_col", FakeCol([]))
    monkeypatch.setattr(analytics, "planned_expenses_col", FakeCol([]))
    monkeypatch.setattr(analytics, "get_category_kinds", _fake_get_category_kinds)
    monkeypatch.setattr(lp, "accounts_col", accounts)
    return asyncio.run(analytics._build_cashflow_response(_cached(patterns), uid=UID, prefs={}))


def _state(monkeypatch, items=None, balance=450.0, detected=None):
    now = datetime.now(timezone.utc)  # naive-ok: test instant
    return {"_id": "natwest", "balance": balance,
            "looks_paid": {"drop": 43.57, "balance": 450.0, "detected_at": detected or now, "items": items}}


def test_clean_fit_marks_and_excludes_from_upcoming(monkeypatch):
    _freeze(monkeypatch)
    acc = _Accounts([_state(monkeypatch)])
    resp = _build(monkeypatch, [_pattern()], acc)
    assert resp["upcoming_bills"] == []
    assert len(resp["looks_paid_bills"]) == 1
    row = resp["looks_paid_bills"][0]
    assert row["looks_paid"] is True and row["occurrence_id"] and row["name"] == "SEVERN TRENT WATER"
    assert acc.docs[0]["looks_paid"]["items"][0]["occurrence_id"] == row["occurrence_id"]


def test_partial_fit_changes_nothing(monkeypatch):
    _freeze(monkeypatch)
    acc = _Accounts([_state(monkeypatch)])
    resp = _build(monkeypatch, [_pattern(avg_amount=20.0)], acc)
    assert len(resp["upcoming_bills"]) == 1 and resp["looks_paid_bills"] == []


def test_expired_or_risen_state_reverts_in_the_build(monkeypatch):
    _freeze(monkeypatch)
    old = datetime.now(timezone.utc) - timedelta(hours=73)
    resp = _build(monkeypatch, [_pattern()], _Accounts([_state(monkeypatch, detected=old)]))
    assert len(resp["upcoming_bills"]) == 1 and resp["looks_paid_bills"] == []
    resp = _build(monkeypatch, [_pattern()], _Accounts([_state(monkeypatch, balance=500.0)]))
    assert len(resp["upcoming_bills"]) == 1 and resp["looks_paid_bills"] == []


def test_booked_transaction_replaces_it_without_double_counting(monkeypatch):
    _freeze(monkeypatch)
    items = [{"key": "SEVERN TRENT WATER", "occurrence_id": timeutil.user_today().isoformat(), "amount": 43.57}]
    acc = _Accounts([_state(monkeypatch, items=items)])
    booked = [_settled_txn("SEVERN TRENT WATER", 43.57, timeutil.user_today())]
    resp = _build(monkeypatch, [_pattern()], acc, observed=booked)
    assert resp["upcoming_bills"] == [] and resp["looks_paid_bills"] == []
    # a different payment of the same size is NOT re-aimed at by the stored marks
    resp = _build(monkeypatch, [_pattern(), _pattern(key="OTHER BILL")], _Accounts([_state(monkeypatch, items=items)]), observed=booked)
    assert [b["name"] for b in resp["upcoming_bills"]] == ["OTHER BILL"]


def test_income_is_never_marked(monkeypatch):
    _freeze(monkeypatch)
    cached = _cached([])
    cached["recurring_income"] = [_pattern(key="SALARY CO", avg_amount=43.57, category="Income")]
    monkeypatch.setattr(analytics, "transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "yapily_transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "pending_transactions_col", FakeCol([]))
    monkeypatch.setattr(analytics, "upcoming_overrides_col", FakeCol([]))
    monkeypatch.setattr(analytics, "upcoming_rules_col", FakeCol([]))
    monkeypatch.setattr(analytics, "planned_expenses_col", FakeCol([]))
    monkeypatch.setattr(analytics, "get_category_kinds", _fake_get_category_kinds)
    monkeypatch.setattr(lp, "accounts_col", _Accounts([_state(monkeypatch)]))
    resp = asyncio.run(analytics._build_cashflow_response(cached, uid=UID, prefs={}))
    assert resp["looks_paid_bills"] == []


# ── sync hook ───────────────────────────────────────────────────────────────

class _AcctStore:
    def __init__(self):
        self.doc = {"_id": "natwest"}

    async def find_one(self, filt, proj=None):
        return self.doc

    async def update_one(self, filt, update):
        for k, v in (update.get("$set") or {}).items():
            self.doc[k] = v
        for k in (update.get("$unset") or {}):
            self.doc.pop(k, None)


def _refresh(monkeypatch, store, txns, **kw):
    async def _noop(uid):
        return None
    monkeypatch.setattr(lp.response_cache, "ainvalidate", _noop)
    monkeypatch.setattr(lp, "accounts_col", store)
    monkeypatch.setattr(lp, "transactions_col", FakeCol(txns))
    monkeypatch.setattr(lp, "pending_transactions_col", FakeCol(kw.pop("pending", [])))
    asyncio.run(lp.refresh_account("natwest", UID, now=NOW, new_booked=kw.pop("new_booked", []), **kw))


def test_sync_stores_the_drop_then_clears_it_when_the_transaction_lands(monkeypatch):
    store = _AcctStore()
    txns = [{"user_id": UID, "account_id": "natwest", "date": datetime(2026, 6, 14), "running_balance": 500.0}]
    _refresh(monkeypatch, store, txns, balance=450.0, prev_balance=500.0)
    assert store.doc["looks_paid"]["drop"] == 50.0 and store.doc["looks_paid"]["items"] is None
    # the bill is booked with a running balance of 450: explained, state cleared
    txns.append({"user_id": UID, "account_id": "natwest", "date": datetime(2026, 6, 15), "running_balance": 450.0})
    _refresh(monkeypatch, store, txns, balance=450.0, prev_balance=450.0, new_booked=[{"transaction_type": "debit", "amount": 50}])
    assert "looks_paid" not in store.doc


def test_sync_ignores_a_drop_that_pending_explains(monkeypatch):
    store = _AcctStore()
    txns = [{"user_id": UID, "account_id": "natwest", "date": datetime(2026, 6, 14), "running_balance": 500.0}]
    pend = [{"user_id": UID, "account_id": "natwest", "amount": 50.0, "transaction_type": "debit"}]
    _refresh(monkeypatch, store, txns, balance=450.0, prev_balance=500.0, pending=pend)
    assert "looks_paid" not in store.doc


def test_sync_balance_rise_is_never_a_drop(monkeypatch):
    store = _AcctStore()
    txns = [{"user_id": UID, "account_id": "natwest", "date": datetime(2026, 6, 14), "running_balance": 500.0}]
    _refresh(monkeypatch, store, txns, balance=520.0, prev_balance=500.0)
    assert "looks_paid" not in store.doc


# ── G507: deterministic latest running balance ──────────────────────────────

def test_same_day_stale_running_balance_does_not_hide_a_bill(monkeypatch):
    store = _AcctStore()
    d = datetime(2026, 6, 14)
    txns = [  # earliest row of the day has a stale 500 balance; the true latest is 450
        {"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 500.0},
        {"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 470.0},
        {"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 450.0},
    ]
    _refresh(monkeypatch, store, txns, balance=450.0, prev_balance=450.0)
    assert "looks_paid" not in store.doc  # no false 50 drop


def test_same_day_agreeing_rows_still_detect_a_drop(monkeypatch):
    store = _AcctStore()
    d = datetime(2026, 6, 14)
    txns = [{"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 500.0},
            {"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 500.0},
            {"user_id": UID, "account_id": "natwest", "date": datetime(2026, 6, 13), "running_balance": 900.0}]
    _refresh(monkeypatch, store, txns, balance=450.0, prev_balance=500.0)
    assert store.doc["looks_paid"]["drop"] == 50.0


def test_unresolvable_tie_leaves_existing_state_unchanged(monkeypatch):
    store = _AcctStore()
    store.doc["looks_paid"] = {"sentinel": True}
    d = datetime(2026, 6, 14)
    txns = [{"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 500.0},
            {"user_id": UID, "account_id": "natwest", "date": d, "running_balance": 450.0}]
    _refresh(monkeypatch, store, txns, balance=300.0, prev_balance=450.0)
    assert store.doc["looks_paid"] == {"sentinel": True}
