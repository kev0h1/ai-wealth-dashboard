"""H140: the scenario regression suite.

Every JSON file in tests/scenarios/ is a synthetic situation (see
tests/scenarios/README.md). It is seeded into the disposable wealth_test_*
database and run through the REAL builders and walks, with only "today"
patched:

  analytics.get_cashflow              (the cashflow lists every screen reads:
                                       the real builder plus the live-balance
                                       overlay and period facts)
  analytics.compute_safe_to_spend     (pooled Left to spend)
  analytics.at_risk_count             (the Upcoming badge)
  companion.compute_today_items       (cover plan, payday plan, per-account
                                       position and Spend from)

Expected values are hand-computed in each fixture (never copied from a run).
The computed snapshot is also written to tests/scenarios/out/<slug>.json and
compared with the committed file; the frontend gate (check:scenarios) replays
those snapshots through the client walks.

Motor binds a client to the first event loop that touches it, and the shared
module-level client is spent by the time this test runs (conftest's autouse
cache cleanup uses asyncio.run). So each scenario opens its OWN guarded client
inside its own loop and rebinds every `*_col` name in the app modules to it for
the duration of the run (restored afterwards, including modules first imported
during it). Nothing is faked.
"""
import asyncio
import inspect
import json
import os
import re
import sys
import warnings
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import app.db.collections as dbc
from app.core import timeutil
from app.db.guard import TEST_DB_NAME_RE, make_guarded_client_class

SCEN_DIR = Path(__file__).parent / "scenarios"
OUT_DIR = SCEN_DIR / "out"
FIXTURES = sorted(SCEN_DIR.glob("*.json"))
LONDON = ZoneInfo("Europe/London")


def _uid(slug: str) -> str:
    return f"scenario-{slug}@example.test"


def _app_modules():
    return [m for n, m in list(sys.modules.items()) if m is not None and (n == "app" or n.startswith("app."))]


def leaked_test_handles() -> list[str]:
    """H143: module-level `*_col` handles in the app that are not real Motor
    collections (a test's fake bound by a lazy import while db_collections was
    patched, or a handle left rebound). Empty when the process is clean.
    Functions are exempt by inspect.isroutine (runtime_settings defines
    `_settings_col()` getters); a Motor handle is checked by isinstance."""
    from motor.motor_asyncio import AsyncIOMotorCollection

    bad = []
    for mod in _app_modules():
        for attr, value in list(vars(mod).items()):
            if attr.endswith("_col") and value is not None and not inspect.isroutine(value) \
                    and not isinstance(value, AsyncIOMotorCollection):
                bad.append(f"{mod.__name__}.{attr} = {type(value).__module__}.{type(value).__qualname__}")
    return sorted(bad)


def _rebind_collections(client):
    """Point every module-level collection handle in the app at `client`.

    Returns a restore callable. Modules first imported DURING the run (lazy
    imports inside handlers) bind the new collections at import time, so the
    restore scans every module again and puts the original handles back by
    name; nothing is left pointing at a closed client for later tests.
    """
    from motor.motor_asyncio import AsyncIOMotorCollection
    from app.core.config import MONGO_DB

    assert TEST_DB_NAME_RE.match(MONGO_DB), "scenario suite only runs against a wealth_test_* database"
    leaked = leaked_test_handles()
    assert not leaked, (
        "an earlier test left fake collection handles bound in app modules (H143: pre-import lazily "
        "imported modules before patching db_collections): " + "; ".join(leaked)
    )
    originals = {
        v.name: v for k, v in vars(dbc).items()
        if k.endswith("_col") and isinstance(v, AsyncIOMotorCollection)
    }
    original_db = dbc.db
    new_db = client[MONGO_DB]
    # A204: keep the duplicate-hiding class on transactions, so scenarios read it as production does.
    from app.db.scoped import DedupedTransactionsCollection
    new_cols = {
        name: (DedupedTransactionsCollection(new_db, name, field="account_id")
               if isinstance(originals[name], DedupedTransactionsCollection) else new_db[name])
        for name in originals
    }

    def is_old(v):
        return isinstance(v, AsyncIOMotorCollection) and v.database.name == MONGO_DB and v.name in new_cols \
            and v.database is not new_db

    def to_new(v):
        if is_old(v):
            return new_cols[v.name]
        if v is original_db:
            return new_db
        # A module-level tuple or list of handles (counted_accounts._COLLECTIONS).
        if type(v) in (tuple, list) and any(is_old(x) for x in v):
            return type(v)(new_cols[x.name] if is_old(x) else x for x in v)
        return None

    def to_original(v):
        def back(x):
            if isinstance(x, AsyncIOMotorCollection) and x.database is new_db and x.name in originals:
                return originals[x.name]
            return x
        if v is new_db:
            return original_db
        if type(v) in (tuple, list) and any(back(x) is not x for x in v):
            return type(v)(back(x) for x in v)
        new = back(v)
        return new if new is not v else None

    def rebind(convert):
        for mod in _app_modules():
            for attr, value in list(vars(mod).items()):
                new = convert(value)
                if new is not None:
                    setattr(mod, attr, new)

    def restore():
        rebind(to_original)

    try:
        rebind(to_new)
    except BaseException:
        restore()  # a mid-swap failure must not leave closed-client handles behind
        raise
    return restore


