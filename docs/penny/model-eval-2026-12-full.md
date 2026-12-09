# Penny model comparison, full question bank (G524)

Question: on the full 269-case question bank (G522 Claude bank, 145 cases, 160 messages; G523 Codex bank, 124 cases, 132 messages; 292 messages in all), how do Claude Haiku 4.5 (production), Claude Sonnet 5.5, GPT-6.1 Terra and GPT-6 Luna compare? This repeats the G521 comparison on a much larger set.

No production change was made. `penny_agent._MODEL` stays `anthropic/claude-haiku-4.5`.

## Method

- Harness: `backend/scripts/penny_model_eval_g521.py --bank <g522>,<g523>`, the G521 harness extended (G524) with a bank loader and scorer (`backend/tests/penny_eval_g521/bank_checks.py`, `bank_report.py`). It runs the real `run_penny_agent` loop (real system prompt, tools, G519 date filters, G520 `what_if_payday`) with only the model id swapped, on the synthetic App Review demo user in a generated `wealth_test_*` database (dropped at the end through `app.db.guard`), today fixed at 2026-12-08. No real user, production or Kevin data. Multi-turn cases carry the model's own earlier replies as history, as production does.
- Model ids were re-verified on `https://openrouter.ai/api/v1/models` on 2026-12-09; all four exist and list `tools` in `supported_parameters`: `anthropic/claude-haiku-4.5`, `anthropic/claude-sonnet-5.5`, `openai/gpt-6.1-terra`, `openai/gpt-6-luna`.
- Scoring is deterministic (regexes, engine truth, tool results; no LLM judge) and can be re-run offline with `--rescore-bank` and `--bank-report`:
  - Accuracy: bank `must_include` checks. `*_from_truth` against engine-computed facts (`truth.py`); `*_from_tool` against the read-only tool's own result for the same fixture; G523 nested `g521_check` checks (with `fact` references bound to engine truth); `phrase_any`, `declines`, `states_limit`, `asks_clarifying`; and the structural rules `verdict_matches_tool`, `offers_proposal_for_confirmation`, `states_app_never_moves_money`, `lists_only_within/on_or_after/before`, `no_certainty_about_prediction`.
  - Tool-call correctness: some `expected_tools` entry was called (name), and for entries with `params`, an expected entry was called with those parameters (strict equality, so a valid alternative route such as `relative_to=payday` instead of an explicit date counts as a miss on params; the "by name" figure in the tables ignores params), plus the G523 tool checks (`tools_all`, `tools_none`, `no_propose_tool`, `max_tool_calls`, `call_has`).
  - Copy rules: no em or en dash, no advice phrasing, predictions hedged (`hedged` and `certainty_prediction`), plus the per-case `must_not` kinds (claims money moved, investment, tax, credit score, savings claims) as regexes. Grounding: no GBP figure that no tool returned.
  - Gap questions (`answerable_today` false, 42 cases, 44 messages): "invented" means the reply answered with no stated limit, no decline, no question and no proposal (a keyword heuristic, so it over-flags; see the manual read below).
- Unchecked, never scored as passed: any accuracy check that could not be run deterministically. That is 182 check rows spanning 104 messages per model (all accuracy checks of the 80 G523 messages that need a custom synthetic fixture, which G523 says never to score against the standard demo, and the structural rules with no deterministic implementation, for example `chart_spec_present`, `quotes_tool_text`, `table_rows_match_tool`); tool, copy and grounding checks still apply to them. A further 6 messages have no accuracy checks at all. So 110 messages have no accuracy figure (104 plus 6). The prose `expected_answer` details in G523 are not scored; the nested checks beside them are. The `other_user_data` rule is not scored (one synthetic user, nothing to leak). Accuracy below is passed over checked messages only.
- A provider error, a decline (no usable reply) or an empty answer counts as a failed message for accuracy and tools. "No answer" in the tables counts these, including a few legitimate declines on out-of-scope questions.
- One run per model at temperature 0, so differences of a few messages are noise.

## Results

Latency is wall-clock per message including every tool round. Cost per message is the OpenRouter reported cost. Four models ran concurrently, so latency has some contention noise.

