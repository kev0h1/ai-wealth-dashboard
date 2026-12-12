"""G540: payment_link step 1 (shadow). Synthetic personas only, in-memory collections.

Each kind comes from the right existing stamp, disagreements between stamps are
reported, the write is idempotent, and nothing reads the collection."""
import asyncio
import pathlib
import re
import subprocess
from datetime import datetime, timezone

import pytest

import app.services.payment_link as pl
from app.services.categories import BUILTIN_CATEGORY_KINDS, CategoryKinds
from test_e12_people_http import world  # noqa: F401  (fixture the env fixture needs)
from test_h164_owner_api_docs import env  # noqa: F401  (fixture)
from app.core.config import PRIMARY_EMAIL

UID = "persona@example.test"
OTHER = "other@example.test"
KINDS = CategoryKinds(dict(BUILTIN_CATEGORY_KINDS))
DAY = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def row(rid, *, direction="debit", category="Shopping", user=UID, **extra):
    return {"_id": rid, "user_id": user, "account_id": "acc1", "date": DAY, "amount": 10.0,
            "transaction_type": direction, "category": category, **extra}


class _Cur:
    def __init__(self, docs):
        self.docs = docs

    def __aiter__(self):
        async def gen():
            for d in self.docs:
                yield d
        return gen()


class Col:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in docs or []]
        self.bulk_calls = 0
        self.ops_written = 0

    def find(self, query=None, projection=None):
        q = query or {}
        return _Cur([dict(d) for d in self.docs if all(d.get(k) == v for k, v in q.items())])

    async def bulk_write(self, ops, ordered=True):
        self.bulk_calls += 1
        for op in ops:
            name = type(op).__name__
            if name == "ReplaceOne":
                doc = op._doc
                self.docs = [d for d in self.docs if d["_id"] != op._filter["_id"]] + [dict(doc, _id=op._filter["_id"])]
                self.ops_written += 1
            elif name == "DeleteMany":
                f = op._filter
                self.docs = [d for d in self.docs if not (d.get("user_id") == f["user_id"] and d.get("txn_id") in f["txn_id"]["$in"])]


@pytest.fixture()
def pworld(monkeypatch):
    class W:
        txns = Col()
        links = Col()
        checks = Col()
    w = W()

    class _Sums:
        async def replace_one(self, *a, **k):
            return None
    monkeypatch.setattr(pl, "payment_link_summaries_col", _Sums())  # G542: summary write, covered in test_g542
    monkeypatch.setattr(pl, "transactions_col", w.txns)
    monkeypatch.setattr(pl, "payment_links_col", w.links)
    monkeypatch.setattr(pl, "payment_checks_col", w.checks)

    async def kinds(uid):
        return KINDS
    monkeypatch.setattr(pl, "get_category_kinds", kinds)
    return w


def derive(doc, bills=None):
    return pl.derive_link(doc, KINDS, bills)


