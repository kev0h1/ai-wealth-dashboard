"""Can-I-afford-X quick-fire Q&A endpoint.

Ground-up loop-first rebuild, 2026-08-26 (see PENNY_TOOLS.md). Owner
decision, made the same day the original phased plan shipped: the first
live question asked of the phased build, "How can I improve my entertainment
spending", was captured by the deterministic ladder's category-synonym match
on "entertainment" and confidently answered with a current-period total, a
different question than the one asked, and the tool-calling loop that could
have actually reasoned about it was never even consulted (it only ran as a
fallback after the ladder had already had its turn). A route that answers
questions it wasn't built to understand is worse than a slower path that
reasons about them properly, so the ~4,900-line hand-built ladder (synonym
tables, per-domain handlers, per-screen vocabulary, follow-up-route
inheritance, the out-of-scope gate) is gone outright. What remains here is
a few deterministic short-circuits that cost the user nothing when they fire
(greeting, length/API-key gates) plus the tool-calling
agent loop (app.services.penny_agent) for everything else, with the
loop-failure/off-topic case falling back to a fixed refusal.

Deterministic fact-gathering still underlies every number Penny ever states —
it just now lives inside the engines the tool catalog
(app.services.penny_tools) calls, plus app.services.affordability for the
"can I afford X" arithmetic specifically, rather than inline in this router.
FCA doctrine, unchanged throughout: facts only, never "you should".
"""
import logging
import re
import statistics
import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pymongo import ReturnDocument

from app.core.auth import current_user
from app.core.config import OPENROUTER_API_KEY
from app.core.subscription import penny_allowance, upgrade_prompt
from app.core import timeutil
from app.db.collections import commitments_col, penny_proposals_col, preferences_col
from app.services import penny_conversations
from app.routers.analytics import get_cached_safe_to_spend
from app.services.affordability import _nothing_spare_line
from app.services.categories import get_category_kinds, is_discretionary
from app.services.penny_agent import run_penny_agent
from app.services.penny_tools import revoke_agent_consent
from app.services import goal_schedule
from app.services.penny_execution import consent_generation_query

# Same convention as app.routers.analytics (this module's own neighbour,
# already imported above): module-level stdlib logger, `.exception()` inside
# an except block so an outage is visible in `journalctl -u wealth-api`
# instead of silently swallowed behind a good-enough fallback reply.
logger = logging.getLogger(__name__)

# These live on card_terms documents, but Penny proposals deliberately carry
# only fields the user asked to change. Executors always re-read the current
# document and pass a complete body through the card-terms route so its
# replace-one persistence never drops this separate payment record.
_CARD_PAYMENT_FIELDS = (
    "statement_close_day",
    "payment_due_day",
    "payment_due_days_after_close",
    "payment_method",
    "payment_account_id",
    "fixed_payment_amount",
    "payment_match",
)

router = APIRouter(tags=["can-i"])

# House-style guardrail: extracted to app.services.copy_style so every
# surface phrasing LLM output shares exactly one em-dash/en-dash backstop
# (see that module's docstring for the full rationale). Kept as a thin
# local delegation, not a straight `from ... import house_style`, so this
# file's public behaviour (the name `_house_style` other code in this
# module already calls) stays byte-identical.
from app.services.copy_style import house_style as _house_style


def _fmt_gbp(amount: float, decimals: int = 0) -> str:
    """£ format matching the app-wide convention: a Unicode minus (−), never
    a hyphen, for negative money (see SpendHeader.tsx / SafeToSpendCard.tsx)."""
    amount = amount or 0.0
    return f"−£{abs(amount):,.{decimals}f}" if amount < 0 else f"£{amount:,.{decimals}f}"


def _card_growth_context(sts: dict) -> str | None:
    """Short card-balance fact that can sit beside the cash-led figure."""
    growth = float(sts.get("card_growth_total") or 0.0)
    if growth <= 0:
        return None
    if sts.get("card_growth_wording") == "cleared_monthly":
        raw_due = sts.get("card_growth_due_date")
        if raw_due:
            try:
                due = date.fromisoformat(str(raw_due)[:10]).strftime("%-d %b")
                return f"{_fmt_gbp(growth)} on cards, due around {due}"
            except ValueError:
                pass
    return f"{_fmt_gbp(growth)} added to card balances this pay period"


def _round5(value: float) -> int:
    """Round to the nearest £5 — the "round" figure the chip-seeding rules ask
    for, never a jagged pence amount in a tappable suggestion."""
    return int(round(value / 5.0)) * 5


# ── Greeting detection (deterministic, no LLM, no quota) ─────────────────────
# Owner feedback: "there should be some responses that can be answered
# without going to the llm" — a greeting is the clearest case. It is not an
# out-of-scope FINANCIAL question, it is not a question at all, so it must
# never reach the LLM, or the quota counter.
#
# Anchored on the WHOLE trimmed question (^...$, trailing punctuation/
# whitespace only) — never containment. "hey can I spend £20" must NOT match:
# the alternation below only ever consumes the greeting word(s) themselves,
# so anything left over ("can I spend £20") fails the trailing
# `[\s!.?]*$` and the whole anchored match fails, falling through to the
# length gate and the tool loop exactly as any other question would.
_GREETING_PHRASES = [
    r"hey(?:\s+there)?",
    r"hi(?:\s+there)?",
    r"hello(?:\s+there)?",
    r"hiya",
    r"yo",
    r"howdy",
    r"good\s+morning",
    r"good\s+afternoon",
    r"good\s+evening",
    r"what'?s\s+up",
    r"wassup",
    r"sup",
]
_GREETING_RE = re.compile(
    r"^(?:" + "|".join(_GREETING_PHRASES) + r")[\s!.?]*$",
    re.IGNORECASE,
)

# Fixed string, vary nothing — never LLM-authored, never drifts. Calm, not
# chirpy; invites a real money question rather than continuing the
# small-talk. No em-dash (house style).
_GREETING_REPLY = (
    "Hey. Ask me about your spending, your plans, or your tax, and I'll "
    "answer from your live numbers."
)


def _is_greeting(question: str) -> bool:
    """True when the question IS a greeting and nothing else — see
    _GREETING_RE's own comment for the anchoring rationale."""
    return bool(_GREETING_RE.match(question))


def _greeting_response() -> dict:
    """headline=None is deliberate, not an oversight: PennyConversation.tsx's
    `ask()` already has a branch for exactly this shape — `else if
    (res.headline) {...bold verdict...} else {...degraded: true...}` — a
    headline-less reply renders as plain body text in the existing bubble
    shell (the same branch a phrasing-call failure elsewhere in this app
    degrades to), so this reuses an existing render path rather than
    inventing a new one. No LLM call here: a greeting costs the user
    nothing."""
    return {
        "reply": _house_style(_GREETING_REPLY),
        "headline": None,
        "facts": [],
        "explainer": False,
        "topic": None,
        "out_of_scope": False,
    }


# ── `screen` — a STRUCTURED ENUM, not free text — page-awareness ────────────
# The frontend sets this itself from its own route table (one of a fixed,
# closed set of tab names); the user never types it, and it can never carry
# a £ figure, a date, or an instruction. Handed straight to
# app.services.penny_agent.run_penny_agent as grounding for the model (see
# that module's `_build_user_content`) — this router itself makes no routing
# decision on it any more, it only validates the shape before passing it on.
_KNOWN_SCREENS = frozenset({
    # "upcoming" added B39 (2026-09-14) — PennySheetProvider.tsx's
    # `PennyAskContext["screen"]` union has carried this value since the
    # Upcoming/Planning split (see CLAUDE.md's surface map), but it was
    # never added here: every question asked from /upcoming was silently
    # losing its screen grounding (`_valid_screen` mapped it to None, so
    # neither `(Current screen: upcoming)` nor the out-of-scope screen hint
    # ever fired for that tab) — a real, pre-existing gap, not a hypothetical
    # one, and directly in scope for B39 since Upcoming is one of the three
    # screens that ticket names.
    "planning", "upcoming", "tax", "home", "spend", "insights", "grow", "debt", "accounts", "other",
})


def _valid_screen(raw) -> str | None:
    """Validate the optional `screen` field against the known, closed set the
    frontend's tab router actually uses. Anything else — missing, wrong
    type, a typo, a future/removed screen name — becomes None."""
    return raw if isinstance(raw, str) and raw in _KNOWN_SCREENS else None


# ── `view` (B39, 2026-09-14) — a STRUCTURED, DETERMINISTIC snapshot of what
# the user's current screen is actually rendering, replacing the old one-shot
# free-text `summary` (PennySheetProvider.tsx's `PennyAskContext.summary`,
# now removed) that only one screen ever set and only the first question of a
# thread ever received. Computed on the client by the same code that renders
# the figures (SafeToSpendCard.tsx / SpendPage.tsx / PlanningPage.tsx — see
# their own `setPennyScreenView` calls), sent on EVERY question while a
# thread is grounded to that screen, not just the first — see
# PennyConversation.tsx's `ask()`.
#
# Sanitised here, server-side, before it ever reaches the model: the
# frontend already caps size (`capView` in PennySheetProvider.tsx), but this
# endpoint is the actual trust boundary (client input, never trusted as-is),
# and belt-and-braces against a stale/compromised/future client build that
# stops capping correctly. Three jobs:
#  1. Shape — drop anything not in the fixed allow-list below, so a future
#     field added to the frontend type needs a matching change HERE before
#     it can reach a prompt (fails closed, not open).
#  2. Size — cap figure count and every string length, so this can never
#     become the "raw payload dump" the ticket explicitly warns against; a
#     client sending more just has the excess silently dropped.
#  3. Privacy — drop (not redact — the whole figure, label included) any
#     figure whose label or value looks like a sort code, UK account
#     number, or IBAN. Screens have no legitimate reason to publish one of
#     these into a view figure at all (see the same rule already enforced
#     for MCP's read tools, PENNY_TOOLS.md), so a match is treated as a
#     bug/attack, not a redaction candidate.
_VIEW_MAX_FIGURES = 6
_VIEW_ROUTE_MAX = 80
_VIEW_SCOPE_MAX = 100
_VIEW_VERDICT_MAX = 200
_VIEW_LABEL_MAX = 40
_VIEW_VALUE_MAX = 30
_VIEW_ASOF_MAX = 40
# Sort code (12-34-56), a bare 8-digit run (UK account number), or an
# IBAN-shaped token (2 letters, 2 digits, 4-30 alnum) — checked against BOTH
# label and value since either could carry one.
_VIEW_PII_RE = re.compile(
    r"\d{2}-\d{2}-\d{2}|(?<!\d)\d{8}(?!\d)|\b[A-Z]{2}\d{2}[A-Z0-9]{4,30}\b"
)


