"""F45: policy change notices. In-memory fake collections and a fake email
provider; nothing here can reach Mongo, Resend or any real address."""
import asyncio

import pytest
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import app.db.collections as cols
import app.routers.policy_notices as router
import app.services.policy_notices as svc
import app.services.retention as retention
from app.core import config
from app.core.config import PRIMARY_EMAIL
from app.services import email_provider


def _match(d, q):
    for k, v in q.items():
        if isinstance(v, dict) and "$ne" in v:
            if d.get(k) == v["$ne"]:
                return False
        elif d.get(k) != v:
            return False
    return True


class _Cur:
    def __init__(self, docs): self.docs = docs
    def sort(self, key, direction=1):
        self.docs.sort(key=lambda d: d.get(key), reverse=direction == -1); return self
    async def to_list(self, n=None): return [dict(d) for d in (self.docs[:n] if n else self.docs)]


class Col:
    def __init__(self): self.docs = {}
    def find(self, q=None): return _Cur([d for d in self.docs.values() if _match(d, q or {})])
    async def find_one(self, q):
        for d in self.docs.values():
            if _match(d, q): return dict(d)
    async def insert_one(self, doc):
        if doc["_id"] in self.docs: raise DuplicateKeyError("dup")
        self.docs[doc["_id"]] = dict(doc)
    async def update_one(self, q, u):
        for d in self.docs.values():
            if _match(d, q):
                d.update(u.get("$set", {}))
                for k, v in u.get("$inc", {}).items():
                    d[k] = d.get(k, 0) + v
                return type("R", (), {"matched_count": 1})()
        return type("R", (), {"matched_count": 0})()
    async def find_one_and_update(self, q, u, **kw):
        for d in self.docs.values():
            if _match(d, q):
                before = dict(d); d.update(u.get("$set", {})); return before
    async def delete_many(self, q):
        gone = [k for k, d in self.docs.items() if _match(d, q)]
        for k in gone: del self.docs[k]
        return type("R", (), {"deleted_count": len(gone)})()


class FakeProvider:
    def __init__(self, fail=()): self.sent, self.fail = [], set(fail)
    async def send(self, *, to, subject, text, html=None):
        if to in self.fail: raise email_provider.EmailSendError("provider status 500")
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})


USERS = ["alice@example.com", "bob@example.com", "carol@example.com", "demo@example.com", "revoked@example.com"]


@pytest.fixture
def env(monkeypatch):
    notices, receipts = Col(), Col()
    monkeypatch.setattr(svc, "policy_notices_col", notices)
    monkeypatch.setattr(svc, "policy_notice_receipts_col", receipts)
    prov = FakeProvider()
    monkeypatch.setattr(email_provider, "_provider_override", prov)
    monkeypatch.setattr(config, "POLICY_NOTICE_ENABLED", True)
    monkeypatch.setattr(config, "DEMO_LOGIN_EMAIL", "demo@example.com")

    from datetime import datetime, timedelta
    from app.core.session_revocation import _key
    now = datetime.utcnow()  # naive-ok: stored naive UTC
    profiles = Col()
    for u in USERS + ["erased@example.com", "resignup@example.com", "not-an-email"]:
        profiles.docs[u] = {"_id": u, "last_active_at": now - timedelta(days=30)}
    profiles.docs["resignup@example.com"]["last_active_at"] = now
    tombs = Col()
    for u in ("erased@example.com", "resignup@example.com"):
        tombs.docs[_key(u)] = {"_id": _key(u), "not_before": now - timedelta(days=1)}

    class Profiles:
        def find(self, q=None, proj=None):
            docs = list(profiles.docs.values())
            class It:
                def __aiter__(s):
                    async def g():
                        for d in docs: yield dict(d)
                    return g()
            return It()

    monkeypatch.setattr(svc, "user_profiles_col", Profiles())
    monkeypatch.setattr(cols, "session_tombstones_col", tombs)

    async def revoked(email):
        return email == "revoked@example.com"

    import app.core.allowlist as al
    monkeypatch.setattr(al, "is_access_revoked", revoked)
    monkeypatch.setattr(svc, "BATCH_PAUSE_SECONDS", 0)
    return type("E", (), {"notices": notices, "receipts": receipts, "prov": prov})


OWNER = {"email": PRIMARY_EMAIL, "name": "K"}


def run(c): return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(c)


def _create():
    return run(router.create_notice(
        router.NoticeIn(documents=["privacy", "terms"], version="2026-12", effective_date="2027-01-15",
                        summary="We now offer a read-only connector. Your data stays yours."), OWNER))


def test_owner_only(env):
    for bad in ({"email": "alice@example.com"}, {"email": PRIMARY_EMAIL, "bot_name": "x"},
                {"email": PRIMARY_EMAIL, "scopes": ["a"]}, {"email": None, "name": "Bot"}):
        with pytest.raises(HTTPException) as e:
            run(router.create_notice(router.NoticeIn(documents=["terms"], version="1", effective_date="2027-01-01", summary="s"), bad))
        assert e.value.status_code == 403
        with pytest.raises(HTTPException) as e:
            run(router.publish_notice("x", router.PublishIn(), bad))
        assert e.value.status_code == 403


def test_validation(env):
    with pytest.raises(HTTPException) as e:
        run(router.create_notice(router.NoticeIn(documents=["cookies"], version="1", effective_date="2027-01-01", summary="s"), OWNER))
    assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        run(router.create_notice(router.NoticeIn(documents=["terms"], version="1", effective_date="soon", summary="s"), OWNER))


