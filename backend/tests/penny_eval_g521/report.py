"""G521: pure aggregation of saved per-model result files into the report table. No model calls."""
import json
import math
from pathlib import Path

from . import checks as C


def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def summarise(model: str, messages: list[dict]) -> dict:
    """One model's headline numbers from its message records."""
    ok_msgs = [m for m in messages if not m.get("provider_error")]
    # A provider error or an empty answer is a failed message, not a missing one: it stays in the accuracy and tool
    # denominators. Copy and grounding are judged only on replies that said something.
    rows = [dict(c, case=m["case"], turn=m["turn"]) for m in messages for c in m["checks"]]
    rates = C.pass_rates(rows)
    acc_pass = [all(c["passed"] for c in m["checks"] if c["rubric"] == "accuracy") for m in messages]
    tool_pass = [all(c["passed"] for c in m["checks"] if c["rubric"] == "tools") for m in messages]
    answered = [m for m in ok_msgs if m["answered"]]
    copy_pass = [all(c["passed"] for c in m["checks"] if c["rubric"] == "copy") for m in answered]
    ground_pass = [all(c["passed"] for c in m["checks"] if c["rubric"] == "grounding") for m in answered]
    lat = [m["latency_s"] for m in ok_msgs]
    cost = [m["cost_usd"] for m in messages]
    n = len(messages)

    def frac(xs):
        return (sum(xs), len(xs))

    return {
        "model": model, "messages": n, "provider_errors": n - len(ok_msgs), "unanswered": len(ok_msgs) - len(answered),
        "truncated_rounds": sum(1 for m in messages for f in m.get("finish_reasons", []) if f == "length"),
        "accuracy": frac(acc_pass), "tools": frac(tool_pass), "grounding": frac(ground_pass), "copy": frac(copy_pass),
        "check_rates": rates,
        "tool_errors": sum(m.get("tool_errors", 0) for m in ok_msgs),
        "latency_p50_s": pct(lat, 0.5), "latency_p95_s": pct(lat, 0.95),
        "cost_per_message_usd": round(sum(cost) / n, 5) if n else None, "total_cost_usd": round(sum(cost), 4),
        "rounds_per_message": round(sum(m["rounds"] for m in ok_msgs) / len(ok_msgs), 2) if ok_msgs else None,
        "served_models": sorted({s for m in messages for s in m.get("served_models", [])}),
        "failed_cases": sorted({f'{m["case"]}#{m["turn"]}' for m in ok_msgs if not all(c["passed"] for c in m["checks"] if c["rubric"] in ("accuracy", "tools"))}),
    }


def _f(t):
    return f"{t[0]}/{t[1]}" if t[1] else "n/a"


def markdown_table(summaries: list[dict]) -> str:
    head = ("| Model | Msgs | Accuracy | Tool calls | Grounded | Copy rules | No answer | p50 s | p95 s | Cost/msg | Model spend |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|\n")
    rows = []
    for s in summaries:
        rows.append(f"| `{s['model']}` | {s['messages']} | {_f(s['accuracy'])} | {_f(s['tools'])} | {_f(s['grounding'])} | {_f(s['copy'])} | "
                    f"{s['provider_errors'] + s['unanswered']} | {s['latency_p50_s']} | {s['latency_p95_s']} | ${s['cost_per_message_usd']:.4f} | ${s['total_cost_usd']:.2f} |")
    return head + "\n".join(rows) + "\n"


def load_results(paths) -> list[dict]:
    """Merge result files per model (a rerun appends messages for the same model)."""
    by: dict[str, list] = {}
    for p in paths:
        d = json.loads(Path(p).read_text())
        by.setdefault(d["model"], []).extend(d["messages"])
    return [summarise(m, msgs) for m, msgs in by.items()]
