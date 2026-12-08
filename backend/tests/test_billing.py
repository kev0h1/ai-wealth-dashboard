"""Tests for B5 (Stripe billing, test mode, behind BILLING_ENABLED).

Covers app.services.billing (checkout/portal session creation, webhook
signature verification, idempotent event handling and each event type's
effect on subscriptions_col / the pack collections), app.routers.billing
(BILLING_NOT_LIVE gating, the webhook route's signature-failure 400), GET
/subscription's billing_live toggling, and
app.core.config._parse_stripe_price_ids.

No real `stripe` package is imported anywhere in this file — `stripe` is
monkeypatched onto app.services.billing.stripe directly with a small fake
built by `_make_fake_stripe()` below, matching that module's own lazy
`_stripe()` contract (a non-None module-level `stripe` is returned as-is,
no import attempted). No mongomock is available in this environment (see
test_finexer_webhook.py's own note) — DB-touching collections are replaced
with `_FakeCol`, a near-copy of that file's own fixture.

Route functions are called directly (not via TestClient/HTTP), matching
test_penny_topup_packs.py / test_finexer_webhook.py's convention. The
webhook route additionally needs a fake Request exposing async `.body()`
and a plain-dict-like `.headers`, mirroring test_finexer_webhook.py's own
`_FakeRequest`.
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from starlette.datastructures import Headers

import app.core.config as config_module
import app.core.subscription as subscription_module
import app.db.collections as db_collections_module
import app.routers.billing as billing_router_module
import app.routers.subscription as subscription_router_module
import app.services.billing as billing_module
from tests.conftest import patch_billing_enabled as _patch_billing_enabled

UID = "billing-test@example.com"


def _run(coro):
    return asyncio.run(coro)


# ── Fakes ──────────────────────────────────────────────────────────────────

class _FakeCol:
    """Stand-in for a Motor collection — find_one()/insert_one()/
    update_one() with exact-key-equality query matching. Mirrors _FakeCol
    in test_finexer_webhook.py."""

    def __init__(self, docs=None):
        self.docs: list[dict] = list(docs or [])
        self._next_id = 1

    @staticmethod
    def _match(d, q):
        for key, value in (q or {}).items():
            if key == "$or":
                if not any(_FakeCol._match(d, branch) for branch in value):
                    return False
                continue
            if isinstance(value, dict) and "$exists" in value:
                if (key in d) is not bool(value["$exists"]):
                    return False
                continue
            if isinstance(value, dict) and "$in" in value:
                # C21: Stripe-side filters match provider in ("stripe", None);
                # None matches a document with no provider field.
                if d.get(key) not in value["$in"]:
                    return False
                continue
            if isinstance(value, dict) and "$lte" in value:
                if key not in d or d[key] > value["$lte"]:
                    return False
                continue
            if d.get(key) != value:
                return False
        return True

    async def find_one(self, query=None, projection=None):
        query = query or {}
        for d in self.docs:
            if self._match(d, query):
                return d
        return None

    def find(self, query=None, projection=None):
        return _FakeCursor([d for d in self.docs if self._match(d, query or {})])

    async def insert_one(self, doc):
        doc = dict(doc)
        doc.setdefault("_id", f"doc{self._next_id}")
        self._next_id += 1
        self.docs.append(doc)
        return _InsertResult(doc["_id"])

    async def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if self._match(d, filt):
                d.update(update.get("$set") or {})
                for key in (update.get("$unset") or {}):
                    d.pop(key, None)
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            new_doc = dict(filt)
            new_doc.update(update.get("$set") or {})
            new_doc.update(update.get("$setOnInsert") or {})
            self.docs.append(new_doc)
        return SimpleNamespace(matched_count=0, modified_count=0)

    async def find_one_and_update(self, filt, update, upsert=False, return_document=None):
        for d in self.docs:
            if self._match(d, filt):
                d.update(update.get("$set") or {})
                for key in (update.get("$unset") or {}):
                    d.pop(key, None)
                return d
        if upsert:
            user_id = filt.get("user_id")
            if user_id and any(d.get("user_id") == user_id for d in self.docs):
                raise DuplicateKeyError("duplicate user_id")
            new_doc = {"user_id": user_id} if user_id else {}
            new_doc.update(update.get("$set") or {})
            new_doc.update(update.get("$setOnInsert") or {})
            self.docs.append(new_doc)
            return new_doc
        return None


class _FakeCursor:
    """C21: get_subscription reads every per-provider document through
    `async for` over find(), and some callers use `.to_list()`."""

    def __init__(self, docs):
        self._docs = docs

    def __aiter__(self):
        async def gen():
            for d in self._docs:
                yield d
        return gen()

    async def to_list(self, _length=None):
        return list(self._docs)


class _InsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _FakeRequest:
    """Minimal stand-in for fastapi.Request — the webhook route only ever
    awaits .body() and reads request.headers.get(...)."""

    def __init__(self, raw: bytes, headers: dict | None = None):
        self._raw = raw
        self.headers = headers or {}

    async def body(self):
        return self._raw


def _obj(**kw):
    return type("Obj", (), kw)()


class _FakeStripeObject:
    """Deliberately small fake of stripe._stripe_object.StripeObject (the
    real base class behind stripe.Event), just honest enough about the
    one thing this whole item is about: a StripeObject is NOT a dict.
    Real stripe-python backs attribute/item access onto an internal
    `_data` dict but explicitly blocks the dict methods people reach for
    out of habit — get/keys/values/items/pop/setdefault — raising
    AttributeError with a pointed message instead
    (StripeObject._DICT_METHOD_NAMES / __getattr__, verified against the
    installed stripe==15.6.1 source). Nested dicts/lists are wrapped the
    same way, so `event["data"]["object"]` is a _FakeStripeObject too,
    matching the real Event/StripeObject nesting — a handler reaching two
    levels deep hits the same trap, not just the top level. `.to_dict()`
    unwraps everything back to plain dicts/lists, recursively, mirroring
    StripeObject.to_dict()/_to_dict_recursive (recursive by default).

    Deliberately NOT a full StripeObject reimplementation (no __setitem__,
    no _unsaved_values, no API-request machinery) — that would be testing
    this fake instead of billing.py's own boundary-conversion contract.
    """

    _DICT_METHOD_NAMES = frozenset({"get", "keys", "values", "items", "pop", "setdefault"})

    def __init__(self, data):
        object.__setattr__(self, "_data", data)

    def _wrap(self, value):
        if isinstance(value, dict):
            return _FakeStripeObject(value)
        if isinstance(value, list):
            return [self._wrap(v) for v in value]
        return value

    def __getitem__(self, key):
        return self._wrap(self._data[key])

    def __getattr__(self, key):
        if key in type(self)._DICT_METHOD_NAMES:
            raise AttributeError(
                f"'{key}' is a dict method, but a Event is not a dict. "
                "Use .to_dict() to convert it."
            )
        try:
            return self._wrap(self._data[key])
        except KeyError as err:
            raise AttributeError(key) from err

    def to_dict(self):
        def unwrap(value):
            if isinstance(value, dict):
                return {k: unwrap(v) for k, v in value.items()}
            if isinstance(value, list):
                return [unwrap(v) for v in value]
            return value
        return unwrap(self._data)


def _make_fake_stripe(valid_secret="whsec_test", valid_sig="valid-sig"):
    """A minimal fake of the parts of the `stripe` SDK app.services.billing
    actually calls: checkout.Session.create, billing_portal.Session.create,
    Customer.create, Webhook.construct_event. Each `*_calls` list records
    the kwargs it was called with so tests can assert on them."""
    checkout_calls: list[dict] = []
    portal_calls: list[dict] = []
    customer_calls: list[dict] = []

    class _CheckoutSession:
        @staticmethod
        def create(**kwargs):
            checkout_calls.append(kwargs)
            return _obj(url=f"https://checkout.stripe.com/test/{len(checkout_calls)}", id=f"cs_{len(checkout_calls)}")

    class _Checkout:
        Session = _CheckoutSession

    class _PortalSession:
        @staticmethod
        def create(**kwargs):
            portal_calls.append(kwargs)
            return _obj(url="https://billing.stripe.com/test/portal")

    class _BillingPortal:
        Session = _PortalSession

    class _Customer:
        @staticmethod
        def create(**kwargs):
            customer_calls.append(kwargs)
            return _obj(id=f"cus_{len(customer_calls) + 1}")

    class _SignatureVerificationError(Exception):
        pass

    class _Webhook:
        @staticmethod
        def construct_event(payload, sig_header, secret):
            if secret != valid_secret or sig_header != valid_sig:
                raise _SignatureVerificationError("bad signature")
            # Real stripe.Webhook.construct_event returns a stripe.Event
            # (a StripeObject), never a plain dict — wrap it the same way
            # so a test exercising this fake catches the same class of bug
            # a real Stripe delivery would.
            return _FakeStripeObject(json.loads(payload))

    fake = _obj(
        checkout=_Checkout, billing_portal=_BillingPortal, Customer=_Customer,
        Webhook=_Webhook, api_key=None,
        error=_obj(SignatureVerificationError=_SignatureVerificationError),
    )
    fake.checkout_calls = checkout_calls
    fake.portal_calls = portal_calls
    fake.customer_calls = customer_calls
    return fake


def _patch_collections(monkeypatch, **cols):
    """Patch app.db.collections.<name> for every kwarg given — the lazy
    `from app.db.collections import X` inside each billing_module/
    subscription_module function picks up whatever is on the module at
    call time, matching test_finexer_webhook.py's own convention."""
    for name, col in cols.items():
        monkeypatch.setattr(db_collections_module, name, col)


