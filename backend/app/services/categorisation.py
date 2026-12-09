"""Merchant rules, AI categorisation, and rule application logic."""
import re
import json
import logging
import unicodedata
from collections import defaultdict, Counter
from datetime import UTC, datetime, timedelta
from typing import Optional
import httpx

from app.core.config import OPENROUTER_API_KEY, TAVILY_API_KEY
from app.core.llm import openrouter_chat
from app.db.collections import (
    transactions_col, accounts_col, user_rules_col, user_profiles_col,
    merchant_categories_col, confirmed_transfer_pairs_col, preferences_col,
    statement_transactions_col, teaching_events_col, commitments_col,
    manual_accounts_col,
)
from app.services.card_issuers import CARD_ISSUERS
from app.services.categories import get_category_kinds, kind_of, MOVEMENT, BUILTIN_CATEGORY_KINDS, NON_SPEND_KINDS, GENERIC_MANUAL_CATEGORIES, LOAN_PROCEEDS_CATEGORY
# G39: the mortgage/car-finance savings insights (app.routers.savings_insights)
# already maintain a merchant-keyword trigger list per category, built to
# detect these two payment types by lender name. Importing it here (rather
# than hand-duplicating the same lenders as a second list) is the "single
# helper" this module already follows for category kinds -- one list of
# keywords, two consumers (the insight detector, this categoriser), never two
# lists that can drift apart. No cycle: app.routers.savings_insights imports
# nothing from this module.
from app.routers.savings_insights import INSIGHT_CATEGORIES as _INSIGHT_TRIGGER_CATEGORIES

log = logging.getLogger(__name__)

RAW_TRUELAYER_CATEGORIES = {
    "BILL_PAYMENT", "DEBIT", "DIRECT_DEBIT", "PURCHASE",
    "STANDING_ORDER", "CREDIT", "TRANSFER",
}

VALID_CATEGORIES = [
    "Groceries", "Eating Out", "Transport", "Entertainment",
    "Shopping", "Bills", "Mortgage", "Rent", "Car finance", "Subscriptions",
    "Health", "Beauty", "Travel",
    "Software", "Savings", "Investment", "Debt", "Transfer", "Income",
    "Cash", "Charity", "Other",
]

def _trigger_alternation(category_key: str) -> re.Pattern:
    """Word-boundary, case-insensitive alternation built from
    `_INSIGHT_TRIGGER_CATEGORIES[category_key]['triggers']` -- the same
    lender/keyword list app.routers.savings_insights uses to detect the
    mortgage/car_finance savings insight (G39). Sorted longest-first so a
    multi-word trigger ("santander mortgage") can never be pre-empted by a
    shorter one sharing a prefix. The boundary is "not immediately preceded
    or followed by an alphanumeric character" (not bare `\\b`, which behaves
    oddly next to punctuation like the "+" in some other triggers elsewhere
    in this file) -- same shape as the boundary savings_insights.py's own
    `_compile_trigger_patterns` uses, kept deliberately simple here since
    every trigger in these two categories is plain alphanumeric words."""
    triggers = sorted(_INSIGHT_TRIGGER_CATEGORIES[category_key]["triggers"], key=len, reverse=True)
    alternation = "|".join(re.escape(t) for t in triggers)
    return re.compile(rf'(?<![A-Za-z0-9])(?:{alternation})(?![A-Za-z0-9])', re.I)


# G280 (2026-10-17): Rent is a built-in COMMITMENT category. Word-boundary
# triggers for the payee/reference text of a rent payment: the word "rent"
# itself (not car/van hire, "Rent the Runway", "Rentokil", "parental",
# "current"), lettings agents and landlords, and housing associations.
# Own-account pot moves ("... pot") are never rent. Used by the Rent rule in
# MERCHANT_PATTERNS (ahead of every Transfer rule, so a rent standing order is
# spending rather than a transfer) and by backend/scripts/report_rent_like_transfers.py.
RENT_TRIGGER_WORDS = (
    r"rent(?![-\s]*(?:a|an|the)[-\s]*(?:car|van|bike|center|centre|runway))(?<!car rent)(?<!van rent)",
    r"lettings?",
    r"letting agents?",
    r"landlords?",
    r"housing association",
    r"council housing",
    r"housing trust",
    r"foxtons",
    r"savills",
    r"connells",
    r"openrent",
    r"winkworth",
    r"chestertons",
    r"dexters",
    r"haart",
    r"reeds rains",
    r"peabody",
    r"clarion housing",
    r"notting hill genesis",
    r"l&q",
    r"sanctuary housing",
    r"places for people",
    r"orbit housing",
)
RENT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:" + "|".join(RENT_TRIGGER_WORDS) + r")(?![A-Za-z0-9])", re.I
)
_RENT_NOT_PATTERN = re.compile(r"\bpot\b|enterprise rent|rent.?a.?car|rent.?a.?van|insurance", re.I)


def is_rent_payee(text: str) -> bool:
    """True when merchant/description text looks like a rent payment."""
    t = text or ""
    return bool(RENT_PATTERN.search(t)) and not _RENT_NOT_PATTERN.search(t)


# G403: debit-only. A credit narrated with the same words (a refund, a statement
# credit) is never a card repayment, so `rule_categorise` skips these on a credit.
_G403_CARD_REPAYMENT = re.compile(
    r'(?:american express|amex|b/card)\W+(?=(?:\d[- ]?){11,}\d)\d|b/card\W+(?:direct debit|ddr?)\b', re.I)
DEBIT_ONLY_PATTERNS: frozenset = frozenset({_G403_CARD_REPAYMENT})

# G403: credit-only, the mirror of the list above. On a credit, an issuer
# printed form followed by a 12+ digit PAN-shaped fragment, or issuer wording
# with unpaid or returned wording and direct debit context (an unpaid direct
# debit coming back; a bare refund is NOT a trigger, so merchant and fee refunds
# keep netting against spend), is the card's own money moving, never Income. `rule_categorise`
# checks these first on a credit; debits are unaffected.
_ISSUER_FORMS = "|".join(f for spec in CARD_ISSUERS.values() for f in spec["printed"])
_G403_CREDIT_PAN = re.compile(
    r"(?<![A-Za-z0-9])(?:" + _ISSUER_FORMS + r")\W+(?=(?:\d[- ]?){11,}\d)\d", re.I)
_CARD_FORMS = "|".join(f for spec in CARD_ISSUERS.values() for f in spec["card_forms"])
_G403_CREDIT_RETURNED = re.compile(
    r"(?=.*(?<![A-Za-z0-9])(?:direct\s+debit|ddr|d/d|dd)(?![A-Za-z0-9]))"
    r"(?=.*(?<![A-Za-z0-9])(?:unp|unpaid|returned|reversal|reversed)(?![A-Za-z0-9]))"
    r".*(?<![A-Za-z0-9])(?:" + _CARD_FORMS + r")(?![A-Za-z0-9])", re.I | re.S)
CREDIT_ONLY_PATTERNS: list[tuple[re.Pattern, str]] = [
    (_G403_CREDIT_PAN, 'Transfer'),
    (_G403_CREDIT_RETURNED, 'Transfer'),
]

#: G438 (Kevin 2026-11-07): wording alone never makes a row the user's own money.
#: A Transfer or Savings wording match is skipped by `rule_categorise`, except the
#: card repayment links below (G403/G413, no ruling yet). Whether such a row is an
#: own transfer is decided by counterparty evidence, a named pair or the user.
WORDING_NEVER_OWN_MONEY = frozenset({"Transfer", "Savings"})
_CARD_PAYMENT_RECEIVED = re.compile(r'payment received|thank you for payment|card payment received|direct debit payment', re.I)
_AMEX_DDR = re.compile(r'american express.*ddr|amex.*ddr|american express.*direct debit', re.I)

MERCHANT_PATTERNS: list[tuple[re.Pattern, str]] = [
    (_CARD_PAYMENT_RECEIVED, 'Transfer'),
    (_AMEX_DDR, 'Transfer'),
    # G403: a repayment to a card the user does not hold. An issuer printed form
    # followed by a 12+ digit PAN-shaped fragment (or, for B/CARD, direct debit
    # wording) is a card repayment, never the bare issuer name, so a purchase
    # from the same brand is not caught. Amex direct debit wording is already
    # the Transfer rule above.
    (_G403_CARD_REPAYMENT, 'Debt'),
    (re.compile(r'interest received|interest earned|interest credit|gross interest|net interest|interest payment to you|interest paid to you|credit interest', re.I), 'Income'),
    (re.compile(r'\bmarcus\b', re.I), 'Transfer'),
    (re.compile(r'nw world mastercar|natwest.*mastercard|world mastercard payment', re.I), 'Debt'),

    # G39: mortgage and car finance now have a category home of their own
    # (app.services.categories.BUILTIN_CATEGORY_KINDS) instead of falling
    # into Bills/Other with no reliable evidence trail. Placed ahead of
    # every general-purpose pattern below (Groceries, Transport's "car
    # par(k)" rule, Bills' bank-name rule, etc.) so a lender match always
    # wins -- these two categories exist specifically to be more specific
    # than "Bills". Triggers are the SAME list savings_insights.py uses to
    # detect the insight (see _trigger_alternation above): one keyword
    # list, not a second hand-duplicated one that could drift.
    (_trigger_alternation("mortgage"), 'Mortgage'),
    (_trigger_alternation("car_finance"), 'Car finance'),
    # G280: rent payees (landlords, lettings agents, housing associations,
    # standing orders labelled rent). Ahead of the Transfer rules below. The
    # pot and car-hire exclusions live in `is_rent_payee`, applied by
    # `rule_categorise`; this entry only carries the trigger shape.
    (RENT_PATTERN, 'Rent'),

    (re.compile(r'tesco|sainsbury|asda|morrisons?|waitrose|lidl|aldi|iceland food|co-?op\b|ocado|farmfoods|marks.{0,5}spencer food|m&s food|whole foods|budgens|londis|spar\b|nisa\b|costco', re.I), 'Groceries'),
    (re.compile(r"mcdonald'?s?|kfc\b|starbucks|costa coffee|pret\b|nando'?s?|pizza\b|burger king|subway\b|deliveroo|just.?eat|uber.{0,5}eat|ubereats|greggs|domino'?s?|papa.?john|wagamama|itsu\b|leon\b|five.?guys|wetherspoon|yo.?sushi|wasabi|eat\b|caffe nero|cafe\b|restaurant|bistro|brasserie|food.?delivery|hungry.?house|cabana\b|dishoom|hawksmoor|bills restaurant|turtle bay|wahaca|zizzi\b|bella italia|frankie|benny|carluccio|harvester\b|toby carvery|ember inns|mitchells.?butlers|stonehouse\b|vintage inns", re.I), 'Eating Out'),
    (re.compile(r'tfl\b|transport for london|oyster|uber\b|bolt\b|trainline|national rail|avanti|lner\b|cross.?country|great western|south western|south.?eastern|northern rail|arriva|stagecoach|first.?bus|megabus|national express|eurostar|heathrow express|gatwick express|stansted express|go.?ahead|chiltern rail|trainpal|train pal|railcard|splittickets|railsmartr|seatfrog', re.I), 'Transport'),
    (re.compile(r'\bbp\b|shell\b|esso\b|total energies|texaco|gulf\b|moto\b|roadchef|welcome break|petrol|fuel\b|\bparking\b|ncp\b|q-park|ringgo|paybyphone|car.?par\b|car.?park|airparks|purple.?parking|jfk.?park|airport.?park|birmingham.?int.*car|int.*car.*par', re.I), 'Transport'),
    (re.compile(r'netflix|spotify|disney\+?|amazon prime|apple music|youtube.?premium|google\*youtube|now tv|now\.tv|apple.?one|apple\.?com/bill|apple tv\+?|hulu|paramount\+?|bbc sounds|audible|kindle unlimited|duolingo|headspace|calm\b|grammarly|canva\b|adobe\b|microsoft 365|office 365|dropbox|icloud|google one|playstation|psn\b|ps\+|xbox.?game.?pass|nintendo online|nintendo switch online|twitch|squarespace|\bsqsp\b|claude\.ai|anthropic\b', re.I), 'Subscriptions'),
    (re.compile(r'odeon|vue cinema|cineworld|curzon|everyman cinema|ticketmaster|see.?tickets|eventbrite|sky sports|bt sport|dazn\b|steam\b|epic games|xbox store|nintendo eshop|nintendo\b|google play|app store|museum|theatre|gallery|gig\b|concert', re.I), 'Entertainment'),
    # Beauty before Shopping/Health so specialist retailers and salons win the match
    (re.compile(r'lush\b|the body shop|superdrug(?! pharmacy)|sephora|space ?nk|lookfantastic|look fantastic|cult ?beauty|beauty ?bay|feelunique|glossier|charlotte tilbury|the perfume shop|fragrance (?:shop|direct)|jo malone|molton brown|rituals\b|kiko milano|barber|hairdress|hair (?:salon|studio|lounge|cuttery)|\bsalon\b|toni ?& ?guy|supercuts|headmasters|rush hair|regis hair|nail (?:bar|salon|studio|lounge)|\bnails\b|manicure|pedicure|waxing|\bbrows?\b|\blashes\b|tanning|\bspa\b|treatwell|fresha\b|booksy|beautician|aesthetics\b|cosmetics\b', re.I), 'Beauty'),
    (re.compile(r'\bamazon\b(?!.*prime)|\bamzn\b|amazon marketplace|amznmkt|asos\b|zara\b|h&m\b|h and m|next\b|john lewis|argos\b|currys\b|pc world|ebay\b|very\b|boohoo|river island|topshop|primark|tkmaxx|tk maxx|matalan|new look|sports direct|jd sports|foot locker|footlocker|nike\b|adidas\b|vinted\b|etsy\b|zalando|prettylittlething|shein\b|uniqlo|gap\b|holland.?barrett|boots(?! pharmacy)|dunelm\b|habitat\b|b&q\b|homebase\b|wickes\b|screwfix|toolstation|ikea\b|wayfair|made\.com|next\.co|very\.co|littlewoods|kaleidoscope|qvc\b|ao\.com|\bao\b appliances|smyths|toy.?r.?us|the range\b|homebargains|home bargains|pound.?land|poundworld|savers\b', re.I), 'Shopping'),
    (re.compile(r'british gas|octopus energy|edf energy|e\.?on\b|scottish power|npower|bulb\b|ovo energy|shell energy|thames water|severn trent|yorkshire water|united utilities|south west water|bt group\b|bt broadband|virgin media|sky\b|vodafone|ee\b|o2\b|three\b|giffgaff|lycamobile|lyca mobile|lebara|voxi\b|smarty\b|talktalk|plusnet|now broadband|council tax|tv licence|water bill|electricity bill|gas bill|broadband|metropoli.*council|borough council|city council|district council|county council|local authority', re.I), 'Bills'),
    (re.compile(r'boots pharmacy|lloyds pharmacy|superdrug|pharmacy|chemist|puregym|the gym\b|gym ltd|gym group|anytime fitness|jd gyms|david lloyd|virgin active|planet fitness|nuffield health|bannatyne|snap fitness|dentist|dental|doctor\b|gp\b|nhs\b|hospital|optician|specsavers|vision express|holland.?barrett|vitabiotics|protein|\bspire\s+\w+|bupa\b|axa health|vitality health|aviva health|private.?health|medical.?centre|walk.?in.?centre|urgent.?care|physiotherapy|physio\b|osteopath|chiropractor|acupuncture|counselling|therapy\b|mental health', re.I), 'Health'),
    (re.compile(r'airbnb|booking\.com|hotels\.com|expedia|trivago|ryanair|easyjet|british airways|jet2|tui\b|virgin atlantic|wizz air|blue air|hilton|marriott|premier inn|travelodge|holiday inn|ibis\b|accor|airfare|holiday|travel insurance', re.I), 'Travel'),
    (re.compile(r'github\b|digitalocean|aws\b|amazon web services|google cloud|azure\b|heroku|netlify|vercel|cloudflare|linode|hetzner|namecheap|godaddy|1password|lastpass|dashlane|bitwarden|notion\b|figma\b|slack\b|zoom\b|webflow|railway\b|supabase|mongodb atlas|datadog|sentry\b|linear\b', re.I), 'Software'),
    (re.compile(r'vanguard|nutmeg|wealthify|wealthsimple|hargreaves lansdown|hl invest|fidelity|trading ?212|freetrade|interactive investor|\bii\b', re.I), 'Investment'),
    (re.compile(r'\bsavings?\b|\bsaver\b|\bisa\b|moneybox|plum\b|chip\b|pension', re.I), 'Savings'),
    (re.compile(r'interest on your|interest charge|late fee|overdraft fee|annual fee|card fee|bank charge', re.I), 'Bills'),
    (re.compile(r'balance transfer|internal transfer|faster payment|bacs payment|chaps payment|from .* pot\b', re.I), 'Transfer'),

    (re.compile(r'\bfrom\s+\w+\s+\w+(\s+\w+)?\s+(payment|transfer|paid)\b|fps credit\b|faster payment credit|\bpayment from\b', re.I), 'Transfer'),
    (re.compile(r'valeting|car.?valet|car.?clean|car.?wash\b', re.I), 'Transport'),
    (re.compile(r'enterprise rent|rent.?a.?car|hertz\b|avis\b|sixt\b|national car|zipcar|enterprise.?car', re.I), 'Transport'),
    (re.compile(r'service.?station|s/stn\b|petrol station|auto service|car wash|mot\b|tyre', re.I), 'Transport'),
    (re.compile(r'playtomic|tennis|padel|squash|badminton|swimming|leisure.?centre|sports.?centre|golf|yoga|pilates|crossfit', re.I), 'Health'),
    (re.compile(r'\bnx bus\b|arriva bus|first bus|stagecoach bus|national express bus|megabus|coach\b', re.I), 'Transport'),
    (re.compile(r'\b(sto|standing order)\b', re.I), 'Transfer'),
    (re.compile(r'dining|diner\b|grill\b|kitchen\b|eatery|takeaway|take.?away|porters.?lodge|lodge.?cafe|kebab|shawarma|german.?diner|currywurst|schnitzel|bratwurst|falafel|gyros?\b', re.I), 'Eating Out'),
    (re.compile(r'\bpaypal\b', re.I), 'Shopping'),
    (re.compile(r'\batm\b|cash.?machine|cash.?withdrawal|cashpoint|notemachine|note.?machine', re.I), 'Other'),
    (re.compile(r'exchanged? to\b|fx\b|foreign.?exchange|currency.?exchange|transnational', re.I), 'Transfer'),
    (re.compile(r'from .* pot\b|transfer\s+from\s+(?:\w+\s+)*pot\b|to\s+(?:\w+\s+)*pot\b|pot.?transfer|pot.?withdrawal|pot.?deposit', re.I), 'Transfer'),
    (re.compile(r'post office\b|royal mail\b|parcelforce', re.I), 'Shopping'),
    (re.compile(r'\bperks?\b|cashback\b|reward.?payment|loyalty.?reward', re.I), 'Income'),
]


