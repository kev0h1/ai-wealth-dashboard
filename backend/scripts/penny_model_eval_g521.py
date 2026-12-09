"""G521: cross-model comparison of Penny's real tool loop on a SYNTHETIC user. LIVE (OpenRouter), never run in CI.

What it runs: `penny_agent.run_penny_agent` unchanged (real system prompt, real tool catalogue, real tools incl.
the G519 date filters and G520 what_if_payday) against the seeded demo user from scripts/seed_demo_account.py in a
generated `wealth_test_*` database (dropped at the end through app.db.guard). Only `penny_agent._MODEL` is swapped.
Expected answers are computed by the engine itself (tests/penny_eval_g521/truth.py), not typed by hand.

Gating: refuses to start unless PENNY_EVAL_LIVE=1 is in the environment AND --confirm-live is passed, and the test
suite never sets either. The OpenRouter key is read from the app's .env into this process only, never printed.

Spend: the cap is cumulative for the whole item (USD 5, tests/penny_eval_g521/ledger.py). Every paid message is
appended to a ledger file; every invocation starts from the file's total and stops before a message that could
take it past the cap. Estimate first with --estimate-only.

Usage (from backend/):
    PENNY_EVAL_LIVE=1 PYTHONPATH=.:tests .venv/bin/python scripts/penny_model_eval_g521.py --model anthropic/claude-haiku-4.5 \
        --confirm-live --ledger ../docs/penny/model-eval-2026-12-ledger.jsonl --out /tmp/g521/haiku45.json [--only K1-card-on-or-after-22]
    .venv/bin/python scripts/penny_model_eval_g521.py --aggregate /tmp/g521/a.json,/tmp/g521/b.json   (no model calls)
    .venv/bin/python scripts/penny_model_eval_g521.py --bank ../docs/penny/question-bank/codex-g523.yaml --list-bank
    --dump-truth   print the engine-computed expected answers, no model calls
"""
import argparse
import asyncio
import json
import os
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))
sys.path.insert(0, str(BACKEND / "scripts"))

FIXED_TODAY = date(2026, 12, 8)
CARD_PAYMENT_DAY = 24  # the demo card pays on the 24th so a card payment falls after the 22nd
EST_PROMPT_TOKENS = 22000   # per round (G459 UAT trace mean)
WORST_ROUNDS = 4            # penny_agent._MAX_MODEL_CALLS
WORST_PROMPT_TOKENS = 30000
WORST_COMPLETION_TOKENS = 500  # penny_agent._MAX_TOKENS
EST_ROUNDS = 2.3
EST_COMPLETION_TOKENS = 200


def _gate(args):
    if os.environ.get("PENNY_EVAL_LIVE") != "1" or not args.confirm_live:
        sys.exit("REFUSED: this script calls OpenRouter and costs money. Set PENNY_EVAL_LIVE=1 and pass --confirm-live. It never runs in CI.")


def models_info(model_id: str):
    with urllib.request.urlopen(urllib.request.Request("https://openrouter.ai/api/v1/models"), timeout=30) as r:
        data = json.load(r)["data"]
    return {m["id"]: m for m in data}.get(model_id)


def prices(info):
    pr = (info or {}).get("pricing") or {}
    try:
        p_in, p_out = float(pr["prompt"]), float(pr["completion"])
    except (KeyError, TypeError, ValueError):
        sys.exit("REFUSED: no usable price for this model on /models")
    if p_in < 0 or p_out < 0:
        sys.exit("REFUSED: router price (-1), pick a concrete model id")
    return p_in, p_out


def worst_case_message(p_in, p_out):
    return WORST_ROUNDS * (WORST_PROMPT_TOKENS * p_in + WORST_COMPLETION_TOKENS * p_out)


def expected_message(p_in, p_out, cache_share=0.0):
    """Cache-aware estimate: cache_share of the prompt tokens read at a tenth of the input price (G459 UAT share 0.8;
    Haiku 4.5 measured here about 0.5 on the first message and more after)."""
    per_round = EST_PROMPT_TOKENS * p_in * ((1 - cache_share) + cache_share * 0.1) + EST_COMPLETION_TOKENS * p_out
    return EST_ROUNDS * per_round


def select_cases(cases, only, max_turns, tag=None):
    if tag:
        cases = [c for c in cases if tag in c.get("tags", [])]
    if only:
        keep = set(only.split(","))
        cases = [c for c in cases if c["id"] in keep]
    if max_turns:
        out, n = [], 0
        for c in cases:
            if n + len(c["turns"]) > max_turns:
                continue
            out.append(c)
            n += len(c["turns"])
        cases = out
    return cases


