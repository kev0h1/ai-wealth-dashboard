"""G520: what_if_payday, the read-only "what if I'm paid on <date>" tool.

Kevin 2026-12-08: "I get paid earlier this month on the 22nd" was ignored,
because no tool accepted a different payday. This tool reruns the period walk
with a hypothetical pay date and says which expected payments fall before and
after it, where the lowest expected balance lands, and whether any account
would be short, next to the same figures for the current prediction.

It is the SAME engine as Left to spend, not a second one: the window lists come
from `window_inputs.build_window_inputs` (G367), the lowest point is
`account_walk.pooled_walk` under `POOLED_POLICY`, and the per-account shortfall
is `account_available.account_bases` (the per-account walk, `walk_sort_key`
order, G481). The hypothetical window is the baseline `WindowInputs` with only
the payday-dependent fields replaced (`dataclasses.replace`); the expected pay
itself moves from its predicted day to the asked day, so it is never a credit
inside the window (payday-day items belong to the next period, G360).

Read-only by construction: it reads the stored cashflow cache, preferences and
accounts, and never calls `_load_cashflow_cache` (which can write the cache on
a miss), never writes a collection and never touches the data version.
It is Penny-only, not offered to the MCP connector (see routers/mcp.py
`_EXCLUDED_TOOLS`): the question only arises from something the user says in
conversation, and the result names accounts and bills.
"""
from __future__ import annotations

import dataclasses
import logging
from datetime import date, timedelta

logger = logging.getLogger(__name__)

# `_build_cashflow_response` looks 35 days ahead; nothing past that is known.
_HORIZON_DAYS = 35
_LIST_CAP = 15

WHAT_IF_PAYDAY_SCHEMA = {
    "type": "function",
    "function": {
        "name": "what_if_payday",
        "description": (
            "Read-only what-if: how the current pay period would look IF the user's pay landed on a different date. "
            "Call it whenever the user states a payday or income date that differs from what the app expects "
            "('I get paid early this month on the 22nd', 'what if my pay comes on the 20th'). Pass the date as "
            "ISO YYYY-MM-DD (work the year and month out from today's date in the context). It reruns the same "
            "calculation Left to spend uses and returns: the expected payments before and on or after that date "
            "(ISO date, weekday, days away), which ones switch side compared with the current payday, the lowest "
            "expected balance and any account that would be short, each beside the current prediction, and the "
            "expected pay figure. Only a date within the current or next pay period is accepted; "
            "anything else is refused with a reason, so say so plainly. It changes nothing and is for this "
            "conversation only, so do not say the app has been updated. Quote the summary and figures verbatim, "
            "keep the 'if' wording, and state facts only: no advice and no 'you should'. If the user wants the "
            "expected pay date itself changed, the result names the existing edit; offer it only as a "
            "proposal they confirm."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "The hypothetical pay date, ISO YYYY-MM-DD, within the current or next pay period.",
                },
            },
            "required": ["date"],
        },
    },
}


def _label(d: date) -> str:
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def _day(d: date, today: date) -> dict:
    return {"date": d.isoformat(), "weekday": d.strftime("%A"), "label": _label(d), "days_away": (d - today).days}


def _short_label(d: date) -> str:
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


