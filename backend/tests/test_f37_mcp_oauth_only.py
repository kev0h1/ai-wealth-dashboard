"""F37 (F26-I3): /mcp accepts only OAuth access tokens from allowlisted
clients. A user's own session bearer, a demo, bot or docs token gets a bare
401 for every method and tool. Allowlisted OAuth tokens still work with their
F22 scopes, F31 per-user limits and the activity log. Run through the real
ASGI app (middleware included) with in-memory stand-ins, like
test_e12_people_http."""
import asyncio

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import app.routers.mcp as mcp
from app.core.config import serializer
from test_e12_people_http import ALICE, _access_token, world  # noqa: F401  (fixture)

_BARE = {"detail": "Not authenticated"}


def _session(email=ALICE):
    return {"Authorization": "Bearer " + serializer.dumps({"name": "T", "email": email})}


_CREDS = {
    "session": _session(),
    "demo": _session("demo@example.com"),
    "bot": {"Authorization": "Bearer sorted_bot_x"},
    "docs": {"Authorization": "Bearer sorted_docs_x"},
    "refresh": {"Authorization": "Bearer sorted_rt_x"},
    "none": {},
}

_CALLS = [
    ("POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
    ("POST", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
    ("POST", {"jsonrpc": "2.0", "id": 3, "method": "ping"}),
    ("POST", {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_accounts", "arguments": {}}}),
    ("POST", [{"jsonrpc": "2.0", "id": 5, "method": "ping"}]),
    ("GET", None),
    ("DELETE", None),
]


@pytest.mark.parametrize("kind", list(_CREDS))
@pytest.mark.parametrize("method,body", _CALLS)
def test_non_oauth_credentials_get_a_bare_401(world, monkeypatch, kind, method, body):
    called = []

    async def boom(*a, **k):
        called.append(1)
        return {}

    monkeypatch.setattr(mcp, "execute_tool", boom)
    r = world.client.request(method, "/mcp", json=body, headers=_CREDS[kind])
    assert r.status_code == 401
    assert r.json() == _BARE
    assert not called


def test_resolver_itself_refuses_a_session_bearer_without_the_middleware():
    token = _session()["Authorization"].encode()
    scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": [(b"authorization", token)]}
    with pytest.raises(HTTPException) as e:
        asyncio.run(mcp.resolve_mcp_principal(Request(scope)))
    assert e.value.status_code == 401
    assert e.value.detail == "Not authenticated"


def _rpc(world, raw, body):
    return world.client.post("/mcp", json=body, headers={"Authorization": f"Bearer {raw}"})


def test_allowlisted_oauth_token_still_works_with_scopes_and_logging(world, monkeypatch):
    raw = _access_token(world, ALICE)  # scopes: accounts:read only (F22)
    audit, ran = [], []

    async def no_ended(uid, now=None):  # F40: no database here, so no ended-consent accounts
        return set()

    monkeypatch.setattr("app.services.mcp_consent.ended_account_ids_now", no_ended)

    async def fake_exec(uid, name, args):
        ran.append((uid, name))
        return {"accounts": []}

    async def fake_audit(principal, tool, ok, latency_ms, dropped, sanitised=0):
        audit.append((principal["uid"], principal["client_id"], tool, ok))

    async def allow(uid):
        return {}

    monkeypatch.setattr(mcp, "execute_tool", fake_exec)
    monkeypatch.setattr(mcp, "_write_audit", fake_audit)
    monkeypatch.setattr(mcp, "check_mcp_allowance", allow)

    listed = _rpc(world, raw, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert listed.status_code == 200
    ok = _rpc(world, raw, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                           "params": {"name": "get_accounts", "arguments": {}}})
    assert ok.status_code == 200 and ok.json()["result"]["isError"] is False
    assert audit == [(ALICE, "c1", "get_accounts", True)]
    assert world.tokens.docs[0]["last_used_at"] is not None
    # F22: a tool outside the token's scopes is refused and never runs.
    denied = _rpc(world, raw, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                               "params": {"name": "get_plans", "arguments": {}}}).json()
    assert "error" in denied
    assert ran == [(ALICE, "get_accounts")]
    assert _rpc(world, raw, {"jsonrpc": "2.0", "id": 4, "method": "ping"}).status_code == 200
    assert world.client.get("/mcp", headers={"Authorization": f"Bearer {raw}"}).status_code == 405
    assert world.client.delete("/mcp", headers={"Authorization": f"Bearer {raw}"}).status_code == 204


def test_allowlist_removal_blocks_get_and_delete_too(world, monkeypatch):
    raw = _access_token(world, ALICE)

    async def unlisted(_cid):
        return None

    monkeypatch.setattr(mcp, "verified_client_for_id", unlisted)
    h = {"Authorization": f"Bearer {raw}"}
    assert _rpc(world, raw, {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert world.client.get("/mcp", headers=h).status_code == 401
    assert world.client.delete("/mcp", headers=h).status_code == 401


def test_per_user_limit_key_is_client_and_user():
    assert mcp._mcp_principal_key({"uid": ALICE, "client_id": "c1"}) == f"c1:{ALICE}"