def _looks_like_pii(text: str) -> bool:
    return bool(_VIEW_PII_RE.search(text or ""))


def _sanitize_view(raw) -> dict | None:
    """Validate and cap the optional `view` field. Returns None on anything
    that isn't a well-formed dict (missing `route`, wrong types throughout)
    rather than raising — a malformed view degrades to "no view", the same
    graceful-degradation contract every other optional grounding field on
    this endpoint already has (`context`, `screen`)."""
    if not isinstance(raw, dict):
        return None
    route = raw.get("route")
    if not isinstance(route, str) or not route.strip():
        return None
    out: dict = {"route": route.strip()[:_VIEW_ROUTE_MAX]}

    scope = raw.get("scope")
    if isinstance(scope, str) and scope.strip():
        out["scope"] = scope.strip()[:_VIEW_SCOPE_MAX]

    verdict = raw.get("verdict")
    if isinstance(verdict, str) and verdict.strip() and not _looks_like_pii(verdict):
        out["verdict"] = verdict.strip()[:_VIEW_VERDICT_MAX]

    figures_out: list[dict] = []
    raw_figures = raw.get("figures")
    if isinstance(raw_figures, list):
        for item in raw_figures[:_VIEW_MAX_FIGURES]:
            if not isinstance(item, dict):
                continue
            label = item.get("label")
            value = item.get("value")
            if not isinstance(label, str) or not label.strip():
                continue
            if not isinstance(value, (str, int, float)):
                continue
            value_str = str(value).strip()
            if not value_str:
                continue
            if _looks_like_pii(label) or _looks_like_pii(value_str):
                continue
            figures_out.append({"label": label.strip()[:_VIEW_LABEL_MAX], "value": value_str[:_VIEW_VALUE_MAX]})
    out["figures"] = figures_out

    as_of = raw.get("asOf") or raw.get("as_of")
    if isinstance(as_of, str) and as_of.strip():
        out["asOf"] = as_of.strip()[:_VIEW_ASOF_MAX]

    return out


# ONE fixed sentence, appended to the out-of-scope refusal ONLY when
# `screen` is known — points a refused question at a page-explainer answer,
# still reachable via the loop's explain(topic) tool even though this
# router no longer routes to it directly.
_OUT_OF_SCOPE_SCREEN_HINT = " You can also ask what this page shows."


# G248: how many of the most recent turns the MODEL sees. Chat history stored
# server-side (app.services.penny_conversations, up to 30 turns) is for
# readability only; the model context stays this window to control cost.
MODEL_HISTORY_TURNS = 6


@router.post("/can-i")
async def can_i(body: dict, user: dict = Depends(current_user)):
    """G248: wraps the answer path so a question asked inside a stored Penny
    conversation (`conversation_id` in the body) is appended to it, question
    and reply text only. A full chat refuses before any model call."""
    raw_cid = body.get("conversation_id")
    cid = raw_cid if isinstance(raw_cid, str) and 0 < len(raw_cid) <= 64 else None
    uid = user["email"]
    if cid:
        state = await penny_conversations.conversation_state(uid, cid)
        if state and state["at_cap"]:
            raise HTTPException(409, detail={
                "code": "PENNY_CONVERSATION_FULL",
                "message": "This chat is full. Start a new chat to carry on.",
                "at_cap": True,
            })
    # G254: the previous answer's transaction ids ride on the stored chat so
    # "these" still resolves after the text window has moved on.
    last_result = await penny_conversations.latest_focus(uid, cid) if cid else None
    if last_result:
        result = await _can_i_answer(body, user, last_result=last_result)
    else:
        result = await _can_i_answer(body, user)
    new_last_result = None
    if isinstance(result, dict):
        result = dict(result)
        new_last_result = result.pop("_last_result", None)
    if cid and isinstance(result, dict):
        if result.get("retry"):
            # A failed turn is not stored: the user retries the same question.
            result["conversation"] = {"id": cid, "skipped": True}
        else:
            result["conversation"] = await _record_exchange(
                uid, cid, str(body.get("question") or ""), result, last_result=new_last_result,
            )
    return result


async def _record_exchange(uid: str, cid: str, question: str, result: dict, last_result: dict | None = None) -> dict:
    """Append the question and the reply text to the chat. Never raises: a
    storage failure must not turn a good answer into an error."""
    try:
        proposal = result.get("proposal") if isinstance(result.get("proposal"), dict) else None
        proposal_id = proposal.get("proposal_id") if proposal else None
        turns = [
            penny_conversations.clean_turn("user", question.strip()),
            penny_conversations.clean_turn("assistant", result.get("reply") or result.get("headline") or "", proposal_id,
                                           table=result.get("table"), chart=result.get("chart"),
                                           move_plan=result.get("move_plan"),
                                           last_result=last_result, proposal=proposal),
        ]
        stored = await penny_conversations.append_turns(uid, cid, turns)
        if proposal_id:
            await penny_conversations.link_proposal(uid, cid, proposal_id)
        return {"id": cid, **stored}
    except penny_conversations.ConversationNotFound:
        return {"id": cid, "missing": True}
    except penny_conversations.ConversationFull:
        return {"id": cid, "at_cap": True}
    except Exception:
        logger.exception("can_i: could not record the exchange for %s", uid)
        return {"id": cid, "error": True}


