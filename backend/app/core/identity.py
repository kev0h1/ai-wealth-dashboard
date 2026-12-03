"""Single identity-resolution path shared by every sign-in handler.

Phase 1 (shipped) let an authenticated user explicitly link an Apple
identity (keyed on the token's stable `sub`) to their existing account via
POST /auth/identities/apple, so a Hide My Email relay address resolves to
the account that linked it instead of looking like a stranger. Phase 2
generalises that idea into one resolver used by ALL four sign-in handlers
(Google native, Apple native, Google mobile callback, Google web callback):

    a. Apple explicit link.  If this is an Apple sign-in and the token's
       `sub` is already linked (`linked_identities_col` doc `apple:{sub}`),
       the linked account wins outright — this reproduces apple_native()'s
       original "resolve through the link before the fresh-claim check"
       behaviour, so linking already proved that account owns this Apple
       identity and the email-alias map is not consulted at all for this
       path.
    b. Email alias.  Otherwise, look up whichever spelling of this email
       first signed in (`linked_identities_col` doc `email:{gmail_key}`,
       Gmail dot-insensitive). If none exists yet, the candidate is simply
       the verified email itself, lowercased.
    c. Allow list.  `resolve_allowed_signup()` gets the final say on
       spelling: if the candidate (or a Gmail-key match of it) is on
       the account owner, or invited via the in-app allow list (D5, A174,
       see app.core.allowlist), that spelling wins over anything the alias map
       produced.
    d. Gate.  Proceed if the candidate is allow-listed OR OPEN_SIGNUP is on;
       otherwise refuse (masked warning, caller turns this into its usual
       403 / redirect / poll-error shape).
    e. Persist.  On success, record the email alias (first-seen spelling
       only, never overwritten) and, for Apple sign-ins, an automatic
       `apple:{sub}` link (marked `auto: True` so a later EXPLICIT link via
       POST /auth/identities/apple is allowed to re-point it).

Every call site passes only the email its own provider verified for THIS
sign-in (Google's tokeninfo/userinfo response, or the Apple identity
token's own `email` claim) — never anything client-supplied and
unverified. So the email-alias lookup in step (b) can never let a relay
address (or spoofed email) alias itself onto an account it doesn't belong
to: the alias key is always derived from a value the provider itself just
vouched for.
"""
import logging
from datetime import datetime, timezone

from app.core.allowlist import resolve_allowed_signup
from app.core.config import _gmail_key, is_signup_open, mask_email
from app.db.collections import (
    accounts_col,
    connections_col,
    linked_identities_col,
    manual_accounts_col,
    preferences_col,
    statement_accounts_col,
    user_profiles_col,
)

# Apple call sites pass distinct provider labels ("apple-native"); the link
# lookup and the auto-link write both need to recognise "this is an Apple
# sign-in", so check by prefix rather than an exact "apple" match.
_APPLE_PREFIX = "apple"

# G501: what a brand-new sign-up has pinned to Home. The read-side fallback in
# routers/preferences.py stays "period_compare", so every existing user (no
# saved value) is unchanged; only a genuinely new account is seeded with this.
NEW_SIGNUP_HOME_PINNED_WIDGET = "category_pie"


async def _has_prior_footprint(uid: str) -> bool:
    """True when this account already has any stored record, so it is not new."""
    if await preferences_col.find_one({"user_id": uid}, {"_id": 1}):
        return True
    if await user_profiles_col.find_one({"_id": uid}, {"_id": 1}):
        return True
    for col in (connections_col, accounts_col, manual_accounts_col, statement_accounts_col):
        if await col.find_one({"user_id": uid}, {"_id": 1}):
            return True
    return False


async def _seed_new_signup_defaults(uid: str) -> None:
    """G501: stamp the new-sign-up Home chart default on a brand-new account.
    Runs only when the sign-in just created the first-seen email alias AND the
    account has no stored record of any kind. $setOnInsert plus the upsert means
    it can never overwrite an existing preferences document. Never blocks a
    sign-in."""
    try:
        if await _has_prior_footprint(uid):
            return
        await preferences_col.update_one(
            {"user_id": uid},
            {"$setOnInsert": {"user_id": uid, "home_pinned_widget": NEW_SIGNUP_HOME_PINNED_WIDGET}},
            upsert=True,
        )
    except Exception as exc:
        logging.info("New sign-up defaults not stored (%s)", type(exc).__name__)


