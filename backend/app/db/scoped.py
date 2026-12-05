"""F40: request-scoped collection views for the MCP connector.

Inside a /mcp tools/call the connector sets a context variable holding the
ids of accounts whose AIS consent is withdrawn, expired or lapsed (see
`app.services.mcp_consent`). The collection classes here read that variable:

- `AccountScopedCollection` hides documents belonging to those accounts
  (`field` is `_id` for account collections, `account_id` for transaction
  collections). Documents with no such field (user-entered data) always show.
- `DerivedCacheCollection` stands for a stored summary built from ALL of a
  user's data: while any account is ended it reads as empty and swallows
  writes, so a stale summary is never served and a recompute that omits the
  ended account never lands in the cache the app's own screens read.

With the variable unset (every non-MCP request, the worker, the tests that
do not opt in) every method falls straight through to Motor, unchanged.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
from pymongo.results import DeleteResult, InsertOneResult, UpdateResult

_ENDED: ContextVar = ContextVar("mcp_ended_account_ids", default=None)
# A204: set True (see `include_duplicates`) by the few callers that must see
# rows marked `duplicate_of`: ingest bookkeeping, the clean-up script, ops inspect.
_SHOW_DUPLICATES: ContextVar = ContextVar("txn_show_duplicates", default=False)


def set_ended(ids):
    """Activate the scope for the current context; returns the reset token."""
    return _ENDED.set(frozenset(str(i) for i in ids))


def reset_ended(token) -> None:
    _ENDED.reset(token)


def ended_in_scope() -> frozenset:
    """Ended account ids for this context (empty outside the connector)."""
    return _ENDED.get() or frozenset()


def _id_forms(ids) -> list:
    out: list = []
    for i in ids:
        out.append(i)
        try:
            out.append(ObjectId(i))
        except Exception:
            pass
    return out


def _as_filter(f):
    if f is None:
        return {}
    return f if isinstance(f, dict) else {"_id": f}


class AccountScopedCollection(AsyncIOMotorCollection):
    def __init__(self, database, name, *, field: str, **kw):
        super().__init__(database, name, **kw)
        self._scope_field = field

    def _scoped(self, f):
        ended = ended_in_scope()
        if not ended:
            return f
        return {"$and": [_as_filter(f), {self._scope_field: {"$nin": _id_forms(ended)}}]}

    def find(self, *args, **kwargs):
        if ended_in_scope():
            args = (self._scoped(args[0] if args else kwargs.pop("filter", None)),) + tuple(args[1:])
        return super().find(*args, **kwargs)

    async def find_one(self, *args, **kwargs):
        if ended_in_scope():
            args = (self._scoped(args[0] if args else kwargs.pop("filter", None)),) + tuple(args[1:])
        return await super().find_one(*args, **kwargs)

    async def count_documents(self, filter, *args, **kwargs):
        return await super().count_documents(self._scoped(filter), *args, **kwargs)

    async def distinct(self, key, filter=None, *args, **kwargs):
        return await super().distinct(key, self._scoped(filter) if ended_in_scope() else filter, *args, **kwargs)

    def aggregate(self, pipeline, *args, **kwargs):
        ended = ended_in_scope()
        if ended:
            pipeline = [{"$match": {self._scope_field: {"$nin": _id_forms(ended)}}}, *pipeline]
        return super().aggregate(pipeline, *args, **kwargs)


_NOT_DUPLICATE = {"duplicate_of": {"$exists": False}}


@contextmanager
def include_duplicates():
    """A204: let reads on the transactions collection see rows marked
    `duplicate_of` for the duration of the block."""
    token = _SHOW_DUPLICATES.set(True)
    try:
        yield
    finally:
        _SHOW_DUPLICATES.reset(token)


class DedupedTransactionsCollection(AccountScopedCollection):
    """A204: the one read-side guard for duplicate transactions. Every read
    (find, find_one, count_documents, distinct, aggregate) on this collection
    excludes rows carrying `duplicate_of` (a row the clean-up script or ingest
    identified as the same bank transaction as an older, kept row), so no
    reader (spend verdict, income, money shape, overspending, Upcoming, Left
    to spend, MCP) has to remember to filter. Writes are untouched. Callers
    that must see them wrap the read in `include_duplicates()`."""

    @staticmethod
    def _live(f):
        if _SHOW_DUPLICATES.get():
            return f
        base = _as_filter(f)
        return dict(_NOT_DUPLICATE) if not base else {"$and": [base, dict(_NOT_DUPLICATE)]}

    def find(self, *args, **kwargs):
        args = (self._live(args[0] if args else kwargs.pop("filter", None)),) + tuple(args[1:])
        return super().find(*args, **kwargs)

    async def find_one(self, *args, **kwargs):
        args = (self._live(args[0] if args else kwargs.pop("filter", None)),) + tuple(args[1:])
        return await super().find_one(*args, **kwargs)

    async def count_documents(self, filter, *args, **kwargs):
        return await super().count_documents(self._live(filter), *args, **kwargs)

    async def distinct(self, key, filter=None, *args, **kwargs):
        return await super().distinct(key, self._live(filter), *args, **kwargs)

    def aggregate(self, pipeline, *args, **kwargs):
        if not _SHOW_DUPLICATES.get():
            pipeline = [{"$match": dict(_NOT_DUPLICATE)}, *pipeline]
        return super().aggregate(pipeline, *args, **kwargs)


_NOTHING = {"_id": {"$in": []}}


class DerivedCacheCollection(AsyncIOMotorCollection):
    """Stored summary: empty and write-less while the connector scope has an ended account."""

    def find(self, *args, **kwargs):
        if ended_in_scope():
            return super().find(_NOTHING)
        return super().find(*args, **kwargs)

    async def find_one(self, *args, **kwargs):
        if ended_in_scope():
            return None
        return await super().find_one(*args, **kwargs)

    async def count_documents(self, filter, *args, **kwargs):
        if ended_in_scope():
            return 0
        return await super().count_documents(filter, *args, **kwargs)

    async def update_one(self, *args, **kwargs):
        if ended_in_scope():
            return UpdateResult({"n": 0, "nModified": 0}, True)
        return await super().update_one(*args, **kwargs)

    async def update_many(self, *args, **kwargs):
        if ended_in_scope():
            return UpdateResult({"n": 0, "nModified": 0}, True)
        return await super().update_many(*args, **kwargs)

    async def replace_one(self, *args, **kwargs):
        if ended_in_scope():
            return UpdateResult({"n": 0, "nModified": 0}, True)
        return await super().replace_one(*args, **kwargs)

    async def insert_one(self, *args, **kwargs):
        if ended_in_scope():
            return InsertOneResult(None, True)
        return await super().insert_one(*args, **kwargs)

    async def delete_one(self, *args, **kwargs):
        if ended_in_scope():
            return DeleteResult({"n": 0}, True)
        return await super().delete_one(*args, **kwargs)

    async def delete_many(self, *args, **kwargs):
        if ended_in_scope():
            return DeleteResult({"n": 0}, True)
        return await super().delete_many(*args, **kwargs)

    async def find_one_and_update(self, *args, **kwargs):
        if ended_in_scope():
            return None
        return await super().find_one_and_update(*args, **kwargs)


# Blobs stored on the cashflow cache doc that aggregate over ALL of a user's
# accounts (6h monthly figures, spend baselines, shape profiles). Recomputed
# from the scoped transaction view instead while an account is ended.
_CASHFLOW_ALL_ACCOUNT_BLOBS = ("monthly_cf", "total_baselines", "shape_profiles")


class CashflowCacheCollection(DerivedCacheCollection):
    """The cashflow cache doc is read for per-account lists (recurring series,
    BNPL, income) and for all-account blobs. Inside the connector scope a read
    returns the doc with those blobs removed and every list of per-account
    entries filtered to accounts that are not ended; writes are swallowed (as
    in DerivedCacheCollection) so nothing computed without an ended account
    reaches the app's own screens. `find` stays unscoped (id listing only)."""

    def find(self, *args, **kwargs):
        return AsyncIOMotorCollection.find(self, *args, **kwargs)

    async def count_documents(self, filter, *args, **kwargs):
        return await AsyncIOMotorCollection.count_documents(self, filter, *args, **kwargs)

    async def find_one(self, *args, **kwargs):
        doc = await AsyncIOMotorCollection.find_one(self, *args, **kwargs)
        ended = ended_in_scope()
        if not ended or not isinstance(doc, dict):
            return doc
        doc = dict(doc)
        for key in _CASHFLOW_ALL_ACCOUNT_BLOBS:
            doc.pop(key, None)
        for key, value in list(doc.items()):
            if isinstance(value, list) and any(isinstance(i, dict) and "account_id" in i for i in value):
                doc[key] = [
                    i for i in value
                    if not (isinstance(i, dict) and str(i.get("account_id") or "") in ended)
                ]
        return doc