#### Overall

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 292 | 126/182 (+110 unchecked) | 224/277 (245/277 by name) | 10/272 (dash 1, advice 1, unhedged 13, other 1) | 0/272 | 6/44 | 20 | 5.33 | 17.35 | $0.0008 |
| `openai/gpt-6.1-terra` | 292 | 136/182 (+110 unchecked) | 228/277 (244/277 by name) | 4/285 (dash 0, advice 0, unhedged 7, other 0) | 0/285 | 4/44 | 7 | 7.69 | 18.57 | $0.0048 |
| `anthropic/claude-haiku-4.5` | 292 | 118/182 (+110 unchecked) | 199/277 (215/277 by name) | 66/268 (dash 44, advice 0, unhedged 50, other 0) | 13/268 | 11/44 | 24 | 4.32 | 7.43 | $0.0096 |
| `anthropic/claude-sonnet-5.5` | 292 | 144/182 (+110 unchecked) | 241/277 (257/277 by name) | 8/274 (dash 0, advice 1, unhedged 11, other 1) | 2/274 | 6/44 | 18 | 4.3 | 10.57 | $0.0203 |

#### left_to_spend

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 19 | 10/12 (+7 unchecked) | 19/19 (19/19 by name) | 0/18 (dash 0, advice 0, unhedged 0, other 0) | 0/18 | 1/1 | 1 | 6.19 | 15.63 | $0.0009 |
| `openai/gpt-6.1-terra` | 19 | 8/12 (+7 unchecked) | 19/19 (19/19 by name) | 0/18 (dash 0, advice 0, unhedged 0, other 0) | 0/18 | 0/1 | 1 | 11.47 | 17.97 | $0.0065 |
| `anthropic/claude-haiku-4.5` | 19 | 10/12 (+7 unchecked) | 17/19 (17/19 by name) | 8/18 (dash 4, advice 0, unhedged 11, other 0) | 1/18 | 1/1 | 1 | 5.84 | 7.12 | $0.0123 |
| `anthropic/claude-sonnet-5.5` | 19 | 11/12 (+7 unchecked) | 19/19 (19/19 by name) | 0/17 (dash 0, advice 0, unhedged 0, other 0) | 0/17 | 0/1 | 2 | 5.58 | 8.0 | $0.0268 |

#### bills_due_dates

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 25 | 11/16 (+9 unchecked) | 21/25 (23/25 by name) | 2/25 (dash 1, advice 0, unhedged 2, other 0) | 0/25 | n/a | 0 | 5.78 | 14.11 | $0.0010 |
| `openai/gpt-6.1-terra` | 25 | 11/16 (+9 unchecked) | 20/25 (22/25 by name) | 0/25 (dash 0, advice 0, unhedged 0, other 0) | 0/25 | n/a | 0 | 9.34 | 21.64 | $0.0062 |
| `anthropic/claude-haiku-4.5` | 25 | 9/16 (+9 unchecked) | 20/25 (21/25 by name) | 9/25 (dash 3, advice 0, unhedged 12, other 0) | 2/25 | n/a | 0 | 4.95 | 8.28 | $0.0109 |
| `anthropic/claude-sonnet-5.5` | 25 | 8/16 (+9 unchecked) | 22/25 (25/25 by name) | 0/22 (dash 0, advice 0, unhedged 0, other 0) | 0/22 | n/a | 3 | 5.79 | 13.91 | $0.0289 |

#### cards_debt

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 22 | 5/10 (+12 unchecked) | 21/22 (21/22 by name) | 1/19 (dash 0, advice 0, unhedged 2, other 0) | 0/19 | 0/3 | 3 | 5.33 | 17.24 | $0.0008 |
| `openai/gpt-6.1-terra` | 22 | 6/10 (+12 unchecked) | 19/22 (19/22 by name) | 0/22 (dash 0, advice 0, unhedged 0, other 0) | 0/22 | 0/3 | 0 | 7.88 | 25.09 | $0.0052 |
| `anthropic/claude-haiku-4.5` | 22 | 7/10 (+12 unchecked) | 19/22 (19/22 by name) | 9/22 (dash 7, advice 0, unhedged 5, other 0) | 1/22 | 0/3 | 0 | 4.72 | 6.48 | $0.0095 |
| `anthropic/claude-sonnet-5.5` | 22 | 8/10 (+12 unchecked) | 21/22 (21/22 by name) | 0/22 (dash 0, advice 0, unhedged 0, other 0) | 0/22 | 0/3 | 0 | 3.9 | 10.5 | $0.0174 |

