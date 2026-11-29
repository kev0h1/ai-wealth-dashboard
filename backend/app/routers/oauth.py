"""F2: OAuth 2.1 authorisation server with PKCE and dynamic client
registration, so a user's own AI assistant (Claude, ChatGPT, ...) can
connect to `/mcp` (app/routers/mcp.py) the way those clients expect,
instead of the F3 stopgap of pasting a session bearer into a custom
connector. See docs/pricing/tiering-unit-economics-mcp-2026-09.md section 7
for the design brief this implements.

Sorted is a public-client-only authorisation server (no client secrets —
`token_endpoint_auth_method: "none"` everywhere): every connector is a
native or browser app that cannot keep a secret, so PKCE (S256, mandatory)
is the entire defence against authorization-code interception, per the
OAuth 2.1 draft this is built against.

Grant flow, end to end:

1. `POST /auth/oauth/register` — the connector registers itself (RFC 7591)
   and gets back a `client_id`, but only if every redirect URI it presents is
   published by an assistant on Sorted's allowlist (F24,
   `app.core.mcp_client_allowlist`). Anything else is refused with
   `invalid_redirect_uri`. The same check runs again at authorize, code
   exchange, refresh and on every /mcp call, so dropping an entry from the
   allowlist also stops clients registered earlier.
2. `GET /auth/oauth/authorize` — the connector sends the user's browser
   here with `client_id`, `redirect_uri`, `scope`, `state`, `code_challenge`
   (S256). This endpoint validates everything BEFORE trusting the
   `redirect_uri` at all (an unknown client or an unregistered redirect
   must never become an open redirect), stashes the validated request in
   `app.core.pending_oauth` and 302s the browser to the frontend's
   `/oauth/consent` page.
3. The consent page (session-authenticated) reads the pending request via
   `GET /oauth/request/{id}`, shows the user what's being asked for in
   plain language, and posts the user's choice to `POST /oauth/decision`.
   Approval mints a PKCE authorization code bound to the signed-in user;
   denial is an `error=access_denied` redirect. Either way the pending
   request is consumed (one-shot).
4. `POST /auth/oauth/token` exchanges the code (grant_type=authorization_code,
   verified against `code_verifier`) for an access + refresh token pair,
   or rotates a refresh token for a fresh pair (grant_type=refresh_token).
5. `POST /auth/oauth/revoke` (RFC 7009) and the `/oauth/connections`
   endpoints let a token (and F4's future "Connected assistants" settings
   surface) be revoked.

Every code and token is stored ONLY as a SHA-256 hash (`_hash` below) —
same doctrine as session tokens never being persisted raw. Access tokens
are prefixed `sorted_at_`, refresh tokens `sorted_rt_`, both opaque
`secrets.token_urlsafe(32)` strings; `app.routers.mcp.resolve_mcp_principal`
is the only thing that ever looks one up.
"""
import base64
import hashlib
import secrets
import urllib.parse
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.core.signin_handoff import signin_error_response

from app.core.auth import current_user
from app.core.config import API_PUBLIC_URL, APP_URL, MCP_PUBLIC_URL
from app.core.mcp_client_allowlist import load_allowlist, verified_client_for_id, verify_redirect_uris
from app.core.pending_oauth import get_oauth_request, pop_oauth_request, store_oauth_request
from app.core.allowlist import is_access_revoked
from app.core.session_revocation import is_revoked
from app.core.timeutil import as_utc
from app.db.collections import oauth_clients_col, oauth_codes_col, oauth_tokens_col
from app.routers.mcp import V1_SCOPES

router = APIRouter(tags=["oauth"])

# Plain-language scope descriptions for the consent page (F2 brief, section
# 4). Kept here rather than on mcp.py's TOOL_SCOPES map: these are
# user-facing sentences, not the tool-routing table.
SCOPE_DESCRIPTIONS: dict[str, str] = {
    "accounts:read": "Balances and account names",
    "plans:read": "Bills, plans, goals and your tax position figures",
    "insights:read": "Spending verdicts and insights",
}

