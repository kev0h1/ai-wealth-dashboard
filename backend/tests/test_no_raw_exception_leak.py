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
from collections import Counter
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ["app/routers", "app/services", "app/core"]

# (path relative to backend/, enclosing function/class chain, whitespace-collapsed
# return/raise statement). Line numbers are deliberately not part of the key, so
# unrelated edits above a site never touch this list. A repeated identical
# statement in one function is listed once per occurrence (multiset match).
ALLOWLIST: list[tuple[str, str, str]] = [
    # app.services.backlog.BacklogError — "Raised for any user/caller-facing
    # failure (unknown id, bad enum)" per its own docstring; owner-only
    # /ops/go-live admin surface.
    ('app/routers/ops.py', 'go_live_item_action',
     'raise HTTPException(404, str(exc)) from exc'),
    ('app/routers/ops.py', 'go_live_question_status',
     'raise HTTPException(404, str(exc)) from exc'),
    # E10: app.services.runtime_settings.SettingError, raised only by that
    # module's own validate() with an authored message ("Must be at most 40.").
    ('app/routers/ops.py', 'ops_settings_put',
     'raise HTTPException(422, exc.args[0])'),
    # ValueError raised by app.services.spend_impact.compute_intent_preview /
    # app.services.checkpoints.delete_intent with an authored message
    # ("'<category>' is not currently over usual, nothing to preview", etc.)
    # G513 adds the build-version pin above these unchanged validation forwards.
    ('app/routers/spend_verdict.py', 'post_intent_preview',
     'raise HTTPException(400, str(e))'),
    ('app/routers/spend_verdict.py', 'delete_intent_answer',
     'raise HTTPException(400, str(e))'),
    # ValueError raised by app.services.checkpoints.create_checkpoint /
    # record_intent / update_checkpoint (G242 PATCH) with an authored message
    # ("ref must be a non-empty category name", "aim_amount must be a
    # number", "answer must be 'one_off' or 'new_normal'", etc.)
    # G286 adds history/evidence routes above the existing PATCH and intent
    # handlers. Same three authored validation forwards, new line positions.
    ('app/routers/checkpoints.py', 'post_checkpoint',
     'raise HTTPException(400, str(e))'),
    ('app/routers/checkpoints.py', 'patch_checkpoint',
     'raise HTTPException(400, str(e))'),
    ('app/routers/checkpoints.py', 'post_intent',
     'raise HTTPException(400, str(e))'),
    # app.services.broadcast.BroadcastError — admin-only broadcast compose/
    # send, authored messages only.
    ('app/routers/broadcast.py', 'broadcast_preview',
     'raise HTTPException(400, str(e))'),
    ('app/routers/broadcast.py', 'broadcast_send',
     'raise HTTPException(404, str(e))'),
    # app.services.billing.BillingError — "Base class for billing-service
    # errors that should surface to the caller as a 400" per its own
    # docstring; every raise site is a static, authored string.
    ('app/routers/billing.py', 'create_checkout',
     'raise HTTPException(400, str(exc))'),
    ('app/routers/billing.py', 'create_portal',
     'raise HTTPException(400, str(exc))'),
    # ValueError raised by app.core.subscription.grant_pack with an authored
    # message ("pack_id must be one of: ..."); admin-only endpoint.
    ('app/routers/subscription.py', 'admin_topup',
     'raise HTTPException(400, str(exc))'),
    ('app/routers/subscription.py', 'admin_topup',
     'raise HTTPException(400, str(exc))'),
    # app.services.safe_calc._CalcError — "Internal only" per its own
    # docstring, every raise site in that module is a static, authored,
    # already-calm string written for this exact Penny-facing surface.
    ('app/services/safe_calc.py', 'evaluate',
     'return _fail(str(e))'),  # G241: _clean_inputs rejection, same authored _CalcError sentences
    ('app/services/safe_calc.py', 'evaluate',
     'return _fail(str(e))'),
    ('app/services/safe_calc.py', 'future_value',
     'return {"ok": False, "error": str(e)}'),  # G245: future_value surfaces its own authored _CalcError sentence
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
    ('app/routers/mcp.py', 'handle_jsonrpc_request',
     'return {"jsonrpc": "2.0", "id": msg_id, "error": _error_obj(e.code, e.message, e.data)}'),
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
    ('app/services/penny_tools.py', '_exec_get_fill_candidates',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_preview_trend_intent',
     'return _tool_error(str(e))'),  # ValueError from compute_intent_preview, see above
    # G341 adds five lines for the legacy explainer alias; each entry still
    # points to the identical authored return expression, verified against
    # the pre-change source. No handler or exception policy changed.
    # G296 and A170 shift these same authored HTTPException forwards;
    # no handlers or exceptions changed. Entries map to identical source lines.
    ('app/services/penny_tools.py', '_exec_propose_create_allocation',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_create_allocation',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_create_commitment',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_create_commitment',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_update_allocation',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_update_allocation',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_update_allocation',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_update_commitment',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_update_commitment',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_update_commitment',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_resolve_source_account_for_propose',
     'return {"error": str(e.detail)}'),
    ('app/services/penny_tools.py', '_exec_propose_set_card_terms',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_set_card_terms',
     'return _tool_error(str(e.detail))'),
    ('app/services/penny_tools.py', '_exec_propose_set_card_terms',
     'return _tool_error(str(exc.detail))'),  # G412: authored HTTPException detail from the card-terms route validator
    # app.services.billing._handle_checkout_completed: `str(exc)` here is an
    # authored ValueError message from grant_pack (see above), returned as
    # the body of a Stripe *webhook* response — read by Stripe's own retry
    # logic / dashboard, never rendered to an end user. Ambiguous by the
    # letter of "reaches an HTTP response body", allowlisted rather than
    # silently skipped; tighten this if the webhook response is ever
    # surfaced anywhere a person reads it.
    ('app/services/billing.py', '_handle_checkout_completed',
     'return {"handled": False, "reason": str(exc)}'),
    # G351: goal_schedule.validate raises ValueError with messages authored in
    # app/services/goal_schedule.py ("The end date is before the start date."),
    # forwarded to the user as a 400 or a Penny tool error; the HTTPException
    # sites below carry commitments._validate_name's authored detail.
    # G492 shortens stored card-plan attachment above this unchanged helper;
    # same authored validation forward, verified against the base AST.
    ('app/routers/commitments.py', '_validate_schedule_body',
     'raise HTTPException(400, str(exc)) from None'),
    ('app/services/penny_goal_schedule.py', '_check',
     'return None, str(exc)'),
    ('app/services/penny_goal_schedule.py', 'exec_preview_goal_schedule',
     'return _with_draft({"error": str(e.detail)}, args, draft_in)'),
    ('app/services/penny_goal_schedule.py', 'exec_propose_create_scheduled_goal',
     'return _with_draft({"error": str(e.detail)}, args, old)'),
    ('app/services/penny_goal_schedule.py', 'exec_propose_create_scheduled_goal',
     'return _with_draft({"error": str(e.detail)}, args, draft_in)'),
    ('app/services/penny_goal_schedule.py', 'exec_propose_update_schedule',
     'return {"error": str(e.detail)}'),
    # G472: penny_card_offers.OfferEditError carries sentences written in that module for the person
    # ("This card has no offer with id ..."), and the HTTPException detail is card_terms._normalise_promos'
    # own authored text ("at most 4 promo rates"); neither is a system or library exception.
    ('app/services/penny_card_offers.py', 'exec_propose_set_card_rates',
     'return pt._tool_error(exc.args[0])'),
    ('app/services/penny_card_offers.py', '_propose_offer_change',
     'return pt._tool_error(str(exc.detail))'),
    ('app/services/penny_card_offers.py', '_propose_offer_change',
     'return pt._tool_error(exc.args[0])'),
    ('app/services/penny_card_offers.py', '_execute_offer_change',
     'raise HTTPException(409, exc.args[0])'),
]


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