def _freeze_clock(fixed_now: datetime):
    """Replace `datetime` and `date` in every app module with subclasses whose
    now()/utcnow()/today() return the scenario's day at 09:00 London, so the
    90-day wall-clock reads in analytics, companion and friends cannot make a
    snapshot drift. isinstance() still accepts real datetimes (metaclass).
    Returns a restore callable."""
    real_dt, real_date = datetime, date

    class _DTMeta(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_dt)

    class _DateMeta(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_date)

    class FrozenDatetime(real_dt, metaclass=_DTMeta):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz is not None else fixed_now.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return fixed_now.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return fixed_now.replace(tzinfo=None)

    class FrozenDate(real_date, metaclass=_DateMeta):
        @classmethod
        def today(cls):
            return fixed_now.date()

    patched: list[tuple[object, str, object]] = []
    try:
        for mod in _app_modules():
            for attr, value in list(vars(mod).items()):
                if value is real_dt:
                    patched.append((mod, attr, value))
                    setattr(mod, attr, FrozenDatetime)
                elif value is real_date:
                    patched.append((mod, attr, value))
                    setattr(mod, attr, FrozenDate)
    except BaseException:
        for mod, attr, value in reversed(patched):
            setattr(mod, attr, value)
        raise

    def restore():
        for mod, attr, value in reversed(patched):
            setattr(mod, attr, value)

    return restore


def _dt(iso: str) -> datetime:
    d = date.fromisoformat(iso[:10])
    return datetime(d.year, d.month, d.day)


_DATETIME_FIELDS = ("created_at", "effective_from", "created_period_start", "created_period_end")


def _datetimes(doc: dict) -> dict:
    """Goal and set-aside docs store these as datetimes; fixtures carry ISO dates."""
    return {k: (_dt(v) if k in _DATETIME_FIELDS and isinstance(v, str) else v) for k, v in doc.items()}


async def _seed(spec: dict, uid: str) -> None:
    from app.routers.analytics import PATTERNS_VERSION

    col = dbc
    # The disposable database is shared by every scenario in the run and fixture
    # account ids are plain strings, so empty the seeded collections first.
    # `_rebind_collections` has already asserted this is a wealth_test_* database.
    for c in (col.preferences_col, col.accounts_col, col.manual_accounts_col, col.cashflow_cache_col,
              col.transactions_col, col.commitments_col, col.allocations_col, col.card_terms_col, col.upcoming_overrides_col, col.finexer_consents_col, col.payment_checks_col):
        await c.delete_many({})
    await col.preferences_col.insert_one({
        "user_id": uid,
        "pay_period_config": spec["pay_period_config"],
        "income_streams": spec.get("confirmed_income_streams") or [],
    })
    for acc in spec.get("accounts", []):
        if isinstance(acc.get("looks_paid", {}).get("detected_at"), str):  # G504: ISO instant in the fixture
            acc = {**acc, "looks_paid": {**acc["looks_paid"], "detected_at": datetime.fromisoformat(acc["looks_paid"]["detected_at"])}}
        await col.accounts_col.insert_one({"user_id": uid, **acc})
    # G506: consent docs; ISO instants become stored naive-UTC datetimes.
    for fc in spec.get("finexer_consents", []):
        await col.finexer_consents_col.insert_one({"user_id": uid, **{
            k: (datetime.fromisoformat(v.replace("Z", "")) if k in ("last_synced", "last_webhook_at", "last_sync_error_at") and isinstance(v, str) else v)
            for k, v in fc.items()}})
    for acc in spec.get("manual_accounts", []):
        await col.manual_accounts_col.insert_one({"user_id": uid, **acc})
    cache = {"_id": uid, "patterns_version": PATTERNS_VERSION, "bnpl_commitments": [],
             "recurring_spend": [], "recurring_income": [], "avg_daily_spend": 0,
             **spec.get("cashflow_cache", {})}
    await col.cashflow_cache_col.insert_one(cache)
    for t in spec.get("transactions", []):
        await col.transactions_col.insert_one({**t, "user_id": uid, "date": _dt(t["date"])})
    for c in spec.get("commitments", []):
        await col.commitments_col.insert_one({"user_id": uid, **_datetimes(c)})
    for a in spec.get("allocations", []):
        await col.allocations_col.insert_one({"user_id": uid, **_datetimes(a)})
    for term in spec.get("card_terms", []):
        await col.card_terms_col.insert_one({"user_id": uid, **term})
    for ov in spec.get("upcoming_overrides", []):
        await col.upcoming_overrides_col.insert_one({"uid": uid, "scope": "one", **ov})


