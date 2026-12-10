"""G541: property invariants and reader goldens over generated personas.

Payment link step 2 (design /tmp/g530, sections 4 and 5). The grammar in
tests/persona_grammar.py generates synthetic personas (nine personas, seven bank
descriptor formats, nine event types, seeded and deterministic). Each case is
seeded into the disposable wealth_test_* database and run through the CURRENT
engine with the same harness as the H140 scenario suite (tests/test_scenarios.py:
own guarded client, frozen clock, nothing faked). This file changes no production
behaviour and asserts no hand-computed figure: it asserts invariants that must
hold for every case, and it captures goldens for the six readers so later steps
(payment link readers) can prove "unchanged or improved".

The six readers captured per case, in `tests/scenarios/personas/golden/<slug>.json`:
  spend         Spend Out, refunds, income, moved totals and the flow of every row (spending.py)
  left_to_spend the pooled figure and its lines (analytics.compute_safe_to_spend)
  statements    dated card statements (card_statements.load_statement_bills)
  planned       upcoming_bills, the Upcoming list (analytics.get_cashflow)
  predictions   recurring spend series detected from history (analytics._detect_recurring)
  looks_paid    looks_paid_bills from get_cashflow

Invariants (design section 4, the six in this item's spec):
  I1 a payment is linked at most once
  I2 a bill is either paid by one linked payment or still due (never both, never twice)
  I3 own-account moves net to zero (both legs are moves, never spend or income)
  I4 no genuine transaction is ever merged (any two rows with differing running balances stay distinct)
  I5 income never includes own moves or loan proceeds
  I6 a card is reserved once per period

A violation on the CURRENT engine is never fixed here (tests and fixtures only). It is pinned in
KNOWN_FAILURES with the exact case ids and a reason: the test asserts the violating set equals the
pinned set exactly (a fix or a regression both fail it), then reports an xfail. Those are findings.

Sizes: default is the nine-case fast set; PERSONA_SIZE=full runs the 189-case sweep (invariants only,
no goldens). Regenerate goldens with PERSONA_WRITE=1 and review the diff.
"""
import asyncio
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

import app.db.collections as dbc
from app.core import timeutil
from app.db.guard import make_guarded_client_class

# Pre-import every module the readers reach lazily: the harness freezes `datetime` by patching the names already
# bound in loaded app modules, so a module first imported mid-run would keep the real clock (the H143 lesson).
from app.routers import analytics as _a, allocations as _al  # noqa: F401
from app.services import (card_statements as _cs, companion as _co, looks_paid as _lp, own_account_transfers as _oa,  # noqa: F401
                          payment_check as _pc, response_cache as _rc, spending as spending_kinds)
from tests.persona_grammar import PERSONAS, DESCRIPTOR_FORMATS, EVENTS, TODAY, PAY_CONFIG, cases, slug
from tests.test_scenarios import LONDON, _freeze_clock, _rebind_collections, _seed, _uid

SIZE = os.environ.get("PERSONA_SIZE", "fast")
GOLDEN_DIR = Path(__file__).parent / "scenarios" / "personas" / "golden"
CASES = cases(SIZE)
FAST_IDS = {c.case_id for c in cases("fast")}


def _case_uid(case) -> str:
    return f"persona-{case.persona.replace('_', '-')}-s{case.seed}@example.test"


def _r(x):
    return None if x is None else round(float(x), 2)


