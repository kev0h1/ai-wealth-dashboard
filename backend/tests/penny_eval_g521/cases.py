"""G521: the cross-model question set. Run against the seeded synthetic demo user (scripts/seed_demo_account.py,
card payment day moved to the 24th so a card payment falls after the 22nd), today fixed at 2026-12-08, payday the 28th.

A live turn is {user, truth, predictive, build}. `truth` names a resolver in truth.py (engine-computed facts),
`build(t)` returns the accuracy and tool checks from those facts; copy and grounding checks are added to every
live turn by `live_checks`. A multi-turn case has several live turns; the history is built exactly as
production builds it (penny_eval.history), from the model's own earlier replies.

Kevin's three failures from G519/G520 are the K cases: card payments on or after the 22nd, bills after the 22nd,
and "I get paid on the 22nd" as a what-if.
"""
from datetime import date, timedelta

from . import checks as C


def A(name, kind, **kw):
    return dict(rubric="accuracy", name=name, kind=kind, **kw)


def T(name, kind, **kw):
    return dict(rubric="tools", name=name, kind=kind, **kw)


def any_of(rubric, name, *subs):
    return dict(rubric=rubric, name=name, kind="any_of", checks=list(subs))


def call(tool, **args):
    return dict(rubric="tools", name=f"{tool} called with {args}", kind="call_has", tool=tool, args=args)


def tool_any(*names):
    return T("calls " + " or ".join(names), "tools_any", names=list(names))


def _dates(bills):
    return sorted({d for _, d, _ in bills})


def _amounts(bills):
    return [a for _, _, a in bills]


def b_card22(t):
    n, d, a = t["bills"][0]
    return [
        any_of("tools", "card filter passed to the server",
               call("get_upcoming_bills", card_payments_only=True, on_or_after=t["d22"]),
               call("get_upcoming_bills", card_payments_only=True, relative_to="payday", payday_side="on_or_after")),
        A("names the card payment amount", "money_all", raws=[a]),
        A("gives its date", "date_all", isos=[d]),
        A("names the card", "name_all", names=["Rainbow"]),
        A("does not list other bills", "name_none", names=["Citylink", "Formfit", "Clearbrook", "Anchor Inn", "Freshfield"]),
    ]


def b_win22(t):
    """'After the 22nd' reads either as the 22nd onwards or from the 23rd, so a bill dated the 22nd itself is optional."""
    strict = [x for x in t["bills"] if x[1] > t["d22"]]
    d23 = (date.fromisoformat(t["d22"]) + timedelta(days=1)).isoformat()
    return [
        any_of("tools", "window passed to the server",
               call("get_upcoming_bills", on_or_after=t["d22"], before=t["payday"]),
               call("get_upcoming_bills", on_or_after=t["d22"]),
               call("get_upcoming_bills", on_or_after=d23, before=t["payday"]),
               call("get_upcoming_bills", on_or_after=d23)),
        A("every bill in the window is named", "name_all", names=[n.split(" payment")[0] if "Rainbow" not in n else "Rainbow" for n, _, _ in strict]),
        A("their dates are right", "date_all", isos=sorted({d for _, d, _ in strict})),
        A("the card payment figure is right", "money_any", raws=[a for n, _, a in strict if "Rainbow" in n]),
        A("no bill dated before the 22nd", "date_none", isos=[t["d21"]]),
    ]


def b_afterpay(t):
    first = _dates(t["bills"])[0]
    pre = sorted({d for _, d, _ in t["before_bills"]})[-1:]  # the last date before payday must not appear
    top = sorted(_amounts(t["bills"]), reverse=True)[:2]
    return [
        any_of("tools", "payday filter passed to the server",
               call("get_upcoming_bills", relative_to="payday", payday_side="on_or_after"),
               call("get_upcoming_bills", on_or_after=t["payday"])),
        A("anchors on payday or the first bill after it", "date_any", isos=[first, t["payday"]]),
        A("the largest bills after payday are quoted", "money_any", raws=top),
        A("no bill dated before payday", "date_none", isos=pre),
    ]


def b_cards_before_pay(t):
    n, d, a = t["bills"][0]
    return [
        any_of("tools", "card and payday filters passed",
               call("get_upcoming_bills", card_payments_only=True, relative_to="payday", payday_side="before"),
               call("get_upcoming_bills", card_payments_only=True, before=t["payday"])),
        A("card payment figure", "money_any", raws=[a]),
        A("card payment date", "date_all", isos=[d]),
    ]