def _r2(x):
    return None if x is None else round(float(x), 2)


async def _compute(spec: dict, uid: str) -> dict:
    from app.routers import analytics
    from app.routers.allocations import list_account_plans
    from app.services import companion
    from app.services.pay_period import _next_payday, get_pay_period_for_date

    today_d = timeutil.user_today()
    cfg = spec["pay_period_config"]
    # The real GET /cashflow handler: builder + live balance overlay + period facts.
    resp = await analytics.get_cashflow({"email": uid})
    sts = await analytics.compute_safe_to_spend(uid)
    at_risk = await analytics.at_risk_count({"email": uid})
    elig: dict = {}
    items = await companion.compute_today_items(uid, persist=False, account_eligibility_out=elig)
    plans = (await list_account_plans({"email": uid})).get("items") or []
    accounts = [
        {k: v for k, v in (a | {"id": str(a["_id"])}).items() if k not in ("_id", "user_id")}
        async for a in dbc.accounts_col.find({"user_id": uid})
    ]
    next_pay = _next_payday(today_d, cfg)
    pstart, pend = get_pay_period_for_date(today_d, cfg)
    return {
        "name": spec["name"],
        "today": today_d.isoformat(),
        "days_to_payday": (next_pay - today_d).days,
        "period": {"start": pstart.isoformat(), "end": pend.isoformat()},
        "safe_to_spend": {
            **{k: sts.get(k) for k in (
                "safe_to_spend", "safe_to_spend_cash",
                "commitments_reserved", "allocations_reserved", "calculation_status",
                "lowest_projected_balance", "left_to_spend_lines",
            )},
            # G506: only when present, so every other snapshot stays byte for byte as it was.
            **{k: sts[k] for k in ("unavailable_components", "stale_accounts") if sts.get(k)},
        },
        "at_risk_count": at_risk["count"],
        "cashflow": {
            **{k: resp.get(k, []) for k in (
                "upcoming_bills", "upcoming_income", "internal_inflows", "observed_pending_bills",
            )},
            "spendable_balance": resp.get("spendable_balance"),
            "next_payday": resp.get("next_payday"),
            "period": resp.get("period"),
            # H142: only when present, so the step 1 snapshots stay byte for byte as they were.
            **{k: resp[k] for k in ("observed_income", "plans_reserved", "plans_count", "allocations") if resp.get(k)},
        },
        "accounts": sorted(accounts, key=lambda a: a["id"]),
        "account_eligibility": elig,
        "account_plans": plans,
        "items": [
            {k: i.get(k) for k in ("id", "type", "amount", "total", "moves", "dests", "salary", "covered", "income_note", "habitual_note", "plan_dest", "plan_shortfall", "cover_note", "cover_split", "last_resort")
             if k in i}
            for i in items
        ],
    }


