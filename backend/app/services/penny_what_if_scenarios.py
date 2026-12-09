"""G526: read-only what-ifs beyond a different pay date (G520).

Three tools, one scenario at a time, all rerunning the SAME engine Left to spend uses
(`window_inputs.build_window_inputs`, `account_walk.pooled_walk` under `POOLED_POLICY`,
`account_available.account_bases`), exactly as `penny_what_if_payday` does:

  what_if_pay_amount(amount | change)   a different pay amount on the expected payday
  what_if_bill_change(bill, new_date?, new_amount?, occurrence_date?)
                                        one occurrence of a bill moved and/or re-priced
  what_if_instalments(dates, total | amount_each, label?, account?)
                                        a purchase split into instalments on given dates

Each returns the same shape: the lowest expected balance before pay (the figure Left to spend is
built from, before set-asides and buffers), the balance expected on payday and the lowest point of
the NEXT period, the accounts expected to run short, and the bills on or crossing payday, each
beside the current prediction. Bounded to the current and next pay period and the 35-day horizon.

Read-only by construction: it reads the stored cashflow cache, preferences and accounts, never
calls `_load_cashflow_cache` (it can write on a miss), writes no collection and never touches the
data version. Penny-only (see routers/mcp.py `_EXCLUDED_TOOLS`): the question only arises from
something the user says in conversation, and the result names accounts and bills.

Not a life simulator (removed in G246): Penny can combine at most one of these at a time and does
not model life events (a move, a new partner's pay, childcare); that is declined, not approximated.
"""
from __future__ import annotations

import dataclasses
import logging
import math
from datetime import date, timedelta

logger = logging.getLogger(__name__)

_HORIZON_DAYS = 35  # `_build_cashflow_response` looks 35 days ahead; nothing past that is known.
_LIST_CAP = 15
_MAX_PAY = 1_000_000.0
_MAX_INSTALMENTS = 12

_COMMON_RULES = (
    "It reruns the same calculation Left to spend uses, changes nothing and is for this conversation only, "
    "so do not say the app has been updated. Quote the summary and figures verbatim, keep the 'if' wording, "
    "and state facts only: no advice, no 'you should', and never suggest investing or a product. "
    "Penny runs only one of these what-ifs at a time (it cannot combine them) and does not model life events (a move, a "
    "partner's pay, childcare, a new job); for those, say plainly that a combined life scenario is not "
    "available and offer one narrower what-if on figures the user supplies. Only the current and next pay "
    "period are covered."
)

WHAT_IF_PAY_AMOUNT_SCHEMA = {
    "type": "function",
    "function": {
        "name": "what_if_pay_amount",
        "description": (
            "Read-only what-if: how the current and next pay period would look IF the user's pay were a different "
            "amount, landing on the same expected payday ('what if this month's pay is £200 less', 'what if I'm paid "
            "£2,100'). Pass `amount` (the whole pay) OR `change` (signed, e.g. -200), not both. The pay lands on "
            "payday, so the lowest balance before pay does not move; the result shows the balance expected on payday "
            "and the lowest expected point of the next period, before and after, any account expected to run short, "
            "and the bills due on payday. For a different pay DATE use what_if_payday instead. " + _COMMON_RULES
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "amount": {"type": "number", "description": "The hypothetical total pay in pounds."},
                "change": {"type": "number", "description": "The hypothetical change to the expected pay in pounds, negative for less."},
            },
        },
    },
}

WHAT_IF_BILL_CHANGE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "what_if_bill_change",
        "description": (
            "Read-only what-if: how the current and next pay period would look IF one occurrence of an expected bill "
            "were paid on another date and/or for a different amount ('what if I move my rent to the 15th', 'what if "
            "the gas bill is £30 more'). Pass `bill` (its name as the app shows it) and `new_date` (ISO YYYY-MM-DD, "
            "worked out from today's date in the context) and/or `new_amount`. Only the next occurrence is changed "
            "unless `occurrence_date` names another. An unknown or ambiguous bill, or a date outside the current and "
            "next pay period, is refused with a reason, so say so plainly. It returns the lowest expected balance "
            "before pay, the balance on payday and the next period's lowest point, any account expected to run short "
            "and whether the bill crosses payday, each beside the current prediction. It does not edit the bill; if "
            "the user wants the real date changed, offer the existing edit as a proposal they confirm. "
            + _COMMON_RULES
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "bill": {"type": "string", "description": "The expected bill's name."},
                "new_date": {"type": "string", "description": "The hypothetical date for that occurrence, ISO YYYY-MM-DD."},
                "new_amount": {"type": "number", "description": "The hypothetical amount in pounds."},
                "occurrence_date": {"type": "string", "description": "Which occurrence, by its current expected date, ISO YYYY-MM-DD. Default: the next one."},
            },
            "required": ["bill"],
        },
    },
}

