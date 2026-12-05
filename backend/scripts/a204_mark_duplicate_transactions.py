#!/usr/bin/env python3
"""A204: mark duplicate transactions left by Finexer re-issuing transaction ids.

Finds rows that are the same bank transaction as an older row on the same
account (rule in app/services/txn_dedupe.py: bank_txn_id, else same account,
day, amount, direction and long payment reference) and marks the NEWER row
`duplicate_of: <kept _id>`. Every reader hides marked rows. The oldest row is
kept with its categories and user edits. NOTHING IS EVER DELETED.

DRY RUN BY DEFAULT: reads only and prints counts and pairs (masked ids only,
no amounts or descriptions). --apply writes the marks. Idempotent: a second
run finds nothing new. MONGO_DB must be set explicitly in the environment or
the script refuses to run. --user-id limits the run to one user.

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
           "duplicate_reason": 1, "finexer_aliases": 1}


def _mask(i) -> str:
    s = str(i)
    return "..." + s[-6:]


async def run(apply: bool, user_id: str | None, report: str | None) -> dict:
    from datetime import datetime

    from app.db.collections import transactions_col
    from app.db.scoped import include_duplicates
    from app.services import txn_dedupe
    from app.services.derived_caches import mark_stale

    base: dict = {"user_id": user_id} if user_id else {}
    counts: Counter = Counter()
    pairs: list = []
    users_touched: set = set()
    with include_duplicates():
        accounts = await transactions_col.distinct("account_id", base)
        for account_id in accounts:
            rows = await transactions_col.find({**base, "account_id": account_id}, _FIELDS).to_list(None)
            counts["accounts"] += 1
            counts["rows"] += len(rows)
            counts["already_marked"] += sum(1 for r in rows if r.get("duplicate_of"))
            for kept_id, dup_id, reason in txn_dedupe.plan_duplicates(rows):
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
    if report:
        Path(report).write_text(json.dumps(pairs, indent=1))
    return dict(counts)


async def _main(apply: bool, user_id: str | None, report: str | None) -> int:
    from app.db.collections import db

    print(f"database: {db.name}  mode: {'APPLY' if apply else 'dry-run'}  scope: {'one user' if user_id else 'all users'}")
    counts = await run(apply, user_id, report)
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    if not apply:
        print("dry-run: nothing written; re-run with --apply to write")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="write the marks (default is a dry run)")
    ap.add_argument("--user-id", default=None, help="limit to one user id")
    ap.add_argument("--report", default=None, help="write the full pairs to this JSON file")
    args = ap.parse_args()
    if not os.environ.get("MONGO_DB"):
        print("refusing to run: set MONGO_DB explicitly in the environment", file=sys.stderr)
        sys.exit(2)
    sys.exit(asyncio.run(_main(args.apply, args.user_id, args.report)))