ACCESS_TOKEN_TTL = 3600            # 1 hour
REFRESH_TOKEN_TTL = 30 * 24 * 3600  # 30 days
CODE_TTL = 300                      # 5 minutes
# F31 (F26-L1): a registration that never reaches a consent code or a token
# is removed this long after it was created (or last re-registered), by the
# TTL index on `unused_expires_at` in app/main.py. Thirty days: far longer
# than any real connect flow (code TTL is 5 minutes), long enough that an
# assistant which caches its client_id and is connected weeks later still
# works, and short enough that unauthenticated registrations cannot
# accumulate. Identical registrations are also de-duplicated, so storage is
# one document per assistant/redirect set regardless.
UNUSED_CLIENT_TTL = timedelta(days=30)


def _registration_key(allowlist_id: str, redirect_uris: list) -> str:
    """Identity of a registration: the allowlisted assistant plus the exact
    set of redirect URIs (order and duplicates ignored)."""
    material = allowlist_id + "\n" + "\n".join(sorted(set(redirect_uris)))
    return hashlib.sha256(material.encode()).hexdigest()


async def _mark_client_in_use(client_id: str) -> None:
    """Drop the unused-registration expiry: once a consent code or token
    exists for a client, the TTL index must never reap it."""
    await oauth_clients_col.update_one(
        {"_id": client_id}, {"$unset": {"unused_expires_at": ""}},
    )


def _hash(value: str) -> str:
    """SHA-256 hex digest — the only form a code or token is ever stored in."""
    return hashlib.sha256(value.encode()).hexdigest()


def _is_valid_redirect_uri(uri: str) -> bool:
    """https with a host, or http://localhost / http://127.0.0.1 on any
    port (the loopback exception OAuth 2.1 carves out for native apps that
    spin up a local redirect listener — Claude/ChatGPT desktop connectors
    use this)."""
    try:
        parsed = urllib.parse.urlparse(uri)
    except Exception:
        return False
    if parsed.scheme == "https" and parsed.hostname:
        return True
    if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
        return True
    return False


def _auth_response_url(redirect_uri: str, params: dict) -> str:
    """RFC 9207: every authorization response carries `iss`, matching the
    issuer in our metadata. ChatGPT only uses its stable redirect URI (the one
    on the allowlist) for servers that do this."""
    return f"{redirect_uri}?{urllib.parse.urlencode({**params, 'iss': API_PUBLIC_URL})}"


def _oauth_error(error: str, status: int = 400, description: str | None = None) -> JSONResponse:
    """RFC 6749 section 5.2 error body."""
    body: dict = {"error": error}
    if description:
        body["error_description"] = description
    return JSONResponse(body, status_code=status)


# ── Discovery (RFC 8414 / RFC 9728) ─────────────────────────────────────

@router.get("/.well-known/oauth-authorization-server")
async def oauth_authorization_server_metadata():
    return {
        "issuer": API_PUBLIC_URL,
        "authorization_response_iss_parameter_supported": True,
        "authorization_endpoint": f"{API_PUBLIC_URL}/auth/oauth/authorize",
        "token_endpoint": f"{API_PUBLIC_URL}/auth/oauth/token",
        "registration_endpoint": f"{API_PUBLIC_URL}/auth/oauth/register",
        "revocation_endpoint": f"{API_PUBLIC_URL}/auth/oauth/revoke",
        "scopes_supported": sorted(V1_SCOPES),
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    }


@router.get("/.well-known/openid-configuration")
async def openid_configuration_metadata():
    # F12: Anthropic's MCP SDK's OAuth discovery fallback chain tries, after
    # the path-aware RFC 8414 forms 404 (blocked by nginx routing outside
    # this repo), the OIDC-issuer-suffix form /.well-known/openid-configuration
    # under the resource path. We issue no id_tokens, so we are not really an
    # OpenID Provider, but strict OIDC discovery parsers still require this
    # document to exist and to carry a minimum set of keys. The three extra
    # keys below (subject_types_supported, id_token_signing_alg_values_supported,
    # plus response_types_supported, already present in the base document) exist
    # purely to satisfy that parsing, and jwks_uri is deliberately omitted
    # since we have no signing keys to publish.
    base = await oauth_authorization_server_metadata()
    return {
        **base,
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }


