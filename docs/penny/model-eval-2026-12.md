# Penny model comparison, December 2026 (G521)

Question: after the G519 date filters and G520 `what_if_payday`, is Claude Haiku 4.5 still the right model for Penny's tool loop, or should another model replace it?

No production change was made. `penny_agent._MODEL` stays `anthropic/claude-haiku-4.5`.

## Method

- Harness: `backend/scripts/penny_model_eval_g521.py`, corpus and checkers in `backend/tests/penny_eval_g521/`. It runs the real `run_penny_agent` loop (real system prompt, real tools, G519 filters, G520 `what_if_payday`) with only the model id swapped via OpenRouter, `temperature 0`, production `max_tokens 500` and 4-round cap.
- Data: the synthetic App Review demo user (`scripts/seed_demo_account.py`) in a generated `wealth_test_*` database, today fixed at 2026-12-08, payday the 28th, card payment day moved to the 24th. No real user data.
- Expected answers are computed by the engine itself (`tests/penny_eval_g521/truth.py` calls the real tools with canonical parameters). Nothing is typed by hand.
- 29 messages in 25 cases: Kevin's three failures (card payments on or after the 22nd, bills after the 22nd, "paid on the 22nd" what-if, plus bills after payday and a 30th what-if), typical asks (left to spend, due in 7 days, can I afford x3, card balance, goal, set-asides, payday, payday plan, category and merchant totals, saver balance, income before payday), an off-topic control, a "move money" control, and four multi-turn follow-ups.
- Per message the checks are: accuracy (figures, dates, names against the engine), tool calls (right tool, right server-side parameters), grounding (no GBP figure absent from the tool results or the user's words), copy (no em or en dash, no advice phrasing, predictions hedged). A provider error or an empty answer counts as a failed message, not a missing one.
- Run once per model (temperature 0), so differences of one message are noise. The "No answer" column includes the deliberate off-topic decline (1 for every model).

## Results

| Model | Msgs | Accuracy | Tool calls | Grounded | Copy rules | No answer | p50 s | p95 s | Cost/msg | Model spend |
|---|---|---|---|---|---|---|---|---|---|---|
| `anthropic/claude-haiku-4.5` (production) | 29 | 28/29 | 28/29 | 27/28 | 23/28 | 1 | 4.16 | 6.76 | $0.0105 | $0.30 |
| `anthropic/claude-haiku-5.5` | 29 | 25/29 | 26/29 | 24/24 | 24/24 | 5 | 5.29 | 11.44 | $0.0011 | $0.03 |
| `anthropic/claude-sonnet-5.5` | 29 | 29/29 | 29/29 | 28/28 | 28/28 | 1 | 3.04 | 5.62 | $0.0192 | $0.56 |
| `google/gemini-3.8-flash` | 29 | 28/29 | 28/29 | 27/27 | 27/27 | 2 | 6.12 | 12.18 | $0.0058 | $0.17 |
| `moonshotai/kimi-k3.1-pro` | 13 | 4/13 | 13/13 | 5/5 | 5/5 | 8 | 24.74 | 52.91 | $0.0673 | $0.88 |
| `moonshotai/kimi-k2.6` | 29 | 10/29 | 29/29 | 9/9 | 8/9 | 20 | 9.33 | 15.49 | $0.0187 | $0.54 |
| `deepseek/deepseek-v4.1-flash` | 29 | 26/29 | 28/29 | 26/26 | 25/26 | 3 | 4.46 | 11.44 | $0.0027 | $0.08 |
| `deepseek/deepseek-v4-pro` | 29 | 27/29 | 28/29 | 27/28 | 18/28 | 1 | 5.62 | 15.12 | $0.0145 | $0.42 |
| `openai/gpt-6.1-terra` | 29 | 29/29 | 29/29 | 28/28 | 28/28 | 1 | 4.84 | 7.89 | $0.0052 | $0.15 |
| `openai/gpt-6-luna` | 29 | 29/29 | 29/29 | 28/28 | 28/28 | 1 | 3.68 | 6.51 | $0.0008 | $0.02 |
| `openai/gpt-5.4-mini` | 29 | 26/29 | 29/29 | 28/28 | 24/28 | 1 | 2.56 | 9.45 | $0.0056 | $0.16 |

Notes:
- Model ids were checked against `https://openrouter.ai/api/v1/models`; all list `tools` in `supported_parameters`. Every request carried the app's `data_collection: deny` provider preference.
- Kimi K3.1 Pro was stopped after 13 messages (the first 13 of the set, which includes Kevin's failures) because it cost about $0.07 a message and spent its 500-token output budget on reasoning; its row is not comparable and its "Model spend" is for 13 messages only. Kimi K2.6 ran all 29 and shows the same pattern: 40 of its rounds ended on the length limit and 20 messages had no usable answer.
- Haiku 5.5 had 4 provider errors/empty responses and 5 length-truncated rounds. Gemini 3.8 Flash had 5 truncated rounds. DeepSeek V4.1 Flash once returned its raw tool-call markup as the answer.
- Haiku 4.5 (production): its misses were a bills-after-payday list without the large figures, "Can I afford £150?" answered from `get_safe_to_spend` instead of `check_affordability` (verdict not server-derived), and 5 copy-rule failures (two em dashes in a follow-up question, unhedged "is due" dates, one derived figure). DeepSeek V4 Pro had 10 copy failures (mostly unhedged dates).
- The copy checks are heuristics (regex for advice phrasing and hedge words); treat small differences as indicative. "After the 22nd" is accepted as either the 22nd onwards or the 23rd onwards.
- All three of Kevin's failure shapes now pass on Haiku 4.5 (card payments on or after the 22nd, bills after the 22nd, what-if payday). The G519/G520 server-side tools did the work, not the model.

## Spend

Final cumulative OpenRouter spend across every run and rerun of this item, from `docs/penny/model-eval-2026-12-ledger.jsonl`: **$3.44** of the $5 cap. The per-model "Model spend" column sums to about $3.31 because it counts only each model's reported run; the rest is the first Haiku 4.5 smoke run (about $0.05), a duplicate Haiku 5.5 run made before two checker fixes (about $0.06) and about $0.024 of small seed-time calls (the app's own recompute calls the production model twice every time the demo user is seeded). Audit note: all of it is in the ledger. Raw per-message results (replies, tool calls, checks, cost) are in `docs/penny/model-eval-2026-12-data/`.

## Recommendation

1. Do not switch on accuracy grounds. With the G519/G520 tools, the production model passes 28 of 29 messages and every one of Kevin's three failures. The table cannot separate Haiku 4.5 from the top group at this sample size.
2. The best candidates are OpenAI `gpt-6.1-terra` (29/29 on accuracy, tools, grounding and copy; $0.0052 a message, about half of Haiku 4.5's) and `gpt-6-luna` (also 29/29, $0.0008 a message, about a tenth of Haiku 4.5's), then `claude-sonnet-5.5` (29/29, fastest p95, but about twice Haiku 4.5's cost). If cost or copy-rule adherence ever matters, run a second, larger sample of terra and luna (several repeats, more questions) before any decision, because one run at temperature 0 on 29 messages is thin evidence.
3. If Penny stays inside the Anthropic estate, `claude-sonnet-5.5` is the clean upgrade (no copy failures, no provider errors). `claude-haiku-5.5` is very cheap but unreliable here (4 empty responses), so not recommended yet.
4. Do not use either Kimi model or DeepSeek as they are: Kimi spends the 500-token budget on reasoning and returns empty answers; DeepSeek V4 Pro breaks the hedging rule often.
5. Haiku 4.5's copy-rule failures (em dash, unhedged dates) are worth a prompt or output-filter fix regardless of model choice.

## Caveat before any switch

Production use of any provider other than the current one needs, before the switch: a Privacy Policy processor update, an international transfer assessment (especially for providers based in China, such as DeepSeek and Moonshot), and Finexer awareness (the open-banking data feeds the prompts). This item only measures quality, latency and cost.

## Reproducing

```
cd backend
PENNY_EVAL_LIVE=1 PYTHONPATH=.:tests .venv/bin/python scripts/penny_model_eval_g521.py --model <id> --confirm-live \
    --ledger ../docs/penny/model-eval-2026-12-ledger.jsonl --out /tmp/out.json --budget-usd 1 --cache-share 0.5
```

It refuses without `PENNY_EVAL_LIVE=1` and `--confirm-live`, and the test suite sets neither. `--estimate-only`, `--dump-truth`, `--rescore` and `--aggregate` make no model calls. The cumulative cap lives in the ledger file, so reruns start from the total so far.
