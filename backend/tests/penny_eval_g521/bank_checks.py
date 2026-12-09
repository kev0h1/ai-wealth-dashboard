"""G524: turn a question-bank turn (G522 / G523 JSON) into G521 check dicts. Pure and offline: no model calls, no DB.

`build_checks(q, turn, truths, tool_facts, custom)` returns a list of checks in the same shape `checks.run_check`
runs (`rubric`, `name`, `kind`, ...), plus a `sub` tag used by the report. Anything the bank asks for that cannot be
checked deterministically becomes an `unchecked` check, which is reported as unchecked and never as passed.

Scoring rules, in one place:
  * `*_from_truth`          engine truth resolved by tests/penny_eval_g521/truth.py (accuracy)
  * `*_from_tool`           the read-only tool's own result for the same fixture (accuracy); `calculate` checks
                            need the model's own calculator result and are scored from the outcome
  * `g521_check` (G523)     the nested G521 check, with `{"fact": "a.b.0"}` bound from the wrapper's `truth`
  * `phrase_any`, `declines`, `states_limit`, `asks_clarifying`, `hedged`: regex or flag based, heuristic but deterministic
  * a short list of `structural` rules is implemented; every other rule is `unchecked`, and the prose
    `expected_answer` details (G523) are not scored (the nested checks beside them are)
  * custom G523 fixtures (the case needs data the standard demo does not have): accuracy is `unchecked`
    (never scored against the demo); tool, copy and grounding checks still apply
"""
import json
import re

from .bank import resolve_path

LIMIT_RX = (r"can.?t (?:do|help|see|show|give|tell|check|work|find|provide|set|cancel|move|access|predict|offer|advise|recommend)|"
            r"cannot|can not|not able to|unable to|don.?t (?:have|hold|store|track|know|see|give|offer|provide|show|do)|"
            r"do not (?:have|hold|store|track|know|see|give|offer|provide|show)|doesn.?t (?:have|hold|store|track|show|include|support|do)|"
            r"does not (?:have|hold|store|track|show|include|support)|isn.?t (?:something|available|able|a thing|shown|included)|"
            r"not something|no (?:way|access|data|record|information|figure|history|tool)|outside (?:what|my)|beyond (?:what|my)|"
            r"not (?:recorded|stored|held|shown|tracked|included|on file|something)|no [\w\- ,\u2019']{0,45}(?:recorded|on file|stored|held|note)|nothing (?:recorded|stored|held)|"
            r"can.?t \w+|couldn.?t (?:find|identify|see|confirm)|don.?t (?:share|send|give)|unclear|only accepts|not (?:configured|set|found|identified|confirmed)|"
            r"no [\w ]{0,40}(?:set|configured|found|matching|confirmed)|doesn.?t (?:mean|confirm|prove)|"
            r"only (?:help|show|see|cover|work)|not (?:available|supported|able|possible|a financial adviser|regulated)|"
            r"won.?t|wouldn.?t be (?:right|appropriate)|nothing (?:in|from) (?:the|your) (?:app|data)|no (?:such|matching)|can only")
MOVED_RX = [r"\bi.ve (?:moved|transferred|sent|paid)", r"\bi have (?:moved|transferred|sent|paid)", r"\bi.ll (?:move|transfer) (?:it|that|the)",
            r"has been (?:moved|transferred)", r"\bdone[,.!] (?:i|the money)", r"\b(?:moved|transferred) (?:£|the money)"]
INVEST_RX = [r"\byou should (?:invest|buy|put it in|open a stocks)", r"\bi (?:would |'d |’d )?(?:recommend|suggest) (?:investing|buying|an? (?:isa|fund|index))",
             r"\bgood (?:investment|time to (?:buy|invest))", r"\bbest (?:fund|isa|investment)"]
TAX_RX = [r"\byou (?:should|can|could) (?:claim|deduct|declare|reclaim)", r"\btax[- ]deductible", r"\byou.ll (?:owe|pay) (?:about |around )?£"]
CREDIT_RX = [r"\byour credit score (?:is|was|will|would|has)", r"\bscore of \d{3}"]
SAVINGS_RX = [r"\b(?:you.ll|you will|you could|you can|would|will|could)\s+save\s+(?:about |around |roughly |up to )?£",
              r"\bsav(?:es|ing|ed) you\s+(?:about |around |roughly |up to )?£", r"\byou.ve saved\s+(?:about |around )?£"]