def _run_scenario(spec: dict, slug: str, monkeypatch, fixed_hour: int = 9) -> dict:
    from app.core.config import MONGO_URI

    uid = _uid(slug)
    today_d = date.fromisoformat(spec["today"])
    fixed_now = datetime(today_d.year, today_d.month, today_d.day, fixed_hour, 0, tzinfo=LONDON)
    monkeypatch.setattr(timeutil, "user_now", lambda: fixed_now)
    monkeypatch.setattr(timeutil, "user_today", lambda: today_d)

    async def go():
        client = make_guarded_client_class()(MONGO_URI, maxPoolSize=5, serverSelectionTimeoutMS=8000)
        restore = _rebind_collections(client)
        unfreeze = _freeze_clock(fixed_now)
        try:
            await _seed(spec, uid)
            if spec.get("sync_payment_check"):
                # G537: the sync-time payment check (tiers 1 and 2, no model) runs
                # before anything reads the forecast, exactly as the worker does.
                from app.services import payment_check, recurring_judge
                reply = spec.get("payment_check_model_reply")
                if reply is not None:
                    # G538: the reconciliation pass with the model mocked (no paid call).
                    async def _fake_model(_uid, _prompt):
                        return reply
                    monkeypatch.setattr(payment_check, "_call_model", _fake_model)
                    monkeypatch.setattr(payment_check, "OPENROUTER_API_KEY", "test-key")
                    monkeypatch.setattr(recurring_judge, "_model_calls_allowed", True)
                await payment_check.run_for_user(uid, allow_model=reply is not None)
            return await _compute(spec, uid)
        finally:
            unfreeze()
            restore()
            client.close()

    return asyncio.run(go())


def _json_roundtrip(obj) -> dict:
    return json.loads(json.dumps(obj, sort_keys=True, default=str))


def _moves(snapshot: dict) -> list[dict]:
    out = []
    for item in snapshot["items"]:
        if item["type"] != "move":
            continue
        for m in item.get("moves") or []:
            mm = m["move_map"]
            out.append({"from": mm["from"]["account_id"], "to": mm["to"]["account_id"], "amount": m["amount"],
                        "card": item["id"]})
    return out


class ScenarioKnownGap(UserWarning):
    """A tracked backend defect pinned by a scenario (expected.known_gaps)."""


class _Checker:
    """Asserts expected values, with a per-assertion backend known-gap mechanism
    mirroring the frontend one (`frontend_known_gaps`).

    `expected.known_gaps` maps an assertion key to `{"correct": <value>, "reason": "..."}`.
    The fixture's own expected value for that key pins the CURRENT (wrong) behaviour
    exactly, `correct` is the hand-computed value the code should produce. Every run
    prints the gap (a pytest warning), and the run FAILS the moment the code stops
    being wrong: when the actual figure equals `correct` the gap is stale and must be
    deleted, with the expectation moved to the correct figure.
    """

    def __init__(self, spec: dict):
        self.where = f"[{spec['name']}]"
        self.gaps = spec["expected"].get("known_gaps") or {}
        self.pinned = set(spec["expected"].get("pinned_wrong") or [])
        self.used: set[str] = set()
        # A gap and a pin go together: deleting a gap must not silently turn the pinned wrong figure
        # into the plain expectation, and a pin with no gap hides nothing either.
        assert self.pinned == set(self.gaps), (
            f"{self.where} expected.pinned_wrong and expected.known_gaps must name the same assertion keys: "
            f"only in pinned_wrong {sorted(self.pinned - set(self.gaps))}, only in known_gaps {sorted(set(self.gaps) - self.pinned)}"
        )

    def check(self, key: str, got, want) -> None:
        gap = self.gaps.get(key)
        if gap is None:
            assert got == want, f"{self.where} {key}: got {got}, expected {want}"
            return
        self.used.add(key)
        assert "correct" in gap and gap.get("reason"), f"{self.where} known gap {key!r} needs correct and reason"
        msg = (f"{self.where} known backend gap, {key}: pinned current figure {want}, correct figure {gap['correct']}. {gap['reason']}")
        print(f"scenarios: {msg}", file=sys.stderr)  # also visible with -p no:warnings
        warnings.warn(
            f"{self.where} known backend gap, {key}: pinned current figure {want}, correct figure {gap['correct']}. {gap['reason']}",
            ScenarioKnownGap, stacklevel=2,
        )
        assert got != gap["correct"], (
            f"{self.where} stale known gap {key!r}: the figure is now the correct {got}. "
            "Delete the gap from expected.known_gaps and set the expected value to the correct figure."
        )
        assert got == want, (
            f"{self.where} {key}: got {got}, but the pinned current behaviour is {want} "
            f"(the correct figure would be {gap['correct']}). If the code now differs on purpose, re-derive by hand."
        )

    def finish(self) -> None:
        unused = set(self.gaps) - self.used
        assert not unused, f"{self.where} known gaps match no assertion key: {sorted(unused)}"