#: G438: a balance transfer on a CARD account ("COMP BAL XFR", "BALANCE TRANSFER BT123")
#: is a transfer, not spending. The principal only; a "transfer fee" line stays a fee.
CARD_BALANCE_TRANSFER_RE = re.compile(r"\bbal(?:ance)?\s*(?:xfr|transfer)\b(?!\s*fee)", re.I)


def is_card_balance_transfer(text: str) -> bool:
    return bool(CARD_BALANCE_TRANSFER_RE.search(text or ""))


CARD_LINK_PATTERNS: frozenset = frozenset({_CARD_PAYMENT_RECEIVED, _AMEX_DDR})


def rule_categorise(merchant: str, description: str, *, is_credit: Optional[bool] = None) -> Optional[str]:
    text = f"{merchant} {description}"
    if is_credit:
        for pattern, category in CREDIT_ONLY_PATTERNS:
            if pattern.search(text):
                return category
    for pattern, category in MERCHANT_PATTERNS:
        if is_credit and pattern in DEBIT_ONLY_PATTERNS:
            continue
        if pattern.search(text):
            if category in WORDING_NEVER_OWN_MONEY and pattern not in CARD_LINK_PATTERNS:
                continue  # G438: wording alone never makes a row own money
            if category == "Rent" and not is_rent_payee(text):
                continue
            return category
    return None


# G532: a lender drawdown credit. The rule is deliberately narrow: the WHOLE
# narrative (after dates and trailing channel codes such as FT are removed) must be
# a lender drawdown product form, e.g. Barclays' "BARCLAYLOAN FT". Broad lender
# names, a bare FT, or a large amount never qualify.
_LOAN_DRAWDOWN_FORM = re.compile(r"^BARCLAYS?\s?LOAN(?:\s+\d{1,16})?$", re.I)
_NOT_A_DRAWDOWN = re.compile(
    r"\b(?:refund|refunded|reversal|reversed|returned|rtn|unpaid|repay\w*|instal\w*|fees?|interest|ppi|redress|cashback)\b",
    re.I,
)
_LOAN_WORD = re.compile(r"\bloans?\b", re.I)


def _strip_channel_codes(text: str) -> str:
    """Drop date fragments and trailing bank channel codes (FT, FPI, BGC ...)."""
    words = strip_date_fragments(text or "").split()
    while words and words[-1].upper() in _CHANNEL_CODES:
        words.pop()
    return " ".join(words)


def loan_drawdown_evidence(merchant: str, description: str, *, is_credit: bool,
                           loan_lenders: Optional[frozenset] = None) -> Optional[str]:
    """The one direction-aware loan drawdown rule (G532), shared by ingest,
    statements, bulk replay and structural FT replay.

    Returns the evidence kind, or None:
      "lender_form"  the narrative is exactly a lender drawdown product form;
      "linked_loan"  the user has a linked loan account whose lender word is in
                     the narrative AND the narrative carries the word LOAN.
    Credits only. Refund/reversal/instalment wording never qualifies."""
    if not is_credit:
        return None
    texts = [t for t in (description or "", merchant or "") if t.strip()]
    if not texts or any(_NOT_A_DRAWDOWN.search(t) for t in texts):
        return None
    for t in texts:
        if _LOAN_DRAWDOWN_FORM.match(_strip_channel_codes(t).strip()):
            return "lender_form"
    if loan_lenders:
        joined = " ".join(texts)
        if _LOAN_WORD.search(joined):
            words = {w for w in re.split(r"[^a-z]+", joined.lower()) if len(w) >= 4}
            if words & loan_lenders:
                return "linked_loan"
    return None


def rule_categorise_directed(merchant: str, description: str, *, is_credit: bool,
                             identity: Optional[dict] = None) -> Optional[str]:
    """`rule_categorise` with the one direction guard every path shares.

    G280: a credit whose text matches the Rent rule is a landlord's incoming
    rent (Income), never a Rent refund. Income is rejected on debits;
    merchant refunds still net against their category. Ingest (TrueLayer,
    Finexer, Yapily, statements) and `apply_rules_bulk` all call this, so a
    credit gets the same category whichever path sees it first."""
    if is_credit and loan_drawdown_evidence(
        merchant, description, is_credit=True,
        loan_lenders=(identity or {}).get("loan_lenders"),
    ):
        return LOAN_PROCEEDS_CATEGORY  # G532: financing received, never Income
    return credit_guard(rule_categorise(merchant, description, is_credit=is_credit), is_credit=is_credit)


def automatic_category_for_direction(cat: Optional[str], transaction_type: Optional[str]) -> Optional[str]:
    """Validate any machine suggestion against the bank's money direction.

    No merchant or description exceptions. Unknown direction cannot justify
    Income either. Explicit user choices use their separate correction/rule
    paths and remain authoritative, including genuine income reversals.
    """
    return None if cat == "Income" and transaction_type != "credit" else cat


def credit_guard(cat: Optional[str], *, is_credit: bool) -> Optional[str]:
    """The direction guard on an automatic rule result.

    A debit cannot be automatically filed as Income: a matching reward or
    cashback label may occur on a charge as well as on an incoming reward.
    This intentionally does not rewrite an existing/manual ``Income`` debit,
    because those can represent a genuine reversal of an earlier payment.
    """
    cat = "Income" if is_credit and cat == "Rent" else cat
    return automatic_category_for_direction(cat, "credit" if is_credit else "debit")


async def migrate_mortgage_car_finance_categories() -> dict:
    """One-time (idempotent) backfill for G39: the Mortgage/Car finance
    built-ins and their MERCHANT_PATTERNS entries are new, but the regular
    re-categorisation pass (`apply_rules_bulk`'s Pass 3) only rescans
    transactions whose `category` is still None/raw/"Other" -- a mortgage or
    car-finance payment the engine had ALREADY filed under "Bills" before
    this ticket needs one explicit sweep to move across; "Other" rows are
    covered too, as a self-contained belt-and-braces alongside the startup
    `_fix_all_users_categories` pass in app.main (which reaches the same rows
    via the ordinary Pass 3 path once these two patterns exist).

    Same precedence discipline as every other write in this module: only
    ever sets `category` (never `custom_category`), gated on
    `custom_category: None` in the update filter, so a transaction the user
    already corrected -- into "Mortgage", "Bills", or anything else -- keeps
    their word untouched. Scans every user (no user_id filter, no merchant
    hardcoded to any one person's lenders): general by construction, same as
    `app.services.categories.migrate_category_kinds`.

    Returns ``{"scanned", "updated", "user_ids"}`` -- the caller (app.main's
    startup migration) uses ``user_ids`` to bump each affected user's
    `data_version` so their cached Spend/Safe-to-Spend/Money-Shape responses
    reflect the recategorised rows immediately, the same cache-invalidation
    obligation `_fix_all_users_categories` already carries for its own
    Pass-3-driven updates."""
    scanned = updated = 0
    user_ids: set[str] = set()
    cursor = transactions_col.find(
        {"custom_category": None, "category": {"$in": ["Bills", "Other"]}},
        {"user_id": 1, "merchant_name": 1, "description": 1, "category": 1},
    )
    async for t in cursor:
        scanned += 1
        cat = rule_categorise(t.get("merchant_name") or "", t.get("description") or "")
        if cat not in ("Mortgage", "Car finance") or cat == t.get("category"):
            continue
        result = await transactions_col.update_one(
            {"_id": t["_id"], "custom_category": None},
            {"$set": {"category": cat}},
        )
        if result.modified_count:
            updated += 1
            if t.get("user_id"):
                user_ids.add(t["user_id"])
    return {"scanned": scanned, "updated": updated, "user_ids": sorted(user_ids)}


_LOAN_LENDER_STOPWORDS = frozenset({
    "loan", "loans", "personal", "account", "bank", "credit", "finance", "limited", "current", "plc", "truelayer",
    "finexer", "yapily", "manual", "debt", "unsecured", "secured",
})


async def user_identity(user_id: str) -> dict:
    """Name tokens (from profile) + the user's own account number/sort-code
    digit strings (from their TrueLayer accounts). Used to classify FT transfers.

    Also builds "own_map": digit-string -> {"account_id", "type", "subtype"}
    so a hit can be resolved back to the specific destination account (needed
    to refine own-transfers into Savings/Debt by destination account type)."""
    profile = await user_profiles_col.find_one({"_id": user_id}) or {}
    name_tokens = profile.get("name_tokens", [])
    own_ids: set[str] = set()
    own_map: dict[str, dict] = {}
    # G437 evidence (a): (sort code, account number) -> account ids on file.
    own_keys: dict[tuple[str, str], set[str]] = {}
    # G438: account and pot names on file, for the pair-plus-name rule.
    account_names: dict[str, str] = {}
    account_meta: dict[str, dict] = {}
    from app.services.own_account_transfers import counterparty_key
    # G532: lender words from the user's linked LOAN accounts (not mortgages).
    loan_lenders: set[str] = set()
    async for a in accounts_col.find(
        {"user_id": user_id},
        {"account_number": 1, "sort_code": 1, "type": 1, "subtype": 1, "name": 1, "display_name": 1,
         "provider": 1, "account_type": 1, "account_subtype": 1, "institution": 1},
    ):
        if str(a.get("account_subtype") or a.get("subtype") or "").upper() == "LOAN":
            for field in ("name", "display_name", "provider", "institution"):
                for w in re.split(r"[^a-z]+", str(a.get(field) or "").lower()):
                    if len(w) >= 4 and w not in _LOAN_LENDER_STOPWORDS:
                        loan_lenders.add(w)
        # G443: the bank facts the transfer pruning reads (provider, account type).
        account_meta[str(a["_id"])] = {k: a.get(k) for k in ("provider", "name", "display_name", "type", "subtype", "account_type")}
        _nm = a.get("name") or a.get("display_name")
        if _nm:
            account_names[str(a["_id"])] = str(_nm)
        _key = counterparty_key(a.get("sort_code"), a.get("account_number"))
        if _key is not None:
            own_keys.setdefault(_key, set()).add(str(a["_id"]))
        for field in ("account_number", "sort_code"):
            digits = re.sub(r"\D", "", str(a.get(field) or ""))
            if len(digits) >= 6:
                own_ids.add(digits)
                own_map[digits] = {
                    "account_id": a["_id"],
                    "type": a.get("type"),
                    "subtype": a.get("subtype"),
                }
    # G442: the model's standing verdicts on pairs (never an undone one), so Spend,
    # the review gate and the matcher all read the same answer. Absent means
    # today's rules apply unchanged.
    from app.services.own_account_transfers import load_ai_blocked, load_ai_verdicts
    ai_pairs = await load_ai_verdicts(user_id)
    ai_blocked = await load_ai_blocked(user_id, ai_pairs)
    # G447: learned description pairs (the user's, the model's, confirmed series) match on
    # any date, so Spend and the review read the same set the matcher does.
    learned_pairs: frozenset = frozenset()
    try:
        from app.services.own_account_transfers import _learned_pair_keys
        learned_pairs = frozenset(_learned_pair_keys(await confirmed_transfer_pairs_col.find(
            {"user_id": user_id}, {"key_a": 1, "key_b": 1, "source": 1}).to_list(None)))
    except Exception:
        learned_pairs = frozenset()
    return {"name_tokens": name_tokens, "own_ids": own_ids, "loan_lenders": frozenset(loan_lenders), "own_map": own_map, "own_keys": own_keys,
            "account_names": account_names, "account_meta": account_meta,
            "ai_pairs": ai_pairs, "ai_blocked": ai_blocked, "learned_pairs": learned_pairs}


