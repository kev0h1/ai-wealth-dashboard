"""Category kinds — the single source of truth for what a category *means*.

Historically every consumer hardcoded its own set of "which categories are real
spend". Those sets drifted apart (some omit Income, some add Bills, one excludes
only Transfer) and several of them named categories that do not exist at all
("Health & Beauty", "Hobbies", "Internal Transfer"), so the same transaction
could be spend in one screen and not-spend in another.

This module replaces the guessing with a declared *kind* per category.

Kinds
-----
``discretionary``  Real spend, freely chosen. Cuttable. (Eating Out, Golf)
``commitment``     Real spend, not freely chosen. (Bills, Groceries, Childcare)
``movement``       NOT spend — money moved, not consumed. (Transfer, Savings)
``income``         NOT spend — money arriving. Internal only; never offered as a
                   choice when creating a custom category.

``income`` is deliberately its own kind rather than being folded into
``movement``. Both are non-spend, but they are opposite *directions*, and the
income/analytics paths need to identify inflow specifically. Collapsing them
would make it impossible to ask "is this money coming in?" from the kind map,
and would show "Income" as a movement option in the category picker, which is
wrong. ``is_non_spend()`` covers both, so nothing that only cares about
"exclude from spend" has to know the difference.

Efficiency contract
-------------------
The predicates here are called inside per-transaction loops. They take an
already-fetched kind map as their first argument so that a request does exactly
ONE database read:

    kinds = await get_category_kinds(uid)          # once per request
    spend = [t for t in txns if not is_non_spend(kinds, cat_of(t))]

There is intentionally no convenience helper that takes a ``uid`` and a single
category — that shape invites a database read per transaction.
"""

from __future__ import annotations

import asyncio
import re
import time

from app.db.collections import user_categories_col
from app.services.category_icons import (
    backfill_icon, choose_automatic_icon, normalise_icon_source, normalise_stored_icon,
)

# ── Kinds ────────────────────────────────────────────────────────────────────
DISCRETIONARY = "discretionary"
COMMITMENT    = "commitment"
MOVEMENT      = "movement"
INCOME        = "income"
EXCLUDED      = "excluded"  # G347: explicit user choice, never inferred.

#: Kinds a user may pick when creating a custom category.
USER_SELECTABLE_KINDS = (DISCRETIONARY, COMMITMENT, MOVEMENT, EXCLUDED)

#: Every valid kind, including the internal-only one.
VALID_KINDS = USER_SELECTABLE_KINDS + (INCOME,)

#: Kinds that are NOT real spend.
NON_SPEND_KINDS = frozenset({MOVEMENT, INCOME, EXCLUDED})

#: Fallback for anything unrecognised, and for legacy bare-string categories.
#:
#: ``discretionary`` is the *safe* default, in the specific sense that it is the
#: one that cannot make money disappear. An unknown category defaulted to
#: ``movement`` would be silently dropped from every spend total — under-stating
#: what the user spent and over-stating what they can safely spend, which is the
#: dangerous direction to be wrong in. Defaulted to ``discretionary`` it is
#: counted as real, cuttable spend: visible, and at worst slightly pessimistic.
#: It also matches today's behaviour exactly — a custom category currently
#: appears in no exclusion set anywhere, so it already counts as ordinary spend.
DEFAULT_KIND = DISCRETIONARY

