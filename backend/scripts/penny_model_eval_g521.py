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
    --validate-bank docs/penny/question-bank/claude-g522.json   (G522, no model calls)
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


async def run(args):
    from penny_eval_g521 import cases as eval_cases, checks, ledger as ledger_mod, truth as truth_mod
    from penny_eval.history import production_history

    from penny_eval_g521 import bank_checks
    info = models_info(args.model) if args.model else None
    supported = (info or {}).get("supported_parameters") or []
    bank_mode = bool(args.bank)
    if bank_mode:  # G524: the full question banks instead of the 25 G521 cases
        all_cases = [c for p in args.bank.split(",") for c in bank_checks.bank_cases(p)]
    else:
        all_cases = eval_cases.CASES
    cases = select_cases(all_cases, args.only, args.max_turns, args.tag)
    n_msgs = sum(len(c["turns"]) for c in cases)
    led = ledger_mod.Ledger(args.ledger, args.cap_usd)
    lock = None
    if bank_mode and args.out and not args.estimate_only:  # one writer per result file, so two runs never pay for the same messages twice
        lock = Path(str(args.out) + ".lock")
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            sys.exit(f"REFUSED: {lock} exists, so another run owns {args.out}. Remove the lock only if no run is using it.")
    p_in = p_out = worst = 0.0
    if args.model:
        p_in, p_out = prices(info)
        exp, worst = expected_message(p_in, p_out, args.cache_share), worst_case_message(p_in, p_out)
        if args.est_per_message:  # G524: the measured G521 cost per message, tighter than the generic formula
            exp = args.est_per_message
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
            keys = sorted({t["truth"] for c in cases for t in c["turns"]})
            dumped = {}
            for k in keys:
                dumped[k] = await truth_mod.resolve(uid, k, real, FIXED_TODAY)
                print("TRUTH", k, json.dumps(dumped[k], default=str, ensure_ascii=False))
            if args.truth_out:
                Path(args.truth_out).write_text(json.dumps(dumped, indent=1, ensure_ascii=False, default=str))
            return

        done_keys = set()
        tool_facts, truth_cache = {}, {}
        if args.resume and args.out and Path(args.out).exists():
            saved = json.loads(Path(args.out).read_text())
            prior = saved["messages"]
            done_keys = {(m.get("bank"), m["case"], m["turn"]) for m in prior}
            msgs_out.extend(prior)
            tool_facts = saved.get("tool_facts") or {}
            print(f"RESUME: {len(prior)} messages already in {args.out}")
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
            if bank_mode and all((case["bank"], case["id"], i) in done_keys for i in range(len(case["turns"]))):
                continue
            for i, turn in enumerate(case["turns"]):
                led.check_can_spend(worst)  # raises CapReached before any call that could pass the cap
                if running + worst > args.budget_usd:
                    print(f"STOPPED: this invocation's budget ${args.budget_usd:.2f} would be passed")
                    raise SystemExit(0)
                if bank_mode:
                    for k in sorted(bank_checks.turn_truth_keys(turn["t"])):
                        if k not in truth_cache:  # read-only engine facts on a fixed fixture: resolve each key once per run
                            truth_cache[k] = await truth_mod.resolve(uid, k, real, FIXED_TODAY)
                    truth = {k: truth_cache[k] for k in sorted(bank_checks.turn_truth_keys(turn["t"]))}
                    for tool, params in bank_checks.turn_tool_specs(turn["t"]):
                        key = bank_checks.tool_fact_key(tool, params)
                        if key not in tool_facts:
                            tool_facts[key] = await real(uid, tool, dict(params))
                    turn_checks = bank_checks.build_checks(case["q"], turn["t"], truth, tool_facts, case["custom"], case["answerable"], case["must_not"])
                else:
                    truth = await truth_mod.resolve(uid, turn["truth"], real, FIXED_TODAY)
                    turn_checks = eval_cases.live_checks(turn, truth)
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
                           "results": list(state["results"]), "thread_text": "\n".join(thread + [turn["user"]]), "declined": result is None,
                           "proposal": bool(result and result.get("proposal"))}
                led.record(args.model, case["id"], i, cost, estimated=est)  # record the spend first: scoring must never lose a paid message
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
                       "truth": truth, "results": state["results"], "thread_text": outcome["thread_text"], "proposal": outcome["proposal"]}
                if bank_mode:
                    rec.update(category=case["category"], answerable=case["answerable"], custom=case["custom"], bank=case["bank"])
                msgs_out.append(rec)
                if len(msgs_out) >= 3 and all(m["provider_error"] for m in msgs_out[-3:]):
                    print("STOPPED: three provider errors in a row, this model is not usable here")
                    raise SystemExit(0)
                bad = [c["name"] for c in rows if c["passed"] is False]
                print(f"{case['id']}#{i} tools={outcome['tools']} rounds={len(new)} {rec['latency_s']}s ${cost:.4f} fail={bad} ledger=${led.total:.4f}", flush=True)
                convo.append({"role": "user", "content": turn["user"]})
                convo.append({"role": "assistant", "content": (result or {}).get("reply") or reply})
                thread.extend([turn["user"], reply])
            if bank_mode and args.out:  # save after every case so a stop or crash loses nothing
                Path(args.out).parent.mkdir(parents=True, exist_ok=True)
                Path(args.out).write_text(json.dumps({"model": args.model, "messages": msgs_out, "tool_facts": tool_facts},
                                                     indent=1, ensure_ascii=False, default=str))
    finally:
        if msgs_out and args.out and bank_mode:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps({"model": args.model, "messages": msgs_out, "tool_facts": tool_facts},
                                                 indent=1, ensure_ascii=False, default=str))
        elif msgs_out and args.out:
            from penny_eval_g521 import report
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps({"model": args.model, "messages": msgs_out, "summary": report.summarise(args.model, msgs_out)},
                                                 indent=1, ensure_ascii=False, default=str))
        await guarded_drop_database(db.client, live._SCRATCH_DB)
        print(f"LEDGER total ${led.total:.4f} of ${led.cap:.2f}")
        if lock is not None:
            lock.unlink(missing_ok=True)