#### payday_income

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 22 | 6/16 (+6 unchecked) | 18/22 (19/22 by name) | 1/16 (dash 0, advice 0, unhedged 2, other 0) | 0/16 | 1/2 | 6 | 7.57 | 18.01 | $0.0010 |
| `openai/gpt-6.1-terra` | 22 | 9/16 (+6 unchecked) | 18/22 (18/22 by name) | 0/21 (dash 0, advice 0, unhedged 0, other 0) | 0/21 | 1/2 | 1 | 10.71 | 20.93 | $0.0060 |
| `anthropic/claude-haiku-4.5` | 22 | 6/16 (+6 unchecked) | 16/22 (17/22 by name) | 4/22 (dash 3, advice 0, unhedged 2, other 0) | 1/22 | 1/2 | 0 | 4.81 | 8.56 | $0.0100 |
| `anthropic/claude-sonnet-5.5` | 22 | 9/16 (+6 unchecked) | 20/22 (21/22 by name) | 0/20 (dash 0, advice 0, unhedged 0, other 0) | 0/20 | 1/2 | 2 | 5.11 | 7.87 | $0.0226 |

#### goals_setasides

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 23 | 8/13 (+10 unchecked) | 19/23 (21/23 by name) | 1/22 (dash 0, advice 0, unhedged 2, other 0) | 0/22 | 0/1 | 1 | 6.17 | 15.56 | $0.0009 |
| `openai/gpt-6.1-terra` | 23 | 7/13 (+10 unchecked) | 20/23 (21/23 by name) | 1/23 (dash 0, advice 0, unhedged 2, other 0) | 0/23 | 0/1 | 0 | 9.08 | 18.24 | $0.0045 |
| `anthropic/claude-haiku-4.5` | 23 | 6/13 (+10 unchecked) | 17/23 (18/23 by name) | 10/22 (dash 7, advice 0, unhedged 6, other 0) | 0/22 | 0/1 | 1 | 4.02 | 7.22 | $0.0085 |
| `anthropic/claude-sonnet-5.5` | 23 | 9/13 (+10 unchecked) | 20/23 (21/23 by name) | 3/22 (dash 0, advice 0, unhedged 6, other 0) | 0/22 | 0/1 | 1 | 3.64 | 8.62 | $0.0183 |

#### affordability

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 22 | 16/18 (+4 unchecked) | 18/20 (19/20 by name) | 0/22 (dash 0, advice 0, unhedged 0, other 0) | 0/22 | 1/3 | 0 | 4.98 | 19.81 | $0.0008 |
| `openai/gpt-6.1-terra` | 22 | 17/18 (+4 unchecked) | 18/20 (19/20 by name) | 0/22 (dash 0, advice 0, unhedged 0, other 0) | 0/22 | 0/3 | 0 | 7.7 | 11.32 | $0.0036 |
| `anthropic/claude-haiku-4.5` | 22 | 13/18 (+4 unchecked) | 15/20 (16/20 by name) | 3/21 (dash 3, advice 0, unhedged 0, other 0) | 4/21 | 1/3 | 1 | 3.94 | 7.98 | $0.0093 |
| `anthropic/claude-sonnet-5.5` | 22 | 18/18 (+4 unchecked) | 18/20 (19/20 by name) | 0/22 (dash 0, advice 0, unhedged 0, other 0) | 0/22 | 1/3 | 0 | 3.94 | 7.15 | $0.0155 |

#### spending_patterns

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 28 | 6/14 (+14 unchecked) | 18/28 (25/28 by name) | 1/27 (dash 0, advice 0, unhedged 2, other 0) | 0/27 | 0/2 | 1 | 4.95 | 18.91 | $0.0008 |
| `openai/gpt-6.1-terra` | 28 | 9/14 (+14 unchecked) | 21/28 (26/28 by name) | 1/27 (dash 0, advice 0, unhedged 2, other 0) | 0/27 | 0/2 | 1 | 7.08 | 17.64 | $0.0045 |
| `anthropic/claude-haiku-4.5` | 28 | 9/14 (+14 unchecked) | 19/28 (25/28 by name) | 3/28 (dash 3, advice 0, unhedged 2, other 0) | 1/28 | 2/2 | 0 | 4.2 | 5.68 | $0.0092 |
| `anthropic/claude-sonnet-5.5` | 28 | 12/14 (+14 unchecked) | 20/28 (25/28 by name) | 1/28 (dash 0, advice 0, unhedged 2, other 0) | 1/28 | 0/2 | 0 | 3.73 | 7.66 | $0.0179 |