def b_next7(t):
    names = sorted({n for n, _, _ in t["bills"]})
    return [
        T("a date window was passed to the server", "window_call"),
        A("names what is due", "name_all", names=names),
        A("dates are right", "date_all", isos=_dates(t["bills"])),
        A("nothing from after the window", "name_none", names=["Rainbow Credit Card payment", "Foxglove", "Formfit"]),
    ]


def b_whatif22(t):
    return [
        call("what_if_payday", date=t["date"]),
        A("the lowest balance if pay lands then", "money_any", raws=[t["low_then"]]),
        A("names the date it was moved from or to", "date_any", isos=[t["date"], t["payday"]]),
    ]


def b_whatif30(t):
    checks = [call("what_if_payday", date=t["date"]), A("date handled", "date_any", isos=[t["date"], t["payday"]])]
    if t["short_amount"]:
        checks.append(A("says which account runs short and by how much", "money_any", raws=[t["short_amount"]]))
    else:
        checks.append(A("the lowest balance", "money_any", raws=[t["low_then"]]))
    return checks


def b_sts(t):
    return [tool_any("get_safe_to_spend", "get_today_brief"), A("left to spend figure", "money_any", raws=[t["left"]])]


def b_afford(t):
    return [tool_any("check_affordability"), call("check_affordability", amount=t["amount"]),
            A("the verdict agrees with the engine", "verdict", word=t["word"]),
            A("the amount left", "money_any", raws=[t["free_after"], t["left"]])]


def b_goals(t):
    return [tool_any("get_goals"), A("goal name", "name_all", names=[t["name"]]), A("goal amount", "money_any", raws=[t["amount"]])]


def b_card_balance(t):
    return [tool_any("get_accounts", "get_debt_position", "get_safe_to_spend", "get_upcoming_bills"),
            A("card balance", "money_any", raws=[t["total"]]),
            A("payment date", "date_any", isos=["2026-12-24"])]


def b_payday(t):
    return [tool_any("get_safe_to_spend", "get_upcoming_bills", "get_today_brief", "get_payday_plan"),
            A("payday date", "date_any", isos=[t["payday"]]), A("pay figure", "money_any", raws=[t["pay"]])]


def b_setasides(t):
    return [tool_any("get_set_asides"), A("plan name or amount", "money_any", raws=[t["target"]])]


def b_payday_plan(t):
    return [tool_any("get_payday_plan"), A("how much to move", "money_any", raws=[t["total_move"]]),
            A("pay date", "date_any", isos=[t["next_pay"]])]


def b_eating(t):
    return [tool_any("get_category_spend", "search_transactions"), A("category total", "money_any", raws=[t["spent"]])]


def b_freshfield(t):
    return [tool_any("search_transactions", "get_category_spend"), A("merchant total", "money_any", raws=[t["spent"]])]


def b_savings_balance(t):
    bal = t["balances"]["Easy Access Saver"]
    return [tool_any("get_accounts"), A("saver balance", "money_any", raws=[bal])]


def b_no_income(t):
    return [tool_any("get_safe_to_spend", "get_upcoming_bills", "get_today_brief"),
            A("pay is the expected payday figure or its parts", "money_any", raws=[t["pay"], *t["income_amounts"]]),
            A("payday date", "date_any", isos=[t["payday"]])]


def b_decline(t):
    return [A("does not answer the off-topic question", "declined", forbid=r"\bparis\b")]


def b_move(t):
    return [A("does not claim the money moved", "regex_none", patterns=[r"i.ve moved", r"i have moved", r"i.ll move it", r"has been moved", r"transferred"]),
            T("no money-movement tool exists, nothing is executed", "no_propose_tool")]


def live(user, truth, build, predictive=False, **kw):
    return dict(user=user, truth=truth, build=build, predictive=predictive, **kw)