MIN_TRUNCATED_NAME_LETTERS = 4


def word_matches_name_token(word: str, token: str) -> bool:
    """G440: does one lower-case word carry one profile name token, in full or
    as a bank truncation? A word is the token, or starts with it (the bank ran
    other text on), or is a TRUNCATION of it: a prefix of at least
    `MIN_TRUNCATED_NAME_LETTERS` letters ("MAIN" or "KEVI" for a token that
    starts that way). A shorter prefix ("MAI", "KEV", "CAR") never matches, so a
    short common word cannot pass as part of a name."""
    if not word or not token:
        return False
    if len(word) >= 3 and (word == token or word.startswith(token)):
        return True
    return len(word) >= MIN_TRUNCATED_NAME_LETTERS and token.startswith(word)


def _name_token_hits(description: str, name_tokens: list[str]) -> set:
    """Return a set of indices into name_tokens that match any word in the
    description (G440: whole token, or a bank truncation of 4+ letters; word
    order never matters because each token is matched on its own)."""
    words = re.split(r"[^a-zA-Z]+", description.lower())
    words = [w for w in words if len(w) >= 3]
    matched_indices: set = set()
    for idx, tok in enumerate(name_tokens):
        if any(word_matches_name_token(w, tok) for w in words):
            matched_indices.add(idx)
    return matched_indices


_NOT_INITIALS = frozenset({
    "to", "it", "at", "in", "on", "of", "by", "is", "as", "or", "an", "be", "do", "go", "no", "so",
    "up", "us", "we", "me", "my", "ok", "and", "the", "for", "pay", "ltd", "plc", "inc", "co",
})


def name_matches_owner(text: str, name_tokens: list[str]) -> bool:
    """Does this text carry the user's own name?

    Rules:
    1. Return False when fewer than 2 name tokens are available.
    2. Two or more distinct token indices fully matched → True.
    3. Exactly one token index matched → True only if a standalone
       single-letter word in text equals the first letter of a *different*
       (unmatched) token.  'Maingi M' is False because 'M' is the initial of
       the matched token itself, not of another token.
    4. Otherwise False.
    """
    if len(name_tokens) < 2:
        return False
    matched = _name_token_hits(text, name_tokens)
    if len(matched) >= 2:
        return True
    if len(matched) == 0:
        return False
    # Exactly one full match — look for an initial from a *different* token.
    unmatched_initials = {
        name_tokens[i][0]
        for i in range(len(name_tokens))
        if i not in matched and name_tokens[i]
    }
    words = re.split(r"[^a-zA-Z]+", text.lower())
    if any(w for w in words if len(w) == 1 and w in unmatched_initials):
        return True
    # G438: the surname with run-together initials ("CARTER AJ"): a 2 to 3 letter
    # word made only of the initials of the tokens that did not match.
    # Common words and abbreviations ("TO", "IT", "PAY", "LTD") and a repeated
    # letter ("AA") are never initials.
    return any(
        2 <= len(w) <= 3 and w not in _NOT_INITIALS and len(set(w)) > 1
        and all(ch in unmatched_initials for ch in w)
        for w in words
    )


def _text_has_account_pair(text: str, sort_code: str, number: str) -> bool:
    """True when `text` carries BOTH the sort code and the account number of
    one account (G438, Kevin's rule): the pair printed apart, or run together
    as sort code then number. A bare number or a bare sort code is not enough."""
    sc = rf"{sort_code[0:2]}[ -]?{sort_code[2:4]}[ -]?{sort_code[4:6]}"
    joined = re.search(rf"(?<!\d){sort_code}{number}(?!\d)", text)
    apart = re.search(rf"(?<!\d){sc}(?!\d)", text) and re.search(rf"(?<!\d){number}(?!\d)", text)
    return bool(joined or apart)


def own_transfer_evidence(text: str, identity: dict, own_account_id=None) -> Optional[dict]:
    """What a payment's text says about being a move between the user's own
    accounts (G438, Kevin's rule 2).

    {"kind": "account", "account_id": ...}: the text carries the sort code AND
        account number of another account on file. This is a decision.
    {"kind": "name"}: the user's own name is in the text. This is only a
        QUESTION for the transfers review, never a decision.
    None: neither.

    own_account_id is the account this txn is booked on. Its own number and
    sort code are ignored because banks echo the host account's own number into
    its narrative (e.g. "27MAR A/C 76526682" on account 76526682 itself)."""
    for key, ids in (identity.get("own_keys") or {}).items():
        others = {str(i) for i in ids} - ({str(own_account_id)} if own_account_id is not None else set())
        if others and _text_has_account_pair(text, key[0], key[1]):
            return {"kind": "account", "account_id": sorted(others)[0]}
    if name_matches_owner(text, identity.get("name_tokens") or []):
        return {"kind": "name"}
    return None


def is_own_transfer(text: str, identity: dict, own_account_id=None) -> bool:
    """True only when a payment is decided as moving between the user's own
    accounts: its text carries another account's sort code AND number. The
    user's name alone is a question, not a decision (G438); a user with no
    identity data at all has no own transfers (the old empty-identity default
    of True is gone)."""
    evidence = own_transfer_evidence(text, identity, own_account_id)
    return evidence is not None and evidence["kind"] == "account"


def classify_ft(description: str, amount: float, identity: dict, own_account_id=None) -> Optional[str]:
    """Classify a TrueLayer 'FT' (funds transfer) transaction.
    Returns a category, or None if the description isn't an FT line.

    G438: Transfer only when the line carries another account's sort code and
    number. The user's name on an FT line is a question for the review, so the
    line stays Income or Other until answered."""
    desc = (description or "").strip()
    if not re.search(r"\bFT\s*$", desc, re.I):
        return None
    evidence = own_transfer_evidence(desc, identity, own_account_id)
    if evidence is not None and evidence["kind"] == "account":
        return "Transfer"
    # G532: the same direction-aware drawdown rule ingest uses, so structural
    # replay can never turn a confirmed drawdown back into Income.
    if amount > 0 and loan_drawdown_evidence("", desc, is_credit=True, loan_lenders=identity.get("loan_lenders")):
        return LOAN_PROCEEDS_CATEGORY
    # The Income/Other split is only meaningful once we know the user's name.
    if not identity["name_tokens"]:
        return None
    return "Income" if amount > 0 else "Other"


# Barclays-style trailing channel codes (mechanism, not merchant) — see project notes.
_CHANNEL_CODES = {
    "FT", "CPM", "BCC", "BGC", "DDR", "STO", "CLP", "CB",
    "FP", "FPI", "FPO", "BP", "TFR", "DD", "SO", "CNP",
}

# Bank-statement date fragments: '29MAY', '29 MAY', 'ON 05 JUN 26'. They change
# every billing cycle, so any key or match that includes one can never learn.
_MONTHS = r'(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)'
DATE_FRAGMENT_RE = re.compile(r'\b(?:ON\s+)?\d{1,2}\s*' + _MONTHS + r'(?:\s*\d{2,4})?\b', re.I)
# For prefix-anchored similar-matching: an optional leading date on stored rows
LEADING_DATE_RE = r'(?:(?:ON\s+)?\d{1,2}\s*' + _MONTHS + r'(?:\s*\d{2,4})?\s+)?'


def strip_date_fragments(text: str) -> str:
    """Remove date fragments anywhere in the text (leading, trailing, embedded)."""
    return re.sub(r'\s{2,}', ' ', DATE_FRAGMENT_RE.sub(' ', text or '')).strip()


# Numeric date fragments: '29/06', '29-06-26', '31/07/2026'. Day and month
# ranges are enforced so sort codes ('60-15-33') and card refs survive.
NUMERIC_DATE_RE = re.compile(
    r'\b(?:3[01]|[12]\d|0?[1-9])[/\-](?:1[0-2]|0?[1-9])(?:[/\-]\d{2}(?:\d{2})?)?\b'
)


def has_date_fragment(text: str) -> bool:
    """True when the text contains a statement date fragment (word or numeric)."""
    t = text or ""
    return bool(DATE_FRAGMENT_RE.search(t) or NUMERIC_DATE_RE.search(t))


def series_key(txn: dict) -> str:
    """Stable recurrence-series key for a transaction.

    merchant_name when present; otherwise the description with date fragments
    ('29JUN', 'ON 3 JUN 25', '29/06', '29-06-26') stripped BEFORE the 35-char
    cut, so date-stamped statement lines ('29APR A/C 76526682',
    '29MAY A/C 76526682') collapse to one series instead of one ghost series
    per billing cycle. Descriptions without date fragments keep their exact
    historical key (slice-then-strip), so stored references stay valid.
    """
    m = (txn.get("merchant_name") or "").strip()
    if m:
        return m
    desc = txn.get("description") or ""
    cleaned = NUMERIC_DATE_RE.sub(" ", DATE_FRAGMENT_RE.sub(" ", desc))
    if cleaned == desc:
        return desc[:35].strip()
    return re.sub(r"\s{2,}", " ", cleaned).strip()[:35].strip()


def _byte_desc_key(t: dict) -> str:
    """Pass 2's own byte-identical match key: whitespace-normalised, lowercased
    `description` only, no merchant, no date-stripping. Shared with the
    cross-account transfer-pair-suggestions path in analytics.py so that path
    excludes exactly the pairs Pass 2 already handles, and never re-suggests
    what the sync-time matcher already caught."""
    return re.sub(r'\s+', ' ', (t.get("description") or "").strip().lower())


def refine_transfer_target(acc: Optional[dict]) -> Optional[str]:
    """Given an account doc (or None/unknown), the Savings/Debt refinement
    target for an own-transfer's CURRENT-account leg — Pass 2.6's rule,
    shared with analytics.py's POST /transactions/confirm-transfer-pair so
    both places apply the identical table:

        acc is savings/ISA   -> "Savings"
        acc is a credit card -> "Debt"
        otherwise             -> None (both legs stay plain "Transfer")
    """
    if not acc:
        return None
    from app.services.companion import _is_savings  # deferred: companion -> analytics -> categorisation
    if _is_savings(acc):
        return "Savings"
    if (acc.get("type") or "") == "credit_card":
        return "Debt"
    return None


def normalise_merchant(merchant: str, description: str = "") -> str:
    """Reduce a merchant/description to a stable lowercase key for cache lookup.

    Prefers a real merchant name; otherwise strips the statement template noise
    (date fragments anywhere, reference numbers, channel codes) so
    '29APR A/C 76526682' and '29MAY A/C 76526682' collapse to the same key.
    """
    base = (merchant or "").strip()
    if not base:
        base = strip_date_fragments((description or "").strip())
        # Drop long reference/card numbers — but only when enough alphabetic
        # identity remains. For keys like 'A/C 76526682' the number IS the
        # stable identity and must be kept.
        without_numbers = re.sub(r'\s+\d{4,}\b', ' ', base)
        if len(re.sub(r'[^a-zA-Z]', '', without_numbers)) >= 4:
            base = without_numbers
        # Peel off one or more trailing known channel codes.
        while True:
            m = re.search(r'\s+([A-Za-z]{2,4})\s*$', base)
            if m and m.group(1).upper() in _CHANNEL_CODES:
                base = base[:m.start()]
            else:
                break
    key = re.sub(r'[^a-z0-9]+', ' ', base.lower()).strip()
    return re.sub(r'\s+', ' ', key)


# --- canonical_merchant_key -------------------------------------------------
# ENGINE.md "Identity" stage: ONE shared merchant identity, stored on every
# transaction at sync time, so the similar-endpoint, the learned cache and the
# override propagation passes all agree that five differently-formatted
# statement lines are the same merchant. `normalise_merchant` above stays
# as-is (tested, still used nowhere critical to identity) — this supersedes
# it for every identity/cache purpose.

# Card-machine / POS-aggregator prefixes: the text BEFORE these markers is the
# processor's own name, not the merchant — e.g. "SQ *INDIAN BREWERY" is a
# Square terminal charging for "Indian Brewery"; "TST-Reginas" is Toast POS
# for "Reginas". Keep the TAIL for these, unlike the generic */# rule below.
# PAYPAL/GOOGLE/UBER are the same shape: "PAYPAL *TRAINLINE" is PayPal's own
# checkout wrapper for Trainline, "GOOGLE*YOUTUBEPREMIUM" is Google Play
# billing for YouTube Premium, "UBER *EATS"/"UBER *TRIP" are Uber's own app
# billing two different real services through one storefront name. Without
# this, the generic */# head-or-tail rule below keeps the head ("PAYPAL",
# "GOOGLE", "UBER") and collapses every merchant behind the wrapper into one
# key (confirmed: 43 live PAYPAL* rows -> 'paypal' spanning Trainline,
# DisneyPlus, Cernucci jewellery...; 24 GOOGLE* rows -> 'google'; 26 UBER*
# rows -> 'uber' conflating Uber Eats with Uber rides).
_PROCESSOR_PREFIX_RE = re.compile(
    r'^(?:DOJO\*|SQ \*|SQSP\*|Zettle_\*|TST-|SP |PAYPAL\s*\*\s*|GOOGLE\s*\*\s*|UBER\s*\*\s*)',
    re.I,
)