WHAT_IF_INSTALMENTS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "what_if_instalments",
        "description": (
            "Read-only what-if: how the current and next pay period would look IF a purchase were paid in "
            "instalments on given dates ('the sofa is £300 over three monthly payments, do all three fit'). Needs the "
            "ISO `dates` of every instalment (2 to 12) and either `total` (split equally, any penny remainder on the "
            "first) or `amount_each`; if the user has not given the dates or amounts, ask for them and do not assume "
            "fees, interest or a first payment date. Instalments dated after the next pay period are listed as not "
            "covered. `account` (optional) names the account that pays; without it the instalments count against the "
            "pooled balance only. It returns the lowest expected balance before pay, the balance on payday and the "
            "next period's lowest point, any account expected to run short and which instalments fall before or after "
            "payday, each beside the current prediction. " + _COMMON_RULES
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "dates": {"type": "array", "items": {"type": "string"}, "description": "Each instalment's date, ISO YYYY-MM-DD."},
                "total": {"type": "number", "description": "The overall price in pounds, split equally across the dates."},
                "amount_each": {"type": "number", "description": "The amount of each instalment in pounds."},
                "label": {"type": "string", "description": "What is being bought, for the wording."},
                "account": {"type": "string", "description": "The account the instalments come out of, if the user said."},
            },
            "required": ["dates"],
        },
    },
}

SCENARIO_SCHEMAS = [WHAT_IF_PAY_AMOUNT_SCHEMA, WHAT_IF_BILL_CHANGE_SCHEMA, WHAT_IF_INSTALMENTS_SCHEMA]
SCENARIO_TOOL_NAMES = frozenset(s["function"]["name"] for s in SCENARIO_SCHEMAS)


def _label(d: date) -> str:
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _short_label(d: date) -> str:
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def _num(v, name: str):
    """A finite float, or a ValueError naming the field."""
    if isinstance(v, bool) or v is None:
        raise ValueError(f"{name} must be a number")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(f):
        raise ValueError(f"{name} must be a finite number")
    return f


def _iso(v, name: str) -> date:
    try:
        return date.fromisoformat(str(v or "").strip())
    except ValueError:
        raise ValueError(f"{name} must be an ISO date, YYYY-MM-DD") from None


class _Ctx:
    """Everything one scenario reads, loaded once, read-only."""


async def _load(uid: str):
    from app.routers import analytics
    from app.services import pay_period as pp
    from app.services.account_available import counted_current_ids
    from app.services.account_walk import pooled_seed
    from app.services.counted_accounts import drop_excluded_items, is_excluded
    from app.services.window_inputs import LoadedAccounts, build_window_inputs

    prefs = await analytics.preferences_col.find_one({"user_id": uid}) or {}
    cached = await analytics.cashflow_cache_col.find_one({"_id": uid})
    if not cached:
        return None
    resp = await analytics._build_cashflow_response(cached, uid=uid)
    accounts = await analytics._safe_to_spend_accounts(uid)
    c = _Ctx()
    c.seed = pooled_seed(accounts)
    excluded_ids = {
        str(a["_id"]) for a in accounts
        if is_excluded(a) and a.get("_id") is not None
        and "credit" not in f"{a.get('type') or ''} {a.get('subtype') or ''}".lower()
    }
    c.balances = {str(a["_id"]): float(a.get("balance") or 0.0) for a in accounts if a.get("_id") is not None}
    c.names = {str(a["_id"]): (a.get("name") or "Account") for a in accounts if a.get("_id") is not None}

    async def _loader(_bills):
        return LoadedAccounts(live_balances=dict(c.balances), excluded_account_ids=set(excluded_ids))

    c.base = await build_window_inputs(
        uid, resp, prefs, load_balances=_loader, reapply_exclusions="always", load_when_no_bills=True,
    )
    c.counted = counted_current_ids(accounts)
    c.today = c.base.today
    c.pay = c.base.next_pay
    c.h = c.base.days_to_pay
    c.end = min(pp._next_payday(c.pay, c.base.pay_cfg), c.today + timedelta(days=_HORIZON_DAYS))
    c.end_days = (c.end - c.today).days
    c.salary_rows = list(c.base.payday_day_income)
    c.salary_ids = {id(i) for i in c.salary_rows}
    c.pay_total = round(sum(float(i["amount"]) for i in c.salary_rows), 2)
    lists = {
        "upcoming_bills": [dict(b) for b in resp.get("upcoming_bills", [])],
        "upcoming_income": list(resp.get("upcoming_income", [])),
    }
    drop_excluded_items(lists, excluded_ids)
    c.bills = lists["upcoming_bills"]
    c.other_income = [i for i in lists["upcoming_income"] if id(i) not in c.salary_ids]
    c.inflows = [dict(n) for n in resp.get("internal_inflows", [])]
    return c