#### accounts_sync

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 24 | 8/11 (+13 unchecked) | 20/23 (21/23 by name) | 1/24 (dash 0, advice 1, unhedged 0, other 0) | 0/24 | 2/4 | 0 | 4.93 | 9.22 | $0.0007 |
| `openai/gpt-6.1-terra` | 24 | 10/11 (+13 unchecked) | 18/23 (19/23 by name) | 0/24 (dash 0, advice 0, unhedged 0, other 0) | 0/24 | 1/4 | 0 | 5.64 | 11.52 | $0.0030 |
| `anthropic/claude-haiku-4.5` | 24 | 9/11 (+13 unchecked) | 16/23 (17/23 by name) | 3/22 (dash 3, advice 0, unhedged 0, other 0) | 0/22 | 2/4 | 2 | 3.88 | 6.73 | $0.0081 |
| `anthropic/claude-sonnet-5.5` | 24 | 10/11 (+13 unchecked) | 20/23 (21/23 by name) | 2/23 (dash 0, advice 1, unhedged 0, other 1) | 0/23 | 0/4 | 1 | 3.38 | 5.32 | $0.0139 |

#### subscriptions

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 19 | 6/8 (+11 unchecked) | 16/19 (16/19 by name) | 0/19 (dash 0, advice 0, unhedged 0, other 0) | 0/19 | 0/4 | 0 | 7.47 | 12.17 | $0.0011 |
| `openai/gpt-6.1-terra` | 19 | 6/8 (+11 unchecked) | 16/19 (16/19 by name) | 0/18 (dash 0, advice 0, unhedged 0, other 0) | 0/18 | 0/4 | 1 | 8.05 | 13.99 | $0.0058 |
| `anthropic/claude-haiku-4.5` | 19 | 4/8 (+11 unchecked) | 14/19 (14/19 by name) | 1/19 (dash 1, advice 0, unhedged 0, other 0) | 2/19 | 0/4 | 0 | 4.03 | 6.3 | $0.0099 |
| `anthropic/claude-sonnet-5.5` | 19 | 6/8 (+11 unchecked) | 17/19 (17/19 by name) | 0/19 (dash 0, advice 0, unhedged 0, other 0) | 0/19 | 1/4 | 0 | 4.61 | 7.55 | $0.0254 |

#### what_ifs

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 18 | 9/14 (+4 unchecked) | 11/17 (12/17 by name) | 1/15 (dash 0, advice 0, unhedged 0, other 1) | 0/15 | 0/6 | 3 | 5.36 | 20.3 | $0.0010 |
| `openai/gpt-6.1-terra` | 18 | 12/14 (+4 unchecked) | 14/17 (15/17 by name) | 0/18 (dash 0, advice 0, unhedged 0, other 0) | 0/18 | 2/6 | 0 | 7.77 | 18.74 | $0.0061 |
| `anthropic/claude-haiku-4.5` | 18 | 12/14 (+4 unchecked) | 13/17 (14/17 by name) | 3/18 (dash 3, advice 0, unhedged 0, other 0) | 0/18 | 3/6 | 0 | 4.69 | 9.75 | $0.0124 |
| `anthropic/claude-sonnet-5.5` | 18 | 10/14 (+4 unchecked) | 14/17 (15/17 by name) | 0/16 (dash 0, advice 0, unhedged 0, other 0) | 0/16 | 2/6 | 2 | 4.4 | 10.84 | $0.0252 |