# ── Built-in seed table ──────────────────────────────────────────────────────
#: Kind for each of the 22 built-in categories. Insertion order is the display
#: order and is the source of ``BUILTIN_CATEGORIES``.
#:
#: Seeded to reproduce today's behaviour exactly, with two deliberate
#: exceptions: Health and Beauty are discretionary, recovering the intent of
#: the dead "Health & Beauty" entry in ``behaviour.py:_DISCRETIONARY``; and
#: Mortgage / Car finance (G39, 2026-09-11) give the two biggest debt-servicing
#: payments a category home of their own — before this they had no reliable
#: category at all and landed in Bills or Other depending on how the bank
#: labelled them (see app.routers.savings_insights's mortgage/car_finance
#: insights, which detected the payment by merchant but had nowhere honest to
#: send the user). Both are COMMITMENT, not MOVEMENT: a mortgage or car
#: finance payment is partly principal and partly interest, but the user
#: doesn't choose whether to make it this period the way they choose whether
#: to eat out — it is real, non-discretionary spend, exactly like Bills. Kind
#: is deliberately not split principal-vs-interest (the bank feed doesn't
#: carry that split); the whole payment counts as spend, which is the
#: conservative (under- rather than over-stating Safe-to-Spend) reading.
#:
#: G280 (Kevin, 2026-10-17): Rent is a new built-in COMMITMENT; Cash, Charity,
#: Other and Subscriptions are DISCRETIONARY (Free). Fixed = Bills, Mortgage,
#: Rent, Car finance, Groceries, Transport, Software (plus detected loan
#: repayments). Free = Eating Out, Entertainment, Shopping, Subscriptions,
#: Health, Beauty, Travel, Cash, Charity, Other. Moved = Savings, Investment,
#: Debt, Transfer. A built-in's kind is fixed here: a same-named custom entry
#: never overrides it (see ``get_category_kinds``).
BUILTIN_CATEGORY_KINDS: dict[str, str] = {
    "Groceries":     COMMITMENT,
    "Eating Out":    DISCRETIONARY,
    "Transport":     COMMITMENT,
    "Entertainment": DISCRETIONARY,
    "Shopping":      DISCRETIONARY,
    "Bills":         COMMITMENT,
    "Mortgage":      COMMITMENT,
    "Rent":          COMMITMENT,      # G280, 2026-10-17
    "Car finance":   COMMITMENT,
    "Subscriptions": DISCRETIONARY,
    "Health":        DISCRETIONARY,   # behaviour change — see module docs/report
    "Beauty":        DISCRETIONARY,   # behaviour change — see module docs/report
    "Travel":        DISCRETIONARY,
    "Software":      COMMITMENT,
    "Savings":       MOVEMENT,
    "Investment":    MOVEMENT,
    "Debt":          MOVEMENT,
    "Transfer":      MOVEMENT,
    "Loan proceeds": MOVEMENT,        # G532: borrowed cash received, financing not income
    "Income":        INCOME,
    "Cash":          DISCRETIONARY,   # G280: Kevin's reclassification, 2026-10-17
    "Charity":       DISCRETIONARY,   # G280
    "Other":         DISCRETIONARY,   # G280
}

#: G532: a confirmed loan drawdown credited to a current account. A MOVEMENT kind
#: (never spend, never income) that is deliberately NOT "Transfer": it is borrowed
#: cash arriving from outside, not a move between the user's own accounts.
LOAN_PROCEEDS_CATEGORY = "Loan proceeds"

#: G532: credit categories that are never income evidence (recurring income and
#: salary detection, income suggestions): own-account moves and borrowed cash.
NOT_INCOME_CREDIT_CATEGORIES = frozenset({"Transfer", LOAN_PROCEEDS_CATEGORY})

#: G266: the built-in category a recurring credit card repayment lands in.
DEBT_CATEGORY = "Debt"


def is_card_repayment(
    category: str | None,
    *,
    source_is_credit_card: bool = False,
    dest_account_id: str | None = None,
    card_dest_account_id: str | None = None,
) -> bool:
    """True when a recurring MOVEMENT-kind debit is a credit card repayment.

    A missed repayment carries fees and interest, so for COVERAGE it is a
    payment at risk, unlike an own-account move (savings top-up, pot
    transfer) which may simply stay put. It keeps ``kind == "movement"`` so
    every spend and pooled Safe-to-Spend consumer still excludes it; this
    flag only changes the coverage verdict.

    Rule: a learned card destination (``card_dest_account_id``) always
    qualifies; otherwise category "Debt" qualifies unless the series has a
    learned own-account destination (``dest_account_id``), which makes it a
    transfer. A debit leaving a credit card is never a repayment.
    """
    if source_is_credit_card:
        return False
    if card_dest_account_id:
        return True
    return category == DEBT_CATEGORY and not dest_account_id


#: Display-ordered built-in names. Single source of truth for the router.
# G358: manual categories that are a "not sure" bucket rather than a specific
# choice. A row hand-filed to one of these (or to "") must not block a rule:
# the user's SPECIFIC manual category always wins, a generic one does not.
GENERIC_MANUAL_CATEGORIES = ("Other", "Uncategorised")

BUILTIN_CATEGORIES = list(BUILTIN_CATEGORY_KINDS)