def _evaluate(c, bills: list[dict], pay_total: float) -> dict:
    """The current period's pooled low point and per-account shortfalls, the closing balance, and the
    next period's pooled low point, for `bills` and a pay of `pay_total` on the expected payday."""
    from app.routers import analytics
    from app.services import pay_period as pp
    from app.services.account_available import account_bases
    from app.services.account_walk import POOLED_POLICY, pooled_walk

    h = c.h
    w_bills = [b for b in bills if pp.in_current_window(int(b["days_away"]), h)]
    w_income = [i for i in c.other_income if pp.in_current_window(int(i["days_away"]), h)]
    w_inflows = [n for n in c.inflows if pp.in_current_window(int(n["days_away"]), h)]
    assessable = [b for b in w_bills if analytics.is_assessable_bill(b)]
    run_seed: dict[str, float] = {}
    for b in assessable:
        acct = b.get("account_id") or "__unknown__"
        if acct not in run_seed:
            run_seed[acct] = c.balances.get(str(acct), float(b.get("account_balance") or 0))
    payday_bills = [b for b in bills if pp.is_payday_day(int(b["days_away"]), h)]
    wi = dataclasses.replace(
        c.base,
        window_bills=w_bills, window_income=w_income, window_inflows=w_inflows,
        window_income_before_exclusions=list(w_income),
        payday_day_bills=payday_bills,
        payday_day_income=list(c.salary_rows),
        payday_day_inflows=[n for n in c.inflows if pp.is_payday_day(int(n["days_away"]), h)],
        assessable_bills=assessable, running_seed=run_seed,
    )
    pooled = pooled_walk(wi, c.seed, POOLED_POLICY)
    bases = account_bases(wi, c.counted)
    short = sorted(
        ({"account": c.names.get(sid, "Account"), "shortfall": round(-v, 2)} for sid, v in bases.items() if v < 0),
        key=lambda r: r["account"],
    )

    # The next period: bills from payday (G360: payday-day items belong to it) to the next payday or
    # the edge of the 35-day horizon, opening at the closing balance plus the pay.
    next_known = c.end_days > h
    n_bills = [b for b in bills if h <= int(b["days_away"]) < c.end_days]
    n_income = [i for i in c.other_income if h <= int(i["days_away"]) < c.end_days]
    opening_next = float(pooled.walk.closing) + float(pay_total)
    nwi = dataclasses.replace(
        c.base,
        window_bills=n_bills, window_income=n_income, window_inflows=[],
        window_income_before_exclusions=list(n_income),
        payday_day_bills=[], payday_day_income=[], payday_day_inflows=[],
        assessable_bills=[], running_seed={},
    )
    npooled = pooled_walk(nwi, opening_next, POOLED_POLICY)
    return {
        "bills": w_bills, "low": float(pooled.min_running), "closing": float(pooled.walk.closing),
        "short": short, "payday_bills": payday_bills,
        "on_payday_balance": round(opening_next, 2),
        "next_low": round(float(npooled.min_running), 2) if next_known else None,
        "next_known": next_known,
    }


def _crossing_row(b: dict, today: date) -> dict:
    d = date.fromisoformat(str(b["expected_date"])[:10]) if b.get("expected_date") else today + timedelta(days=int(b["days_away"]))
    return {"name": b.get("display_name") or b.get("name") or "Payment", "expected_date": d.isoformat(),
            "weekday": d.strftime("%A"), "days_away": int(b["days_away"])}