def _norm(text: str) -> str:
    """Collapse all whitespace so re-wrapping or re-indenting a statement does
    not change its identity."""
    return " ".join(text.split())


def _scan_file(path: Path) -> list[tuple[int, str, str]]:
    """Return a list of (lineno, qualname, normalised_statement) violations.

    qualname is the enclosing function/class chain ("Class.method",
    "outer.inner"), or "<module>" at module level. The statement is the full
    source of the offending return/raise, whitespace-collapsed. Line numbers
    are for the failure message only and never part of the identity.
    """
    try:
        source = path.read_text()
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []

    violations: list[tuple[int, str, str]] = []

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            child_scope = scope
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                child_scope = scope + (child.name,)
            if isinstance(child, ast.ExceptHandler) and child.name:
                bound_name = child.name
                for sub in ast.walk(child):
                    if sub is child:
                        continue
                    target = None
                    if isinstance(sub, ast.Raise) and sub.exc is not None:
                        target = sub.exc
                    elif isinstance(sub, ast.Return) and sub.value is not None:
                        target = sub.value
                    if target is None:
                        continue
                    if _name_in_subtree(target, bound_name):
                        stmt = _norm(ast.get_source_segment(source, sub) or "")
                        violations.append((sub.lineno, ".".join(scope) or "<module>", stmt))
            visit(child, child_scope)

    visit(tree, ())
    # A site nested in another handler is reported once per enclosing handler
    # binding it; keep each (lineno) once.
    seen: set[int] = set()
    unique = []
    for v in violations:
        if v[0] in seen:
            continue
        seen.add(v[0])
        unique.append(v)
    return unique


def test_no_handler_returns_raw_exception_text():
    """Every `except ... as name:` handler in app/routers, app/services, and
    app/core must not thread `name`'s text into a `return` or `raise`
    value, unless the site (file, enclosing function, normalised statement)
    is in ALLOWLIST above with a documented reason.

    A future violation (new file, new function, anywhere in these three
    trees) fails this test exactly the same way the original ~30 sites did,
    and an allowlisted site that is removed or edited is reported as stale.
    Nothing here depends on line numbers.
    """
    remaining = Counter(ALLOWLIST)
    new_violations: list[str] = []

    for path in _iter_py_files():
        rel = str(path.relative_to(BACKEND_ROOT))
        for lineno, qualname, stmt in _scan_file(path):
            key = (rel, qualname, stmt)
            if remaining[key] > 0:
                remaining[key] -= 1
                continue
            new_violations.append(f"{rel}:{lineno} in {qualname}: {stmt}")

    assert not new_violations, (
        "Found handler(s) returning/raising raw exception text (not in "
        "ALLOWLIST). Log the real exception and return a generic, designed "
        "message instead, or add a documented ALLOWLIST entry if this is a "
        "genuinely authored, caller-facing exception forwarded verbatim:\n  "
        + "\n  ".join(new_violations)
    )

    # A stale allowlist entry (site removed, renamed or edited) would silently
    # stop guarding anything, so surface it and keep the list honest.
    stale = [k for k, n in remaining.items() for _ in range(n)]
    assert not stale, (
        "ALLOWLIST entries no longer match any violation (code moved, was "
        "renamed or was fixed), remove or update them:\n  "
        + "\n  ".join(f"{f} in {q}: {st}" for f, q, st in sorted(stale))
    )