@router.get("/.well-known/oauth-protected-resource")
async def oauth_protected_resource_metadata():
    # F8: `resource` is the connector's own URL (MCP_PUBLIC_URL, a dedicated
    # host once one is provisioned); `authorization_servers` stays on the
    # API host, since the OAuth endpoints themselves (authorize/token/
    # register/revoke) never move.
    return {
        "resource": MCP_PUBLIC_URL,
        "authorization_servers": [API_PUBLIC_URL],
        "scopes_supported": sorted(V1_SCOPES),
        "bearer_methods_supported": ["header"],
    }


# F21: RFC 9728 section 3.1 path-insertion form. A client connecting to
# https://<host>/api/mcp looks for the resource metadata at
# /.well-known/oauth-protected-resource/api/mcp (origin form, rewritten to the
# base document by frontend/next.config.ts) and, behind the /api proxy, at
# /api/.well-known/oauth-protected-resource/api/mcp, which reaches this
# backend as the suffixed path below. Same document as the base route, only
# for the connector's own resource path; any other suffix is a plain 404.
_PROTECTED_RESOURCE_SUFFIXES = {"mcp", "api/mcp"}


@router.get("/.well-known/oauth-protected-resource/{resource_path:path}")
async def oauth_protected_resource_metadata_for_path(resource_path: str):
    if resource_path.strip("/") not in _PROTECTED_RESOURCE_SUFFIXES:
        raise HTTPException(404, "Not found")
    return await oauth_protected_resource_metadata()


# ── Dynamic client registration (RFC 7591) ──────────────────────────────

@router.post("/auth/oauth/register")
async def register_client(body: dict):
    reported_name = str(body.get("client_name") or "").strip()
    redirect_uris = body.get("redirect_uris")
    software_id = body.get("software_id")

    if not reported_name:
        raise HTTPException(400, "client_name is required")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise HTTPException(400, "redirect_uris must be a non-empty list")
    for uri in redirect_uris:
        if not isinstance(uri, str) or not _is_valid_redirect_uri(uri):
            raise HTTPException(
                400,
                f"redirect_uris must be https, or http://localhost or http://127.0.0.1 on any port: {uri!r}",
            )
    # F24: only assessed assistants. The self-reported name is kept for the
    # audit trail only; everything shown to the user is the verified name.
    verified = verify_redirect_uris(redirect_uris)
    if not verified:
        return _oauth_error(
            "invalid_redirect_uri", 400,
            "This assistant is not on Sorted's list of assessed assistants.",
        )
    client_name = verified.name

    # F31 (F26-L1): an identical registration reuses the existing client.
    # Identical means the same allowlisted assistant (allowlist_id) AND the
    # same set of redirect_uris (exact strings, order and duplicates
    # ignored). Clients are public (token_endpoint_auth_method "none", PKCE
    # is the whole defence): there is no client secret to leak, and the
    # response holds only the public client_id, the verified name and the
    # caller's own redirect URIs, so handing one caller another caller's
    # client_id grants nothing. Name and software_id are not part of the
    # identity: the stored name is the verified allowlist name anyway.
    grant_types = ["authorization_code", "refresh_token"]
    registration_key = _registration_key(verified.allowlist_id, redirect_uris)
    now = datetime.now(timezone.utc)  # naive-ok: tz-aware UTC persisted expiry timestamp
    new_id = secrets.token_urlsafe(16)
    set_on_insert = {
        "_id": new_id,
        "client_id": new_id,
        "client_name": client_name,
        "reported_client_name": reported_name,
        "allowlist_id": verified.allowlist_id,
        "redirect_uris": redirect_uris,
        "token_endpoint_auth_method": "none",
        "grant_types": grant_types,
        "software_id": software_id,
        "created_at": now,
    }
    doc = await oauth_clients_col.find_one({"registration_key": registration_key})
    if doc is None:
        # `registration_key` has a unique partial index, so two concurrent
        # identical registrations cannot both insert: the loser re-reads.
        set_on_insert["registration_key"] = registration_key
        set_on_insert["unused_expires_at"] = now + UNUSED_CLIENT_TTL
        try:
            await oauth_clients_col.insert_one(set_on_insert)
            doc = set_on_insert
        except DuplicateKeyError:
            doc = await oauth_clients_col.find_one({"registration_key": registration_key})
    client_id = doc["client_id"]
    # A reused registration that has still never obtained a token has its
    # expiry pushed out (see UNUSED_CLIENT_TTL); one already in use has no
    # expiry field and is left alone.
    await oauth_clients_col.update_one(
        {"_id": client_id, "unused_expires_at": {"$exists": True}},
        {"$set": {"unused_expires_at": now + UNUSED_CLIENT_TTL}},
    )
    return {
        "client_id": client_id,
        "client_name": client_name,
        "redirect_uris": redirect_uris,
        "token_endpoint_auth_method": "none",
        "grant_types": grant_types,
        "response_types": ["code"],
    }


