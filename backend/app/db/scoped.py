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
from contextvars import ContextVar

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
from pymongo.results import DeleteResult, InsertOneResult, UpdateResult

_ENDED: ContextVar = ContextVar("mcp_ended_account_ids", default=None)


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
