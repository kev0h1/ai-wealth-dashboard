"""TrueLayer bank sync — fetch accounts + transactions for a connection."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
import httpx

from app.services.sync_freshness import (
    begin_first_sync, complete_first_sync, fail_first_sync,
    mark_first_sync_computing, sync_error_code, sync_in_progress,
)

from app.core.config import (
    TRUELAYER_AUTH_URL, TRUELAYER_API_URL,
    TRUELAYER_CLIENT_ID, TRUELAYER_CLIENT_SECRET,
)
from app.services.notifications import notify_after_sync
from app.core.crypto import encrypt_token, decrypt_token
from app.db.collections import connections_col, accounts_col, transactions_col, excluded_accounts_col
from app.services.categorisation import rule_categorise_directed, user_identity, is_own_transfer, canonical_merchant_key
from app.services.pending_transactions import replace_pending_for_account
from app.services.derived_caches import TXN_MATERIAL_PROJECTION, mark_stale, txn_materially_changed
from pymongo import ReturnDocument

logger = logging.getLogger(__name__)


class _FirstSyncIncomplete(RuntimeError):
    """A mandatory raw first-pull response was absent or failed.

    Established syncs preserve their historical best-effort behaviour, but a
    first connection cannot publish readiness from partial or empty facts.
    """


def _endpoint_not_supported(response) -> bool:
    """TrueLayer's documented 501 for an unsupported account category.

    https://docs.truelayer.com/docs/data-api-errors
    """
    if response.status_code != 501:
        return False
    try:
        return response.json().get("error") == "endpoint_not_supported"
    except Exception:
        return False


def _parse_iso_utc(s: Optional[str]) -> Optional[datetime]:
    """Parse an ISO 8601 timestamp (optionally trailing 'Z') to a NAIVE UTC
    datetime, matching this codebase's convention of storing naive UTC in
    Mongo. Returns None if absent or unparseable."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except (ValueError, TypeError):
        return None


async def save_connection(connection_id: str, token_data: dict, user_id: Optional[str] = None):
    update: dict = {
        "access_token":  encrypt_token(token_data["access_token"]),
        "refresh_token": encrypt_token(token_data.get("refresh_token")),
        "expires_at":    datetime.now() + timedelta(seconds=token_data.get("expires_in", 3600)),
        "updated_at":    datetime.now(),
    }
    if user_id:
        update["user_id"] = user_id
    await connections_col.update_one({"_id": connection_id}, {"$set": update}, upsert=True)


async def get_valid_token(connection_id: str) -> Optional[str]:
    conn = await connections_col.find_one({"_id": connection_id})
    if not conn or "expires_at" not in conn or "access_token" not in conn:
        return None
    if datetime.now() < conn["expires_at"]:
        return decrypt_token(conn["access_token"])
    refresh_token = decrypt_token(conn.get("refresh_token"))
    if not refresh_token:
        return None
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{TRUELAYER_AUTH_URL}/connect/token",
            data={
                "grant_type":    "refresh_token",
                "client_id":     TRUELAYER_CLIENT_ID,
                "client_secret": TRUELAYER_CLIENT_SECRET,
                "refresh_token": refresh_token,
            },
        )
        if r.status_code == 200:
            await connections_col.update_one(
                {"_id": connection_id},
                {"$unset": {"needs_reauth": "", "needs_reauth_at": ""}},
            )
            await save_connection(connection_id, r.json())
            return r.json()["access_token"]
    # needs_reauth_at: stamp only the FIRST time this connection goes dead —
    # every retried refresh after that must not keep pushing the clock back,
    # or the retention sweep's (app.services.retention) 30-day grace period
    # would never elapse for a connection that keeps trying and failing.
    update: dict = {"needs_reauth": True}
    if not conn.get("needs_reauth_at"):
        update["needs_reauth_at"] = datetime.utcnow()
    await connections_col.update_one({"_id": connection_id}, {"$set": update})
    return None


async def _upsert_transactions(txns: list, account_id: str, user_id: str, is_card: bool = False,
                               identity: dict | None = None) -> list:
    """Walk and upsert (see `_upsert_walk`); G177: if the walk raises part
    way, rows already written still mark the cashflow cache stale."""
    state = {"changed": False}
    try:
        return await _upsert_walk(txns, account_id, user_id, is_card, identity, state)
    finally:
        if state["changed"]:
            await mark_stale(user_id)


