"""H164: owner-only API docs and read-only inspection, through the real ASGI
app (middleware included) with in-memory collections. Synthetic users only."""
from datetime import datetime

import pytest

import app.routers.api_docs as api_docs
from app.core.config import PRIMARY_EMAIL, serializer
from test_e12_people_http import ALICE, _bearer, world  # noqa: F401  (fixture)

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]
INSPECT = ["/ops/inspect", "/ops/inspect/upcoming_overrides", "/ops/inspect/recent_transactions",
           "/ops/inspect/not_a_collection", "/ops/inspect/preferences", "/ops/inspect/users"]


class _Cur:
    def __init__(self, docs):
        self.docs, self.limit_n = docs, None

    def sort(self, spec):
        key, direction = spec[0]
        self.docs.sort(key=lambda d: str(d.get(key, "")), reverse=direction < 0)
        return self

    def limit(self, n):
        self.limit_n = n
        self.docs = self.docs[:n]
        return self

    async def to_list(self, n):
        return list(self.docs[:n])


class FCol:
    def __init__(self, docs):
        self.docs, self.queries, self.projections = docs, [], []

    def find(self, query=None, projection=None):
        self.queries.append(query)
        self.projections.append(projection)
        out = []
        for d in self.docs:
            ok = True
            for k, v in query.items():
                if isinstance(v, dict):
                    # A204: transactions.date is a datetime and compared as one.
                    val = d.get(k, "") if any(isinstance(x, datetime) for x in v.values()) else str(d.get(k, ""))
                    if "$gte" in v and not val >= v["$gte"]:
                        ok = False
                    if "$lte" in v and not val <= v["$lte"]:
                        ok = False
                    if "$lt" in v and not val < v["$lt"]:
                        ok = False
                elif d.get(k) != v:
                    ok = False
            if ok:
                if projection:
                    d = {k: v for k, v in d.items() if k in projection or k == "_id"}
                out.append(dict(d))
        return _Cur(out)

    # no write API at all: any write attempt would AttributeError.


@pytest.fixture()
def env(world, monkeypatch):  # noqa: F811
    world.owner = _bearer(PRIMARY_EMAIL)
    txns = [{"_id": f"{PRIMARY_EMAIL}:t{i}", "user_id": PRIMARY_EMAIL, "date": datetime(2026, 11, i + 1),
             "amount": 1.5 * i, "description": "Shop", "access_token": "SECRET-TXN",
             "raw": {"x": 1}, "account_id": f"{PRIMARY_EMAIL}:acct1234"} for i in range(30)]
    txns.append({"_id": "other", "user_id": ALICE, "date": datetime(2026, 11, 30), "amount": 9, "description": "ALICE"})
    world.cols = {
        "upcoming_overrides": FCol([
            {"_id": "o1", "uid": PRIMARY_EMAIL, "key": "rent", "date": "2026-11-01", "amount": 5,
             "email": PRIMARY_EMAIL, "meta": {"consent_id": "c-1", "note": "ok", "who": PRIMARY_EMAIL, "x_api_key": "k"}},
            {"_id": "o2", "uid": ALICE, "key": "rent", "date": "2026-11-01", "amount": 99},
        ]),
        "recurring_series": FCol([{"_id": "r1", "uid": PRIMARY_EMAIL, "key": "gym", "label": "Gym"},
                                  {"_id": "r2", "uid": ALICE, "key": "gym", "label": "ALICE"}]),
        "recurring_judge_verdicts": FCol([{"_id": f"{PRIMARY_EMAIL}::a", "user_id": PRIMARY_EMAIL, "key": "a"}]),
        "pay_period_preferences": FCol([{"_id": "p", "user_id": PRIMARY_EMAIL,
                                         "pay_period_config": {"type": "calendar_month"},
                                         "push_token": "T", "hide_balances": True},
                                        {"_id": "q", "user_id": ALICE, "pay_period_config": {"type": "x"}}]),
        "card_statements": FCol([{"_id": f"{PRIMARY_EMAIL}:c1", "user_id": PRIMARY_EMAIL, "account_id": "c1",
                                  "password_hash": "h", "apr": 20}]),
        "recent_transactions": FCol(txns),
    }
    for name, col in world.cols.items():
        monkeypatch.setitem(api_docs.COLLECTIONS[name], "col", col)
    monkeypatch.setattr(api_docs, "accounts_col", FCol([{"_id": f"{PRIMARY_EMAIL}:acct1234", "connection_id": "cons_abcdef1234"}]))
    return world