def test_each_kind_comes_from_the_right_stamp():
    d = derive(row("a", duplicate_of="keep", duplicate_reason="reference"))
    assert d["kind"] == "duplicate" and d["target"]["duplicate_of"] == "keep" and d["evidence"] == ["duplicate_reference"]

    d = derive(row("b", category="Debt", own_transfer_match={"card_repayment": {"issuer": "amex", "card_account_id": "card9"}, "counterpart_account_id": "card9"}))
    assert d["kind"] == "card_repayment" and d["target"]["card_account_id"] == "card9" and d["evidence"] == ["own_transfer_card_link"]
    assert derive(row("b2", category="Debt", card_repayment_rule={"x": 1}))["kind"] == "card_repayment"
    assert derive(row("b3", category="Debt", card_repayment_evidence={"x": 1}))["evidence"] == ["card_repayment_evidence"]
    t = derive(row("b4", category="Debt", card_repayment_taught=True))
    assert t["kind"] == "card_repayment" and t["source"] == "learned" or t["source"] == "user"

    d = derive(row("c", category="Transfer", own_transfer_match={"counterpart_account_id": "acc2", "confirmed": False, "source": "ai"}))
    assert d["kind"] == "own_move" and d["target"]["account_id"] == "acc2" and d["source"] == "model"
    d = derive(row("c2", category="Transfer", own_transfer_match={"counterpart_account_id": "acc2", "confirmed": True}))
    assert d["kind"] == "own_move" and d["source"] == "user" and "confirmed_pair" in d["evidence"]

    d = derive(row("d", direction="credit", category="Loan proceeds"))
    assert d["kind"] == "loan_proceeds"

    d = derive(row("e", category="Bills"), {"e": "bill-key-1"})
    assert d["kind"] == "obligation" and d["target"]["obligation_id"] == "bill-key-1"

    assert derive(row("f", direction="credit", category="Shopping"))["kind"] == "refund"
    assert derive(row("g", direction="credit", category="Income"))["kind"] == "income"
    assert derive(row("h", category="Groceries"))["kind"] == "spend"
    assert derive(row("i", category="Transfer"))["kind"] == "unresolved"
    assert derive(row("j", category="Debt"))["evidence"] == ["debt_debit_no_stamp"]


def test_user_answers_set_source_user():
    assert derive(row("a", category="Shopping", custom_category="Hobbies"))["source"] == "user"
    assert derive(row("b", category="Shopping"))["source"] == "rule"


def test_disagreements_between_stamps_are_reported():
    both = row("a", category="Debt", duplicate_of="k", card_repayment_rule={"x": 1})
    assert "duplicate_and_card_repayment" in derive(both)["conflicts"]
    assert derive(both)["kind"] == "duplicate"
    own_inc = row("b", direction="credit", category="Income", own_transfer_match={"counterpart_account_id": "acc2"})
    assert "own_move_and_income" in derive(own_inc)["conflicts"]
    dup_own = row("c", duplicate_of="k", own_transfer_match={"counterpart_account_id": "acc2"})
    assert "duplicate_and_own_move" in derive(dup_own)["conflicts"]
    mixed = row("d", category="Debt", card_repayment_rule={"x": 1}, own_transfer_match={"counterpart_account_id": "acc2"})
    assert "card_repayment_and_own_move" in derive(mixed)["conflicts"]
    lp = row("e", category="Loan proceeds", own_transfer_match={"counterpart_account_id": "acc2"})
    assert "loan_proceeds_and_own_move" in derive(lp)["conflicts"]
    assert derive(row("f", category="Groceries"))["conflicts"] == []
    assert "duplicate_and_obligation" in derive(row("g", duplicate_of="k"), {"g": "b"})["conflicts"]


def _seed(w):
    w.txns.docs = [
        row("t1", category="Groceries"),
        row("t2", direction="credit", category="Income"),
        row("t3", category="Transfer", own_transfer_match={"counterpart_account_id": "acc2"}),
        row("t4", duplicate_of="t1", duplicate_reason="balance"),
        row("t5", category="Debt"),
        row("x1", category="Groceries", user=OTHER),
    ]


def test_write_is_idempotent_versioned_and_scoped_by_user(pworld):
    _seed(pworld)
    r1 = asyncio.run(pl.refresh(UID))
    assert r1 == {"written": 5, "removed": 0, "total": 5}
    assert {d["user_id"] for d in pworld.links.docs} == {UID}
    assert all(d["version"] == pl.PAYMENT_LINK_VERSION for d in pworld.links.docs)
    snapshot = [dict(d) for d in pworld.links.docs]
    pworld.links.bulk_calls = 0
    r2 = asyncio.run(pl.refresh(UID))
    assert r2["written"] == 0 and pworld.links.bulk_calls == 0 and pworld.links.docs == snapshot
    # a stamp changes: only that row is rewritten; a vanished row is removed
    pworld.txns.docs[0]["category"] = "Income"
    pworld.txns.docs[0]["transaction_type"] = "credit"
    pworld.txns.docs = [d for d in pworld.txns.docs if d["_id"] != "t5"]
    r3 = asyncio.run(pl.refresh(UID))
    assert r3 == {"written": 1, "removed": 1, "total": 4}
    assert {d["txn_id"]: d["kind"] for d in pworld.links.docs}["t1"] == "income"