async def _upsert_walk(txns: list, account_id: str, user_id: str, is_card: bool,
                       identity: dict | None, state: dict) -> list:
    new_txns = []
    now = datetime.utcnow()  # naive-ok: persisted first-seen bank timestamp
    for txn in txns:
        merchant    = txn.get("merchant_name") or ""
        description = txn.get("description", "")
        raw_cat     = txn.get("transaction_category", "")
        is_credit   = (txn["amount"] < 0) if is_card else (txn["amount"] > 0)

        if is_credit:
            # Incoming money: try user rules first, then account corroboration.
            # G438: a credit is a Transfer only when its text carries another of
            # the user's accounts' sort code AND number; the owner's name alone
            # is a question for the review, not a decision. Don't trust the raw TRANSFER tag for credits —
            # peer payments (e.g. Monzo requests) get tagged TRANSFER by TrueLayer
            # but are Income.
            category = rule_categorise_directed(merchant, description, is_credit=True, identity=identity) or (
                "Transfer" if identity is not None and is_own_transfer(f"{merchant} {description}", identity, own_account_id=account_id)
                else "Income"
            )
        elif raw_cat == "TRANSFER":
            # Same distrust for debits: TrueLayer tags any P2P faster payment
            # TRANSFER, including money sent to other people. G438: only accept
            # it when the description carries another of the user's accounts'
            # sort code AND number; the user's name alone is a question for the
            # transfers review. Otherwise it stays visible ("Other"), and an
            # unknown identity is no longer a reason to trust the tag.
            category = rule_categorise_directed(merchant, description, is_credit=False) or (
                "Transfer" if identity is not None and is_own_transfer(f"{merchant} {description}", identity, own_account_id=account_id)
                else "Other"
            )
        else:
            category = rule_categorise_directed(merchant, description, is_credit=False) or None

        tdoc = {
            "account_id":       account_id,
            "user_id":          user_id,
            "date":             _parse_iso_utc(txn["timestamp"]) or datetime.utcnow(),  # naive-ok: fallback bank timestamp uses Mongo UTC convention
            "amount":           abs(txn["amount"]),
            "currency":         txn["currency"],
            "description":      description,
            "merchant_name":    merchant or None,
            "category":         category,
            "transaction_type": "credit" if is_credit else "debit",
            "provider":         "TrueLayer",
            "merchant_key":     canonical_merchant_key(merchant, description),
        }
        # BEFORE image (None on insert) so a material update to an existing
        # row is told apart from a no-op re-pull (G177).
        before = await transactions_col.find_one_and_update(
            {"_id": txn["transaction_id"]},
            {"$set": tdoc, "$setOnInsert": {
                "_id": txn["transaction_id"], "custom_category": None,
                "first_seen": now,
                # Never rewrite this on a later provider pull: it records
                # when the customer first saw a future-working-day booking.
                "activity_date": min(tdoc["date"], now),
            }},
            upsert=True,
            projection=TXN_MATERIAL_PROJECTION,
            return_document=ReturnDocument.BEFORE,
        )
        if txn_materially_changed(before, tdoc):
            state["changed"] = True
        if before is None:
            new_txns.append({
                "description":   description,
                "merchant_name": merchant or None,
                "amount":        abs(txn["amount"]),
                "currency":      txn["currency"],
            })
    return new_txns


def _normalise_pending_row(txn: dict) -> Optional[dict]:
    """Map a TrueLayer GET .../transactions/pending result into the common
    shape `replace_pending_for_account` expects. Returns None for a row
    missing the one field (`transaction_id`) everything else keys off."""
    txn_id = txn.get("transaction_id")
    if not txn_id:
        return None
    amount = txn.get("amount", 0)
    return {
        "transaction_id":   txn_id,
        "date":             _parse_iso_utc(txn.get("timestamp")) or datetime.utcnow(),
        "amount":           amount,
        "description":      txn.get("description") or "",
        "merchant_name":    txn.get("merchant_name") or "",
        "currency":         txn.get("currency"),
        "transaction_type": "debit" if amount < 0 else "credit",
    }