def _compare(c, before: dict, after: dict) -> dict:
    from app.services.penny_tools import _money

    def m(v):
        return _money(round(v, 2), 2)

    out = {
        "lowest_expected_balance": {
            "left_to_spend_basis": "before set-asides and buffers, the figure Left to spend is built from",
            "current_prediction": m(before["low"]), "if_so": m(after["low"]),
            "change": m(after["low"] - before["low"]),
        },
        "balance_expected_on_payday": {
            "current_prediction": m(before["on_payday_balance"]), "if_so": m(after["on_payday_balance"]),
            "change": m(after["on_payday_balance"] - before["on_payday_balance"]),
        },
        "next_period_lowest_expected_balance": (
            {"current_prediction": m(before["next_low"]), "if_so": m(after["next_low"]),
             "change": m(after["next_low"] - before["next_low"])}
            if before["next_known"] and after["next_known"] else None
        ),
        "accounts_short": {"current_prediction": before["short"], "if_so": after["short"]},
        "bills_on_payday": [_crossing_row(b, c.today) for b in sorted(after["payday_bills"], key=lambda b: str(b.get("name")))[:_LIST_CAP]],
        "payday": {"date": c.pay.isoformat(), "weekday": c.pay.strftime("%A"), "days_away": c.h},
    }
    for sect in ("current_prediction", "if_so"):
        out["accounts_short"][sect] = [
            {"account": r["account"], "shortfall": m(r["shortfall"])} for r in out["accounts_short"][sect]
        ]
    return out


def _tail(c, before: dict, after: dict) -> list[str]:
    """The shared summary sentences: low point, payday balance, next period, shortfalls."""
    from app.services.penny_tools import _money

    f = lambda v: _money(round(v, 2), 2)["formatted"]  # noqa: E731
    parts = [
        f"The lowest expected balance before payday ({_short_label(c.pay)}) would be {f(after['low'])}, against "
        f"{f(before['low'])} now."
    ]
    if before["next_known"] and after["next_known"] and (
        round(after["on_payday_balance"], 2) != round(before["on_payday_balance"], 2)
        or round(after["next_low"], 2) != round(before["next_low"], 2)
    ):
        parts.append(
            f"The balance expected just after payday would be {f(after['on_payday_balance'])} (now "
            f"{f(before['on_payday_balance'])}), and the lowest expected point of the following period "
            f"{f(after['next_low'])} (now {f(before['next_low'])})."
        )
    if after["short"]:
        parts.append("Expected to run short: " + ", ".join(
            f"{r['account']} by {f(r['shortfall'])}" for r in after["short"]) + ".")
    elif before["short"]:
        parts.append("No account is expected to run short in that case.")
    if after["next_known"] and after["next_low"] is not None and after["next_low"] < 0 <= (before["next_low"] or 0):
        parts.append("The following period is expected to dip below zero at some point.")
    parts.append("These are expected figures, not promises, and nothing in the app has changed.")
    return parts


async def _run(uid: str, build):
    """Load the context read-only, call `build(ctx)` for the result, and map failures to tool errors."""
    from app.services.penny_tools import _tool_error

    try:
        c = await _load(uid)
        if c is None:
            return {"insufficient_data": True, "reason": "no account data connected yet"}
        return build(c)
    except ValueError as refusal:
        authored = str(refusal)  # every ValueError here is raised by this module with a designed message
        return _tool_error(authored)
    except Exception:
        logger.exception("penny_tools: what-if scenario failed for %s", uid)
        return _tool_error("what-if lookup failed")


def _finish(c, before: dict, after: dict, summary_parts: list[str], head: dict) -> dict:
    res = dict(head)
    res.update(_compare(c, before, after))
    res["summary"] = " ".join(summary_parts + _tail(c, before, after))
    res["hypothetical"] = True
    res["changes_nothing"] = True
    return res


# ── 1. a different pay amount ────────────────────────────────────────────────