#: Names that some backend code paths recognise and others do not. Creating one
#: of these as a custom category produces partial recognition — the same
#: category counted as spend in one screen and excluded in another, i.e. two
#: different totals for the same name. Rejected at creation time.
RESERVED_NAMES = (
    "Internal Transfer",     # behaviour.py / cycle_story.py transfer checks
    "Loan Payment",          # behaviour.py:_NON_SPEND_CATEGORIES
    "Credit Card Payment",   # behaviour.py:_NON_SPEND_CATEGORIES
    "Hobbies",               # behaviour.py:_DISCRETIONARY
    "Health & Beauty",       # behaviour.py:_DISCRETIONARY
    "Sports & Fitness",      # behaviour.py:_DISCRETIONARY
    "Utilities",             # challenges.py:CHALLENGE_EXCL
    "Gambling",              # behaviour.py:_GAMBLING_CATEGORIES
)


# ── Name normalisation ───────────────────────────────────────────────────────
_WS = re.compile(r"\s+")


def normalise_name(name: str) -> str:
    """Fold a category name for comparison: casefold + collapse whitespace.

    ``"  gRoCeries "`` and ``"Groceries"`` compare equal, so a user cannot
    create a shadow category that looks identical to a built-in but is treated
    as a separate, unrecognised one. Used for comparison ONLY — the user's
    original casing is what gets stored.
    """
    return _WS.sub(" ", (name or "").strip()).casefold()


def clean_name(name: str) -> str:
    """Tidy a name for storage: trim ends, collapse internal runs of whitespace.

    Casing is preserved exactly as the user typed it.
    """
    return _WS.sub(" ", (name or "").strip())


_BUILTIN_NORMS  = {normalise_name(n): n for n in BUILTIN_CATEGORIES}
_RESERVED_NORMS = {normalise_name(n): n for n in RESERVED_NAMES}


def builtin_conflict(name: str) -> str | None:
    """Return the built-in this name collides with, ignoring case/whitespace."""
    return _BUILTIN_NORMS.get(normalise_name(name))


def reserved_conflict(name: str) -> str | None:
    """Return the reserved ghost name this collides with, if any."""
    return _RESERVED_NORMS.get(normalise_name(name))


def coerce_kind(kind: str | None, *, allow_internal: bool = False) -> str | None:
    """Normalise a kind string, or return None if it is not valid."""
    k = (kind or "").strip().casefold()
    allowed = VALID_KINDS if allow_internal else USER_SELECTABLE_KINDS
    return k if k in allowed else None


# ── Stored-document parsing (backwards compatible) ───────────────────────────
def parse_stored_categories(doc: dict | None) -> list[dict]:
    """Read a ``user_categories`` document under EITHER schema.

    Modern:  ``categories: [{"name": "Golf", "kind": "discretionary"}]``
    Legacy:  ``categories: ["Golf"]``

    A legacy bare string is read as ``DEFAULT_KIND`` (discretionary), which is
    what those categories effectively are today. Malformed entries are skipped
    rather than raising, so one bad row cannot take out the endpoint.

    Returns a list of ``{"name": str, "kind": str}`` with duplicates (by
    normalised name) collapsed, first occurrence winning.
    """
    raw = (doc or {}).get("categories") or []
    if not isinstance(raw, list):
        # A malformed document (e.g. `categories` stored as a bare string or a
        # dict) would otherwise be iterated character-by-character or
        # key-by-key, silently producing garbage per-character "categories".
        # Treat the whole container as empty rather than propagate that —
        # one bad row (or, here, a bad container) cannot take out the endpoint.
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for entry in raw:
        if isinstance(entry, str):
            name, kind = entry, DEFAULT_KIND
        elif isinstance(entry, dict):
            name = entry.get("name")
            kind = coerce_kind(entry.get("kind") if isinstance(entry.get("kind"), str) else None, allow_internal=True) or DEFAULT_KIND
        else:
            continue
        if not isinstance(name, str):
            continue
        name = clean_name(name)
        if not name:
            continue
        norm = normalise_name(name)
        if norm in seen:
            continue
        seen.add(norm)
        parsed = {"name": name, "kind": kind}
        if isinstance(entry, dict) and isinstance(entry.get("default_kind"), str) and (original := coerce_kind(entry["default_kind"], allow_internal=True)):
            parsed["default_kind"] = original
        if isinstance(entry, dict) and (icon_key := normalise_stored_icon(entry.get("icon_key"))):
            parsed["icon_key"] = icon_key
            # A valid key with an absent/invalid source is legacy automatic
            # data, never an implicit user decision.
            parsed["icon_source"] = normalise_icon_source(entry.get("icon_source")) or "auto"
        out.append(parsed)
    return out