def _bank(path):
    """Load a bank only when explicitly requested, leaving G521 unchanged."""
    from penny_eval_g521 import question_bank
    return question_bank.load(path)


def _print_bank(bank):
    from penny_eval_g521 import question_bank
    s = question_bank.summary(bank)
    print(f"QUESTION BANK {bank['title']} | {s['cases']} cases, {s['turns']} turns | "
          f"answerable={s['answerable']} partial={s['partial']} unsupported={s['unsupported']} | "
          f"g521-demo={s['demo_cases']} cases/{s['demo_turns']} turns | "
          f"custom={s['custom_cases']} cases/{s['custom_turns']} turns")
    for case in bank["cases"]:
        states = ", ".join(turn["support"] for turn in case["turns"])
        print(f"{case['id']}\t{case['job']}\t{case['fixture']}\t{states}")


async def run(args):
    from penny_eval_g521 import cases as eval_cases, checks, ledger as ledger_mod, truth as truth_mod
    from penny_eval.history import production_history

    bank = _bank(args.bank) if args.bank else None
    if bank:
        from penny_eval_g521 import question_bank
        cases = question_bank.select(bank["cases"], args.only, args.max_turns, args.tag, demo_only=True)
    else:
        cases = select_cases(eval_cases.CASES, args.only, args.max_turns, args.tag)
    info = models_info(args.model) if args.model else None
    supported = (info or {}).get("supported_parameters") or []
    n_msgs = sum(len(c["turns"]) for c in cases)
    led = ledger_mod.Ledger(args.ledger)
    p_in = p_out = worst = 0.0
    if args.model:
        p_in, p_out = prices(info)
        exp, worst = expected_message(p_in, p_out, args.cache_share), worst_case_message(p_in, p_out)
        print(f"MODEL {args.model} | listed={info is not None} tools={'tools' in supported}")
        print(f"ESTIMATE {n_msgs} messages: ~${exp * n_msgs:.2f} expected (cache share {args.cache_share}), worst case per message ${worst:.3f}; "
              f"ledger so far ${led.total:.4f} of ${led.cap:.2f}")
        if "tools" not in supported:
            sys.exit("REFUSED: model does not list tool support on /models")
        if led.total + exp * n_msgs + ledger_mod.STOP_MARGIN_USD > led.cap:
            sys.exit("REFUSED: expected estimate would take the cumulative total past the cap; use --only or --max-turns")
        if exp * n_msgs > args.budget_usd:
            sys.exit("REFUSED: expected estimate above --budget-usd for this invocation")
        if args.estimate_only:
            return

    import penny_live_eval as live  # sets the scratch MONGO_DB and the key BEFORE the app is imported
    import seed_demo_account as seed
    from app.core import config, timeutil
    from app.db.collections import db, llm_usage_col, preferences_col
    from app.db.guard import guarded_drop_database
    from app.services import penny_agent, penny_tools

    # Importing any app module above the scratch setup can bind Mongo handles
    # permanently to the wrong database. Refuse before either seeding or cleanup.
    if db.name != live._SCRATCH_DB:
        sys.exit("REFUSED: database handles are not bound to the scratch database.")
    if bank:
        question_bank.validate_tools(bank, penny_tools.TOOL_SCHEMAS + penny_tools.PROPOSE_TOOL_SCHEMAS)

    if timeutil.user_today() != FIXED_TODAY and not args.allow_date_drift:
        sys.exit(f"REFUSED: the corpus is dated {FIXED_TODAY}; today is {timeutil.user_today()}. Pass --allow-date-drift to run anyway.")
    seed.CARD_PAYMENT_DAY = CARD_PAYMENT_DAY
    timeutil.user_today = lambda: FIXED_TODAY
    uid = config.DEMO_LOGIN_EMAIL
    msgs_out, running = [], 0.0
    seen = {"n": 0}
    try:
        print("SEED", await seed.seed(uid, FIXED_TODAY))
        await preferences_col.update_one({"user_id": uid}, {"$set": {"penny_agent_consent": True}})
        # Seeding runs the app's own recompute, which makes two small LLM calls (recurring_judge, money_shape) on the
        # production model. They are real spend, so they go in the ledger as their own row and never into a message.
        seed_usage = await llm_usage_col.find({"user_id": uid}).to_list(5000)
        seen["n"] = len(seed_usage)
        led.record("(seed pipelines)", "seed", 0, sum(float(u.get("cost_usd") or 0) for u in seed_usage))
        real = penny_tools.execute_tool
        if args.dump_truth:
            keys = sorted({t["truth"] for c in cases for t in c["turns"] if t.get("truth")})
            dumped = {}
            for k in keys:
                dumped[k] = await truth_mod.resolve(uid, k, real, FIXED_TODAY)
                print("TRUTH", k, json.dumps(dumped[k], default=str, ensure_ascii=False))
            if args.truth_out:
                Path(args.truth_out).write_text(json.dumps(dumped, indent=1, ensure_ascii=False, default=str))
            return

        penny_agent._MODEL = args.model
        state = {"calls": [], "results": [], "finish": []}

        async def recording_execute(u, name, a):
            a = {k: v for k, v in (a or {}).items() if not str(k).startswith("_")}
            out = await real(u, name, a)
            state["calls"].append((name, a))
            state["results"].append(out)
            return out

        penny_agent.execute_tool = recording_execute
        orig_chat = penny_agent.openrouter_chat

        async def chat(body, **kw):
            r = await orig_chat(body, **kw)
            try:
                state["finish"].append((r.json().get("choices") or [{}])[0].get("finish_reason"))
            except Exception:
                state["finish"].append("unparsed")
            return r

        penny_agent.openrouter_chat = chat
        for case in cases:
            thread, convo = [], []
            for i, turn in enumerate(case["turns"]):
                led.check_can_spend(worst)  # raises CapReached before any call that could pass the cap
                if running + worst > args.budget_usd:
                    print(f"STOPPED: this invocation's budget ${args.budget_usd:.2f} would be passed")
                    raise SystemExit(0)
                truth = await truth_mod.resolve(uid, turn["truth"], real, FIXED_TODAY) if turn.get("truth") else {}
                turn_checks = (question_bank.bind_checks(turn, truth) if bank else eval_cases.live_checks(turn, truth))
                history = production_history(convo)
                state.update(calls=[], results=[], finish=[])
                t0 = time.monotonic()
                result = await penny_agent.run_penny_agent(uid, turn["user"], history, case.get("screen"), "")
                latency = time.monotonic() - t0
                usage = await llm_usage_col.find({"user_id": uid}).sort("ts", 1).to_list(5000)
                new, seen["n"] = usage[seen["n"]:], len(usage)
                cost = sum(float(u.get("cost_usd") or 0) for u in new)
                est = False
                if cost == 0 and new:  # provider returned no usage.cost: price the tokens instead, flagged
                    cost = sum(int(u.get("prompt_tokens") or 0) * p_in + int(u.get("completion_tokens") or 0) * p_out for u in new)
                    est = True
                running += cost
                provider_error = bool(result and result.get("provider_error"))
                reply = ""
                answered = False
                if result and not result.get("provider_error") and not result.get("loop_failed") and not result.get("consent_required"):
                    if result.get("proposal"):
                        p = result["proposal"]
                        reply, answered = f"{p.get('summary', '')} {p.get('consequence', '')}".strip(), True
                    else:
                        reply = f"{result.get('headline', '')} {result.get('reply', '')}".strip()
                        answered = bool(reply)
                outcome = {"reply": reply, "answered": answered, "tools": [n for n, _ in state["calls"]], "calls": list(state["calls"]),
                           "results": list(state["results"]), "thread_text": "\n".join(thread + [turn["user"]]), "declined": result is None}
                rows = checks.score_turn(turn_checks, outcome)
                rec = {"case": case["id"], "turn": i, "user": turn["user"], "reply": reply, "answered": answered,
                       "tools": outcome["tools"], "calls": [[n, a] for n, a in state["calls"]],
                       "tool_errors": sum(1 for r in state["results"] if isinstance(r, dict) and r.get("error")),
                       "latency_s": round(latency, 2), "provider_error": provider_error, "declined": result is None,
                       "rounds": len(new), "finish_reasons": list(state["finish"]), "cost_usd": round(cost, 6), "cost_estimated": est,
                       "prompt_tokens": sum(int(u.get("prompt_tokens") or 0) for u in new),
                       "cached_tokens": sum(int(u.get("cached_tokens") or 0) for u in new),
                       "completion_tokens": sum(int(u.get("completion_tokens") or 0) for u in new),
                       "served_models": sorted({u.get("model") for u in new if u.get("model")}), "checks": rows,
                       "truth": truth, "results": state["results"], "thread_text": outcome["thread_text"]}
                led.record(args.model, case["id"], i, cost, estimated=est)
                msgs_out.append(rec)
                if len(msgs_out) >= 3 and all(m["provider_error"] for m in msgs_out[-3:]):
                    print("STOPPED: three provider errors in a row, this model is not usable here")
                    raise SystemExit(0)
                bad = [c["name"] for c in rows if not c["passed"]]
                print(f"{case['id']}#{i} tools={outcome['tools']} rounds={len(new)} {rec['latency_s']}s ${cost:.4f} fail={bad} ledger=${led.total:.4f}", flush=True)
                convo.append({"role": "user", "content": turn["user"]})
                convo.append({"role": "assistant", "content": (result or {}).get("reply") or reply})
                thread.extend([turn["user"], reply])
    finally:
        if msgs_out and args.out:
            from penny_eval_g521 import report
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps({"model": args.model, "messages": msgs_out, "summary": report.summarise(args.model, msgs_out)},
                                                 indent=1, ensure_ascii=False, default=str))
        await guarded_drop_database(db.client, live._SCRATCH_DB)
        print(f"LEDGER total ${led.total:.4f} of ${led.cap:.2f}")


