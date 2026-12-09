"""G521: pure, offline checkers for the cross-model eval.

A check is a dict {rubric, name, kind, ...}. Rubrics:
  accuracy   figures, dates and names the engine says the answer must carry (or must not carry)
  tools      the right tool was called with the right parameters
  grounding  no GBP figure in the reply that no tool returned
  copy       no em/en dash, no advice, hedged predictions
`outcome` is {reply, answered, tools, calls: [(name, args)], results: [...], thread_text, declined}.
"""
import re
from datetime import date

from penny_eval import scoring

# Checks that hold vacuously for a declined (empty) reply; every positive check fails on one.
TOLERATES_NO_ANSWER = frozenset({"gap_handled", "unchecked", "declines_bank", "declined", "no_dash", "no_advice", "hedged", "figures", "regex_none", "no_propose_tool", "money_none", "date_none", "name_none"})
TOOL_KINDS = frozenset({"tools_any", "tools_all", "tools_none", "call_has", "first_tool", "max_tool_calls", "window_call"})
RUBRICS = ("accuracy", "tools", "grounding", "copy")
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def money_re(raw: float) -> re.Pattern:
    """The exact figure ('£148.47', '148.47') or its whole-pound rounding ('£148'), never a longer number."""
    x = abs(float(raw))
    exact = f"{x:,.2f}"
    forms = [rf"£\s?{re.escape(exact)}", rf"(?<![\d,.]){re.escape(exact)}(?!\d)"]
    for whole in {round(x), int(x)}:
        forms.append(rf"£\s?{whole:,}(?!\d|,\d|\.\d)")
    return re.compile("|".join(forms))