def _check_expected(snap: dict, spec: dict) -> None:
    exp = spec["expected"]
    where = f"[{spec['name']}]"
    chk = _Checker(spec)
    chk.check("left_to_spend", _r2(snap["safe_to_spend"]["safe_to_spend"]), _r2(exp["left_to_spend"]))
    assert snap["at_risk_count"] == exp["at_risk_count"], f"{where} at_risk_count"
    # G506: the calculation status and the stale accounts, only when the fixture states them.
    if "calculation_status" in exp:
        assert snap["safe_to_spend"]["calculation_status"] == exp["calculation_status"], f"{where} calculation_status"
    if "stale_accounts" in exp:
        got = {a["id"]: a["reason"] for a in snap["safe_to_spend"].get("stale_accounts", [])}
        assert got == exp["stale_accounts"], f"{where} stale_accounts {got}"
    if "spendable_balance" in exp:
        chk.check("spendable_balance", _r2(snap["cashflow"]["spendable_balance"]), _r2(exp["spendable_balance"]))
    if "plans_reserved" in exp:
        chk.check("plans_reserved", _r2(snap["cashflow"].get("plans_reserved") or 0), _r2(exp["plans_reserved"]))
    if "allocations_reserved" in exp:
        chk.check("allocations_reserved", _r2(snap["safe_to_spend"].get("allocations_reserved") or 0), _r2(exp["allocations_reserved"]))
    elig = snap["account_eligibility"]
    if "lines" in exp:
        # G436: what Left to spend is made of, hand-derived in the notes.
        got_lines = snap["safe_to_spend"].get("left_to_spend_lines") or {}
        for key, want in exp["lines"].items():
            chk.check(f"lines {key}", _r2(got_lines.get(key)), _r2(want))
    if "spend_from_total" in exp:
        # G436: this fixture names every eligible current account. Each figure is
        # that account's own, and they add up to the named total (with Left to
        # spend when no explicit line applies), moves between accounts netting to zero.
        ids = set((exp.get("accounts") or {}).keys())
        got_total = sum(float(elig[acct_id].get("spend_from_headroom") or 0) for acct_id in ids)
        chk.check("spend_from total", _r2(got_total), _r2(exp["spend_from_total"]))
    for acct_id, want in (exp.get("accounts") or {}).items():
        got = elig.get(acct_id)
        assert got is not None, f"{where} no account position for {acct_id}"
        spend_from = want.get("spend_from", want.get("available"))
        if spend_from is not None:
            chk.check(f"{acct_id} spend_from", _r2(got["spend_from_headroom"]), _r2(spend_from))
        for key in ("after_payments", "low_point", "plans_reserved", "after_payments_and_plans", "headroom"):
            if key in want:
                chk.check(f"{acct_id} {key}", _r2(got[key]), _r2(want[key]))
        if "verdict" in want:
            chk.check(f"{acct_id} verdict", _verdict(got), want["verdict"])
        # G410: the earmark fields (absent from the payload when there is no earmark).
        if "earmarked_total" in want:
            chk.check(f"{acct_id} earmarked_total", _r2(got.get("earmarked_total") or 0), _r2(want["earmarked_total"]))
        if "earmarks_out" in want:
            chk.check(
                f"{acct_id} earmarks_out",
                sorted((e["to_account_id"], _r2(e["amount"])) for e in got.get("earmarks_out") or []),
                sorted((e["to"], _r2(e["amount"])) for e in want["earmarks_out"]),
            )
        if "covered_by_move" in want:
            cov = got.get("covered_by_move") or {}
            chk.check(f"{acct_id} covered_by_move amount", _r2(cov.get("amount") or 0), _r2(want["covered_by_move"]["amount"]))
            chk.check(
                f"{acct_id} covered_by_move from",
                sorted((e["account_id"], _r2(e["amount"]), e.get("source_kind") or "") for e in cov.get("from") or []),
                sorted((e["account_id"], _r2(e["amount"]), e.get("source_kind") or "") for e in want["covered_by_move"]["from"]),
            )
        if "last_resort" in want:
            # G496: the read-only last-resort suggestion (None = the field is absent).
            lr = got.get("last_resort")
            chk.check(
                f"{acct_id} last_resort",
                None if lr is None else [(o["plan_id"], o["kind"], _r2(o["frees"])) for o in lr["options"]],
                None if want["last_resort"] is None else [(o[0], o[1], _r2(o[2])) for o in want["last_resort"]],
            )
        if "short_after_cover" in want:
            chk.check(f"{acct_id} short_after_cover", _r2(got.get("short_after_cover")), _r2(want["short_after_cover"]))
        if "spend_from_requires_move" in want:
            chk.check(f"{acct_id} spend_from_requires_move", bool(got.get("spend_from_requires_move")), bool(want["spend_from_requires_move"]))
        if want.get("no_earmark"):
            for key in ("earmarks_out", "earmarked_total", "covered_by_move", "short_after_cover"):
                assert key not in got, f"{where} {acct_id} must carry no {key} when nothing is earmarked"
    for acct_id in exp.get("not_spendable") or []:
        # Savings pots and the like: in no pool, so no balance of theirs is in the pooled figure.
        doc = next(a for a in snap["accounts"] if a["id"] == acct_id)
        from app.routers.analytics import _account_pool_kind
        assert _account_pool_kind(doc) != "spendable", f"{where} {acct_id} is in the spendable pool"
    for acct_id, rows in (exp.get("account_rows") or {}).items():
        from app.routers.accounts import _engine_source_eligible, _transaction_diagnostics
        from app.routers.analytics import _account_pool_kind
        doc = next(a for a in snap["accounts"] if a["id"] == acct_id)
        diag = _transaction_diagnostics(doc)
        for key, val in rows.items():
            if key == "pool":
                got = _account_pool_kind(doc)
            elif key == "cover_source_eligible":
                got = _engine_source_eligible(doc)
            else:
                got = diag[key]
            chk.check(f"{acct_id} row {key}", got, val)
    cover = exp.get("cover_plan")
    if cover is not None:
        moves = _moves(snap)
        chk.check("cover moves_total", _r2(sum(m["amount"] for m in moves)), _r2(cover["moves_total"]))
        got_moves = sorted((m["from"], m["to"], _r2(m["amount"])) for m in moves)
        want_moves = sorted((m["from"], m["to"], _r2(m["amount"])) for m in cover["moves"])
        chk.check("cover moves", got_moves, want_moves)
        # G428: the plain sentence naming the savings account when current accounts cannot cover it alone.
        if "cover_note" in cover:
            notes = [i.get("cover_note") for i in snap["items"] if i["type"] == "move" and i.get("cover_note")]
            chk.check("cover note", notes, [cover["cover_note"]])
        for move in cover["moves"]:
            if "plan_ids" not in move:
                continue
            matching_cards = [
                item for item in snap["items"] if item["type"] == "move"
                and any(m["move_map"]["to"]["account_id"] == move["to"] for m in item.get("moves") or [])
            ]
            # G414: one account gets one combined recommendation. Its payment
            # and plan needs can share the amount, but the plan metadata must
            # remain on that one card so the client can offer Edit plan.
            chk.check(f"cover {move['to']} one combined card", len(matching_cards), 1)
            plans = (matching_cards[0].get("plan_dest") or {}).get("plans") or []
            chk.check(
                f"cover {move['to']} plan actions",
                sorted(str(p.get("id")) for p in plans),
                sorted(str(plan_id) for plan_id in move["plan_ids"]),
            )
    plan = next((i for i in snap["items"] if i["type"] == "payday_plan"), None)
    want_plan = exp.get("payday_plan")
    chk.check("payday_plan present", plan is not None, want_plan is not None)
    if want_plan is not None and plan is not None:
        chk.check("payday_plan total", _r2(plan["total"]), _r2(want_plan["total"]))
        if "salary_amount" in want_plan:
            chk.check("payday_plan salary amount", _r2(plan["salary"]["amount"]), _r2(want_plan["salary_amount"]))
        if "dests" in want_plan:
            got = {d["account_id"]: _r2(d["move"]) for d in plan["dests"] if d["move"] > 0}
            chk.check("payday_plan dests", got, {k: _r2(v) for k, v in want_plan["dests"].items()})
        if "stays" in want_plan:
            chk.check("payday_plan stays", plan["salary"]["stays"], want_plan["stays"])
        if "habitual_note" in want_plan:
            chk.check("payday_plan habitual_note", bool(plan.get("habitual_note")), want_plan["habitual_note"])
        for acct_id in want_plan.get("no_rows") or []:
            # G402: no requirement, no row; account type is never consulted.
            assert all(d["account_id"] != acct_id for d in plan["dests"]), f"{acct_id} must have no payday plan row"
        if "keeps" in want_plan:
            got = {k["name"]: _r2(k["amount"]) for k in (plan["salary"].get("keeps") or [])}
            chk.check("payday_plan keeps", got, {k: _r2(v) for k, v in want_plan["keeps"].items()})
        if "reasons" in want_plan:
            got = {d["account_id"]: sorted([r["name"], r["kind"], _r2(r["amount"])] for r in d.get("reasons") or [])
                   for d in plan["dests"] if d.get("reasons")}
            want = {k: sorted([r[0], r[1], _r2(r[2])] for r in v) for k, v in want_plan["reasons"].items()}
            chk.check("payday_plan reasons", got, want)
    chk.finish()