# `_patch_billing_enabled` used to live here, but B34 moved it to
# tests/conftest.py (as `patch_billing_enabled`, imported above under this
# file's original name) once tests/test_mcp_call_packs.py also needed it —
# see that function's own docstring for why each module's binding has to be
# patched independently.


_FULL_PRICE_IDS = {
    "lite": "price_lite", "standard": "price_standard",
    "plus": "price_plus",
    # B53: retired tiers' price ids, present only so existing Stripe
    # subscriptions still resolve (to plus) in the webhook.
    "connect": "price_connect", "max": "price_max",
    "connect_six_months": "price_connect_six_months", "connect_annual": "price_connect_annual",
    "max_six_months": "price_max_six_months", "max_annual": "price_max_annual",
    **{
        f"{tier}_{period}": f"price_{tier}_{period}"
        for tier in ("lite", "standard", "plus")
        for period in ("six_months", "annual")
    },
    "penny_small": "price_penny_small", "penny_medium": "price_penny_medium",
    "penny_large": "price_penny_large", "mcp_1000": "price_mcp_1000",
}


# ── 1. STRIPE_PRICE_IDS parsing ───────────────────────────────────────────

def test_parse_stripe_price_ids_well_formed():
    parsed = config_module._parse_stripe_price_ids("lite=price_a,standard=price_b, plus = price_c ")
    assert parsed == {"lite": "price_a", "standard": "price_b", "plus": "price_c"}


def test_parse_stripe_price_ids_skips_malformed_entries():
    parsed = config_module._parse_stripe_price_ids("lite=price_a,nonsense,=novalue,nokey=,standard=price_b")
    assert parsed == {"lite": "price_a", "standard": "price_b"}


def test_parse_stripe_price_ids_empty_string():
    assert config_module._parse_stripe_price_ids("") == {}


def test_billing_enabled_requires_secret_key_and_every_price_id():
    # Mirrors the formula in app.core.config: BILLING_ENABLED = bool(secret)
    # and all(required keys present). B27 (2026-09-12): three_months was
    # dropped from _STRIPE_LONGER_PERIODS, so this was 16 keys; B53 (Plus replaced Connect and Max) makes it 13.
    required = config_module._STRIPE_REQUIRED_PRICE_KEYS
    complete = {k: f"price_{k}" for k in required}
    assert len(required) == 10
    assert "lite_three_months" not in required
    assert "standard_six_months" not in required  # B62: no longer sold
    assert "standard_annual" in required
    assert "plus_annual" in required
    assert "max_annual" not in required and "connect" not in required
    assert bool("sk_test_x") and all(k in complete for k in required)

    incomplete = dict(complete)
    del incomplete["plus"]
    assert not (bool("sk_test_x") and all(k in incomplete for k in required))

    assert not (bool("") and all(k in complete for k in required))


# ── 2. Checkout session creation ──────────────────────────────────────────

def test_create_checkout_session_for_a_tier(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    url = _run(billing_module.create_checkout_session(
        UID, kind="subscription", target="standard",
        success_url="https://app/success", cancel_url="https://app/cancel",
    ))

    assert url == "https://checkout.stripe.com/test/1"
    call = fake_stripe.checkout_calls[0]
    assert call["mode"] == "subscription"
    assert call["client_reference_id"] == UID
    expected_metadata = {
        "uid": UID, "kind": "subscription", "target": "standard",
        "billing_period": "monthly", "trial": "false",
    }
    assert call["metadata"] == expected_metadata
    assert call["subscription_data"] == {"metadata": expected_metadata}
    assert call["line_items"] == [{"price": "price_standard", "quantity": 1}]
    assert call["success_url"] == "https://app/success"
    assert call["cancel_url"] == "https://app/cancel"
    # A Stripe customer was created and persisted for reuse.
    assert len(fake_stripe.customer_calls) == 1


def test_create_checkout_session_refuses_six_month_period_b62(monkeypatch):
    """B62: six_months is no longer offered. A new Stripe checkout for it is
    refused with a BillingError (the router turns that into a 4xx) before
    Stripe is touched, even with its price id still configured."""
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    with pytest.raises(billing_module.BillingError, match="not currently offered"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="lite", billing_period="six_months", trial=True,
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))
    assert fake_stripe.checkout_calls == []


def test_billing_router_checkout_refuses_six_months_with_a_400_b62(monkeypatch):
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    with pytest.raises(HTTPException) as exc:
        _run(billing_router_module.create_checkout(
            {"kind": "subscription", "target": "plus", "billing_period": "six_months"},
            user={"email": UID},
        ))
    assert exc.value.status_code == 400
    assert "not currently offered" in exc.value.detail


def test_create_checkout_session_annual_trial_is_fixed_at_14_days(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    _run(billing_module.create_checkout_session(
        UID, kind="subscription", target="plus", billing_period="annual", trial=True,
        success_url="https://app/success", cancel_url="https://app/cancel",
    ))

    call = fake_stripe.checkout_calls[0]
    # B65: the trial is 14 days of Standard but the plan picked is what is billed
    # from day 14 (Kevin 2026-12-06), so the picked plan's price is the line item.
    assert call["line_items"] == [{"price": "price_plus_annual", "quantity": 1}]
    assert call["payment_method_collection"] == "always"
    assert call["subscription_data"]["trial_period_days"] == 14
    assert call["subscription_data"]["metadata"]["trial"] == "true"


def test_create_checkout_session_rejects_trial_on_disabled_period(monkeypatch):
    """B28 (2026-09-13) widened SUBSCRIPTION_TRIAL_PERIODS to every period
    in SUBSCRIPTION_PERIODS_ENABLED, so a trial on "monthly" is now
    accepted (see test_create_checkout_session_trial_accepted_on_every_enabled_period
    below). B27 (2026-09-12) already dropped "three_months" from
    SUBSCRIPTION_PERIODS_ENABLED; this test makes sure a trial request
    can't slip it back in as an accidental side door - the
    "not currently offered" guard must still fire before the trial is
    ever considered."""
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    with pytest.raises(billing_module.BillingError, match="not currently offered"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period="three_months", trial=True,
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))


def test_create_checkout_session_trial_accepted_on_every_enabled_period(monkeypatch):
    """B28 (2026-09-13): Kevin widened the 14-day trial to every currently
    enabled billing period, not annual only, because tying it to yearly
    made it a lever into a 12-month commitment. Exercises both
    periods SUBSCRIPTION_PERIODS_ENABLED currently lists."""
    for period in ("monthly", "annual"):
        fake_stripe = _make_fake_stripe()
        monkeypatch.setattr(billing_module, "stripe", fake_stripe)
        monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
        _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
        _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period=period, trial=True,
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))

        call = fake_stripe.checkout_calls[0]
        assert call["subscription_data"]["trial_period_days"] == 14
        assert call["subscription_data"]["metadata"]["trial"] == "true"