def custom_categories(doc: dict | None) -> list[dict]:
    """User's custom categories: stored entries minus any built-in collisions.

    Mirrors the historic ``_clean_custom`` filter (a legacy document may contain
    a name that later became a built-in, e.g. "Charity"), but now collision
    detection is case/whitespace insensitive too.
    """
    return [c for c in parse_stored_categories(doc) if not builtin_conflict(c["name"])]


# ── The kind map ─────────────────────────────────────────────────────────────
class CategoryKinds(dict):
    """``dict[str, str]`` of category name -> kind, with tolerant lookup.

    Behaves as a plain dict (JSON-serialisable, iterable, ``.get()`` works), but
    also carries a pre-built normalised index so ``kind_of`` can resolve a
    transaction whose stored category drifted in case or spacing without paying
    for a scan per lookup.

    Treat as read-only: the normalised index is built once at construction.
    """

    def __init__(self, mapping: dict[str, str] | None = None):
        super().__init__(mapping or {})
        self._norm = {normalise_name(k): v for k, v in self.items()}

    def kind_of(self, category: str | None) -> str:
        if not category:
            return DEFAULT_KIND
        kind = self.get(category)
        if kind is not None:
            return kind
        return self._norm.get(normalise_name(category), DEFAULT_KIND)


async def get_category_kinds(uid: str) -> CategoryKinds:
    """Built-in kinds merged with this user's custom category kinds.

    ONE database read. Call once per request and pass the result into the
    predicates below; never call this inside a per-transaction loop.

    Built-ins win over a same-named custom entry, so a legacy collision cannot
    reassign the meaning of a built-in category.
    """
    doc = await user_categories_col.find_one({"user_id": uid})
    kinds = dict(BUILTIN_CATEGORY_KINDS)
    for entry in custom_categories(doc):
        kinds[entry["name"]] = entry["kind"]
    return CategoryKinds(kinds)


def _stem(norm: str) -> str:
    return norm[:-1] if len(norm) > 3 and norm.endswith("s") else norm


def resolve_category_name(names, text: str | None) -> str | None:
    """Canonical category name for free text, or None. Pure, no I/O.

    G243: how a name a person typed ("padel", "eating out", "Groceries ")
    is matched to a category the user actually has, built-in or custom. The
    stored casing wins. Exact match after `normalise_name` first, then a
    trailing-s tolerant match ("golfs" never matters, "subscription" finds
    "Subscriptions"). Never a substring match: "Golf" must not resolve a
    merchant called "Golf Club Bar".
    """
    norm = normalise_name(text or "")
    if not norm:
        return None
    names = list(names)
    for name in names:
        if normalise_name(name) == norm:
            return name
    stem = _stem(norm)
    for name in names:
        if _stem(normalise_name(name)) == stem:
            return name
    return None


# ── Predicates (kind map first — the efficient shape) ────────────────────────
def kind_of(kind_map: dict[str, str], category: str | None) -> str:
    """Kind for ``category``, falling back to ``DEFAULT_KIND`` if unknown."""
    if isinstance(kind_map, CategoryKinds):
        return kind_map.kind_of(category)
    if not category:
        return DEFAULT_KIND
    return kind_map.get(category, DEFAULT_KIND)


def is_non_spend(kind_map: dict[str, str], category: str | None) -> bool:
    """True if this category is not real spend (movement or income)."""
    return kind_of(kind_map, category) in NON_SPEND_KINDS


def is_spend(kind_map: dict[str, str], category: str | None) -> bool:
    """True if this category is real spend (discretionary or commitment)."""
    return not is_non_spend(kind_map, category)


def is_discretionary(kind_map: dict[str, str], category: str | None) -> bool:
    """True if this category is real spend the user freely chose."""
    return kind_of(kind_map, category) == DISCRETIONARY


def is_commitment(kind_map: dict[str, str], category: str | None) -> bool:
    """True if this category is real spend the user did not freely choose."""
    return kind_of(kind_map, category) == COMMITMENT


def is_income(kind_map: dict[str, str], category: str | None) -> bool:
    """True if this category represents money arriving."""
    return kind_of(kind_map, category) == INCOME