# A leading bank card-fragment ('9896 04JUN26 ', '1917 11JUN26 D ') sits
# BEFORE the processor prefix on some statement lines, which stops
# _PROCESSOR_PREFIX_RE (anchored at the start) from ever matching — e.g.
# '9896 04JUN26 PAYPAL *TRAINLINE' would otherwise key differently from
# 'PAYPAL *DISNEYPLUS' purely because one has the card fragment and the other
# doesn't. Strip it first so the real prefix/merchant match lines up. The
# optional flag is a known transaction-type marker (C/D/CD), never a real
# word (a genuine merchant starting with "The..." is NOT consumed — see
# tests).
_LEADING_CARD_DATE_RE = re.compile(
    r'^\d{4}\s+\d{1,2}[A-Za-z]{3}\d{2,4}\s+(?:(?:CD|C|D)\s+)?', re.I
)

# A trailing channel code ('FP', mechanism for Faster Payment) sometimes has
# no space before it on the statement ('CHIGOMEZYO GONDWEFP 01/06/26 30 ...'
# vs 'CHIGOMEZYO GONDWE FP 01/06/26 30 ...') — same payee, would otherwise key
# differently. Narrowly scoped to the "<name>FP <DD/MM/YY>" shape (a real bank
# faster-payment narrative), so it never touches an unrelated word that
# happens to end in "fp".
_GLUED_CHANNEL_CODE_RE = re.compile(r'(?<=[A-Za-z])(FP)(?=\s+\d{1,2}/\d{1,2}/\d{2,4}\b)', re.I)

# FX conversion boilerplate: "AMOUNT IN USD 52.75 ON 08 APR VISA 1.3208 FINAL
# GBP AMOUNT INCLUDES NON-STERLING TRANS FEE £1.19 [BCC]" — everything from
# "AMOUNT IN <CCY>" to the end of the line is mechanism, not merchant.
_FX_BOILERPLATE_RE = re.compile(r'\bAMOUNT\s+IN\s+[A-Z]{3}\b.*$', re.I | re.S)

# Monzo pot-funded purchases: "West Midlands Golf Club from Fun stuff Pot" —
# the pot name is bookkeeping, not merchant identity.
_MONZO_POT_SUFFIX_RE = re.compile(r'\s+from\s+.+?\s+pot\s*$', re.I)

# Bare URLs and merchant.tld[/path] domains — 'PLAYTOMIC.IO', 'BOLT.EU/O/123',
# 'DIGITALOCEAN.COM' should all identify as the bare word.
_BARE_URL_RE = re.compile(r'https?://\S+', re.I)
_DOMAIN_SUFFIX_RE = re.compile(
    r'\b([A-Za-z][A-Za-z0-9-]{1,30})\.(?:co\.uk|com|io|eu|net|org|app|co|me|ai)\b(?:/\S*)?',
    re.I,
)

# Card-terminal country annotations on FX/international rows, e.g. "...SPAIN
# ON 25 FEB BCC" or "...HONG KONG ON 21 FEB BCC". A small closed vocabulary —
# stripping any capitalised trailing word would wreck real one-word merchants
# ('KFC ON 25 MAY CPM', 'MOONPIG ON 06 APR CPM', 'VANGUARD ON 28 FEB BCC').
_MULTI_WORD_COUNTRIES = (
    "UNITED KINGDOM", "UNITED STATES", "UNITED ARAB EMIRATES", "HONG KONG",
    "SOUTH AFRICA", "SOUTH KOREA", "NORTH KOREA", "NEW ZEALAND",
    "SAUDI ARABIA", "COSTA RICA", "SRI LANKA", "EL SALVADOR", "PUERTO RICO",
    "DOMINICAN REPUBLIC", "CZECH REPUBLIC", "IVORY COAST",
)
# Spelled-out single-word country names — only ever stripped when the row has
# OTHER card-terminal annotation evidence (a channel code just got peeled off
# it, e.g. "...SPAIN ON 25 FEB BCC"). Without that gate this wrecks real
# merchants whose name legitimately ends in a country word, e.g. "TASTE OF
# INDIA" -> "taste of" (false merge with "SPICE OF INDIA"), "BANK OF CHINA" ->
# "bank of" (confirmed defect).
_SINGLE_WORD_COUNTRIES = frozenset({
    "SPAIN", "PORTUGAL", "FRANCE", "GERMANY", "ITALY", "IRELAND", "ESTONIA",
    "NETHERLANDS", "BELGIUM", "SWITZERLAND", "AUSTRIA", "POLAND", "SWEDEN",
    "NORWAY", "DENMARK", "FINLAND", "GREECE", "TURKEY", "CYPRUS", "MALTA",
    "CROATIA", "HUNGARY", "ROMANIA", "BULGARIA", "SLOVAKIA", "SLOVENIA",
    "LITHUANIA", "LATVIA", "LUXEMBOURG", "ICELAND", "MOROCCO", "EGYPT",
    "KENYA", "NIGERIA", "GHANA", "TANZANIA", "UGANDA", "INDIA", "CHINA",
    "JAPAN", "THAILAND", "SINGAPORE", "MALAYSIA", "INDONESIA", "VIETNAM",
    "PHILIPPINES", "AUSTRALIA", "CANADA", "MEXICO", "BRAZIL", "ARGENTINA",
    "CHILE", "COLOMBIA", "PERU", "RUSSIA", "UKRAINE", "ISRAEL", "QATAR",
    "JORDAN", "LEBANON", "GEORGIA", "ARMENIA", "MONACO",
})
# Bank-statement abbreviations/ISO codes — these are near-never the tail of a
# real merchant name, so they keep stripping unconditionally (this is the
# already-correct, live-verified behaviour: 'PAYPAL *DISNEYPLUS ... GBR').
_COUNTRY_CODES = frozenset({
    "USA", "UK", "UAE", "GBR", "IRL", "ESP", "FRA", "DEU", "ITA", "PRT",
    "NLD", "POL", "IND", "CHN", "JPN", "KOR", "AUS", "CAN", "MEX", "BRA",
    "ZAF", "EST", "NGA",
})


def _strip_trailing_country(text: str, allow_spelled_out: bool) -> str:
    """Drop a trailing 1-3 word country name/abbreviation, longest match first.

    Abbreviations/ISO codes (_COUNTRY_CODES) always strip. Spelled-out country
    NAMES (_MULTI_WORD_COUNTRIES / _SINGLE_WORD_COUNTRIES) only strip when
    `allow_spelled_out` is True — the caller sets this from other annotation
    evidence on the row (a channel code was just peeled off), so a real
    merchant name that happens to end in a country word is left alone.
    """
    words = text.split()
    for span in (3, 2, 1):
        if len(words) <= span:
            continue
        candidate = " ".join(w.upper() for w in words[-span:])
        if span == 1 and candidate in _COUNTRY_CODES:
            return " ".join(words[:-span])
        if allow_spelled_out and candidate in (
            _MULTI_WORD_COUNTRIES if span > 1 else _SINGLE_WORD_COUNTRIES
        ):
            return " ".join(words[:-span])
    return text


def _split_head_or_tail(text: str) -> str:
    """For a generic '*' or '#' inside the text (payment-intent / order refs,
    e.g. 'PLAYTOMIC* PI-C096', 'WEBSIT#23231'), the merchant is normally the
    HEAD — unless the head is trivial, in which case the tail is more likely
    to carry the real identity."""
    m = re.search(r'[*#]', text)
    if not m:
        return text
    head, tail = text[:m.start()].strip(), text[m.end():].strip()
    head_alpha = len(re.sub(r'[^A-Za-z]', '', head))
    if head_alpha >= 4:
        return head
    return tail or head


def _strip_one_reference_token(text: str) -> str:
    """Drop ONE trailing alphanumeric reference token (e.g. '0987A',
    '69559-0', 'AWC-0946-863-807'), but only when enough alphabetic identity
    survives — mirrors normalise_merchant's 'A/C 76526682' guard, where the
    number IS the identity."""
    words = text.split()
    if len(words) < 2:
        return text
    last = words[-1]
    if not re.fullmatch(r'(?=.*\d)[A-Za-z0-9/-]{2,20}', last):
        return text
    remainder = " ".join(words[:-1])
    if len(re.sub(r'[^A-Za-z]', '', remainder)) >= 4:
        return remainder
    return text


def canonical_merchant_key(merchant: str, description: str = "") -> str:
    """The ONE shared merchant identity function (ENGINE.md "Identity" stage).

    Conservative normalisation so that differently-formatted statement lines
    for the same real-world merchant collapse to one key — e.g. the five
    Playtomic formats ('Playtomic', 'PLAYTOMIC.IO 0987A SPAIN ON 25 FEB BCC',
    'PLAYTOMIC* PI-C096 ON 10 JUN BCC', ...) all become 'playtomic'.

    Prefers a real merchant name (already fairly clean); falls back to the
    description, stripping in order: POS-processor prefixes (keeping the
    tail), FX-conversion boilerplate, Monzo "from X Pot" suffixes, URLs, date
    fragments, trailing channel codes, trailing country annotations, a
    generic '*'/'#' payment-reference split (head, unless trivial), and
    finally ONE trailing alphanumeric reference token.
    """
    base = (merchant or "").strip() or (description or "").strip()
    if not base:
        return ""

    # Leading card-fragment ('9896 04JUN26 ', '1917 11JUN26 D ') would
    # otherwise block the processor-prefix match below, since that match is
    # anchored at the very start of the string.
    base = _LEADING_CARD_DATE_RE.sub('', base)
    # Payee name glued directly onto a trailing "FP <date>" channel code with
    # no separating space — normalise before date-stripping consumes the date
    # this depends on.
    base = _GLUED_CHANNEL_CODE_RE.sub(r' \1', base)

    m = _PROCESSOR_PREFIX_RE.match(base)
    if m:
        base = base[m.end():].strip()

    base = _FX_BOILERPLATE_RE.sub('', base).strip()
    base = _MONZO_POT_SUFFIX_RE.sub('', base).strip()
    base = _BARE_URL_RE.sub(' ', base)
    base = _DOMAIN_SUFFIX_RE.sub(r'\1', base)
    base = strip_date_fragments(base)
    before_numeric_date = base
    base = NUMERIC_DATE_RE.sub(' ', base)
    base = re.sub(r'\s{2,}', ' ', base).strip()
    had_date_signal = base != before_numeric_date.strip()

    # Peel off one or more trailing known channel codes.
    had_channel_code = False
    while True:
        cm = re.search(r'\s+([A-Za-z]{2,4})\s*$', base)
        if cm and cm.group(1).upper() in _CHANNEL_CODES:
            base = base[:cm.start()].strip()
            had_channel_code = True
        else:
            break

    # Spelled-out country NAMES only strip when the row shows other
    # card-terminal annotation evidence (a date or channel code was actually
    # present) — otherwise a real merchant ending in a country word (e.g.
    # "TASTE OF INDIA") would be wrongly truncated. Abbreviation/ISO codes
    # keep stripping unconditionally regardless of this signal.
    base = _strip_trailing_country(base, allow_spelled_out=had_date_signal or had_channel_code)
    base = _split_head_or_tail(base)
    base = _strip_one_reference_token(base)

    # Decompose accented Latin characters to their base letter + combining
    # mark (é -> e + ́) and drop the mark, so 'café' collapses to the
    # correct 'cafe' stem rather than the truncated 'caf' a raw [^a-z0-9]
    # strip would produce. Non-Latin scripts (no ASCII decomposition exists)
    # still safely fall through to an empty key, same as before.
    ascii_base = unicodedata.normalize('NFKD', base).encode('ascii', 'ignore').decode('ascii')
    key = re.sub(r'[^a-z0-9]+', ' ', ascii_base.lower()).strip()
    return re.sub(r'\s+', ' ', key)


def build_rule_pattern(merchant_key: str) -> str:
    """A word-boundary-safe, escaped regex for a rule PROPOSED from a
    merchant_key (ENGINE.md "One-Way Ladder" / teaching-endpoint acceptance).

    A naive substring pattern (the bare key, unescaped, unanchored) can match
    inside an unrelated word — the trigger word-boundary lesson: a rule for
    "ee" once matched the "ee" inside "Mowgli Street". Every token is
    re.escape'd (defence in depth — canonical_merchant_key already yields
    only [a-z0-9] tokens, but this function must stay safe even if that
    changes) and the whole phrase is anchored with \\b on both ends, with
    \\s+ between tokens so it still matches if whitespace in the live
    transaction text differs from the single-space-normalised key.

    Returns "" for an empty key — never a pattern that would match everything.
    """
    tokens = merchant_key.split()
    if not tokens:
        return ""
    body = r'\s+'.join(re.escape(tok) for tok in tokens)
    return r'\b' + body + r'\b'


# Bounds on what a user's own custom category names can inject into the
# Haiku prompts (categorise_others_bg, llm_name_check both join this list
# verbatim into cat_list). Blast radius is already scoped to that user's own
# categorisation (a custom name never reaches the global cache/catalog — the
# Firewall Rule), but an unbounded, unescaped list is still not something we
# should ever hand to a prompt: a name could be very long, or contain
# newlines/instruction-shaped text.
_MAX_CUSTOM_CATEGORIES = 30
_MAX_CATEGORY_NAME_LEN = 40


async def user_allowed_categories(uid: str) -> list[str]:
    """VALID_CATEGORIES plus this user's own custom SPEND categories.

    Custom categories with a MOVEMENT kind are excluded — movement resolves to
    a destination in the pot ledger, never a category (the Destination Rule),
    so a movement-kind custom is never something the ladder should learn or
    guess into. Used to widen every categorisation gate (cache write, the
    cache-application read, both LLM prompts) so a user's own words — Padel,
    Golf — are treated as first-class vocabulary, not silently discarded.

    Custom names are collapsed to a single line and length-capped, and the
    list is capped at _MAX_CUSTOM_CATEGORIES, before being returned — this is
    the one place every categorisation gate and both LLM prompts read from.
    """
    kinds = await get_category_kinds(uid)
    customs: list[str] = []
    for name, kind in kinds.items():
        if name in VALID_CATEGORIES or kind == MOVEMENT:
            continue
        clean = " ".join((name or "").split())[:_MAX_CATEGORY_NAME_LEN]
        if clean and clean not in customs:
            customs.append(clean)
        if len(customs) >= _MAX_CUSTOM_CATEGORIES:
            break
    return VALID_CATEGORIES + customs