async def exec_what_if_payday(uid: str, date_str) -> dict:
    from app.core import timeutil
    from app.routers import analytics
    from app.services import pay_period as pp
    from app.services.account_available import account_bases, counted_current_ids
    from app.services.account_walk import POOLED_POLICY, pooled_seed, pooled_walk
    from app.services.counted_accounts import drop_excluded_items, is_excluded
    from app.services.penny_tools import _money, _tool_error
    from app.services.window_inputs import LoadedAccounts, build_window_inputs

    try:
        asked = date.fromisoformat(str(date_str or "").strip())
    except ValueError:
        return _tool_error("date must be an ISO date, YYYY-MM-DD")

    try:
        prefs = await analytics.preferences_col.find_one({"user_id": uid}) or {}
        cached = await analytics.cashflow_cache_col.find_one({"_id": uid})
        if not cached:
            return {"insufficient_data": True, "reason": "no account data connected yet"}
        resp = await analytics._build_cashflow_response(cached, uid=uid)
        accounts = await analytics._safe_to_spend_accounts(uid)
        seed = pooled_seed(accounts)
        excluded_ids = {
            str(a["_id"]) for a in accounts
            if is_excluded(a) and a.get("_id") is not None
            and "credit" not in f"{a.get('type') or ''} {a.get('subtype') or ''}".lower()
        }
        balances = {str(a["_id"]): float(a.get("balance") or 0.0) for a in accounts if a.get("_id") is not None}
        names = {str(a["_id"]): (a.get("name") or "Account") for a in accounts if a.get("_id") is not None}

        async def _loader(_bills: list[dict]) -> LoadedAccounts:
            return LoadedAccounts(live_balances=dict(balances), excluded_account_ids=set(excluded_ids))

        base = await build_window_inputs(
            uid, resp, prefs, load_balances=_loader, reapply_exclusions="always", load_when_no_bills=True,
        )
        counted = counted_current_ids(accounts)

        today = base.today
        pay_cfg = base.pay_cfg
        current_pay = base.next_pay
        latest = min(pp._next_payday(current_pay, pay_cfg), today + timedelta(days=_HORIZON_DAYS))
        if asked <= today:
            return _tool_error(
                f"{_label(asked)} is not after today ({_label(today)}); a what-if payday has to be a future date"
            )
        if asked > latest:
            return _tool_error(
                f"{_label(asked)} is outside the current and next pay period; "
                f"I can only look at a payday up to {_label(latest)}"
            )

        # The expected pay: the income the engine has on the current payday.
        salary_ids = {id(i) for i in base.payday_day_income}
        salary_rows = list(base.payday_day_income)
        pay_total = round(sum(float(i["amount"]) for i in salary_rows), 2)

        all_bills = [dict(b) for b in resp.get("upcoming_bills", [])]
        all_income = [i for i in resp.get("upcoming_income", [])]
        all_inflows = [dict(n) for n in resp.get("internal_inflows", [])]
        lists = {"upcoming_bills": all_bills, "upcoming_income": all_income}
        drop_excluded_items(lists, excluded_ids)
        all_bills, all_income = lists["upcoming_bills"], lists["upcoming_income"]
        other_income = [i for i in all_income if id(i) not in salary_ids]

        def scenario(pay_day: date) -> dict:
            h = (pay_day - today).days
            w_bills = [b for b in all_bills if pp.in_current_window(b["days_away"], h)]
            w_income = [i for i in other_income if pp.in_current_window(i["days_away"], h)]
            w_inflows = [n for n in all_inflows if pp.in_current_window(n["days_away"], h)]
            assessable = [b for b in w_bills if analytics.is_assessable_bill(b)]
            run_seed: dict[str, float] = {}
            for b in assessable:
                acct = b.get("account_id") or "__unknown__"
                if acct not in run_seed:
                    run_seed[acct] = balances.get(str(acct), float(b.get("account_balance") or 0))
            wi = dataclasses.replace(
                base,
                next_pay=pay_day, days_to_pay=h,
                window_bills=w_bills, window_income=w_income, window_inflows=w_inflows,
                window_income_before_exclusions=list(w_income),
                payday_day_bills=[b for b in all_bills if pp.is_payday_day(b["days_away"], h)],
                payday_day_income=salary_rows,
                payday_day_inflows=[n for n in all_inflows if pp.is_payday_day(n["days_away"], h)],
                assessable_bills=assessable, running_seed=run_seed,
            )
            pooled = pooled_walk(wi, seed, POOLED_POLICY)
            bases = account_bases(wi, counted)
            short = sorted(
                ({"account": names.get(sid, "Account"), "shortfall": _money(-v, 2)} for sid, v in bases.items() if v < 0),
                key=lambda r: r["account"],
            )
            return {"h": h, "bills": w_bills, "low": pooled.min_running, "short": short}

        now = scenario(asked)
        cur = scenario(current_pay)
    except Exception:
        logger.exception("penny_tools: what_if_payday failed for %s", uid)
        return _tool_error("what-if payday lookup failed")

    h = now["h"]

    def row(b: dict) -> dict:
        d = date.fromisoformat(str(b["expected_date"])[:10]) if b.get("expected_date") else today + timedelta(days=int(b["days_away"]))
        return {
            "name": b.get("display_name") or b.get("name") or "Payment",
            "amount": _money(b.get("amount"), 2),
            "expected_date": d.isoformat(), "weekday": d.strftime("%A"), "days_away": b["days_away"],
            "account_name": b.get("account_name"),
        }

    def keyf(b: dict):
        return (int(b["days_away"]), str(b.get("name") or ""))

    before = sorted(now["bills"], key=keyf)
    after = sorted((b for b in all_bills if int(b["days_away"]) >= h), key=keyf)
    cur_before_ids = {id(b) for b in cur["bills"]}
    now_before_ids = {id(b) for b in now["bills"]}
    # Bills are the same objects in both scenarios, so side changes are by identity.
    to_this = sorted((b for b in before if id(b) not in cur_before_ids), key=keyf)
    to_next = sorted((b for b in all_bills if id(b) in cur_before_ids and id(b) not in now_before_ids), key=keyf)

    pay_label = _short_label(asked)
    cur_label = _short_label(current_pay)
    low_now, low_cur = round(now["low"], 2), round(cur["low"], 2)

    parts = []
    if pay_total > 0:
        parts.append(
            f"If your pay of about {_money(pay_total, 2)['formatted']} lands on {pay_label} instead of "
            f"{cur_label}, {len(before)} expected payments fall before it and {len(after)} on or after it."
        )
    else:
        parts.append(
            f"If your pay lands on {pay_label} instead of {cur_label}, {len(before)} expected payments fall "
            f"before it and {len(after)} on or after it."
        )
    if to_next:
        parts.append(f"{len(to_next)} would move into the next period compared with a {cur_label} payday.")
    if to_this:
        parts.append(f"{len(to_this)} would move into this period compared with a {cur_label} payday.")
    parts.append(
        f"The lowest expected balance before pay would be {_money(low_now, 2)['formatted']}, against "
        f"{_money(low_cur, 2)['formatted']} with a {cur_label} payday."
    )
    if now["short"]:
        parts.append("Expected to run short: " + ", ".join(
            f"{r['account']} by {r['shortfall']['formatted']}" for r in now["short"]) + ".")
    elif cur["short"]:
        parts.append("No account is expected to run short on that date.")
    parts.append("These are expected dates, not promises, and nothing in the app has changed.")

    result = {
        "if_pay_lands_on": _day(asked, today),
        "current_expected_payday": {**_day(current_pay, today), "source": base.payday_source},
        "expected_pay": _money(pay_total, 2) if pay_total > 0 else None,
        "bills_before": [row(b) for b in before[:_LIST_CAP]],
        "bills_before_count": len(before),
        "bills_on_or_after": [row(b) for b in after[:_LIST_CAP]],
        "bills_on_or_after_count": len(after),
        "moved_into_next_period": [row(b) for b in to_next[:_LIST_CAP]],
        "moved_into_this_period": [row(b) for b in to_this[:_LIST_CAP]],
        "lowest_expected_balance": {
            "if_pay_lands_then": _money(low_now, 2),
            "current_prediction": _money(low_cur, 2),
            "change": _money(round(low_now - low_cur, 2), 2),
        },
        "accounts_short": {"if_pay_lands_then": now["short"], "current_prediction": cur["short"]},
        "summary": " ".join(parts),
        "hypothetical": True,
        "changes_nothing": True,
    }
    if salary_rows:
        s = salary_rows[0]
        result["edit_expected_pay_date"] = {
            "tool": "propose_edit_occurrence",
            "key_or_name": s.get("name"), "date": s.get("expected_date"),
            "new_date": asked.isoformat(), "scope": "one",
            "note": "Only if the user asks for the expected pay date to change; it is a proposal they confirm.",
        }
    return result
