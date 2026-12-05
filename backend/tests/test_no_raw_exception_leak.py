"""A31: structural guard against raw exception text reaching a caller.

An exception message is written for a developer (it can carry a file path, a
query fragment, a driver-level detail, or a value that merely happened to be
in scope). It is never a designed user-facing string. This scan finds every
`except ... as <name>:` handler in `app/routers`, `app/services`, and
`app/core`, then flags any `return` or `raise` in that handler's body whose
value embeds `<name>` — whether via `str(name)`, an f-string `{name}`,
attribute access like `name.detail`, or a bare reference.

This is deliberately structural rather than a list of today's known sites:
it walks the AST looking for the SHAPE of the bug (an except-bound name
flowing into a returned/raised value), so a brand new occurrence added in a
future change trips it exactly the same way the original ~30 sites did.

Two things it does NOT flag, on purpose:
  * `except X as e: raise SomeError(...) from e` — chaining via `cause` only
    (not embedding `e`'s text in the message) is the correct, idiomatic way
    to preserve the traceback without leaking the message.
  * `logger.exception(...)` / `logger.warning("...%s", e)` calls — these are
    bare expression statements, not `return`/`raise`, so the exception text
    stays in the log, which is exactly where it belongs.

ALLOWLIST: a handful of sites forward an exception whose message was
authored BY THIS CODEBASE for exactly this purpose (a custom domain
exception, e.g. `BacklogError`, `BillingError`, `McpError`, `_CalcError`, or
`HTTPException` raised by one of our own `_validate_*`/`_normalise_*`
helpers). Forwarding `str(exc)` for one of those is not the leak this test
guards against — the message was designed to be caller-facing at the point
it was raised, and reads like the rest of Penny's / the app's copy. Each
entry below is deliberate; if you're adding a NEW allowlist entry, first
convince yourself the forwarded exception type is one this codebase
authors itself, not a system/library exception whose wording we don't
control.
"""
import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ["app/routers", "app/services", "app/core"]