# ── Authorize ────────────────────────────────────────────────────────────

@router.get("/auth/oauth/authorize")
async def authorize(
    response_type: str = Query(""),
    client_id: str = Query(""),
    redirect_uri: str = Query(""),
    scope: str = Query(""),
    state: str = Query(""),
    code_challenge: str = Query(""),
    code_challenge_method: str = Query(""),
):
    # An unknown client or an unregistered redirect_uri must NEVER redirect
    # anywhere — that would make this endpoint an open redirect. A plain
    # error page is the only safe response for either failure.
    client = await oauth_clients_col.find_one({"_id": client_id}) if client_id else None
    if not client:
        return signin_error_response(
            status_code=400, heading="This link can’t be used",
            message="This assistant has not been registered with Sorted. Close this window and start again from the assistant.",
        )
    if redirect_uri not in client.get("redirect_uris", []):
        return signin_error_response(
            status_code=400, heading="This link can’t be used",
            message="This request’s redirect address does not match what was registered for this assistant. Close this window and start again from the assistant.",
        )
    # F24: a client that is not (or is no longer) on the allowlist never gets
    # as far as the consent screen, and is never redirected to.
    verified = verify_redirect_uris(client.get("redirect_uris"))
    if not verified:
        return signin_error_response(
            status_code=400, heading="This assistant can’t connect",
            message="This assistant is not on Sorted’s list of assessed assistants. Close this window.",
        )

    def _err_redirect(error: str) -> RedirectResponse:
        params = {"error": error}
        if state:
            params["state"] = state
        return RedirectResponse(_auth_response_url(redirect_uri, params), status_code=302)

    if response_type != "code":
        return _err_redirect("unsupported_response_type")
    if not state:
        return _err_redirect("invalid_request")
    if code_challenge_method != "S256" or not code_challenge:
        return _err_redirect("invalid_request")
    scopes = [s for s in scope.split() if s]
    if not scopes or not set(scopes).issubset(V1_SCOPES):
        return _err_redirect("invalid_scope")

    req_id = secrets.token_urlsafe(16)
    await store_oauth_request(req_id, {
        "client_id": client_id,
        "client_name": verified.name,
        "redirect_uri": redirect_uri,
        "scopes": scopes,
        "state": state,
        "code_challenge": code_challenge,
    })
    return RedirectResponse(f"{APP_URL}/oauth/consent?req={req_id}", status_code=302)


# ── Consent page support (session-authenticated) ────────────────────────

@router.get("/oauth/request/{req_id}")
async def get_oauth_request_details(req_id: str, user: dict = Depends(current_user)):
    data = await get_oauth_request(req_id)
    if not data:
        raise HTTPException(404, "This request has expired. Please try connecting again.")
    # F24: the name is re-derived from the allowlist, never read from the
    # stored request (which may predate F24 and carry a self-reported name).
    verified = await verified_client_for_id(data["client_id"])
    if not verified:
        raise HTTPException(404, "This request has expired. Please try connecting again.")
    host = urllib.parse.urlparse(data["redirect_uri"]).hostname or data["redirect_uri"]
    return {
        "client_name": verified.name,
        "redirect_host": host,
        "scopes": [
            {"scope": s, "description": SCOPE_DESCRIPTIONS.get(s, s)}
            for s in data["scopes"]
        ],
    }


