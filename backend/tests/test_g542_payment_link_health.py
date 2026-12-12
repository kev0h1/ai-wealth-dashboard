"""G542: the /ops/health payment_link summary is written at sync and only read on load.
Synthetic personas, in-memory collections, no real database."""
import asyncio
import inspect
from datetime import datetime, timezone

import pytest

import app.services.payment_link as pl
from app.core.config import PRIMARY_EMAIL
from test_g540_payment_link import Col, KINDS, OTHER, UID, row  # noqa: F401
from test_e12_people_http import ALICE, _bearer, world  # noqa: F401  (fixture the env fixture needs)
from test_h164_owner_api_docs import env  # noqa: F401  (fixture)


class SumCol(Col):
    async def replace_one(self, flt, doc, upsert=False):
        self.docs = [d for d in self.docs if d["_id"] != flt["_id"]] + [dict(doc)]

    def find(self, query=None, projection=None):
        outer = super().find(query, projection)
        docs = outer.docs

        class Cur:
            async def to_list(self, n):
                return [dict(d) for d in docs]
        return Cur()


@pytest.fixture()
def sworld(monkeypatch):
    class W:
        txns = Col()
        links = Col()
        checks = Col()
        sums = SumCol()
    w = W()
    monkeypatch.setattr(pl, "transactions_col", w.txns)
    monkeypatch.setattr(pl, "payment_links_col", w.links)
    monkeypatch.setattr(pl, "payment_checks_col", w.checks)
    monkeypatch.setattr(pl, "payment_link_summaries_col", w.sums)

    async def kinds(uid):
        return KINDS
    monkeypatch.setattr(pl, "get_category_kinds", kinds)
    return w


def test_live_disagrees_flags_only_real_disagreement():
    agree = row("a", category="Groceries")
    assert pl.live_disagrees(agree, KINDS, "spend") is False
    # a card repayment stamp on a Shopping row: link says card_repayment (moved),
    # live classify_flow without a Debt category says spend
    stamped = row("b", category="Shopping", card_repayment_rule={"x": 1})
    link = pl.derive_link(stamped, KINDS)
    assert link["kind"] == "card_repayment"
    assert pl.live_disagrees(stamped, KINDS, link["kind"]) is True
    assert pl.live_disagrees(row("c", category="Transfer"), KINDS, "unresolved") is None
    assert pl.live_disagrees(row("d", duplicate_of="k"), KINDS, "duplicate") is None


def test_refresh_stores_summary_and_health_reads_it(sworld):
    sworld.txns.docs = [
        row("t1", category="Groceries"),
        row("t2", category="Transfer"),                                  # unresolved
        row("t3", category="Shopping", card_repayment_rule={"x": 1}),    # disagrees
        row("t4", category="Groceries", user=OTHER),                     # other user, ignored
    ]
    out = asyncio.run(pl.refresh(UID))
    assert out["total"] == 3
    stored = {d["_id"]: d for d in sworld.sums.docs}
    assert stored[UID]["total"] == 3 and stored[UID]["unresolved"] == 1
    assert stored[UID]["disagree"] == 1 and stored[UID]["compared"] == 2
    assert isinstance(stored[UID]["computed_at"], datetime)

    asyncio.run(pl.refresh(OTHER))
    # reading must not touch transactions or links: break both and read again
    sworld.txns.find = sworld.links.find = lambda *a, **k: (_ for _ in ()).throw(AssertionError("recomputed on load"))
    h = asyncio.run(pl.health_summary())
    assert h["ok"] and h["users"] == 2
    assert h["overall"]["total"] == 4 and h["overall"]["unresolved"] == 1 and h["overall"]["disagree"] == 1
    assert h["overall"]["unresolved_pct"] == 25.0 and h["overall"]["disagree_pct"] == 33.3
    assert h["overall"]["computed_at"]
    assert [u["label"] for u in h["per_user"]] == ["User 1", "User 2"]
    assert h["per_user"][0]["total"] == 3
    assert UID not in str(h) and OTHER not in str(h)


def test_health_summary_is_pure_read_and_never_raises(monkeypatch):
    src = inspect.getsource(pl.health_summary)
    assert "refresh(" not in src and "transactions_col" not in src and "payment_links_col" not in src

    class Boom:
        def find(self, *a, **k):
            raise RuntimeError("x")
    monkeypatch.setattr(pl, "payment_link_summaries_col", Boom())
    assert asyncio.run(pl.health_summary()) == {"ok": False}


def test_ops_health_is_owner_only_and_carries_the_summary(env, monkeypatch):  # noqa: F811
    sums = SumCol([{"_id": "u1", "user_id": "u1", "total": 10, "unresolved": 2, "disagree": 1, "compared": 5,
                    "computed_at": datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)}])
    monkeypatch.setattr(pl, "payment_link_summaries_col", sums)
    r = env.client.get("/ops/health", headers=env.owner)
    assert r.status_code == 200
    body = r.json()["payment_links"]
    assert body["overall"]["total"] == 10 and body["overall"]["unresolved_pct"] == 20.0
    assert body["per_user"][0]["label"] == "User 1" and "u1" not in str(body)
    assert env.client.get("/ops/health").status_code in (401, 403, 404)
    # a signed-in non-owner is refused and sees none of the summary
    other = env.client.get("/ops/health", headers=_bearer(ALICE))
    assert other.status_code in (403, 404) and "payment_links" not in other.text