# (path relative to backend/, 1-indexed line number of the return/raise)
ALLOWLIST: set[tuple[str, int]] = {
    # app.services.backlog.BacklogError — "Raised for any user/caller-facing
    # failure (unknown id, bad enum)" per its own docstring; owner-only
    # /ops/go-live admin surface.
    ("app/routers/ops.py", 248),
    ("app/routers/ops.py", 272),
    # E10: app.services.runtime_settings.SettingError, raised only by that
    # module's own validate() with an authored message ("Must be at most 40.").
    ("app/routers/ops.py", 447),
    # ValueError raised by app.services.spend_impact.compute_intent_preview /
    # app.services.checkpoints.delete_intent with an authored message
    # ("'<category>' is not currently over usual, nothing to preview", etc.)
    # G513 adds the build-version pin above these unchanged validation forwards.
    ("app/routers/spend_verdict.py", 139),
    ("app/routers/spend_verdict.py", 155),
    # ValueError raised by app.services.checkpoints.create_checkpoint /
    # record_intent / update_checkpoint (G242 PATCH) with an authored message
    # ("ref must be a non-empty category name", "aim_amount must be a
    # number", "answer must be 'one_off' or 'new_normal'", etc.)
    # G286 adds history/evidence routes above the existing PATCH and intent
    # handlers. Same three authored validation forwards, new line positions.
    ("app/routers/checkpoints.py", 42),
    ("app/routers/checkpoints.py", 98),
    ("app/routers/checkpoints.py", 145),
    # app.services.broadcast.BroadcastError — admin-only broadcast compose/
    # send, authored messages only.
    ("app/routers/broadcast.py", 94),
    ("app/routers/broadcast.py", 108),
    # app.services.billing.BillingError — "Base class for billing-service
    # errors that should surface to the caller as a 400" per its own
    # docstring; every raise site is a static, authored string.
    ("app/routers/billing.py", 173),
    ("app/routers/billing.py", 196),
    # ValueError raised by app.core.subscription.grant_pack with an authored
    # message ("pack_id must be one of: ..."); admin-only endpoint.
    ("app/routers/subscription.py", 334),
    ("app/routers/subscription.py", 366),
    # app.services.safe_calc._CalcError — "Internal only" per its own
    # docstring, every raise site in that module is a static, authored,
    # already-calm string written for this exact Penny-facing surface.
    ("app/services/safe_calc.py", 237),  # G241: _clean_inputs rejection, same authored _CalcError sentences
    ("app/services/safe_calc.py", 250),
    ("app/services/safe_calc.py", 542),  # G245: future_value surfaces its own authored _CalcError sentence
    # app.routers.mcp.McpError — the MCP JSON-RPC error contract IS
    # (code, message, data); every raise site is a static, authored string.
    # A90 (2026-09-22) added version-negotiation and top-level JSON-RPC
    # envelope-validation helpers earlier in this file
    # (SUPPORTED_PROTOCOL_VERSIONS/_negotiate_protocol_version,
    # _has_valid_jsonrpc_id_type/_jsonrpc_envelope_error), A91 added
    # content-sanitisation helpers earlier still, and A84's rework added
    # the resolve_mcp_principal tombstone check (is_revoked) earlier
    # again; none of these is a new exception site. Line re-derived
    # empirically post-merge (AST scan of the merged file), not carried
    # forward from any one branch.
    ("app/routers/mcp.py", 658),
    # penny_tools.py: `except HTTPException as e: return _tool_error(str(e.detail))`
    # / `return {"error": str(e.detail)}` — forwarding HTTPException.detail
    # raised by our own _validate_*/_normalise_* helpers a few lines above
    # (app.routers.allocations, app.routers.commitments, app.routers.card_terms,
    # app.routers.allocations.fill_candidates, app.routers.transactions
    # source-scope resolution), never a caught system/library exception.
    # G80 (2026-09-16) shifted every line below by +13: the reframed
    # money-basics/page-explainer copy sweep added lines earlier in this
    # file (the "upcoming" explain entry and expanded insights/debt/grow
    # copy), none of these are new exception sites. A98 (2026-09-21) then
    # shifted every line below by -6, removing the Kenya region's
    # get_user_region import and its two KES/GBP home-currency branches
    # earlier in this file; likewise not new exception sites. G159
    # (2026-09-28) merged main into this branch: main gained unrelated
    # content earlier in the file (independent of G159's own
    # `engine_build`/`_load_cashflow_cache` stamp change) which shifted
    # every line below again. Re-derived empirically post-merge by an AST
    # scan of the merged file (the same scan this test runs), not by
    # arithmetic on either side's shift comment.
    ("app/services/penny_tools.py", 5315),
    ("app/services/penny_tools.py", 5480),  # ValueError from compute_intent_preview, see above
    # G341 adds five lines for the legacy explainer alias; each entry still
    # points to the identical authored return expression, verified against
    # the pre-change source. No handler or exception policy changed.
    # G296 and A170 shift these same authored HTTPException forwards;
    # no handlers or exceptions changed. Entries map to identical source lines.
    ("app/services/penny_tools.py", 6022),
    ("app/services/penny_tools.py", 6042),
    ("app/services/penny_tools.py", 6078),
    ("app/services/penny_tools.py", 6101),
    ("app/services/penny_tools.py", 6243),
    ("app/services/penny_tools.py", 6248),
    ("app/services/penny_tools.py", 6253),
    ("app/services/penny_tools.py", 6351),
    ("app/services/penny_tools.py", 6356),
    ("app/services/penny_tools.py", 6361),
    ("app/services/penny_tools.py", 7302),
    ("app/services/penny_tools.py", 8011),
    ("app/services/penny_tools.py", 8025),
    ("app/services/penny_tools.py", 8069),  # G412: authored HTTPException detail from the card-terms route validator
    # app.services.billing._handle_checkout_completed: `str(exc)` here is an
    # authored ValueError message from grant_pack (see above), returned as
    # the body of a Stripe *webhook* response — read by Stripe's own retry
    # logic / dashboard, never rendered to an end user. Ambiguous by the
    # letter of "reaches an HTTP response body", allowlisted rather than
    # silently skipped; tighten this if the webhook response is ever
    # surfaced anywhere a person reads it.
    ("app/services/billing.py", 554),
    # G351: goal_schedule.validate raises ValueError with messages authored in
    # app/services/goal_schedule.py ("The end date is before the start date."),
    # forwarded to the user as a 400 or a Penny tool error; the HTTPException
    # sites below carry commitments._validate_name's authored detail.
    # G492 shortens stored card-plan attachment above this unchanged helper;
    # same authored validation forward, verified against the base AST.
    ("app/routers/commitments.py", 1332),
    ("app/services/penny_goal_schedule.py", 506),
    ("app/services/penny_goal_schedule.py", 1015),
    ("app/services/penny_goal_schedule.py", 1066),
    ("app/services/penny_goal_schedule.py", 1145),
    ("app/services/penny_goal_schedule.py", 1186),
    # G472: penny_card_offers.OfferEditError carries sentences written in that module for the person
    # ("This card has no offer with id ..."), and the HTTPException detail is card_terms._normalise_promos'
    # own authored text ("at most 4 promo rates"); neither is a system or library exception.
    ("app/services/penny_card_offers.py", 407),
    ("app/services/penny_card_offers.py", 451),
    ("app/services/penny_card_offers.py", 453),
    ("app/services/penny_card_offers.py", 506),
}


