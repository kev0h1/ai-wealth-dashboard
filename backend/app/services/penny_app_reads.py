"""G528: four read tools and one explain topic for app data Penny could not see.

All of it is read-only and server-aggregated, so the model never adds anything
up or decides a state itself:

- get_spend_by_weekday: spend per day of the week over a labelled period, on the
  Spend page's own definition (`classify_flow` over the category kinds).
- get_transfer_review: the Review transfers sheet's own candidate list (the
  stored review state), with the guardrail's evidence. Points to the screen, acts
  on nothing.
- get_grow_ladder: the Grow priority ladder's per-rung states, from `GET /grow`.
- get_receipts: scanned receipts and their stored line items (`shopping_baskets`).
- SECURITY_DATA_COPY: the `security_and_data` explain topic, built only from
  sentences copied from PRIVACY.md and SECURITY.md (see SECURITY_DATA_SOURCES,
  which tests/test_penny_app_reads_g528.py checks against those files).

MCP exposure (decided here, enforced in app/routers/mcp.py and the tests):
- get_spend_by_weekday: exposed, insights:read. Aggregates only, no rows, no free text.
- get_grow_ladder: exposed, plans:read. Rung keys, titles and states plus the server's
  own detail lines, the same class of figure as get_savings_position.
- get_transfer_review: NOT exposed. Its items are bank rows (merchant names,
  descriptions, dates and amounts) and the connector never returns transaction rows.
- get_receipts: NOT exposed. Item names come from a photo of a shop receipt, which
  is untrusted third-party text, and the connector exposes no raw purchase detail.
"""
import logging
from datetime import date, datetime, timedelta

from app.core import timeutil

logger = logging.getLogger(__name__)

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# ── Schemas ────────────────────────────────────────────────────────────────

SPEND_BY_WEEKDAY_SCHEMA = {
    "type": "function",
    "function": {
        "name": "get_spend_by_weekday",
        "description": (
            "Spending per day of the week (Monday to Sunday) over one labelled period: for each "
            "weekday the total spent, the number of payments, how many of that weekday fall in the "
            "period and the average per such day, plus the period total and which weekday is highest "
            "by total and by average. Same definition of spending as the Spend page (income, money "
            "moved between own accounts and Not counted categories excluded, refunds netted). Use it "
            "for 'which day do I spend the most', 'do I spend more at weekends'. `months` (1 to 24) "
            "is a rolling window ending today; leave it out for the current pay period. The weekday "
            "totals add up to `total`. Quote the figures and the `period.label` verbatim, never add "
            "up or average anything yourself."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "months": {
                    "type": "integer",
                    "description": "Rolling window of whole months ending today (1 to 24). Omit for this pay period.",
                },
            },
            "required": [],
        },
    },
}