async def _can_i_answer(body: dict, user: dict, last_result: dict | None = None) -> dict:
    question = (body.get("question") or "").strip()

    # ── 1. Greeting short-circuit — deterministic, no LLM, no quota. Checked
    # BEFORE the length gate immediately below, on purpose: "Hi" is 2
    # characters and would otherwise trip the 3-500 400 error before ever
    # reaching _is_greeting, and a greeting is not a malformed question, it
    # isn't a question at all. Also checked before the OPENROUTER_API_KEY
    # guard below, since answering a greeting needs no LLM and so has no
    # dependency on that key being configured.
    if _is_greeting(question):
        return _greeting_response()

    # ── 2. Length gate and API-key guard — unchanged ─────────────────────
    if not (3 <= len(question) <= 500):
        raise HTTPException(400, "question must be 3-500 characters")
    if not OPENROUTER_API_KEY:
        raise HTTPException(500, "AI not configured")

    # ── 3. Context/screen/history validation — unchanged shape ──────────
    # `context` is a short client-supplied string describing what screen the
    # user was looking at when they asked ("£165 free, 4 days left") — LLM
    # grounding only, handed straight through to run_penny_agent.
    raw_context = body.get("context")
    context = raw_context if isinstance(raw_context, str) else ""
    screen = _valid_screen(body.get("screen"))
    # B39 — structured, per-question screen grounding. See `_sanitize_view`
    # above for the shape/size/privacy contract.
    view = _sanitize_view(body.get("view"))

    raw_history = body.get("history") or []
    history: list[dict] = []
    if isinstance(raw_history, list):
        for entry in raw_history[-MODEL_HISTORY_TURNS:]:
            if not isinstance(entry, dict):
                continue
            role = entry.get("role")
            content = entry.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                continue
            history.append({"role": role, "content": content[:300]})

    uid = user["email"]

    # ── 5b. Monthly Penny message cap — the ONE gate on this path that
    # costs the user nothing to CHECK but blocks the model call that would
    # cost them a message: everything above (greeting, length/API-key
    # gates) is free and stays
    # ungated. `penny_allowance` folds the user's tier limit and this
    # month's top-ups (app.core.subscription) against
    # app.core.llm.monthly_usage's real distinct-message-id count — a
    # `limit` of None means the tier is unlimited, so only a finite,
    # exhausted allowance ever raises here.
    #
    # Fails OPEN, not closed: a lookup failure here (a transient Mongo
    # hiccup, an unexpected shape) must never turn into a blocked question
    # for a legitimate user — that would be a materially worse outcome than
    # occasionally letting one extra message through uncounted. Mirrors the
    # rest of this codebase's "never let metering take down the feature it
    # meters" discipline (see app.core.llm.record_llm_usage's own docstring).
    try:
        allowance = await penny_allowance(uid)
    except Exception:
        logger.exception("can_i: penny_allowance check failed for %s, allowing the question through", uid)
        allowance = None
    if allowance is not None and allowance["limit"] is not None and allowance["used"] >= allowance["limit"]:
        raise HTTPException(402, detail={
            "code": "PENNY_LIMIT_REACHED",
            "used": allowance["used"],
            "limit": allowance["limit"],
            "resets_on": allowance["resets_on"],
            "tier": allowance["tier"],
            "upgrade_prompt": upgrade_prompt(allowance["tier"], "penny_messages"),  # B65: non-blocking
        })

    # ── 6. THE TOOL LOOP — loop-first, not a fallback any more. Every
    # question that isn't a greeting and isn't malformed reaches app.services.penny_agent.run_penny_agent, which owns
    # the OpenRouter tool-calling cycle over the read-only catalog in
    # app.services.penny_tools. Its (B37-revised) failure contract — see
    # that module's own "Failure doctrine" docstring section — is now a
    # THREE-way split, not a plain dict-or-None: a dict on success (or the
    # consent_required/proposal shapes just below), `{"provider_error":
    # True}` when OpenRouter itself couldn't be made to answer (a 429/5xx
    # that stayed bad through its bounded retries, a non-retryable HTTP
    # error, or a connection failure — see penny_agent._call_openrouter_
    # with_retry), or `None` for a genuine off-topic decline, round/budget
    # cap exhaustion, or unparseable output. Never raises.
    if last_result:
        agent_result = await run_penny_agent(uid, question, history, screen, context, view, last_result=last_result)
    else:
        agent_result = await run_penny_agent(uid, question, history, screen, context, view)
    if agent_result is not None and agent_result.get("loop_failed"):
        # G254: a loop failure (unparseable or empty answer after one repair,
        # a timeout, the round cap) is not an out-of-scope question. Say so
        # honestly and let the client offer a retry.
        return {
            "reply": _house_style("Something went wrong on my side. Try asking again."),
            "headline": _house_style("Something went wrong"),
            "facts": [],
            "explainer": False,
            "topic": None,
            "out_of_scope": False,
            "retry": True,
        }
    if agent_result is not None:
        # B37: an infrastructure failure, not a scope one — checked FIRST,
        # ahead of consent_required/proposal/the ordinary answer shape,
        # since none of those can also be true on the same result. The old
        # bug this replaces: every OpenRouter failure fell through to
        # section 7's fixed "that one's outside what I can work out"
        # refusal below, `out_of_scope: True`, telling the user their
        # question — never actually put to the model — was out of scope.
        # This reply is honest instead: the service could not answer just
        # now, `out_of_scope: False`, no usage charge (run_penny_agent
        # never recorded one for a message that never got a 200 — see
        # app.core.llm.record_llm_usage, only called on a 200). No promised
        # timescale or fix per the house copy rules (DESIGN.md), just a
        # calm nudge to try again shortly.
        if agent_result.get("provider_error"):
            return {
                "reply": _house_style(
                    "I couldn't reach what I needed to answer that. "
                    "Try asking again shortly."
                ),
                "headline": _house_style("Couldn't answer that just now"),
                "facts": [],
                "explainer": False,
                "topic": None,
                "out_of_scope": False,
            }
        # ── Penny Agent Mode v1 (owner decision, 2026-08-30) — two new
        # non-answer outcomes ahead of the ordinary headline/reply shape,
        # both additive on the wire (see PENNY_TOOLS.md's "Write tools
        # (propose-only)" section and frontend/lib/api.ts's CanIResponse).
        if agent_result.get("consent_required"):
            # The user asked for an action, not an answer, and got neither
            # — nothing was consulted, nothing decided. See
            # app.services.penny_agent's own consent-gate comment for why
            # this can only ever fire for a genuinely non-consenting user.
            return {
                "reply": _house_style(
                    "I can set things up for you, tap allow and I'll always "
                    "check with you before anything is created."
                ),
                "headline": "Want me to be able to do this?",
                "facts": [],
                "explainer": False,
                "topic": None,
                "out_of_scope": False,
                "consent_required": True,
            }
        if agent_result.get("proposal"):
            # A propose-only write tool built a complete, final proposal —
            # summary/consequence are already deterministic, house-styled
            # copy (see app.services.penny_tools._create_proposal), never
            # LLM-phrased, so they're safe to surface directly as the
            # headline/reply pair alongside the structured `proposal` block
            # the frontend's confirm card renders from.
            proposal = agent_result["proposal"]
            # B59: the reply is the summary then the consequence, never the bare
            # consequence, so a restored or text-only view still says what it is about.
            summary_text = str(proposal["summary"]).strip()
            if summary_text and summary_text[-1] not in ".!?":
                summary_text += "."
            return {
                "reply": _house_style(f"{summary_text} {proposal['consequence']}"),
                "headline": _house_style(proposal["summary"]),
                "facts": [],
                "explainer": False,
                "topic": None,
                "out_of_scope": False,
                "proposal": proposal,
                # B59: the focus rides through a proposal turn unchanged.
                **({"_last_result": agent_result["last_result"]} if agent_result.get("last_result") else {}),
            }
        answer = {
            "reply": _house_style(agent_result["reply"]),
            "headline": _house_style(agent_result["headline"]),
            "facts": [],
            "explainer": False,
            "topic": None,
            "out_of_scope": False,
        }
        if agent_result.get("table"):
            # G251: a typed table block the client renders from data.
            answer["table"] = agent_result["table"]
        if agent_result.get("chart"):
            # G252: a typed chart spec the client draws from data.
            answer["chart"] = agent_result["chart"]
        if agent_result.get("move_plan"):
            # G334: a typed move-route card the client draws from data.
            answer["move_plan"] = agent_result["move_plan"]
        if agent_result.get("last_result"):
            # G254: stored on the chat server-side, never sent to the client.
            answer["_last_result"] = agent_result["last_result"]
        return answer

    # ── 7. Deterministic refusal fallback — the loop returned None (a real
    # failure, or a genuinely off-topic question). Byte-identical shape to
    # the pre-rebuild refusal: out_of_scope True, no usage charge.
    example_amount = 50
    timeframe = _weekend_or_week()
    try:
        sts_preview = await get_cached_safe_to_spend(uid)
        if sts_preview.get("status") != "insufficient_data":
            preview_chip = _headroom_chip(float(sts_preview.get("safe_to_spend") or 0.0))
            if preview_chip:
                m = re.search(r"£(\d+)", preview_chip["label"])
                if m:
                    example_amount = int(m.group(1))
    except Exception:
        pass
    worked_example = f"Can I spend £{example_amount} {timeframe}?"
    # Copy fix, 2026-08-31 (owner, verbatim, after the same generic refusal
    # fired twice on genuinely answerable questions): this line under-
    # described Penny's real breadth post-agent-mode. She now reads a wide
    # tool catalog (accounts, transactions, plans, envelopes, debt, tax,
    # insights, the Mirror) and can PROPOSE several actions for the user to
    # confirm (see PENNY_TOOLS.md's "Write tools" section) — the old
    # "spending, affordability and UK tax questions" line described roughly
    # a third of that. Kept honest about what she does NOT do (never
    # executes anything herself, still says "set up" not "do").
    reply_text = (
        "I answer from your live numbers, covering your accounts, spending, "
        f'plans and UK tax, and can set some things up for you to confirm, try "{worked_example}".'
    )
    # Screen-flavoured nudge: ONE fixed sentence, never a per-screen variant,
    # appended only when `screen` is known.
    if screen:
        reply_text += _OUT_OF_SCOPE_SCREEN_HINT
    return {
        "reply": reply_text,
        "headline": "That one's outside what I can work out from your numbers.",
        "facts": [],
        "explainer": False,
        "topic": None,
        "out_of_scope": True,
    }


# ── GET /can-i/suggestions — personalised chip seeding ───────────────────────
# Every chip below is engine-owned and deterministic: no LLM call, no new
# heavy queries — Chip A reuses the cached safe-to-spend path Can-I already
# calls, Chip B reuses pace.load_spend_txns, Chip C reuses commitments.py's
# own pot-ledger/slice maths so a chip can never quote a number Planning
# would disagree with. Every chip's phrasing is answerable by the /can-i tool
# loop above (an amount the model can extract, or a "name a thing, no price"
# question it can ask a clarifying follow-up on).
#
# Unchanged by the loop-first rebuild — this endpoint never routed through
# the deleted ladder, it only ever composed chip labels from engine reads.

_CHIP_B_LOOKBACK_DAYS = 90
_CHIP_B_MIN_COUNT = 3        # occurrences needed to call a category "recurring"
_CHIP_B_MAX_MAD_RATIO = 0.5  # median absolute deviation / median — the
                             # "stable typical amount" bar; Golf (~0.37 on
                             # real data) passes, Eating Out's long tail
                             # (~0.52) does not.
_CHIP_B_EXCLUDE = {"Subscriptions"}  # fixed recurring cost, not a spend
                                     # DECISION — "can I afford another
                                     # subscription" doesn't fit the
                                     # weekend-spend framing.
SESSION_STYLE_CATEGORIES = {
    "golf", "padel", "tennis", "squash", "gym", "yoga", "pilates",
    "swimming", "football", "climbing", "boxing", "spin", "crossfit",
}

_FALLBACK_CHIPS = [
    "How much can I spend on a gift?",
    "Can I afford a takeaway this week?",
    "How much could I put toward savings this month?",
]

# Below this, free is too tight (or negative) to suggest ANY new spend or
# top-up — a "£117 on health?" chip at −£144 free is temptation, not
# reassurance. Shared by every spend-shaped chip candidate (headroom,
# discretionary-vocabulary, commitment top-up, cold-start padding) so the
# gate can never drift between them.
_CHIP_SPEND_FLOOR = 20

_REASSURANCE_CHIPS = [
    "How am I doing until payday?",
    "What's still due before payday?",
]


def _weekend_or_week() -> str:
    """"this week" early in the pay-week (Mon-Wed), "this weekend" once it's
    close enough to be the natural next spend occasion (Thu-Sun)."""
    return "this week" if timeutil.user_today().weekday() < 3 else "this weekend"


def _amount_chip(label: str, amount: float, occasion: str) -> dict:
    """Shared shape for every amount-bearing suggestion below: the label the
    user taps PLUS `chip_id`/`params` (owner decision, chip registry round)
    so the frontend can send the chip straight to POST /penny/chip
    (app.services.penny_chips's `can_i_amount`) for a deterministic,
    no-model-call answer instead of round-tripping the label text through
    the ordinary /can-i loop. Only ever attached to a chip that already has
    a real £ amount in hand — a chip with no amount (the reassurance pair,
    the generic cold-start fallbacks) keeps going through the ordinary
    question path unchanged."""
    return {"label": label, "chip_id": "can_i_amount", "params": {"amount": amount, "occasion": occasion}}


