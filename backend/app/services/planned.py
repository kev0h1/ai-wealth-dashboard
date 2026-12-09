"""Auto-settlement of planned one-off expenses.

Matches a planned expense against real transactions using a date window that
runs from the plan's creation day through the expiry horizon (planned date
+ EXPIRY_GRACE_DAYS calendar days, matching the bills' pending give-up), with
a ±10% / £2 minimum amount tolerance.  When a match is found the planned doc
is marked "settled"; once today is past the expiry horizon with no match it
is "expired".

Created-at floor: the lower bound of the date window is the day the planned
doc was created (day granularity), so a debit that pre-dates the plan
creation is never used to settle it.  This prevents an existing unrelated
transaction from instantly settling a newly-created plan.
"""
from datetime import date, datetime, timedelta

from app.core import timeutil

# Calendar days past the planned date before an unmatched plan expires.
# Mirrors PENDING_GIVE_UP_DAYS for recurring bills (analytics.py).
EXPIRY_GRACE_DAYS = 7

from app.db.collections import (
    accounts_col,
    planned_expenses_col,
    transactions_col,
    yapily_accounts_col,
    yapily_transactions_col,
)
from app.services.account_kinds import is_credit_card_account
from app.services.card_attribution import card_issuer_for_bill, resolve_card_for_bill
from app.services.card_repayment import card_issuer_key, card_repayment_evidence
from app.services.own_account_transfers import counterparty_matches_account
from app.services import response_cache


def _card_repayment_destination(
    txn: dict, accounts: dict[str, dict], cards_by_issuer: dict[str, list[str]],
) -> tuple[str | None, str | None]:
    """Return a known card ID or the issuer of a proven direct debit."""
    if txn.get("transaction_type") != "debit" or txn.get("is_pending"):
        return None, None
    if txn.get("custom_category") not in (None, "Transfer", "Debt"):
        return None, None
    source = accounts.get(str(txn.get("account_id") or ""))
    if source and is_credit_card_account(source):
        return None, None

    marker = txn.get("own_transfer_match")
    link = marker.get("card_repayment") if isinstance(marker, dict) else None
    if isinstance(link, dict) and str(link.get("card_account_id") or "") in accounts:
        return str(link["card_account_id"]), None

    rule = txn.get("card_repayment_rule")
    if isinstance(rule, dict) and str(rule.get("card_account_id") or "") in accounts:
        return str(rule["card_account_id"]), None

    counterparties = [
        (account_id, account) for account_id, account in accounts.items()
        if counterparty_matches_account(txn, account)
    ]
    if counterparties:
        account_id, account = counterparties[0]
        card_id = account_id if len(counterparties) == 1 and is_credit_card_account(account) else None
        return card_id, None

    # G531: the stored evidence, else the same function that wrote it. Recognised but
    # unidentified (two cards, off-feed) names only the issuer.
    evidence = txn.get("card_repayment_evidence") or card_repayment_evidence(txn, accounts, cards_by_issuer)
    if not evidence:
        return None, None
    card_id = str(evidence.get("card_account_id") or "")
    if card_id and card_id in accounts:
        return card_id, None
    return None, evidence.get("issuer")