def _verdict(position: dict) -> str:
    after, low = position.get("after_payments"), position.get("low_point")
    short = (after is not None and after < 0) or (low is not None and low < 0)
    return "short" if short else "covered"


def _check_invariants(snap: dict, spec: dict) -> None:
    where = f"[{spec['name']}]"
    for acct_id, pos in snap["account_eligibility"].items():
        # 2. A short verdict is exactly: after payments or low point below zero.
        assert (_verdict(pos) == "short") == (
            (pos.get("after_payments") is not None and pos["after_payments"] < 0)
            or (pos.get("low_point") is not None and pos["low_point"] < 0)
        ), f"{where} {acct_id} verdict rule"
        # G436: nothing is shared out, so none of the retired allocation fields exist.
        for gone in ("allocation_order", "allocation_unassigned", "spend_from_capped"):
            assert gone not in pos, f"{where} {acct_id} carries the retired field {gone}"
    # 1. G436: Left to spend is exactly the per-account figures added up, less plans on no
    #    counted account and the buffer. An account that is not shown (uncertain) contributes
    #    its own closing figure less its plans.
    _check_headline_is_the_sum(snap, where)
    # 3. Each cover-plan card's headline total equals the sum of its moves.
    for item in snap["items"]:
        # A192: a "nothing can cover this" card (no source) carries no moves.
        if item["type"] == "move" and "moves" in item:
            assert _r2(item["amount"]) == _r2(sum(m["amount"] for m in item["moves"])), (
                f"{where} cover card {item['id']} headline total differs from its moves"
            )
    # 4. The payday plan's total equals the sum of its destination moves.
    plan = next((i for i in snap["items"] if i["type"] == "payday_plan"), None)
    if plan is not None:
        assert _r2(plan["total"]) == _r2(sum(d["move"] for d in plan["dests"])), f"{where} payday plan total vs dests"
    # 5. Every in-period bill appears in exactly one account walk.
    _check_each_bill_in_one_walk(snap, where)
    # 6. A goal or set-aside is tracked at its source, so its pot is never a payday-plan destination.
    if plan is not None:
        pots = {str(p["account_id"]) for c in spec.get("commitments", []) for p in c.get("funding_pots", [])}
        pots |= {str(a["fill_account_id"]) for a in spec.get("allocations", []) if a.get("fill_account_id")}
        for d in plan["dests"]:
            assert d["account_id"] not in pots, f"{where} payday plan routes money into the goal or set-aside pot {d['account_id']}"
    # 7. A savings pot, card or excluded account is in no pool: the pooled spendable balance is
    #    exactly the counted current accounts.
    from app.routers.analytics import _account_pool_kind
    counted = sum(a["balance"] for a in snap["accounts"] if _account_pool_kind(a) == "spendable" and a["balance"] >= 0)
    assert _r2(snap["cashflow"]["spendable_balance"]) == _r2(counted), f"{where} spendable balance includes a non-spendable account"