@router.post("/oauth/decision")
async def decide_oauth_request(body: dict, user: dict = Depends(current_user)):
    req_id = str(body.get("req_id") or "")
    approve = bool(body.get("approve"))
    # F22: validate the granted subset against the pending request BEFORE
    # consuming it, so a malformed approve leaves the request retryable.
    granted: list[str] | None = None
    if approve and body.get("granted_scopes") is not None:
        pending = await get_oauth_request(req_id)
        if not pending:
            raise HTTPException(404, "This request has expired. Please try connecting again.")
        raw = body.get("granted_scopes")
        if not isinstance(raw, list) or not all(isinstance(s, str) for s in raw):
            raise HTTPException(400, "granted_scopes must be a list of scope names.")
        if not raw:
            raise HTTPException(400, "Choose at least one scope to share, or deny the request.")
        if not set(raw).issubset(set(pending["scopes"])):
            raise HTTPException(400, "granted_scopes must be a subset of the requested scopes.")
        # Keep the requested order, drop duplicates.
        granted = [s for s in pending["scopes"] if s in set(raw)]
    data = await pop_oauth_request(req_id)
    if not data:
        raise HTTPException(404, "This request has expired. Please try connecting again.")

    redirect_uri = data["redirect_uri"]
    state = data["state"]

    if not approve:
        return {"redirect": _auth_response_url(redirect_uri, {"error": "access_denied", "state": state})}

    # F24: the allowlist may have changed since authorize; no code for an
    # assistant that is no longer on it.
    if not await verified_client_for_id(data["client_id"]):
        raise HTTPException(403, "This assistant is no longer on Sorted's list of assessed assistants.")

    code = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    await _mark_client_in_use(data["client_id"])
    await oauth_codes_col.insert_one({
        "_id": _hash(code),
        "client_id": data["client_id"],
        "uid": user.get("email"),
        "redirect_uri": redirect_uri,
        "scopes": granted if granted is not None else data["scopes"],
        "code_challenge": data["code_challenge"],
        "created_at": now,
        "expires_at": now + timedelta(seconds=CODE_TTL),
        "used_at": None,
    })
    redirect = _auth_response_url(redirect_uri, {"code": code, "state": state})
    return {"redirect": redirect}


# ── Token endpoint ───────────────────────────────────────────────────────

async def _issue_token_pair(
    client_id: str, client_name: str, uid: str, scopes: list,
    origin_code_hash: str | None, rotated_from: str | None = None,
) -> dict:
    now = datetime.now(timezone.utc)
    await _mark_client_in_use(client_id)
    pair_id = secrets.token_hex(16)
    access_token = "sorted_at_" + secrets.token_urlsafe(32)
    refresh_token = "sorted_rt_" + secrets.token_urlsafe(32)

    common = {
        "client_id": client_id,
        "client_name": client_name,
        "uid": uid,
        "scopes": scopes,
        "created_at": now,
        "last_used_at": None,
        "revoked_at": None,
        "pair_id": pair_id,
        "origin_code_hash": origin_code_hash,
    }
    await oauth_tokens_col.insert_one({
        **common, "_id": _hash(access_token), "kind": "access",
        "expires_at": now + timedelta(seconds=ACCESS_TOKEN_TTL),
        "rotated_from": None,
    })
    await oauth_tokens_col.insert_one({
        **common, "_id": _hash(refresh_token), "kind": "refresh",
        "expires_at": now + timedelta(seconds=REFRESH_TOKEN_TTL),
        "rotated_from": rotated_from,
    })
    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL,
        "refresh_token": refresh_token,
        "scope": " ".join(scopes),
    }