# PERSON/REFERENCE GATE — structural shapes for a cache KEY that names or
# addresses a person rather than a business (2026-08-17 incident: "MAINGI KM"
# -> Income was cached globally because Income is a built-in category, so the
# account owner's OWN standing-order text poisoned categorisation for any
# other user whose bank narrative happened to collide with those tokens).
# Examples pulled from this VPS's own transaction corpus during the incident
# sweep — all previously cached GLOBALLY under a spend-kind category, which
# the kind gate alone would NOT have caught:
#   "kevin maingi coscto via mobile pymt fp 10"  (cached as Shopping)
#   "to travel eur xfer via mobile eur 55 19 fxrate 1 1296 n s trn fee 0" (Travel)
#   "c c gondwe bed sheets" (Shopping) — initials + surname faster-payment
#   narrative, the same shape documented at _GLUED_CHANNEL_CODE_RE above.
# Conservative on purpose: a false positive here only costs a merchant its
# global-cache slot (cheap — it re-learns per user on the next correction);
# a false negative leaks one person's bank narrative into every other user's
# categorisation, which is the actual incident. Bias per-user.
_PERSON_PAYMENT_RE = re.compile(
    r'^to\s+[a-z]'          # payment-TO wording: "to daniel maingi", "to travel eur xfer ..."
    r'|\bvia\s+mobile\b'    # "via mobile pymt", "via mobile eur ... xfer"
    r'|\bfp\s*\d'           # faster-payment reference: "fp 10", "fp01"
    r'|\bstanding\s+order\b',
    re.I,
)


async def _key_looks_user_relative(key: str, uid: str) -> bool:
    """PERSON/REFERENCE GATE check for a candidate GLOBAL cache write.

    True when the key either carries the acting user's own name (reusing
    `name_matches_owner`, the same check the LLM prompts already use to keep
    a user's own-name text out of Income) or matches one of the structural
    person-payment shapes in `_PERSON_PAYMENT_RE`. See that pattern's comment
    for the incident this closes and real examples from the corpus."""
    if _PERSON_PAYMENT_RE.search(key):
        return True
    identity = await user_identity(uid)
    return name_matches_owner(key, identity["name_tokens"])


async def cache_merchant(
    key: str, category: str, source: str, uid: str | None = None, *, prefer_global: bool = False,
) -> bool:
    """Persist a merchant->category decision. Returns True when written, False
    when refused by source precedence (G404: user > rule > llm; llm never
    overwrites an existing doc, so the first judgement for a key stands).

    `uid` is the acting user and is always used to scope a per-user write
    (id = uid::key) so that name-based decisions don't leak between users.
    `prefer_global` is the caller's request to ALSO consider a uid-less global
    write (shared by everyone) instead of a per-user one — but that request is
    only ever honoured after two gates both pass; either one silently
    downgrades the write to per-user rather than raising, so a gated call
    behaves exactly like an ordinary per-user learn:

    1. KIND GATE — only a built-in SPEND-kind category (discretionary or
       commitment: Groceries, Bills, Eating Out, ...) may go global. Income
       and every MOVEMENT-kind built-in (Transfer, Savings, Debt, Investment)
       always stay per-user, however routine the merchant text looks, because
       those are exactly the categories a person's own name or payment
       reference tends to get filed under (derived from
       `BUILTIN_CATEGORY_KINDS` / `NON_SPEND_KINDS` — never hardcode this set,
       see `app/services/categories.py` module docs on drifted hardcoded sets).
    2. PERSON/REFERENCE GATE — even a spend-kind category is forced per-user
       when the key itself looks like it names or addresses a person rather
       than a business. See `_key_looks_user_relative` / `_PERSON_PAYMENT_RE`.

    Category gate (unchanged): VALID_CATEGORIES always qualify. A uid-scoped
    write may ALSO use one of THAT user's own custom categories (Padel,
    Golf, ...) — never a global write, per the Firewall Rule: a custom
    category name is one user's private vocabulary and must never leak into
    another user's global-cache lookup (Pass 3.4's `cache` dict, shared by
    everyone). A custom category therefore always forces `prefer_global` off.
    """
    if not key:
        return False
    if category not in VALID_CATEGORIES:
        if not uid:
            return False
        allowed = await user_allowed_categories(uid)
        if category not in allowed:
            return False
        prefer_global = False  # Firewall Rule — custom vocabulary is never global.

    write_global = prefer_global
    if write_global and BUILTIN_CATEGORY_KINDS.get(category) in NON_SPEND_KINDS:
        write_global = False  # KIND GATE
    if write_global and uid and await _key_looks_user_relative(key, uid):
        write_global = False  # PERSON/REFERENCE GATE

    if not write_global and not uid:
        return False  # nothing to scope a per-user write to

    store_id = key if write_global else f"{uid}::{key}"
    # G404 source precedence: user > rule > llm. A write replaces an existing
    # doc only when it STRICTLY outranks it, except that user replaces user and
    # rule replaces rule (the latest deliberate decision of that rank wins).
    # llm never overwrites llm, rule or user: the first judgement for a key
    # stands, so identical rows stop drifting between two categories. Any
    # other automated source value ranks as llm.
    rank = _SOURCE_RANK.get(source, 1)
    existing = await merchant_categories_col.find_one({"_id": store_id}, {"source": 1, "category": 1})
    previous_category = existing.get("category") if existing else None
    if existing:
        existing_rank = _SOURCE_RANK.get(existing.get("source"), 1)
        if rank < existing_rank or (rank == existing_rank and rank == 1):
            log.debug("cache_merchant: refused %s write over %s doc for key %s",
                      source, existing.get("source"), key)
            return False
    doc = {"category": category, "source": source, "updated_at": datetime.utcnow()}
    if not write_global:
        doc["uid"] = uid
    if rank == 1:
        # An llm write is insert-only and atomic: $setOnInsert on an upsert, so
        # two concurrent llm writes cannot both pass the check above. True only
        # when THIS call inserted the doc.
        try:
            result = await merchant_categories_col.update_one(
                {"_id": store_id}, {"$setOnInsert": doc}, upsert=True,
            )
        except Exception as exc:  # a concurrent insert of the same _id
            if "duplicate key" in str(exc).lower() or exc.__class__.__name__ == "DuplicateKeyError":
                return False
            raise
        if getattr(result, "upserted_id", None) is None:
            return False
    else:
        await merchant_categories_col.update_one(
            {"_id": store_id},
            {"$set": doc},
            upsert=True,
        )
    if uid and (not existing or previous_category != category):
        await _restamp_rows_for_key(
            uid, key, category, first_llm_write=(source != "user" and rank == 1), automatic=(source != "user"),
        )
    return True


async def _stored_category(uid: str, key: str) -> str | None:
    """G404: the category the cache currently holds for `key` (the user's own
    doc first, then the global one), so a caller whose llm write was refused
    can apply the standing judgement to its rows instead of its own."""
    for store_id in (f"{uid}::{key}", key):
        doc = await merchant_categories_col.find_one({"_id": store_id}, {"category": 1})
        if doc and doc.get("category"):
            return doc["category"]
    return None


# G404: cache source precedence, higher wins. Unknown sources rank as llm.
_SOURCE_RANK = {"llm": 1, "rule": 2, "user": 3}


async def _restamp_rows_for_key(
    uid: str, key: str, category: str, *, first_llm_write: bool, automatic: bool,
) -> int:
    """G404: after the stored category for `key` changes, bring the caller's own
    rows of that merchant key in line, so identical rows never carry two
    engine categories. Writes only the engine `category` field on rows whose
    `custom_category` is null (a user's own label is never touched), found by
    one update_many per collection on (user_id, merchant_key).

    Scope is ALWAYS the calling user, even when the cache doc itself was a
    global write: other users' rows are re-stamped by their own pipeline reads,
    and one user's decision must never rewrite another user's transactions.

    A first llm judgement only fills unresolved rows (category null or Other):
    it is a guess, and must not overwrite a category some other pipeline stage
    (own-transfer detection, rules) already settled. user and rule writes are
    deliberate and re-stamp every non-custom row of the key."""
    query: dict = {"user_id": uid, "merchant_key": key, "custom_category": None}
    if first_llm_write:
        query["category"] = {"$in": [None, "Other"]}
    else:
        # A detected own transfer does not flip on a merchant correction.
        query["category"] = {"$nin": [category, "Transfer"]}
    if automatic and automatic_category_for_direction(category, "debit") is None:
        # Same direction rule as every automatic path: a debit is never
        # automatically filed as Income. A user write stays authoritative.
        query["transaction_type"] = "credit"
    modified = 0
    for col in (transactions_col, statement_transactions_col):
        result = await col.update_many(query, {"$set": {"category": category}})
        modified += getattr(result, "modified_count", 0) or 0
    if modified:
        from app.services.derived_caches import mark_stale
        await mark_stale(uid, reason="merchant_category_restamp")
    return modified


async def tavily_lookup_merchants(merchants: list[str]) -> dict[str, str]:
    if not TAVILY_API_KEY or not merchants:
        return {}
    results: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=15) as client:
        for merchant in merchants[:20]:
            try:
                r = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": TAVILY_API_KEY,
                        "query": f"What is \"{merchant}\"? What type of business or service is it?",
                        "search_depth": "basic",
                        "max_results": 1,
                        "include_answer": True,
                    },
                )
                if r.status_code == 200:
                    data = r.json()
                    answer = data.get("answer") or ""
                    if not answer and data.get("results"):
                        answer = data["results"][0].get("content", "")[:200]
                    if answer:
                        results[merchant] = answer[:200]
            except Exception:
                pass
    return results


# G139: every code path that actually writes a transaction's custom_category
# to a real value appends a `created_at`-stamped event to teaching_events_col
# — this is the SAME event, not two different concepts, as far as the two
# call sites below are concerned:
#   "correction"          — PATCH /transactions/{id} (routers/transactions.py
#                            `update_transaction`), the ordinary category-
#                            picker path.
#   "movement_mine_here"  — POST /transactions/{id}/resolve-movement,
#   "movement_mine_goal"    each non-no-op outcome of the movement teaching
#   "movement_mine_offline" sheet that sets custom_category to Transfer (or
#   "movement_mine_savings" / "movement_mine_investment" set it to a
#                           private external movement destination), or
#   "movement_spending"     to a chosen spend category, or clears it).
# "movement_someone_else" is deliberately excluded — it never writes
# custom_category at all (see resolve-movement's own docstring), so an event
# of that type is not evidence of a decision changing.
_CORRECTION_EVENT_TYPES = {
    "correction", "movement_mine_here", "movement_mine_goal",
    "movement_mine_offline", "movement_mine_savings", "movement_mine_investment",
    "movement_mine_card", "movement_spending",
}


async def teaching_decision_times(user_id: str) -> dict:
    """When did the user's own custom_category on each transaction id last
    change, per `teaching_events_col` — the real decision-time signal.

    G139: sorting a merchant-level override map by an override row's own
    transaction `date` conflates PURCHASE recency with DECISION recency. A
    user who corrects an older row (say, one from June) after a newer one
    (say, one from September) has their most recent intent lose under a
    date-sort, because the June row is still dated June — the exact "wrong
    row wins" bug class this closes, not merely Kevin's own instance of it.
    `date` is a proxy for "when did the user decide", not the thing itself.

    A bulk correction (PATCH /transactions/{id} with `additional_ids`) only
    gets ONE event row, keyed on the primary id, with the companion ids
    listed inside `payload.additional_ids` — folded in here so every row a
    bulk correction touched gets the same decision timestamp as its primary.

    Returns {transaction_id: latest `created_at`} for every id covered by at
    least one matching event. A row absent from the returned map has NO
    decision-time signal at all — every caller here falls back to that row's
    own `date` in that case. Two reasons an id can be absent, both benign:
    the correction predates teaching_events_col, or its event aged out of
    the 365-day TTL index on teaching_events_col (see `main.py`'s
    `_ensure_index(teaching_events_col, [("created_at", 1)],
    expireAfterSeconds=31536000)`) even though the transaction's own
    custom_category value never expires. For those rows, recency can only be
    approximated by purchase date — a real, accepted limitation for
    corrections roughly a year or older, not a bug to re-litigate; a future
    reader hitting a mis-ordered legacy/expired correction should recognise
    this as that known gap, not a regression.

    Read-only, and deliberately fails soft (returns whatever it has, or {}
    on a hard failure) — a missing decision-time signal only demotes a row
    to the `date` fallback everywhere it's used, never breaks the caller.
    """
    decision_time: dict = {}
    try:
        events = await teaching_events_col.find(
            {"user_id": user_id, "type": {"$in": list(_CORRECTION_EVENT_TYPES)}},
            {"transaction_id": 1, "payload.additional_ids": 1, "created_at": 1},
        ).to_list(None)
    except Exception:
        log.exception("teaching_decision_times: failed loading events for %s", user_id)
        return decision_time
    for ev in events:
        ts = ev.get("created_at")
        if not ts:
            continue
        candidates = [ev.get("transaction_id")]
        candidates += (ev.get("payload") or {}).get("additional_ids") or []
        for tid in candidates:
            if tid and ts > decision_time.get(tid, datetime.min):
                decision_time[tid] = ts
    return decision_time


