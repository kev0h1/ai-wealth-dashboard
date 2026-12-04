"""A197: email sign-in with a one-time code. Synthetic data, fake collections
(the convention of test_g501 / test_open_signup, no mongomock here), a fake
provider that records mail instead of sending it."""
import asyncio
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException

import app.core.config as config
import app.core.identity as identity_module
import app.routers.auth as auth_module
from app.core import demo, ratelimit
from app.core.config import serializer
from app.services import email_provider, email_signin

EMAIL = "newperson@example.com"
DEMO_EMAIL = "appreview@auriqltd.co.uk"
_DEMO_PW = secrets.token_urlsafe(16)


def _run(coro):
    return asyncio.run(coro)


def _match(doc, filt):
    for k, v in filt.items():
        if isinstance(v, dict):
            got = doc.get(k)
            for op, arg in v.items():
                if op == "$gt" and not (got is not None and got > arg):
                    return False
                if op == "$lt" and not (got is not None and got < arg):
                    return False
        elif doc.get(k) != v:
            return False
    return True


class FakeCol:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    async def find_one(self, filt, projection=None):
        for d in self.docs:
            if _match(d, filt):
                return dict(d)
        return None

    def _apply(self, d, update):
        d.update(update.get("$set", {}))
        for k, n in update.get("$inc", {}).items():
            d[k] = d.get(k, 0) + n

    async def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if _match(d, filt):
                self._apply(d, update)
                return SimpleNamespace(modified_count=1)
        if upsert:
            doc = {k: v for k, v in filt.items() if not isinstance(v, dict)}
            doc.update(update.get("$setOnInsert", {}))
            self._apply(doc, update)
            self.docs.append(doc)
            return SimpleNamespace(modified_count=0)
        return SimpleNamespace(modified_count=0)

    async def find_one_and_update(self, filt, update, return_document=None):
        for d in self.docs:
            if _match(d, filt):
                self._apply(d, update)
                return dict(d)
        return None

    async def insert_one(self, doc):
        self.docs.append(dict(doc))


class FakeProvider:
    def __init__(self):
        self.sent = []

    async def send(self, *, to, subject, text, html=None):
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})


class _Req:
    def __init__(self, ip="203.0.113.50"):
        self.url = SimpleNamespace(path="/auth/email/request")
        self.headers = {}
        self.client = SimpleNamespace(host=ip)


@pytest.fixture
def env(monkeypatch):
    cols = {
        "linked_identities_col": FakeCol(), "preferences_col": FakeCol(),
        "user_profiles_col": FakeCol(), "connections_col": FakeCol(),
        "accounts_col": FakeCol(), "manual_accounts_col": FakeCol(),
        "statement_accounts_col": FakeCol(),
    }
    for name, col in cols.items():
        monkeypatch.setattr(identity_module, name, col)
    codes, audit = FakeCol(), FakeCol()
    monkeypatch.setattr(email_signin, "email_signin_codes_col", codes)
    monkeypatch.setattr(email_signin, "email_signin_audit_col", audit)
    provider = FakeProvider()
    monkeypatch.setattr(email_provider, "_provider_override", provider)
    monkeypatch.setattr(config, "EMAIL_SIGNIN_ENABLED", True)
    monkeypatch.setattr(config, "EMAIL_PROVIDER", "postmark")
    monkeypatch.setattr(config, "EMAIL_PROVIDER_API_KEY", "test-key")
    monkeypatch.setattr(config, "EMAIL_FROM", "Sorted <no-reply@example.com>")
    monkeypatch.setattr(config, "DEMO_LOGIN_ENABLED", True)
    monkeypatch.setattr(config, "DEMO_LOGIN_EMAIL", DEMO_EMAIL)
    monkeypatch.setattr(config, "DEMO_PASSWORD_HASH", demo.hash_password(_DEMO_PW))
    monkeypatch.setattr(identity_module, "is_signup_open", lambda: True)
    allowed = {}

    async def _allow(candidate):
        return allowed.get(candidate)
    monkeypatch.setattr(identity_module, "resolve_allowed_signup", _allow)

    async def _fresh():
        return None
    from app.services import runtime_settings
    monkeypatch.setattr(runtime_settings, "ensure_fresh", _fresh)

    async def _not_ok():
        return False
    monkeypatch.setattr(ratelimit, "redis_ok", _not_ok)
    ratelimit._hits.clear()
    yield SimpleNamespace(cols=cols, codes=codes, audit=audit, provider=provider,
                          allowed=allowed, monkeypatch=monkeypatch)
    ratelimit._hits.clear()