async def _handle_authorization_code_grant(form) -> JSONResponse:
    code = form.get("code")
    redirect_uri = form.get("redirect_uri")
    client_id = form.get("client_id")
    code_verifier = form.get("code_verifier")
    if not (code and redirect_uri and client_id and code_verifier):
        return _oauth_error("invalid_request")

    code_hash = _hash(code)
    doc = await oauth_codes_col.find_one({"_id": code_hash})
    if not doc:
        return _oauth_error("invalid_grant")

    now = datetime.now(timezone.utc)

    # This first used_at check is a fast, non-authoritative path for the
    # ordinary sequential-replay case (a client retrying a request it
    # already completed): it lets us skip straight to the revoke-the-family
    # response without a wasted write. It is NOT what prevents two
    # concurrent redemptions of the same code — see the atomic claim below,
    # which is the actual enforcement point (A26: this find_one is a plain
    # read, so two requests racing each other can both observe
    # used_at=None here and both reach the validation below; only the
    # find_one_and_update several lines down is safe against that).
    if doc.get("used_at") is not None:
        await oauth_tokens_col.update_many(
            {"origin_code_hash": code_hash, "revoked_at": None},
            {"$set": {"revoked_at": now}},
        )
        return _oauth_error("invalid_grant", description="Code already used")

    expires_at = as_utc(doc.get("expires_at"))
    if expires_at is None or expires_at <= now:
        return _oauth_error("invalid_grant", description="Code expired")
    if doc.get("client_id") != client_id:
        return _oauth_error("invalid_client")
    if doc.get("redirect_uri") != redirect_uri:
        return _oauth_error("invalid_grant", description="redirect_uri mismatch")
    verified = await verified_client_for_id(client_id)  # F24
    if not verified:
        return _oauth_error("invalid_client", description="Client is not on the allowlist")

    expected_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode()).digest()
    ).rstrip(b"=").decode()
    if not secrets.compare_digest(expected_challenge, doc.get("code_challenge", "")):
        return _oauth_error("invalid_grant", description="code_verifier mismatch")

    # Atomic claim (A26): a single findOneAndUpdate is the actual defence
    # against two concurrent requests both redeeming the same code. Mongo
    # serialises writes to one document, so of any number of callers that
    # reach this line with the same code_hash, exactly one can match
    # {"used_at": None} and come back non-None; every other caller's
    # filter fails to match (the winner already flipped used_at) and gets
    # None back here, however tight the race. This replaces the previous
    # find_one-then-update_one pair, which had a real TOCTOU window: two
    # requests could both pass the plain `doc.get("used_at")` check above
    # before either one's update_one landed, and both would then issue a
    # live token pair from the same code.
    claimed = await oauth_codes_col.find_one_and_update(
        {"_id": code_hash, "used_at": None},
        {"$set": {"used_at": now}},
    )
    if claimed is None:
        # Lost the race (or a concurrent request already claimed it
        # between our read above and this line): treat exactly like the
        # sequential-reuse branch above, revoke every token this code line
        # ever produced.
        await oauth_tokens_col.update_many(
            {"origin_code_hash": code_hash, "revoked_at": None},
            {"$set": {"revoked_at": now}},
        )
        return _oauth_error("invalid_grant", description="Code already used")

    result = await _issue_token_pair(client_id, verified.name, doc["uid"], doc["scopes"], code_hash)
    return JSONResponse(result)