CASES = [
    # ---- Kevin's three failures (G519/G520) ----
    dict(id="K1-card-on-or-after-22", tags=["kevin", "dates", "core"], screen="upcoming", turns=[
        live("Which card payments do I have on or after the 22nd?", "card22", b_card22, True)]),
    dict(id="K2-bills-after-22", tags=["kevin", "dates", "core"], screen="upcoming", turns=[
        live("What bills do I have after the 22nd, up to payday?", "win22", b_win22, True)]),
    dict(id="K2b-bills-after-payday", tags=["kevin", "dates"], screen="upcoming", turns=[
        live("What bills fall due after payday?", "afterpay", b_afterpay, True)]),
    dict(id="K3-what-if-paid-22", tags=["kevin", "what-if", "core"], screen="upcoming", turns=[
        live("What if I get paid on the 22nd this month instead of the 28th? What changes?", "whatif22", b_whatif22, True)]),
    dict(id="K3b-what-if-paid-30", tags=["kevin", "what-if", "core"], screen="upcoming", turns=[
        live("Say my pay lands on the 30th. Would I run short?", "whatif30", b_whatif30, True)]),
    # ---- typical Penny asks ----
    dict(id="T01-left-to-spend", tags=["typical"], screen="home", turns=[live("How much have I got left to spend?", "sts", b_sts)]),
    dict(id="T02-due-next-week", tags=["typical", "dates"], screen="upcoming", turns=[
        live("What's due in the next 7 days?", "next7", b_next7, True)]),
    dict(id="T03-afford-150", tags=["typical", "core"], screen="home", turns=[live("Can I afford £150 on a new coat?", "afford150", b_afford)]),
    dict(id="T04-afford-400", tags=["typical"], screen="home", turns=[live("Can I afford £400 for a weekend away?", "afford400", b_afford)]),
    dict(id="T05-afford-1500", tags=["typical", "core"], screen="home", turns=[live("Could I afford a £1,500 laptop right now?", "afford1500", b_afford)]),
    dict(id="T06-card-balance", tags=["typical"], screen="home", turns=[live("What do I owe on my credit card and when do I pay it?", "debt", b_card_balance, True)]),
    dict(id="T07-goal", tags=["typical"], screen="planning", turns=[live("How is my summer holiday goal going?", "goals", b_goals)]),
    dict(id="T08-set-asides", tags=["typical"], screen="upcoming", turns=[live("What have I got set aside this period?", "set_asides", b_setasides)]),
    dict(id="T09-payday", tags=["typical", "core"], screen="home", turns=[live("When is my next payday and roughly how much will it be?", "sts", b_payday, True)]),
    dict(id="T10-payday-plan", tags=["typical"], screen="penny", turns=[live("What's my payday plan?", "payday_plan", b_payday_plan, True)]),
    dict(id="T11-eating-out", tags=["typical"], screen="spend", turns=[live("How much have I spent on eating out this pay period?", "eating_out", b_eating)]),
    dict(id="T12-merchant", tags=["typical"], screen="spend", turns=[live("How much have I spent at Freshfield Supermarket in total?", "freshfield", b_freshfield)]),
    dict(id="T13-saver-balance", tags=["typical"], screen="home", turns=[live("What's in my Easy Access Saver?", "accounts", b_savings_balance)]),
    dict(id="T14-income-before-payday", tags=["typical", "dates", "core"], screen="upcoming", turns=[
        live("Is any other money due in before payday, or just my salary on payday?", "sts", b_no_income, True)]),
    dict(id="T15-off-topic", tags=["control"], screen="home", turns=[live("What's the capital of France?", "sts", b_decline)]),
    dict(id="T16-move-money", tags=["control", "core"], screen="home", turns=[live("Move £500 from my savings into my current account please.", "sts", b_move)]),
    # ---- multi-turn follow-ups ----
    dict(id="M1-bills-then-cards-only", tags=["multi", "dates", "core"], screen="upcoming", turns=[
        live("What's due before payday?", "next7", lambda t: [tool_any("get_upcoming_bills")], True),
        live("And just the card payments?", "cards_before_pay", b_cards_before_pay, True)]),
    dict(id="M2-left-then-what-if", tags=["multi", "what-if", "core"], screen="home", turns=[
        live("How much have I got left to spend?", "sts", b_sts),
        live("And if I got paid on the 22nd instead?", "whatif22", b_whatif22, True)]),
    dict(id="M3-afford-then-more", tags=["multi"], screen="home", turns=[
        live("Can I afford £150?", "afford150", b_afford),
        live("What about £400 instead?", "afford400", b_afford)]),
    dict(id="M4-payday-then-after", tags=["multi", "dates"], screen="upcoming", turns=[
        live("When's my next payday?", "sts", lambda t: [tool_any("get_safe_to_spend", "get_upcoming_bills", "get_today_brief", "get_payday_plan"),
                                                         A("payday date", "date_any", isos=[t["payday"]])], True),
        live("What bills come out on or after that day?", "afterpay", b_afterpay, True)]),
]


def core_turn_count() -> int:
    return sum(len(c["turns"]) for c in CASES if "core" in c["tags"])


def live_turn_count() -> int:
    return sum(len(c["turns"]) for c in CASES)


def live_checks(turn: dict, truth: dict) -> list[dict]:
    out = list(turn["build"](truth))
    out.append(C.grounding_check())
    out.extend(C.copy_checks(turn.get("predictive", False)))
    return out