async def exec_what_if_pay_amount(uid: str, amount=None, change=None) -> dict:
    def build(c):
        if (amount is None) == (change is None):
            raise ValueError("pass either amount (the whole pay) or change (up or down), not both")
        if c.pay_total <= 0:
            raise ValueError("I have no expected pay to vary for this period")
        new_total = _num(amount, "amount") if amount is not None else c.pay_total + _num(change, "change")
        if not 0 <= new_total <= _MAX_PAY or abs(new_total - c.pay_total) > _MAX_PAY:
            raise ValueError("that pay amount is outside what I can look at")
        new_total = round(new_total, 2)
        before = _evaluate(c, c.bills, c.pay_total)
        after = _evaluate(c, c.bills, new_total)
        f = _fmt
        diff = round(new_total - c.pay_total, 2)
        parts = [
            f"If your pay is {f(new_total)} on {_short_label(c.pay)} instead of about {f(c.pay_total)} "
            f"({f(abs(diff)) + ' less' if diff < 0 else f(diff) + ' more' if diff > 0 else 'unchanged'}), "
            "the lowest balance before payday would not change, because the pay lands on payday."
        ]
        head = {
            "if_pay_is": _money_dict(new_total),
            "current_expected_pay": _money_dict(c.pay_total),
            "difference": _money_dict(diff),
        }
        return _finish(c, before, after, parts, head)

    return await _run(uid, build)


def _fmt(v: float) -> str:
    from app.services.penny_tools import _money

    return _money(round(v, 2), 2)["formatted"]


def _money_dict(v: float) -> dict:
    from app.services.penny_tools import _money

    return _money(round(v, 2), 2)


# ── 2. a moved or re-priced bill, one occurrence ─────────────────────────────

def _bill_name(b: dict) -> str:
    return str(b.get("display_name") or b.get("name") or "Payment")


async def exec_what_if_bill_change(uid: str, bill=None, new_date=None, new_amount=None, occurrence_date=None) -> dict:
    def build(c):
        query = str(bill or "").strip().lower()
        if not query:
            raise ValueError("bill must name one of the expected bills")
        if new_date in (None, "") and new_amount is None:
            raise ValueError("give a new_date, a new_amount, or both")
        nd = _iso(new_date, "new_date") if new_date not in (None, "") else None
        na = None
        if new_amount is not None:
            na = round(_num(new_amount, "new_amount"), 2)
            if not 0 < na <= _MAX_PAY:
                raise ValueError("new_amount must be more than zero and a plausible bill")
        if nd is not None:
            if nd < c.today:
                raise ValueError(f"{_label(nd)} is before today ({_label(c.today)}); a what-if date has to be today or later")
            if nd >= c.end:
                raise ValueError(
                    f"{_label(nd)} is outside the current and next pay period; I can only look at a date up to {_label(c.end - timedelta(days=1))}"
                )
        exact = [b for b in c.bills if _bill_name(b).lower() == query]
        matches = exact or [b for b in c.bills if query in _bill_name(b).lower()]
        if not matches:
            raise ValueError(f"I can't see an expected bill called '{bill}' in this period or the next")
        if not exact and len({_bill_name(b).lower() for b in matches}) > 1:
            raise ValueError("more than one expected bill matches: " + ", ".join(sorted({_bill_name(b) for b in matches})[:8]))
        matches.sort(key=lambda b: int(b["days_away"]))
        if occurrence_date not in (None, ""):
            od = _iso(occurrence_date, "occurrence_date")
            matches = [b for b in matches if str(b.get("expected_date") or "")[:10] == od.isoformat()]
            if not matches:
                raise ValueError(f"no expected '{bill}' on {_label(od)}")
        target = matches[0]
        moved = dict(target)
        moved["what_if"] = True
        if nd is not None:
            moved["days_away"] = (nd - c.today).days
            moved["expected_date"] = nd.isoformat()
        if na is not None:
            moved["amount"] = na
        scen = [moved if b is target else b for b in c.bills]
        before = _evaluate(c, c.bills, c.pay_total)
        after = _evaluate(c, scen, c.pay_total)

        name = _bill_name(target)
        old_d = date.fromisoformat(str(target["expected_date"])[:10])
        old_amt = float(target["amount"])
        side = lambda b: "before" if int(b["days_away"]) < c.h else "on or after"  # noqa: E731
        crossing = side(target) != side(moved)
        bits = []
        if nd is not None:
            bits.append(f"is paid on {_short_label(nd)} instead of {_short_label(old_d)}")
        if na is not None:
            bits.append(f"is {_fmt(na)} instead of about {_fmt(old_amt)}")
        parts = [f"If your {name} " + " and ".join(bits) + "."]
        if crossing:
            parts.append(
                f"That would put it {side(moved)} payday ({_short_label(c.pay)}) instead of {side(target)} it."
            )
        head = {
            "bill": name,
            "current": {**_crossing_row(target, c.today), "amount": _money_dict(old_amt), "side_of_payday": side(target)},
            "if_so_bill": {**_crossing_row(moved, c.today), "amount": _money_dict(float(moved["amount"])), "side_of_payday": side(moved)},
            "crosses_payday": crossing,
            "bills_crossing_payday": [_crossing_row(moved, c.today)] if crossing else [],
        }
        return _finish(c, before, after, parts, head)

    return await _run(uid, build)