def test_dry_run_counts_and_sends_nothing(env):
    n = _create()
    out = run(router.publish_notice(n["id"], router.PublishIn(dry_run=True), OWNER))
    assert out == {"dry_run": True, "recipients": 4, "to_email": 4, "already_emailed": 0}
    assert env.prov.sent == [] and env.receipts.docs == {}
    assert run(svc.get_notice(n["id"]))["published_at"] is None
    assert run(svc.active_notice_for("alice@example.com")) is None  # draft never shown


def test_real_publish_needs_confirm_and_flag(env, monkeypatch):
    n = _create()
    with pytest.raises(HTTPException) as e:
        run(router.publish_notice(n["id"], router.PublishIn(dry_run=False), OWNER))
    assert e.value.status_code == 400 and env.prov.sent == []
    monkeypatch.setattr(config, "POLICY_NOTICE_ENABLED", False)
    with pytest.raises(HTTPException) as e:
        run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    assert e.value.status_code == 409 and env.prov.sent == []


def test_send_is_idempotent_and_skips_ineligible(env):
    n = _create()
    out = run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    assert out["emailed"] == 4 and out["failed"] == 0 and out["remaining"] == 0
    assert sorted(m["to"] for m in env.prov.sent) == ["alice@example.com", "bob@example.com", "carol@example.com", "resignup@example.com"]
    again = run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    assert again["emailed"] == 0 and len(env.prov.sent) == 4
    body = env.prov.sent[0]
    assert "—" not in body["text"] and "—" not in body["html"]
    base = config.APP_URL.rstrip("/")
    assert f"{base}/privacy" in body["text"] and f"{base}/terms" in body["html"]
    assert "login" not in body["text"].lower().replace("log in", "")


def test_failure_retried_without_double_send(env):
    n = _create()
    env.prov.fail = {"bob@example.com"}
    out = run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    assert out["emailed"] == 3 and out["failed"] == 1
    env.prov.fail = set()
    out = run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    assert out["emailed"] == 1
    assert sorted(m["to"] for m in env.prov.sent) == ["alice@example.com", "bob@example.com", "carol@example.com", "resignup@example.com"]


def test_per_call_cap_leaves_remaining(env):
    n = _create()
    out = run(svc.publish(n["id"], dry_run=False, max_emails=2, batch_size=1, pause=0))
    assert out["emailed"] == 2 and out["remaining"] == 2


def test_no_provider_still_publishes_in_app(env, monkeypatch):
    monkeypatch.setattr(email_provider, "_provider_override", None)
    monkeypatch.setattr(config, "EMAIL_PROVIDER", "")
    n = _create()
    out = run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    assert out["emailed"] == 0 and out["published"] is True
    assert run(router.get_policy_notice({"email": "alice@example.com"}))["notice"]["id"] == n["id"]


def test_in_app_shown_once_and_dismissible(env):
    n = _create()
    run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    alice = {"email": "alice@example.com"}
    got = run(router.get_policy_notice(alice))["notice"]
    assert got["version"] == "2026-12" and [l["document"] for l in got["links"]] == ["privacy", "terms"]
    assert run(router.get_policy_notice({"email": "demo@example.com"}))["notice"] is None
    assert run(router.acknowledge_policy_notice(n["id"], alice)) == {"acknowledged": True}
    run(router.acknowledge_policy_notice(n["id"], alice))  # idempotent
    assert run(router.get_policy_notice(alice))["notice"] is None
    assert run(router.get_policy_notice({"email": "bob@example.com"}))["notice"] is not None
    with pytest.raises(HTTPException):
        run(router.acknowledge_policy_notice("nope", alice))


def test_ack_before_email_does_not_block_email_claim(env):
    n = _create()
    run(router.publish_notice(n["id"], router.PublishIn(dry_run=False, confirm=True), OWNER))
    # an ack by a user who was never emailed (e.g. joined later) gets a receipt; no double email
    run(router.acknowledge_policy_notice(n["id"], {"email": "dave@example.com"}))
    assert len(env.prov.sent) == 4


def test_erasure_covers_receipts():
    assert {"policy_notices_col", "policy_notice_receipts_col"} <= set(cols.ERASURE_MANIFEST)
    receipts = Col()
    run(receipts.insert_one({"_id": "n:alice@example.com", "user_id": "alice@example.com"}))
    run(receipts.insert_one({"_id": "n:bob@example.com", "user_id": "bob@example.com"}))
    r = run(receipts.delete_many({"user_id": "alice@example.com"}))
    assert r.deleted_count == 1 and list(receipts.docs) == ["n:bob@example.com"]


def test_f47_every_live_account_holder_no_bank_needed(env, monkeypatch):
    import app.services.broadcast as bc

    async def boom():
        raise AssertionError("broadcast pool must not decide recipients")
    monkeypatch.setattr(bc, "_real_user_ids", boom)
    ids = run(svc.live_account_holder_ids())
    assert ids == ["alice@example.com", "bob@example.com", "carol@example.com", "resignup@example.com"]
    for gone in ("demo@example.com", "revoked@example.com", "erased@example.com", "not-an-email", "deleted@example.com"):
        assert gone not in ids


def test_f47_access_state_error_fails_closed(env, monkeypatch):
    import app.core.allowlist as al

    async def bad(email):
        raise RuntimeError("db down")
    monkeypatch.setattr(al, "is_access_revoked", bad)
    assert run(svc.live_account_holder_ids()) == []