def _anon_variants(env):
    return [
        {},
        _bearer("someone@example.com"),
        _bearer(ALICE),
        {"Authorization": "Bearer garbage"},
        {"Authorization": "Bearer sorted_bot_x"},
        {"Authorization": "Bearer sorted_at_abc"},
    ]


_HDRS = ("content-type", "content-security-policy", "www-authenticate", "allow", "cache-control")


def _shape(r):
    return (r.status_code, r.content, {h: r.headers.get(h) for h in _HDRS})


def _callers(env, monkeypatch):
    """Every non-owner caller type, as (label, headers, setup)."""
    return [
        ("anonymous", {}),
        ("garbage", {"Authorization": "Bearer garbage"}),
        ("non-owner", _bearer("someone@example.com")),
        ("bot", {"Authorization": "Bearer sorted_bot_x"}),
        ("oauth", {"Authorization": "Bearer sorted_at_abc"}),
    ]


@pytest.mark.parametrize("path", DOC_PATHS + INSPECT + ["/ops/docs-session"])
def test_non_owner_matches_unknown_path_exactly(env, monkeypatch, path):
    for label, headers in _callers(env, monkeypatch):
        a = env.client.get(path, headers=headers)
        b = env.client.get("/nonexistent", headers=headers)
        if path not in ("/ops/inspect/not_a_collection", "/ops/inspect/preferences", "/ops/inspect/users") or True:
            assert _shape(a) == _shape(b), (label, path, a.status_code, b.status_code)


@pytest.mark.parametrize("path", DOC_PATHS + ["/ops/inspect", "/ops/inspect/upcoming_overrides"])
def test_revoked_session_matches_unknown_path(env, monkeypatch, path):
    import app.core.auth as auth_mod

    async def revoked(email, issued):
        return True
    monkeypatch.setattr(auth_mod, "is_revoked", revoked)
    a = env.client.get(path, headers=env.owner)
    b = env.client.get("/nonexistent", headers=env.owner)
    assert _shape(a) == _shape(b)


def test_docs_session_post_matches_unknown_path(env, monkeypatch):
    for label, headers in _callers(env, monkeypatch):
        a = env.client.post("/ops/docs-session", headers=headers)
        b = env.client.post("/nonexistent", headers=headers)
        assert _shape(a) == _shape(b), (label, a.status_code, b.status_code)


def test_bad_cookie_matches_unknown_path(env):
    env.client.cookies.set(api_docs.COOKIE_NAME, "junk")
    for p in DOC_PATHS:
        assert _shape(env.client.get(p)) == _shape(env.client.get("/nonexistent"))
    env.client.cookies.clear()


@pytest.mark.parametrize("path", DOC_PATHS)
def test_owner_gets_docs(env, path):
    r = env.client.get(path, headers=env.owner)
    assert r.status_code == 200
    if path == "/openapi.json":
        assert "/ops/inspect/{collection}" in r.json()["paths"]
        assert "/docs" not in r.json()["paths"]