async def settle_planned_expenses(uid: str) -> bool:
    """Scan active planned expenses for `uid` and settle / expire them.

    Returns True if any document's status changed (so callers can decide
    whether to invalidate caches).
    """
    active_docs = await planned_expenses_col.find(
        {"user_id": uid, "status": "planned"}
    ).to_list(None)

    if not active_docs:
        return False

    account_docs = []
    for col in (accounts_col, yapily_accounts_col):
        account_docs.extend(await col.find({"user_id": uid}).to_list(None))
    accounts = {str(account["_id"]): account for account in account_docs if account.get("_id") is not None}
    cards = [account for account in accounts.values() if is_credit_card_account(account)]
    card_ids = {str(card["_id"]) for card in cards}
    cards_by_issuer: dict[str, list[str]] = {}
    for card in cards:
        if issuer := card_issuer_key(card):
            cards_by_issuer.setdefault(issuer, []).append(str(card["_id"]))

    # Collect transaction IDs that another plan has already claimed.
    claimed_settled = await planned_expenses_col.distinct(
        "matched_txn_id",
        {"user_id": uid, "status": "settled", "matched_txn_id": {"$ne": None}},
    )
    claimed_this_run: set[str] = set()
    already_claimed: set[str] = {str(x) for x in claimed_settled if x}

    changed = False

    for doc in active_docs:
        doc_id = doc["_id"]
        pdate = doc["date"]
        if isinstance(pdate, datetime):
            pdate_d = pdate.date()
        else:
            pdate_d = pdate

        p_amount = float(doc["amount"])
        tolerance = max(2.0, 0.10 * p_amount)

        # Window: creation day → expiry horizon (date + EXPIRY_GRACE_DAYS,
        # exclusive upper bound so debits through the expiry day itself match).
        date_low = datetime(
            *(pdate_d - timedelta(days=4)).timetuple()[:3]
        )
        date_high = datetime(
            *(pdate_d + timedelta(days=EXPIRY_GRACE_DAYS + 1)).timetuple()[:3]
        )

        # Anchor the lower bound at the plan's creation date so that debits
        # which pre-date the plan cannot settle it; for plans created well in
        # advance the window opens on creation day.
        created = doc.get("created_at")
        if created is not None:
            date_low = datetime(created.year, created.month, created.day)

        txn_query: dict = {
            "user_id":          uid,
            "transaction_type": "debit",
            "date":             {"$gte": date_low, "$lt": date_high},
        }
        if doc.get("account_id"):
            txn_query["account_id"] = doc["account_id"]

        # Search both transaction collections
        candidates = []
        for col in (transactions_col, yapily_transactions_col):
            txns = await col.find(
                txn_query,
                {"_id": 1, "amount": 1, "date": 1, "category": 1, "custom_category": 1,
                 "transaction_type": 1, "account_id": 1, "merchant_name": 1, "description": 1,
                 "is_pending": 1, "bank_code": 1, "party_sort_code": 1, "party_number": 1,
                 "own_transfer_match": 1, "card_repayment_rule": 1, "card_repayment_evidence": 1,
                 "currency": 1},
            ).to_list(None)
            candidates.extend(txns)

        stored_card_id = str(doc.get("card_dest_account_id") or "")
        target_card_id = stored_card_id if stored_card_id in card_ids else ""
        card_plan = bool(stored_card_id)
        target_issuer = None
        if not stored_card_id:
            # Older plans have no stored card destination. Preserve the guarded
            # name resolution, but do not use today's balance as evidence: a
            # booked repayment may already have reduced the card balance to zero.
            bill = {"name": doc.get("name"), "planned": True}
            target_card_id, attribution, _ = resolve_card_for_bill(bill, cards)
            plan_issuer = card_issuer_for_bill(bill, cards)
            card_plan = plan_issuer is not None
            if attribution == "none" and plan_issuer not in cards_by_issuer:
                # A legacy plan can name an issuer whose card is off-feed.
                # Only a corresponding card-specific direct debit can close it.
                target_issuer = plan_issuer

        # Check amount and availability before resolving the debit's payee.
        # Missing or ambiguous card destinations require further evidence.
        eligible = []
        for txn in candidates:
            txn_id_str = str(txn["_id"])
            if txn_id_str in already_claimed or txn_id_str in claimed_this_run:
                continue
            txn_amount = abs(float(txn.get("amount", 0)))
            if abs(txn_amount - p_amount) > tolerance:
                continue
            if card_plan:
                if not (target_card_id or target_issuer):
                    continue
                card_id, issuer = _card_repayment_destination(txn, accounts, cards_by_issuer)
                if (card_id, issuer) != (target_card_id or None, target_issuer):
                    continue
            elif (txn.get("custom_category") or txn.get("category")) == "Transfer":
                continue
            eligible.append(txn)

        if eligible:
            # Pick best match: smallest date delta, then smallest amount delta
            def _sort_key(t):
                t_date = t["date"]
                if isinstance(t_date, datetime):
                    t_date = t_date.date()
                date_diff = abs((t_date - pdate_d).days)
                amt_diff  = abs(abs(float(t["amount"])) - p_amount)
                return (date_diff, amt_diff)

            best = sorted(eligible, key=_sort_key)[0]
            best_id_str = str(best["_id"])

            result = await planned_expenses_col.update_one(
                {"_id": doc_id, "user_id": uid, "status": "planned"},
                {"$set": {
                    "status":         "settled",
                    "matched_txn_id": best_id_str,
                    "settled_at":     datetime.now(),
                }},
            )
            claimed_this_run.add(best_id_str)
            changed |= bool(result.modified_count)

        elif timeutil.user_today() > pdate_d + timedelta(days=EXPIRY_GRACE_DAYS):
            # Window has closed with no match → expire
            result = await planned_expenses_col.update_one(
                {"_id": doc_id, "user_id": uid, "status": "planned"},
                {"$set": {
                    "status":     "expired",
                    "expired_at": datetime.now(),
                }},
            )
            changed |= bool(result.modified_count)

    if changed:
        await response_cache.ainvalidate(uid)

    return changed