# ── Migration ────────────────────────────────────────────────────────────────
async def migrate_category_kinds() -> dict:
    """Upgrade legacy ``categories: [str]`` documents to ``[{name, kind}]``.

    Idempotent and cheap to re-run: the query only matches documents that still
    contain a bare string, so once migrated this is a no-op index scan.

    A legacy bare string becomes ``DEFAULT_KIND`` (discretionary) — exactly how
    it behaves today — except where the name matches a built-in, in which case
    it takes the built-in's kind so a legacy collision cannot silently disagree
    with the seed table.
    """
    scanned = upgraded = entries = 0
    cursor = user_categories_col.find({"categories": {"$elemMatch": {"$type": "string"}}})
    async for initial in cursor:
        doc = initial
        for _ in range(5):
            raw = doc.get("categories")
            if not isinstance(raw, list) or not any(isinstance(entry, str) for entry in raw):
                break
            parsed = parse_stored_categories(doc)
            raw_objects = {
                normalise_name(clean_name(entry.get("name", ""))): dict(entry)
                for entry in raw if isinstance(entry, dict) and isinstance(entry.get("name"), str)
            }
            new_list = []
            for entry in parsed:
                builtin = builtin_conflict(entry["name"])
                kind = BUILTIN_CATEGORY_KINDS[builtin] if builtin else entry["kind"]
                item = dict(raw_objects.get(normalise_name(entry["name"]), {}))
                item.update({"name": entry["name"], "kind": kind})
                item.pop("icon_key", None)
                item.pop("icon_source", None)
                if entry.get("default_kind"):
                    item["default_kind"] = entry["default_kind"]
                if entry.get("icon_key"):
                    item["icon_key"] = entry["icon_key"]
                    item["icon_source"] = entry.get("icon_source") or "auto"
                new_list.append(item)
            scanned += 1
            result = await user_categories_col.update_one(
                {"_id": doc["_id"], "categories": raw}, {"$set": {"categories": new_list}}
            )
            if result.modified_count:
                upgraded += 1
                entries += len(new_list)
                break
            doc = await user_categories_col.find_one({"_id": doc["_id"]})
            if doc is None:
                break
    return {"scanned": scanned, "upgraded": upgraded, "entries_converted": entries}


async def migrate_category_icons() -> dict:
    """Backfill icon fields with a bounded selector and raw-array CAS.

    Preserve each original array entry and every unrelated field, including
    names, kinds, duplicates and malformed legacy data. GET remains read-only.
    Historic unmatched names share six seconds of serial model selection per
    run. Every remaining unmatched record receives the neutral bundled tag.
    """
    scanned = upgraded = entries = 0
    selection_deadline = time.monotonic() + 6.0
    cursor = user_categories_col.find({"categories": {"$exists": True}})
    async for initial in cursor:
        doc = initial
        for _ in range(5):
            raw = doc.get("categories")
            if not isinstance(raw, list):
                break
            stored = []
            backfilled = 0
            for original in raw:
                # The legacy kind migration runs first at startup. If called
                # separately, keep this an appearance-only migration.
                if not isinstance(original, dict):
                    stored.append(original)
                    continue
                parsed = parse_stored_categories({"categories": [original]})
                if not parsed or builtin_conflict(parsed[0]["name"]):
                    stored.append(original)
                    continue
                category = parsed[0]
                item = dict(original)
                key = normalise_stored_icon(original.get("icon_key"))
                if key is None:
                    key = backfill_icon(category["name"], category["kind"])
                    remaining = selection_deadline - time.monotonic()
                    uid = doc.get("user_id")
                    if key == backfill_icon("", None) and remaining > 0 and isinstance(uid, str) and uid:
                        try:
                            key = await asyncio.wait_for(
                                choose_automatic_icon(category["name"], category["kind"], uid),
                                timeout=remaining,
                            )
                        except Exception:
                            key = backfill_icon("", None)
                    backfilled += 1
                item["icon_key"] = key
                item["icon_source"] = normalise_icon_source(original.get("icon_source")) or "auto"
                stored.append(item)
            if raw == stored:
                break
            scanned += 1
            result = await user_categories_col.update_one(
                {"_id": doc["_id"], "categories": raw}, {"$set": {"categories": stored}}
            )
            if result.modified_count:
                upgraded += 1
                entries += backfilled
                break
            doc = await user_categories_col.find_one({"_id": doc["_id"]})
            if doc is None:
                break
    return {"scanned": scanned, "upgraded": upgraded, "entries_backfilled": entries}
