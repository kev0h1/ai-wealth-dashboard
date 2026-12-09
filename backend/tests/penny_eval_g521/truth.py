"""G521: expected answers, computed by the real engine on the seeded synthetic user.

`resolve(uid, key, execute, today)` calls the engine's own tools (`execute` is penny_tools.execute_tool, or a
stub in the offline tests) with the CANONICAL parameters for the question, and returns plain facts. Nothing
here is typed by hand: every figure and date a check looks for comes out of an engine call.
"""
import re
from datetime import date, timedelta


def _bills(res):
    return [(b["name"], b["expected_date"], float(b["amount"]["raw"])) for b in (res or {}).get("upcoming_bills") or []]


def _raw(m):
    return float((m or {}).get("raw", 0.0))


async def resolve(uid: str, key: str, execute, today: date) -> dict:
    d22 = today.replace(day=22).isoformat()
    async def call(name, args=None):
        return await execute(uid, name, args or {})

    if key == "sts":
        r = await call("get_safe_to_spend")
        inc = await call("get_upcoming_bills", {"relative_to": "payday", "payday_side": "on_or_after"})
        return {"left": _raw(r["safe_to_spend"]), "payday": r["next_payday"], "pay": _raw(r.get("payday_income")),
                "card_debt": _raw(r.get("card_debt")), "income_before_payday": _raw(r.get("income_before_payday")),
                "days": r["days_until_payday"], "d22": d22,
                "income_amounts": [_raw(i["amount"]) for i in (inc.get("upcoming_income") or [])]}
    sts = await resolve(uid, "sts", execute, today) if key not in ("sts",) else None
    payday = sts["payday"]
    if key == "card22":
        r = await call("get_upcoming_bills", {"on_or_after": d22, "card_payments_only": True})
        return {"bills": _bills(r), "d22": d22, "payday": payday}
    if key == "win22":
        r = await call("get_upcoming_bills", {"on_or_after": d22, "before": payday})
        pre = await call("get_upcoming_bills", {"before": d22})
        return {"bills": _bills(r), "before_bills": _bills(pre), "d22": d22, "payday": payday,
                "d21": (date.fromisoformat(d22) - timedelta(days=1)).isoformat()}
    if key == "afterpay":
        r = await call("get_upcoming_bills", {"relative_to": "payday", "payday_side": "on_or_after"})
        pre = await call("get_upcoming_bills", {"relative_to": "payday", "payday_side": "before"})
        return {"bills": _bills(r), "before_bills": _bills(pre), "payday": payday, "truncated": r.get("truncated"),
                "total": r.get("bills_total")}
    if key == "cards_before_pay":
        r = await call("get_upcoming_bills", {"relative_to": "payday", "payday_side": "before", "card_payments_only": True})
        return {"bills": _bills(r), "payday": payday}
    if key == "next7":
        end = (today + timedelta(days=7)).isoformat()
        r = await call("get_upcoming_bills", {"on_or_after": today.isoformat(), "before": end})
        return {"bills": _bills(r), "start": today.isoformat(), "end": end}
    if key in ("whatif22", "whatif30", "whatif18"):
        day = {"whatif22": d22, "whatif30": today.replace(day=30).isoformat(), "whatif18": today.replace(day=18).isoformat()}[key]
        r = await call("what_if_payday", {"date": day})
        low = r.get("lowest_expected_balance") or {}
        short = re.search(r"short: (.+?) by [^\d]*([\d,]+\.\d{2})", r.get("summary") or "")
        return {"date": day, "payday": payday, "low_then": _raw(low.get("if_pay_lands_then")), "low_now": _raw(low.get("current_prediction")),
                "short_name": short.group(1) if short else None, "short_amount": float(short.group(2).replace(",", "")) if short else None,
                "expected_pay": _raw(r.get("expected_pay")), "summary": r.get("summary")}
    if key.startswith("afford"):
        amount = float(key[len("afford"):])
        r = await call("check_affordability", {"amount": amount})
        return {"amount": amount, "word": r["verdict_word"], "free_after": _raw(r["free_after_spend"]), "left": _raw(r["safe_to_spend"])}
    if key == "goals":
        r = await call("get_goals")
        g = r["goals"][0]
        return {"name": g["name"], "amount": _raw(g["amount"]), "progress": _raw(g["progress"]), "status": g.get("feasibility")}
    if key == "accounts":
        r = await call("get_accounts")
        by = {a["name"]: _raw(a["balance"]) for a in r["accounts"]}
        return {"balances": by}
    if key == "debt":
        r = await call("get_debt_position")
        return {"total": _raw(r["total_debt"]), "card": r["cards"][0]["name"] if r.get("cards") else None, "payday": payday}
    if key == "eating_out":
        r = await call("get_category_spend", {"category": "Eating Out"})
        return {"spent": _raw(r["this_period"]["spent"]), "count": r["this_period"].get("payments_count")}
    if key == "set_asides":
        r = await call("get_set_asides")
        sa = r["set_asides"][0]
        return {"name": sa["name"], "target": _raw(sa["target"]), "into": sa.get("fill_account")}
    if key == "payday_plan":
        r = await call("get_payday_plan")
        return {"total_move": _raw(r["total"]), "salary": _raw(r["salary"]["amount"]), "stays": _raw(r["salary"]["stays"]),
                "next_pay": r.get("next_pay"), "dest": r["dests"][0]["name"] if r.get("dests") else None}
    if key == "freshfield":
        r = await call("search_transactions", {"q": "Freshfield"})
        ts = r.get("totals") or []
        return {"matched": r.get("matched_count"), "spent": (_raw(ts[0]["spent"]) if isinstance(ts[0]["spent"], dict) else float(ts[0]["spent"])) if ts else None}
    raise KeyError(key)
