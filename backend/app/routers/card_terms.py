"""Card terms capture — phase 1 of the debt planner.

Open-banking AIS never provides card terms (APR, promo rate windows, BT
offers), so terms are ASKED and the user's answer is the truth. We prefill
with the product's publicly advertised REPRESENTATIVE rate (FCA 51% rule:
representative ≠ the user's actual rate — responses carry that distinction
so the frontend can phrase honestly). The user confirms or corrects, and
the user owns their corrections (BEHAVIOURS.md).

A card can carry multiple concurrent promo windows (e.g. 0 % purchases
until one date AND 0 % balance transfers until another). These are stored
as a list under the ``promos`` key. Legacy docs that still carry the flat
on_promo/promo_kind/promo_end shape are mapped on read; they are fully
migrated to the new shape on the next user-initiated save.
"""
from datetime import date, datetime, timezone
from math import isfinite
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.core.auth import current_user
from app.core import timeutil
from app.db.collections import accounts_col, card_terms_col
from app.services.account_kinds import is_credit_card_account
from app.services.counted_accounts import is_excluded
from app.services.card_offer_extract import CappedUploadRoute
from app.services.card_statements import mask_long_digits as _mask_long_digits, normalise_match_rule as _normalise_match_rule
from app.services.card_rates import (
    derive_product_identity,
    is_ask_eligible,
    lookup_product_rate,
)

router = APIRouter(tags=["card-terms"])

# Honest phrasing hook for the frontend — a product's advertised figure, not
# the user's own rate.
_RATE_NOTE = (
    "Representative APR: the advertised rate at least 51% of accepted "
    "applicants get. Yours may be different; you can correct it."
)


def _clean(s) -> str:
    return " ".join(str(s or "").split())


class BtOffer(BaseModel):
    ends: Optional[str] = None      # ISO date
    fee_pct: Optional[float] = None
    note: Optional[str] = None


class PaymentMatch(BaseModel):
    """G413: which of the paying account's payments is this card's bill.

    "contains" needs `text` (for example the tail of a card reference);
    "payment" needs `series_key` (a payment the user picked from that account).
    """
    kind: Literal["contains", "payment", "exact"]
    text: Optional[str] = None
    series_key: Optional[str] = None
    label: Optional[str] = None
    fingerprint: Optional[str] = None
    salt: Optional[str] = None


OFFER_TYPES = ("purchase", "balance_transfer", "money_transfer", "cash")
# G470: an offer's own type maps onto the older three-value `kind` every reader
# (debt planner, Left to spend, Penny, cards UI) already understands.
_OFFER_TYPE_KIND = {
    "purchase": "purchases", "balance_transfer": "balance_transfer",
    "money_transfer": "balance_transfer", "cash": "balance_transfer",
}


class CardPromo(BaseModel):
    kind: Literal["purchases", "balance_transfer", "both"]
    apr_pct: float = 0.0
    until: Optional[str] = None   # ISO date — required, validated in _normalise_promos
    # G470: optional per-offer facts read from a statement. Absent on every
    # older document, which reads exactly as before.
    offer_type: Optional[Literal["purchase", "balance_transfer", "money_transfer", "cash"]] = None
    balance: Optional[float] = None          # outstanding on this offer, GBP
    revert_apr_pct: Optional[float] = None   # rate after the offer ends
    as_of: Optional[str] = None              # ISO statement date the figures are from
    id: Optional[str] = Field(default=None, max_length=40)  # G470: stable reference, assigned when absent


def _promo_id(p: dict) -> str:
    """A stable short id for a promo that has none stored. Derived from its own
    content, so the same stored promo always reads with the same id, and the id
    written on the next save equals the one that was read."""
    import hashlib
    basis = "|".join(str(x) for x in (
        p.get("kind"), p.get("until"), round(float(p.get("apr_pct") or 0), 2),
        p.get("offer_type") or "", round(float(p["balance"]), 2) if p.get("balance") is not None else "",
    ))
    return "p" + hashlib.sha1(basis.encode()).hexdigest()[:9]


def _promo_dup_key(p: dict) -> tuple:
    """Two promos with the same key are duplicates. Older promos are told apart
    by kind and end date; statement offers also by type and balance."""
    if any(p.get(k) is not None for k in ("offer_type", "balance", "revert_apr_pct", "as_of")):
        return (p.get("kind"), p.get("until"), p.get("offer_type"), p.get("balance"))
    return (p.get("kind"), p.get("until"))


def _promos_with_ids(promos: list) -> list[dict]:
    """The promos as stored, each carrying its id (lazily assigned on read)."""
    out = []
    for p in promos:
        if not isinstance(p, dict):
            continue
        out.append(p if p.get("id") else {**p, "id": _promo_id(p)})
    return out


async def _user_credit_cards(uid: str) -> list[dict]:
    """Every credit-card account for this user — TrueLayer and Finexer rows
    both live in accounts_col (unified collections)."""
    raw = await accounts_col.find({"user_id": uid}).to_list(None)
    return [a for a in raw if is_credit_card_account(a)]


def _promos_from_legacy(on_promo, promo_kind, promo_end) -> list[dict]:
    """Map the old flat promo triple into the new promos list format.

    Used both on read (legacy docs) and when an old client POSTs the flat
    fields. A missing promo_kind falls back to "purchases" — the old form
    required a kind before saving, so a missing value is a near-impossible
    edge case; "purchases" is the most conservative claim.
    """
    if on_promo and promo_end:
        return [{"kind": promo_kind or "purchases", "apr_pct": 0.0, "until": promo_end}]
    return []