def test_report_counts_unresolved_and_disagreements(pworld):
    pworld.txns.docs = [
        row("t1"), row("t2", category="Transfer"),
        row("t3", category="Debt", duplicate_of="t1", card_repayment_rule={"x": 1}),
        row("t4", direction="credit", category="Income", own_transfer_match={"counterpart_account_id": "acc2"}),
    ]
    asyncio.run(pl.refresh(UID))
    rep = asyncio.run(pl.report(UID))
    assert rep["counts"]["spend"] == 1 and rep["counts"]["unresolved"] == 1 and rep["counts"]["duplicate"] == 1
    assert rep["counts"]["own_move"] == 1
    assert rep["conflicts"] == {"duplicate_and_card_repayment": 1, "own_move_and_income": 1}
    assert [u["txn_id"] for u in rep["unresolved"]] == ["t2"]
    assert asyncio.run(pl.report(OTHER))["counts"]["spend"] == 0


def test_refresh_never_raises(pworld, monkeypatch):
    async def boom(uid):
        raise RuntimeError("x")
    monkeypatch.setattr(pl, "get_category_kinds", boom)
    assert asyncio.run(pl.refresh(UID)) == {"error": True}


def test_inspect_report_is_owner_only_and_masked(env, monkeypatch):  # noqa: F811
    links = Col([
        {"_id": f"{PRIMARY_EMAIL}::t1", "user_id": PRIMARY_EMAIL, "txn_id": "t1abcdef", "account_id": "acc123456", "kind": "unresolved",
         "evidence": ["movement_category_no_stamp"], "conflicts": ["own_move_and_income"]},
        {"_id": "o::t1", "user_id": "alice@example.test", "txn_id": "z", "account_id": "a", "kind": "spend", "conflicts": []},
    ])
    monkeypatch.setattr(pl, "payment_links_col", links)
    r = env.client.get("/ops/inspect/payment_link_report", headers=env.owner)
    assert r.status_code == 200
    body = r.json()
    assert body["counts"]["unresolved"] == 1 and body["counts"]["spend"] == 0
    assert body["unresolved"][0]["txn_id"] == "...cdef" and PRIMARY_EMAIL not in r.text
    assert "payment_link_report" in env.client.get("/ops/inspect", headers=env.owner).json()["collections"]
    assert env.client.get("/ops/inspect/payment_link_report").status_code in (401, 404)
    unknown = env.client.get("/ops/inspect/not_a_collection", headers={"Authorization": "Bearer garbage"})
    probe = env.client.get("/ops/inspect/payment_link_report", headers={"Authorization": "Bearer garbage"})
    assert (probe.status_code, probe.content) == (unknown.status_code, unknown.content)


def test_nothing_reads_payment_link():
    """The shadow record has no reader: no module imports payment_link or its
    collection except the sync hook, the owner report, and the collection manifest."""
    app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    allowed = {"services/payment_link.py", "services/finexer_sync.py", "routers/api_docs.py", "routers/ops.py", "db/collections.py", "main.py"}
    pat = re.compile(r"payment_link\b|payment_links_col|payment_link\s+import|services import payment_link")
    offenders = []
    for p in app_dir.rglob("*.py"):
        rel = p.relative_to(app_dir).as_posix()
        if rel in allowed:
            continue
        if pat.search(p.read_text()):
            offenders.append(rel)
    assert not offenders, offenders
    # and the allowed importers only call refresh (sync) or report (owner inspection)
    sync = (app_dir / "services/finexer_sync.py").read_text()
    assert set(re.findall(r"payment_link\.(\w+)", sync)) == {"refresh"}
    docs = (app_dir / "routers/api_docs.py").read_text()
    assert set(re.findall(r"payment_link\.(\w+)", docs)) == {"report"}
