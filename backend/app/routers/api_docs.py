"""H164: owner-only API docs and read-only inspection.

Swagger UI (/docs), ReDoc (/redoc) and the schema (/openapi.json) are served
only to the verified PRIMARY_EMAIL owner session. Everyone else (anonymous,
another user, a bot credential, a malformed or revoked token) gets the same
404 an unknown path gets, so the routes' existence is not disclosed. The
auth middleware lets these paths through (app.core.auth.OWNER_ONLY_PATHS)
precisely so an anonymous caller is not told 401.

A browser cannot send a bearer header on a plain page load, so the owner
mints a short-lived cookie with `POST /ops/docs-session` (bearer, owner
only). The cookie is only ever read by the three docs routes, never by the
inspection routes, and is HttpOnly, Secure and SameSite=Strict.

Inspection (`GET /ops/inspect[/{collection}]`) returns the owner's OWN stored
documents from a fixed allowlist. The uid always comes from the session,
there is no uid, collection-expression or projection parameter, only a
bounded `limit` and a few exact-match string filters bound to named fields.
Secrets are removed three ways: a per-collection field allowlist, a recursive
scrub of any key whose name looks like a credential, and masking of ids and
email addresses. GET only; the middleware answers 404 to any other method.
`ENABLE_API_DOCS` no longer opens the docs to everyone: it is ignored here.
"""
import logging
import re
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from app.core import bot_credentials, ratelimit
from datetime import datetime, timedelta, timezone

from itsdangerous import URLSafeTimedSerializer

from app.core.allowlist import is_access_revoked
from app.core.auth import DOCS_SESSION_PATH, user_from_session_token
from app.core.session_revocation import is_revoked
from app.core.config import SESSION_SECRET, mask_email, resolve_owner_email, serializer
from app.db.collections import (
    accounts_col, card_terms_col, payment_links_col, preferences_col, recurring_judge_col, transactions_col,
    upcoming_overrides_col, upcoming_rules_col,
)

from app.db.scoped import include_duplicates

router = APIRouter(tags=["owner-docs"])
log = logging.getLogger("app.api_docs")

COOKIE_NAME = "sorted_docs"
COOKIE_MAX_AGE = 3600
# A docs-only token: signed with its own salt, so it is not a session bearer
# (the session serializer rejects it) and a session token is not a docs token.
_docs_serializer = URLSafeTimedSerializer(SESSION_SECRET, salt="h164-docs-cookie")
MAX_LIMIT = 100
DEFAULT_LIMIT = 25
INSPECT_RATE = (30, 60)

def _not_found() -> HTTPException:
    return HTTPException(404, "Not Found")


async def _verify_docs_cookie(token: str) -> str:
    """Server-side check of a docs token: signature, 1h max age, and the
    revocation state of the session it was minted from."""
    data = _docs_serializer.loads(token, max_age=COOKIE_MAX_AGE)
    email = data["email"]
    issued = datetime.fromtimestamp(float(data["sid"]), tz=timezone.utc)
    if await is_revoked(email, issued) or await is_access_revoked(email):
        raise ValueError("revoked")
    return email


async def docs_cookie_valid(token: str) -> bool:
    try:
        return bool(resolve_owner_email(await _verify_docs_cookie(token)))
    except Exception:
        return False


async def _require_owner_email(request: Request, *, allow_cookie: bool) -> str:
    """Return the owner's canonical email or raise a plain 404."""
    token: Optional[str] = None
    auth = request.headers.get("Authorization", "")
    from_cookie = False
    if auth.startswith("Bearer "):
        token = auth[7:]
    elif allow_cookie:
        token = request.cookies.get(COOKIE_NAME)
        from_cookie = True
    if not token or token.startswith(bot_credentials.TOKEN_PREFIX):
        log.info("owner docs denied: %s %s (no usable token)", request.method, request.url.path)
        raise _not_found()
    try:
        if from_cookie:
            email = await _verify_docs_cookie(token)
        else:
            email = (await user_from_session_token(request, token)).get("email") or ""
    except Exception:
        log.info("owner docs denied: %s %s (token rejected)", request.method, request.url.path)
        raise _not_found()
    owner = resolve_owner_email(email)
    if not owner:
        log.info("owner docs denied: %s %s (not the owner)", request.method, request.url.path)
        raise _not_found()
    log.info("owner docs access: %s %s", request.method, request.url.path)
    return owner