def _iter_py_files():
    for d in SCAN_DIRS:
        base = BACKEND_ROOT / d
        if not base.exists():
            continue
        yield from sorted(base.rglob("*.py"))


def _name_in_subtree(node: ast.AST, bound_name: str) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and sub.id == bound_name:
            return True
    return False


def _scan_file(path: Path) -> list[tuple[int, str]]:
    """Return a list of (lineno, snippet) violations in this file."""
    try:
        source = path.read_text()
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []

    source_lines = source.splitlines()
    violations: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler) or not node.name:
            continue
        bound_name = node.name
        for sub in ast.walk(node):
            if sub is node:
                continue
            target = None
            if isinstance(sub, ast.Raise) and sub.exc is not None:
                target = sub.exc
            elif isinstance(sub, ast.Return) and sub.value is not None:
                target = sub.value
            if target is None:
                continue
            if _name_in_subtree(target, bound_name):
                lineno = sub.lineno
                snippet = source_lines[lineno - 1].strip() if 0 < lineno <= len(source_lines) else ""
                violations.append((lineno, snippet))

    return violations


def test_no_handler_returns_raw_exception_text():
    """Every `except ... as name:` handler in app/routers, app/services, and
    app/core must not thread `name`'s text into a `return` or `raise`
    value, unless the specific (file, line) is in ALLOWLIST above with a
    documented reason.

    A future violation (new file, new line, anywhere in these three trees)
    fails this test exactly the same way the original ~30 sites did —
    nothing here depends on today's known offenders.
    """
    new_violations: list[str] = []
    stale_allowlist = set(ALLOWLIST)

    for path in _iter_py_files():
        rel = str(path.relative_to(BACKEND_ROOT))
        for lineno, snippet in _scan_file(path):
            key = (rel, lineno)
            if key in ALLOWLIST:
                stale_allowlist.discard(key)
                continue
            new_violations.append(f"{rel}:{lineno}: {snippet}")

    assert not new_violations, (
        "Found handler(s) returning/raising raw exception text (not in "
        "ALLOWLIST). Log the real exception and return a generic, designed "
        "message instead, or add a documented ALLOWLIST entry if this is a "
        "genuinely authored, caller-facing exception forwarded verbatim:\n  "
        + "\n  ".join(new_violations)
    )

    # A stale allowlist entry (line moved/removed, no violation found there
    # any more) would silently stop guarding anything — surface it so the
    # list stays honest as the surrounding code changes.
    assert not stale_allowlist, (
        "ALLOWLIST entries no longer match any violation (code moved or was "
        "fixed) — remove them: " + ", ".join(f"{f}:{l}" for f, l in sorted(stale_allowlist))
    )