def test_cookie_flow_serves_docs_only(env):
    r = env.client.post("/ops/docs-session", headers=env.owner)
    assert r.status_code == 200
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=strict" in r.headers["set-cookie"].lower()
    cookie = env.client.cookies.get(api_docs.COOKIE_NAME)
    env.client.cookies.clear()
    env.client.cookies.set(api_docs.COOKIE_NAME, cookie)
    assert env.client.get("/docs").status_code == 200
    assert env.client.get("/openapi.json").status_code == 200
    # the cookie never authorises inspection
    assert env.client.get("/ops/inspect/upcoming_overrides").status_code == 401
    env.client.cookies.clear()
    assert cookie is not None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("path", ["/ops/inspect", "/ops/inspect/upcoming_overrides"])
def test_no_write_methods_even_for_owner(env, method, path):
    r = env.client.request(method, path, headers=env.owner, json={})
    assert r.status_code == 404
    assert all(not hasattr(c, "update_one") for c in env.cols.values())


def test_index_lists_fixed_allowlist(env):
    r = env.client.get("/ops/inspect", headers=env.owner)
    assert r.status_code == 200
    # G540: the shadow payment_links collection and its owner report join the list.
    assert r.json()["collections"] == sorted([*api_docs.COLLECTIONS, api_docs.PAYMENT_LINK_REPORT])
    assert set(api_docs.COLLECTIONS) == {
        "upcoming_overrides", "recurring_series", "recurring_judge_verdicts",
        "pay_period_preferences", "card_statements", "recent_transactions", "payment_links"}


@pytest.mark.parametrize("name", ["users", "preferences", "oauth_tokens", "..%2Fx", "upcoming_overrides%24ne"])
def test_unlisted_collection_404_for_owner(env, name):
    assert env.client.get(f"/ops/inspect/{name}", headers=env.owner).status_code == 404


def test_only_owner_docs_returned_and_secrets_stripped(env):
    r = env.client.get("/ops/inspect/upcoming_overrides", headers=env.owner)
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 1
    blob = str(body)
    assert "ALICE" not in blob and PRIMARY_EMAIL not in blob and "alice@" not in blob
    d = body["documents"][0]
    assert "uid" not in d and "email" not in d
    assert d["meta"]["consent_id"] == "[redacted]" and d["meta"]["x_api_key"] == "[redacted]"
    assert d["meta"]["who"].startswith("ke***@")
    assert d["meta"]["note"] == "ok"
    assert d["_id"] == "...o1"


def test_uid_param_cannot_widen_scope(env):
    for q in (f"?uid={ALICE}", f"?user_id={ALICE}", f"?email={ALICE}", f"?key[$ne]=x", "?projection=access_token"):
        r = env.client.get("/ops/inspect/upcoming_overrides" + q, headers=env.owner)
        assert r.status_code in (200, 422)
        if r.status_code == 200:
            assert r.json()["count"] <= 1 and "99" not in str(r.json())
    for col in env.cols.values():
        for q in col.queries:
            assert list(q.values())[0] == PRIMARY_EMAIL


def test_filter_is_exact_string_bound_to_field(env):
    r = env.client.get("/ops/inspect/upcoming_overrides?key=nomatch", headers=env.owner)
    assert r.json()["count"] == 0
    r = env.client.get("/ops/inspect/recent_transactions?from_date=bad", headers=env.owner)
    assert r.status_code == 400


def test_transactions_limit_projection_and_secrets(env):
    r = env.client.get("/ops/inspect/recent_transactions", headers=env.owner)
    assert r.json()["count"] == api_docs.DEFAULT_LIMIT
    r = env.client.get("/ops/inspect/recent_transactions?limit=5", headers=env.owner)
    body = r.json()
    assert body["count"] == 5 and body["count"] == 5
    assert "access_token" not in str(body) and "SECRET-TXN" not in str(body) and "raw" not in str(body)
    assert "ALICE" not in str(body)
    assert env.client.get("/ops/inspect/recent_transactions?limit=101", headers=env.owner).status_code == 422
    assert env.client.get("/ops/inspect/recent_transactions?limit=0", headers=env.owner).status_code == 422
    r = env.client.get("/ops/inspect/recent_transactions?limit=100", headers=env.owner)
    assert r.json()["count"] == 30