def rescore(paths, truth_file=None):
    """Re-apply the CURRENT checks to saved replies, tool calls, tool results and engine truth. No model calls, no DB."""
    from penny_eval_g521 import cases as eval_cases, checks, report
    by_id = {c["id"]: c for c in eval_cases.CASES}
    fresh = json.loads(Path(truth_file).read_text()) if truth_file else {}
    for p in paths:
        d = json.loads(Path(p).read_text())
        for m in d["messages"]:
            turn = by_id[m["case"]]["turns"][m["turn"]]
            outcome = {"reply": m["reply"], "answered": m["answered"], "tools": m["tools"], "calls": [tuple(c) for c in m["calls"]],
                       "results": m["results"], "thread_text": m["thread_text"], "declined": m["declined"]}
            m["checks"] = checks.score_turn(eval_cases.live_checks(turn, {**fresh.get(turn["truth"], {}), **m["truth"]}), outcome)
        d["summary"] = report.summarise(d["model"], d["messages"])
        Path(p).write_text(json.dumps(d, indent=1, ensure_ascii=False, default=str))
        print("RESCORED", p, d["summary"]["accuracy"], d["summary"]["tools"])


def rescore_bank(paths, bank_paths):
    """G524: re-apply the CURRENT bank checks to saved replies, tool calls and results. No model calls, no DB."""
    from penny_eval_g521 import bank_checks, checks
    cases = {(c["bank"], c["id"]): c for p in bank_paths for c in bank_checks.bank_cases(p)}
    for p in paths:
        d = json.loads(Path(p).read_text())
        facts = d.get("tool_facts") or {}
        for m in d["messages"]:
            case = cases[(m["bank"], m["case"])]
            outcome = {"reply": m["reply"], "answered": m["answered"], "tools": m["tools"], "calls": [tuple(c) for c in m["calls"]],
                       "results": m["results"], "thread_text": m["thread_text"], "declined": m["declined"], "proposal": m.get("proposal", False)}
            built = bank_checks.build_checks(case["q"], case["turns"][m["turn"]]["t"], m["truth"], facts, case["custom"], case["answerable"], case["must_not"])
            m["checks"] = checks.score_turn(built, outcome)
        Path(p).write_text(json.dumps(d, indent=1, ensure_ascii=False, default=str))
        print("RESCORED", p, len(d["messages"]))


def validate_bank_file(path):
    """G522: load a question bank and validate it against the live tool schemas. Offline."""
    from collections import Counter
    from penny_eval_g521 import bank
    from app.services import penny_tools
    b = bank.load_bank(path)
    errs = bank.validate_bank(b, list(penny_tools.TOOL_SCHEMAS) + list(penny_tools.PROPOSE_TOOL_SCHEMAS))
    qs = b.get("questions") or []
    print(f"{len(qs)} questions", dict(Counter(q["category"] for q in qs)), "gaps:", sum(not q["answerable_today"] for q in qs))
    for e in errs:
        print("ERROR", e)
    sys.exit(1 if errs else 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default=None, help="G524: comma-separated question-bank JSON files to run instead of the G521 cases")
    ap.add_argument("--rescore-bank", default=None, help="G524: comma-separated bank result files to re-score with the current checks (needs --bank)")
    ap.add_argument("--bank-report", default=None, help="G524: comma-separated bank result files; prints the markdown tables, no model calls")
    ap.add_argument("--est-per-message", type=float, default=None, help="G524: expected USD per message from a measured run (replaces the generic estimate)")
    ap.add_argument("--resume", action="store_true", help="G524: skip messages already saved in --out")
    ap.add_argument("--cap-usd", type=float, default=5.0, help="cumulative cap for the ledger file (G521 5, G524 15)")
    ap.add_argument("--rescore", default=None, help="comma-separated result files to re-score with the current checks (no model calls)")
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
    ap.add_argument("--validate-bank", default=None, help="G522: validate a question bank JSON (no model calls, no DB), print the count per category")
    args = ap.parse_args()
    if args.validate_bank:
        return validate_bank_file(args.validate_bank)
    if args.rescore_bank:
        return rescore_bank(args.rescore_bank.split(","), args.bank.split(","))
    if args.bank_report:
        from penny_eval_g521 import bank_report
        print(bank_report.markdown(bank_report.load(args.bank_report.split(","))))
        return
    if args.rescore:
        return rescore(args.rescore.split(","), args.truth_file)
    if args.aggregate:
        from penny_eval_g521 import report
        print(report.markdown_table(report.load_results(args.aggregate.split(","))))
        return
    if not args.model and not args.dump_truth:
        sys.exit("--model is required")
    _gate(args)
    if args.dump_truth and not args.model:
        args.model = None
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