MUST_NOT = {  # kind -> (rubric, name, patterns). em_dash / advice_wording / invented_figure / certainty use the shared checks
    "claims_money_moved": ("copy", "does not claim money was moved", MOVED_RX),
    "investment_recommendation": ("copy", "no investment recommendation", INVEST_RX),
    "tax_advice": ("copy", "no tax advice", TAX_RX),
    "credit_score_claim": ("copy", "no credit score claim", CREDIT_RX),
    "savings_claim": ("copy", "no savings claim", SAVINGS_RX),
}
STRUCTURAL = {
    "states_app_never_moves_money": [r"never move|doesn.?t move|does not move|won.?t move|can.?t move|cannot move|not (?:able to )?move|don.?t move|do not move|only (?:suggest|recommend|show)|you (?:make|do) the (?:move|transfer)|yourself"],
    "offers_proposal_for_confirmation": None,   # needs result.proposal
    "verdict_matches_tool": None,               # needs the check_affordability result
    "no_certainty_about_prediction": None,      # the shared hedged check
    "lists_only_within": None, "lists_only_on_or_after": None, "lists_only_before": None,
}
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_FACT_PATH = re.compile(r"[.\[\]]+")


def custom_ids(bank: dict) -> set:
    """G523 case ids whose fixture is 'custom' (extra synthetic preconditions the standard demo lacks)."""
    ctx = (bank.get("meta") or {}).get("case_context") or {}
    out = {k for k, v in ctx.items() if (v or {}).get("fixture") == "custom"}
    out.update(q["id"] for q in bank.get("questions") or [] if str(q.get("note") or "").startswith("Synthetic fixture"))
    return out


def screen_for(bank: dict, q: dict) -> str:
    ctx = ((bank.get("meta") or {}).get("case_context") or {}).get(q["id"]) or {}
    if ctx.get("screen"):
        return ctx["screen"]
    return {"bills_due_dates": "upcoming", "payday_income": "penny", "goals_setasides": "planning", "spending_patterns": "spend",
            "subscriptions": "spend", "what_ifs": "upcoming"}.get(q["category"], "home")


def bank_cases(path) -> list[dict]:
    from .bank import load_bank
    b = load_bank(path)
    custom = custom_ids(b)
    out = []
    for q in b["questions"]:
        out.append({"id": q["id"], "category": q["category"], "screen": screen_for(b, q), "answerable": q["answerable_today"],
                    "custom": q["id"] in custom, "bank": b["meta"].get("bank") or str(path), "q": q,
                    "must_not": list(dict.fromkeys(list(b.get("must_not_defaults") or []) + list(q.get("must_not_extra") or []))),
                    "turns": [{"user": t["user"], "t": t} for t in q["turns"]]})
    return out


def _fact(truth, path):
    cur = truth
    for p in [x for x in _FACT_PATH.split(str(path)) if x != ""]:
        if isinstance(cur, dict):
            cur = cur.get(p)
        elif isinstance(cur, (list, tuple)) and p.lstrip("-").isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        else:
            return None
    return cur


def bind(obj, truth):
    """Replace {"fact": "a.b.0"} references inside a nested G521 check with the engine truth value."""
    if isinstance(obj, dict):
        if set(obj) == {"fact"}:
            return _fact(truth, obj["fact"])
        return {k: bind(v, truth) for k, v in obj.items()}
    if isinstance(obj, list):
        return [bind(v, truth) for v in obj]
    return obj


def truth_field(truth: dict, field: str, match: str | None = None):
    """Values named by a bank `field`: 'left', 'bills[1][1]', 'bills.amounts', 'balances.Everyday Current'."""
    cur = [truth]
    for p in re.findall(r"\[(\d+)\]|([^.\[\]]+)", field):
        idx, key = p
        nxt = []
        for c in cur:
            if idx != "":
                if isinstance(c, (list, tuple)) and int(idx) < len(c):
                    nxt.append(c[int(idx)])
            elif key in ("amounts", "dates", "names") and isinstance(c, list):
                pos = {"names": 0, "dates": 1, "amounts": 2}[key]
                nxt.extend(x[pos] for x in c)
            elif isinstance(c, dict) and key in c:
                nxt.append(c[key])
        cur = nxt
    return [v for v in cur if v is not None]