def request(email, ip="203.0.113.50"):
    bg = BackgroundTasks()
    out = _run(_request_with_bg(email, ip, bg))
    return out


async def _request_with_bg(email, ip, bg):
    out = await auth_module.email_signin_request(auth_module.EmailRequestBody(email=email), _Req(ip), bg)
    for task in bg.tasks:           # run what Starlette would run after the response
        await task.func(*task.args, **task.kwargs)
    return out


def verify(email, code, ip="203.0.113.50"):
    return _run(auth_module.email_signin_verify(auth_module.EmailVerifyBody(email=email, code=code), _Req(ip)))


def sent_code(env):
    return env.provider.sent[-1]["text"].split("code is ")[1][:6]


def fails(fn, status=401):
    with pytest.raises(HTTPException) as ei:
        fn()
    assert ei.value.status_code == status
    return ei.value


# ---- happy path and linking -------------------------------------------------

def test_new_user_signs_in_and_gets_g501_default(env):
    out = request("  NewPerson@Example.com ")
    assert out == {"ok": True, "method": "code", "expires_in": 600}
    assert len(env.provider.sent) == 1 and env.provider.sent[0]["to"] == EMAIL
    code = sent_code(env)
    res = verify(EMAIL.upper(), code)
    assert res["ok"] is True
    assert serializer.loads(res["session_token"])["email"] == EMAIL
    prefs = [d for d in env.cols["preferences_col"].docs if d["user_id"] == EMAIL]
    assert prefs and prefs[0]["home_pinned_widget"] == "category_pie"


def test_existing_google_account_same_email_links(env):
    env.cols["linked_identities_col"].docs.append(
        {"_id": "email:" + EMAIL, "user_id": EMAIL, "provider": "email", "subject": EMAIL})
    env.cols["preferences_col"].docs.append({"user_id": EMAIL, "home_pinned_widget": "period_compare"})
    request(EMAIL)
    res = verify(EMAIL, sent_code(env))
    assert serializer.loads(res["session_token"])["email"] == EMAIL
    assert [d for d in env.cols["preferences_col"].docs if d["user_id"] == EMAIL][0]["home_pinned_widget"] == "period_compare"


def test_gmail_dot_variant_resolves_to_first_seen_account(env):
    env.cols["linked_identities_col"].docs.append(
        {"_id": "email:ab.c@gmail.com".replace("ab.c", "abc"), "user_id": "a.bc@gmail.com"})
    request("ab.c@gmail.com")
    res = verify("ab.c@gmail.com", sent_code(env))
    assert serializer.loads(res["session_token"])["email"] == "a.bc@gmail.com"


# ---- invite-only and enumeration ---------------------------------------------

def test_invite_only_sends_nothing_and_looks_identical(env):
    env.monkeypatch.setattr(identity_module, "is_signup_open", lambda: False)
    invited = "invited@example.com"
    env.allowed[invited] = invited
    out_open = request(invited)
    n = len(env.provider.sent)
    out_closed = request("stranger@example.com")
    assert out_open == out_closed
    assert len(env.provider.sent) == n            # nothing for the stranger
    assert [r["outcome"] for r in env.audit.docs][-1] == "suppressed"
    fails(lambda: verify("stranger@example.com", "000000"))


def test_revoked_between_request_and_verify_is_generic_refusal(env):
    request(EMAIL)
    code = sent_code(env)
    env.monkeypatch.setattr(identity_module, "is_signup_open", lambda: False)
    e1 = fails(lambda: verify(EMAIL, code))
    e2 = fails(lambda: verify("nobody@example.com", "123456"))
    assert e1.detail == e2.detail