def _headroom_chip(free: float) -> dict | None:
    """Chip A — a round 15-25% (fixed at 20%) of current free, £5-rounded.
    Only offered when free > £20 (seeding rule)."""
    if free <= _CHIP_SPEND_FLOOR:
        return None
    amount = max(5, _round5(free * 0.20))
    occasion = _weekend_or_week()
    return _amount_chip(f"Can I spend £{amount} {occasion}?", amount, occasion)


def _scaled_fallback_chip(free: float) -> dict | None:
    """Cold-start padding chip — same shape as Chip A. Gated behind the same
    _CHIP_SPEND_FLOOR as every other spend-shaped chip: a tight or negative
    `free` gets a reassurance chip instead of a floored-at-£10 spend
    suggestion (see BLOCKER 2 — a spend chip at negative headroom is
    temptation, not reassurance)."""
    if free <= _CHIP_SPEND_FLOOR:
        return None
    amount = max(10, _round5(free * 0.20))
    occasion = _weekend_or_week()
    return _amount_chip(f"Can I spend £{amount} {occasion}?", amount, occasion)


async def _discretionary_chip_candidate(uid: str, kind_map) -> tuple[str, float] | None:
    """Chip B's "their vocabulary" source: the top discretionary category by
    recent recurrence whose amounts are stable enough to call "typical".
    Ranks by (count desc, stability asc) so the most frequent stable category
    wins outright, and the tightest-spread category wins any count tie."""
    from app.services.pace import load_spend_txns

    end = timeutil.user_today()
    start = end - timedelta(days=_CHIP_B_LOOKBACK_DAYS)
    txns = await load_spend_txns(uid, start, end, kind_map=kind_map)

    by_cat: dict[str, list[float]] = {}
    for t in txns:
        if t["amount"] <= 0:
            continue  # refunds/credits net negative — not a spend occurrence
        cat = t["category"]
        if cat in _CHIP_B_EXCLUDE or not is_discretionary(kind_map, cat):
            continue
        by_cat.setdefault(cat, []).append(t["amount"])

    best: tuple[str, float] | None = None
    best_key: tuple[int, float] | None = None
    for cat, amounts in by_cat.items():
        if len(amounts) < _CHIP_B_MIN_COUNT:
            continue
        med = statistics.median(amounts)
        if med <= 0:
            continue
        mad = statistics.median([abs(a - med) for a in amounts])
        ratio = mad / med
        if ratio > _CHIP_B_MAX_MAD_RATIO:
            continue
        key = (-len(amounts), ratio)
        if best_key is None or key < best_key:
            best_key, best = key, (cat, round(med))
    return best


def _chip_b_label(category: str, typical_amount: float) -> str:
    cat_lower = category.strip().lower()
    if cat_lower in SESSION_STYLE_CATEGORIES:
        return f"Can I book another {cat_lower} session?"
    return f"Can I spend £{typical_amount:,.0f} on {cat_lower}?"


async def _commitment_chip_candidate(uid: str) -> tuple[str, float] | None:
    """Chip C's "their plan" source: the oldest active commitment's name and
    a round ~20-30% (fixed at 25%) top-up on its per_period_slice, floored at
    £10. Reuses commitments.py's own pot-ledger + slice maths (a single-doc
    ledger is exact for that one doc) so this can never disagree with what
    Planning shows for the same plan."""
    from app.routers.commitments import (
        _pay_cfg as _commitments_pay_cfg,
        _pot_progress_and_slice,
        compute_pot_ledger,
    )

    doc = await commitments_col.find_one(
        {"user_id": uid, "status": "active"}, sort=[("created_at", 1)]
    )
    if not doc:
        return None
    cfg = await _commitments_pay_cfg(uid)
    ledger = await compute_pot_ledger(uid, docs=[doc])
    info = await _pot_progress_and_slice(doc, cfg, ledger, timeutil.user_today())
    # G228: size the top-up from the usual contribution. An easing is a one-period
    # concession (it can be £0), not what the plan normally asks, and a top-up
    # suggestion should not shrink or vanish because this period is eased.
    slice_amount = float(info.get("usual_slice", info.get("per_period_slice")) or 0)
    if slice_amount <= 0:
        return None
    top_up = max(10, _round5(slice_amount * 0.25))
    name = str(doc.get("name") or "").strip() or "your plan"
    return name, top_up


@router.get("/can-i/suggestions")
async def can_i_suggestions(user: dict = Depends(current_user)):
    uid = user["email"]
    sts = await get_cached_safe_to_spend(uid)
    if sts.get("status") == "insufficient_data":
        return {
            "chips": [
                {"label": "Can I spend £50 this weekend?"},
                {"label": "How much can I spend on a gift?"},
            ],
            "context_line": "Connect an account to see your numbers",
        }

    free = float(sts.get("safe_to_spend") or 0.0)
    days_left = int(sts.get("days_until_payday") or 0)
    card_context = _card_growth_context(sts)
    # The figure is cash-led. Card balance growth is appended as a separate
    # fact so this line never silently folds debt movement into available cash.
    if free > 0:
        context_line = f"{_fmt_gbp(free)} free · {days_left} day{'s' if days_left != 1 else ''} left"
    else:
        payday_label = None
        next_payday = sts.get("next_payday")
        if next_payday:
            try:
                payday_label = date.fromisoformat(str(next_payday)[:10]).strftime("%a %-d %b")
            except ValueError:
                payday_label = None
        context_line = _nothing_spare_line(payday_label, sts.get("short_reason"), bool(sts.get("plans_only_short")))
    if card_context:
        context_line += f" · {card_context}"

    chips: list[dict] = []

    if free > _CHIP_SPEND_FLOOR:
        # ── Comfortable headroom — the normal spend-shaped chip set ─────────
        headroom = _headroom_chip(free)
        if headroom:
            chips.append(headroom)

        try:
            kind_map = await get_category_kinds(uid)
            candidate = await _discretionary_chip_candidate(uid, kind_map)
            if candidate:
                cat, typical = candidate
                chips.append(_amount_chip(_chip_b_label(cat, typical), typical, _weekend_or_week()))
        except Exception:
            pass

        try:
            commitment = await _commitment_chip_candidate(uid)
            if commitment:
                name, top_up = commitment
                chips.append(_amount_chip(
                    f"Can I put £{top_up:,.0f} extra toward {name}?", top_up, f"toward {name}",
                ))
        except Exception:
            pass

        # ── Cold start — pad with neutral, assumption-free fallbacks ────────
        if len(chips) < 2:
            seen = {c["label"] for c in chips}
            fallback_chip = _scaled_fallback_chip(free)
            # `pool` mixes the one amount-bearing dict (keeps its chip_id/
            # params) with the plain-string generic fallbacks (no amount to
            # attach one to, left as label-only exactly as before).
            pool = ([fallback_chip] if fallback_chip else []) + [{"label": l} for l in _FALLBACK_CHIPS]
            for chip in pool:
                if len(chips) >= 2:
                    break
                if chip["label"] in seen:
                    continue
                chips.append(chip)
                seen.add(chip["label"])
    else:
        # ── Tight or negative headroom — reassurance, never temptation ──────
        # BLOCKER 2: no headroom/discretionary/commitment-top-up chip below
        # the floor — those all suggest NEW spend or an extra commitment
        # contribution, which is exactly wrong when the user is already
        # short. Both reassurance chips are answerable by the tool loop from
        # the always-present safe-to-spend/bills facts, no amount required.
        for label in _REASSURANCE_CHIPS:
            chips.append({"label": label})

    return {"chips": chips[:3], "context_line": context_line}


# ── Penny Agent Mode v1 — propose/execute/cancel + one-time consent ────────
# Owner decision, 2026-08-30 (see PENNY_TOOLS.md's "Write tools
# (propose-only)" section). CORE PRINCIPLE: Penny PROPOSES, never executes —
# every write tool in app.services.penny_tools builds a stored, validated
# proposal (penny_proposals_col), and the endpoints below are the ONLY code
# path that ever turns one into a real write. Each executor replays the
# proposal's own already-validated `params` through the SAME router-level
# function the app's own confirm sheet calls for that action (re-validating
# ownership/conflicts live, exactly as a normal user request would — nothing
# here bypasses those checks), never a second, parallel write path.

async def _execute_mirror_choice(uid: str, params: dict) -> dict:
    from app.routers.behaviour import ChoiceBody
    from app.routers.behaviour import set_mirror_choice as _route_set_mirror_choice

    body = ChoiceBody(trait_id=params["trait_id"], choice=params["choice"])
    return await _route_set_mirror_choice(body, user={"email": uid})


async def _execute_dismiss_recurring(uid: str, params: dict) -> dict:
    from app.routers.analytics import dismiss_recurring as _route_dismiss_recurring

    return await _route_dismiss_recurring({"key": params["key"]}, user={"email": uid})


async def _execute_restore_recurring(uid: str, params: dict) -> dict:
    from app.routers.analytics import restore_recurring as _route_restore_recurring

    return await _route_restore_recurring({"key": params["key"]}, user={"email": uid})


async def _stamp_created_via(col, doc_id: str, into: dict) -> None:
    """Stamps `created_via: "penny"` on a just-created artefact (allocation/
    planned/commitment doc — the origin badge, owner decision 3 of 4), then
    mirrors the same field onto `into` (the execute response) so the
    frontend sees the badge on the very first response, not only on a later
    GET (list/detail routes for all three already expose the field — see
    `_serialise` in allocations.py/commitments.py and list_planned_expenses
    in planned.py)."""
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        oid = ObjectId(doc_id)
    except (InvalidId, TypeError):
        oid = doc_id
    await col.update_one({"_id": oid}, {"$set": {"created_via": "penny"}})
    into["created_via"] = "penny"


async def _execute_add_planned(uid: str, params: dict) -> dict:
    from app.db.collections import planned_expenses_col
    from app.routers.planned import create_planned_expense as _route_create_planned

    body = {
        "name": params["name"], "amount": params["amount"], "date": params["date"],
        "account_id": params.get("account_id"),
    }
    result = await _route_create_planned(body, user={"email": uid})
    await _stamp_created_via(planned_expenses_col, result["planned"]["id"], result["planned"])
    return result