def test_create_checkout_session_rejects_disabled_billing_period(monkeypatch):
    """B22: SUBSCRIPTION_PERIODS_ENABLED is Kevin-flippable — if he drops a
    period (three_months, dropped B27 2026-09-12, was the first), checkout
    must reject it even though it is still a structurally valid key in
    SUBSCRIPTION_BILLING_PERIODS. Exercised here with an explicit
    monkeypatch (rather than relying on three_months already being
    disabled by default) so this test still means something if a further
    period is ever dropped."""
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    monkeypatch.setattr(billing_module, "SUBSCRIPTION_PERIODS_ENABLED", ("monthly", "annual"))
    with pytest.raises(billing_module.BillingError, match="not currently offered"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period="three_months",
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))


def test_create_checkout_session_rejects_trial_when_period_not_in_trial_periods(monkeypatch):
    """Same guard, exercised the other way round: SUBSCRIPTION_TRIAL_PERIODS
    controls the trial independently of SUBSCRIPTION_PERIODS_ENABLED — a
    period can be offered without a trial."""
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    monkeypatch.setattr(billing_module, "SUBSCRIPTION_TRIAL_PERIODS", ())
    with pytest.raises(billing_module.BillingError, match="not available with this billing period"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period="annual", trial=True,
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))


def test_checkout_rejects_second_subscription_for_active_stripe_user(monkeypatch):
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, subscriptions_col=_FakeCol([{
        "user_id": UID, "tier": "lite", "status": "active",
        "source": "stripe", "stripe_subscription_id": "sub_live",
    }]))
    with pytest.raises(billing_module.BillingError, match="existing subscription"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period="annual",
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))


def test_checkout_rejects_repeat_trial_after_expired_stripe_subscription(monkeypatch):
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, subscriptions_col=_FakeCol([{
        "user_id": UID, "tier": "standard", "status": "expired",
        "source": "stripe", "stripe_subscription_id": "sub_old",
    }]))
    with pytest.raises(billing_module.BillingError, match="already been used"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period="annual", trial=True,
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))


def _trial_checkout(monkeypatch, doc):
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol([doc]))
    return billing_module._validate_subscription_checkout(UID, True)


def test_b47_reset_marker_makes_canceled_stripe_doc_trial_eligible(monkeypatch):
    from datetime import datetime, timezone
    doc = {"user_id": UID, "status": "expired", "source": "stripe",
           "stripe_subscription_id": "sub_old", "trial_reset_at": datetime.now(timezone.utc)}
    _run(_trial_checkout(monkeypatch, doc))  # no raise


def test_b47_no_marker_canceled_stripe_doc_still_ineligible(monkeypatch):
    doc = {"user_id": UID, "status": "expired", "source": "stripe", "stripe_subscription_id": "sub_old"}
    with pytest.raises(billing_module.BillingError, match="already been used"):
        _run(_trial_checkout(monkeypatch, doc))


def test_b47_live_stripe_doc_ineligible_even_with_marker(monkeypatch):
    from datetime import datetime, timezone
    doc = {"user_id": UID, "status": "active", "source": "stripe", "stripe_subscription_id": "sub_l",
           "trial_reset_at": datetime.now(timezone.utc)}
    with pytest.raises(billing_module.BillingError, match="existing subscription"):
        _run(_trial_checkout(monkeypatch, doc))


def test_b47_trial_used_after_reset_is_ineligible_again(monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    doc = {"user_id": UID, "status": "expired", "source": "stripe", "stripe_subscription_id": "sub_n",
           "trial_reset_at": now - timedelta(days=1), "trial_used_at": now}
    with pytest.raises(billing_module.BillingError, match="already been used"):
        _run(_trial_checkout(monkeypatch, doc))


def test_subscription_checkout_reservation_reuses_same_session_and_blocks_different_choice(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    args = dict(
        kind="subscription", target="lite", billing_period="annual", trial=False,
        success_url="https://app/success", cancel_url="https://app/cancel",
    )
    first = _run(billing_module.create_checkout_session(UID, **args))
    retry = _run(billing_module.create_checkout_session(UID, **args))

    assert retry == first
    assert len(fake_stripe.checkout_calls) == 1
    assert fake_stripe.checkout_calls[0]["idempotency_key"]
    with pytest.raises(billing_module.BillingError, match="already open"):
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="plus", billing_period="annual", trial=False,
            success_url="https://app/success", cancel_url="https://app/cancel",
        ))


