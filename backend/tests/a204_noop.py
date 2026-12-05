"""A204: older walk tests use stores with only find_one_and_update. They do not
exercise the re-issued-id match (tests/test_a204_duplicate_transactions.py
does), so this fixture turns that one step off for them."""
import pytest

import app.services.finexer_sync as fs


@pytest.fixture()
def no_reissue_dedupe(monkeypatch):
    async def known(col, account_id, ids):
        return set(), set()

    async def none(*a, **k):
        return None

    monkeypatch.setattr(fs.txn_dedupe, "known_ids", known)
    monkeypatch.setattr(fs.txn_dedupe, "find_existing_match", none)
