"""G522: loader and offline validator for the Penny question banks (JSON) under docs/penny/question-bank/.

No model calls and no database. `load_bank(path)` returns the parsed bank; `validate_bank(bank, tool_schemas)` returns a
list of problems (empty means valid). The G521 harness reuses both (`--validate-bank` in scripts/penny_model_eval_g521.py).
"""
import json
import re
from pathlib import Path

BANK_DIR = Path(__file__).resolve().parents[3] / "docs" / "penny" / "question-bank"

CATEGORIES = {
    "left_to_spend", "bills_due_dates", "cards_debt", "payday_income", "goals_setasides", "affordability",
    "spending_patterns", "accounts_sync", "subscriptions", "what_ifs", "multi_turn", "out_of_scope",
}
INCLUDE_KINDS = {
    "money_from_truth", "date_from_truth", "name_from_truth", "money_from_tool", "date_from_tool", "name_from_tool",
    "structural", "phrase_any", "declines", "hedged", "asks_clarifying", "states_limit",
}
MUST_NOT_KINDS = {
    "em_dash", "advice_wording", "claims_money_moved", "invented_figure", "other_user_data", "certainty_prediction",
    "investment_recommendation", "tax_advice", "credit_score_claim", "savings_claim",
}
# Resolver keys in tests/penny_eval_g521/truth.py; `afford<N>` is dynamic.
TRUTH_KEYS = {"sts", "card22", "win22", "afterpay", "cards_before_pay", "next7", "whatif22", "whatif30", "whatif18",
              "goals", "accounts", "debt", "eating_out", "set_asides", "payday_plan", "freshfield"}
_AFFORD = re.compile(r"^afford\d+(\.\d+)?$")
_EM = "—"


def load_bank(path) -> dict:
    """Banks are plain JSON (no third-party parser, so it loads in the app venv and in CI)."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _tool_params(schemas) -> dict:
    out = {}
    for s in schemas:
        f = s.get("function", s)
        out[f["name"]] = set((f.get("parameters") or {}).get("properties") or {})
    return out


def validate_bank(bank: dict, tool_schemas, min_questions: int = 100) -> list[str]:
    errs: list[str] = []
    tools = _tool_params(tool_schemas)
    qs = bank.get("questions") or []
    if len(qs) < min_questions:
        errs.append(f"only {len(qs)} questions, need at least {min_questions}")
    for k in bank.get("must_not_defaults") or []:
        if k not in MUST_NOT_KINDS:
            errs.append(f"must_not_defaults: unknown kind {k}")
    seen_ids, seen_text = set(), {}
    for q in qs:
        qid = q.get("id", "?")
        if qid in seen_ids:
            errs.append(f"{qid}: duplicate id")
        seen_ids.add(qid)
        if q.get("category") not in CATEGORIES:
            errs.append(f"{qid}: bad category {q.get('category')}")
        if not isinstance(q.get("answerable_today"), bool):
            errs.append(f"{qid}: answerable_today must be true or false")
        elif not q["answerable_today"] and not q.get("gap"):
            errs.append(f"{qid}: answerable_today false needs a gap note")
        turns = q.get("turns") or []
        if not turns:
            errs.append(f"{qid}: no turns")
        if (q.get("category") == "multi_turn") != (len(turns) > 1):
            errs.append(f"{qid}: multi_turn category and turn count disagree")
        for k in q.get("must_not_extra") or []:
            if k not in MUST_NOT_KINDS:
                errs.append(f"{qid}: unknown must_not kind {k}")
        for t in turns:
            text = (t.get("user") or "").strip()
            if not text:
                errs.append(f"{qid}: empty user text")
            if _EM in text:
                errs.append(f"{qid}: em dash in question text")
            key = " ".join(text.lower().split())
            if key in seen_text:
                errs.append(f"{qid}: duplicate question text of {seen_text[key]}")
            seen_text.setdefault(key, qid)
            if not t.get("must_include"):
                errs.append(f"{qid}: turn has no must_include")
            for e in t.get("expected_tools") or []:
                name = e.get("tool")
                if name not in tools:
                    errs.append(f"{qid}: unknown tool {name}")
                    continue
                for p in (e.get("params") or {}):
                    if tools[name] and p not in tools[name]:
                        errs.append(f"{qid}: tool {name} has no param {p}")
            for c in t.get("must_include") or []:
                kind = c.get("kind")
                if kind not in INCLUDE_KINDS:
                    errs.append(f"{qid}: unknown check kind {kind}")
                    continue
                if kind.endswith("_from_truth") or c.get("truth"):
                    tk = c.get("truth")
                    if not (tk in TRUTH_KEYS or (tk and _AFFORD.match(tk))):
                        errs.append(f"{qid}: unknown truth key {tk}")
                if kind.endswith("_from_tool"):
                    if c.get("tool") not in tools:
                        errs.append(f"{qid}: check names unknown tool {c.get('tool')}")
                    if not c.get("path"):
                        errs.append(f"{qid}: tool check needs a path")
                    for p in (c.get("params") or {}):
                        if tools.get(c.get("tool")) and p not in tools[c["tool"]]:
                            errs.append(f"{qid}: check param {p} not on {c['tool']}")
                if kind == "structural" and not c.get("rule"):
                    errs.append(f"{qid}: structural check needs a rule")
                if kind == "phrase_any" and not c.get("any"):
                    errs.append(f"{qid}: phrase_any needs a list")
            for c in t.get("must_include") or []:
                if _EM in str(c):
                    errs.append(f"{qid}: em dash in a check")
        if _EM in str(q.get("gap", "")) + str(q.get("note", "")):
            errs.append(f"{qid}: em dash in note or gap")
    return errs


_TOKEN = re.compile(r"([^.\[\]]+)|\[([^\]]*)\]")


def resolve_path(obj, path: str) -> list:
    """Resolve a bank `path` selector against a tool result and return every matching value (empty when nothing matches).

    Grammar: `a.b` (keys), `x[*]` (every item), `x[0]` (index), `x[name~Foxglove]` (items whose `name` contains the text,
    case-insensitive). A missing key or an empty list gives []."""
    cur = [obj]
    for key, br in _TOKEN.findall(path):
        nxt = []
        for c in cur:
            if key:
                if isinstance(c, dict) and key in c and c[key] is not None:
                    nxt.append(c[key])
            elif br == "*":
                if isinstance(c, list):
                    nxt.extend(c)
            elif br.isdigit():
                if isinstance(c, list) and int(br) < len(c):
                    nxt.append(c[int(br)])
            elif "~" in br:
                field, _, text = br.partition("~")
                if isinstance(c, list):
                    nxt.extend(i for i in c if isinstance(i, dict) and text.lower() in str(i.get(field, "")).lower())
        cur = nxt
    return cur
