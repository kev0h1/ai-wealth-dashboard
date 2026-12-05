"""A sheet opened for an older statement never changes the next one's amount."""
import asyncio
from copy import deepcopy
from datetime import date

import pytest
from fastapi import HTTPException

from app.routers import analytics, card_terms
from tests.penny_proposal_fakes import FakeCollection

UID = "g512@example.test"
USER = {"email": UID}


@pytest.fixture
def terms(monkeypatch):
    collection = FakeCollection([{
        "_id": f"{UID}:card", "user_id": UID, "account_id": "card",
        "statement_close_day": 1, "payment_due_days_after_close": 14,
        "payment_method": "full", "apr_pct": 22.9,
        "statement_amount_override": {"close_date": "2026-12-01", "amount": 175.4},
    }])

    async def owned(*_args):
        return {"_id": "card"}

    async def refresh(_uid):
        return 9

    monkeypatch.setattr(card_terms, "card_terms_col", collection)
    monkeypatch.setattr(card_terms, "_owned_card_or_404", owned)
    monkeypatch.setattr(card_terms.timeutil, "user_today", lambda: date(2026, 12, 5))
    monkeypatch.setattr(analytics, "_refresh_after_override", refresh)
    return collection


@pytest.mark.parametrize("clear", [False, True])
def test_stale_statement_refuses_before_any_amount_change(terms, clear):
    before = deepcopy(terms.docs)
    with pytest.raises(HTTPException) as error:
        if clear:
            asyncio.run(card_terms.clear_statement_amount("card", USER, statement_close="2026-11-01"))
        else:
            asyncio.run(card_terms.save_statement_amount("card", card_terms.StatementAmountBody(amount=200, statement_close="2026-11-01"), USER))
    assert error.value.status_code == 409
    assert terms.docs == before


def test_matching_statement_and_legacy_amount_calls_keep_the_existing_semantics(terms):
    result = asyncio.run(card_terms.save_statement_amount("card", card_terms.StatementAmountBody(amount=200, statement_close="2026-12-01"), USER))
    assert result["terms"]["statement_amount_override"] == {"close_date": "2026-12-01", "amount": 200}
    assert terms.docs[0]["apr_pct"] == 22.9
    asyncio.run(card_terms.save_statement_amount("card", card_terms.StatementAmountBody(amount=210), USER))
    assert terms.docs[0]["statement_amount_override"]["amount"] == 210
    asyncio.run(card_terms.clear_statement_amount("card", USER, statement_close="2026-12-01"))
    assert terms.docs[0]["statement_amount_override"] is None