# ---- docs ------------------------------------------------------------------

@router.get("/docs", include_in_schema=False)
async def swagger_ui(request: Request):
    await _require_owner_email(request, allow_cookie=True)
    return get_swagger_ui_html(openapi_url="/openapi.json", title="Wealth Dashboard API")


@router.get("/redoc", include_in_schema=False)
async def redoc_ui(request: Request):
    await _require_owner_email(request, allow_cookie=True)
    return get_redoc_html(openapi_url="/openapi.json", title="Wealth Dashboard API")


@router.get("/openapi.json", include_in_schema=False)
async def openapi_schema(request: Request):
    await _require_owner_email(request, allow_cookie=True)
    schema = dict(request.app.openapi())
    # Browser "Authorize" support for the inspection routes in Swagger.
    comps = schema.setdefault("components", {}).setdefault("securitySchemes", {})
    comps["bearerAuth"] = {"type": "http", "scheme": "bearer"}
    schema["security"] = [{"bearerAuth": []}]
    return JSONResponse(schema)


@router.post(DOCS_SESSION_PATH, include_in_schema=False)
async def docs_session(request: Request, response: Response):
    """Owner-only: set the short-lived cookie the docs pages read."""
    owner = await _require_owner_email(request, allow_cookie=False)
    _, issued_at = serializer.loads(request.headers["Authorization"][7:], return_timestamp=True)
    token = _docs_serializer.dumps({"email": owner, "sid": issued_at.timestamp()})
    out = JSONResponse({"ok": True, "docs": "/docs", "redoc": "/redoc", "expires_in": COOKIE_MAX_AGE})
    out.set_cookie(
        COOKIE_NAME, token, max_age=COOKIE_MAX_AGE, httponly=True, secure=True,
        samesite="strict", path="/",
    )
    return out


# ---- inspection ------------------------------------------------------------

# Key names that must never be returned, at any depth, whatever the
# collection. Matched case-insensitively as substrings of the key.
_SECRET_KEY_RE = re.compile(
    r"token|secret|password|passwd|hash|consent|credential|encrypt|cipher|"
    r"authori[sz]ation|api_?key|cookie|session|bearer|signature|salt|"
    r"iban|account_?number|sort_?code|pan\b|cvv|pin\b",
    re.IGNORECASE,
)
_ID_KEYS = {"_id", "id"}  # plus any key ending in "_id", see scrub()
_DIGITS_RE = re.compile(r"(?<!\d)\d{2}-\d{2}-\d{2}(?!\d)|\d{8,}")
_EMBEDDED_EMAIL_RE = re.compile(r"[^@\s,;:]+@[^@\s,;:]+\.[^@\s,;:]+")
_DROP_KEYS = {"user_id", "uid", "email"}
_MAX_DEPTH = 6
_MAX_LIST = 50
_MAX_STR = 300


def _mask_id(value: Any) -> Any:
    s = str(value)
    # Composite ids embed the uid ("{uid}:{account}"): keep only the last 4
    # characters of the final segment.
    tail = re.split(r"[:]+", s)[-1]
    return f"...{tail[-4:]}" if tail else "..."


