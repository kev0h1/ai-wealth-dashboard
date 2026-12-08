"""B66 consumes confirmed store renewal state and warns before paid upgrades."""
import pytest

from app.core.subscription import pick_subscription_doc
import app.db.collections as collections_module
from app.services import store_subscriptions as seam
from app.services import trial_plan
from tests.fake_cols import FakeCol
from tests.test_b65_trial_reshape import UID, _run, _trial_doc, cols  # noqa: F401


@pytest.mark.parametrize("billed,trial,immediate", [
    ("lite", "standard", {"standard", "plus"}),
    ("standard", "standard", {"plus"}),
    ("plus", "plus", set()),
])
def test_apple_choice_metadata_matches_the_billed_product(cols, billed, trial, immediate):
    doc = _trial_doc(provider="apple", source="apple", tier=billed, trial_tier=trial)
    block = _run(trial_plan.trial_state(UID, doc, pick_subscription_doc([doc])[1]))
    assert block["tier"] == trial
    assert {choice["tier"] for choice in block["choices"] if choice.get("ends_trial")} == immediate
    assert {choice["tier"] for choice in block["choices"] if choice["effective_at"] == "now"} == immediate


@pytest.mark.parametrize("has_confirmed_choice", [False, True])
def test_verified_no_replacement_settles_pending_request(cols, monkeypatch, has_confirmed_choice):
    class DottedFilterCol(FakeCol):
        # This path uses Mongo's nested-field equality. Keep that real query
        # semantics in the local double rather than changing production to
        # accommodate FakeCol's otherwise top-level-only matcher.
        @staticmethod
        def match(document, query):
            flattened = dict(document)
            for key in query:
                value = document
                for part in key.split("."):
                    if not isinstance(value, dict) or part not in value:
                        break
                    value = value[part]
                else:
                    flattened[key] = value
            return FakeCol.match(flattened, query)

    doc = _trial_doc(provider="google", source="google", provider_subscription_id="verified-sub",
                     store_change_requested={"tier": "lite", "billing_period": "monthly"})
    if has_confirmed_choice:
        doc["plan_choice"] = {"tier": "lite", "billing_period": "monthly", "source": "store"}
    other = _trial_doc(_id="other", provider="google", provider_subscription_id="other-sub",
                       store_change_requested={"tier": "lite", "billing_period": "monthly"})
    collection = DottedFilterCol([doc, other])
    monkeypatch.setattr(collections_module, "subscriptions_col", collection)
    _run(seam.record_confirmed_renewal_plan("google", "verified-sub", None))
    saved = collection.docs[0]
    assert "store_change_requested" not in saved
    assert "plan_choice" not in saved
    assert saved["tier"] == "standard" and saved["trial_tier"] == "standard"
    assert trial_plan.renewal_plan_of(saved)["tier"] == "standard"
    assert collection.docs[1]["store_change_requested"]["tier"] == "lite"