def test_date_range_filter(env):
    r = env.client.get("/ops/inspect/recent_transactions?from_date=2026-11-10&to_date=2026-11-12", headers=env.owner)
    assert sorted(d["date"] for d in r.json()["documents"]) == ["2026-11-10T00:00:00", "2026-11-11T00:00:00", "2026-11-12T00:00:00"]


def test_pay_period_and_cards_strip_secrets(env):
    r = env.client.get("/ops/inspect/pay_period_preferences", headers=env.owner).json()
    assert r["documents"] == [{"_id": "...p", "pay_period_config": {"type": "calendar_month"}}]
    r = env.client.get("/ops/inspect/card_statements", headers=env.owner).json()
    assert r["documents"][0]["password_hash"] == "[redacted]" and r["documents"][0]["apr"] == 20


def test_rate_limited(env, monkeypatch):
    async def deny(key, limit, window):
        return 7
    monkeypatch.setattr(api_docs.ratelimit, "check_keyed_limit", deny)
    r = env.client.get("/ops/inspect/upcoming_overrides", headers=env.owner)
    assert r.status_code == 429 and r.headers["retry-after"] == "7"


def test_enable_api_docs_does_not_open_docs(env, monkeypatch):
    monkeypatch.setenv("ENABLE_API_DOCS", "1")
    import app.main as main_module
    from fastapi.testclient import TestClient
    c = TestClient(main_module.build_app(True))
    for p in DOC_PATHS:
        assert _shape(c.get(p)) == _shape(c.get("/nonexistent"))
        h = _bearer("someone@example.com")
        assert _shape(c.get(p, headers=h)) == _shape(c.get("/nonexistent", headers=h))


def test_scrub_unit():
    out = api_docs.scrub({"a": [{"Authorization": "x", "ok": 1}], "e": "a@b.co", "user_id": "u", "d": {"d": {"d": {"d": {"d": {"d": {"d": {"d": 1}}}}}}}})
    assert out["a"][0] == {"Authorization": "[redacted]", "ok": 1}
    assert out["e"] == "a***@b.co" and "user_id" not in out


def test_prefix_lookalike_paths_still_need_normal_auth(env):
    # /ops/inspectXYZ is not an owner-only path: the normal bearer check applies.
    assert env.client.get("/ops/inspector").status_code == 401
    assert _shape(env.client.get("/ops/inspect/")) == _shape(env.client.get("/nonexistent"))


def test_scrub_masks_ids_numbers_and_embedded_emails():
    out = api_docs.scrub({"payer_account_id": "u@example.com:abcd1234", "note": "TO 12-34-56 12345678 ref bob@x.com",
                          "date": "2026-11-01", "id": "z"})
    assert out["payer_account_id"] == "...1234"
    assert out["note"] == "TO [number] [number] ref bo***@x.com"
    assert out["date"] == "2026-11-01" and out["id"] == "...z"


# ---- method parity with an unknown path ------------------------------------

OWNER_PATHS = DOC_PATHS + ["/ops/inspect", "/ops/inspect/upcoming_overrides", "/ops/docs-session"]


def _same_as_unknown(env, method, path, headers):
    a = env.client.request(method, path, headers=headers)
    b = env.client.request(method, "/zz-h164-really-unknown", headers=headers)
    assert (a.status_code, a.content) == (b.status_code, b.content), (method, path, a.status_code, b.status_code)


@pytest.mark.parametrize("path", OWNER_PATHS)
@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "PUT", "DELETE", "PATCH"])
def test_other_methods_look_like_unknown_path(env, method, path):
    for headers in [{}, env.owner, _bearer("someone@example.com")]:
        _same_as_unknown(env, method, path, headers)