def scrub(value: Any, depth: int = 0) -> Any:
    """Recursively remove credential-like keys, drop user keys, mask ids and
    emails, and bound depth, list length and string length."""
    if depth > _MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            ks = str(k)
            if ks in _DROP_KEYS:
                continue
            if _SECRET_KEY_RE.search(ks):
                out[ks] = "[redacted]"
            elif ks in _ID_KEYS or ks.lower().endswith("_id") or ks == "duplicate_of":
                out[ks] = _mask_id(v) if v is not None else None
            else:
                out[ks] = scrub(v, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [scrub(v, depth + 1) for v in list(value)[:_MAX_LIST]]
    if isinstance(value, str):
        text = _EMBEDDED_EMAIL_RE.sub(lambda m: mask_email(m.group(0)), value[:_MAX_STR])
        # Sort codes and long digit runs (account/card numbers) inside free text.
        return _DIGITS_RE.sub("[number]", text)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)[:_MAX_STR]


# name -> (collection, uid field, allowed top-level fields or None, filter fields, sort)
_TXN_FIELDS = (
    "_id", "date", "amount", "currency", "description", "merchant", "merchant_name",
    "category", "subcategory", "transaction_type", "account_id", "pending", "status",
    # A204: what you need to see a re-issued-id duplicate. ids are masked to
    # their last 4 characters by scrub() (any key ending _id, plus duplicate_of).
    "bank_txn_id", "bank_code", "first_seen", "duplicate_of", "duplicate_reason",
    # A207: the bank's own running balance decides duplicates; consent_id is
    # masked by scrub() like every *_id.
    "running_balance", "consent_id",
)
_PAY_FIELDS = ("pay_period_config", "payday_buffer")

COLLECTIONS: dict[str, dict] = {
    "upcoming_overrides": {
        "col": upcoming_overrides_col, "uid_field": "uid", "fields": None,
        "filters": {"key": "key", "date": "date"}, "sort": [("date", -1)],
    },
    "recurring_series": {
        # User-defined recurrence rules plus the recurring-judge verdicts live
        # in two stores; the rules are the owner-editable series definition.
        "col": upcoming_rules_col, "uid_field": "uid", "fields": None,
        "filters": {"key": "key"}, "sort": [("created_at", -1)],
    },
    # G540: the shadow payment_link records (nothing reads them). Ids are masked by scrub().
    "payment_links": {
        "col": payment_links_col, "uid_field": "user_id", "fields": None,
        "filters": {"account_id": "account_id"}, "sort": [("decided_at", -1)],
    },
    "recurring_judge_verdicts": {
        "col": recurring_judge_col, "uid_field": "user_id", "fields": None,
        "filters": {"key": "key"}, "sort": [("judged_at", -1)],
    },
    "pay_period_preferences": {
        "col": preferences_col, "uid_field": "user_id", "fields": _PAY_FIELDS,
        "filters": {}, "sort": None,
    },
    "card_statements": {
        "col": card_terms_col, "uid_field": "user_id", "fields": None,
        "filters": {"account_id": "account_id"}, "sort": [("confirmed_at", -1)],
    },
    "recent_transactions": {
        "col": transactions_col, "uid_field": "user_id", "fields": _TXN_FIELDS,
        "filters": {"account_id": "account_id", "category": "category",
                    "from_date": ("date", "$gte"), "to_date": ("date", "$lte")},
        # A204: transactions.date is a datetime, so a YYYY-MM-DD filter must be
        # compared as one (to_date inclusive of its whole day).
        "datetime_filters": True, "show_duplicates": True, "join_connection": True,
        "sort": [("date", -1)],
    },
}

PAYMENT_LINK_REPORT = "payment_link_report"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


async def _rate_limit(owner: str) -> None:
    retry = await ratelimit.check_keyed_limit(f"inspect:{owner}", *INSPECT_RATE)
    if retry is not None:
        raise HTTPException(429, "Too many requests", headers={"Retry-After": str(retry)})


@router.get("/ops/inspect")
async def inspect_index(request: Request):
    owner = await _require_owner_email(request, allow_cookie=False)
    await _rate_limit(owner)
    return {"collections": sorted([*COLLECTIONS, PAYMENT_LINK_REPORT]), "max_limit": MAX_LIMIT}