async def cull_orphaned_connections(grace_hours: int = 24) -> int:
    """Delete completed connections that own no accounts.

    Reconnecting a bank creates a fresh connection; each sync claims accounts
    for the syncing connection (last-sync-wins), so superseded connections end
    up owning nothing. Grace period protects brand-new connections that
    haven't finished their first sync.
    """
    cutoff = datetime.utcnow() - timedelta(hours=grace_hours)
    query = {
        "access_token": {"$exists": True},
        "$or": [{"created_at": {"$lt": cutoff}}, {"created_at": None}, {"created_at": {"$exists": False}}],
    }
    deleted = 0
    async for conn in connections_col.find(query, {"_id": 1}):
        owns = await accounts_col.count_documents({"connection_id": conn["_id"]}, limit=1)
        if owns == 0:
            await connections_col.delete_one({"_id": conn["_id"]})
            deleted += 1
    if deleted:
        logger.info("Culled %d orphaned connections", deleted)
    return deleted


async def sync_connection(
    connection_id: str,
    user_id: Optional[str] = None,
    from_date: Optional[str] = None,
    *,
    first_sync_runs: Optional[list[tuple[str, str]]] = None,
) -> list:
    """Fetch accounts + cards + transactions for one TrueLayer connection.

    G210: a raised error is stamped on the connection (`last_sync_error`) so
    a first sync that dies is reported as failed rather than syncing forever;
    the exception still propagates exactly as before.
    """
    from app.core.demo import is_demo_user  # C43: never sync the demo identity
    if is_demo_user(user_id):
        return [], 0
    first_sync_run = await begin_first_sync(connections_col, connection_id, user_id or "unknown")
    try:
        async with sync_in_progress(connections_col, connection_id):
            strict = {"require_complete": True} if first_sync_run else {}
            result = await _sync_connection(connection_id, user_id, from_date, **strict)
            # The OAuth callback calls this directly, without the accounts
            # router's bulk classification pass. Revisit earlier rows once the
            # newly connected bank has supplied the missing counterpart.
            if user_id:
                from app.services.own_account_transfers import reconcile_own_account_transfers
                await reconcile_own_account_transfers(user_id)
            await mark_first_sync_computing(connections_col, connection_id, first_sync_run)
            if first_sync_run and first_sync_runs is not None:
                first_sync_runs.append((connection_id, first_sync_run))
            return result
    except Exception as exc:
        try:
            await connections_col.update_one(
                {"_id": connection_id},
                {"$set": {
                    "last_sync_error": sync_error_code(exc),
                    "last_sync_error_at": datetime.utcnow(),  # naive-ok: matches last_synced convention
                }},
            )
        except Exception:
            logger.exception("could not stamp last_sync_error for connection %s", connection_id)
        await fail_first_sync(connections_col, connection_id, first_sync_run, sync_error_code(exc))
        raise


async def sync_connection_with_derived(connection_id: str, user_id: str) -> tuple[list, int]:
    """OAuth callback path: do not stop at a raw first-bank pull.

    The regular worker and manual routes own their wider batching differently,
    but a callback has exactly one connection and must still finish the same
    rules plus confirmed forecast before releasing first-sync loading state.
    """
    first_sync_runs: list[tuple[str, str]] = []
    ids, new_count = await sync_connection(
        connection_id, user_id, first_sync_runs=first_sync_runs,
    )
    try:
        from app.services.categorisation import apply_rules_bulk, categorise_others_bg
        from app.services.manual_account_rules import apply_rules as apply_mirror_rules
        from app.services import own_transfer_judge
        from app.services.derived_caches import recompute_derived_caches

        await apply_rules_bulk(user_id, structural=True)
        await categorise_others_bg(user_id)
        await apply_mirror_rules(user_id)
        await own_transfer_judge.after_sync(user_id)
        result = await recompute_derived_caches(
            user_id, new_count=new_count,
            trigger="user" if first_sync_runs else "auto",
            force=bool(first_sync_runs),
        )
        if first_sync_runs and result.get("recomputed") is not True:
            for cid, run in first_sync_runs:
                await fail_first_sync(connections_col, cid, run)
            return ids, new_count
        for cid, run in first_sync_runs:
            await complete_first_sync(connections_col, cid, run)
        # The callback is also a complete sync path. Refresh the stored
        # reading after the final version bump, before considering its push.
        try:
            from app.services.warmup import warm_after_sync
            await warm_after_sync(user_id)
        except Exception:
            logger.exception("post-callback warm failed for %s", user_id)
        return ids, new_count
    except Exception:
        for cid, run in first_sync_runs:
            await fail_first_sync(connections_col, cid, run)
        raise


