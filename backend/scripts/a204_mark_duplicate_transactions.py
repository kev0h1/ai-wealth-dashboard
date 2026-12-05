#!/usr/bin/env python3
"""A204/A207: mark duplicate transactions left by Finexer re-issuing transaction ids.

Rules, in order (app/services/txn_dedupe.py), inside one local account, same
calendar day, same signed amount and direction:
  1. running_balance: equal means duplicate, different means genuine (never merged);
  2. a null running_balance: bank_txn_id / payment reference match, else Finexer's
     own transaction count per live consent (plain GET listings, no bank refresh):
     copies beyond the count are marked, keeping the newest live consent's row;
  3. otherwise both rows are left and listed as "undecided".
The kept row (rules 1 and the id matches: the oldest, with its categories and user
edits) stays; the other is marked `duplicate_of: <kept _id>`. Every reader hides
marked rows. NOTHING IS EVER DELETED.

DRY RUN BY DEFAULT: reads only and prints counts and pairs (masked ids only,
no amounts or descriptions). --apply writes the marks. Idempotent: a second
run finds nothing new. MONGO_DB must be set explicitly in the environment or
the script refuses to run. --user-id limits the run to one user.

The dry run prints every pair with the rule used, then the near-misses (same
slot but the running balances differ, so genuine) and the undecided groups.
--no-finexer skips the Finexer count (rule 2 then reports "undecided").

Usage (from backend/, with the target environment's MONGO_URI and MONGO_DB):
    MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py
    MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --user-id <uid>
    MONGO_DB=<name> .venv/bin/python scripts/a204_mark_duplicate_transactions.py --apply
Optional --report PATH writes the full (unmasked) pairs as JSON for Kevin.
"""
import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_FIELDS = {"_id": 1, "account_id": 1, "user_id": 1, "date": 1, "amount": 1, "transaction_type": 1,
           "description": 1, "bank_txn_id": 1, "payment_ref": 1, "first_seen": 1, "duplicate_of": 1,
           "duplicate_reason": 1, "finexer_aliases": 1, "running_balance": 1, "consent_id": 1}


def _mask(i) -> str:
    s = str(i)
    return "..." + s[-6:]


async def run(apply: bool, user_id: str | None, report: str | None, listings_provider=None) -> dict:
    """`listings_provider(user_id, account_doc)` returns Finexer's per-consent count
    (see txn_dedupe.analyse_account); None skips rule 2."""
    from datetime import datetime

    from app.db.collections import accounts_col, transactions_col
    from app.db.scoped import include_duplicates
    from app.services import txn_dedupe
    from app.services.derived_caches import mark_stale

    base: dict = {"user_id": user_id} if user_id else {}
    counts: Counter = Counter()
    pairs: list = []
    near_misses: list = []
    undecided: list = []
    users_touched: set = set()
    with include_duplicates():
        accounts = await transactions_col.distinct("account_id", base)
        for account_id in accounts:
            rows = await transactions_col.find({**base, "account_id": account_id}, _FIELDS).to_list(None)
            counts["accounts"] += 1
            counts["rows"] += len(rows)
            counts["already_marked"] += sum(1 for r in rows if r.get("duplicate_of"))
            result = txn_dedupe.analyse_account(rows)
            if result["undecided"] and listings_provider is not None:
                acc = await accounts_col.find_one({"_id": account_id}) or {"_id": account_id}
                owner = acc.get("user_id") or next((r.get("user_id") for r in rows if r.get("user_id")), None)
                listing = []
                if owner:
                    try:
                        listing = await listings_provider(owner, acc)
                    except Exception as exc:  # a failed listing never blocks the pairwise rules
                        print(f"  finexer count unavailable for account {_mask(account_id)}: {type(exc).__name__}")
                if listing:
                    result = txn_dedupe.analyse_account(rows, listing)
                    counts["finexer_listings"] += 1
            for near in result["near_misses"]:
                counts["near_miss_genuine"] += 1
                near_misses.append({"account_id": account_id, **near})
            for und in result["undecided"]:
                counts["undecided_left_whole"] += 1
                undecided.append({"account_id": account_id, **und})
            for kept_id, dup_id, reason in result["plan"]:
                counts[f"to_mark_{reason}"] += 1
                pairs.append({"kept": kept_id, "duplicate": dup_id, "reason": reason, "account_id": account_id})
                if apply:
                    res = await transactions_col.update_one(
                        {"_id": dup_id, "duplicate_of": {"$exists": False}},
                        {"$set": {"duplicate_of": kept_id, "duplicate_reason": reason,
                                  "duplicate_marked_at": datetime.utcnow()}},  # naive-ok: persisted audit stamp
                    )
                    if res.modified_count:
                        counts["marked"] += 1
                        uid = next((r.get("user_id") for r in rows if r["_id"] == dup_id), None)
                        if uid:
                            users_touched.add(uid)
        if apply:
            for uid in users_touched:
                await mark_stale(uid, reason="duplicates_marked")
    for p in pairs[:200]:
        print(f"  {_mask(p['kept'])} keeps, {_mask(p['duplicate'])} duplicate ({p['reason']}, account {_mask(p['account_id'])})")
    if len(pairs) > 200:
        print(f"  ... {len(pairs) - 200} more pairs (use --report for all)")
    for n in near_misses[:100]:
        print("  near-miss (genuine, running balances differ): " + ", ".join(_mask(i) for i in n["ids"]))
    for u in undecided[:100]:
        print(f"  undecided, left whole ({u['why']}): " + ", ".join(_mask(i) for i in u["ids"]))
    if report:
        Path(report).write_text(json.dumps({"pairs": pairs, "near_misses": near_misses, "undecided": undecided}, indent=1, default=str))
    return dict(counts)


async def _main(apply: bool, user_id: str | None, report: str | None, use_finexer: bool = True) -> int:
    from app.db.collections import db

    print(f"database: {db.name}  mode: {'APPLY' if apply else 'dry-run'}  scope: {'one user' if user_id else 'all users'}")
    provider = None
    if use_finexer:
        from app.services.finexer_sync import listings_for_local_account
        provider = listings_for_local_account
    counts = await run(apply, user_id, report, provider)
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    if not apply:
        print("dry-run: nothing written; re-run with --apply to write")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="write the marks (default is a dry run)")
    ap.add_argument("--user-id", default=None, help="limit to one user id")
    ap.add_argument("--no-finexer", action="store_true", help="skip Finexer's own count (rule 2)")
    ap.add_argument("--report", default=None, help="write the full pairs to this JSON file")
    args = ap.parse_args()
    if not os.environ.get("MONGO_DB"):
        print("refusing to run: set MONGO_DB explicitly in the environment", file=sys.stderr)
        sys.exit(2)
    sys.exit(asyncio.run(_main(args.apply, args.user_id, args.report, not args.no_finexer)))