@router.get("/ops/inspect/{collection}")
async def inspect_collection(
    request: Request,
    collection: str,
    limit: Optional[str] = None,
    key: Optional[str] = None,
    date: Optional[str] = None,
    account_id: Optional[str] = None,
    category: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
):
    # All query values are plain strings validated by hand AFTER the owner
    # check: framework-level validation would answer a non-owner with a 422
    # and so tell them the route exists.
    owner = await _require_owner_email(request, allow_cookie=False)
    if collection == PAYMENT_LINK_REPORT:
        # G540: counts per kind, unresolved rows and stamp disagreements for the
        # owner's OWN user only (the uid is the session's, never a parameter).
        await _rate_limit(owner)
        from app.services import payment_link
        return scrub(await payment_link.report(owner))
    spec = COLLECTIONS.get(collection)
    if spec is None:
        raise _not_found()
    await _rate_limit(owner)
    try:
        limit_n = DEFAULT_LIMIT if limit is None else int(limit)
    except ValueError:
        raise HTTPException(422, "limit must be an integer")
    if not 1 <= limit_n <= MAX_LIMIT:
        raise HTTPException(422, f"limit must be between 1 and {MAX_LIMIT}")
    for name, v, cap in (("key", key, 200), ("account_id", account_id, 200), ("category", category, 100),
                         ("date", date, 10), ("from_date", from_date, 10), ("to_date", to_date, 10)):
        if v is not None and len(v) > cap:
            raise HTTPException(422, f"{name} is too long")

    supplied = {"key": key, "date": date, "account_id": account_id, "category": category,
                "from_date": from_date, "to_date": to_date}
    # The uid is always the session's; filters are exact-match strings on named
    # fields only (a str can never carry a Mongo operator).
    query: dict[str, Any] = {spec["uid_field"]: owner}
    for name, value in supplied.items():
        if value is None or name not in spec["filters"]:
            continue
        if name in ("date", "from_date", "to_date") and not _DATE_RE.match(value):
            raise HTTPException(400, f"{name} must be YYYY-MM-DD")
        target = spec["filters"][name]
        if isinstance(target, tuple):
            if spec.get("datetime_filters") and name in ("from_date", "to_date"):
                try:
                    day = datetime.strptime(value, "%Y-%m-%d")
                except ValueError:
                    raise HTTPException(400, f"{name} must be YYYY-MM-DD")
                if name == "to_date":
                    query.setdefault(target[0], {})["$lt"] = day + timedelta(days=1)
                else:
                    query.setdefault(target[0], {})[target[1]] = day
                continue
            query.setdefault(target[0], {})[target[1]] = value
        else:
            query[target] = value

    projection = None
    if spec["fields"]:
        projection = {f: 1 for f in spec["fields"]}
    if spec.get("show_duplicates"):
        with include_duplicates():
            cursor = spec["col"].find(query, projection)
            if spec["sort"]:
                cursor = cursor.sort(spec["sort"])
            docs = await cursor.limit(limit_n).to_list(limit_n)
    else:
        cursor = spec["col"].find(query, projection)
        if spec["sort"]:
            cursor = cursor.sort(spec["sort"])
        docs = await cursor.limit(limit_n).to_list(limit_n)
    if spec.get("join_connection") and docs:
        # A204: the bank link (consent) the row's account sits on, masked like
        # every other *_id by scrub().
        ids = list({d.get("account_id") for d in docs if d.get("account_id")})
        links = {a["_id"]: a.get("connection_id") for a in await accounts_col.find({"_id": {"$in": ids}}, {"connection_id": 1}).to_list(len(ids))}
        for d in docs:
            if links.get(d.get("account_id")):
                d["connection_id"] = links[d["account_id"]]
    if collection == "recent_transactions":
        # A207: the consent this row was read through (key renamed so scrub()
        # masks it like an id instead of redacting a "consent" key).
        for d in docs:
            if d.get("consent_id"):
                d["row_connection_id"] = d.pop("consent_id")
    log.info("owner inspect: %s collection=%s returned=%d", mask_email(owner), collection, len(docs))
    return {"collection": collection, "count": len(docs), "limit": limit_n, "documents": [scrub(d) for d in docs]}