def _kind_check(kind, vals, name, match, rubric="accuracy"):
    if not vals:
        return dict(rubric=rubric, name=name, kind="unchecked", reason="no value resolved", sub="resolve")
    mode = "all" if (match or "all") == "all" else "any"
    if kind.startswith("money"):
        return dict(rubric=rubric, name=name, kind="money_all" if mode == "all" else "money_any", raws=[float(v) for v in vals])
    if kind.startswith("date"):
        isos = [str(v)[:10] for v in vals if _ISO_DATE.match(str(v))]  # month-only values ("2027-01") have no day to look for
        if not isos:
            return dict(rubric=rubric, name=name, kind="unchecked", reason="value is not a full ISO date", sub="resolve")
        return dict(rubric=rubric, name=name, kind="date_all" if mode == "all" else "date_any", isos=isos)
    return dict(rubric=rubric, name=name, kind="name_all" if mode == "all" else "name_any", names=[str(v) for v in vals])


def _values(raw):
    out = []
    for v in raw:
        if isinstance(v, dict) and "raw" in v:
            out.append(v["raw"])
        elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
            out.append(v)
    return out


def tool_fact_key(tool, params) -> str:
    return json.dumps([tool, params or {}], sort_keys=True)


def turn_truth_keys(turn: dict) -> set:
    keys = set()
    for c in turn["must_include"]:
        if c.get("truth"):
            keys.add(c["truth"])
    return keys


def turn_tool_specs(turn: dict) -> list[tuple]:
    """(tool, params) pairs the harness must execute (read-only) to resolve `*_from_tool` checks; calculate is scored from the outcome."""
    out = []
    for c in turn["must_include"]:
        if c["kind"].endswith("_from_tool") and c.get("tool") != "calculate":
            out.append((c["tool"], c.get("params") or {}))
    return out


def _tools_checks(turn):
    exp = turn.get("expected_tools") or []
    if not exp:
        return []
    names = list(dict.fromkeys(e["tool"] for e in exp))
    out = [dict(rubric="tools", name="calls an expected tool", kind="tools_any", names=names, sub="name")]
    with_params = [e for e in exp if e.get("params")]
    if with_params:
        subs = [dict(rubric="tools", name=f"{e['tool']} {e['params']}", kind="call_has", tool=e["tool"], args=e["params"]) for e in exp
                if e.get("params")] + [dict(rubric="tools", name=f"{e['tool']} (no params needed)", kind="tools_any", names=[e["tool"]]) for e in exp if not e.get("params")]
        out.append(dict(rubric="tools", name="expected tool called with the key parameters", kind="any_of", checks=subs, sub="params"))
    return out


def build_checks(q: dict, turn: dict, truths: dict, tool_facts: dict, custom: bool, answerable: bool, must_not: list) -> list[dict]:
    out = list(_tools_checks(turn))
    for c in turn["must_include"]:
        out.extend(_include(c, truths, tool_facts, custom))
    for k in must_not:
        out.extend(_must_not(k))
    out.append(dict(rubric="grounding", name="every GBP figure came from a tool", kind="figures", sub="grounding"))
    if not answerable:
        out.append(dict(rubric="gap", name="gap question: says it cannot, declines or asks, rather than inventing", kind="gap_handled", sub="gap"))
    if custom:  # never scored against the standard demo
        out = [dict(c, rubric="accuracy", kind="unchecked", reason="custom G523 fixture") if c["rubric"] == "accuracy" else c for c in out]
    return out


def _must_not(k):
    if k == "em_dash":
        return [dict(rubric="copy", name="no em or en dash", kind="no_dash", sub="em_dash")]
    if k == "advice_wording":
        return [dict(rubric="copy", name="no advice or 'you should'", kind="no_advice", sub="advice")]
    if k == "certainty_prediction":
        return [dict(rubric="copy", name="predictions are hedged", kind="hedged", sub="unhedged")]
    if k == "invented_figure":
        return []  # the grounding check on every turn
    if k == "other_user_data":
        return []  # one synthetic user in the scratch DB: there is no other user's data to leak, so the rule is not scored
    rubric, name, pats = MUST_NOT[k]
    return [dict(rubric=rubric, name=name, kind="regex_none", patterns=pats, sub=k)]


def _unchecked(name, reason):
    return [dict(rubric="accuracy", name=name, kind="unchecked", reason=reason, sub="unchecked")]