async def _sync_connection(
    connection_id: str, user_id: Optional[str] = None, from_date: Optional[str] = None,
    *, require_complete: bool = False,
) -> list:
    token = await get_valid_token(connection_id)
    if not token:
        # Dead consent: flag every account on this connection so the
        # existing "needs reconnecting" banner fires (the UI reads status).
        await accounts_col.update_many(
            {"connection_id": connection_id},
            {"$set": {"status": "expired"}},
        )
        if require_complete:
            raise _FirstSyncIncomplete("TrueLayer consent has no valid token")
        return [], 0

    conn_doc = await connections_col.find_one({"_id": connection_id}, {"user_id": 1, "last_synced": 1, "excluded_accounts": 1})
    if not user_id:
        user_id = (conn_doc or {}).get("user_id", "unknown")
    is_initial_sync = not (conn_doc or {}).get("last_synced")
    # Merge connection-level exclusions with the durable user-level list so
    # accounts the user removed stay gone even after a reconnect.
    conn_excluded  = set((conn_doc or {}).get("excluded_accounts") or [])
    user_excluded  = {
        d["account_id"] async for d in
        excluded_accounts_col.find({"user_id": user_id}, {"account_id": 1})
    } if user_id and user_id != "unknown" else set()

    async def _is_excluded(acc_id: str) -> bool:
        if acc_id in conn_excluded:
            return True
        if acc_id in user_excluded:
            if is_initial_sync:
                # Reconnect wins: a brand-new connection is the user explicitly
                # asking for these accounts. TrueLayer account ids are stable
                # across connections, so this user-level row is a stale guard
                # from a dead connection — clear it and sync.
                await excluded_accounts_col.delete_many(
                    {"user_id": user_id, "account_id": acc_id}
                )
                user_excluded.discard(acc_id)
                logger.info(
                    "TrueLayer reconnect-wins: cleared stale user-level exclusion for %s (new connection %s)",
                    acc_id, connection_id,
                )
                return False
            return True
        return False

    identity = await user_identity(user_id) if user_id and user_id != "unknown" else None
    all_new_txns: list = []

    if from_date is None:
        last_synced = (conn_doc or {}).get("last_synced")
        if last_synced and isinstance(last_synced, datetime):
            from_date = (last_synced - timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            from_date = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
    to_date = datetime.now().strftime("%Y-%m-%d")
    headers = {"Authorization": f"Bearer {token}"}
    fetched = []

    async with httpx.AsyncClient(timeout=30) as client:
        accs_r, cards_r, me_r = await asyncio.gather(
            client.get(f"{TRUELAYER_API_URL}/data/v1/accounts", headers=headers),
            client.get(f"{TRUELAYER_API_URL}/data/v1/cards", headers=headers),
            client.get(f"{TRUELAYER_API_URL}/data/v1/me", headers=headers),
        )

        accounts_supported = accs_r.status_code == 200
        cards_supported = cards_r.status_code == 200
        if require_complete:
            accounts_unsupported = _endpoint_not_supported(accs_r)
            cards_unsupported = _endpoint_not_supported(cards_r)
            if (not accounts_supported and not accounts_unsupported) or (not cards_supported and not cards_unsupported):
                raise _FirstSyncIncomplete("TrueLayer account enumeration failed")
            if not (accounts_supported or cards_supported):
                raise _FirstSyncIncomplete("TrueLayer returned no supported account endpoint")

        # Store TrueLayer's own identifiers — webhooks reference credentials_id,
        # not our internal connection id.
        if me_r.status_code == 200:
            me = (me_r.json().get("results") or [{}])[0]
            await connections_col.update_one({"_id": connection_id}, {"$set": {
                "credentials_id":     me.get("credentials_id"),
                "provider":           me.get("provider", {}).get("provider_id") if isinstance(me.get("provider"), dict) else me.get("provider"),
                "consent_expires_at": _parse_iso_utc(me.get("consent_expires_at")),
            }})

        async def _latest_txn_date(account_id: str) -> str:
            latest = await transactions_col.find_one(
                {"account_id": account_id}, sort=[("date", -1)], projection={"date": 1}
            )
            if latest and latest.get("date"):
                # Re-fetch a rolling 7-day overlap, not just from the exact latest
                # date. Monzo card payments (and pot round-ups) pend then settle a
                # few days later carrying their ORIGINAL transaction date; without
                # the overlap the incremental cursor skips them permanently. Upserts
                # are keyed on transaction_id, so re-fetching is idempotent.
                overlap_start = (latest["date"] - timedelta(days=7)).strftime("%Y-%m-%d")
                # Never fetch a narrower window than the caller asked for — a
                # sync-history run passes a 90-day from_date to backfill gaps, and
                # that must win over the recent per-account cursor.
                return min(overlap_start, from_date)
            return from_date

        async def _fetch_txns(url: str, sync_from: str):
            # Some providers (e.g. Halifax) reject history requests that reach
            # back too far with a non-200 instead of truncating. Try the full
            # window first, then fall back to progressively narrower ones so we
            # store as much history as the bank will allow.
            candidates = [sync_from]
            for days in (60, 30, 14, 7):
                d = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
                if d > sync_from and d not in candidates:
                    candidates.append(d)
            resp = None
            for frm in candidates:
                resp = await client.get(url, headers=headers, params={"from": frm, "to": to_date})
                if resp.status_code == 200:
                    break
            return resp

        async def _sync_bank_account(acc: dict):
            account_id = acc["account_id"]
            if await _is_excluded(account_id):
                return None
            sync_from  = await _latest_txn_date(account_id)
            balance    = 0.0
            available  = None
            balance_ok = False
            try:
                br, tr, pr = await asyncio.gather(
                    client.get(f"{TRUELAYER_API_URL}/data/v1/accounts/{account_id}/balance", headers=headers),
                    _fetch_txns(f"{TRUELAYER_API_URL}/data/v1/accounts/{account_id}/transactions", sync_from),
                    client.get(f"{TRUELAYER_API_URL}/data/v1/accounts/{account_id}/transactions/pending", headers=headers),
                )
                if br.status_code == 200:
                    res = br.json().get("results", [])
                    if res:
                        balance    = res[0].get("current", 0.0)
                        available  = res[0].get("available")
                        balance_ok = True
                    elif require_complete:
                        raise _FirstSyncIncomplete("TrueLayer account balance was empty")
                else:
                    logger.warning("Balance fetch failed for account %s: HTTP %s", account_id, br.status_code)
                    if require_complete:
                        raise _FirstSyncIncomplete("TrueLayer account balance failed")
                if tr.status_code == 200:
                    new = await _upsert_transactions(tr.json().get("results", []), account_id, user_id, identity=identity)
                    all_new_txns.extend(new)
                else:
                    logger.warning("Transaction fetch failed for account %s: HTTP %s", account_id, tr.status_code)
                    if require_complete:
                        raise _FirstSyncIncomplete("TrueLayer account transactions failed")
                # Bank-side PENDING transactions (see app/services/
                # pending_transactions.py) — only acted on when the fetch
                # succeeds; a failed fetch must never wipe a genuinely
                # pending set already stored (same "never overwrite a known
                # good value with a failure" rule as the balance fetch above).
                if pr.status_code == 200:
                    pending_rows = [
                        row for row in (_normalise_pending_row(t) for t in pr.json().get("results", []))
                        if row is not None
                    ]
                    await replace_pending_for_account(
                        pending_rows, account_id, user_id, provider="TrueLayer",
                        account_currency=acc.get("currency"),
                    )
                else:
                    logger.warning("Pending transaction fetch failed for account %s: HTTP %s", account_id, pr.status_code)
            except Exception:
                logger.exception("Sync error for account %s", account_id)
                if require_complete:
                    raise
            # Never overwrite a known balance with 0 from a failed fetch
            balance_fields = {"balance": balance, "available": available, "balance_as_of": datetime.now(timezone.utc)} if balance_ok else {}  # naive-ok: persisted UTC instant, not a calendar day
            await accounts_col.update_one({"_id": account_id}, {
                "$set": {
                    "name":        acc.get("display_name", acc.get("account_type", "Account")),
                    "type":        "bank", "subtype": (acc.get("account_type") or "").upper(),
                    **balance_fields,
                    "currency":    acc.get("currency", "GBP"),
                    "provider":    acc.get("provider", {}).get("display_name", "Unknown"),
                    "provider_id": acc.get("provider", {}).get("provider_id"),
                    "status":      "connected",
                    "account_number": (acc.get("account_number") or {}).get("number"),
                    "sort_code":      (acc.get("account_number") or {}).get("sort_code"),
                    "connection_id": connection_id,
                    "updated_at":  datetime.now(),
                },
                "$setOnInsert": {
                    "_id": account_id, "user_id": user_id,
                },
            }, upsert=True)
            return account_id

        async def _sync_card(card: dict):
            card_id   = card["account_id"]
            if await _is_excluded(card_id):
                return None
            sync_from = await _latest_txn_date(card_id)
            balance    = 0.0
            available  = None
            balance_ok = False
            try:
                cbr, ctr = await asyncio.gather(
                    client.get(f"{TRUELAYER_API_URL}/data/v1/cards/{card_id}/balance", headers=headers),
                    _fetch_txns(f"{TRUELAYER_API_URL}/data/v1/cards/{card_id}/transactions", sync_from),
                )
                if cbr.status_code == 200:
                    res = cbr.json().get("results", [])
                    if res:
                        # TrueLayer's card "current" is positive when you owe the
                        # provider, negative when you're in credit (overpaid).
                        # Flip the sign (don't clamp with abs()) so an in-credit
                        # card correctly shows as a positive balance/asset rather
                        # than always looking like debt.
                        balance    = -float(res[0].get("current", 0.0) or 0.0)
                        available  = res[0].get("available")
                        balance_ok = True
                    elif require_complete:
                        raise _FirstSyncIncomplete("TrueLayer card balance was empty")
                else:
                    logger.warning("Balance fetch failed for card %s: HTTP %s", card_id, cbr.status_code)
                    if require_complete:
                        raise _FirstSyncIncomplete("TrueLayer card balance failed")
                if ctr.status_code == 200:
                    new = await _upsert_transactions(ctr.json().get("results", []), card_id, user_id, is_card=True, identity=identity)
                    all_new_txns.extend(new)
                else:
                    logger.warning("Transaction fetch failed for card %s: HTTP %s", card_id, ctr.status_code)
                    if require_complete:
                        raise _FirstSyncIncomplete("TrueLayer card transactions failed")
            except Exception:
                logger.exception("Sync error for card %s", card_id)
                if require_complete:
                    raise
            balance_fields = {"balance": balance, "available": available, "balance_as_of": datetime.now(timezone.utc)} if balance_ok else {}  # naive-ok: persisted UTC instant, not a calendar day
            await accounts_col.update_one({"_id": card_id}, {
                "$set": {
                    "name":        card.get("display_name", card.get("card_type", "Credit Card")),
                    "type":        "credit_card", "subtype": "CREDIT_CARD",
                    **balance_fields,
                    "currency":    card.get("currency", "GBP"),
                    "provider":    card.get("provider", {}).get("display_name", "Unknown"),
                    "provider_id": card.get("provider", {}).get("provider_id"),
                    "status":      "connected",
                    "account_number": card.get("partial_card_number"),
                    "connection_id": connection_id,
                    "sort_code":   None, "updated_at": datetime.now(),
                },
                "$setOnInsert": {
                    "_id": card_id, "user_id": user_id,
                },
            }, upsert=True)
            return card_id

        bank_accs = accs_r.json().get("results", [])  if accs_r.status_code  == 200 else []
        card_accs = cards_r.json().get("results", []) if cards_r.status_code == 200 else []

        results = await asyncio.gather(
            *[_sync_bank_account(a) for a in bank_accs],
            *[_sync_card(c) for c in card_accs],
            return_exceptions=True,
        )
        if require_complete and any(isinstance(r, BaseException) for r in results):
            raise _FirstSyncIncomplete("TrueLayer account fetch did not complete")
        fetched = [r for r in results if isinstance(r, str)]

        await connections_col.update_one(
            {"_id": connection_id},
            {"$set": {"last_synced": datetime.utcnow()}, "$unset": {"last_sync_error": "", "last_sync_error_at": ""}},  # naive-ok: matches last_synced convention
            upsert=True,
        )

        if fetched:
            await accounts_col.update_many(
                {"connection_id": connection_id, "user_id": user_id, "_id": {"$nin": fetched}},
                {"$set": {"status": "expired"}},
            )
            await accounts_col.update_many(
                {"connection_id": connection_id, "user_id": user_id, "_id": {"$in": fetched}},
                {"$set": {"status": "connected"}},
            )

    if all_new_txns and not is_initial_sync and user_id and user_id != "unknown":
        asyncio.create_task(notify_after_sync(user_id, all_new_txns, include_spending_pace=False))

    return fetched, len(all_new_txns)