async def apply_scoped_correction_rules(
    user_id: str,
    rules: list[dict],
    *,
    learned_pair_ids: set | None = None,
) -> int:
    """Materialise exact typed future rules without teaching merchant passes.

    A scoped rule owns one canonical merchant identity, direction and
    currency.  It applies only to still-automatic, booked rows.  Rows that
    already have a user category stay protected, including a previous G453
    correction whose marker prevents it becoming an input to Pass 2.5/4.
    """
    from app.services.scoped_correction_rules import TYPED_RULE_KIND, correction_identity, is_booked_payment

    if not any(rule.get("kind") == TYPED_RULE_KIND and not rule.get("removed_at") for rule in rules):
        return 0
    # Re-read active rules so a removal or replacement since the initial
    # categorisation read does not reach the payment update loop.
    fresh_rules = await user_rules_col.find(
        {"uid": user_id, "kind": TYPED_RULE_KIND, "removed_at": {"$exists": False}},
    ).to_list(None)
    typed_rules = [
        rule for rule in fresh_rules
        if isinstance(rule.get("operation_id"), str) and rule["operation_id"]
    ]
    if not typed_rules:
        return 0
    by_identity = {
        (str(rule.get("identity", {}).get("merchant_key") or ""),
         str(rule.get("identity", {}).get("transaction_type") or ""),
         str(rule.get("identity", {}).get("currency") or "").upper()): rule
        for rule in typed_rules
    }
    by_identity = {identity: rule for identity, rule in by_identity.items() if all(identity)}
    if not by_identity:
        return 0

    # Linked destinations are user-owned at creation time too, but may be
    # removed before this later sync. Validate each referenced target in two
    # collection reads, never in the per-row loop below.
    goal_ids = {
        str((rule.get("correction_set") or {}).get("linked_goal_id"))
        for rule in by_identity.values()
        if (rule.get("correction_set") or {}).get("linked_goal_id")
    }
    offline_ids = {
        str((rule.get("correction_set") or {}).get("linked_offline_account_id"))
        for rule in by_identity.values()
        if (rule.get("correction_set") or {}).get("linked_offline_account_id")
    }
    def _stored_id_values(ids: set[str]) -> list:
        """Match both legacy string ids and Mongo ObjectIds stored by APIs."""
        values: list = list(ids)
        try:
            from bson import ObjectId
            values.extend(ObjectId(value) for value in ids if ObjectId.is_valid(value))
        except Exception:
            pass
        return values

    owned_goals = set()
    if goal_ids:
        owned_goals = {
            str(doc["_id"])
            for doc in await commitments_col.find(
                {"user_id": user_id, "_id": {"$in": _stored_id_values(goal_ids)}, "status": {"$in": [None, "active"]}}, {"_id": 1},
            ).to_list(None)
        }
    owned_offline = set()
    if offline_ids:
        owned_offline = {
            str(doc["_id"])
            for doc in await manual_accounts_col.find(
                {"user_id": user_id, "_id": {"$in": _stored_id_values(offline_ids)}}, {"_id": 1},
            ).to_list(None)
        }
    by_identity = {
        identity: rule for identity, rule in by_identity.items()
        if (
            not (rule.get("correction_set") or {}).get("linked_goal_id")
            or str((rule.get("correction_set") or {})["linked_goal_id"]) in owned_goals
        ) and (
            not (rule.get("correction_set") or {}).get("linked_offline_account_id")
            or str((rule.get("correction_set") or {})["linked_offline_account_id"]) in owned_offline
        )
    }
    if not by_identity:
        return 0

    allowed = VALID_CATEGORIES
    if any(rule["category"] not in VALID_CATEGORIES for rule in by_identity.values()):
        allowed = set(await user_allowed_categories(user_id))
    candidates = await transactions_col.find(
        {
            "user_id": user_id, "custom_category": None,
            "merchant_key": {"$in": [None, "", *{identity[0] for identity in by_identity}]},
            "transaction_type": {"$in": list({identity[1] for identity in by_identity})},
            "own_transfer_match.confirmed": {"$ne": True},
        },
        {"merchant_key": 1, "merchant_name": 1, "description": 1,
         "transaction_type": 1, "currency": 1, "is_pending": 1,
         "pending": 1, "planned": 1, "status": 1, "own_transfer_match": 1},
    ).to_list(None)
    updated = 0
    learned_pair_ids = learned_pair_ids or set()
    for row in candidates:
        if (
            row["_id"] in learned_pair_ids or not is_booked_payment(row)
            or (row.get("own_transfer_match") or {}).get("confirmed") is True
        ):
            continue
        rule = by_identity.get(correction_identity(row))
        if not rule:
            continue
        values = dict(rule.get("correction_set") or {})
        category = values.get("custom_category")
        if not isinstance(category, str) or category not in allowed:
            continue
        values["custom_category_at"] = datetime.now(UTC)  # naive-ok: persisted UTC instant, independent of calendar days
        values["correction_scope"] = "rule"
        unset_fields = dict(rule.get("correction_unset") or {})
        # Guard the identity we observed as well as automatic/booking state;
        # a row changed by import processing between read and write must not
        # receive a rule intended for its previous payee, direction or currency.
        write_filter = {
            "_id": row["_id"], "user_id": user_id, "custom_category": None,
            "own_transfer_match.confirmed": {"$ne": True},
            **{field: row.get(field) for field in (
                "merchant_key", "merchant_name", "description", "transaction_type", "currency", "status",
            )},
            "is_pending": {"$ne": True}, "pending": {"$ne": True},
            "planned": {"$ne": True},
        }
        result = await transactions_col.update_one(
            write_filter,
            {"$set": values, "$unset": unset_fields},
        )
        # Production Motor returns UpdateResult. Small in-memory collection
        # doubles used by source-level categorisation tests return None after
        # mutating their backing row, so count that successful test-double
        # write too.
        updated += getattr(result, "modified_count", 1)
    return updated