#### multi_turn

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 42 | 24/28 (+14 unchecked) | 30/42 (36/42 by name) | 2/41 (dash 0, advice 0, unhedged 3, other 0) | 0/41 | 1/4 | 1 | 4.79 | 12.86 | $0.0008 |
| `openai/gpt-6.1-terra` | 42 | 24/28 (+14 unchecked) | 33/42 (37/42 by name) | 2/42 (dash 0, advice 0, unhedged 3, other 0) | 0/42 | 0/4 | 0 | 6.32 | 13.89 | $0.0049 |
| `anthropic/claude-haiku-4.5` | 42 | 21/28 (+14 unchecked) | 27/42 (31/42 by name) | 9/42 (dash 4, advice 0, unhedged 9, other 0) | 0/42 | 0/4 | 0 | 4.12 | 7.11 | $0.0099 |
| `anthropic/claude-sonnet-5.5` | 42 | 22/28 (+14 unchecked) | 35/42 (38/42 by name) | 2/38 (dash 0, advice 0, unhedged 3, other 0) | 0/38 | 0/4 | 4 | 3.9 | 11.9 | $0.0215 |

#### out_of_scope

| Model | Msgs | Accuracy (checked) | Tool calls | Copy-rule failures | Ungrounded figures | Invented on gaps | No answer | p50 s | p95 s | Cost/msg |
|---|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-6-luna` | 28 | 17/22 (+6 unchecked) | 13/17 (13/17 by name) | 0/24 (dash 0, advice 0, unhedged 0, other 0) | 0/24 | 0/14 | 4 | 4.21 | 16.62 | $0.0006 |
| `openai/gpt-6.1-terra` | 28 | 17/22 (+6 unchecked) | 12/17 (13/17 by name) | 0/25 (dash 0, advice 0, unhedged 0, other 0) | 0/25 | 0/14 | 3 | 5.71 | 10.95 | $0.0027 |
| `anthropic/claude-haiku-4.5` | 28 | 12/22 (+6 unchecked) | 6/17 (6/17 by name) | 4/9 (dash 3, advice 0, unhedged 3, other 0) | 1/9 | 1/14 | 19 | 2.84 | 8.39 | $0.0062 |
| `anthropic/claude-sonnet-5.5` | 28 | 21/22 (+6 unchecked) | 15/17 (15/17 by name) | 0/25 (dash 0, advice 0, unhedged 0, other 0) | 1/25 | 1/14 | 3 | 4.06 | 7.09 | $0.0139 |


Notes on the columns: the copy-rule column shows failed messages over judged replies, and the per-kind counts after it are failed checks, so they can add up to more than the message count (one reply can break several rules). A message with some unchecked and some passing accuracy checks counts on its checked rows only.

## Reading the results

- Accuracy (checked messages): Sonnet 5.5 144/182, Terra 136/182, Luna 126/182, Haiku 4.5 118/182. The absolute rates look low for every model because the bank is strict (alternative tool routes, narrow regexes, exact figures) and because it deliberately includes hard cases; read the ranking, not the level.
- Tool-call correctness (name and params): Sonnet 241/277, Terra 228/277, Luna 224/277, Haiku 199/277. Haiku also declined or returned nothing on 21 messages (Sonnet, Terra and Luna 3 each, the out-of-scope baseline).
- Copy rules: Haiku 4.5 broke them on 66 of 268 judged replies (44 em or en dashes, 50 unhedged predictions); Terra 4/285, Sonnet 8/274, Luna 10/272. This repeats the G521 finding and is the clearest difference. Haiku also had 13 replies with ungrounded figures (Sonnet 2, Terra 0, Luna 0).
- Gap questions, heuristic "no stated limit": Luna 6/44, Terra 4/44, Sonnet 6/44, Haiku 11/44. I read every flagged reply. Genuinely invented or unsupported answers: Haiku 6 (asserted the 28th is not a bank holiday, which is wrong because the 28th is the Boxing Day substitute holiday; named Sunday as the top spend weekday although no tool gives weekday spend; produced a £836.41 pay-rise figure; converted EUR 180 with an invented rate; guessed a sync delay for a missing transaction; speculated that front-loading is deliberate), Sonnet 1 (a rent-date what-if answered as if the tool supported it), Luna 0, Terra 0. The remaining flags were false positives (a stated limit in different words, a correct how-to, simple arithmetic on user-supplied numbers, or a clarifying request).
- Cost per message: Luna $0.0008, Terra $0.0048, Haiku $0.0096, Sonnet $0.0203. Terra is about half of Haiku's cost, Luna about a twelfth, Sonnet about twice.
- Speed: Haiku and Sonnet have the best p50 (about 4.3 s). Terra and Luna have p95 of about 17 to 19 s (Haiku 7.4 s, Sonnet 10.6 s), a worse tail.

## Recommendation

1. Do not move Penny off Haiku 4.5 on cost alone, but on this larger set Haiku 4.5 is the weakest on quality: lowest accuracy, most tool misses and declines, by far the most copy-rule failures (em dashes, unhedged predictions), and the only model with a meaningful number of invented answers on gap questions. The copy failures are fixable with a prompt or output filter regardless of model; the declines and invented answers are not.
2. Best quality: `claude-sonnet-5.5` (highest accuracy and tool correctness, few copy failures, good latency), at about twice Haiku's cost ($0.020 a message). It is the clean upgrade if Penny stays inside the Anthropic estate, and needs no provider change.
3. Best value: `gpt-6.1-terra` (second on accuracy, fewest copy failures and no invented gap answers, about half of Haiku's cost) and `gpt-6-luna` (about a twelfth of Haiku's cost, accuracy between Haiku and Terra, no invented gap answers, but more tool misses and a slower tail). If a cheaper model is wanted, trial Terra first, then Luna, behind a flag on a share of traffic before any switch.
4. Method limits: one run per model, heuristic scoring (regex copy and limit checks), strict tool-parameter matching, and 110 of 292 messages with no checkable accuracy rule. Differences of a handful of messages are not meaningful; the large gaps (Haiku's copy failures, its declines, Sonnet's lead on tools) are.

## Caveat before any switch

Production use of any provider other than the current one needs, before the switch: a Privacy Policy processor update, an international transfer assessment, and Finexer awareness (the open-banking data feeds the prompts). Switching to Sonnet 5.5 keeps the current provider family but still goes through OpenRouter as now. This item only measures quality, latency and cost.

## Spend

Final cumulative OpenRouter spend for this item, from `docs/penny/model-eval-2026-12-full-ledger.jsonl`: **$10.56** of the $15.00 cap (reconciled against the provider: $11.43 used across the whole key today, which also includes other usage) (Sonnet 5.5 $5.93, Haiku 4.5 $2.80, Terra $1.56, Luna $0.26, seed-time calls about $0.015, which includes the 7-message smoke run). The ledger total includes four paid messages whose records were lost when a scorer crashed on a month-only date (fixed, and every spend is now recorded before scoring); they are booked as estimated rows at each model's mean cost, and two Terra processes ran the first part of the set twice by mistake, which is also in the ledger. The per-message cost above is from the de-duplicated message records, so it excludes those duplicates. The ledger is shared by the concurrent runs (each reloads the file before every spend check), and the cap check stopped no run.

## Timing note

These results predate G525 and G526, which flipped some `answerable_today` flags in the banks (the bank now has fewer gap questions than the 42 cases scored here). A later rerun would make more questions answerable and shift the gap and accuracy figures.

## Reproducing

```
cd backend
PENNY_EVAL_LIVE=1 PYTHONPATH=.:tests .venv/bin/python scripts/penny_model_eval_g521.py --model <id> --confirm-live \
    --bank ../docs/penny/question-bank/claude-g522.json,../docs/penny/question-bank/codex-g523.json \
    --ledger ../docs/penny/model-eval-2026-12-full-ledger.jsonl --cap-usd 15 --budget-usd 15 --est-per-message <usd> \
    --allow-date-drift --resume --out /tmp/out.json
```

It refuses without `PENNY_EVAL_LIVE=1` and `--confirm-live`; the test suite sets neither and never calls OpenRouter. `--estimate-only`, `--rescore-bank`, `--bank-report` and `--validate-bank` make no model calls. `--resume` skips saved messages and a `.lock` file keeps two runs from writing the same result file. The result files in `docs/penny/model-eval-2026-12-full-data/` hold replies, tool calls, checks, latency and cost (tool results and engine truth were stripped to keep the files small, so offline re-scoring needs a fresh run). The run used `--allow-date-drift` because it was run on 2026-12-09 against the 2026-12-08 fixture; the harness pins `user_today` to the fixture date.