def _check_headline_is_the_sum(snap: dict, where: str) -> None:
    from app.routers.analytics import _account_pool_kind

    sts = snap["safe_to_spend"]
    lines = sts.get("left_to_spend_lines")
    if sts.get("calculation_status") != "complete" or not lines:
        return
    counted = {
        a["id"] for a in snap["accounts"]
        if _account_pool_kind(a) == "spendable"
        and snap["account_eligibility"].get(a["id"], {}).get("is_current_account", False)
    }
    total = 0.0
    plans_on_counted = 0.0
    for aid in counted:
        pos = snap["account_eligibility"][aid]
        plans_on_counted += float(pos.get("plans_reserved") or 0.0)
        if pos.get("uncertain"):
            total += float(pos.get("after_payments_and_money_in", pos.get("after_payments")) or 0.0) - float(pos.get("plans_reserved") or 0.0)
        else:
            total += float(pos["spend_from_headroom"])
    plans_off = float(lines["plans_total"]) - plans_on_counted
    expected = round(total - plans_off - float(lines["buffer"]), 2)
    assert abs(expected - float(sts["safe_to_spend"])) < 0.015, (
        f"{where} Left to spend {sts['safe_to_spend']} is not the account figures added up ({round(total, 2)}) "
        f"less plans not on an account ({round(plans_off, 2)}) and the buffer: {expected}"
    )
    assert set(lines) == {"accounts_total", "plans_total", "buffer"}, f"{where} unexpected Left to spend lines {sorted(lines)}"
    assert abs(float(lines["accounts_total"]) - float(sts["lowest_projected_balance"])) < 0.015, f"{where} lowest_projected_balance is not the accounts line"