def test_unknown_known_and_invited_responses_identical(env):
    env.cols["linked_identities_col"].docs.append({"_id": "email:known@example.com", "user_id": "known@example.com"})
    a, b = request("known@example.com"), request("unknown@example.com")
    assert a == b


def test_all_verify_failures_share_one_message(env):
    request(EMAIL)
    code = sent_code(env)
    wrong = "000000" if code != "000000" else "111111"
    msgs = {
        fails(lambda: verify(EMAIL, wrong)).detail,
        fails(lambda: verify(EMAIL, "12ab")).detail,
        fails(lambda: verify("other@example.com", code)).detail,
        fails(lambda: verify("not an email", code)).detail,
    }
    assert len(msgs) == 1


# ---- code rules ---------------------------------------------------------------

def test_code_is_six_digits_hashed_and_not_stored(env):
    request(EMAIL)
    code = sent_code(env)
    assert len(code) == 6 and code.isdigit()
    stored = repr(env.codes.docs) + repr(env.audit.docs)
    assert code not in stored.replace(email_signin._code_hash(EMAIL, code), "")
    assert EMAIL not in stored


def test_single_use(env):
    request(EMAIL)
    code = sent_code(env)
    verify(EMAIL, code)
    fails(lambda: verify(EMAIL, code))


def test_expiry(env):
    request(EMAIL)
    code = sent_code(env)
    env.codes.docs[0]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    fails(lambda: verify(EMAIL, code))


def test_attempt_limit_invalidates_even_the_right_code(env):
    request(EMAIL)
    code = sent_code(env)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(email_signin.MAX_ATTEMPTS):
        fails(lambda: verify(EMAIL, wrong))
    fails(lambda: verify(EMAIL, code))


def test_new_request_invalidates_older_code(env):
    request(EMAIL)
    first = sent_code(env)
    for _ in range(5):                 # find a second code that differs
        request(EMAIL, ip="203.0.113.77")
        second = sent_code(env)
        if second != first:
            break
    if second != first:
        fails(lambda: verify(EMAIL, first))
        verify(EMAIL, second)


def test_consume_race_only_one_winner(env):
    request(EMAIL)
    code = sent_code(env)

    async def both():
        return await asyncio.gather(
            email_signin.verify_code(EMAIL, code), email_signin.verify_code(EMAIL, code))
    results = _run(both())
    assert sorted(results) == ["none", "ok"]
    assert results.count("ok") == 1


# ---- rate limits ----------------------------------------------------------------

def test_request_rate_limited_per_email(env):
    for _ in range(3):
        request(EMAIL)
    fails(lambda: request(EMAIL), 429)
    request("someone.else@example.com")          # a different email is unaffected


def test_verify_rate_limited_per_email(env):
    request(EMAIL)
    for _ in range(15):
        try:
            verify(EMAIL, "000000")
        except HTTPException:
            pass
    fails(lambda: verify(EMAIL, "000000"), 429)


def test_per_ip_rules_exist_and_precede_generic_auth_rule():
    prefixes = [r[0] for r in ratelimit.RULES]
    for p in ("/auth/email/request", "/auth/email/verify"):
        assert p in prefixes and prefixes.index(p) < prefixes.index("/auth/")


# ---- demo -------------------------------------------------------------------------

def test_demo_email_gets_password_method_and_no_code(env):
    out = request(DEMO_EMAIL)
    assert out == {"ok": True, "method": "password"}
    assert env.provider.sent == [] and env.codes.docs == []