def _serialise_override(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    amount, close = raw.get("amount"), raw.get("close_date")
    if not isinstance(close, str) or isinstance(amount, bool) or not isinstance(amount, (int, float)) or not isfinite(amount):
        return None
    return {"close_date": close, "amount": round(float(amount), 2)}


def _serialize_terms(doc: dict | None) -> dict | None:
    if not doc:
        return None
    confirmed_at = doc.get("confirmed_at")
    # New shape wins; legacy docs are mapped on read — legacy keys are NOT
    # forwarded to callers.
    stored_promos = doc.get("promos")
    if isinstance(stored_promos, list):
        promos = stored_promos
    else:
        promos = _promos_from_legacy(
            doc.get("on_promo"), doc.get("promo_kind"), doc.get("promo_end")
        )
    promos = _promos_with_ids(promos)
    return {
        "apr_pct": doc.get("apr_pct"),
        # G470: absent on older documents, which reads as not known.
        "cash_apr_pct": doc.get("cash_apr_pct"),
        "rates_as_of": doc.get("rates_as_of"),
        "promos": promos,
        "min_payment_note": doc.get("min_payment_note"),
        "bt_offers": doc.get("bt_offers") or [],
        "status": doc.get("status"),
        "confirmed_at": confirmed_at.isoformat() if isinstance(confirmed_at, datetime) else confirmed_at,
        "product_key": doc.get("product_key"),
        "usage": doc.get("usage") if doc.get("usage") in ("clear_monthly", "carry") else None,
        # G412: these are optional facts from the card statement.  An absent
        # legacy field is deliberately indistinguishable from an unanswered
        # new field, rather than inventing a payment or a statement date.
        "statement_close_day": doc.get("statement_close_day"),
        "payment_due_day": doc.get("payment_due_day"),
        "payment_due_days_after_close": doc.get("payment_due_days_after_close"),
        "payment_method": doc.get("payment_method") if doc.get("payment_method") in ("full", "minimum", "fixed", "manual") else None,
        "payment_account_id": str(doc["payment_account_id"]) if doc.get("payment_account_id") is not None else None,
        "fixed_payment_amount": doc.get("fixed_payment_amount"),
        # G413: absent on every legacy document, which reads as no rule.
        "payment_match": _normalise_match_rule(doc.get("payment_match")),
        # G441: the person's own amount for one statement; absent reads as none.
        "statement_amount_override": _serialise_override(doc.get("statement_amount_override")),
    }


@router.get("/card-terms")
async def list_card_terms(user: dict = Depends(current_user)):
    uid = user["email"]
    cards = await _user_credit_cards(uid)
    docs = {
        str(d.get("account_id")): d
        async for d in card_terms_col.find({"user_id": uid})
        if d.get("account_id") is not None
    }
    now = datetime.utcnow()
    # The canonical engine calculates bills from transactions only when the
    # statement facts are complete.  It is intentionally optional here: a
    # terms read remains useful if old data or an engine read is unavailable.
    statement_bills: dict[str, dict] = {}
    configured_ids: set[str] = set()
    try:
        from app.services.card_statements import has_statement_dates, load_statement_bills
        configured_ids = {
            str(aid) for aid, doc in docs.items()
            if doc and has_statement_dates(doc)
        }
        if configured_ids:
            statement_bills = await load_statement_bills(
                uid, cards=cards, terms=docs, today=timeutil.user_today()
            )
    except Exception:
        # No invented statement amount.  The saved terms remain readable and
        # the client can honestly show that an estimate is unavailable.
        configured_ids = set()
        statement_bills = {}
    out = []
    for a in cards:
        aid = str(a["_id"])
        doc = docs.get(aid)
        out.append({
            "account_id": aid,
            "name": _clean(a.get("nickname") or a.get("display_name") or a.get("name")) or "Credit card",
            "provider": a.get("provider") or a.get("provider_id") or "",
            "balance": float(a.get("balance") or 0.0),
            "currency": a.get("currency") or "GBP",
            "source": a.get("source") or "truelayer",
            # A181: the bank-reported card class kept on the account at sync; never guessed from the name.
            "card_class": str(a.get("finexer_class") or "").strip().lower() or None,
            "terms": _serialize_terms(doc),
            "statement_bill": statement_bills.get(aid) if aid in configured_ids else None,
            "ask_eligible": is_ask_eligible(doc, now),
        })
    return {"status": "ok", "cards": out, "rate_note": _RATE_NOTE}


async def _owned_card_or_404(uid: str, account_id: str) -> dict:
    acc = await accounts_col.find_one({"_id": account_id, "user_id": uid})
    if not acc or not is_credit_card_account(acc):
        raise HTTPException(404, "No such credit-card account")
    return acc


@router.get("/card-terms/{account_id}/recent-payments")
async def recent_payer_payments(account_id: str, payer_id: str, user: dict = Depends(current_user)):
    """G413: the paying account's recent payments, one row per recurring
    series, so a person can pick the one that is this card's bill. Read only,
    scoped to the signed-in user, and the payer must be one of their own
    counted cash accounts. Narratives are the user's own, shortened."""
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    payer_id = _clean(payer_id)
    try:
        from bson import ObjectId
        keys = [payer_id, ObjectId(payer_id)] if ObjectId.is_valid(payer_id) else [payer_id]
    except Exception:
        keys = [payer_id]
    payer = await accounts_col.find_one({"_id": {"$in": keys}, "user_id": uid})
    if not payer or is_credit_card_account(payer) or is_excluded(payer):
        raise HTTPException(422, "Choose one of your counted current accounts")
    from datetime import time, timedelta, timezone
    from app.db.collections import transactions_col
    from app.services.own_account_transfers import series_key
    cutoff = datetime.combine(timeutil.user_today() - timedelta(days=100), time.min, tzinfo=timezone.utc)
    rows = await transactions_col.find(
        {"user_id": uid, "account_id": str(payer["_id"]), "transaction_type": "debit", "date": {"$gte": cutoff}},
        {"description": 1, "merchant_name": 1, "amount": 1, "date": 1, "own_transfer_match": 1},
    ).to_list(None)
    rows.sort(key=lambda r: r.get("date") or datetime.min, reverse=True)
    seen: dict[str, dict] = {}
    for r in rows:
        key = series_key(r)
        if not key or key in seen:
            continue
        seen[key] = {
            "series_key": key,
            "label": _mask_long_digits(_clean(r.get("description") or r.get("merchant_name") or key))[:80],
            "last_amount": round(abs(float(r.get("amount") or 0.0)), 2),
            "last_date": (r["date"].date() if isinstance(r.get("date"), datetime) else r.get("date")).isoformat() if r.get("date") else None,
        }
        if len(seen) >= 30:
            break
    return {"status": "ok", "payments": list(seen.values())}


@router.post("/card-terms/{account_id}/lookup")
async def lookup_card_terms(account_id: str, user: dict = Depends(current_user)):
    """Product identification + cached-or-fresh representative-APR prefill.

    Never 500s on a Tavily failure — a failed lookup degrades to
    {status: "not_found"} and the user types the rate themselves.
    """
    uid = user["email"]
    acc = await _owned_card_or_404(uid, account_id)
    identity = derive_product_identity(acc)
    result = await lookup_product_rate(identity)
    return {
        "status": "ok",
        "product_key": result["product_key"],
        "display_name": result["display_name"],
        "representative_apr": result["representative_apr"],
        "stale": result["stale"],
        "candidates": result["candidates"],
        "lookup_status": result["status"],
        "source_url": result["source_url"],
        "ambiguous": identity["ambiguous"],
        "rate_basis": "representative",
        "rate_note": _RATE_NOTE,
    }


class CardTermsBody(BaseModel):
    status: Literal["confirmed", "skipped"] = "confirmed"
    apr_pct: Optional[float] = None
    # Legacy-tolerance fields — old clients still post the flat promo triple;
    # new clients send promos instead.  Both are accepted; promos wins when
    # non-empty.
    on_promo: bool = False
    promo_kind: Optional[Literal["purchases", "balance_transfer", "both"]] = None
    promo_end: Optional[str] = None          # ISO date
    promos: list[CardPromo] = []
    min_payment_note: Optional[str] = None
    bt_offers: list[BtOffer] = []
    # Legacy-tolerance fields — kept for old clients
    bt_offer_available: Optional[bool] = None
    bt_offer_note: Optional[str] = None
    usage: Optional[Literal["clear_monthly", "carry"]] = None
    product_key: Optional[str] = None
    # Optional statement and payment facts.  We merge these against an
    # existing record below because old clients still save only APR/promos.
    # `StrictInt` deliberately rejects 12.5 and booleans rather than quietly
    # changing the user's date rule.
    statement_close_day: Optional[StrictInt] = None
    payment_due_day: Optional[StrictInt] = None
    payment_due_days_after_close: Optional[StrictInt] = None
    payment_method: Optional[Literal["full", "minimum", "fixed", "manual"]] = None
    payment_account_id: Optional[str] = None
    fixed_payment_amount: Optional[float] = None
    payment_match: Optional[PaymentMatch] = None
    # G470: optional; carried forward from the stored document when not sent.
    cash_apr_pct: Optional[float] = None

    @field_validator("fixed_payment_amount", mode="before")
    @classmethod
    def _fixed_payment_amount_is_not_bool(cls, value):
        # `bool` is a Python `int`, and Pydantic's ordinary float coercion
        # would otherwise turn True into £1.00.  It is not a money amount.
        if isinstance(value, bool):
            raise ValueError("fixed_payment_amount must be a number")
        return value


class CardPaymentBody(BaseModel):
    """A scoped payment mutation cannot name or erase any rates fields."""
    model_config = ConfigDict(extra="forbid")
    statement_close_day: Optional[StrictInt] = None
    payment_due_day: Optional[StrictInt] = None
    payment_due_days_after_close: Optional[StrictInt] = None
    payment_method: Optional[Literal["full", "minimum", "fixed", "manual"]] = None
    payment_account_id: Optional[str] = None
    fixed_payment_amount: Optional[float] = None
    payment_match: Optional[PaymentMatch] = None

    @field_validator("fixed_payment_amount", mode="before")
    @classmethod
    def _not_bool(cls, value):
        if isinstance(value, bool):
            raise ValueError("fixed_payment_amount must be a number")
        return value


class CardRatesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["confirmed", "skipped"] = "confirmed"
    apr_pct: Optional[float] = None
    promos: list[CardPromo] = []
    min_payment_note: Optional[str] = None
    bt_offers: list[BtOffer] = []
    product_key: Optional[str] = None
    # Retain the rates-only legacy aliases understood by the shared normalisers.
    on_promo: bool = False
    promo_kind: Optional[Literal["purchases", "balance_transfer", "both"]] = None
    promo_end: Optional[str] = None
    bt_offer_available: Optional[bool] = None
    bt_offer_note: Optional[str] = None
    cash_apr_pct: Optional[float] = None


class CardPaymentHistoryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payer_id: str
    query: str = Field(default="", max_length=240)
    offset: StrictInt = Field(default=0, ge=0)


class CardPaymentPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payer_id: str
    rule: Optional[PaymentMatch] = None


_PAYMENT_FIELDS = (
    "statement_close_day",
    "payment_due_day",
    "payment_due_days_after_close",
    "payment_method",
    "payment_account_id",
    "fixed_payment_amount",
    "payment_match",
)


def _submitted(body: CardTermsBody, field: str) -> bool:
    """Did this request name a new payment field?

    `model_fields_set` distinguishes a legacy client omitting an optional
    field from a user deliberately clearing it with JSON null.  The latter
    must win, otherwise a person could never remove a statement setting.
    """
    return field in body.model_fields_set


def normalise_payment_settings(existing: dict | None, body: CardTermsBody) -> dict:
    """Merge the new optional payment facts without losing legacy settings."""
    existing = existing or {}
    merged = {
        field: getattr(body, field) if _submitted(body, field) else existing.get(field)
        for field in _PAYMENT_FIELDS
    }
    match = merged.get("payment_match")
    if isinstance(match, BaseModel):
        match = match.model_dump(exclude_none=True)
    merged["payment_match"] = match
    return merged


async def _validate_payment_settings(
    uid: str, settings: dict, *, validate_source: bool = True
) -> dict:
    """Validate a merged statement-payment record before writing anything.

    An incomplete record is valid: Open Banking does not supply statement
    dates, and a partial answer must not create a guessed bill.  Once a
    source account is chosen it must be the user's included, connected GBP
    cash account, never the card itself or another customer's account.
    """
    close_day = settings["statement_close_day"]
    due_day = settings["payment_due_day"]
    due_offset = settings["payment_due_days_after_close"]
    method = settings["payment_method"]
    fixed = settings["fixed_payment_amount"]

    if close_day is not None and (isinstance(close_day, bool) or not isinstance(close_day, int) or not 1 <= close_day <= 31):
        raise HTTPException(400, "statement_close_day must be between 1 and 31")
    if due_day is not None and (isinstance(due_day, bool) or not isinstance(due_day, int) or not 1 <= due_day <= 31):
        raise HTTPException(400, "payment_due_day must be between 1 and 31")
    if due_offset is not None and (isinstance(due_offset, bool) or not isinstance(due_offset, int) or not 1 <= due_offset <= 366):
        raise HTTPException(400, "payment_due_days_after_close must be between 1 and 366")
    if due_day is not None and due_offset is not None:
        raise HTTPException(400, "choose either payment_due_day or payment_due_days_after_close")
    if method is not None and method not in ("full", "minimum", "fixed", "manual"):
        raise HTTPException(400, "payment_method is not recognised")
    if fixed is not None and (isinstance(fixed, bool) or not isinstance(fixed, (int, float)) or not isfinite(fixed) or fixed <= 0):
        raise HTTPException(400, "fixed_payment_amount must be greater than 0")
    if method == "fixed" and fixed is None:
        raise HTTPException(400, "fixed_payment_amount is required for a fixed payment")
    if method != "fixed" and fixed is not None:
        raise HTTPException(400, "fixed_payment_amount is only used for a fixed payment")

    source_id = _clean(settings["payment_account_id"])
    settings["payment_account_id"] = source_id or None
    # G413: the match rule names a payment from the paying account, so it
    # needs that account, and must be one of the two supported shapes.
    raw_match = settings.get("payment_match")
    if raw_match is None:
        settings["payment_match"] = None
    else:
        match = _normalise_match_rule(raw_match)
        if match is None:
            raise HTTPException(400, "payment_match needs some text (at least 3 letters or digits) or a chosen payment")
        if not source_id:
            raise HTTPException(422, "Choose the paying account before adding a payment match rule")
        settings["payment_match"] = match
    if not source_id:
        return settings
    # An APR or promo-only legacy save must not become impossible merely
    # because a once-selected current account has since been disconnected.
    # The stored source remains an honest historical answer; the statement
    # engine will surface it as unavailable.  A person selecting a source in
    # this request is always checked afresh below.
    if not validate_source:
        return settings

    # Account ids may be either strings or ObjectIds depending on the bank
    # provider.  Import lazily so the route remains simple under test fakes.
    try:
        from bson import ObjectId
        source_keys = [source_id, ObjectId(source_id)] if ObjectId.is_valid(source_id) else [source_id]
    except Exception:
        source_keys = [source_id]
    source = await accounts_col.find_one({"_id": {"$in": source_keys}, "user_id": uid})
    if not source:
        raise HTTPException(422, "Choose one of your connected current accounts")
    if str(source.get("currency") or "GBP").upper() != "GBP":
        raise HTTPException(422, "Choose a GBP current account")
    if is_credit_card_account(source) or is_excluded(source):
        raise HTTPException(422, "Choose a counted current account")
    # Savings/ISA pots and debt accounts are not cash payment sources.  The
    # current-account classifier accepts a bare bank type, but the explicit
    # savings/debt checks keep that fallback from admitting a savings pot.
    from app.services.account_kinds import is_current_account, is_debt_account, is_savings_account
    if not is_current_account(source) or is_savings_account(source) or is_debt_account(source):
        raise HTTPException(422, "Choose a counted current account")
    return settings


def _normalise_promos(body: "CardTermsBody") -> list[dict]:
    """Validate and normalise the promos list from the request body.

    If body.promos is empty and body.on_promo is true, maps the legacy flat
    triple into a single-element list first (preserving old-client behaviour).
    Returns a list of plain dicts {"kind", "apr_pct", "until"}.
    """
    promos = list(body.promos)

    if not promos:
        if body.on_promo:
            # Preserve old-client error for missing promo_end
            if not body.promo_end:
                raise HTTPException(400, "promo_end is required when on_promo")
            raw = _promos_from_legacy(body.on_promo, body.promo_kind, body.promo_end)
            # _promos_from_legacy returns dicts; convert to CardPromo for uniform validation
            typed = []
            for r in raw:
                typed.append(CardPromo(**r))
            promos = typed

    if not promos:
        return []

    if len(promos) > 4:
        raise HTTPException(400, "at most 4 promo rates")

    result = []
    seen: set[tuple] = set()
    seen_ids: set[str] = set()
    for p in promos:
        extended = any(v is not None for v in (p.offer_type, p.balance, p.revert_apr_pct, p.as_of))
        # Validate apr_pct (statement offers may carry any rate up to 100)
        apr = p.apr_pct
        if not (0 <= apr <= (100 if extended else 30)):
            raise HTTPException(400, f"promo apr_pct must be between 0 and {100 if extended else 30}")
        apr = round(apr, 2)

        # Validate until — required
        until = p.until
        if not until:
            raise HTTPException(400, "until is required for each promo")
        try:
            until_d = date.fromisoformat(until)
        except ValueError:
            raise HTTPException(400, "until must be an ISO date (YYYY-MM-DD)")
        if until_d < timeutil.user_today():
            raise HTTPException(400, "until must be today or in the future")
        until = until_d.isoformat()

        item = {"kind": p.kind, "apr_pct": apr, "until": until}
        if extended:
            if p.offer_type is not None:
                item["offer_type"] = p.offer_type
            if p.balance is not None:
                if not isfinite(p.balance) or not 0 <= p.balance <= 10_000_000:
                    raise HTTPException(400, "balance must be between 0 and 10,000,000")
                item["balance"] = round(p.balance, 2)
            if p.revert_apr_pct is not None:
                if not isfinite(p.revert_apr_pct) or not 0 <= p.revert_apr_pct <= 100:
                    raise HTTPException(400, "revert_apr_pct must be between 0 and 100")
                item["revert_apr_pct"] = round(p.revert_apr_pct, 2)
            if p.as_of is not None:
                try:
                    as_of_d = date.fromisoformat(p.as_of)
                except ValueError:
                    raise HTTPException(400, "as_of must be an ISO date (YYYY-MM-DD)")
                if as_of_d > timeutil.user_today():
                    raise HTTPException(400, "as_of cannot be in the future")
                item["as_of"] = as_of_d.isoformat()

        # Duplicate check: same kind + same until is not allowed. Offers read
        # from a statement are told apart by type and balance as well.
        key = (p.kind, until) if not extended else (p.kind, until, p.offer_type, item.get("balance"))
        if key in seen:
            raise HTTPException(400, "two promos of the same kind must end on different dates")
        seen.add(key)

        item["id"] = p.id or _promo_id(item)
        if item["id"] in seen_ids:
            raise HTTPException(400, "two promos cannot share an id")
        seen_ids.add(item["id"])
        result.append(item)

    return result


def _normalise_bt_offers(body: "CardTermsBody") -> list[dict]:
    """Normalise bt_offers from the request body, with legacy fallback."""
    if not body.bt_offers and body.bt_offer_available is True:
        # Legacy mapping: single offer from the old flat fields
        note = _clean(body.bt_offer_note)
        return [{"ends": None, "fee_pct": None, "note": note[:120] if note else None}]

    offers = body.bt_offers
    if len(offers) > 6:
        raise HTTPException(400, "at most 6 balance-transfer offers")

    result = []
    for offer in offers:
        # Validate fee_pct
        fee_pct = offer.fee_pct
        if fee_pct is not None:
            if not (0 <= fee_pct <= 15):
                raise HTTPException(400, "fee_pct must be between 0 and 15")
            fee_pct = round(fee_pct, 2)

        # Validate ends
        ends = offer.ends
        if ends is not None:
            try:
                ends_d = date.fromisoformat(ends)
            except ValueError:
                raise HTTPException(400, "ends must be an ISO date (YYYY-MM-DD)")
            if ends_d < timeutil.user_today():
                raise HTTPException(400, "ends must be today or in the future")
            ends = ends_d.isoformat()

        # Clean note
        note = _clean(offer.note)
        note = note[:120] if note else None

        # Drop fully blank rows
        if ends is None and fee_pct is None and not note:
            continue

        result.append({"ends": ends, "fee_pct": fee_pct, "note": note})

    return result


def _checked_cash_apr(value) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isfinite(value) or not 0 <= value <= 100:
        raise HTTPException(400, "cash_apr_pct must be between 0 and 100")
    return round(float(value), 2)


def _cash_apr_for_save(body, existing: dict) -> Optional[float]:
    """G470: the cash rate is kept from the stored document unless this
    request names it, so older clients that never send it do not erase it."""
    if _submitted(body, "cash_apr_pct"):
        return _checked_cash_apr(body.cash_apr_pct)
    return existing.get("cash_apr_pct")


def _clip_note(s: Optional[str]) -> Optional[str]:
    s = _clean(s)
    return s[:300] if s else None


class OfferConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # With an id this updates that promo on the card; without one it is added.
    id: Optional[str] = Field(default=None, max_length=40)
    offer_type: Literal["purchase", "balance_transfer", "money_transfer", "cash"]
    apr_pct: float
    balance: Optional[float] = None
    ends: str
    revert_apr_pct: Optional[float] = None


class OffersConfirmBody(BaseModel):
    """The person's confirmed, possibly edited, proposal from /card-terms/extract."""
    model_config = ConfigDict(extra="forbid")
    statement_date: Optional[str] = None
    purchase_apr_pct: Optional[float] = None
    cash_apr_pct: Optional[float] = None
    # Merged into the card's existing promos: an offer with an id updates that
    # promo, one without is added. Nothing is removed unless its id is listed in
    # remove_ids.
    offers: list[OfferConfirm] = []
    remove_ids: list[str] = []


async def extract_card_offers(
    file: UploadFile,
    password: str = Form(default=""),
    user: dict = Depends(current_user),
):
    """G470: read a card statement PDF or a bank-app screenshot and PROPOSE the
    card's rates and offers. Saves nothing and this code keeps no file (see the
    module docstring of services/card_offer_extract.py for what the framework
    may spool). Not counted in the Statements tier's upload cap; metered as an
    LLM call. Declared before /card-terms/{account_id} so the path is not read
    as an account id."""
    from app.core.demo import assert_not_demo
    from app.services import card_offer_extract as extract
    uid = user["email"]
    assert_not_demo(uid)
    await extract.check_extract_allowed(uid)
    content = await file.read(extract.MAX_BYTES + 1)
    if not content:
        raise HTTPException(422, "That file is empty.")
    if len(content) > extract.MAX_BYTES:
        raise HTTPException(413, "That file is larger than 10 MB. Upload a smaller copy.")
    cards = await _user_credit_cards(uid)
    ids = [str(c["_id"]) for c in cards]
    promos_by_account = {}
    async for doc in card_terms_col.find({"user_id": uid, "account_id": {"$in": ids}}):
        promos_by_account[str(doc.get("account_id"))] = _serialize_terms(doc)["promos"]
    return await extract.extract_proposal(uid, content, password, cards, promos_by_account)


# Registered with a route class that refuses an oversized body before parsing it.
router.add_api_route("/card-terms/extract", extract_card_offers, methods=["POST"], route_class_override=CappedUploadRoute)


@router.post("/card-terms/{account_id}/offers/confirm")
async def confirm_card_offers(account_id: str, body: OffersConfirmBody, user: dict = Depends(current_user)):
    """G470: merge the confirmed proposal into this card's terms. Every field is
    validated here, whatever the client sent. Existing promos are kept unless
    updated by id or listed in remove_ids."""
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    today = timeutil.user_today()
    as_of = None
    if body.statement_date is not None:
        try:
            as_of_d = date.fromisoformat(body.statement_date)
        except ValueError:
            raise HTTPException(400, "statement_date must be an ISO date (YYYY-MM-DD)")
        if as_of_d > today:
            raise HTTPException(400, "statement_date cannot be in the future")
        as_of = as_of_d.isoformat()
    for label, v in (("purchase_apr_pct", body.purchase_apr_pct), ("cash_apr_pct", body.cash_apr_pct)):
        if v is not None and (not isfinite(v) or not 0 <= v <= 100):
            raise HTTPException(400, f"{label} must be between 0 and 100")

    existing_doc = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"}) or {}
    existing = _serialize_terms(existing_doc)["promos"] if existing_doc else []
    own_ids = {p["id"] for p in existing}
    remove = set(body.remove_ids)
    named = {o.id for o in body.offers if o.id}
    if (remove | named) - own_ids:
        raise HTTPException(400, "One of those offers is not on this card")
    if remove & named:
        raise HTTPException(400, "An offer cannot be both updated and removed")
    if len(named) != len([o for o in body.offers if o.id]):
        raise HTTPException(400, "An offer id appears twice")

    warnings: list[str] = []
    incoming: dict[str, dict] = {}   # id -> normalised promo
    added: list[dict] = []
    for o in body.offers:
        if not isfinite(o.apr_pct) or not 0 <= o.apr_pct <= 100:
            raise HTTPException(400, "apr_pct must be between 0 and 100")
        try:
            ends_d = date.fromisoformat(o.ends)
        except ValueError:
            raise HTTPException(400, "ends must be an ISO date (YYYY-MM-DD)")
        if ends_d < today:
            warnings.append(f"The offer that ended on {ends_d.isoformat()} was not saved.")
            continue
        promo = _normalise_promos(CardTermsBody(promos=[CardPromo(
            kind=_OFFER_TYPE_KIND[o.offer_type], apr_pct=o.apr_pct, until=o.ends, offer_type=o.offer_type,
            balance=o.balance, revert_apr_pct=o.revert_apr_pct, as_of=as_of, id=o.id,
        )]))[0]
        if o.id:
            incoming[o.id] = promo
        else:
            added.append(promo)

    merged = [incoming.get(p["id"], p) for p in existing if p["id"] not in remove] + added
    if len(merged) > 4:
        raise HTTPException(400, "A card can hold 4 offers. Remove one first, or update an existing offer instead of adding.")
    keys = set()
    for p in merged:
        key = _promo_dup_key(p)
        if key in keys:
            raise HTTPException(400, "Two offers on this card would be the same. Update or remove the existing one instead.")
        keys.add(key)

    updates: dict = {"status": "confirmed", "confirmed_at": datetime.now(timezone.utc)}  # naive-ok: persisted UTC confirmation audit timestamp, not a calendar decision.
    if body.offers or remove:
        updates["promos"] = merged
    if body.purchase_apr_pct is not None:
        updates["apr_pct"] = round(body.purchase_apr_pct, 2)
    if body.cash_apr_pct is not None:
        updates["cash_apr_pct"] = round(body.cash_apr_pct, 2)
    if as_of is not None:
        updates["rates_as_of"] = as_of
    defaults = {field: None for field in _PAYMENT_FIELDS}
    defaults.update(apr_pct=None, promos=[], min_payment_note=None, bt_offers=[], product_key=None, usage=None,
                    cash_apr_pct=None, rates_as_of=None)
    out = await _update_scoped_terms(uid, account_id, updates, defaults)
    out["warnings"] = warnings
    return out


@router.post("/card-terms/{account_id}")
async def save_card_terms(
    account_id: str, body: CardTermsBody, user: dict = Depends(current_user)
):
    """Confirm, correct, or skip ('Later') the terms for one card.

    Skipped records the explicit 'Later' so the ask doesn't nag every visit
    (re-ask eligibility after 14 days); everything else is stored null.

    On every confirmed save the full document is replaced (replace_one), so
    any legacy-shaped doc is fully migrated the first time the user re-saves —
    legacy keys vanish without any one-off data-migration pass.
    """
    uid = user["email"]
    card = await _owned_card_or_404(uid, account_id)
    existing = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"}) or {}

    now = datetime.utcnow()
    if body.status == "skipped":
        # A Later answer only defers rates/promos.  It cannot silently erase
        # statement/payment facts the person has already supplied.
        payment = {field: existing.get(field) for field in _PAYMENT_FIELDS}
        doc = {
            "_id": f"{uid}:{account_id}",
            "user_id": uid,
            "account_id": account_id,
            "apr_pct": None,
            "promos": [],
            "min_payment_note": None,
            "bt_offers": [],
            "status": "skipped",
            "confirmed_at": now,
            "product_key": body.product_key,
            "usage": existing.get("usage"),
            "statement_amount_override": existing.get("statement_amount_override"),
            "cash_apr_pct": None,
            "rates_as_of": None,
            **payment,
        }
    else:
        if body.apr_pct is not None and not (0 <= body.apr_pct <= 100):
            raise HTTPException(400, "apr_pct must be between 0 and 100")
        cash_apr = _cash_apr_for_save(body, existing)
        promos_list = _normalise_promos(body)
        bt_offers_list = _normalise_bt_offers(body)
        payment = await _validate_payment_settings(
            uid,
            normalise_payment_settings(existing, body),
            validate_source=_submitted(body, "payment_account_id"),
        )
        # A statement date alone is still useful on a foreign-currency card,
        # but a full/fixed GBP payment instruction would fabricate an FX-free
        # cash debit.  Keep APR and other card-term edits available until a
        # supported currency conversion model exists.
        payment_changed = any(_submitted(body, field) for field in _PAYMENT_FIELDS)
        if (
            payment_changed
            and payment["payment_method"] in ("full", "fixed")
            and payment["payment_account_id"]
            and str(card.get("currency") or "GBP").upper() != "GBP"
        ):
            raise HTTPException(422, "Card payments need a GBP card and GBP current account")
        # The older clear/carry question is now a derived compatibility field,
        # not a second answer in the UI.  A manual payment has no inferred
        # cadence, and a legacy request with no payment-method field retains
        # its existing explicit usage.
        usage = body.usage
        if payment["payment_method"] == "full":
            usage = "clear_monthly"
        elif payment["payment_method"] in ("minimum", "fixed"):
            usage = "carry"
        elif payment["payment_method"] == "manual":
            usage = None
        doc = {
            "_id": f"{uid}:{account_id}",
            "user_id": uid,
            "account_id": account_id,
            "apr_pct": round(float(body.apr_pct), 2) if body.apr_pct is not None else None,
            "promos": promos_list,
            "min_payment_note": _clip_note(body.min_payment_note),
            "bt_offers": bt_offers_list,
            "status": "confirmed",
            "confirmed_at": now,
            "product_key": body.product_key,
            "usage": usage,
            "statement_amount_override": existing.get("statement_amount_override"),
            "cash_apr_pct": cash_apr,
            "rates_as_of": existing.get("rates_as_of"),
            **payment,
        }

    # Full-document replace: legacy-shaped docs (on_promo/promo_kind/promo_end)
    # are completely overwritten the first time the user re-saves, migrating
    # them to the new shape in one step.  The _id is included in the
    # replacement doc so MongoDB preserves it.
    await card_terms_col.replace_one(
        {"_id": f"{uid}:{account_id}"}, doc, upsert=True
    )
    # Terms affect the companion ask (and future debt plans) — drop this
    # user's short-TTL response caches, same pattern as accounts.py writes.
    # G412's canonical statement-payment engine reads live card terms rather
    # than recurrence-cache data.  Use the established H145 refresh path so
    # the acknowledged save invalidates every money response before return;
    # it degrades safely if cache warm-up cannot complete.
    from app.routers.analytics import _refresh_after_override
    await _refresh_after_override(uid)
    return {"status": "ok", "terms": _serialize_terms(doc)}


async def _rival_payment_rules(uid: str, account_id: str, payer_id: str) -> list[dict]:
    cards = {str(row["_id"]) for row in await accounts_col.find({"user_id": uid}).to_list(None)
             if is_credit_card_account(row)}
    rules = []
    async for doc in card_terms_col.find({"user_id": uid}):
        other_id = str(doc.get("account_id") or "")
        if other_id == account_id or other_id not in cards or str(doc.get("payment_account_id") or "") != payer_id:
            continue
        rule = _normalise_match_rule(doc.get("payment_match"))
        if rule:
            rules.append(rule)
    return rules


async def _payment_match_evidence(uid: str, account_id: str, payer_id: str, rule: dict | None) -> dict:
    from app.services import card_payment_matching as matching
    payer = await matching.owned_payment_account(uid, payer_id)
    rows, meta = await matching.load_payment_history(uid, payer)
    rivals = await _rival_payment_rules(uid, account_id, str(payer["_id"]))
    return matching.matching_evidence(rows, rule, meta, rival_rules=rivals)


@router.get("/card-terms/{account_id}/payment-accounts")
async def list_payment_accounts(account_id: str, user: dict = Depends(current_user)):
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    from app.services.card_payment_matching import payment_accounts
    return {"status": "ok", "accounts": await payment_accounts(uid)}


@router.post("/card-terms/{account_id}/payment-history")
async def payment_history(account_id: str, body: CardPaymentHistoryBody, user: dict = Depends(current_user)):
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    from app.services import card_payment_matching as matching
    payer = await matching.owned_payment_account(uid, body.payer_id)
    rows, meta = await matching.load_payment_history(uid, payer)
    return matching.debit_choices(rows, body.query, body.offset, meta)


@router.post("/card-terms/{account_id}/payment-match-preview")
async def preview_payment_match(account_id: str, body: CardPaymentPreviewBody, user: dict = Depends(current_user)):
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    rule = _normalise_match_rule(body.rule.model_dump(exclude_none=True)) if body.rule else None
    if body.rule and not rule:
        raise HTTPException(400, "Enter a valid payment description, or choose a recent payment for an exact match")
    return await _payment_match_evidence(uid, account_id, body.payer_id, rule)


async def _update_scoped_terms(uid: str, account_id: str, updates: dict, defaults: dict) -> dict:
    # No read/replace race: another domain's most recent edits cannot be lost
    # while this request validates or refreshes the money model.
    insert = {"user_id": uid, "account_id": account_id, **defaults}
    insert = {key: value for key, value in insert.items() if key not in updates}
    # G514: the card, the account it is paid from now and the one it was paid from
    # before this write, read from stored results before the version bump.
    from app.services import affected_accounts
    before = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"}) or {}
    affected = await affected_accounts.affected_for_card(
        uid, account_id, before.get("payment_account_id"), updates.get("payment_account_id"))
    await card_terms_col.update_one({"_id": f"{uid}:{account_id}"}, {"$set": updates, "$setOnInsert": insert}, upsert=True)
    from app.routers.analytics import _refresh_after_override
    version = await _refresh_after_override(uid)
    fresh = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"})
    result = {"status": "ok", "terms": _serialize_terms(fresh or {**insert, **updates}), "affected_account_ids": affected}
    # Keep the long-standing status/terms contract.  The optional receipt is
    # only present when the awaited refresh established a usable floor.
    if type(version) is int and version > 0:
        result.update(data_version=version, refreshing=True)
    return result


@router.post("/card-terms/{account_id}/payment")
async def save_card_payment(account_id: str, body: CardPaymentBody, user: dict = Depends(current_user)):
    uid = user["email"]
    card = await _owned_card_or_404(uid, account_id)
    existing = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"}) or {}
    payment = normalise_payment_settings(existing, body)
    # Choosing another payer never carries a rule tied to the old account.
    if _submitted(body, "payment_account_id") and str(payment.get("payment_account_id") or "") != str(existing.get("payment_account_id") or "") and not _submitted(body, "payment_match"):
        payment["payment_match"] = None
    payment = await _validate_payment_settings(uid, payment, validate_source=_submitted(body, "payment_account_id"))
    payer_id = payment["payment_account_id"]
    if payer_id and _submitted(body, "payment_account_id"):
        from app.services.card_payment_matching import owned_payment_account
        await owned_payment_account(uid, payer_id)
    if payer_id and payment["payment_method"] in ("full", "fixed") and str(card.get("currency") or "GBP").upper() != "GBP":
        raise HTTPException(422, "Card payments need a GBP card and GBP current account")
    if payment.get("payment_match"):
        evidence = await _payment_match_evidence(uid, account_id, payer_id, payment["payment_match"])
        if evidence["ambiguous"]:
            raise HTTPException(422, evidence["reason"])
        payment["payment_match"] = evidence["rule"]
    usage = existing.get("usage")
    if payment["payment_method"] == "full":
        usage = "clear_monthly"
    elif payment["payment_method"] in ("minimum", "fixed"):
        usage = "carry"
    elif payment["payment_method"] == "manual":
        usage = None
    return await _update_scoped_terms(uid, account_id, {**payment, "usage": usage}, {
        "apr_pct": None, "promos": [], "min_payment_note": None, "bt_offers": [],
        "product_key": None, "status": None, "confirmed_at": None,
    })


class StatementAmountBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: float
    statement_close: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/card-terms/{account_id}/statement-amount")
async def save_statement_amount(account_id: str, body: StatementAmountBody, user: dict = Depends(current_user)):
    """G441: the person's own amount for the card's last closed statement, used
    when the bill cannot be estimated. Applies only to that close and expires
    once the next close passes. Scoped to the caller's own card."""
    from app.services.card_statements import OVERRIDE_MAX, has_statement_dates, statement_dates
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    if not isfinite(body.amount) or not 0 < body.amount <= OVERRIDE_MAX:
        raise HTTPException(422, "Enter an amount above £0 and no more than £100,000")
    amount = round(body.amount, 2)
    if amount <= 0:
        raise HTTPException(422, "Enter an amount above £0 and no more than £100,000")
    existing = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"}) or {}
    if not has_statement_dates(existing):
        raise HTTPException(422, "Add the statement dates for this card first")
    close = statement_dates(timeutil.user_today(), existing)[1]
    if body.statement_close is not None and body.statement_close != close.isoformat():
        raise HTTPException(409, "This statement is no longer available to edit. Refresh Upcoming and choose the current bill.")
    return await _update_scoped_terms(
        uid, account_id, {"statement_amount_override": {"close_date": close.isoformat(), "amount": amount}}, {})


@router.delete("/card-terms/{account_id}/statement-amount")
async def clear_statement_amount(account_id: str, user: dict = Depends(current_user), statement_close: str | None = None):
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    existing = await card_terms_col.find_one({"_id": f"{uid}:{account_id}"})
    if not existing:
        return {"status": "ok", "terms": None}
    if statement_close is not None:
        from app.services.card_statements import has_statement_dates, statement_dates
        if not has_statement_dates(existing) or statement_close != statement_dates(timeutil.user_today(), existing)[1].isoformat():
            raise HTTPException(409, "This statement is no longer available to edit. Refresh Upcoming and choose the current bill.")
    return await _update_scoped_terms(uid, account_id, {"statement_amount_override": None}, {})


@router.post("/card-terms/{account_id}/rates")
async def save_card_rates(account_id: str, body: CardRatesBody, user: dict = Depends(current_user)):
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    updates = {"status": body.status, "confirmed_at": datetime.now(timezone.utc)}  # naive-ok: persisted UTC confirmation audit timestamp, not a calendar decision.
    if body.status == "skipped":
        updates.update(apr_pct=None, promos=[], min_payment_note=None, bt_offers=[], cash_apr_pct=None, rates_as_of=None)
    else:
        if _submitted(body, "apr_pct"):
            if body.apr_pct is not None and (not isfinite(body.apr_pct) or not 0 <= body.apr_pct <= 100):
                raise HTTPException(400, "apr_pct must be between 0 and 100")
            updates["apr_pct"] = round(body.apr_pct, 2) if body.apr_pct is not None else None
        if any(_submitted(body, key) for key in ("promos", "on_promo", "promo_kind", "promo_end")):
            updates["promos"] = _normalise_promos(body)
        if any(_submitted(body, key) for key in ("bt_offers", "bt_offer_available", "bt_offer_note")):
            updates["bt_offers"] = _normalise_bt_offers(body)
        if _submitted(body, "min_payment_note"):
            updates["min_payment_note"] = _clip_note(body.min_payment_note)
        if _submitted(body, "cash_apr_pct"):
            updates["cash_apr_pct"] = _checked_cash_apr(body.cash_apr_pct)
    if _submitted(body, "product_key"):
        updates["product_key"] = body.product_key
    defaults = {field: None for field in _PAYMENT_FIELDS}
    defaults.update(apr_pct=None, promos=[], min_payment_note=None, bt_offers=[], product_key=None, usage=None)
    return await _update_scoped_terms(uid, account_id, updates, defaults)


@router.delete("/card-terms/{account_id}")
async def clear_card_terms(account_id: str, user: dict = Depends(current_user)):
    """Remove this card's terms doc entirely (user owns their data). The
    card becomes ask-eligible again."""
    uid = user["email"]
    await _owned_card_or_404(uid, account_id)
    res = await card_terms_col.delete_one({"_id": f"{uid}:{account_id}", "user_id": uid})
    from app.routers.analytics import _refresh_after_override
    await _refresh_after_override(uid)
    return {"status": "ok", "deleted": res.deleted_count == 1}