async def apply_rules_bulk(user_id: str, structural: bool = False) -> int:
    """Apply merchant rules + structural passes to categorise transactions.
    Returns count of updated docs."""
    from app.services.scoped_correction_rules import SCOPED_CORRECTION_KINDS, TYPED_RULE_KIND

    updated = 0
    # _ids the structural learned-pair pass marks Transfer (populated below,
    # only when structural=True) — Pass 2.5 AND Pass 4 (both key-level
    # manual-override propagation, just keyed slightly differently) must not
    # overwrite these; a learned pair confirmation is user intent too, and
    # more specific than a key-level override from an unrelated row that
    # happens to share the same (canonical key, direction). Initialised here
    # (not inside `if structural:`) because Pass 4 runs unconditionally.
    learned_pair_ids: set = set()

    if structural:
        # Pass 0: classify FT (funds transfer) lines via the user's identity
        identity = await user_identity(user_id)
        ft_txns = await transactions_col.find(
            {"user_id": user_id, "custom_category": None,
             "description": {"$regex": r"FT\s*$", "$options": "i"}},
            {"description": 1, "amount": 1, "transaction_type": 1, "category": 1, "account_id": 1},
        ).to_list(None)
        for t in ft_txns:
            signed = t["amount"] if t.get("transaction_type") == "credit" else -t["amount"]
            cat = classify_ft(t.get("description", ""), signed, identity, own_account_id=t.get("account_id"))
            if cat and t.get("category") != cat:
                await transactions_col.update_one(
                    {"_id": t["_id"], "custom_category": None},
                    {"$set": {"category": cat}},
                )
                updated += 1

        # Pass 1: credits on CC accounts → Transfer ONLY when text matches payment wording
        # (refunds and other credits are left as Income for the LLM path)
        CC_PAYMENT_RE = re.compile(
            r'payment received|thank you for.{0,15}payment|card payment received|'
            r'direct debit|faster payment|bank transfer|payment - thank you',
            re.I,
        )
        cc_ids = [d["_id"] async for d in accounts_col.find({"user_id": user_id, "type": "credit_card"}, {"_id": 1})]
        if cc_ids:
            cc_credits = await transactions_col.find(
                {"user_id": user_id, "account_id": {"$in": cc_ids},
                 "transaction_type": "credit", "category": "Income", "custom_category": None},
                {"_id": 1, "merchant_name": 1, "description": 1},
            ).to_list(None)
            cc_transfer_ids = []
            for t in cc_credits:
                text = ((t.get("merchant_name") or "") + " " + (t.get("description") or "")).strip()
                if CC_PAYMENT_RE.search(text):
                    cc_transfer_ids.append(t["_id"])
            if cc_transfer_ids:
                result = await transactions_col.update_many(
                    {"_id": {"$in": cc_transfer_ids}, "custom_category": None},
                    {"$set": {"category": "Transfer"}},
                )
                updated += result.modified_count

        # G438: balance transfers on a card account are transfers (card accounts only).
        if cc_ids:
            bt_rows = await transactions_col.find(
                {"user_id": user_id, "account_id": {"$in": cc_ids}, "custom_category": None,
                 "category": {"$ne": "Transfer"}},
                {"_id": 1, "merchant_name": 1, "description": 1},
            ).to_list(None)
            bt_ids = [t["_id"] for t in bt_rows
                      if is_card_balance_transfer(f"{t.get('merchant_name') or ''} {t.get('description') or ''}")]
            if bt_ids:
                result = await transactions_col.update_many(
                    {"_id": {"$in": bt_ids}, "custom_category": None}, {"$set": {"category": "Transfer"}},
                )
                updated += result.modified_count

        # G377: bank descriptions differ across the two legs. Use the same
        # evidence and one-to-one matching policy as the post-sync repair.
        # Amount/date coincidences, refunds and ambiguous repeats stay for review.
        from app.services.own_account_transfers import HISTORY_DAYS, active_separate_review_ids, select_unique_pairs
        kind_map = await get_category_kinds(user_id)
        movement_categories = {k for k in kind_map if kind_of(kind_map, k) == MOVEMENT}
        cutoff = datetime.utcnow() - timedelta(days=HISTORY_DAYS)  # naive-ok: Mongo bank dates are naive UTC
        pair_accounts = {a["_id"]: a async for a in accounts_col.find({"user_id": user_id})}
        all_txns = await transactions_col.find(
            {"user_id": user_id, "date": {"$gte": cutoff}, "is_pending": {"$ne": True}},
            {"description": 1, "merchant_name": 1, "amount": 1, "currency": 1,
             "transaction_type": 1, "date": 1, "category": 1,
             "account_id": 1, "custom_category": 1, "own_transfer_match": 1,
             "bank_code": 1,
             "first_seen": 1, "activity_date": 1},  # G468: the earliest known instant times a leg
        ).to_list(None)
        all_txns = [{**row, "currency": str(row.get("currency") or pair_accounts.get(row.get("account_id"), {}).get("currency") or "").upper()} for row in all_txns]
        learned_docs = await confirmed_transfer_pairs_col.find(
            {"user_id": user_id}, {"key_a": 1, "key_b": 1, "source": 1}
        ).to_list(None)
        from app.services.own_account_transfers import _learned_pair_keys
        learned = _learned_pair_keys(learned_docs)  # G442: AI-learned pairs held under their own normaliser
        queued_ids = await active_separate_review_ids(
            user_id, all_txns, pair_accounts, preference_collection=preferences_col, movement_categories=movement_categories,
        )
        transfer_pairs = select_unique_pairs(
            all_txns, pair_accounts, identity.get("name_tokens") or [], learned,
            movement_categories=movement_categories, exclude_ids=queued_ids,
        )
        learned_pair_ids = {t["_id"] for pair in transfer_pairs for t in pair}

        # Classification is applied by reconciliation after the generic
        # passes, preserving the pre-match category for later invalidation.

        # Pass 2.5: propagate manual overrides. Keyed on canonical_merchant_key
        # (not the raw lowercased description — no date/reference stripping at
        # all) so a correction on one dated statement line propagates to every
        # other row for the same merchant, not just byte-identical repeats.
        custom_txns = await transactions_col.find(
            {"user_id": user_id, "custom_category": {"$ne": None},
             "correction_scope": {"$nin": list(SCOPED_CORRECTION_KINDS)}},
            {"merchant_name": 1, "description": 1, "transaction_type": 1,
             "custom_category": 1, "correction_scope": 1},
        ).to_list(None)

        override_map: dict = defaultdict(Counter)
        for t in custom_txns:
            desc_key = canonical_merchant_key(t.get("merchant_name") or "", t.get("description") or "")
            if len(desc_key) >= 3:
                override_map[(desc_key, t.get("transaction_type", "debit"))][t["custom_category"]] += 1

        if override_map:
            no_custom = await transactions_col.find(
                {"user_id": user_id, "custom_category": None},
                {"_id": 1, "merchant_name": 1, "description": 1, "transaction_type": 1, "category": 1},
            ).to_list(None)
            for t in no_custom:
                if t["_id"] in learned_pair_ids:
                    # A learned-pair confirmation (POST /transactions/
                    # confirm-transfer-pair) is user intent too, and more
                    # specific than a key-level override propagated from some
                    # unrelated row that happens to share the same
                    # (canonical key, direction) — never let it clobber the
                    # Transfer this pass' own learned-pair pass just wrote.
                    continue
                desc_key = canonical_merchant_key(t.get("merchant_name") or "", t.get("description") or "")
                key = (desc_key, t.get("transaction_type", "debit"))
                if key not in override_map:
                    continue
                target_cat = override_map[key].most_common(1)[0][0]
                if t.get("category") != target_cat:
                    await transactions_col.update_one(
                        {"_id": t["_id"], "custom_category": None},
                        {"$set": {"category": target_cat}},
                    )
                    updated += 1

        # Pass 2.6 (G456, Kevin 2026-11-11): refine own-transfers by the two
        # ACCOUNT TYPES, through the one shared function
        # (account_kinds.own_transfer_leg_categories):
        #
        #   direction            | paying (debit) leg | receiving (credit) leg
        #   ----------------------|--------------------|-----------------------
        #   current -> savings   | Savings            | Transfer
        #   current -> card      | Debt               | Transfer
        #   savings -> current   | Transfer           | Transfer
        #   card -> current      | Transfer           | Transfer
        #   current -> current   | Transfer           | Transfer
        #   savings -> savings   | Transfer           | Transfer
        #
        # This is never "Income" — both legs are internal movements of the
        # user's own money. Savings/Debt are not in RAW_TRUELAYER_CATEGORIES,
        # so Pass 3 below leaves these rows alone.
        acct_lookup = {
            str(acc["_id"]): acc
            async for acc in accounts_col.find(
                {"user_id": user_id}, {"type": 1, "subtype": 1, "account_type": 1}
            )
        }
        from app.services.account_kinds import own_transfer_leg_categories

        refine_targets: dict = {}  # _id -> target category

        # 2.6a: transfer pairs matched in Pass 2 (c=credit leg, d=debit leg).
        # These pairs were just set to "Transfer" by Pass 2 in the DB; the
        # in-memory `c`/`d` dicts still hold their pre-Pass-2 category, so we
        # must NOT gate on category here (that stale read skips fresh pairs
        # on their first sync). The update_many below filters on the DB's
        # current category == "Transfer", which is the real guard.
        for c, d in transfer_pairs:
            debit_cat, credit_cat = own_transfer_leg_categories(
                acct_lookup.get(str(d.get("account_id"))), acct_lookup.get(str(c.get("account_id"))))
            if debit_cat != "Transfer":
                refine_targets[d["_id"]] = debit_cat
            if credit_cat != "Transfer":
                refine_targets[c["_id"]] = credit_cat

        # 2.6b: classify_ft own-account digit hits — resolve the matched
        # digit string back to the specific counterparty account via
        # own_map. Works in both directions: skip a txn if it is itself on
        # the savings/card account (that's the side that stays "Transfer");
        # otherwise it's the current-account leg, so stamp it with the
        # counterparty account's target.
        own_map = identity.get("own_map") or {}
        if own_map:
            transfer_txns = await transactions_col.find(
                {"user_id": user_id, "custom_category": None,
                 "category": "Transfer"},
                {"description": 1, "account_id": 1, "transaction_type": 1},
            ).to_list(None)
            for t in transfer_txns:
                ev = own_transfer_evidence(t.get("description") or "", identity, own_account_id=t.get("account_id"))
                if ev is None or ev["kind"] != "account":
                    continue  # G438: only a full sort code and number pair
                if t.get("transaction_type") != "debit":
                    continue  # G456: only a paying leg is ever more than Transfer
                target = own_transfer_leg_categories(
                    acct_lookup.get(str(t.get("account_id"))), acct_lookup.get(str(ev.get("account_id"))))[0]
                if target != "Transfer":
                    refine_targets.setdefault(t["_id"], target)

        if refine_targets:
            by_target: dict = defaultdict(list)
            for _id, target in refine_targets.items():
                by_target[target].append(_id)
            for target, ids in by_target.items():
                result = await transactions_col.update_many(
                    {"_id": {"$in": ids}, "custom_category": None, "category": "Transfer"},
                    {"$set": {"category": target}},
                )
                updated += result.modified_count

    # Pass 3: merchant rules on null/raw/Other
    raw_txns = await transactions_col.find(
        {"user_id": user_id, "custom_category": None,
         "$or": [{"category": None}, {"category": {"$in": list(RAW_TRUELAYER_CATEGORIES) + ["Other"]}}]},
        {"merchant_name": 1, "description": 1, "transaction_type": 1, "category": 1},
    ).to_list(None)

    # G532: the linked-loan evidence the ingest paths use, loaded once and only
    # when a credit is in this pass.
    _p3_identity = await user_identity(user_id) if any(
        r.get("transaction_type") == "credit" for r in raw_txns) else None

    for t in raw_txns:
        merchant = t.get("merchant_name") or ""
        description = t.get("description", "")
        txn_type = t.get("transaction_type", "debit")
        raw_cat  = t.get("category", "")

        if raw_cat == "TRANSFER":
            # G438: a raw provider TRANSFER tag is not trusted on its own (it is
            # put on any faster payment). G280: a rent payment is spending.
            if txn_type == "debit" and is_rent_payee(f"{merchant} {description}"):
                cat = "Rent"
            else:
                cat = rule_categorise_directed(merchant, description, is_credit=txn_type == "credit",
                                               identity=_p3_identity) or (
                    "Income" if txn_type == "credit" else "Other")
        elif txn_type == "credit" and raw_cat in ("CREDIT", None):
            # Own-account transfers are already caught above (raw TRANSFER) and by the
            # FT/identity rule. A remaining incoming credit is income unless a rule
            # refines it (e.g. a merchant refund nets against its category).
            _match = rule_categorise_directed(merchant, description, is_credit=True, identity=_p3_identity)
            cat = _match if _match else "Income"
        else:
            cat = rule_categorise_directed(merchant, description, is_credit=False)
            if cat is None and raw_cat in RAW_TRUELAYER_CATEGORIES:
                cat = "__clear__"

        if cat == "__clear__":
            await transactions_col.update_one({"_id": t["_id"], "user_id": user_id, "custom_category": None}, {"$set": {"category": None}})
            updated += 1
        elif cat:
            await transactions_col.update_one({"_id": t["_id"], "user_id": user_id, "custom_category": None}, {"$set": {"category": cat}})
            updated += 1

    # Pass 3.4: learned merchant cache (persisted LLM + user decisions)
    # Load global entries (no uid field) + user-scoped entries for this user.
    # User-scoped entries take priority (name-based decisions must not cross users).
    # Global entries are gated to VALID_CATEGORIES only (the Firewall Rule — a
    # custom category is one user's private vocabulary); user-scoped entries
    # may also carry this user's OWN custom categories (Padel, Golf, ...).
    allowed_cats = await user_allowed_categories(user_id)
    all_cache_docs = await merchant_categories_col.find(
        {"$or": [{"uid": {"$exists": False}}, {"uid": user_id}]},
        {"category": 1, "uid": 1},
    ).to_list(None)
    cache: dict[str, str] = {}
    user_cache: dict[str, str] = {}
    for d in all_cache_docs:
        cat = d.get("category")
        is_user_scoped = d.get("uid") == user_id
        if is_user_scoped:
            if cat not in allowed_cats:
                continue
        elif cat not in VALID_CATEGORIES:
            continue
        raw_id: str = d["_id"]
        if is_user_scoped:
            # User-scoped: strip the "uid::" prefix to get bare normalised key
            bare = raw_id[len(user_id) + 2:] if raw_id.startswith(f"{user_id}::") else raw_id
            user_cache[bare] = cat
        else:
            cache[raw_id] = cat
    # Merge: user-scoped wins
    merged_cache = {**cache, **user_cache}
    if merged_cache:
        cache_txns = await transactions_col.find(
            {"user_id": user_id, "custom_category": None,
             "$or": [{"category": None}, {"category": {"$in": list(RAW_TRUELAYER_CATEGORIES) + ["Other"]}}]},
            {"merchant_name": 1, "description": 1, "category": 1, "transaction_type": 1},
        ).to_list(None)
        for t in cache_txns:
            cat = merged_cache.get(canonical_merchant_key(t.get("merchant_name") or "", t.get("description") or ""))
            # A cache is an automatic suggestion, including a user-scoped LLM
            # result. Never turn a debit into Income through it. Explicit user
            # choices propagate separately in Pass 4 and retain their
            # direction-scoped semantics.
            cat = automatic_category_for_direction(cat, t.get("transaction_type"))
            if cat and t.get("category") != cat:
                await transactions_col.update_one(
                    {"_id": t["_id"], "custom_category": None},
                    {"$set": {"category": cat}},
                )
                updated += 1

    # Pass 3.45 (G316): stored per-user vendor decisions. A user with custom
    # categories gets their own category for a merchant from the vendor
    # directory description (see app.services.vendor_directory), which beats a
    # broad keyword match from Pass 3. Cache-only: no network and no model here,
    # the sync-time ladder (categorise_others_bg) is what makes new decisions.
    # Runs BEFORE user rules and Pass 4 so a rule or a user's own correction
    # still wins. A no-op for every user with no stored decisions.
    try:
        from app.services.vendor_directory import apply_decisions_for_user
        updated += await apply_decisions_for_user(user_id)
    except Exception:
        log.exception("apply_rules_bulk: vendor decisions pass failed for %s", user_id)

    # Pass 3.5: explicit user-defined rules, not machine suggestions. These
    # retain the user's chosen category, including an Income reversal rule.
    user_rules = await user_rules_col.find({"uid": user_id}).to_list(None)
    generic_rules = [rule for rule in user_rules if rule.get("kind") != TYPED_RULE_KIND]
    if generic_rules:
        no_custom = await transactions_col.find(
            {"user_id": user_id, "custom_category": None},
            {"_id": 1, "merchant_name": 1, "description": 1, "category": 1},
        ).to_list(None)
        for t in no_custom:
            text = " ".join(filter(None, [t.get("merchant_name"), t.get("description")])).lower()
            for rule in generic_rules:
                try:
                    if re.search(rule["pattern"], text, re.IGNORECASE):
                        if t.get("category") != rule["category"]:
                            await transactions_col.update_one(
                                {"_id": t["_id"], "user_id": user_id, "custom_category": None}, {"$set": {"category": rule["category"]}}
                            )
                            updated += 1
                        break
                except re.error:
                    continue

    # Typed future correction rules use exact stored identity, direction and
    # currency. They run after legacy regex rules and stamp custom_category,
    # which preserves their precedence through the rest of this pass.
    updated += await apply_scoped_correction_rules(
        user_id, user_rules, learned_pair_ids=learned_pair_ids,
    )

    # Pass 4: propagate custom_category to auto-categorised transactions. Keyed
    # on canonical_merchant_key (not the raw lowercased field — no date/
    # reference stripping at all), tried against merchant_name and description
    # independently so either field alone can still resolve a match.
    #
    # G139: the MOST RECENT correction per (key, transaction_type) wins.
    # `transactions_col.find(...).to_list(None)` returns rows in Mongo's
    # natural (insertion/on-disk) order, which has no guaranteed relationship
    # to when the user actually made each correction — proven against
    # Kevin's own history, where a single Playtomic row corrected to "Golf"
    # on 2026-06-11 sorted before six later rows corrected to "Padel" between
    # 2026-06-26 and 2026-09-22, so the stale June decision won permanently
    # under the old "first key seen wins" rule below.
    #
    # Recency here means DECISION recency, not purchase recency — sorting on
    # each row's own transaction `date` alone would fix Kevin's instance (his
    # corrections happened to correlate with transaction dates) but not the
    # class: a user who corrects an OLDER-dated row after a NEWER-dated one
    # has their latest intent lose under a pure date-sort. `teaching_decision_
    # times` (see its own docstring for the full rationale, the bulk-
    # correction handling, and the residual limitation) returns the real
    # correction timestamp from teaching_events_col per transaction id; only
    # a row with no matching event — a pre-teaching_events_col correction, or
    # one whose event has aged out of that collection's 365-day TTL — falls
    # back to its persisted custom_category_at stamp, then its transaction
    # date for legacy rows without either record of the decision time.
    #
    # Fetch user_overrides FIRST and skip the teaching_events_col round trip
    # entirely when it's empty — Pass 4 runs unconditionally on every sync
    # (and several lighter paths besides), so a user with no corrections at
    # all (every brand-new signup, until their first PATCH) would otherwise
    # pay for a query with nothing to sort, on a project with a documented
    # cold-start performance problem. An empty `_decision_time` map behaves
    # identically to the fail-soft path `teaching_decision_times` already
    # returns on error — every lookup below just falls through to `date`.
    user_overrides = await transactions_col.find(
        {"user_id": user_id, "custom_category": {"$ne": None},
         "correction_scope": {"$nin": list(SCOPED_CORRECTION_KINDS)}},
        {"merchant_name": 1, "description": 1, "custom_category": 1,
         "custom_category_at": 1, "transaction_type": 1, "date": 1,
         "correction_scope": 1},
    ).to_list(None)
    _decision_time = await teaching_decision_times(user_id) if user_overrides else {}
    user_overrides.sort(
        key=lambda h: h.get("custom_category_at") or _decision_time.get(h["_id"]) or h.get("date") or datetime.min,
        reverse=True,
    )

    override_map2: dict[tuple[str, str], str] = {}
    for h in user_overrides:
        cat = h["custom_category"]
        txn_type = h.get("transaction_type", "")
        for norm in (
            canonical_merchant_key(h.get("merchant_name") or "", ""),
            canonical_merchant_key("", h.get("description") or ""),
        ):
            map_key = (norm, txn_type)
            if len(norm) >= 3 and map_key not in override_map2:
                override_map2[map_key] = cat

    if override_map2:
        all_auto = await transactions_col.find(
            {"user_id": user_id, "custom_category": None},
            {"_id": 1, "merchant_name": 1, "description": 1, "category": 1, "transaction_type": 1},
        ).to_list(None)
        for t in all_auto:
            if t["_id"] in learned_pair_ids:
                # Same guard as Pass 2.5 above, and for the same reason — a
                # learned-pair confirmation is more specific than a
                # key-level override propagated from an unrelated row.
                continue
            txn_type = t.get("transaction_type", "")
            for norm in (
                canonical_merchant_key(t.get("merchant_name") or "", ""),
                canonical_merchant_key("", t.get("description") or ""),
            ):
                desired = override_map2.get((norm, txn_type)) if len(norm) >= 3 else None
                if desired:
                    if t.get("category") != desired:
                        await transactions_col.update_one(
                            {"_id": t["_id"], "user_id": user_id, "custom_category": None}, {"$set": {"category": desired}}
                        )
                        updated += 1
                    break

    # Generic rules must not undo an explicit pair decision either. Only
    # structural sync passes discover new automatic matches.
    from app.services.own_account_transfers import reconcile_own_account_transfers
    updated += await reconcile_own_account_transfers(
        user_id, transaction_collection=transactions_col,
        account_collection=accounts_col, pair_collection=confirmed_transfer_pairs_col,
        profile_collection=user_profiles_col, movement_categories=movement_categories if structural else None,
        preference_collection=preferences_col,
        confirmed_only=not structural,
    )

    # G390: categories may have changed under the stored transfer-review
    # candidates; the next read (or the pipeline's own refresh) rebuilds them.
    from app.services import transfer_review_store
    await transfer_review_store.mark_stale(user_id)
    return updated


async def _rule_match_candidates(
    user_id: str, compiled: re.Pattern, category: str, exclude_id=None,
) -> list[dict]:
    """The one matching definition shared by `apply_single_rule` (which
    writes) and `count_rule_matches` (a read-only preview, added
    2026-08-30 for Penny's `propose_recategorise_transaction` "always"
    scope — see PENNY_TOOLS.md's 2026-08-30 recategorisation amendment).
    Returns `{id, previous_category}` for every transaction the pattern
    matches whose category would actually change — same candidate query
    (`custom_category: None`, i.e. never manually corrected before) and
    the same "already this category" skip, so a proposal's stated blast
    radius can never disagree with what applying the rule for real does.

    `exclude_id` (default None, `apply_single_rule` never passes it) lets
    a caller drop one transaction id from the candidate set before
    matching. Only `count_rule_matches` uses this, for exactly one reason:
    Penny's "always" proposal PATCHes its own primary transaction FIRST at
    execute time (setting `custom_category`), the same two-step sequence
    the app's own TeachingSheet already follows (commit the category, THEN
    offer "Always"), so that row's `custom_category` is no longer None by
    the time the rule's bulk pass runs and it is naturally excluded from
    THAT pass already — excluding it here too keeps the propose-time
    preview count honestly matching what execute will really do, rather
    than double-counting the primary transaction as one of the "past"
    ones."""
    # G358: a row is a candidate when it has no manual category, or only a
    # GENERIC one ("", "Other", "Uncategorised": the user said "not sure",
    # e.g. an undo that PATCHed the original Other back). A SPECIFIC manual
    # category is never overridden. Scope: `transactions_col` only; statement
    # and Yapily rows are outside the rule engine today.
    candidates = await transactions_col.find(
        {"user_id": user_id, "custom_category": {"$in": [None, "", *GENERIC_MANUAL_CATEGORIES]}},
        {"_id": 1, "merchant_name": 1, "description": 1, "category": 1, "custom_category": 1},
    ).to_list(None)
    matched: list[dict] = []
    for t in candidates:
        if exclude_id is not None and t["_id"] == exclude_id:
            continue
        text = " ".join(filter(None, [t.get("merchant_name"), t.get("description")])).lower()
        if not compiled.search(text):
            continue
        # Effective category before the change (custom_category || category).
        prev = t.get("custom_category") or t.get("category")
        if prev == category:
            continue
        matched.append({"id": t["_id"], "previous_category": prev})
    return matched