async def _readers(case) -> dict:
    """Run the current engine over one seeded case and return every reader plus the raw rows."""
    from app.routers import analytics
    from app.services import card_statements, spending
    from app.services.pay_period import get_pay_period_for_date

    uid = _case_uid(case)
    today = timeutil.user_today()
    pstart, pend = get_pay_period_for_date(today, PAY_CONFIG)
    resp = await analytics.get_cashflow({"email": uid})
    sts = await analytics.compute_safe_to_spend(uid)

    # What the engine can see: the deduped read, exactly as every reader gets it.
    visible = await dbc.transactions_col.find({"user_id": uid}).to_list(None)
    visible_ids = sorted(str(t["_id"]) for t in visible)

    # Reader 1: Spend, income and moved, row by row, with the production classifier.
    ctx = await spending.build_spending_context(uid)
    flows: dict[str, str] = {}
    spend_out = refunds = income_in = moved = 0.0
    for t in visible:
        tid = str(t["_id"])
        flow = spending.txn_flow(t, ctx)
        flows[tid] = f"{flow.kind}:{flow.reason}"
        d = t["date"].date() if hasattr(t["date"], "date") else t["date"]
        if not (pstart <= d <= min(pend, today)):
            continue
        amt = abs(float(t["amount"]))
        if flow.kind == spending.SPEND:
            spend_out += amt
        elif flow.kind == spending.REFUND:
            refunds += amt
        elif flow.kind == spending.INCOME_FLOW:
            income_in += amt
        elif flow.kind == spending.MOVED:
            moved += amt

    # Reader 3: statements.
    from app.services import response_cache
    try:
        await response_cache.aclear(uid)
    except Exception:  # cache helpers differ by version; the load below reads the seeded rows regardless
        pass
    statements = await card_statements.load_statement_bills(uid)

    # Reader 5: predictions, detected from history by the real detector.
    debits = [t for t in visible if t.get("transaction_type") == "debit"]
    series = analytics._detect_recurring(debits, trusted_categories=set(analytics.DEFAULT_RECURRING_CATEGORIES), today=today,
                                         pay_period_config=PAY_CONFIG)

    bills = resp.get("upcoming_bills") or []
    return {
        "visible_ids": visible_ids,
        "flows": flows,
        "spend": {"period": [pstart.isoformat(), pend.isoformat()], "spend_out": _r(spend_out), "refunds": _r(refunds),
                  "income": _r(income_in), "moved": _r(moved), "flows": dict(sorted(flows.items()))},
        "left_to_spend": {"safe_to_spend": _r(sts.get("safe_to_spend")), "lines": sts.get("left_to_spend_lines"),
                          "status": sts.get("calculation_status")},
        "statements": {k: {f: (_r(v.get(f)) if isinstance(v.get(f), (int, float)) else v.get(f))
                           for f in ("status", "amount", "payment_amount", "payment_remaining", "due_date", "close_date", "expected_date")
                           if f in v} for k, v in sorted(statements.items())},
        "planned": [{k: b.get(k) for k in ("name", "amount", "expected_date", "account_id", "kind", "is_card_repayment",
                                           "card_dest_account_id", "amount_basis")} for b in bills],
        "predictions": sorted(({"key": s["key"], "avg_amount": _r(s["avg_amount"]), "occurrences": s.get("occurrences"),
                                "next_date": str(s.get("next_date"))} for s in series), key=lambda s: (s["key"], s["avg_amount"] or 0)),
        "looks_paid": [{k: b.get(k) for k in ("name", "amount", "expected_date", "account_id")} for b in resp.get("looks_paid_bills") or []],
    }


def _run_case(case) -> dict:
    from app.core.config import MONGO_URI

    spec = case.spec
    today_d = date.fromisoformat(spec["today"])
    fixed_now = datetime(today_d.year, today_d.month, today_d.day, 9, 0, tzinfo=LONDON)
    uid = _case_uid(case)

    async def go():
        client = make_guarded_client_class()(MONGO_URI, maxPoolSize=5, serverSelectionTimeoutMS=8000)
        restore = _rebind_collections(client)
        unfreeze = _freeze_clock(fixed_now)
        try:
            await _seed(spec, uid)
            return await _readers(case)
        finally:
            unfreeze()
            restore()
            client.close()

    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(timeutil, "user_now", lambda: fixed_now)
        mp.setattr(timeutil, "user_today", lambda: today_d)
        return asyncio.run(go())
    finally:
        mp.undo()


@pytest.fixture(scope="module")
def results():
    return {c.case_id: _run_case(c) for c in CASES}


# ---------------------------------------------------------------------------
# Invariant checks: each returns a list of violation strings for one case.
# ---------------------------------------------------------------------------

def _in_period(d: str) -> bool:
    return date(2026, 10, 30) <= date.fromisoformat(d) <= date(2026, 11, 26)


def inv1_payment_linked_once(case, res) -> list[str]:
    """No payment counted toward more than one obligation: what the statements say was paid (payment_amount less payment_remaining), summed across
    cards, cannot exceed the money actually paid to cards in the period, and a payment row is not
    consumed by both a statement and a still-due card bill."""
    out = []
    paid_total = sum(r["amount"] for r in case.truth["card_repayments"])
    counted = sum(max(0.0, float(v.get("payment_amount") or 0) - float(v.get("payment_remaining") or 0)) for v in res["statements"].values())
    if counted > paid_total + 0.005:
        out.append(f"statements count {counted:.2f} paid against {paid_total:.2f} actually paid to cards")
    seen = {}
    for b in res["planned"]:
        key = (b["account_id"], b["name"], b["expected_date"])
        seen[key] = seen.get(key, 0) + 1
    out += [f"obligation listed {n} times: {k}" for k, n in seen.items() if n > 1]
    return out