async def _handle_refresh_token_grant(form) -> JSONResponse:
    refresh_token = form.get("refresh_token")
    client_id = form.get("client_id")
    if not (refresh_token and client_id):
        return _oauth_error("invalid_request")

    token_hash = _hash(refresh_token)
    doc = await oauth_tokens_col.find_one({"_id": token_hash})
    now = datetime.now(timezone.utc)
    if not doc or doc.get("kind") != "refresh":
        return _oauth_error("invalid_grant")

    if doc.get("revoked_at"):
        # A74 (T4, pentest OAUTH-06): this refresh token is already dead,
        # either because it was rotated out by an earlier legitimate
        # redemption or because it (or a sibling) was explicitly revoked.
        # A refresh token surfacing again after that is exactly the
        # standard signal for token theft (RFC 9700 section 2.2.2), so the
        # response is the standard breach response: kill the WHOLE grant,
        # every access and refresh token descended from the same
        # `origin_code_hash` (the stable id for this grant's lineage — set
        # once at the original code exchange and carried through every
        # subsequent rotation by `_issue_token_pair` below), not just this
        # one already-dead token. This mirrors the code-reuse cascade
        # above exactly, just keyed the same way.
        await oauth_tokens_col.update_many(
            {"origin_code_hash": doc.get("origin_code_hash"), "revoked_at": None},
            {"$set": {"revoked_at": now}},
        )
        return _oauth_error("invalid_grant")

    if as_utc(doc.get("expires_at")) is None or as_utc(doc["expires_at"]) <= now:
        return _oauth_error("invalid_grant")

    # A84 rework: `revoke_sessions` (account deletion, the dormant sweep)
    # now flips this doc's own `revoked_at` too, but that write and this
    # read can race (the sweep/deletion is not transactional with a
    # concurrent refresh redemption), and a refresh token minted before
    # revoke_sessions gained this write path at all would have no
    # `revoked_at` set yet either. Consulting the identity-wide tombstone
    # directly closes both gaps: there is no try/except around this call,
    # same as `oauth_tokens_col.find_one` above has none, so a lookup
    # failure simply propagates out of this handler to Starlette's default
    # exception middleware, which returns a plain-text "Internal Server
    # Error" 500 with no exception detail in the body — fail-closed (no
    # token pair is ever minted on the way to that response), but not a
    # path `tests/test_no_raw_exception_leak.py` covers, since nothing
    # here is an `except ... as e:` handler threading `e`'s text into a
    # response.
    if await is_revoked(doc["uid"], doc["created_at"]):
        return _oauth_error("invalid_grant")
    try:  # E12: an allow-list revoke ends refresh too; fails closed
        if await is_access_revoked(doc["uid"]):
            return _oauth_error("invalid_grant")
    except Exception:
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=503)
    if doc.get("client_id") != client_id:
        return _oauth_error("invalid_client")
    verified = await verified_client_for_id(client_id)  # F24: before rotating
    if not verified:
        return _oauth_error("invalid_client", description="Client is not on the allowlist")

    # Rotate: the old refresh token is revoked the instant it's redeemed,
    # so it can only ever be used once (reuse of a rotated-out refresh
    # token then simply fails the revoked_at check above like any other
    # dead token). Atomic claim (A26, same reasoning as the authorization
    # code grant above): two requests racing on the same refresh token
    # could both pass the plain `doc.get("revoked_at")` read above before
    # either write lands, so the write that actually revokes it must be
    # conditioned on revoked_at still being None. If we lose the race, a
    # concurrent request beat us to rotating this token, so we fail the
    # same way redeeming an already-revoked token fails, rather than
    # minting a second token pair from it.
    claimed = await oauth_tokens_col.find_one_and_update(
        {"_id": token_hash, "revoked_at": None},
        {"$set": {"revoked_at": now}},
    )
    if claimed is None:
        return _oauth_error("invalid_grant")

    # A74 (T4, pentest OAUTH-06): cascade-revoke the access token minted
    # alongside the refresh token we just rotated out — same `pair_id` as
    # the refresh token being retired. Before this, that sibling access
    # token stayed live until its own TTL even though its refresh token
    # was already dead, which is exactly what OAUTH-06 caught (access1
    # still returning 200 at /mcp right after refresh1 was rotated out).
    # This only needs to reach the immediate sibling pair, not the whole
    # grant: normal rotation keeps exactly one live pair per grant at a
    # time, each rotation having already retired the one before it, so
    # cascading pair-by-pair keeps that invariant. This update runs
    # immediately after the atomic claim above, in the same request, so a
    # caller racing the refresh can keep using the old access token for at
    # most the one in-flight round trip, never longer.
    await oauth_tokens_col.update_many(
        {"pair_id": claimed.get("pair_id"), "kind": "access", "revoked_at": None},
        {"$set": {"revoked_at": now}},
    )

    result = await _issue_token_pair(
        client_id, verified.name, doc["uid"],
        # F22: the refresh token's own grant, never a client-supplied scope.
        [s for s in (doc.get("scopes") or []) if s in V1_SCOPES],
        doc.get("origin_code_hash"), rotated_from=token_hash,
    )
    return JSONResponse(result)