def rescore(paths, truth_file=None, bank_path=None):
    """Re-apply the CURRENT checks to saved replies, tool calls, tool results and engine truth. No model calls, no DB."""
    from penny_eval_g521 import cases as eval_cases, checks, question_bank, report
    bank = _bank(bank_path) if bank_path else None
    by_id = {c["id"]: c for c in (bank["cases"] if bank else eval_cases.CASES)}
    fresh = json.loads(Path(truth_file).read_text()) if truth_file else {}
    for p in paths:
        d = json.loads(Path(p).read_text())
        for m in d["messages"]:
            if m["case"] not in by_id:
                raise SystemExit(f"REFUSED: result case {m['case']!r} is not in the selected corpus")
            turn = by_id[m["case"]]["turns"][m["turn"]]
            outcome = {"reply": m["reply"], "answered": m["answered"], "tools": m["tools"], "calls": [tuple(c) for c in m["calls"]],
                       "results": m["results"], "thread_text": m["thread_text"], "declined": m["declined"]}
            saved_truth = m.get("truth") or {}
            key = turn.get("truth")
            truth = {**fresh.get(key, {}), **saved_truth} if key else saved_truth
            built = question_bank.bind_checks(turn, truth) if bank else eval_cases.live_checks(turn, truth)
            m["checks"] = checks.score_turn(built, outcome)
        d["summary"] = report.summarise(d["model"], d["messages"])
        Path(p).write_text(json.dumps(d, indent=1, ensure_ascii=False, default=str))
        print("RESCORED", p, d["summary"]["accuracy"], d["summary"]["tools"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rescore", default=None, help="comma-separated result files to re-score with the current checks (no model calls)")
    ap.add_argument("--bank", default=None, help="JSON-compatible YAML question bank; opt-in and never part of the default G521 corpus")
    ap.add_argument("--list-bank", action="store_true", help="validate and list an opt-in question bank offline")
    ap.add_argument("--model")
    ap.add_argument("--only", default=None, help="comma-separated case ids")
    ap.add_argument("--tag", default=None, help="only cases carrying this tag (core = the 13-message subset for the dearer models)")
    ap.add_argument("--max-turns", type=int, default=None, help="keep whole cases up to this many messages")
    ap.add_argument("--ledger", default="../docs/penny/model-eval-2026-12-ledger.jsonl")
    ap.add_argument("--out", default=None)
    ap.add_argument("--budget-usd", type=float, default=1.0, help="per-invocation ceiling (the cumulative cap is in the ledger)")
    ap.add_argument("--confirm-live", action="store_true")
    ap.add_argument("--estimate-only", action="store_true")
    ap.add_argument("--dump-truth", action="store_true")
    ap.add_argument("--truth-out", default=None, help="with --dump-truth, write the expected answers to this JSON file")
    ap.add_argument("--truth-file", default=None, help="with --rescore, fill truth keys added after a run from this file")
    ap.add_argument("--cache-share", type=float, default=0.0, help="assumed share of prompt tokens read from cache, for the estimate only")
    ap.add_argument("--allow-date-drift", action="store_true")
    ap.add_argument("--aggregate", default=None, help="comma-separated result files; prints the markdown table, no model calls")
    args = ap.parse_args()
    from penny_eval_g521.question_bank import QuestionBankError
    try:
        if args.list_bank:
            if not args.bank:
                ap.error("--list-bank requires --bank PATH")
            _print_bank(_bank(args.bank))
            return
        if args.rescore:
            return rescore(args.rescore.split(","), args.truth_file, args.bank)
        if args.aggregate:
            from penny_eval_g521 import report
            print(report.markdown_table(report.load_results(args.aggregate.split(","))))
            return
        if not args.model and not args.dump_truth:
            sys.exit("--model is required")
        _gate(args)
        asyncio.run(run(args))
    except QuestionBankError as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