async def _execute_create_allocation(uid: str, params: dict) -> dict:
    from app.db.collections import allocations_col
    from app.routers.allocations import create_allocation as _route_create_allocation

    result = await _route_create_allocation(dict(params), user={"email": uid})
    await _stamp_created_via(allocations_col, result["id"], result)
    return result


async def _execute_create_commitment(uid: str, params: dict) -> dict:
    from app.db.collections import commitments_col as _commitments_col_execute
    from app.routers.commitments import create_commitment as _route_create_commitment

    # source="can_i" — the existing commitments.py source enum already
    # anticipates a Penny-originated commitment; created_via="penny" (below)
    # is the separate, more specific origin-badge stamp the owner asked for.
    # G351: a set-aside being replaced is paused here, on this same confirmation,
    # never by Penny on her own. It is not part of the goal itself.
    deactivate_id = params.get("deactivate_allocation_id")
    paused_name = params.get("deactivate_allocation_name") or "replaced"
    body = {**{k: v for k, v in params.items() if k not in ("deactivate_allocation_id", "deactivate_allocation_name")}, "source": "can_i"}
    result = await _route_create_commitment(body, user={"email": uid})
    await _stamp_created_via(_commitments_col_execute, result["id"], result)
    if deactivate_id:
        try:
            from app.routers.allocations import update_allocation as _route_pause_allocation

            await _route_pause_allocation(str(deactivate_id), {"active": False}, user={"email": uid})
        except Exception:
            logger.exception("can_i: pausing the replaced set-aside failed for %s", uid)
            result["set_aside_paused"] = False
            result["message"] = (
                f"The goal is set up, but the '{paused_name}' set-aside could not be paused; "
                "pause it from Upcoming so it is not counted twice."
            )
    return result


async def _execute_recategorise_transaction(uid: str, params: dict) -> dict:
    """Owner amendment, 2026-08-30 (see PENNY_TOOLS.md "Write tools"
    section): user-initiated recategorisation joins the propose/confirm set,
    dispatched by scope to the SAME code path the app's own transaction
    sheet uses for each choice — `just_once` is a plain `PATCH
    /transactions/{id}` (`update_transaction`, transactions.py), `always` is
    the sheet's own "Always file X as Y?" propagation offer, `POST /rules`
    (`add_rule`, categories.py). Either way this is the engine's ordinary
    learning path for a USER correction (ENGINE.md's Two Inputs Rule) — a
    Penny-originated correction is still a user correction, nothing here is
    a second, parallel write path.

    `scope="always"` PATCHes the primary transaction FIRST, then creates
    the rule — the same two-call sequence TeachingSheet's own
    `commitSpend` (PATCH) followed by `handleAlways` (POST /rules) already
    follows, never a single combined step. This matters beyond just fidelity
    to the real flow: `add_rule`'s bulk pass only touches rows with no SPECIFIC manual
    category (G358: None, "" or a generic Other/Uncategorised), so PATCHing the primary row first is
    what correctly excludes it from that bulk pass (it's handled directly,
    not swept up as one of the "past" matches) — see
    `penny_tools._exec_propose_recategorise_transaction`'s own `exclude_id`
    comment for why the proposal's blast-radius preview already assumed
    this ordering."""
    scope = params.get("scope")
    if scope == "just_once":
        from app.routers.transactions import update_transaction as _route_update_transaction

        body = {"category": params["new_category"]}
        result = await _route_update_transaction(params["transaction_id"], body, user={"email": uid})
        # G358: the client refreshes any mounted list from these ids.
        return {**result, "category": params["new_category"]}

    if scope == "always":
        from app.routers.categories import add_rule as _route_add_rule
        from app.routers.transactions import update_transaction as _route_update_transaction

        patch_result = await _route_update_transaction(
            params["transaction_id"], {"category": params["new_category"]}, user={"email": uid},
        )
        body = {
            "description": f"{params.get('merchant_label') or 'merchant'} → {params['new_category']}",
            "pattern": params["pattern"],
            "category": params["new_category"],
        }
        rule_result = await _route_add_rule(body, user={"email": uid})
        affected_ids = list(dict.fromkeys([
            *(patch_result.get("affected_ids") or [params["transaction_id"]]),
            *(rule_result.get("affected_ids") or []),
        ]))
        return {
            "transaction": patch_result, "rule": rule_result,
            "affected_ids": affected_ids, "category": params["new_category"],
        }

    raise HTTPException(500, f"unknown recategorise_transaction scope '{scope}'")


async def _execute_set_card_apr(uid: str, params: dict) -> dict:
    """Owner doctrine amendment #2, 2026-08-30 (see PENNY_TOOLS.md's "Write
    tools (propose-only)" table): replays through card_terms.py's own
    `save_card_terms`, the SAME function CardTermsSheet's save calls.

    save_card_terms REPLACES the whole terms document on every save (its
    own docstring: "the full document is replaced" — this is deliberate,
    it's how a legacy-shaped doc gets migrated the first time a user
    re-saves). Passing a bare {"apr_pct": ...} body straight through would
    therefore silently WIPE any already-recorded 0% promo window or BT
    offer — exactly the "must not clobber recorded promo segments" risk
    this executor exists to avoid. So this is a genuine read-modify-write:
    the existing doc (if any) is read first via card_terms.py's own
    `_serialize_terms` (which already maps a legacy on_promo/promo_kind/
    promo_end doc into the current `promos` list shape, so an old-shaped
    doc is carried forward correctly too), every other field is passed
    through UNCHANGED, and only apr_pct changes.

    Reads through `app.routers.card_terms`'s OWN `card_terms_col` name
    (not a fresh `app.db.collections` import) deliberately: it's the same
    module-level reference `save_card_terms` itself reads/writes through,
    so this pre-read can never be looking at a different collection object
    than the save that follows it."""
    from app.routers.card_terms import CardTermsBody as _CardTermsBody
    from app.routers.card_terms import _serialize_terms as _card_serialize_terms
    from app.routers.card_terms import card_terms_col as _card_terms_col_execute
    from app.routers.card_terms import save_card_terms as _route_save_card_terms

    account_id = params["account_id"]
    existing_doc = await _card_terms_col_execute.find_one({"_id": f"{uid}:{account_id}"})
    existing = _card_serialize_terms(existing_doc) or {}
    body = _CardTermsBody(
        status="confirmed",
        apr_pct=params["apr_pct"],
        promos=existing.get("promos") or [],
        min_payment_note=existing.get("min_payment_note"),
        bt_offers=existing.get("bt_offers") or [],
        usage=existing.get("usage"),
        product_key=existing.get("product_key"),
    )
    return await _route_save_card_terms(account_id, body, user={"email": uid})


async def _execute_update_planned(uid: str, params: dict) -> dict:
    from app.routers.planned import update_planned_expense as _route_update_planned

    body = {k: v for k, v in params.items() if k != "planned_id"}
    return await _route_update_planned(params["planned_id"], body, user={"email": uid})


async def _execute_delete_planned(uid: str, params: dict) -> dict:
    from app.routers.planned import delete_planned_expense as _route_delete_planned

    return await _route_delete_planned(params["planned_id"], user={"email": uid})


async def _execute_update_allocation(uid: str, params: dict) -> dict:
    from app.routers.allocations import update_allocation as _route_update_allocation

    body = {k: v for k, v in params.items() if k != "allocation_id"}
    return await _route_update_allocation(params["allocation_id"], body, user={"email": uid})


async def _execute_delete_allocation(uid: str, params: dict) -> dict:
    from app.routers.allocations import delete_allocation as _route_delete_allocation

    return await _route_delete_allocation(params["allocation_id"], user={"email": uid})


async def _execute_update_commitment(uid: str, params: dict) -> dict:
    from app.routers.commitments import update_commitment as _route_update_commitment

    body = {k: v for k, v in params.items() if k != "commitment_id"}
    return await _route_update_commitment(params["commitment_id"], body, user={"email": uid})


async def _execute_delete_commitment(uid: str, params: dict) -> dict:
    from app.routers.commitments import delete_commitment as _route_delete_commitment

    return await _route_delete_commitment(params["commitment_id"], user={"email": uid})


async def _execute_delete_checkpoint(uid: str, params: dict) -> dict:
    from app.routers.checkpoints import delete_checkpoint as _route_delete_checkpoint

    return await _route_delete_checkpoint(params["checkpoint_id"], user={"email": uid})


async def _execute_skip_occurrence(uid: str, params: dict) -> dict:
    from app.routers.analytics import skip_occurrence as _route_skip_occurrence

    body = {"key": params["key"], "date": params["date"]}
    return await _route_skip_occurrence(body, user={"email": uid})


async def _execute_edit_occurrence(uid: str, params: dict) -> dict:
    from app.routers.analytics import edit_upcoming as _route_edit_upcoming

    body = {
        "key": params["key"], "date": params["date"], "scope": params.get("scope", "one"),
        "new_date": params.get("new_date"), "new_amount": params.get("new_amount"),
    }
    return await _route_edit_upcoming(body, user={"email": uid})


async def _execute_clear_override(uid: str, params: dict) -> dict:
    from app.routers.analytics import clear_override as _route_clear_override

    body = {"key": params["key"], "date": params["date"]}
    return await _route_clear_override(body, user={"email": uid})