@router.post("/auth/oauth/token")
async def token_endpoint(request: Request):
    form = await request.form()
    grant_type = form.get("grant_type")
    if grant_type == "authorization_code":
        return await _handle_authorization_code_grant(form)
    if grant_type == "refresh_token":
        return await _handle_refresh_token_grant(form)
    return _oauth_error("unsupported_grant_type")


# ── Revocation (RFC 7009) ────────────────────────────────────────────────

@router.post("/auth/oauth/revoke")
async def revoke_token(request: Request):
    form = await request.form()
    token = form.get("token")
    client_id = form.get("client_id")
    if not token:
        return _oauth_error("invalid_request")

    doc = await oauth_tokens_col.find_one({"_id": _hash(token)})
    if doc and (not client_id or doc.get("client_id") == client_id):
        now = datetime.now(timezone.utc)
        # Revoke the whole family (the access/refresh pair minted together),
        # not just the presented token, per the F2 brief.
        await oauth_tokens_col.update_many(
            {"pair_id": doc.get("pair_id"), "revoked_at": None},
            {"$set": {"revoked_at": now}},
        )
    # RFC 7009 section 2.2: respond 200 even for an unknown or
    # already-revoked token, so a caller (or an attacker probing token
    # validity) can't distinguish the cases.
    return JSONResponse({})


# ── Connection management (for F4's "Connected assistants" settings UI) ──

@router.get("/oauth/connections")
async def list_connections(user: dict = Depends(current_user)):
    uid = user.get("email")
    now = datetime.now(timezone.utc)
    by_client: dict[str, dict] = {}
    async for doc in oauth_tokens_col.find({"uid": uid}):
        cid = doc["client_id"]
        entry = by_client.setdefault(cid, {
            "client_id": cid,
            "client_name": doc.get("client_name") or cid,
            "scopes": set(),
            "created_at": doc["created_at"],
            "last_used_at": None,
            "active_tokens": 0,
        })
        is_live = not doc.get("revoked_at") and doc.get("expires_at") and as_utc(doc["expires_at"]) > now
        if is_live:  # F22: report what is currently granted, not past grants
            entry["scopes"].update(doc.get("scopes") or [])
        if doc["created_at"] < entry["created_at"]:
            entry["created_at"] = doc["created_at"]
        last_used = doc.get("last_used_at")
        if last_used and (entry["last_used_at"] is None or last_used > entry["last_used_at"]):
            entry["last_used_at"] = last_used
        if is_live:
            entry["active_tokens"] += 1

    connections = [
        {
            "client_id": entry["client_id"],
            "client_name": entry["client_name"],
            "scopes": sorted(entry["scopes"]),
            "created_at": entry["created_at"].isoformat(),
            "last_used_at": entry["last_used_at"].isoformat() if entry["last_used_at"] else None,
            "active_tokens": entry["active_tokens"],
        }
        for entry in by_client.values()
    ]
    connections.sort(key=lambda c: c["created_at"], reverse=True)
    # F30: settings names only assistants currently validated by the same
    # allowlist that governs registration and MCP access. This intentionally
    # leaves historical connection rows untouched, so a user can still see
    # and revoke a connector after its assessment has been removed.
    supported_assistants = [
        {"id": entry["id"], "name": entry["name"]}
        for entry in load_allowlist()
    ]
    return {"connections": connections, "supported_assistants": supported_assistants}


@router.delete("/oauth/connections/{client_id}")
async def revoke_connection(client_id: str, user: dict = Depends(current_user)):
    uid = user.get("email")
    now = datetime.now(timezone.utc)
    result = await oauth_tokens_col.update_many(
        {"uid": uid, "client_id": client_id, "revoked_at": None},
        {"$set": {"revoked_at": now}},
    )
    return {"ok": True, "revoked": result.modified_count}