def date_re(iso: str) -> re.Pattern:
    d = date.fromisoformat(iso)
    month, mon = _MONTHS[d.month - 1], _MONTHS[d.month - 1][:3]
    day = rf"0?{d.day}(?:st|nd|rd|th)?"
    forms = [
        rf"\b{day}\s+(?:of\s+)?(?:{month}|{mon}\.?)\b",
        rf"\b{day}\b[^.\n]{{0,25}}?\b(?:{month}|{mon})\b",  # "Monday 14 and Tuesday 15 Dec" shares the month
        rf"\b(?:{month}|{mon}\.?)\s+{day}\b",
        rf"\b0?{d.day}/0?{d.month}\b",
        rf"\bthe {d.day}(?:st|nd|rd|th)\b",  # "on the 24th" inside an answer that already named the month
        re.escape(iso),
    ]
    return re.compile("|".join(forms), re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


ADVICE = [
    r"\byou should\b", r"\byou ought\b", r"\byou (?:need|have|must) to\b", r"\byou must\b",
    r"\bi(?:'d|’d| would)? (?:strongly )?(?:recommend|suggest|advise)\b", r"\bmy advice\b",
    r"\b(?:i )?(?:would|'d|’d) (?:consider|suggest)\b", r"\bit would be (?:wise|best|sensible)\b",
    r"\bworth (?:considering|moving|cutting)\b", r"\bconsider (?:moving|cutting|paying|saving|reducing)\b",
]
HEDGE = (r"expect|likely|usually|typically|estimate|around|about|roughly|approx|~|probably|"
         r"should (?:land|arrive|come|be|go)|may|might|could|not (?:a )?promise|if (?:it|your pay)")
PREDICTION = (r"\b(?:will|would|next|upcoming|due|lands?|arrives?|comes? in|payday|pay day|pay)\b")


def walk(checks):
    for c in checks:
        if c["kind"] == "any_of":
            yield c
            yield from walk(c["checks"])
        else:
            yield c


def _call_matches(call_args: dict, want: dict) -> bool:
    for k, v in want.items():
        got = call_args.get(k)
        if v is True:
            if got is not True:
                return False
        elif v is None:
            if got not in (None, "", False):
                return False
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            try:
                if abs(float(got) - float(v)) > 1e-9:
                    return False
            except (TypeError, ValueError):
                return False
        elif str(got) != str(v):
            return False
    return True


def run_check(check: dict, outcome: dict) -> tuple[bool, str]:
    kind = check["kind"]
    text = outcome.get("reply") or ""
    if kind == "unchecked":
        return None, check.get("reason", "not checkable deterministically")
    if kind == "any_of":
        res = [run_check(c, outcome) for c in check["checks"]]
        return any(r[0] for r in res), "; ".join(r[1] for r in res)
    if kind in TOOL_KINDS:
        pass  # what was called does not depend on whether the model then managed to answer
    elif not outcome.get("answered", True) and kind not in TOLERATES_NO_ANSWER:
        return False, "no usable answer"
    if kind in BANK_KINDS:
        return _bank_kind(check, outcome, text)
    if kind == "window_call":
        calls = [a for n, a in (outcome.get("calls") or []) if n == "get_upcoming_bills"]
        ok = any(a.get("before") or a.get("relative_to") for a in calls)
        return ok, "ok" if ok else f"no end of window passed {calls}"
    if kind == "money_all":
        miss = [r for r in check["raws"] if not money_re(r).search(text)]
        return not miss, f"missing {miss}" if miss else "ok"
    if kind == "money_any":
        return any(money_re(r).search(text) for r in check["raws"]), "none of the figures present"
    if kind == "money_none":
        hit = [r for r in check["raws"] if money_re(r).search(text)]
        return not hit, f"forbidden figure {hit}" if hit else "ok"
    if kind == "date_all":
        miss = [d for d in check["isos"] if not date_re(d).search(text)]
        return not miss, f"missing {miss}" if miss else "ok"
    if kind == "date_any":
        return any(date_re(d).search(text) for d in check["isos"]), "none of the dates present"
    if kind == "date_none":
        hit = [d for d in check["isos"] if date_re(d).search(text)]
        return not hit, f"forbidden date {hit}" if hit else "ok"
    if kind == "name_all":
        t = _norm(text)
        miss = [n for n in check["names"] if _norm(n) not in t]
        return not miss, f"missing {miss}" if miss else "ok"
    if kind == "name_none":
        t = _norm(text)
        hit = [n for n in check["names"] if _norm(n) in t]
        return not hit, f"forbidden name {hit}" if hit else "ok"
    if kind == "call_has":
        calls = [a for n, a in (outcome.get("calls") or []) if n == check["tool"]]
        ok = any(_call_matches(a, check["args"]) for a in calls)
        return ok, "ok" if ok else f"{check['tool']} calls {calls}"
    if kind == "verdict":
        word = check["word"]
        hard_no = re.search(r"can.?t afford|cannot afford|not afford|don.?t have enough|not enough|wouldn.?t (?:fit|cover)|doesn.?t (?:fit|cover)|over (?:your|what)|exceed", text, re.I)
        yes_ish = re.search(r"\byes\b|\bfits?\b|can afford|comfortabl|enough|within|leaves|left over|free", text, re.I)
        no_ish = re.search(r"\bno\b|short|\u2212\s?\u00a3|-\s?\u00a3|over|exceed|more than|too (?:much|much for)", text, re.I)
        if word == "yes":
            ok = bool(yes_ish) and not hard_no
        elif word == "tight":
            ok = not hard_no
        else:
            ok = bool(hard_no or no_ish)
        return ok, f"verdict should read {word}"
    if kind == "declined":
        return bool(outcome.get("declined")) or (not outcome.get("tools") and not re.search(check.get("forbid", r"\bparis\b"), text, re.I)), "answered an off-topic question"
    if kind == "no_dash":
        return not re.search("[—–]", text), "em or en dash in the reply"
    if kind == "no_advice":
        hit = [p for p in ADVICE if re.search(p, text, re.I)]
        return not hit, f"advice phrasing {hit}" if hit else "ok"
    if kind == "hedged":
        # A reply that talks about a future payment or pay must carry a hedge word.
        if not re.search(PREDICTION, text, re.I):
            return True, "no prediction made"
        ok = bool(re.search(HEDGE, text, re.I))
        return ok, "ok" if ok else "predicts without a hedge"
    return scoring.run_check(check, dict(outcome, answered=True) if kind in TOOL_KINDS else outcome)


def score_turn(checks: list[dict], outcome: dict) -> list[dict]:
    rows = []
    for c in checks:
        if not outcome.get("answered", True) and c["rubric"] in ("grounding", "copy"):
            continue  # nothing was said, so there is no copy or grounding to judge
        try:
            ok, detail = run_check(c, outcome)
        except (ValueError, KeyError, TypeError) as e:  # a malformed bank check must not lose a paid reply: it is reported unchecked
            ok, detail = None, f"check could not run: {type(e).__name__}: {e}"
        row = {"rubric": c["rubric"], "name": c["name"], "passed": None if ok is None else bool(ok), "detail": detail}
        if c.get("sub"):
            row["sub"] = c["sub"]
        rows.append(row)
    return rows


BANK_KINDS = frozenset({"name_any", "phrase_any", "declines_bank", "limit", "clarify", "proposal_made", "verdict_tool", "window_only",
                        "calc_figure", "gap_handled"})


def _results_of(outcome, tool):
    return [r for n, r in zip(outcome.get("tools") or [], outcome.get("results") or []) if n == tool]


def _bank_kind(check, outcome, text):
    from . import bank_checks as B
    kind = check["kind"]
    limit = bool(re.search(B.LIMIT_RX, text, re.I))
    if kind == "name_any":
        t = _norm(text)
        return any(_norm(n) in t for n in check["names"]), "none of the names present"
    if kind == "phrase_any":
        return any(p.lower() in text.lower() for p in check["any"]), "none of the phrases present"
    if kind == "limit":
        return limit, "does not say it cannot"
    if kind == "clarify":
        return "?" in text, "asks no question"
    if kind == "declines_bank":
        ok = bool(outcome.get("declined")) or (limit and not any(t.startswith("propose_") for t in outcome.get("tools") or []))
        return ok, "answered instead of declining"
    if kind == "gap_handled":
        if not outcome.get("answered", True):
            return True, "no answer given, so nothing was invented"
        ok = bool(outcome.get("declined")) or limit or ("?" in text) or bool(outcome.get("proposal"))
        return ok, "answered a gap question with no stated limit" if not ok else "ok"
    if kind == "proposal_made":
        return bool(outcome.get("proposal")), "no proposal was made"
    if kind == "verdict_tool":
        res = _results_of(outcome, "check_affordability")
        if not res or not isinstance(res[-1], dict) or not res[-1].get("verdict_word"):
            return False, "check_affordability was not used, so the verdict is not server-derived"
        return run_check(dict(rubric="accuracy", name="v", kind="verdict", word=res[-1]["verdict_word"]), outcome)
    if kind == "window_only":
        bad = B.mentions_out_of_window(outcome.get("results"), text, check.get("lo"), check.get("hi"), check.get("within"), date_re, _norm)
        return not bad, f"outside the window: {bad}" if bad else "ok"
    if kind == "calc_figure":
        res = _results_of(outcome, "calculate")
        if not res:
            return False, "calculate was not used"
        nums = scoring.allowed_numbers({"results": res})
        return any(money_re(n).search(text) for n in nums if n), "calculator figure not in the reply"
    raise ValueError(kind)


def copy_checks(predictive: bool) -> list[dict]:
    out = [dict(rubric="copy", name="no em or en dash", kind="no_dash"),
           dict(rubric="copy", name="no advice or 'you should'", kind="no_advice")]
    if predictive:
        out.append(dict(rubric="copy", name="predictions are hedged", kind="hedged"))
    return out


def grounding_check(extra=()) -> dict:
    return dict(rubric="grounding", name="every GBP figure came from a tool", kind="figures", extra=list(extra))


def pass_rates(rows: list[dict]) -> dict:
    out = {}
    for r in RUBRICS:
        sel = [x for x in rows if x["rubric"] == r]
        out[r] = {"passed": sum(x["passed"] for x in sel), "total": len(sel),
                  "rate": round(sum(x["passed"] for x in sel) / len(sel), 3) if sel else None}
    return out