async def resolve_signin_email(
    provider: str,
    verified_email: str,
    *,
    subject: str | None = None,
    relay: bool = False,
) -> str | None:
    """Resolve a provider's verified email to the account email to sign in
    as, or None if the sign-in should be refused.

    `provider` is a short label used only for logging (e.g. "google-native",
    "apple-native", "google-mobile", "google-web") — see the module
    docstring for the resolution order.
    """
    # C43: no Google/Apple sign-in may ever resolve to the demo identity.
    from app.core.demo import is_demo_user
    if is_demo_user(verified_email):
        logging.warning("Sign-in refused: provider=%s tried the demo identity", provider)
        return None

    is_apple = provider.startswith(_APPLE_PREFIX) and bool(subject)
    candidate: str | None = None
    via_explicit_link = False

    if is_apple:
        link = await linked_identities_col.find_one({"_id": f"apple:{subject}"})
        if link:
            candidate = link["user_id"]
            via_explicit_link = True

    if candidate is None:
        # Alias lookup only ever runs against the email THIS provider just
        # verified for THIS sign-in (see module docstring) — there is no
        # code path where an attacker-supplied "verified_email" differs
        # from what the provider actually verified, so this can't be used
        # to alias a relay address onto someone else's account.
        key = _gmail_key(verified_email)
        alias = await linked_identities_col.find_one({"_id": f"email:{key}"})
        candidate = alias["user_id"] if alias else verified_email.lower()

    allowed = await resolve_allowed_signup(candidate)
    if allowed:
        candidate = allowed

    if is_demo_user(candidate):  # C43: also via an alias or an Apple link
        logging.warning("Sign-in refused: provider=%s resolved to the demo identity", provider)
        return None

    if not allowed:
        from app.services import runtime_settings
        await runtime_settings.ensure_fresh()   # E10: OPEN_SIGNUP is owner-editable
    if not (allowed or is_signup_open()):
        warn_provider = "apple-native-linked" if via_explicit_link else provider
        logging.warning(
            "Sign-in refused by allow list: provider=%s email=%s relay=%s",
            warn_provider, mask_email(candidate), relay,
        )
        return None

    # Record the first-seen spelling of this email as the alias for future
    # sign-ins — never overwrite an existing one, so the account a person
    # first signed in with stays authoritative even if a later sign-in uses
    # a dot-variant spelling.
    key = _gmail_key(verified_email)
    if not await linked_identities_col.find_one({"_id": f"email:{key}"}):
        await linked_identities_col.update_one(
            {"_id": f"email:{key}"},
            {"$set": {
                "_id": f"email:{key}",
                "provider": "email",
                "subject": key,
                "user_id": candidate,
                "linked_at": datetime.now(timezone.utc),
            }},
            upsert=True,
        )
        await _seed_new_signup_defaults(candidate)

    # Auto-link this Apple subject to the resolved account, whether that
    # account is brand new or existing, so a later explicit link (POST
    # /auth/identities/apple) has something it's allowed to re-point.
    if is_apple and not await linked_identities_col.find_one({"_id": f"apple:{subject}"}):
        await linked_identities_col.update_one(
            {"_id": f"apple:{subject}"},
            {"$set": {
                "_id": f"apple:{subject}",
                "provider": "apple",
                "subject": subject,
                "user_id": candidate,
                "email_at_link": verified_email.lower(),
                "relay": relay,
                "auto": True,
                "linked_at": datetime.now(timezone.utc),
            }},
            upsert=True,
        )

    return candidate


async def email_signin_permitted(verified_email: str) -> bool:
    """A197: read-only twin of resolve_signin_email's refusal rules, used before
    an emailed code is sent so a person who may not sign up is never mailed.
    Writes nothing (no alias, no defaults). resolve_signin_email stays the gate
    that actually mints access, so this only decides whether to send."""
    from app.core.demo import is_demo_user
    if is_demo_user(verified_email):
        return False
    alias = await linked_identities_col.find_one({"_id": f"email:{_gmail_key(verified_email)}"})
    candidate = alias["user_id"] if alias else verified_email.lower()
    allowed = await resolve_allowed_signup(candidate)
    if allowed:
        candidate = allowed
    if is_demo_user(candidate):
        return False
    if allowed:
        return True
    from app.services import runtime_settings
    await runtime_settings.ensure_fresh()
    return bool(is_signup_open())


NAME_MAX = 40  # matches the onboarding inputs' maxLength


def _name_str(value: object) -> str:
    """Provider claims are untrusted JSON: only a string is ever a name."""
    return value.strip() if isinstance(value, str) else ""


def split_full_name(full_name: object) -> tuple[str, str]:
    """Split a single display name into (given, family): first word, then the rest."""
    parts = _name_str(full_name).split()
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


async def capture_signin_name(email: str, given_name: object, family_name: object) -> None:
    """G482: remember the name the sign-in provider shared, so onboarding can
    pre-fill it. Apple shares its name only on the very first authorisation,
    so it has to be stored then. Stored once and never overwritten (one atomic
    update filtered on the field not existing), and never touches
    profile.full_name (the name the user typed themselves). Nothing is stored
    when the provider shared no name, non-string values are ignored, and a
    failure here must never block a sign-in."""
    try:
        given = _name_str(given_name)[:NAME_MAX]
        family = _name_str(family_name)[:NAME_MAX]
        if not isinstance(email, str) or not email or not (given or family):
            return
        await user_profiles_col.update_one(
            {"_id": email, "signin_name": {"$exists": False}},
            {
                "$set": {"signin_name": {"given": given, "family": family}},
                "$setOnInsert": {"onboarding_complete": False},
            },
            upsert=True,
        )
    except Exception as exc:
        # A duplicate key here means the name was already stored: the intended no-op.
        logging.info("Sign-in name not stored (%s)", type(exc).__name__)