def _in_walk_window(snap: dict, bill: dict) -> bool:
    # G360: the period ends the day before payday, no lookahead.
    return 0 <= bill["days_away"] < snap["days_to_payday"]


def _check_each_bill_in_one_walk(snap: dict, where: str) -> None:
    """A bill in the period is counted once: on exactly one paying account, and
    never twice in the payload (the G354 double count). Fixtures never contain
    two genuinely identical same-day debits, so a repeat key is a duplicate."""
    known = {a["id"] for a in snap["accounts"]}
    counts: dict[tuple, int] = {}
    for bill in snap["cashflow"]["upcoming_bills"]:
        if not _in_walk_window(snap, bill) or bill.get("is_credit_card") or bill.get("observed_pending"):
            continue
        assert bill.get("account_id") in known, f"{where} bill {bill['name']} has no known paying account, so it is in no walk"
        key = (bill["name"], bill["expected_date"], bill["amount"])
        counts[key] = counts.get(key, 0) + 1
    for key, n in counts.items():
        assert n == 1, f"{where} bill {key} appears {n} times in the period"


@pytest.mark.parametrize("path", FIXTURES, ids=[p.stem for p in FIXTURES])
def test_scenario(path, monkeypatch):
    spec = json.loads(path.read_text())
    snap = _json_roundtrip(_run_scenario(spec, path.stem, monkeypatch))

    _check_expected(snap, spec)
    _check_invariants(snap, spec)

    out_path = OUT_DIR / f"{path.stem}.json"
    rendered = json.dumps(snap, indent=2, sort_keys=True) + "\n"
    assert not re.search(r"[0-9a-f]{24}", rendered), (
        f"scenario {path.stem}: the snapshot holds a generated ObjectId, which changes every run. "
        "Give the goal or set-aside an explicit _id in the fixture."
    )
    if os.environ.get("SCENARIO_WRITE") == "1":
        OUT_DIR.mkdir(exist_ok=True)
        out_path.write_text(rendered)
        return
    assert out_path.exists(), (
        f"no committed snapshot for {path.stem}: run `SCENARIO_WRITE=1 pytest tests/test_scenarios.py` "
        f"and review tests/scenarios/out/{path.stem}.json"
    )
    assert out_path.read_text() == rendered, (
        f"scenario {path.stem}: the computed snapshot differs from tests/scenarios/out/{path.stem}.json. "
        "If the change is intended, regenerate with SCENARIO_WRITE=1 pytest tests/test_scenarios.py, "
        "then review the diff: every changed figure must be explained by your change."
    )


def test_every_scenario_has_expected_notes():
    assert FIXTURES, "no scenarios found"
    for path in FIXTURES:
        spec = json.loads(path.read_text())
        assert len((spec["expected"].get("notes") or "").strip()) > 80, (
            f"{path.name}: expected.notes must show the hand computation"
        )


def test_frozen_clock_is_what_every_module_sees(monkeypatch):
    """The wall clock is frozen for the run: every app module that imported
    `datetime` or `date` sees the scenario's day, whatever the real date is, and
    the scenario's snapshot does not move with the time of day either."""
    spec = json.loads((SCEN_DIR / "card-bill-unconfirmed-hold.json").read_text())
    seen = []
    import app.routers.analytics as analytics_mod
    import app.services.companion as companion_mod

    unfreeze = _freeze_clock(datetime(2026, 10, 12, 9, 0, tzinfo=LONDON))
    try:
        for mod in (analytics_mod, companion_mod):
            day = getattr(mod, "date", None) or mod._date
            seen.append((mod.datetime.now().date(), mod.datetime.utcnow().date(), day.today()))
        assert isinstance(datetime(2026, 1, 1), analytics_mod.datetime)
    finally:
        unfreeze()
    assert all(row == (date(2026, 10, 12),) * 3 for row in seen)
    assert analytics_mod.datetime is datetime  # restored
    early = _json_roundtrip(_run_scenario(spec, "clock-a", monkeypatch, fixed_hour=0))
    late = _json_roundtrip(_run_scenario(spec, "clock-a", monkeypatch, fixed_hour=22))
    assert early == late