def test_subscription_checkout_retry_after_lost_response_reuses_stripe_idempotency_key(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    real_create = fake_stripe.checkout.Session.create
    attempts = []

    def flaky_create(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise TimeoutError("response lost")
        return real_create(**kwargs)

    monkeypatch.setattr(fake_stripe.checkout.Session, "create", staticmethod(flaky_create))
    args = dict(
        kind="subscription", target="lite", billing_period="annual", trial=True,
        success_url="https://app/success", cancel_url="https://app/cancel",
    )

    with pytest.raises(TimeoutError, match="response lost"):
        _run(billing_module.create_checkout_session(UID, **args))
    url = _run(billing_module.create_checkout_session(UID, **args))

    assert url == "https://checkout.stripe.com/test/1"
    assert attempts[0]["idempotency_key"] == attempts[1]["idempotency_key"]


def test_expired_stripe_subscription_remains_marked_as_previously_paid(monkeypatch):
    _patch_collections(monkeypatch, subscriptions_col=_FakeCol([{
        "user_id": UID, "tier": "standard", "status": "expired",
        "source": "stripe", "stripe_subscription_id": "sub_old",
    }]))

    sub = _run(subscription_module.get_subscription(UID))

    assert sub.status == "expired"
    assert sub.has_paid_subscription is True


def test_create_checkout_session_for_a_pack(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol())

    url = _run(billing_module.create_checkout_session(
        UID, kind="pack", target="medium",
        success_url="https://app/success", cancel_url="https://app/cancel",
    ))

    assert url.startswith("https://checkout.stripe.com/test/")
    call = fake_stripe.checkout_calls[0]
    assert call["mode"] == "payment"
    assert call["line_items"] == [{"price": "price_penny_medium", "quantity": 1}]
    assert call["metadata"] == {"uid": UID, "kind": "pack", "target": "medium"}


def test_create_checkout_session_mcp_pack_uses_verbatim_price_key(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol())

    _run(billing_module.create_checkout_session(
        UID, kind="pack", target="mcp_1000",
        success_url="https://app/success", cancel_url="https://app/cancel",
    ))
    assert fake_stripe.checkout_calls[0]["line_items"] == [{"price": "price_mcp_1000", "quantity": 1}]


def test_create_checkout_session_reuses_existing_customer(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(
        monkeypatch,
        billing_customers_col=_FakeCol([{"user_id": UID, "stripe_customer_id": "cus_existing"}]),
        subscriptions_col=_FakeCol(),
    )

    _run(billing_module.create_checkout_session(
        UID, kind="subscription", target="lite",
        success_url="https://app/success", cancel_url="https://app/cancel",
    ))
    assert fake_stripe.checkout_calls[0]["customer"] == "cus_existing"
    assert len(fake_stripe.customer_calls) == 0


# ── 3. BILLING_NOT_LIVE when unconfigured ─────────────────────────────────

def test_create_checkout_session_raises_when_not_live(monkeypatch):
    _patch_billing_enabled(monkeypatch, False)
    try:
        _run(billing_module.create_checkout_session(
            UID, kind="subscription", target="lite",
            success_url="https://app/s", cancel_url="https://app/c",
        ))
        assert False, "expected BillingNotLive"
    except billing_module.BillingNotLive:
        pass


def test_billing_router_checkout_returns_503_when_not_live(monkeypatch):
    _patch_billing_enabled(monkeypatch, False)
    try:
        _run(billing_router_module.create_checkout(
            {"kind": "subscription", "target": "lite"}, user={"email": UID},
        ))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 503
        assert exc.detail["code"] == "BILLING_NOT_LIVE"


def test_billing_router_portal_returns_503_when_not_live(monkeypatch):
    _patch_billing_enabled(monkeypatch, False)
    try:
        _run(billing_router_module.create_portal(None, user={"email": UID}))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 503


def test_billing_router_checkout_live_returns_url(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol())

    result = _run(billing_router_module.create_checkout(
        {"kind": "pack", "target": "small"}, user={"email": UID},
    ))
    assert result["url"].startswith("https://checkout.stripe.com/test/")


def test_billing_router_uses_fixed_onboarding_return_urls(monkeypatch):
    captured = {}

    async def _fake_checkout(uid, **kwargs):
        captured.update(kwargs)
        return "https://checkout.stripe.com/test/onboarding"

    _patch_billing_enabled(monkeypatch, True)
    monkeypatch.setattr(billing_module, "create_checkout_session", _fake_checkout)
    result = _run(billing_router_module.create_checkout(
        {
            "kind": "subscription", "target": "standard",
            "billing_period": "annual", "trial": True, "flow": "onboarding",
            "success_url": "https://attacker.invalid/success",
        },
        user={"email": UID},
    ))

    assert result["url"].endswith("/onboarding")
    assert captured["success_url"].endswith("/?billing=success")
    assert captured["cancel_url"].endswith("/?billing=cancelled")
    assert "attacker.invalid" not in captured["success_url"]
    assert captured["billing_period"] == "annual"
    assert captured["trial"] is True


def test_billing_router_checkout_rejects_disabled_period(monkeypatch):
    """B22: the router's own early guard (belt and braces ahead of
    app.services.billing.create_checkout_session's own check) rejects a
    period that SUBSCRIPTION_PERIODS_ENABLED doesn't currently list."""
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    monkeypatch.setattr(billing_router_module, "SUBSCRIPTION_PERIODS_ENABLED", ("monthly", "annual"))
    try:
        _run(billing_router_module.create_checkout(
            {"kind": "subscription", "target": "plus", "billing_period": "three_months"},
            user={"email": UID},
        ))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "not currently offered" in exc.detail


def test_billing_router_checkout_rejects_trial_on_non_trial_period(monkeypatch):
    """B28 (2026-09-13) made SUBSCRIPTION_TRIAL_PERIODS equal to
    SUBSCRIPTION_PERIODS_ENABLED by default, so the two lists no longer
    diverge on their own; the router's belt-and-braces trial guard would
    otherwise become dead code that nothing exercises. Monkeypatch the
    trial list narrower than the enabled list to prove the guard still
    fires when they do diverge (e.g. if Kevin widens periods without
    widening the trial in future)."""
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    monkeypatch.setattr(billing_router_module, "SUBSCRIPTION_TRIAL_PERIODS", ("annual",))
    try:
        _run(billing_router_module.create_checkout(
            {"kind": "subscription", "target": "plus", "billing_period": "monthly", "trial": True},
            user={"email": UID},
        ))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "not available with this billing period" in exc.detail


def test_billing_router_portal_404_without_customer(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol())

    try:
        _run(billing_router_module.create_portal(None, user={"email": UID}))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 404


# ── 4. Webhook signature verification ─────────────────────────────────────

def test_verify_and_parse_event_bad_signature_raises(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_test")

    try:
        billing_module.verify_and_parse_event(b'{"id": "evt_1"}', "wrong-sig")
        assert False, "expected SignatureVerificationFailed"
    except billing_module.SignatureVerificationFailed:
        pass


def test_verify_and_parse_event_missing_secret_raises(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "")

    try:
        billing_module.verify_and_parse_event(b'{"id": "evt_1"}', "valid-sig")
        assert False, "expected SignatureVerificationFailed"
    except billing_module.SignatureVerificationFailed:
        pass


def test_verify_and_parse_event_returns_plain_dicts_not_stripe_objects(monkeypatch):
    """B33 regression test. stripe.Webhook.construct_event returns a
    stripe.Event (a StripeObject), which deliberately does not support
    .get(...) the way a dict does — that mismatch is exactly what made
    the whole webhook pipeline crash against a real Stripe delivery
    (handle_event's event.get("id")) while every test here passed,
    because the old fake returned json.loads(payload), a genuine dict.
    With _FakeStripeObject now modelling that refusal, this test only
    stays green if verify_and_parse_event actually converts at the
    boundary (event.to_dict()) — both the top level AND the nested
    data.object, which a shallow conversion would miss."""
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_test")

    payload = json.dumps({
        "id": "evt_shape_1",
        "type": "checkout.session.completed",
        "data": {"object": {"id": "cs_1", "metadata": {"uid": UID}}},
    }).encode()

    event = billing_module.verify_and_parse_event(payload, "valid-sig")

    assert type(event) is dict
    assert type(event["data"]) is dict
    assert type(event["data"]["object"]) is dict
    assert type(event["data"]["object"]["metadata"]) is dict
    # The actual regression: .get() must work, not raise AttributeError.
    assert event.get("id") == "evt_shape_1"
    assert event["data"]["object"].get("id") == "cs_1"


def test_stripe_webhook_route_400_on_bad_signature(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_test")

    req = _FakeRequest(b'{"id": "evt_1", "type": "checkout.session.completed"}', {"stripe-signature": "wrong"})
    try:
        _run(billing_router_module.stripe_webhook(req))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 400


def test_stripe_webhook_route_200_on_good_signature(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    fake_events = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=fake_events)

    payload = json.dumps({"id": "evt_unrecognised", "type": "some.other.event", "data": {"object": {}}}).encode()
    req = _FakeRequest(payload, {"stripe-signature": "valid-sig"})
    result = _run(billing_router_module.stripe_webhook(req))
    assert result["ok"] is True
    assert result["result"]["handled"] is False


# ── 4b. A58 pentest: real Stripe SDK signature cryptography ────────────────
#
# Every test above (and everywhere else in this file) monkeypatches
# `billing_module.stripe` to `_make_fake_stripe()`, whose `construct_event`
# fake only ever does a hardcoded string compare against `valid_sig`
# (never real HMAC-SHA256, never a timestamp, never touches the raw body
# at all). That is the right choice for testing this module's OWN logic in
# isolation, but it means no test anywhere in this codebase had ever
# exercised the actual, installed `stripe` package's
# `Webhook.construct_event`/`WebhookSignature.verify_header` — the exact
# function `verify_and_parse_event`'s own docstring names as the thing
# doing the real verification work. Found and closed during the A58
# pentest run (WP10, Stripe fail-closed boundary): these tests deliberately
# do NOT monkeypatch `billing_module.stripe`, so `_stripe()`'s lazy
# `import stripe` picks up the real, already-installed SDK, and use
# `stripe._webhook.WebhookSignature.generate_signature_header` — the SDK's
# own documented "useful for signing payloads in unit tests" helper — to
# build genuinely-signed and genuinely-forged payloads with real
# HMAC-SHA256, entirely locally (no network call, Stripe's infrastructure
# is never contacted). `billing_module.stripe` is restored to `None`
# (its default, lazy-import-pending state) after each test in a
# try/finally, since the real import is a direct module-global mutation
# in `_stripe()`, not something `monkeypatch` tracks or reverts on its
# own.

def _sign_real(payload_str: str, secret: str, timestamp=None) -> str:
    import stripe._webhook as real_webhook
    return real_webhook.WebhookSignature.generate_signature_header(payload_str, secret, timestamp=timestamp)


def test_real_stripe_sdk_valid_signature_is_accepted(monkeypatch):
    assert billing_module.stripe is None  # sanity: no earlier test left a fake/real module cached
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_a58_pentest_local_only")
    payload = json.dumps({"id": "evt_a58_real_1", "type": "some.unhandled.event", "data": {"object": {}}})
    sig_header = _sign_real(payload, "whsec_a58_pentest_local_only")
    try:
        event = billing_module.verify_and_parse_event(payload.encode(), sig_header)
        assert event["id"] == "evt_a58_real_1"
        assert event["type"] == "some.unhandled.event"
    finally:
        billing_module.stripe = None


def test_real_stripe_sdk_forged_signature_wrong_secret_rejected(monkeypatch):
    """An attacker who does not know STRIPE_WEBHOOK_SECRET but can still
    compute *a* valid-shaped `t=...,v1=...` header (the scheme is public)
    is rejected: the HMAC only matches when the secret matches."""
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_a58_pentest_local_only")
    payload = json.dumps({"id": "evt_a58_forged", "type": "customer.subscription.updated", "data": {"object": {}}})
    forged_sig_header = _sign_real(payload, "whsec_attacker_guessed_wrong")
    try:
        billing_module.verify_and_parse_event(payload.encode(), forged_sig_header)
        assert False, "expected SignatureVerificationFailed"
    except billing_module.SignatureVerificationFailed:
        pass
    finally:
        billing_module.stripe = None


def test_real_stripe_sdk_tampered_body_after_signing_rejected(monkeypatch):
    """Signature covers the raw body: a genuinely-signed payload whose
    bytes are altered after signing (e.g. an on-the-wire tamper, or an
    attacker replaying an old signature header against a new body) must
    still be rejected, never parsed."""
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_a58_pentest_local_only")
    original_payload = json.dumps({"id": "evt_a58_orig1", "type": "customer.subscription.updated", "data": {"object": {}}})
    sig_header = _sign_real(original_payload, "whsec_a58_pentest_local_only")
    tampered_payload = original_payload.replace("evt_a58_orig1", "evt_a58_orig2")
    assert len(tampered_payload) == len(original_payload)  # same length, so this isn't just "body got shorter"
    try:
        billing_module.verify_and_parse_event(tampered_payload.encode(), sig_header)
        assert False, "expected SignatureVerificationFailed"
    except billing_module.SignatureVerificationFailed:
        pass
    finally:
        billing_module.stripe = None


def test_real_stripe_sdk_missing_signature_header_rejected(monkeypatch):
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_a58_pentest_local_only")
    payload = json.dumps({"id": "evt_a58_nosig", "type": "customer.subscription.updated", "data": {"object": {}}})
    try:
        billing_module.verify_and_parse_event(payload.encode(), None)
        assert False, "expected SignatureVerificationFailed"
    except billing_module.SignatureVerificationFailed:
        pass
    finally:
        billing_module.stripe = None


def test_real_stripe_sdk_malformed_json_with_otherwise_valid_signature_rejected(monkeypatch):
    """The signature is computed over raw bytes, so a genuinely-signed but
    non-JSON body passes signature verification and only fails at
    `json.loads` inside `stripe.Webhook.construct_event` itself.
    `verify_and_parse_event`'s own broad `except Exception` must still
    turn that into `SignatureVerificationFailed` (-> HTTP 400), not let a
    `JSONDecodeError` escape as an unhandled 500 Stripe would read as
    "the endpoint is broken" and retry forever on."""
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_a58_pentest_local_only")
    not_json_payload = "this is not valid JSON{{{"
    sig_header = _sign_real(not_json_payload, "whsec_a58_pentest_local_only")
    try:
        billing_module.verify_and_parse_event(not_json_payload.encode(), sig_header)
        assert False, "expected SignatureVerificationFailed"
    except billing_module.SignatureVerificationFailed:
        pass
    finally:
        billing_module.stripe = None


def test_real_stripe_sdk_unhandled_event_type_acknowledged_without_entitlement(monkeypatch):
    """A genuinely-signed event of a type this app never dispatches on
    (e.g. a future Stripe event type) must still verify successfully and
    be acknowledged (ok: True) with `handled: False`, never an error —
    otherwise Stripe would retry it forever. No collection is touched
    beyond the idempotency ledger."""
    monkeypatch.setattr(billing_module, "STRIPE_WEBHOOK_SECRET", "whsec_a58_pentest_local_only")
    fake_events = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=fake_events)
    payload = json.dumps({
        "id": "evt_a58_unhandled", "type": "radar.early_fraud_warning.created", "data": {"object": {}},
    })
    sig_header = _sign_real(payload, "whsec_a58_pentest_local_only")
    try:
        event = billing_module.verify_and_parse_event(payload.encode(), sig_header)
        result = _run(billing_module.handle_event(event))
        assert result["ok"] is True
        assert result["result"]["handled"] is False
    finally:
        billing_module.stripe = None


def test_subscription_upsert_ignores_spoofed_metadata_tier_uses_stripe_price_only(monkeypatch):
    """STR-04: a webhook payload's own `metadata` is caller-influenced
    (it started life as whatever `create_checkout_session` sent Stripe,
    which in turn only ever reflects what the client asked for in
    POST /billing/checkout's request body). If an attacker could get a
    `metadata.tier`-shaped field read as authoritative, forging a
    checkout with `target=lite` (say) but a doctored `metadata` claiming
    a higher tier would upgrade them for free. `_handle_subscription_upsert`
    must resolve the tier ONLY from the real Stripe Subscription's own
    `items[0].price.id` (a field the caller cannot set — Stripe assigns
    it from whatever price the Checkout Session actually purchased),
    never from `metadata`. This test forges `metadata` claiming tier=plus
    on a subscription whose actual Stripe price is the "lite" price, and
    asserts the granted tier is "lite", not "max"."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    event = {
        "id": "evt_a58_spoofed_tier", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_a58_spoof", "customer": "cus_a58", "status": "active",
            "current_period_end": None,
            # Caller-influenced metadata claims "max" — never trusted for
            # the tier itself, only used to resolve `uid` (a separate,
            # already-validated concern; see _resolve_uid's own docstring).
            "metadata": {"uid": UID, "tier": "max", "target": "plus"},
            "items": {"data": [{"price": {"id": "price_lite"}}]},  # the REAL purchased price
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is True
    assert result["result"]["tier"] == "lite", (
        f"expected the server-trusted Stripe price (lite) to win over spoofed "
        f"metadata (max), got {result['result']['tier']!r}"
    )
    assert fake_subs.docs[0]["tier"] == "lite"


def test_subscription_upsert_rejects_unmapped_spoofed_price_id(monkeypatch):
    """A subscription event referencing a price id this deployment never
    configured (e.g. a forged/cross-account price id, or a typo'd
    STRIPE_PRICE_IDS entry) must never fall back to granting any tier —
    it is a no-op, not a guess."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    event = {
        "id": "evt_a58_unmapped_price", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_a58_unmapped", "customer": "cus_a58b", "status": "active",
            "current_period_end": None,
            "metadata": {"uid": UID},
            "items": {"data": [{"price": {"id": "price_never_configured_xyz"}}]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is False
    assert fake_subs.docs == []


# ── 5. Idempotent event handling ──────────────────────────────────────────

def test_handle_event_is_idempotent_on_event_id(monkeypatch):
    fake_events = _FakeCol()
    fake_topups = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=fake_events, penny_topups_col=fake_topups)

    event = {
        "id": "evt_dup", "type": "checkout.session.completed",
        "data": {"object": {"metadata": {"uid": UID, "kind": "pack", "target": "small"}}},
    }

    first = _run(billing_module.handle_event(event))
    assert first["idempotent"] is False
    assert len(fake_topups.docs) == 1

    second = _run(billing_module.handle_event(event))
    assert second["idempotent"] is True
    # No second pack granted on replay.
    assert len(fake_topups.docs) == 1


# ── 6. Event-type effects ─────────────────────────────────────────────────

def test_checkout_completed_pack_grants_penny_pack(monkeypatch):
    fake_topups = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), penny_topups_col=fake_topups)

    event = {
        "id": "evt_pack_1", "type": "checkout.session.completed",
        "data": {"object": {"metadata": {"uid": UID, "kind": "pack", "target": "large"}}},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is True
    assert result["result"]["pack_kind"] == "penny"

    doc = fake_topups.docs[0]
    assert doc["user_id"] == UID
    assert doc["pack_id"] == "large"
    assert doc["messages"] == 200
    assert doc["source"] == "purchase"


def test_checkout_completed_pack_grants_mcp_pack(monkeypatch):
    fake_packs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), mcp_call_packs_col=fake_packs)

    event = {
        "id": "evt_pack_2", "type": "checkout.session.completed",
        "data": {"object": {"metadata": {"uid": UID, "kind": "pack", "target": "mcp_1000"}}},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is True
    assert result["result"]["pack_kind"] == "mcp"

    doc = fake_packs.docs[0]
    assert doc["pack_id"] == "mcp_1000"
    assert doc["calls"] == 1000
    assert doc["source"] == "purchase"


def test_checkout_completed_subscription_kind_is_a_noop(monkeypatch):
    _patch_collections(monkeypatch, billing_events_col=_FakeCol())

    event = {
        "id": "evt_sub_checkout", "type": "checkout.session.completed",
        "data": {"object": {"metadata": {"uid": UID, "kind": "subscription", "target": "plus"}}},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is False


def test_subscription_created_upserts_tier_and_active_status(monkeypatch):
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    period_end_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    event = {
        "id": "evt_sub_created", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_123", "customer": "cus_1", "status": "active",
            "current_period_end": period_end_ts,
            "metadata": {"uid": UID},
            "items": {"data": [{"price": {"id": "price_standard"}}]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["tier"] == "standard"
    assert result["result"]["status"] == "active"

    doc = fake_subs.docs[0]
    assert doc["user_id"] == UID
    assert doc["tier"] == "standard"
    assert doc["status"] == "active"
    assert doc["stripe_subscription_id"] == "sub_123"
    assert doc["source"] == "stripe"
    assert doc["billing_period"] == "monthly"


def test_subscription_trialing_tracks_annual_period_and_trial_end(monkeypatch):
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    trial_end_ts = int((datetime.now(timezone.utc) + timedelta(days=14)).timestamp())
    period_end_ts = int((datetime.now(timezone.utc) + timedelta(days=379)).timestamp())
    event = {
        "id": "evt_sub_trial", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_trial", "customer": "cus_1", "status": "trialing",
            "trial_end": trial_end_ts, "current_period_end": period_end_ts,
            "cancel_at_period_end": False, "metadata": {"uid": UID},
            "items": {"data": [{"price": {"id": "price_standard_annual"}}]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["status"] == "trialing"
    assert result["result"]["billing_period"] == "annual"
    assert fake_subs.docs[0]["trial_ends_at"] is not None
    assert fake_subs.docs[0]["trial_used_at"] is not None
    assert fake_subs.docs[0]["cancel_at_period_end"] is False


def test_subscription_updated_maps_past_due_status(monkeypatch):
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    event = {
        "id": "evt_sub_updated", "type": "customer.subscription.updated",
        "data": {"object": {
            "id": "sub_123", "customer": "cus_1", "status": "past_due",
            "current_period_end": None,
            "metadata": {"uid": UID},
            "items": {"data": [{"price": {"id": "price_max"}}]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["status"] == "past_due"
    assert fake_subs.docs[0]["status"] == "past_due"


def test_b53_webhook_resolves_legacy_max_and_connect_price_ids_to_plus(monkeypatch):
    for price_id, period in (
        ("price_max", "monthly"), ("price_max_annual", "annual"), ("price_max_six_months", "six_months"),
        ("price_connect", "monthly"), ("price_connect_annual", "annual"),
    ):
        fake_subs = _FakeCol()
        _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
        monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)
        event = {
            "id": f"evt_b53_{price_id}", "type": "customer.subscription.updated",
            "data": {"object": {
                "id": "sub_legacy", "customer": "cus_1", "status": "active",
                "current_period_end": None, "metadata": {"uid": UID},
                "items": {"data": [{"price": {"id": price_id}}]},
            }},
        }
        result = _run(billing_module.handle_event(event))
        assert result["result"].get("tier") == "plus", (price_id, result)
        assert result["result"]["billing_period"] == period, price_id
        assert fake_subs.docs[0]["tier"] == "plus"


def test_b53_checkout_refuses_max_and_connect_even_with_legacy_price_ids(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())
    for target in ("max", "connect"):
        with pytest.raises(billing_module.BillingError):
            _run(billing_module.create_checkout_session(
                UID, kind="subscription", target=target, billing_period="monthly", trial=False,
                success_url="https://app/success", cancel_url="https://app/cancel",
            ))
    assert fake_stripe.checkout_calls == []


def test_subscription_deleted_marks_expired(monkeypatch):
    fake_subs = _FakeCol([{"user_id": UID, "tier": "standard", "status": "active"}])
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)

    event = {
        "id": "evt_sub_deleted", "type": "customer.subscription.deleted",
        "data": {"object": {"id": "sub_123", "customer": "cus_1", "metadata": {"uid": UID}}},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is True
    assert fake_subs.docs[0]["status"] == "expired"


def test_invoice_payment_failed_marks_past_due(monkeypatch):
    fake_subs = _FakeCol([{"user_id": UID, "tier": "standard", "status": "active", "stripe_subscription_id": "sub_1"}])
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)

    event = {
        "id": "evt_invoice_failed", "type": "invoice.payment_failed",
        "data": {"object": {"customer": "cus_1", "metadata": {"uid": UID}, "subscription": "sub_1"}},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is True
    assert fake_subs.docs[0]["status"] == "past_due"


def test_subscription_upsert_resolves_uid_via_customer_lookup_when_metadata_missing(monkeypatch):
    fake_subs = _FakeCol()
    fake_customers = _FakeCol([{"user_id": UID, "stripe_customer_id": "cus_lookup"}])
    _patch_collections(
        monkeypatch, billing_events_col=_FakeCol(),
        subscriptions_col=fake_subs, billing_customers_col=fake_customers,
    )
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    event = {
        "id": "evt_sub_no_meta", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_999", "customer": "cus_lookup", "status": "active",
            "current_period_end": None, "metadata": {},
            "items": {"data": [{"price": {"id": "price_lite"}}]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["handled"] is True
    assert result["result"]["uid"] == UID


# ── 6b. B36: fail-closed status mapping + item-level current_period_end ───
#
# Real Stripe event payloads (Kevin's Stripe test account, API version
# 2026-08-26.dahlia, 2026-09-13) carry `current_period_end` on
# `items.data[0]`, not on the subscription object itself — the shape the
# rest of this file's older fixtures use. Every payload built below puts
# it on the item to match what Stripe actually sends now.

def test_subscription_incomplete_status_does_not_grant_entitlement(monkeypatch):
    """B36: "incomplete" is what a subscription's status is when its first
    payment hasn't succeeded — exactly what a customer sees after
    abandoning or failing 3D Secure. It must never be recorded (or read
    back) as an entitled status."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)
    # DEFAULT_TIER is "plus" outside tests (pre-billing-launch generosity —
    # see app/core/config.py), which would coincide with a paid tier and
    # make a bare "!=" assertion meaningless. Pin it to something the
    # purchased tier ("standard") can never equal, so the assertion below
    # actually proves the fallback, not a coincidence of the ambient
    # default.
    monkeypatch.setattr(config_module, "DEFAULT_TIER", "lite")

    period_end_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    event = {
        "id": "evt_sub_incomplete", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_incomplete", "customer": "cus_1", "status": "incomplete",
            "metadata": {"uid": UID},
            "items": {"data": [{
                "price": {"id": "price_standard"},
                "current_period_end": period_end_ts,
            }]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["status"] == "expired"
    assert fake_subs.docs[0]["status"] == "expired"

    sub = _run(subscription_module.get_subscription(UID))
    assert sub.status == "expired"
    # B45: a Stripe-backed subscription that never took payment lands on
    # Statements whatever DEFAULT_TIER says.
    assert sub.tier == subscription_module.Tier.STATEMENTS
    assert sub.tier != subscription_module.Tier.STANDARD


def test_subscription_unknown_status_does_not_grant_entitlement(monkeypatch):
    """B36: the fallback for a status this map hasn't been taught yet must
    fail closed to "expired", not default to "active" — a status Stripe
    invents tomorrow must not silently entitle anyone today."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)
    # See the "lite" pin in the "incomplete" test above — DEFAULT_TIER is
    # "max" outside tests, which would otherwise coincide with the "max"
    # tier purchased here.
    monkeypatch.setattr(config_module, "DEFAULT_TIER", "lite")

    period_end_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    event = {
        "id": "evt_sub_future_status", "type": "customer.subscription.updated",
        "data": {"object": {
            "id": "sub_future", "customer": "cus_1", "status": "some_future_stripe_status",
            "metadata": {"uid": UID},
            "items": {"data": [{
                "price": {"id": "price_plus"},
                "current_period_end": period_end_ts,
            }]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["status"] == "expired"
    assert fake_subs.docs[0]["status"] == "expired"

    sub = _run(subscription_module.get_subscription(UID))
    assert sub.status == "expired"
    assert sub.tier == subscription_module.Tier.STATEMENTS
    assert sub.tier != subscription_module.Tier.PLUS


def test_subscription_expires_at_populated_from_subscription_item(monkeypatch):
    """B36: current_period_end lives on items.data[0] in the API version
    this account is on — expires_at must come from there."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    period_end_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    event = {
        "id": "evt_sub_item_period_end", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_item_shape", "customer": "cus_1", "status": "active",
            "metadata": {"uid": UID},
            # No subscription-level current_period_end at all — the
            # current (dahlia) shape only ever has it on the item.
            "items": {"data": [{
                "price": {"id": "price_standard"},
                "current_period_end": period_end_ts,
            }]},
        }},
    }
    _run(billing_module.handle_event(event))

    expires_at = fake_subs.docs[0]["expires_at"]
    assert expires_at is not None
    assert abs((expires_at - datetime.fromtimestamp(period_end_ts, tz=timezone.utc)).total_seconds()) < 1


def test_subscription_expires_at_falls_back_to_subscription_level_field(monkeypatch):
    """B36: an older API version's payload (or a webhook endpoint still
    pinned to one) carries current_period_end on the subscription itself,
    with no items[].current_period_end at all — that shape must still
    populate expires_at."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)

    period_end_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    event = {
        "id": "evt_sub_old_shape", "type": "customer.subscription.created",
        "data": {"object": {
            "id": "sub_old_shape", "customer": "cus_1", "status": "active",
            "current_period_end": period_end_ts,
            "metadata": {"uid": UID},
            "items": {"data": [{"price": {"id": "price_standard"}}]},
        }},
    }
    _run(billing_module.handle_event(event))

    expires_at = fake_subs.docs[0]["expires_at"]
    assert expires_at is not None
    assert abs((expires_at - datetime.fromtimestamp(period_end_ts, tz=timezone.utc)).total_seconds()) < 1


def test_past_due_subscriber_keeps_tier_until_expires_at_then_loses_it(monkeypatch):
    """B36: this is the dunning-grace behaviour the module docstring has
    always claimed ("a past_due subscription keeps its tier and limits
    until expires_at") but which bug 2 made impossible, since expires_at
    was never written. First asserts expires_at was actually populated
    from the item's current_period_end (this fails against pre-fix code,
    where it is written as None); then that a past_due subscriber keeps
    the paid tier while that stored expires_at is still in the future,
    and loses it once expires_at has passed."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)
    monkeypatch.setattr(config_module, "DEFAULT_TIER", "lite")

    future_ts = int((datetime.now(timezone.utc) + timedelta(days=3)).timestamp())
    event = {
        "id": "evt_sub_past_due_grace", "type": "customer.subscription.updated",
        "data": {"object": {
            "id": "sub_grace", "customer": "cus_1", "status": "past_due",
            "metadata": {"uid": UID},
            "items": {"data": [{
                "price": {"id": "price_standard"},
                "current_period_end": future_ts,
            }]},
        }},
    }
    _run(billing_module.handle_event(event))

    stored_expires_at = fake_subs.docs[0]["expires_at"]
    assert stored_expires_at is not None
    assert abs((stored_expires_at - datetime.fromtimestamp(future_ts, tz=timezone.utc)).total_seconds()) < 1

    still_in_grace = _run(subscription_module.get_subscription(UID))
    assert still_in_grace.status == "past_due"
    assert still_in_grace.tier == subscription_module.Tier.STANDARD

    # The grace period has now passed. Mutate the stored expires_at
    # directly to simulate time moving on past it (no new webhook needed:
    # this is exactly the local, time-based fallback bug 2 removed). The
    # value being overwritten here was already verified above to be the
    # one the code itself computed from the item.
    fake_subs.docs[0]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    fake_subs.docs[0]["grace_until"] = datetime.now(timezone.utc) - timedelta(seconds=1)

    after_grace = _run(subscription_module.get_subscription(UID))
    assert after_grace.status == "expired"
    assert after_grace.tier == subscription_module.Tier.STATEMENTS
    assert after_grace.tier != subscription_module.Tier.STANDARD


# ── 7. GET /subscription billing_live ─────────────────────────────────────

def test_get_subscription_billing_live_reflects_flag(monkeypatch):
    async def _fake_get_subscription(email):
        return subscription_module.Subscription(subscription_module.Tier.PLUS)

    monkeypatch.setattr(subscription_router_module, "get_subscription", _fake_get_subscription)
    monkeypatch.setattr(subscription_router_module, "subscriptions_col", _FakeCol())

    _patch_billing_enabled(monkeypatch, False)
    result = _run(subscription_router_module.get_subscription_info(user={"email": UID}))
    assert result["billing_live"] is False

    _patch_billing_enabled(monkeypatch, True)
    result = _run(subscription_router_module.get_subscription_info(user={"email": UID}))
    assert result["billing_live"] is True


def test_select_free_tier_is_refused_while_billing_is_off(monkeypatch):
    # D12: a stale client (or onboarding) must not write a Statements
    # document over the DEFAULT_TIER fallback while billing is not live.
    fake_subs = _FakeCol()
    monkeypatch.setattr(subscription_router_module, "subscriptions_col", fake_subs)
    _patch_billing_enabled(monkeypatch, False)

    with pytest.raises(HTTPException) as exc:
        _run(subscription_router_module.select_free_tier(user={"email": UID}))
    assert exc.value.status_code == 409
    assert fake_subs.docs == []


def test_default_tier_stays_plus_after_onboarding_with_billing_off(monkeypatch):
    # D12: onboarding writes the profile only; with no subscription document
    # the effective tier is the DEFAULT_TIER fallback (plus), which includes
    # open banking.
    fake_subs = _FakeCol()
    monkeypatch.setattr(db_collections_module, "subscriptions_col", fake_subs)
    monkeypatch.setattr(subscription_router_module, "subscriptions_col", fake_subs)
    _patch_billing_enabled(monkeypatch, False)
    monkeypatch.setattr(subscription_module, "_default_tier", lambda: subscription_module.TIER_BY_NAME["plus"])

    sub = _run(subscription_module.get_subscription(UID))
    assert sub.tier_name == "plus"
    with pytest.raises(HTTPException):
        _run(subscription_router_module.select_free_tier(user={"email": UID}))
    sub = _run(subscription_module.get_subscription(UID))
    assert sub.tier_name == "plus"
    assert fake_subs.docs == []


def test_select_free_tier_is_available_with_billing_live(monkeypatch):
    fake_subs = _FakeCol()
    monkeypatch.setattr(subscription_router_module, "subscriptions_col", fake_subs)
    _patch_billing_enabled(monkeypatch, True)

    result = _run(subscription_router_module.select_free_tier(user={"email": UID}))
    assert result == {"ok": True, "tier": "statements"}
    assert fake_subs.docs[0]["tier"] == "statements"
    assert fake_subs.docs[0]["managed_by"] == "self"


def test_select_free_tier_does_not_hide_an_active_stripe_renewal(monkeypatch):
    _patch_billing_enabled(monkeypatch, True)
    fake_subs = _FakeCol([{
        "user_id": UID, "tier": "standard", "status": "active",
        "source": "stripe", "stripe_subscription_id": "sub_123",
    }])
    monkeypatch.setattr(subscription_router_module, "subscriptions_col", fake_subs)

    with pytest.raises(HTTPException) as exc:
        _run(subscription_router_module.select_free_tier(user={"email": UID}))
    assert exc.value.status_code == 409
    assert fake_subs.docs[0]["tier"] == "standard"


# ── 8. B22 price table, billing_period_detail, and info payload ───────────

_AGREED_PRICES_GBP = {
    "lite":     {"monthly": 5.99,  "three_months": 16.99, "six_months": 31.99, "annual": 59.99},
    "standard": {"monthly": 9.99,  "three_months": 28.99, "six_months": 53.99, "annual": 99.99},
    "plus":     {"monthly": 12.99, "three_months": 36.99, "six_months": 69.99, "annual": 129.99},
}


def test_tier_billing_prices_match_agreed_table():
    for tier, periods in _AGREED_PRICES_GBP.items():
        for period, price in periods.items():
            assert subscription_module.TIER_BILLING_PRICES_GBP[tier][period] == price
    assert subscription_module.TIER_BILLING_PRICES_GBP["statements"] == {
        "monthly": 0.0, "three_months": 0.0, "six_months": 0.0, "annual": 0.0,
    }


def test_billing_period_detail_saving_never_negative_and_consistent():
    for tier in subscription_module.TIER_BY_NAME:
        for period, period_detail in subscription_module.SUBSCRIPTION_BILLING_PERIODS.items():
            detail = subscription_module.billing_period_detail(tier, period)
            assert detail["months"] == period_detail["months"]
            assert detail["label"] == period_detail["label"]
            assert detail["saving_gbp"] >= 0
            monthly_total = round(subscription_module.TIER_PRICES_GBP[tier] * detail["months"], 2)
            assert detail["saving_gbp"] == round(max(0.0, monthly_total - detail["total"]), 2)
            assert detail["per_month_gbp"] == round(detail["total"] / detail["months"], 2)


def test_billing_period_detail_annual_saving_for_plus():
    detail = subscription_module.billing_period_detail("plus", "annual")
    assert detail["total"] == 129.99
    assert detail["saving_gbp"] == round(12.99 * 12 - 129.99, 2)
    assert detail["per_month_gbp"] == round(129.99 / 12, 2)


def test_get_subscription_info_exposes_billing_periods_and_trial_periods(monkeypatch):
    async def _fake_get_subscription(email):
        return subscription_module.Subscription(subscription_module.Tier.PLUS)

    monkeypatch.setattr(subscription_router_module, "get_subscription", _fake_get_subscription)
    monkeypatch.setattr(subscription_router_module, "subscriptions_col", _FakeCol())
    _patch_billing_enabled(monkeypatch, False)

    result = _run(subscription_router_module.get_subscription_info(user={"email": UID}))

    assert result["trial_periods"] == list(subscription_module.SUBSCRIPTION_TRIAL_PERIODS)
    period_ids = [p["id"] for p in result["billing_periods"]["plus"]]
    assert period_ids == list(subscription_module.SUBSCRIPTION_PERIODS_ENABLED)
    annual_entry = next(p for p in result["billing_periods"]["plus"] if p["id"] == "annual")
    assert annual_entry["total"] == 129.99
    assert annual_entry["saving_gbp"] > 0
    assert annual_entry["months"] == 12
    assert result["billing_prices_gbp"]["plus"]["annual"] == 129.99


# ── 9. B31: server-side backstop on the native purchase gate ──────────────
#
# The client-side gate (B26, frontend/lib/nativeAuth.ts's
# canPurchaseInApp) hides every purchase button on a Capacitor build; this
# section exercises the server-side backstop behind it
# (app.routers.billing._reject_native_platform), which reads the
# `X-Client-Platform` header the client sends only when it detects a
# native context. A real starlette.datastructures.Headers is used (not a
# plain dict) so the case-insensitive lookup _reject_native_platform
# relies on is exercised for real, not assumed.

def _fake_request(headers: dict | None = None):
    return _obj(headers=Headers(headers or {}))


@pytest.mark.parametrize("platform", ["ios", "android", "native", "IOS", " Android "])
def test_checkout_refuses_native_signalled_request(monkeypatch, platform, caplog):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    req = _fake_request({"X-Client-Platform": platform})
    with caplog.at_level(logging.WARNING):
        try:
            _run(billing_router_module.create_checkout(
                {"kind": "subscription", "target": "lite"}, request=req, user={"email": UID},
            ))
            assert False, "expected HTTPException"
        except HTTPException as exc:
            assert exc.status_code == 403
            assert exc.detail["code"] == "BILLING_NATIVE_BLOCKED"
            assert exc.detail["message"] == "Paid plans are not available in this app."
    # Never reached Stripe.
    assert fake_stripe.checkout_calls == []
    assert any("refused" in r.message and "checkout" in r.message for r in caplog.records)


@pytest.mark.parametrize("platform", ["ios", "android", "native"])
def test_portal_refuses_native_signalled_request(monkeypatch, platform):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(
        monkeypatch,
        billing_customers_col=_FakeCol([{"user_id": UID, "stripe_customer_id": "cus_1"}]),
    )

    req = _fake_request({"X-Client-Platform": platform})
    try:
        _run(billing_router_module.create_portal(None, request=req, user={"email": UID}))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 403
        assert exc.detail["code"] == "BILLING_NATIVE_BLOCKED"
        assert exc.detail["message"] == "Paid plans are not available in this app."
    assert fake_stripe.portal_calls == []


@pytest.mark.parametrize("platform", [None, "web", "", "windows", "desktop"])
def test_checkout_web_or_unrecognised_platform_is_unaffected(monkeypatch, platform):
    """A request that either declares itself web, or sends a value this
    server doesn't recognise as native, must proceed exactly as it did
    before B31 — this is not an allowlist of "web", it is a refusal that
    only fires on values that positively assert a native platform."""
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    headers = {} if platform is None else {"X-Client-Platform": platform}
    req = _fake_request(headers)
    result = _run(billing_router_module.create_checkout(
        {"kind": "pack", "target": "small"}, request=req, user={"email": UID},
    ))
    assert result["url"].startswith("https://checkout.stripe.com/test/")


def test_portal_web_request_is_unaffected(monkeypatch):
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(
        monkeypatch,
        billing_customers_col=_FakeCol([{"user_id": UID, "stripe_customer_id": "cus_1"}]),
    )

    req = _fake_request({"X-Client-Platform": "web"})
    result = _run(billing_router_module.create_portal(None, request=req, user={"email": UID}))
    assert result["url"] == "https://billing.stripe.com/test/portal"


def test_checkout_with_no_request_object_behaves_like_absent_header(monkeypatch):
    """B31's absent-signal decision: no X-Client-Platform header (or, as
    here, no Request at all — the shape every pre-B31 test in this file
    already calls this route with) is treated as web, not refused. A
    forgeable header cannot prove a request came from a browser, so
    refusing on its absence would only ever catch real web callers and
    every pre-B31 cached web bundle, none of which have ever sent it —
    it would not catch a spoofed native request, which would simply omit
    the header too."""
    fake_stripe = _make_fake_stripe()
    monkeypatch.setattr(billing_module, "stripe", fake_stripe)
    monkeypatch.setattr(billing_module, "STRIPE_SECRET_KEY", "sk_test_x")
    _patch_billing_enabled(monkeypatch, True, price_ids=_FULL_PRICE_IDS)
    _patch_collections(monkeypatch, billing_customers_col=_FakeCol(), subscriptions_col=_FakeCol())

    result = _run(billing_router_module.create_checkout(
        {"kind": "pack", "target": "small"}, user={"email": UID},
    ))
    assert result["url"].startswith("https://checkout.stripe.com/test/")


def test_native_block_takes_priority_over_billing_not_live(monkeypatch):
    """The platform check runs before _require_billing_live, so a native
    client gets the same BILLING_NATIVE_BLOCKED refusal whether or not
    Stripe is currently configured — the message must not depend on, or
    leak, the billing_live flag."""
    _patch_billing_enabled(monkeypatch, False)
    req = _fake_request({"X-Client-Platform": "ios"})
    try:
        _run(billing_router_module.create_checkout(
            {"kind": "subscription", "target": "lite"}, request=req, user={"email": UID},
        ))
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 403
        assert exc.detail["code"] == "BILLING_NATIVE_BLOCKED"


def test_b62_legacy_six_month_stripe_subscription_still_grants_then_expires(monkeypatch):
    """B62: six_months is not sold, but a webhook for an existing six-month
    price still resolves to its tier and period, and its deletion still ends it."""
    fake_subs = _FakeCol()
    _patch_collections(monkeypatch, billing_events_col=_FakeCol(), subscriptions_col=fake_subs)
    monkeypatch.setattr(billing_module, "STRIPE_PRICE_IDS", _FULL_PRICE_IDS)
    event = {
        "id": "evt_b62_active", "type": "customer.subscription.updated",
        "data": {"object": {
            "id": "sub_b62", "customer": "cus_1", "status": "active", "current_period_end": None,
            "metadata": {"uid": UID},
            "items": {"data": [{"price": {"id": "price_lite_six_months"}}]},
        }},
    }
    result = _run(billing_module.handle_event(event))
    assert result["result"]["tier"] == "lite" and result["result"]["billing_period"] == "six_months"
    assert fake_subs.docs[0]["tier"] == "lite" and fake_subs.docs[0]["status"] == "active"
    _run(billing_module.handle_event({
        "id": "evt_b62_deleted", "type": "customer.subscription.deleted",
        "data": {"object": {"id": "sub_b62", "customer": "cus_1", "metadata": {"uid": UID}}},
    }))
    assert fake_subs.docs[0]["status"] == "expired"


def test_b62_subscription_endpoint_offers_monthly_and_annual_only():
    assert tuple(subscription_module.SUBSCRIPTION_PERIODS_ENABLED) == ("monthly", "annual")
    assert "six_months" in subscription_module.LEGACY_SUBSCRIPTION_PERIODS
    # The reference tables still describe an existing six-month plan.
    assert subscription_module.billing_period_detail("lite", "six_months")["months"] == 6