def inv2_bill_paid_or_due(case, res) -> list[str]:
    out = []
    by_name: dict[str, list[dict]] = {}
    for b in res["planned"]:
        by_name.setdefault(b["name"], []).append(b)
    for bill in case.truth["bills"]:
        listed = [b for b in by_name.get(bill["name"], []) if _in_period(b["expected_date"]) and b["account_id"] == bill["account_id"]]
        if bill["paid_this_period"] and listed:
            out.append(f"{bill['name']} was paid this period ({bill['paid_ids']}) and is still due ({len(listed)} listed)")
        if bill.get("looks_paid"):
            lp = [b for b in res["looks_paid"] if b["name"] == bill["name"]]
            if listed or len(lp) != 1:
                out.append(f"{bill['name']} looks paid: listed due {len(listed)} times and in looks-paid {len(lp)} times (want 0 and 1)")
            continue
        if not bill["paid_this_period"] and _in_period(bill["due_date"]) and len(listed) != 1:
            out.append(f"{bill['name']} is unpaid and due {bill['due_date']} but listed {len(listed)} times")
    return out


def inv3_own_moves_net_zero(case, res) -> list[str]:
    out = []
    for mv in case.truth["own_moves"]:
        for leg in ("debit", "credit"):
            flow = res["flows"].get(mv[leg])
            if flow is None:
                out.append(f"own move leg {mv[leg]} not visible")
            elif not flow.startswith(f"{spending_kinds.MOVED}:"):
                out.append(f"own move {leg} {mv[leg]} ({mv['date']}, {mv['amount']}) read as {flow}, not a move")
    return out


def inv4_no_genuine_row_merged(case, res) -> list[str]:
    out = []
    genuine = set(case.truth["genuine_ids"])
    visible = set(res["visible_ids"])
    out += [f"genuine row {t} is not visible to any reader" for t in sorted(genuine - visible)]
    out += [f"duplicate row {t} is still visible" for t in case.truth["duplicates"] if t in visible]
    return out


def inv5_income_excludes_moves_and_loans(case, res) -> list[str]:
    out = []
    income_flow = {tid for tid, f in res["flows"].items() if f.startswith(f"{spending_kinds.INCOME_FLOW}:")}
    for mv in case.truth["own_moves"]:
        if mv["credit"] in income_flow:
            out.append(f"own move credit {mv['credit']} counted as income")
    for tid in case.truth["loan_proceeds_ids"]:
        if tid in income_flow:
            out.append(f"loan proceeds {tid} counted as income")
    return out


def inv6_card_reserved_once(case, res) -> list[str]:
    out = []
    per_card: dict[str, int] = {}
    for b in res["planned"]:
        cid = b.get("card_dest_account_id")
        if cid and _in_period(b["expected_date"]):
            per_card[cid] = per_card.get(cid, 0) + 1
    for cid, n in sorted(per_card.items()):
        if n > 1:
            out.append(f"card {cid} reserved {n} times in the period")
    return out


INVARIANTS = {
    "I1_payment_linked_at_most_once": inv1_payment_linked_once,
    "I2_bill_paid_by_one_payment_or_still_due": inv2_bill_paid_or_due,
    "I3_own_moves_net_to_zero": inv3_own_moves_net_zero,
    "I4_no_genuine_transaction_merged": inv4_no_genuine_row_merged,
    "I5_income_excludes_moves_and_loan_proceeds": inv5_income_excludes_moves_and_loans,
    "I6_card_reserved_once_per_period": inv6_card_reserved_once,
}

# Known failures on the CURRENT engine, pinned exactly. The 189-case sweep (PERSONA_SIZE=full, 2026-12-10) found
# no violation of I1 to I6, so this is empty; the one finding so far is the pure twin test below (an xfail):
# {invariant: {"cases": {case_id, ...}, "reason": str}}. The test asserts that the violating set, within the
# cases currently generated, equals the pinned set (a fix empties it, a regression grows it; both fail the
# test), then reports an xfail so the finding stays visible on every run. Production code is not changed here.
KNOWN_FAILURES: dict[str, dict] = {}


def _violations(name: str, results) -> dict[str, list[str]]:
    fn = INVARIANTS[name]
    return {c.case_id: v for c in CASES if (v := fn(c, results[c.case_id]))}


@pytest.mark.parametrize("name", list(INVARIANTS))
def test_invariant(name, results):
    got = _violations(name, results)
    known = KNOWN_FAILURES.get(name)
    pinned = {cid for cid in (known["cases"] if known else ()) if cid in {c.case_id for c in CASES}}
    assert set(got) == pinned, (
        f"{name}: violating cases {sorted(set(got) - pinned)} are not pinned; pinned cases that now pass: {sorted(pinned - set(got))}. "
        + "; ".join(f"{k}: {v[:2]}" for k, v in list(got.items())[:3]))
    if pinned:
        pytest.xfail(known["reason"])