def test_demo_email_codes_refused_even_with_a_planted_code(env):
    env.codes.docs.append({"_id": email_signin.email_hash(DEMO_EMAIL), "code_hash": email_signin._code_hash(DEMO_EMAIL, "123456"),
                           "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5), "attempts": 0, "used": False})
    fails(lambda: verify(DEMO_EMAIL, "123456"))


def test_demo_disabled_looks_like_an_ordinary_request_and_sends_nothing(env):
    env.monkeypatch.setattr(config, "DEMO_LOGIN_ENABLED", False)
    assert request(DEMO_EMAIL)["method"] == "code"
    assert env.provider.sent == []


def test_demo_password_still_goes_through_existing_route(env):
    res = _run(auth_module.demo_login(auth_module.DemoLoginBody(email=DEMO_EMAIL, password=_DEMO_PW), _Req()))
    assert serializer.loads(res["session_token"])["email"] == DEMO_EMAIL
    with pytest.raises(HTTPException):
        _run(auth_module.demo_login(auth_module.DemoLoginBody(email=DEMO_EMAIL, password="nope"), _Req()))


# ---- flag, config, audit --------------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("EMAIL_SIGNIN_ENABLED", False), ("EMAIL_PROVIDER_API_KEY", ""),
    ("EMAIL_FROM", ""), ("EMAIL_PROVIDER", "carrierpigeon"),
])
def test_disabled_or_missing_config_refuses_cleanly(env, field, value):
    env.monkeypatch.setattr(config, field, value)
    assert _run(auth_module.email_signin_enabled_status()) == {"enabled": False}
    fails(lambda: request(EMAIL), 404)
    fails(lambda: verify(EMAIL, "123456"), 404)
    assert env.provider.sent == []


def test_enabled_status_true_when_configured(env):
    assert _run(auth_module.email_signin_enabled_status()) == {"enabled": True}


def test_audit_records_hashed_email_ip_and_outcome_only(env):
    request(EMAIL)
    code = sent_code(env)
    fails(lambda: verify(EMAIL, "999999" if code != "999999" else "888888"))
    verify(EMAIL, code)
    outcomes = [(r["action"], r["outcome"]) for r in env.audit.docs]
    assert outcomes == [("request", "sent"), ("verify", "wrong_code"), ("verify", "ok")]
    dump = repr(env.audit.docs)
    assert EMAIL not in dump and code not in dump
    assert all(r["ip"] == "203.0.113.50" and len(r["email_hash"]) == 16 for r in env.audit.docs)


def test_provider_failure_does_not_break_request_and_is_audited(env):
    class Boom:
        async def send(self, **kw):
            raise email_provider.EmailSendError("provider status 500")
    env.monkeypatch.setattr(email_provider, "_provider_override", Boom())
    assert request(EMAIL)["ok"] is True
    assert env.audit.docs[-1]["outcome"] == "send_failed"


def test_email_body_is_plain_british_no_links_no_dashes():
    subject, body = email_provider.code_email("123456", 10)
    assert "123456" in body and "10 minutes" in body
    assert "http" not in body and "—" not in body and "–" not in body


def test_normalisation_rejects_injection_and_junk():
    for bad in ("a@b", "a b@example.com", "a@example.com\nBcc: x@y.com", "a@@example.com", "<a>@example.com", "", None, 5):
        assert email_signin.normalise_email(bad) is None
    assert email_signin.normalise_email("  Mixed.Case@Example.COM ") == "mixed.case@example.com"


def test_provider_payloads(monkeypatch):
    seen = {}

    async def fake_post(url, payload, headers):
        seen.update(url=url, payload=payload, headers=headers)
    monkeypatch.setattr(email_provider, "_post", fake_post)
    _run(email_provider.PostmarkProvider("k", "S <a@example.com>", "r@example.com").send(to="u@example.com", subject="s", text="t"))
    assert seen["payload"]["To"] == "u@example.com" and seen["payload"]["ReplyTo"] == "r@example.com"
    _run(email_provider.ResendProvider("k", "S <a@example.com>").send(to="u@example.com", subject="s", text="t"))
    assert seen["payload"]["to"] == ["u@example.com"] and "reply_to" not in seen["payload"]


def test_gmail_variants_share_one_request_bucket(env):
    for variant in ("a.b.c@gmail.com", "abc@gmail.com", "a.bc@gmail.com"):
        request(variant)
    fails(lambda: request("ab.c@gmail.com"), 429)