async def _execute_update_preferences(uid: str, params: dict) -> dict:
    """Shared executor for every B15 (2026-09-08, B12 stage 2) preferences
    propose-kind: set_pay_period, set_income, set_pension,
    set_child_benefit, set_debt_target, set_debt_tracking_start,
    set_cover_plan_exclusions, set_hide_balances. Each one's stored
    `params` is already exactly the {key: value} PATCH body
    app.routers.preferences.update_preferences expects (see each
    `_exec_propose_set_*` builder in penny_tools.py) — replaying it through
    that SAME function picks up its response-cache wipe and, for
    set_pay_period, its best-effort cashflow recompute, for free, exactly
    as a Settings edit would. All eight kinds sharing one executor (rather
    than eight near-identical wrappers) is deliberate: there is nothing
    kind-specific left to do once `params` already IS the PATCH body."""
    from app.routers.preferences import update_preferences as _route_update_preferences

    return await _route_update_preferences(dict(params), user={"email": uid})


# ── B16 (B12 stage 3) — offline accounts, ledger, mirror rules,
# connections ─────────────────────────────────────────────────────────────
# Same replay-the-router-function shape as every executor above: each
# proposal's stored `params` is already exactly the body (or positional
# id(s) plus body) the corresponding app.routers.manual_accounts /
# app.routers.accounts / app.services.retention function expects — see
# each `_exec_propose_*` builder in penny_tools.py for how `params` is
# shaped, and PENNY_TOOLS.md's "B16" paragraph for the doctrine.
async def _execute_create_offline_account(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import create_manual_account as _route_create_manual_account

    body = {k: v for k, v in params.items()}
    return await _route_create_manual_account(body, user={"email": uid})


async def _execute_update_offline_account(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import update_manual_account as _route_update_manual_account

    body = {k: v for k, v in params.items() if k != "account_id"}
    return await _route_update_manual_account(params["account_id"], body, user={"email": uid})


async def _execute_delete_offline_account(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import delete_manual_account as _route_delete_manual_account

    return await _route_delete_manual_account(params["account_id"], user={"email": uid})


async def _execute_add_ledger_entry(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import add_manual_transaction as _route_add_manual_transaction

    body = {k: v for k, v in params.items() if k != "account_id"}
    return await _route_add_manual_transaction(params["account_id"], body, user={"email": uid})


async def _execute_update_ledger_entry(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import update_manual_transaction as _route_update_manual_transaction

    body = {k: v for k, v in params.items() if k not in ("account_id", "entry_id")}
    return await _route_update_manual_transaction(
        params["account_id"], params["entry_id"], body, user={"email": uid},
    )


async def _execute_delete_ledger_entry(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import delete_manual_transaction as _route_delete_manual_transaction

    return await _route_delete_manual_transaction(params["account_id"], params["entry_id"], user={"email": uid})


async def _execute_create_account_rule(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import create_rule as _route_create_rule

    return await _route_create_rule(dict(params), user={"email": uid})


async def _execute_update_account_rule(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import update_rule as _route_update_rule

    body = {k: v for k, v in params.items() if k != "rule_id"}
    return await _route_update_rule(params["rule_id"], body, user={"email": uid})


async def _execute_delete_account_rule(uid: str, params: dict) -> dict:
    from app.routers.manual_accounts import delete_rule as _route_delete_rule

    return await _route_delete_rule(params["rule_id"], user={"email": uid})


async def _execute_disconnect_bank(uid: str, params: dict) -> dict:
    from app.services.retention import disconnect_connection as _svc_disconnect_connection

    result = await _svc_disconnect_connection(uid, params["connection_id"])
    if result is None:
        raise HTTPException(404, "Connection not found")
    return result


async def _execute_sync_now(uid: str, params: dict) -> dict:
    from app.routers.accounts import sync_all as _route_sync_all

    return await _route_sync_all(user={"email": uid})


# ── B17 (2026-09-08, B12 stages 4-5) — full card terms, trend intents,
# insight/merchant-label actions ───────────────────────────────────────────
async def _execute_set_card_terms(uid: str, params: dict) -> dict:
    """Genuine read-modify-write, generalising `_execute_set_card_apr`
    above to every field `propose_set_card_terms` can change: `params` only
    ever carries the fields the model actually supplied (see that tool's
    own doctrine comment in `app.services.penny_tools`), so the freshest
    existing doc is read again HERE, at execute time (never a stale
    propose-time snapshot), and every field `params` doesn't mention is
    carried forward from it unchanged before `save_card_terms` — which
    REPLACES the whole document on every call — is invoked.

    `status='skipped'` is a different real shape in `save_card_terms`
    itself (it wipes apr_pct/promos/min_payment_note/bt_offers and keeps
    only its OWN read of `usage` from the existing doc), so that branch is
    replayed directly with no merge of our own, exactly mirroring the
    router's own skipped branch rather than a second implementation of it."""
    from app.routers.card_terms import BtOffer as _CardBtOffer
    from app.routers.card_terms import CardPromo as _CardPromo
    from app.routers.card_terms import CardTermsBody as _CardTermsBody
    from app.routers.card_terms import _serialize_terms as _card_serialize_terms
    from app.routers.card_terms import card_terms_col as _card_terms_col_execute
    from app.routers.card_terms import save_card_terms as _route_save_card_terms

    account_id = params["account_id"]
    if params.get("status") == "skipped":
        body = _CardTermsBody(status="skipped", product_key=params.get("product_key"))
        return await _route_save_card_terms(account_id, body, user={"email": uid})

    existing_doc = await _card_terms_col_execute.find_one({"_id": f"{uid}:{account_id}"})
    existing = _card_serialize_terms(existing_doc) or {}
    body = _CardTermsBody(
        status="confirmed",
        apr_pct=params.get("apr_pct", existing.get("apr_pct")),
        promos=[_CardPromo(**p) for p in params.get("promos", existing.get("promos") or [])],
        bt_offers=[_CardBtOffer(**o) for o in params.get("bt_offers", existing.get("bt_offers") or [])],
        min_payment_note=params.get("min_payment_note", existing.get("min_payment_note")),
        usage=params.get("usage", existing.get("usage")),
        product_key=params.get("product_key", existing.get("product_key")),
        **{field: params[field] for field in _CARD_PAYMENT_FIELDS if field in params},
    )
    return await _route_save_card_terms(account_id, body, user={"email": uid})


# G472: one card rate or offer at a time (app.services.penny_card_offers). Each reads the
# stored offers again at confirm time and writes through card_terms' scoped rates update.
async def _execute_set_card_rates(uid: str, params: dict) -> dict:
    from app.services.penny_card_offers import execute_set_card_rates
    return await execute_set_card_rates(uid, params)


async def _execute_add_card_offer(uid: str, params: dict) -> dict:
    from app.services.penny_card_offers import execute_add_card_offer
    return await execute_add_card_offer(uid, params)


async def _execute_update_card_offer(uid: str, params: dict) -> dict:
    from app.services.penny_card_offers import execute_update_card_offer
    return await execute_update_card_offer(uid, params)


async def _execute_remove_card_offer(uid: str, params: dict) -> dict:
    from app.services.penny_card_offers import execute_remove_card_offer
    return await execute_remove_card_offer(uid, params)


async def _execute_record_trend_intent(uid: str, params: dict) -> dict:
    from app.routers.checkpoints import post_intent as _route_post_intent

    body = {"category": params["category"], "answer": params["answer"]}
    return await _route_post_intent(body, user={"email": uid})


async def _execute_undo_trend_intent(uid: str, params: dict) -> dict:
    from app.routers.spend_verdict import delete_intent_answer as _route_delete_intent_answer

    return await _route_delete_intent_answer(params["category"], user={"email": uid})


def _require_tips_on() -> None:
    """G455: a stale tip proposal must not write while TIPS_ENABLED is off."""
    from app.core import config as _config
    if not _config.TIPS_ENABLED:
        raise HTTPException(409, "Tips are switched off.")


async def _execute_mark_insight_opened(uid: str, params: dict) -> dict:
    _require_tips_on()
    from app.routers.savings_insights import mark_insight_opened as _route_mark_insight_opened

    return await _route_mark_insight_opened(params["insight_id"], user={"email": uid})


async def _execute_save_insight_context(uid: str, params: dict) -> dict:
    """`save_insight_context` takes a `BackgroundTasks` the real ASGI
    request cycle would normally run after the response is sent; called
    directly here, that queued regeneration is run explicitly via
    `await bg()` immediately after, so this executor has the exact same
    net effect as a real POST — the insight really does regenerate, not
    just get a params dict silently dropped."""
    _require_tips_on()
    from starlette.background import BackgroundTasks as _BackgroundTasks

    from app.routers.savings_insights import save_insight_context as _route_save_insight_context

    bg = _BackgroundTasks()
    body = {"context": params["context"]}
    result = await _route_save_insight_context(params["insight_id"], body, bg, user={"email": uid})
    await bg()
    return result


async def _execute_dismiss_insight(uid: str, params: dict) -> dict:
    _require_tips_on()
    from app.routers.savings_insights import dismiss_spotlight_insight as _route_dismiss_spotlight_insight

    return await _route_dismiss_spotlight_insight(params["insight_id"], user={"email": uid})


async def _execute_pin_insight(uid: str, params: dict) -> dict:
    """`toggle_pin_insight` (the real router function) is a TOGGLE, not a
    set — see its own docstring in savings_insights.py. This executor never
    reimplements the write: it reads current state only to decide WHETHER
    to call the toggle (skipping it, no-op, when already in the desired
    state), the toggle itself is always the real router function.

    Reads through `app.routers.savings_insights`'s OWN `savings_insights_col`
    name (not a fresh `app.db.collections` import) deliberately, same
    reasoning as `_execute_set_card_apr`'s own doctrine comment above: it's
    the same module-level reference `toggle_pin_insight` itself reads/
    writes through, so this pre-read can never be looking at a different
    collection object than the toggle that follows it."""
    _require_tips_on()
    from app.routers.savings_insights import savings_insights_col as _savings_insights_col_execute
    from app.routers.savings_insights import toggle_pin_insight as _route_toggle_pin_insight

    doc = await _savings_insights_col_execute.find_one({"user_id": uid, "insight_id": params["insight_id"]})
    if not doc:
        raise HTTPException(404, "Insight not found")
    current = bool(doc.get("pinned", False))
    desired = bool(params["pinned"])
    if current == desired:
        return {"pinned": current}
    return await _route_toggle_pin_insight(params["insight_id"], user={"email": uid})


async def _execute_label_merchant(uid: str, params: dict) -> dict:
    from starlette.background import BackgroundTasks as _BackgroundTasks

    from app.routers.savings_insights import label_bill as _route_label_bill

    bg = _BackgroundTasks()
    body = {"merchant_key": params["merchant_key"], "category": params["category"]}
    result = await _route_label_bill(body, bg, user={"email": uid})
    await bg()
    return result


async def _execute_remove_merchant_label(uid: str, params: dict) -> dict:
    from app.routers.savings_insights import delete_bill_label as _route_delete_bill_label

    return await _route_delete_bill_label(params["merchant_key"], user={"email": uid})


async def _execute_set_savings_goal(uid: str, params: dict) -> dict:
    """B60: replays PUT /savings/goal (its own validation and cache invalidation)."""
    from app.routers.savings import save_savings_goal as _route_save_savings_goal

    body = {"target_type": params["target_type"], "account_ids": params.get("account_ids") or []}
    for key in ("target_months", "target_amount"):
        if params.get(key) is not None:
            body[key] = params[key]
    return await _route_save_savings_goal(body, user={"email": uid})


async def _execute_clear_savings_goal(uid: str, params: dict) -> dict:
    """B60: replays DELETE /savings/goal."""
    from app.routers.savings import delete_savings_goal as _route_delete_savings_goal

    return await _route_delete_savings_goal(user={"email": uid})


async def _execute_connect_bank(uid: str, params: dict) -> dict:
    """B60: record-only. Penny never connects a bank: confirming the card only
    records the tap, and the app then opens its own bank picker, where the
    normal Finexer consent flow starts. Nothing else is written."""
    return {"recorded": True, "open": "bank_picker", "bank": params.get("bank")}


_PROPOSAL_EXECUTORS = {
    "mirror_choice":              _execute_mirror_choice,
    "dismiss_recurring":          _execute_dismiss_recurring,
    "restore_recurring":          _execute_restore_recurring,
    "add_planned":                _execute_add_planned,
    "create_allocation":          _execute_create_allocation,
    "create_commitment":          _execute_create_commitment,
    "recategorise_transaction":   _execute_recategorise_transaction,
    "set_card_apr":               _execute_set_card_apr,
    "update_planned":             _execute_update_planned,
    "delete_planned":             _execute_delete_planned,
    "update_allocation":          _execute_update_allocation,
    "delete_allocation":          _execute_delete_allocation,
    "update_commitment":          _execute_update_commitment,
    "delete_commitment":          _execute_delete_commitment,
    "delete_checkpoint":          _execute_delete_checkpoint,
    "skip_occurrence":            _execute_skip_occurrence,
    "edit_occurrence":            _execute_edit_occurrence,
    "clear_override":             _execute_clear_override,
    "set_pay_period":             _execute_update_preferences,
    "set_income":                 _execute_update_preferences,
    "set_pension":                _execute_update_preferences,
    "set_child_benefit":          _execute_update_preferences,
    "set_debt_target":            _execute_update_preferences,
    "set_debt_tracking_start":    _execute_update_preferences,
    "set_cover_plan_exclusions":  _execute_update_preferences,
    "set_hide_balances":          _execute_update_preferences,
    "create_offline_account":     _execute_create_offline_account,
    "update_offline_account":     _execute_update_offline_account,
    "delete_offline_account":     _execute_delete_offline_account,
    "add_ledger_entry":           _execute_add_ledger_entry,
    "update_ledger_entry":        _execute_update_ledger_entry,
    "delete_ledger_entry":        _execute_delete_ledger_entry,
    "create_account_rule":        _execute_create_account_rule,
    "update_account_rule":        _execute_update_account_rule,
    "delete_account_rule":        _execute_delete_account_rule,
    "disconnect_bank":            _execute_disconnect_bank,
    "sync_now":                   _execute_sync_now,
    "set_card_terms":             _execute_set_card_terms,
    "set_card_rates":             _execute_set_card_rates,
    "add_card_offer":             _execute_add_card_offer,
    "update_card_offer":          _execute_update_card_offer,
    "remove_card_offer":          _execute_remove_card_offer,
    "record_trend_intent":        _execute_record_trend_intent,
    "undo_trend_intent":          _execute_undo_trend_intent,
    "mark_insight_opened":        _execute_mark_insight_opened,
    "save_insight_context":       _execute_save_insight_context,
    "dismiss_insight":            _execute_dismiss_insight,
    "pin_insight":                _execute_pin_insight,
    "label_merchant":             _execute_label_merchant,
    "remove_merchant_label":      _execute_remove_merchant_label,
    "set_savings_goal":           _execute_set_savings_goal,
    "clear_savings_goal":         _execute_clear_savings_goal,
    "connect_bank":               _execute_connect_bank,
}


@router.post("/penny/agent-consent")
async def grant_agent_consent(user: dict = Depends(current_user)):
    """The ONE-TIME consent moment (owner decision 2 of 4, 2026-08-30):
    grants `penny_agent_consent` on preferences, the field
    app.services.penny_agent checks before ever offering a propose-only
    write tool to the model, or accepting the model calling one. Idempotent
    — granting again just re-stamps the timestamp, never errors. GET side:
    exposed on GET /preferences alongside every other preference."""
    uid = user["email"]
    now = datetime.now().isoformat()
    await preferences_col.update_one(
        {"user_id": uid},
        {"$set": {"penny_agent_consent": now, "user_id": uid}, "$inc": {"version": 1}},
        upsert=True,
    )
    return {"penny_agent_consent": now}


@router.delete("/penny/agent-consent")
async def revoke_agent_consent_route(user: dict = Depends(current_user)):
    """The Settings "Turn off" control's path (B13, 2026-09-08 — this
    endpoint originally only cleared the flag; there was no caller for it
    anywhere in the app, since Settings rendered a read-only "ask Penny to
    stop in chat" line that called nothing, per that row's own now-removed
    GAP comment). Idempotent — revoking when already not consented just
    confirms the off state, never errors.

    Body is a thin wrapper: app.services.penny_tools.revoke_agent_consent
    is the ONE place the actual revoke happens (also called from
    app.services.penny_agent's deterministic "stop setting things up"
    phrase match in chat), so this route and that phrase always do
    identically the same thing: clear the flag and advance its generation,
    then cancel unclaimed proposals from earlier generations.

    The agent reads the flag live on every call, so the next question
    excludes propose-tool schemas. Execution's authorisation CAS uses this
    same preferences document: revoke-first prevents dispatch, while an
    action already authorised before revocation may finish. Claimed attempts
    are never reported as cancelled by the bulk cleanup."""
    uid = user["email"]
    return await revoke_agent_consent(uid)


def _proposal_execution_outcome(doc: dict | None) -> dict | None:
    """Check both the initial snapshot and the fresh snapshot after a lost CAS."""
    if not doc:
        raise HTTPException(404, "proposal not found")
    if doc.get("cancelled_at"):
        raise HTTPException(410, "proposal was cancelled")
    if doc.get("executed_at"):
        return {"executed": True, "kind": doc["kind"], "result": doc.get("result"), "replayed": True}
    if doc.get("execution_claim"):
        # No automatic takeover: an executor may have written before an error,
        # cancellation, process death or a failed result-persistence operation.
        raise HTTPException(409, "This proposal has already been submitted. Check the app for its result.")
    if doc.get("expires_at") and datetime.now() > doc["expires_at"]:  # naive-ok: existing naive proposal TTL
        raise HTTPException(410, "proposal expired")
    return None


@router.post("/penny/proposals/{proposal_id}/scheduled-goal-revision")
async def revise_scheduled_goal_proposal(proposal_id: str, body: dict, user: dict = Depends(current_user)):
    """Replace, never mutate, a pending scheduled-goal proposal.

    A mounted or restored card can safely keep showing the old proposal: once
    this endpoint wins its pending CAS, that old id cannot execute changed
    parameters. The fresh proposal keeps the ordinary explicit-confirm step.
    """
    uid = user["email"]
    raw_source = body.get("source_account_id")
    if not isinstance(raw_source, str) or not raw_source.strip():
        raise HTTPException(400, "source_account_id is required")
    original = await penny_proposals_col.find_one({"_id": proposal_id, "user_id": uid})
    if not original:
        raise HTTPException(404, "proposal not found")
    if original.get("kind") != "create_commitment" or not goal_schedule.is_scheduled((original.get("params") or {}).get("schedule")):
        raise HTTPException(409, "This proposal is not a scheduled goal")

    # Do every fallible validation before superseding the original. There is
    # no financial write here, only proposal-envelope lifecycle state.
    from app.routers.commitments import _source_display_name, _validate_schedule_body
    from app.services.account_plan_sources import owned_account_map, validate_source_account
    from app.services.penny_tools import _create_proposal
    clean, _total, _end = await _validate_schedule_body(body.get("schedule"), uid)
    if clean is None:
        raise HTTPException(400, goal_schedule.INVALID)
    account_map = await owned_account_map(uid)
    destination_ids = {
        str(p.get("account_id")) for p in (original.get("params") or {}).get("funding_pots", [])
        if isinstance(p, dict) and p.get("account_id")
    }
    source_id = validate_source_account(raw_source.strip(), account_map, destination_ids)
    if source_id is None:
        raise HTTPException(400, "source_account_id is required")
    source_name = await _source_display_name(uid, account_map[source_id])
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    cfg = prefs.get("pay_period_config", {"type": "calendar_month"})
    preview = goal_schedule.preview(clean, cfg, timeutil.user_today())
    old_params = original.get("params") or {}
    params = dict(old_params)
    params.update({
        "schedule": clean, "schedule_preview": preview,
        "source_account_id": source_id, "source_account_name": source_name,
    })
    # Keep destination labels originally resolved by Penny. The revision body
    # deliberately cannot alter the goal's destination or conversion choice.
    params.setdefault("destination_names", [])
    name = str(params.get("name") or "this")
    total_text = goal_schedule.fmt_money(round(preview["total"] * 100))
    current_text = goal_schedule.fmt_money(round(preview["current_period"]["amount"] * 100))
    summary = f"Start the '{name}' goal: {preview['label']}, from {source_name}, total {total_text}"
    consequence = f"Creates the goal and reserves this period's {current_text}. Nothing moves until you move it."
    if params.get("deactivate_allocation_name"):
        allocation_name = params["deactivate_allocation_name"]
        summary += f", replacing the '{allocation_name}' set-aside"
        consequence += f" Confirming also pauses the '{allocation_name}' set-aside."

    now = datetime.now()  # naive-ok: proposal TTL and cancellation timestamps use the existing naive storage convention
    superseded = await penny_proposals_col.find_one_and_update(
        {"_id": proposal_id, "user_id": uid, "kind": "create_commitment", "executed_at": None,
         "cancelled_at": None, "execution_claim": None, "expires_at": {"$gte": now}},
        {"$set": {"cancelled_at": now, "superseded_at": now, "superseded_reason": "scheduled_goal_revision"}},
        return_document=ReturnDocument.AFTER,
    )
    if superseded is None:
        current = await penny_proposals_col.find_one({"_id": proposal_id, "user_id": uid})
        if not current:
            raise HTTPException(404, "proposal not found")
        if current.get("execution_claim"):
            raise HTTPException(409, "This proposal has already been submitted. Check the app for its result.")
        if current.get("expires_at") and datetime.now() > current["expires_at"]:  # naive-ok: compare the existing naive proposal TTL timestamp
            raise HTTPException(410, "proposal expired")
        raise HTTPException(409, "This proposal changed. Ask Penny for a new proposal.")
    try:
        fresh = await _create_proposal(
            uid, "create_commitment", params, summary, consequence,
            before=original.get("before"), after=f"Total {total_text}, from {source_name}", entity=original.get("entity") or name,
        )
    except Exception:
        logger.exception("can_i: scheduled goal revision replacement failed uid=%s id=%s", uid, proposal_id)
        raise HTTPException(409, "The original proposal was superseded. Ask Penny for a new proposal.")
    await penny_proposals_col.update_one(
        {"_id": proposal_id, "user_id": uid, "superseded_at": {"$exists": True}},
        {"$set": {"superseded_by": fresh["proposal_id"]}},
    )
    conversation_id = original.get("conversation_id")
    if conversation_id:
        try:
            await penny_conversations.link_proposal(uid, conversation_id, fresh["proposal_id"])
            await penny_conversations.replace_pending_proposal(uid, proposal_id, fresh)
        except Exception:
            # The fresh envelope is valid even if this optional chat-history
            # projection races a deletion or retention trim.
            logger.exception("can_i: could not move revised proposal into conversation uid=%s id=%s", uid, proposal_id)
    # `_create_proposal` also carries an internal truthy marker used by the
    # agent loop. HTTP clients receive exactly PennyProposal's public shape.
    fresh.pop("proposal", None)
    return fresh


@router.post("/penny/proposals/{proposal_id}/execute")
async def execute_proposal(proposal_id: str, user: dict = Depends(current_user)):
    """Reserve once, then atomically order dispatch against consent revocation.

    The proposal CAS reserves execution against duplicate confirms and Cancel.
    The preferences CAS below is the execution/revocation ordering point: if
    revocation wins, there is no dispatch; if authorisation wins, the reserved
    action may finish after revocation. Completed requests replay their result.
    An uncertain attempt stays claimed, never automatically dispatched again.
    """
    uid = user["email"]
    identity = {"_id": proposal_id, "user_id": uid}
    doc = await penny_proposals_col.find_one(identity)
    replay = _proposal_execution_outcome(doc)
    if replay is not None:
        return replay

    prefs = await preferences_col.find_one(
        {"user_id": uid}, {"penny_agent_consent": 1, "penny_consent_generation": 1},
    )
    if not (prefs and prefs.get("penny_agent_consent")):
        raise HTTPException(
            403, "Penny's permission to act on your behalf was revoked, this proposal can no longer be executed",
        )
    generation = doc.get("penny_consent_generation", 0)
    if generation != prefs.get("penny_consent_generation", 0):
        raise HTTPException(410, "Penny's permission changed. Ask for a new proposal.")
    executor = _PROPOSAL_EXECUTORS.get(doc["kind"])
    if executor is None:
        raise HTTPException(500, f"no executor for proposal kind '{doc['kind']}'")

    claim = str(uuid.uuid4())
    pending = {**identity, "executed_at": None, "cancelled_at": None, "execution_claim": None}
    if doc.get("expires_at"):
        pending["expires_at"] = {"$gte": datetime.now()}  # naive-ok: existing naive proposal TTL
    doc = await penny_proposals_col.find_one_and_update(
        pending, {"$set": {"execution_claim": claim, "execution_claimed_at": datetime.now()}},  # naive-ok: claim audit timestamp
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:
        replay = _proposal_execution_outcome(await penny_proposals_col.find_one(identity))
        if replay is not None:
            return replay
        raise HTTPException(409, "This proposal changed. Check the app before confirming again.")

    # A write, not a read: this CAS and revoke's generation increment operate
    # on the SAME uniquely user_id-indexed preferences document. Regrant never
    # resets the generation, so an old proposal cannot revive after revoke.
    authorised = await preferences_col.find_one_and_update(
        {"user_id": uid, "penny_agent_consent": prefs["penny_agent_consent"],
         **consent_generation_query(generation)},
        {"$inc": {"penny_execution_sequence": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if authorised is None:
        await penny_proposals_col.update_one(
            {**identity, "execution_claim": claim, "executed_at": None},
            {"$set": {"cancelled_at": datetime.now()}},  # naive-ok: proposal cancellation audit timestamp
        )
        raise HTTPException(403, "Penny's permission changed. Ask for a new proposal.")

    try:
        result = await executor(uid, doc.get("params") or {})
    except HTTPException:
        # Even an HTTP error can follow a partial write. Keep the claim.
        raise
    except Exception:
        logger.exception(
            "can_i: proposal execute outcome uncertain for %s kind=%s id=%s", uid, doc["kind"], proposal_id,
        )
        raise HTTPException(500, "The result could not be confirmed. Check the app before making another change.")

    now = datetime.now()
    completed = await penny_proposals_col.find_one_and_update(
        {**identity, "execution_claim": claim, "executed_at": None, "cancelled_at": None},
        {"$set": {"executed_at": now, "result": result}},
        return_document=ReturnDocument.AFTER,
    )
    if completed is None:
        # TTL expiry/account deletion must never recreate a removed proposal.
        raise HTTPException(409, "The result could not be confirmed. Check the app for its result.")
    # Audit trail (owner requirement): {uid, proposal_id, kind, executed_at,
    # source: "penny"} as one greppable log line — same convention every
    # other module-level logger in this codebase already uses for
    # `journalctl -u wealth-api` visibility, no new collection needed.
    #
    # Promoted from .info() to .warning() (observability fix, flagged twice
    # before this line ever got fixed): prod runs `uvicorn --log-level
    # warning`, and — separately from that flag — the root logger's default
    # level is WARNING with no handler ever configured on it (no
    # logging.basicConfig anywhere in this app), so an INFO record from a
    # module logger is dropped twice over: first by the logger's own
    # effective-level check (inherited from root), then, even if it cleared
    # that, by logging's `lastResort` handler, which is hardcoded to
    # WARNING. Net effect: every .info() call in this codebase is currently
    # invisible in journalctl, full stop, regardless of the uvicorn flag.
    # A dedicated logger was considered (per the fix brief) so a real audit
    # trail wouldn't visually read as an operational problem in the log
    # stream, but this line fires only on a genuine user-confirmed money
    # action (never in a hot loop), so its volume is exactly the volume an
    # operator actually wants to see — WARNING is the right severity to
    # borrow for "make it visible" without adding a second handler/
    # propagate=False setup nothing else in this codebase uses.
    logger.warning(
        "penny_proposal_audit uid=%s proposal_id=%s kind=%s executed_at=%s source=penny",
        uid, proposal_id, doc["kind"], now.isoformat(),
    )
    await penny_conversations.set_proposal_status(uid, proposal_id, "executed")  # B59
    return {"executed": True, "kind": doc["kind"], "result": result, "replayed": False}


@router.post("/penny/proposals/{proposal_id}/cancel")
async def cancel_proposal(proposal_id: str, user: dict = Depends(current_user)):
    """Marks a proposal cancelled (the confirm card's Cancel tap). Blocks a
    later execute (410 — see execute_proposal above); cancelling an
    already-executed proposal is itself a 410, there is nothing left to
    cancel. Cancelling an already-cancelled proposal is a no-op success.
    A reserved execution returns 409, since it is already too late to cancel."""
    uid = user["email"]
    identity = {"_id": proposal_id, "user_id": uid}
    cancelled = await penny_proposals_col.find_one_and_update(
        {**identity, "executed_at": None, "cancelled_at": None, "execution_claim": None},
        {"$set": {"cancelled_at": datetime.now()}},  # naive-ok: proposal cancellation audit timestamp
        return_document=ReturnDocument.AFTER,
    )
    if cancelled is None:
        doc = await penny_proposals_col.find_one(identity)
        if not doc:
            raise HTTPException(404, "proposal not found")
        if doc.get("executed_at"):
            raise HTTPException(410, "proposal already executed")
        if not doc.get("cancelled_at"):
            raise HTTPException(409, "This proposal has already been submitted. Check the app for its result.")
    await penny_conversations.set_proposal_status(uid, proposal_id, "cancelled")  # B59
    return {"cancelled": True, "proposal_id": proposal_id}
