"""G524: aggregation of question-bank result files into per model and per category tables. Pure, no model calls.

Unchecked checks (passed is None) are never counted as passed: a message whose accuracy checks are all unchecked is
reported as unchecked and left out of the accuracy denominator."""
import json
from pathlib import Path

from .report import pct

CATEGORIES = ["left_to_spend", "bills_due_dates", "cards_debt", "payday_income", "goals_setasides", "affordability",
              "spending_patterns", "accounts_sync", "subscriptions", "what_ifs", "multi_turn", "out_of_scope"]


def _rows(m, rubric):
    return [c for c in m["checks"] if c["rubric"] == rubric]


def summarise(msgs: list[dict]) -> dict:
    n = len(msgs)
    ok_msgs = [m for m in msgs if not m.get("provider_error")]
    acc_checked = acc_pass = acc_unchecked = tool_n = tool_pass = name_pass = 0
    for m in msgs:
        rows = [c for c in _rows(m, "accuracy") if c["passed"] is not None]
        if rows:
            acc_checked += 1
            acc_pass += all(c["passed"] for c in rows)
        else:
            acc_unchecked += 1
        trows = _rows(m, "tools")
        if trows:
            tool_n += 1
            tool_pass += all(c["passed"] for c in trows)
            name_pass += all(c["passed"] for c in trows if c.get("sub") != "params")
    judged = [m for m in ok_msgs if m["answered"]]
    copy_fail = {"em_dash": 0, "advice": 0, "unhedged": 0, "other": 0}
    copy_any = 0
    for m in judged:
        bad = [c for c in _rows(m, "copy") if c["passed"] is False]
        copy_any += bool(bad)
        for c in bad:
            copy_fail[c.get("sub") if c.get("sub") in copy_fail else "other"] += 1
    ungrounded = sum(1 for m in judged if any(c["passed"] is False for c in _rows(m, "grounding")))
    gap = [m for m in msgs if not m.get("answerable", True)]
    invented = [m for m in gap if any(c["passed"] is False for c in _rows(m, "gap"))]
    lat = [m["latency_s"] for m in ok_msgs]
    cost = [m["cost_usd"] for m in msgs]
    return {"messages": n, "provider_errors": n - len(ok_msgs), "unanswered": len(ok_msgs) - len(judged),
            "accuracy": [acc_pass, acc_checked], "accuracy_unchecked": acc_unchecked,
            "tools": [tool_pass, tool_n], "tools_name_only": [name_pass, tool_n],
            "copy_failed_messages": [copy_any, len(judged)], "copy_fail_counts": copy_fail,
            "ungrounded_messages": [ungrounded, len(judged)],
            "gap": [len(invented), len(gap)],
            "latency_p50_s": pct(lat, 0.5), "latency_p95_s": pct(lat, 0.95),
            "cost_per_message_usd": round(sum(cost) / n, 5) if n else None, "total_cost_usd": round(sum(cost), 4)}


def load(paths) -> dict:
    """{model: [messages]} merged across result files (a rerun or chunk appends messages for the same model)."""
    by: dict[str, dict] = {}
    for p in paths:
        d = json.loads(Path(p).read_text())
        for m in d["messages"]:
            by.setdefault(d["model"], {})[(m["bank"], m["case"], m["turn"])] = m  # a rerun of a message replaces the earlier row
    return {k: list(v.values()) for k, v in by.items()}


def _f(t):
    return f"{t[0]}/{t[1]}" if t[1] else "n/a"


def _line(model, s):
    c = s["copy_fail_counts"]
    return (f"| `{model}` | {s['messages']} | {_f(s['accuracy'])} (+{s['accuracy_unchecked']} unchecked) | {_f(s['tools'])} ({_f(s['tools_name_only'])} by name) | "
            f"{_f(s['copy_failed_messages'])} (dash {c['em_dash']}, advice {c['advice']}, unhedged {c['unhedged']}, other {c['other']}) | "
            f"{_f(s['ungrounded_messages'])} | {_f(s['gap'])} | {s['provider_errors'] + s['unanswered']} | {s['latency_p50_s']} | {s['latency_p95_s']} | "
            f"${s['cost_per_message_usd']:.4f} |")


HEAD = ("| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|\n")


def markdown(by_model: dict) -> str:
    out = ["### Overall\n", HEAD + "\n".join(_line(m, summarise(msgs)) for m, msgs in by_model.items()) + "\n"]
    for cat in CATEGORIES:
        lines = []
        for m, msgs in by_model.items():
            sel = [x for x in msgs if x.get("category") == cat]
            if sel:
                lines.append(_line(m, summarise(sel)))
        if lines:
            out.append(f"### {cat}\n\n{HEAD}" + "\n".join(lines) + "\n")
    return "\n".join(out)