TRANSFER_REVIEW_SCHEMA = {
    "type": "function",
    "function": {
        "name": "get_transfer_review",
        "description": (
            "What is waiting in the Review transfers sheet, exactly as that sheet lists it: possible "
            "same-transfer pairs (a payment out of one account and a matching payment into another), "
            "recurring payments that look like the user's own money moving between accounts but sit in "
            "a spending category, and single payments the user chose to review separately. Each item "
            "carries the guardrail's own reason. Use it for 'what is in my Review transfers', 'which "
            "transfers need checking'. It is NOT the list of every transfer in the transaction feed. "
            "Read only: you cannot confirm, dismiss or recategorise anything, the user does that on "
            "the sheet (the banner on Spend, or the Review transfers chip). Quote counts and figures verbatim."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

GROW_LADDER_SCHEMA = {
    "type": "function",
    "function": {
        "name": "get_grow_ladder",
        "description": (
            "The Grow priority ladder on the Planning screen: each rung (Essentials, Employer pension "
            "match, Starter buffer, Expensive debt, Full emergency fund, Pension top-up, ISA / general "
            "investing) with its state, done, active or locked, and the server's one-line detail. "
            "Exactly one rung is active at a time and everything after it is locked. Use it for 'have I "
            "ticked off the starter buffer', 'which step am I on'. Having cash in savings does not by "
            "itself make a rung done: report the state returned, never infer one. `period_gate.short` "
            "true means this pay period needs covering before any rung. Quote states and details verbatim."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

RECEIPTS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "get_receipts",
        "description": (
            "The user's scanned shop receipts from the Receipts screen: shop, date (with its weekday), "
            "total and the item lines the scan read (name, quantity, line price, category). Use it for "
            "'what was on my Tesco receipt', 'what did I buy on Saturday'. Receipts are scanned from a "
            "photo and are NOT linked to bank transactions: never present a transaction amount as a "
            "receipt line, and never guess an item or brand that is not in a returned line. Optional "
            "filters: `shop`, `item` (matches item names), `date_from` and `date_to` (YYYY-MM-DD), "
            "`limit` (default 10, at most 20). An empty result means no scanned receipt matches."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "shop": {"type": "string", "description": "Part of the shop name."},
                "item": {"type": "string", "description": "Part of an item name."},
                "date_from": {"type": "string", "description": "Earliest receipt date, YYYY-MM-DD."},
                "date_to": {"type": "string", "description": "Latest receipt date, YYYY-MM-DD."},
                "limit": {"type": "integer", "description": "How many receipts, newest first (default 10, at most 20)."},
            },
            "required": [],
        },
    },
}

NEW_SCHEMAS = [SPEND_BY_WEEKDAY_SCHEMA, TRANSFER_REVIEW_SCHEMA, GROW_LADDER_SCHEMA, RECEIPTS_SCHEMA]

# Tools that must never be offered over the MCP connector (see module docstring).
MCP_EXCLUDED = frozenset({"get_transfer_review", "get_receipts"})
MCP_SCOPES = {"get_spend_by_weekday": "insights:read", "get_grow_ladder": "plans:read"}


def _money(amount, decimals: int = 2) -> dict:
    val = round(float(amount or 0.0), 2)
    return {"raw": val, "formatted": f"−£{abs(val):,.{decimals}f}" if val < 0 else f"£{val:,.{decimals}f}"}


def _iso(d) -> str | None:
    if d is None:
        return None
    return d.date().isoformat() if isinstance(d, datetime) else (d.isoformat() if hasattr(d, "isoformat") else str(d))


# ── get_spend_by_weekday ───────────────────────────────────────────────────

def weekday_aggregate(txns: list[dict], kind_map: dict) -> dict:
    """Pure: per weekday spend, on the same flow definition bucket_transactions uses.
    Returns {weekday_index: {"spent": float, "payments": int}}."""
    from app.services.spending import REFUND, SPEND, classify_flow

    out = {i: {"spent": 0.0, "payments": 0} for i in range(7)}
    for t in txns:
        flow = classify_flow(kind_map, t["category"], t["debit"], bool(t.get("own_move")), bool(t.get("card_repayment")))
        if flow.kind not in (SPEND, REFUND):
            continue
        row = out[t["date"].weekday()]
        row["spent"] += t["amount"] if t["debit"] else -t["amount"]
        if t["debit"]:
            row["payments"] += 1
    return out


def _weekday_counts(start: date, end: date) -> list[int]:
    counts = [0] * 7
    d = start
    while d <= end:
        counts[d.weekday()] += 1
        d += timedelta(days=1)
    return counts


async def exec_get_spend_by_weekday(uid: str, months=None) -> dict:
    from app.services import penny_period
    from app.services.categories import get_category_kinds
    from app.services.penny_tools import _clean_months, _pay_period_dict
    from app.services.spend_verdict import _load_period_txns, compute_spend_verdict

    today = timeutil.user_today()
    try:
        n = _clean_months(months)
        if n:
            period = penny_period.window_period(n, today)
        else:
            verdict = await compute_spend_verdict(uid, offset=0)
            period = _pay_period_dict(verdict.get("period") or {})
        start = date.fromisoformat(period["start"])
        end = min(date.fromisoformat(period["end"]), today)
        txns = await _load_period_txns(uid, start, end)
        kind_map = await get_category_kinds(uid)
    except Exception:
        logger.exception("penny_app_reads: get_spend_by_weekday failed for %s", uid)
        return {"error": "weekday spend lookup failed"}
    agg = weekday_aggregate(txns, kind_map)
    counts = _weekday_counts(start, end)
    total = sum(r["spent"] for r in agg.values())
    payments = sum(r["payments"] for r in agg.values())
    rows = []
    for i, name in enumerate(WEEKDAYS):
        spent, days = agg[i]["spent"], counts[i]
        rows.append({
            "weekday": name,
            "spent": _money(spent),
            "payments_count": agg[i]["payments"],
            "days_in_period": days,
            "average_per_day": _money(spent / days) if days else None,
        })
    result: dict = {
        "period": period,
        "weekdays": rows,
        "total": _money(total),
        "payments_count": payments,
        "note": ("Excludes income and money moved between your own accounts, as on the Spend page. "
                 "Refunds are netted off the day they landed. The weekday totals add up to the total."),
    }
    if payments:
        result["highest_by_total"] = WEEKDAYS[max(range(7), key=lambda i: (agg[i]["spent"], -i))]
        avgs = {i: agg[i]["spent"] / counts[i] for i in range(7) if counts[i]}
        if avgs:
            best = max(avgs, key=lambda i: (avgs[i], -i))
            result["highest_by_average"] = WEEKDAYS[best]
    else:
        result["note"] = "No spending in this period. " + result["note"]
    return result


# ── get_transfer_review ────────────────────────────────────────────────────

_CAP = 10
_WHERE = "Open Review transfers from the banner on Spend, or from Penny's Review transfers chip."


def _evidence_reason(evidence, account_names: dict) -> str:
    kind = (evidence or {}).get("kind") if isinstance(evidence, dict) else None
    if kind == "account":
        name = account_names.get(str(evidence.get("account_id")))
        return f"The payee details match your own account{' ' + name if name else ''}."
    if kind == "name":
        return "The payee name matches yours, so it may be your own money moving."
    return "It looks like your own money moving between accounts."


def _text(value, limit: int = 80) -> str | None:
    s = " ".join(str(value or "").split())
    return (s[:limit] if s else None)


async def exec_get_transfer_review(uid: str) -> dict:
    try:
        from app.routers.accounts import get_accounts as _route_get_accounts
        from app.routers.analytics import _group_miscategorised, get_review_state
        from app.services.account_names import display_account_name

        state = await get_review_state(uid)
        accounts = await _route_get_accounts(user={"email": uid})
    except Exception:
        logger.exception("penny_app_reads: get_transfer_review failed for %s", uid)
        return {"error": "transfer review lookup failed"}
    names = {str(a.id): display_account_name(a.name) for a in accounts}
    pairs = state.get("pairs") or []
    separate = state.get("separate_items") or []
    groups = _group_miscategorised(state.get("flagged") or [])[:50]

    pair_rows = []
    for p in pairs[:_CAP]:
        c, d = p.get("credit") or {}, p.get("debit") or {}
        row = {
            "kind": "possible_same_transfer",
            "amount": _money(c.get("amount") if c.get("amount") is not None else d.get("amount")),
            "from_account": names.get(str(d.get("account_id"))),
            "to_account": names.get(str(c.get("account_id"))),
            "out_date": _iso(d.get("date")),
            "in_date": _iso(c.get("date")),
            "out_description": _text(d.get("merchant_name") or d.get("description")),
            "in_description": _text(c.get("merchant_name") or c.get("description")),
            "occurrences": int((p.get("series") or {}).get("count") or 1),
            "reason": p.get("ai_reason") or "Same amount, around the same time, in two of your accounts.",
        }
        pair_rows.append(row)
    group_rows = []
    for g in groups[:_CAP]:
        group_rows.append({
            "kind": "looks_like_own_transfer_in_a_spending_category",
            "payee": _text(g.get("merchant_name") or g.get("description")),
            "occurrences": int(g.get("count") or 1),
            "latest_amount": _money(g.get("amount")),
            "latest_date": g.get("date"),
            "first_date": g.get("first_date"),
            "filed_as": g.get("category"),
            "account": names.get(str(g.get("account_id"))),
            "reason": _evidence_reason(g.get("reason"), names),
        })
    sep_rows = []
    for s in separate[:_CAP]:
        sep_rows.append({
            "kind": "reviewed_separately",
            "payee": _text(s.get("merchant_name") or s.get("description")),
            "amount": _money(s.get("amount")),
            "date": s.get("date"),
            "account": names.get(str(s.get("account_id"))),
            "reason": "You chose to review this payment on its own.",
        })
    waiting = len(groups) + len(pairs) + len(separate)  # the sheet's own count
    result = {
        "waiting_count": waiting,
        "possible_same_transfers": pair_rows,
        "possible_same_transfers_count": len(pairs),
        "own_transfers_in_spending": group_rows,
        "own_transfers_in_spending_count": len(groups),
        "reviewed_separately": sep_rows,
        "reviewed_separately_count": len(separate),
        "where": _WHERE,
        "note": ("This is only what the Review transfers sheet is asking about. Other transfers in the "
                 "transaction list are not waiting for a decision. I cannot confirm, dismiss or "
                 "recategorise any of these: that is done on the sheet."),
    }
    if len(pairs) > _CAP or len(groups) > _CAP or len(separate) > _CAP:
        result["capped_at"] = _CAP
    if not waiting:
        result["note"] = "Nothing is waiting in Review transfers. " + result["note"]
    return result


# ── get_grow_ladder ────────────────────────────────────────────────────────

async def exec_get_grow_ladder(uid: str) -> dict:
    try:
        from app.routers.grow import grow_view

        grow = await grow_view(user={"email": uid})
    except Exception:
        logger.exception("penny_app_reads: get_grow_ladder failed for %s", uid)
        return {"error": "grow ladder lookup failed"}
    rungs = [
        {"key": r.get("key"), "title": r.get("title"), "state": r.get("state"), "detail": r.get("detail")}
        for r in (grow.get("ladder") or [])
    ]
    active = next((r["title"] for r in rungs if r["state"] == "active"), None)
    gate = grow.get("period_gate") or {}
    result = {
        "rungs": rungs,
        "active_rung": active,
        "period_gate": {
            "short": bool(gate.get("short")),
            "to_cover": _money(gate.get("to_cover")),
            "period_end": gate.get("period_end"),
        },
        "where": "The ladder is on Planning.",
        "note": ("State is decided by the app: done, active (the first unmet rung) or locked (it comes after the "
                 "active rung, or the data it needs is missing). Savings held do not by themselves make a rung done."),
    }
    if not rungs:
        result["note"] = "No ladder is available yet. " + result["note"]
    return result


# ── get_receipts ───────────────────────────────────────────────────────────

_RECEIPT_ITEM_CAP = 40


def _receipt_money(value, currency: str) -> dict | None:
    if not isinstance(value, (int, float)):
        return None
    if (currency or "GBP") == "GBP":
        return _money(value)
    return {"raw": round(float(value), 2), "formatted": f"{currency} {abs(float(value)):,.2f}"}


def _receipt_date(raw) -> tuple[str | None, str | None]:
    try:
        d = date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None, None
    return d.isoformat(), WEEKDAYS[d.weekday()]


def build_receipts(docs: list[dict], shop=None, item=None, date_from=None, date_to=None, limit=10) -> dict:
    """Pure: filter and shape stored basket docs (already user scoped, newest first)."""
    try:
        cap = max(1, min(20, int(limit)))
    except (TypeError, ValueError):
        cap = 10
    shop_q = str(shop or "").strip().lower()
    item_q = str(item or "").strip().lower()
    d_from, d_to = str(date_from or "")[:10], str(date_to or "")[:10]
    out = []
    matched = 0
    docs = sorted(docs, key=lambda d: str(d.get("purchased_at") or "")[:10], reverse=True)  # newest receipt date first
    for doc in docs:
        iso, weekday = _receipt_date(doc.get("purchased_at"))
        if shop_q and shop_q not in str(doc.get("shop") or "").lower():
            continue
        if d_from and (not iso or iso < d_from):
            continue
        if d_to and (not iso or iso > d_to):
            continue
        items = [it for it in (doc.get("items") or []) if isinstance(it, dict)]
        if item_q:
            items = [it for it in items if item_q in str(it.get("name") or "").lower()]
            if not items:
                continue
        matched += 1
        if len(out) >= cap:
            continue
        cur = doc.get("currency") or "GBP"
        out.append({
            "shop": _text(doc.get("shop"), 60),
            "date": iso,
            "weekday": weekday,
            "date_estimated": bool(doc.get("date_estimated")),
            "total": _receipt_money(doc.get("total"), cur),
            "item_count": int(doc.get("item_count") or len(doc.get("items") or [])),
            "items": [
                {
                    "name": _text(it.get("name"), 120),
                    "qty": it.get("qty"),
                    "line_price": _receipt_money(it.get("line_price"), cur),
                    "category": it.get("category"),
                }
                for it in items[:_RECEIPT_ITEM_CAP]
            ],
            "items_shown": min(len(items), _RECEIPT_ITEM_CAP),
        })
    result: dict = {
        "receipts": out,
        "count": len(out),
        "matched": matched,
        "note": ("Items are what the receipt scan read from a photo. Receipts are not linked to bank "
                 "transactions, so a transaction amount is never a receipt line."),
        "where": "Receipts are on the Receipts screen, where a receipt is scanned from a photo.",
    }
    if not out:
        result["note"] = "No scanned receipt matches. " + result["note"]
    return result


async def exec_get_receipts(uid: str, shop=None, item=None, date_from=None, date_to=None, limit=None) -> dict:
    try:
        from app.db.collections import shopping_baskets_col

        docs = await shopping_baskets_col.find({"user_id": uid}).sort("created_at", -1).to_list(200)
    except Exception:
        logger.exception("penny_app_reads: get_receipts failed for %s", uid)
        return {"error": "receipts lookup failed"}
    return build_receipts(docs, shop, item, date_from, date_to, limit if limit is not None else 10)


# ── explain topic: security_and_data ───────────────────────────────────────

# (source, section, sentence copied verbatim from that file). The test reads the files and
# checks every sentence appears in them, so the copy cannot drift from the documents.
SECURITY_DATA_SOURCES = [
    ("PRIVACY.md", "1. Who we are",
     "We never initiate payments and we never move your money."),
    ("PRIVACY.md", "4. Open banking and your consent",
     "We only access data covered by that consent."),
    ("PRIVACY.md", "4. Open banking and your consent",
     "You can withdraw consent and disconnect a bank account at any time from within the app."),
    ("PRIVACY.md", "5. AI processing",
     "We do not send account numbers, sort codes, IBANs or card numbers to any AI provider."),
    ("PRIVACY.md", "12. Security",
     "Bank access tokens are encrypted at rest using AES encryption."),
    ("PRIVACY.md", "12. Security",
     "Data is encrypted in transit using TLS."),
    ("PRIVACY.md", "12. Security",
     "Backups are encrypted and taken nightly."),
    ("PRIVACY.md", "9. How long we keep data",
     "Deleted within 30 days of account closure, consent withdrawal, or bank disconnection"),
    ("SECURITY.md", "2. Security controls (summary)",
     "MongoDB Atlas, access-controlled, hosted in a UK/EU region."),
    ("PRIVACY.md", "16. How to contact us and how to complain",
     "Email: info@auriqltd.co.uk"),
]

SECURITY_DATA_COPY = (
    "Only what Sorted's privacy and security policies say, not a guarantee beyond them. "
    "\"We never initiate payments and we never move your money.\" \"We only access data covered by that consent.\" "
    "\"You can withdraw consent and disconnect a bank account at any time from within the app.\" (Privacy policy, sections 1 and 4) "
    "\"Bank access tokens are encrypted at rest using AES encryption.\" \"Data is encrypted in transit using TLS.\" "
    "\"Backups are encrypted and taken nightly.\" (Privacy policy, section 12) "
    "\"We do not send account numbers, sort codes, IBANs or card numbers to any AI provider.\" (Privacy policy, section 5) "
    "The security policy lists the database as \"MongoDB Atlas, access-controlled, hosted in a UK/EU region.\" (section 2) "
    "Account and transaction data is \"Deleted within 30 days of account closure, consent withdrawal, or bank disconnection\" (Privacy policy, section 9). "
    "I cannot say more than that: for anything else, email info@auriqltd.co.uk (Privacy policy, section 16)."
)