# ── 3. a purchase split into instalments ─────────────────────────────────────

async def exec_what_if_instalments(uid: str, dates=None, total=None, amount_each=None, label=None, account=None) -> dict:
    def build(c):
        if not isinstance(dates, (list, tuple)) or not 2 <= len(dates) <= _MAX_INSTALMENTS:
            raise ValueError(f"dates must list between 2 and {_MAX_INSTALMENTS} instalment dates (ISO, YYYY-MM-DD); ask the user for them")
        if (total is None) == (amount_each is None):
            raise ValueError("give either total (the overall price) or amount_each, not both; ask the user if unknown")
        days = sorted(_iso(d, "each date") for d in dates)
        n = len(days)
        if days[0] < c.today:
            raise ValueError(f"{_label(days[0])} is before today ({_label(c.today)}); instalment dates have to be today or later")
        if total is not None:
            t = round(_num(total, "total"), 2)
            if not 0 < t <= _MAX_PAY:
                raise ValueError("total must be more than zero and a plausible price")
            cents = int(round(t * 100))
            each = [(cents // n + (1 if k < cents % n else 0)) / 100 for k in range(n)]
        else:
            e = round(_num(amount_each, "amount_each"), 2)
            if not 0 < e <= _MAX_PAY:
                raise ValueError("amount_each must be more than zero and a plausible instalment")
            each = [e] * n
        acct_id = acct_name = None
        if account not in (None, ""):
            q = str(account).strip().lower()
            cand = {sid: nm for sid, nm in c.names.items() if sid in c.counted}
            hit = [sid for sid, nm in cand.items() if nm.lower() == q] or [sid for sid, nm in cand.items() if q in nm.lower()]
            if len(hit) != 1:
                raise ValueError(f"I could not match '{account}' to exactly one of your accounts")
            acct_id, acct_name = hit[0], cand[hit[0]]
        what = (str(label).strip()[:40] if label else "") or "Instalment"

        synth, outside = [], []
        for k, (d, amt) in enumerate(zip(days, each), start=1):
            if d >= c.end:
                outside.append({"date": d.isoformat(), "weekday": d.strftime("%A"), "amount": _money_dict(amt)})
                continue
            nm = f"{what} instalment {k} of {n}"
            synth.append({
                "name": nm, "display_name": nm, "amount": amt, "days_away": (d - c.today).days,
                "expected_date": d.isoformat(), "account_id": acct_id, "account_name": acct_name,
                "account_balance": c.balances.get(acct_id) if acct_id else None,
                "kind": "bill", "is_credit_card": False, "what_if": True,
            })
        before = _evaluate(c, c.bills, c.pay_total)
        after = _evaluate(c, c.bills + synth, c.pay_total)

        total_all = round(sum(each), 2)
        pre = [s for s in synth if int(s["days_away"]) < c.h]
        post = [s for s in synth if int(s["days_away"]) >= c.h]
        parts = [
            f"If {what.lower() if what != 'Instalment' else 'the purchase'} of {_fmt(total_all)} is paid in {n} instalments "
            f"({', '.join(_short_label(d) + ' ' + _fmt(a) for d, a in zip(days, each))}),"
            f" {len(pre)} fall before payday ({_short_label(c.pay)}) and {len(post)} on or after it."
        ]
        if outside:
            parts.append(f"{len(outside)} fall after the period I can see, so they are not counted here.")
        if not acct_id:
            parts.append("Without a named account they count against your pooled balance only.")
        head = {
            "instalments": [{**_crossing_row(s, c.today), "amount": _money_dict(float(s["amount"])),
                             "side_of_payday": "before" if int(s["days_away"]) < c.h else "on or after"} for s in synth],
            "instalments_not_covered": outside,
            "total": _money_dict(total_all),
            "account": acct_name,
            "bills_crossing_payday": [_crossing_row(s, c.today) for s in post],
            "assumptions": "No fees or interest are assumed beyond the amounts given.",
        }
        return _finish(c, before, after, parts, head)

    return await _run(uid, build)
