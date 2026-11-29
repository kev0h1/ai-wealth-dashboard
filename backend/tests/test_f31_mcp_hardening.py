"""F31: MCP hardening from the F26 retest.

L1: an identical registration reuses the existing client, and a registration
that never obtained a code or token carries an `unused_expires_at` the TTL
index reaps; use clears it. I2: the /mcp tool-call limits are keyed by OAuth
client and user together, with an overall per-client ceiling.

Synthetic only: in-memory fakes, no real Mongo or Redis.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from pymongo.errors import DuplicateKeyError

import app.core.mcp_client_allowlist as allowlist_mod
import app.core.ratelimit as ratelimit_mod
import app.routers.mcp as mcp
import app.routers.oauth as oauth

_REVIEW = {"reviewed_on": "2026-11-24", "reviewed_by": "test", "terms_url": "https://example.test/terms"}
URIS_A = ["https://claude.ai/cb", "https://claude.ai/api/cb"]


def _run(coro):
    return asyncio.run(coro)


class _Clients:
    """Enough of a Motor collection for register_client and
    _mark_client_in_use, including the unique registration_key index."""

    def __init__(self):
        self.docs = {}

    @staticmethod
    def _match(doc, query):
        for k, v in query.items():
            if isinstance(v, dict) and "$exists" in v:
                if (k in doc) != v["$exists"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True

    async def find_one(self, query):
        for d in self.docs.values():
            if self._match(d, query):
                return dict(d)
        return None

    async def insert_one(self, doc):
        key = doc.get("registration_key")
        if key and any(d.get("registration_key") == key for d in self.docs.values()):
            raise DuplicateKeyError("dup")
        self.docs[doc["_id"]] = dict(doc)

    async def update_one(self, query, update):
        for d in self.docs.values():
            if self._match(d, query):
                d.update(update.get("$set", {}))
                for k in update.get("$unset", {}):
                    d.pop(k, None)
                return None


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    f = tmp_path / "allowlist.json"
    f.write_text(json.dumps({"clients": [
        {"id": "claude", "name": "Claude", "redirect_uris": URIS_A + ["https://claude.ai/other"], "review": _REVIEW},
        {"id": "gpt", "name": "ChatGPT", "redirect_uris": ["https://chatgpt.com/cb"], "review": _REVIEW},
    ]}))
    monkeypatch.setenv("MCP_CLIENT_ALLOWLIST_FILE", str(f))
    clients = _Clients()
    monkeypatch.setattr(oauth, "oauth_clients_col", clients)
    monkeypatch.setattr(allowlist_mod, "oauth_clients_col", clients)

    async def _not_ok():
        return False
    monkeypatch.setattr(ratelimit_mod, "redis_ok", _not_ok)
    monkeypatch.setattr(mcp, "redis_ok", _not_ok)
    ratelimit_mod._hits.clear()
    mcp._daily_local_hits.clear()
    return clients


def _reg(name="Claude", uris=None):
    return oauth.register_client({"client_name": name, "redirect_uris": uris or URIS_A})


def test_identical_registration_reuses_one_client(_setup):
    first = _run(_reg())
    second = _run(_reg(name="Something else", uris=list(reversed(URIS_A)) + [URIS_A[0]]))
    assert first["client_id"] == second["client_id"]
    assert len(_setup.docs) == 1
    assert "client_secret" not in second
    assert second["token_endpoint_auth_method"] == "none"


def test_different_redirect_set_or_assistant_gets_a_new_client(_setup):
    a = _run(_reg())
    b = _run(_reg(uris=[URIS_A[0]]))
    c = _run(_reg(name="ChatGPT", uris=["https://chatgpt.com/cb"]))
    assert len({a["client_id"], b["client_id"], c["client_id"]}) == 3
    assert len(_setup.docs) == 3


def test_concurrent_identical_registrations_collapse(_setup):
    async def _both():
        return await asyncio.gather(_reg(), _reg())
    r = _run(_both())
    assert r[0]["client_id"] == r[1]["client_id"]
    assert len(_setup.docs) == 1


def test_new_registration_carries_expiry_and_reuse_extends_it(_setup):
    r = _run(_reg())
    doc = _setup.docs[r["client_id"]]
    first_expiry = doc["unused_expires_at"]
    assert first_expiry > datetime.now(timezone.utc) + timedelta(days=29)
    doc["unused_expires_at"] = datetime.now(timezone.utc) + timedelta(days=1)
    _run(_reg())
    assert _setup.docs[r["client_id"]]["unused_expires_at"] > datetime.now(timezone.utc) + timedelta(days=29)


def test_use_clears_expiry_and_reuse_does_not_restore_it(_setup):
    r = _run(_reg())
    _run(oauth._mark_client_in_use(r["client_id"]))
    assert "unused_expires_at" not in _setup.docs[r["client_id"]]
    again = _run(_reg())
    assert again["client_id"] == r["client_id"]
    assert "unused_expires_at" not in _setup.docs[r["client_id"]]


def test_code_and_token_issuance_both_mark_in_use(_setup, monkeypatch):
    class _Col:
        async def insert_one(self, doc):
            pass
    monkeypatch.setattr(oauth, "oauth_tokens_col", _Col())
    r = _run(_reg())
    assert "unused_expires_at" in _setup.docs[r["client_id"]]
    _run(oauth._issue_token_pair(r["client_id"], "Claude", "u@example.com", ["accounts:read"], None))
    assert "unused_expires_at" not in _setup.docs[r["client_id"]]


# ── I2 ───────────────────────────────────────────────────────────────────

def _principal(client_id, uid):
    return {"uid": uid, "client": "oauth", "client_id": client_id, "scopes": set(mcp.V1_SCOPES)}


def _call(i=1):
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {}}


def test_principal_key_is_client_and_user():
    assert mcp._mcp_principal_key(_principal("c1", "a@x")) != mcp._mcp_principal_key(_principal("c1", "b@x"))
    assert mcp._mcp_principal_key(_principal("c1", "a@x")) != mcp._mcp_principal_key(_principal("c2", "a@x"))
    assert mcp._mcp_principal_key({"uid": "a@x"}) == "a@x"


def test_two_users_on_one_client_have_separate_burst_limits():
    a, b = _principal("c1", "a@x"), _principal("c1", "b@x")
    for i in range(mcp.MCP_BURST_PER_MINUTE):
        assert _run(mcp.check_mcp_principal_limit(a, _call(i))) is None
    assert _run(mcp.check_mcp_principal_limit(a, _call())).status_code == 429
    assert _run(mcp.check_mcp_principal_limit(b, _call())) is None


def test_daily_cap_is_per_user_on_a_shared_client():
    ka = mcp._mcp_principal_key(_principal("c1", "a@x"))
    kb = mcp._mcp_principal_key(_principal("c1", "b@x"))
    for _ in range(mcp.MCP_DAILY_SOFT_CAP):
        assert _run(mcp._check_mcp_daily_cap(ka, mcp.MCP_DAILY_SOFT_CAP)) is None
    assert _run(mcp._check_mcp_daily_cap(ka, mcp.MCP_DAILY_SOFT_CAP)) is not None
    assert _run(mcp._check_mcp_daily_cap(kb, mcp.MCP_DAILY_SOFT_CAP)) is None


def test_per_client_ceiling_holds_across_users(monkeypatch):
    monkeypatch.setattr(mcp, "MCP_CLIENT_BURST_PER_MINUTE", 5)
    results = []
    for i in range(8):
        resp = _run(mcp.check_mcp_principal_limit(_principal("c9", f"u{i}@x"), _call(i)))
        results.append(resp)
    assert all(r is None for r in results[:5])
    assert all(r is not None and r.status_code == 429 for r in results[5:])
    # a different client is unaffected
    assert _run(mcp.check_mcp_principal_limit(_principal("c10", "u0@x"), _call())) is None