def test_wrong_method_on_the_two_shapes(env):
    for headers in [{}, env.owner, _bearer("someone@example.com")]:
        _same_as_unknown(env, "GET", "/ops/docs-session", headers)
        _same_as_unknown(env, "POST", "/docs", headers)
        _same_as_unknown(env, "POST", "/ops/inspect", headers)


# ---- docs token ------------------------------------------------------------

def _mint(env):
    env.client.cookies.clear()
    assert env.client.post("/ops/docs-session", headers=env.owner).status_code == 200
    tok = env.client.cookies.get(api_docs.COOKIE_NAME)
    env.client.cookies.clear()
    return tok


def test_docs_token_is_not_a_session_bearer(env):
    tok = _mint(env)
    for path in ["/ops/inspect", "/ops/inspect/upcoming_overrides", "/docs", "/ops/people", "/accounts"]:
        r = env.client.get(path, headers={"Authorization": "Bearer " + tok})
        assert r.status_code in (401, 404), (path, r.status_code)
    assert env.client.get("/ops/people", headers={"Authorization": "Bearer " + tok}).status_code == 401


def test_session_token_is_not_a_docs_token(env):
    sess = env.owner["Authorization"][7:]
    env.client.cookies.set(api_docs.COOKIE_NAME, sess)
    assert _shape(env.client.get("/docs")) == _shape(env.client.get("/nonexistent"))
    env.client.cookies.clear()


def test_expired_docs_token_refused(env, monkeypatch):
    tok = _mint(env)
    env.client.cookies.set(api_docs.COOKIE_NAME, tok)
    assert env.client.get("/docs").status_code == 200
    monkeypatch.setattr(api_docs, "COOKIE_MAX_AGE", -1)
    assert _shape(env.client.get("/docs")) == _shape(env.client.get("/nonexistent"))
    env.client.cookies.clear()


def test_docs_token_refused_after_session_revoked(env, monkeypatch):
    tok = _mint(env)
    env.client.cookies.set(api_docs.COOKIE_NAME, tok)
    assert env.client.get("/docs").status_code == 200

    async def revoked(email, issued):
        return True
    monkeypatch.setattr(api_docs, "is_revoked", revoked)
    assert _shape(env.client.get("/docs")) == _shape(env.client.get("/nonexistent"))
    monkeypatch.undo()
    env.client.cookies.clear()


def test_denied_docs_404_carries_same_csp_as_unknown_path(env):
    a = env.client.get("/docs", headers=_bearer("someone@example.com"))
    b = env.client.get("/zz-h164-really-unknown", headers=_bearer("someone@example.com"))
    assert a.headers.get("content-security-policy") == b.headers.get("content-security-policy")
    assert a.headers.get("content-security-policy")


@pytest.mark.parametrize("q", ["?limit=0", "?limit=abc", "?limit=101", "?key=" + "x" * 500, "?from_date=zz"])
def test_bad_query_does_not_reveal_route_to_non_owner(env, q):
    for headers in [_bearer("someone@example.com"), {}, {"Authorization": "Bearer garbage"}]:
        a = env.client.get("/ops/inspect/upcoming_overrides" + q, headers=headers)
        b = env.client.get("/nonexistent" + q, headers=headers)
        assert _shape(a) == _shape(b), (q, a.status_code, b.status_code)


@pytest.mark.parametrize("path", ["/docs/", "/redoc/", "/openapi.json/", "/ops/inspect/", "/ops/inspect/upcoming_overrides/",
                                  "/ops/docs-session/", "/docs//", "/ops/inspect//"])
def test_trailing_slash_variants_look_unknown(env, monkeypatch, path):
    for label, headers in _callers(env, monkeypatch) + [("owner", env.owner)]:
        a = env.client.get(path, headers=headers, follow_redirects=False)
        b = env.client.get("/nonexistent/", headers=headers, follow_redirects=False)
        assert _shape(a) == _shape(b), (label, path, a.status_code, b.status_code)