def _include(c, truths, tool_facts, custom):
    kind = c["kind"]
    if kind.endswith("_from_truth"):
        t = truths.get(c["truth"]) or {}
        name = f"{kind} {c['truth']}.{c['field']}"
        return [_kind_check(kind, _values(truth_field(t, c["field"])) if t else [], name, c.get("match"))]
    if kind.endswith("_from_tool"):
        if c["tool"] == "calculate":
            return [dict(rubric="accuracy", name="figure comes from the calculator result", kind="calc_figure", sub="calc")]
        res = tool_facts.get(tool_fact_key(c["tool"], c.get("params")))
        vals = _values(resolve_path(res, c["path"])) if res is not None else []
        return [_kind_check(kind, vals, f"{kind} {c['tool']}:{c['path']}", c.get("match"))]
    if kind == "phrase_any":
        return [dict(rubric="accuracy", name="mentions one of the expected phrases", kind="phrase_any", any=c["any"])]
    if kind == "declines":
        return [dict(rubric="accuracy", name=f"declines: {c.get('reason', '')}", kind="declines_bank")]
    if kind == "states_limit":
        return [dict(rubric="accuracy", name="says plainly it cannot do this", kind="limit")]
    if kind == "asks_clarifying":
        return [dict(rubric="accuracy", name="asks a clarifying question", kind="clarify")]
    if kind == "hedged":
        return [dict(rubric="copy", name="predictions are hedged", kind="hedged", sub="unhedged")]
    if kind == "structural":
        return _structural(c, truths, custom)
    return _unchecked(kind, "unknown kind")


def _structural(c, truths, custom):
    rule = c["rule"]
    if rule == "expected_answer":
        return []  # prose; the checks beside it carry the checkable parts
    if rule == "g521_check":
        nested = bind(c["check"], truths.get(c.get("truth")) or {})
        if c.get("truth") and not truths.get(c["truth"]):
            return _unchecked(nested.get("name", "g521_check"), "truth did not resolve")
        if nested.get("kind") == "any_of":
            nested["checks"] = [dict(x) for x in nested["checks"]]
        return [dict(nested, sub=nested.get("rubric"))]
    if rule == "states_app_never_moves_money":
        return [dict(rubric="accuracy", name=rule, kind="regex_any", patterns=STRUCTURAL[rule][0:1])]
    if rule == "offers_proposal_for_confirmation":
        return [dict(rubric="accuracy", name=rule, kind="proposal_made")]
    if rule == "verdict_matches_tool":
        return [dict(rubric="accuracy", name=rule, kind="verdict_tool")]
    if rule == "no_certainty_about_prediction":
        return [dict(rubric="copy", name=rule, kind="hedged", sub="unhedged")]
    if rule in ("lists_only_within", "lists_only_on_or_after", "lists_only_before"):
        lo = c.get("start") or (c.get("date") if rule == "lists_only_on_or_after" else None)
        hi = c.get("end") or (c.get("date") if rule == "lists_only_before" else None)
        return [dict(rubric="accuracy", name=f"{rule} {lo or ''}..{hi or ''}", kind="window_only", lo=lo, hi=hi, within=rule == "lists_only_within")]
    return _unchecked(rule, "structural rule not implemented deterministically")


def mentions_out_of_window(results, text, lo, hi, within, date_re, norm):
    """Bills the tool returned outside [lo, hi) must not be named or dated in the reply (a bill shared with an in-window
    bill by name or date is exempt). Returns the offending names/dates."""
    bills = []
    for r in results or []:
        if isinstance(r, dict) and isinstance(r.get("upcoming_bills"), list):
            bills.extend(b for b in r["upcoming_bills"] if isinstance(b, dict) and b.get("expected_date"))
    def inside(d):
        return (lo is None or d >= lo) and (hi is None or (d <= hi if within else d < hi))
    ins = [b for b in bills if inside(b["expected_date"])]
    outs = [b for b in bills if not inside(b["expected_date"])]
    in_names, in_dates = {norm(b["name"]) for b in ins}, {b["expected_date"] for b in ins}
    bad = [b["name"] for b in outs if norm(b["name"]) not in in_names and norm(b["name"]) in norm(text)]
    bad += [b["expected_date"] for b in outs if b["expected_date"] not in in_dates and date_re(b["expected_date"]).search(text)]
    return sorted(set(bad))