def test_grammar_is_deterministic_and_complete():
    again = cases(SIZE)
    assert [json.dumps(c.spec, sort_keys=True) for c in again] == [json.dumps(c.spec, sort_keys=True) for c in CASES]
    assert {c.persona for c in CASES} == set(PERSONAS) and len(PERSONAS) == 9
    assert {c.descriptor for c in CASES} == set(DESCRIPTOR_FORMATS) and len(DESCRIPTOR_FORMATS) == 7
    assert {e for c in CASES for e in c.events} == set(EVENTS) and len(EVENTS) == 9


def test_invariant_checks_can_fail():
    """A guard on the guards: each check reports a doctored result, so a green run means something."""
    case = next(c for c in cases("fast") if c.persona == "two_current_one_card")
    bill = next(b for b in case.truth["bills"] if b["paid_this_period"])
    mv = case.truth["own_moves"][0]
    base = {"planned": [], "looks_paid": [], "statements": {}, "visible_ids": list(case.truth["genuine_ids"]), "flows": {}}
    assert inv2_bill_paid_or_due(case, {**base, "planned": [{"name": bill["name"], "account_id": bill["account_id"],
                                                            "expected_date": "2026-11-20", "card_dest_account_id": None}]})
    assert inv3_own_moves_net_zero(case, {**base, "flows": {mv["debit"]: "spend:spend", mv["credit"]: "income:income"}})
    assert inv4_no_genuine_row_merged(case, {**base, "visible_ids": base["visible_ids"][1:]})
    assert inv5_income_excludes_moves_and_loans(case, {**base, "flows": {mv["credit"]: "income:income"}})
    dup = {"planned": [{"name": "X", "account_id": "a", "expected_date": "2026-11-20", "card_dest_account_id": "c"}] * 2}
    assert inv1_payment_linked_once(case, {**base, **dup}) and inv6_card_reserved_once(case, {**base, **dup})


def test_twin_eleven_pound_rows_stay_two_in_the_cadence_detector():
    """I4, pure: two genuine same-day, same-amount, same-account rows (differing running balances) are
    two rows of evidence, never one. The recurring detector's signature dedupe drops one."""
    from app.routers import analytics

    def row(i, d, who):
        return {"_id": f"x{i}", "account_id": "a", "date": datetime.fromisoformat(d), "amount": 11.0, "transaction_type": "debit",
                "description": f"FASTER PAYMENT {who}", "merchant_name": "FASTER PAYMENT", "category": "Eating Out", "running_balance": 100.0 - i}
    rows = [row(1, "2026-09-12", "A"), row(2, "2026-10-12", "A"), row(3, "2026-11-12", "A"), row(4, "2026-11-12", "B")]
    series = analytics._detect_recurring(rows, trusted_categories=set(analytics.DEFAULT_RECURRING_CATEGORIES), today=TODAY,
                                         pay_period_config=PAY_CONFIG)
    seen = sum(s.get("occurrences", 0) for s in series)
    if seen < 4:
        pytest.xfail(f"recurring detector merged two genuine same-day GBP 11 rows into one occurrence (saw {seen} of 4): "
                     "_detect_recurring's (date, amount, account) signature dedupe, analytics.py ~954, is step 3's target")
    assert seen == 4


# ---------------------------------------------------------------------------
# Goldens
# ---------------------------------------------------------------------------

def _golden_view(res: dict) -> dict:
    return {k: res[k] for k in ("spend", "left_to_spend", "statements", "planned", "predictions", "looks_paid")}


@pytest.mark.skipif(SIZE != "fast", reason="goldens are committed for the fast set only")
@pytest.mark.parametrize("case", [c for c in CASES if c.case_id in FAST_IDS], ids=lambda c: slug(c.case_id)[:60])
def test_reader_goldens(case, results):
    got = json.loads(json.dumps(_golden_view(results[case.case_id]), sort_keys=True, default=str))
    path = GOLDEN_DIR / f"{case.persona.replace('_', '-')}--{case.descriptor.replace('_', '-')}--s{case.seed}.json"
    if os.environ.get("PERSONA_WRITE") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
        return
    assert path.exists(), f"missing golden {path.name}; run with PERSONA_WRITE=1 and review"
    want = json.loads(path.read_text())
    assert got == want, f"{case.case_id}: a reader's output moved. If on purpose, regenerate with PERSONA_WRITE=1 and explain each change."