async def apply_single_rule(user_id: str, pattern: str, category: str) -> list[dict]:
    """Apply ONE newly-created rule (mirrors apply_rules_bulk's Pass 3.5, but
    scoped to a single pattern) synchronously, and return {id,
    previous_category} for every row it changes.

    Fix-round HIGH finding: the "Always" propagation offer used to fire this
    same matching as a fire-and-forget task with no record of what it
    touched, so the undo toast could only revert the one transaction the
    sheet was open on — every other matching sibling stayed silently
    recategorised even after "Undo". Running it here, awaited, with a return
    value lets the caller revert every affected row precisely.
    """
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return []
    matched = await _rule_match_candidates(user_id, compiled, category)
    stamp = datetime.utcnow()  # naive-ok: UTC instant compared only against other stamps
    for m in matched:
        # Set the rule's category AND clear any generic manual category so the
        # rule's category is the effective one (custom_category_at is kept as
        # history; rule_applied_at records this change).
        await transactions_col.update_one(
            {"_id": m["id"]},
            {"$set": {"category": category, "custom_category": None, "rule_applied_at": stamp}},
        )
    if matched:
        # G390: rows were recategorised, so the stored transfer-review
        # candidates are stale for every caller (create_rule's refetch too).
        from app.services import transfer_review_store
        await transfer_review_store.mark_stale(user_id)
    return matched


async def count_rule_matches(user_id: str, pattern: str, category: str, exclude_id=None) -> int:
    """Read-only preview count for a rule NOT YET created — the exact same
    matching definition `apply_single_rule` itself uses (`_rule_match_
    candidates`), so it never writes and can never disagree with what
    actually applying the rule would do. Added 2026-08-30 for Penny's
    `propose_recategorise_transaction` "always" scope, so its proposal's
    consequence line can state a real blast-radius count (ENGINE.md: rules
    are engine-proposed with blast radius shown, never auto-applied)
    before the user has confirmed anything. `exclude_id` — see
    `_rule_match_candidates`'s own doctrine comment."""
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return 0
    matched = await _rule_match_candidates(user_id, compiled, category, exclude_id=exclude_id)
    return len(matched)


async def categorise_others_bg(uid: str) -> int:
    """LLM-classify transactions still on None/Other across all collections.

    G316: first runs the vendor-directory ladder for users who have custom
    categories (a no-op for everyone else). It lives here because every sync
    path already calls this right after `apply_rules_bulk`."""
    ladder_updated = 0
    try:
        from app.services.vendor_directory import run_vendor_ladder
        ladder_updated = (await run_vendor_ladder(uid)).get("rows_updated", 0)
    except Exception:
        log.exception("categorise_others_bg: vendor ladder failed for %s", uid)
    if ladder_updated:
        from app.services import transfer_review_store
        await transfer_review_store.mark_stale(uid)
    if not OPENROUTER_API_KEY:
        return ladder_updated
    identity = await user_identity(uid)
    owner_name = " ".join(t.capitalize() for t in identity["name_tokens"]) if identity["name_tokens"] else None
    # This user's own vocabulary (VALID_CATEGORIES + their custom categories,
    # e.g. Padel) — so the model can propose a name the user actually coined,
    # instead of being limited to the 19 shared built-ins.
    allowed_cats = await user_allowed_categories(uid)

    col_map = [transactions_col, statement_transactions_col]
    # Structural / money-to-self categories (Transfer, Savings, Debt, Investment) are
    # assigned deterministically by earlier passes (Pass 2 / 2.6) and must never be
    # something the LLM guesses at — exclude them from the list it's allowed to pick.
    cat_list = ", ".join(c for c in allowed_cats if c not in {"Transfer", "Savings", "Debt", "Investment"})
    _name_clause = (
        f"- The account owner's name is {owner_name}. "
        "A credit into a bank account whose text does NOT reference the owner's name → Income. "
        "A credit that DOES reference the owner's own name is their own money moving, never Income.\n"
    ) if owner_name else ""
    prompt_prefix = (
        "You are a UK personal finance assistant categorising bank transactions.\n"
        "Each line is tagged [OUT] (a debit, money leaving the account) or [IN] (a credit, money "
        "entering the account).\n"
        f"Assign each to exactly one of: {cat_list}.\n"
        "Rules:\n"
        "- Eating Out: restaurants, cafes, takeaways, delivery apps\n"
        "- Transport: trains, buses, taxis, Uber, parking, fuel, car-related services\n"
        "- Shopping: retail, online stores, non-food goods, homeware\n"
        "- Bills: utilities, broadband, mobile, insurance, council tax\n"
        "- Rent: rent paid to a landlord, letting agent or housing association\n"
        "- Subscriptions: streaming, software, recurring digital memberships\n"
        "- Health: hospitals, pharmacies, gyms, dentists, medical services\n"
        "- Travel: flights, hotels, holidays\n"
        "- Income: salary, refunds, cashback, money received from people. An [OUT] line can NEVER "
        "be Income, no matter what the text says\n"
        f"{_name_clause}"
        "- Other: only if genuinely unclassifiable\n"
        "Reply ONLY with JSON: {\"1\": \"Category\", \"2\": \"Category\", ...}\n\nTransactions:\n"
    )

    total_updated = 0
    for col in col_map:
        batch = await col.find(
            {"user_id": uid, "custom_category": None, "ai_attempted": {"$ne": True},
             "category": {"$in": [None, "Other"]}},
            {"merchant_name": 1, "description": 1, "transaction_type": 1},
        ).to_list(80)

        if not batch:
            continue

        # Keyed on (label, direction) rather than label alone — the same merchant
        # text can legitimately appear as both a debit and a credit (e.g. a
        # refund vs. the original purchase), and collapsing them would hide the
        # direction signal the model needs (see prompt_prefix above).
        seen: dict[tuple[str, str], list] = {}
        for t in batch:
            label = ((t.get("merchant_name") or "") + " " + (t.get("description") or "")).strip()[:100]
            direction = "IN" if t.get("transaction_type") == "credit" else "OUT"
            seen.setdefault((label, direction), []).append(t["_id"])

        unique_keys = list(seen.keys())
        lines = "\n".join(f"{i+1}. [{d}] {lbl}" for i, (lbl, d) in enumerate(unique_keys))

        try:
            async with httpx.AsyncClient(timeout=30) as http:
                r = await openrouter_chat(
                    {"model": "anthropic/claude-haiku-4-5", "max_tokens": 600, "temperature": 0,
                     "messages": [{"role": "user", "content": prompt_prefix + lines}]},
                    user_id=uid, pipeline="categorisation", client=http,
                )
            data = r.json()
            if "choices" not in data:
                continue
            raw = data["choices"][0]["message"]["content"].strip()
            if raw.startswith("```"):
                raw = re.sub(r'^```(?:json)?\s*', '', raw)
                raw = re.sub(r'\s*```\s*$', '', raw).strip()
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if not m:
                continue
            classifications: dict = json.loads(m.group())
        except Exception:
            await col.update_many(
                {"_id": {"$in": [t["_id"] for t in batch]}},
                {"$set": {"ai_attempted": True}},
            )
            continue

        for i, key in enumerate(unique_keys):
            label, _direction = key
            cat = classifications.get(str(i + 1))
            cat = automatic_category_for_direction(cat, "credit" if _direction == "IN" else "debit") or "Other"
            if cat in {"Transfer", "Savings", "Debt", "Investment"}:
                # Defensive: these are structural/money-to-self categories the LLM was
                # never offered (see cat_list above) but may still hallucinate. Never
                # let a hallucinated answer land here — fall back to Other.
                cat = "Other"
            final = cat if (cat and cat in allowed_cats) else None
            update: dict = {"ai_attempted": True}
            if final and final != "Other":
                update["category"] = final
                # A custom category (Padel, ...) is this user's private
                # vocabulary — scope the cache write to them (Firewall Rule).
                # A built-in category MAY go global, but only after the KIND
                # and PERSON/REFERENCE gates inside cache_merchant both pass
                # (see its docstring — the MAINGI KM incident this closes).
                # G404: the first judgement for a key stands. When the cache
                # refuses this write, the rows take the standing category.
                ckey = canonical_merchant_key("", label)
                written = await cache_merchant(
                    ckey, final, "llm",
                    uid=uid, prefer_global=final in VALID_CATEGORIES,
                )
                if written is False:
                    standing = await _stored_category(uid, ckey)
                    if standing and standing in allowed_cats and standing != "Other":
                        final = standing
                        update["category"] = final
                total_updated += len(seen[key])
            await col.update_many({"_id": {"$in": seen[key]}, "user_id": uid, "custom_category": None}, {"$set": update})

        reached_ids = {_id for ids in seen.values() for _id in ids}
        all_ids = {t["_id"] for t in batch}
        missed = list(all_ids - reached_ids)
        if missed:
            await col.update_many({"_id": {"$in": missed}}, {"$set": {"ai_attempted": True}})

    if total_updated:
        from app.services import transfer_review_store
        await transfer_review_store.mark_stale(uid)
    return total_updated + ladder_updated


async def llm_name_check(uid: str) -> int:
    # G404: no production caller today. If it is wired in, it needs the
    # standing-category check first (cache_merchant may refuse its write).
    """LLM pass that judges whether a transaction references the account owner's name.

    Prefilter: any transaction (custom_category=None, not already Transfer) whose
    merchant/description has a >=3-char prefix overlap with any name token, OR whose
    text contains a standalone initial matching a name token's first letter.
    LLM: batched Haiku call asking whether the text references the owner; result
    stored in user-scoped cache so decisions never leak between users.
    Returns count of updated transactions.
    """
    if not OPENROUTER_API_KEY:
        return 0

    identity = await user_identity(uid)
    name_tokens = identity["name_tokens"]
    if not name_tokens:
        return 0

    owner_name = " ".join(t.capitalize() for t in name_tokens)
    # This user's own vocabulary (VALID_CATEGORIES + their custom categories)
    # so the model can propose a name the user actually coined (e.g. Padel).
    allowed_cats = await user_allowed_categories(uid)
    cat_list = ", ".join(allowed_cats)

    # --- Prefilter: pull candidates from transactions_col only (primary data source)
    candidates_raw = await transactions_col.find(
        {"user_id": uid, "custom_category": None,
         "category": {"$nin": ["Transfer"]}},
        {"merchant_name": 1, "description": 1, "transaction_type": 1,
         "amount": 1, "category": 1},
    ).to_list(None)

    # Python-side fuzzy prefilter using existing _name_token_hits
    candidates = []
    for t in candidates_raw:
        text = ((t.get("merchant_name") or "") + " " + (t.get("description") or "")).strip()
        # Also check for standalone initials of any name token
        hits = _name_token_hits(text, name_tokens)
        if hits:
            candidates.append(t)
            continue
        # Standalone initial check
        words = re.split(r"[^a-zA-Z]+", text.lower())
        initials = {tok[0] for tok in name_tokens if tok}
        if any(w for w in words if len(w) == 1 and w in initials):
            candidates.append(t)

    log = logging.getLogger(__name__)
    log.info("llm_name_check uid=%s prefilter_candidates=%d", uid, len(candidates))

    if not candidates:
        return 0

    # --- Batch LLM calls (up to 40 per call)
    BATCH_SIZE = 40
    total_updated = 0
    flip_counts: dict[str, int] = {}
    spot_examples: list[dict] = []

    prompt_prefix = (
        f"The account owner's full name is: {owner_name}.\n"
        "For each transaction below, decide:\n"
        "1. Does this transaction's text reference the account owner's name "
        "(full name, first name only, last name only, initials, or truncated)?\n"
        "   - If YES and it is a credit (money in) → Transfer (between own accounts)\n"
        "   - If YES and it is a debit (money out) → Transfer\n"
        "2. If NO reference to the owner's name:\n"
        "   - A credit into a bank account (money in, not from owner) → Income\n"
        f"   - Otherwise assign the best category from: {cat_list}\n"
        "Reply ONLY with JSON: {\"1\": \"Category\", \"2\": \"Category\", ...}\n\n"
        "Transactions:\n"
    )

    for batch_start in range(0, len(candidates), BATCH_SIZE):
        batch = candidates[batch_start: batch_start + BATCH_SIZE]

        lines_data = []
        for t in batch:
            direction = "credit (money in)" if t.get("transaction_type") == "credit" else "debit (money out)"
            amt = t.get("amount", 0)
            desc = ((t.get("merchant_name") or "") + " " + (t.get("description") or "")).strip()[:120]
            lines_data.append({"id": t["_id"], "desc": desc, "direction": direction, "transaction_type": t.get("transaction_type"), "amount": amt, "old_cat": t.get("category")})

        lines_text = "\n".join(
            f"{i+1}. [{d['direction']}, £{d['amount']:.2f}] {d['desc']}"
            for i, d in enumerate(lines_data)
        )

        try:
            async with httpx.AsyncClient(timeout=30) as http:
                r = await openrouter_chat(
                    {
                        "model": "anthropic/claude-haiku-4-5",
                        "max_tokens": 600,
                        "temperature": 0,
                        "messages": [{"role": "user", "content": prompt_prefix + lines_text}],
                    },
                    user_id=uid, pipeline="categorisation_owner", client=http,
                )
            data = r.json()
            if "choices" not in data:
                continue
            raw = data["choices"][0]["message"]["content"].strip()
            if raw.startswith("```"):
                raw = re.sub(r'^```(?:json)?\s*', '', raw)
                raw = re.sub(r'\s*```\s*$', '', raw).strip()
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if not m:
                continue
            classifications: dict = json.loads(m.group())
        except Exception as exc:
            log.warning("llm_name_check batch error: %s", exc)
            continue

        for i, d in enumerate(lines_data):
            cat = automatic_category_for_direction(classifications.get(str(i + 1)), d["transaction_type"])
            if not cat or cat not in allowed_cats:
                continue
            if cat in WORDING_NEVER_OWN_MONEY:
                continue  # G438: a model's reading of a name is a question, never an own transfer
            old_cat = d["old_cat"]
            if cat == old_cat:
                continue
            # Apply
            result = await transactions_col.update_one(
                {"_id": d["id"], "custom_category": None},
                {"$set": {"category": cat}},
            )
            if result.modified_count:
                total_updated += 1
                flip_key = f"{old_cat or 'None'} → {cat}"
                flip_counts[flip_key] = flip_counts.get(flip_key, 0) + 1
                # Cache user-scoped so future syncs don't re-ask
                norm_key = canonical_merchant_key("", d["desc"])
                if len(norm_key) >= 3:
                    await cache_merchant(norm_key, cat, "llm", uid=uid)
                # Collect up to 5 spot-check examples
                if len(spot_examples) < 5:
                    spot_examples.append({
                        "description": d["desc"],
                        "direction": d["direction"],
                        "amount": d["amount"],
                        "old_category": old_cat,
                        "new_category": cat,
                    })

    log.info(
        "llm_name_check uid=%s examined=%d flips=%s examples=%s",
        uid, len(candidates), flip_counts, spot_examples,
    )
    return total_updated
