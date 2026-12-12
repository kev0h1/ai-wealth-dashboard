"""Private go-live readiness board — renders and edits TODO.md and the
Finexer questionnaire/pricing docs from the repo root, for Kevin only.

The markdown files stay the source of truth; this router reads them (GET)
and, through `app.services.backlog`, writes them (POST) with an atomic
write + file lock + best-effort git commit/push of just the file that
changed. See `docs/ops/BACKLOG.md` for the model. Restricted to the
account owner because the backlog and the compliance answers are not for
every allow-listed tester. Content must never be served as static HTML
(fetchable unauthenticated) — it goes through the normal session-gated API
instead, same as every other endpoint (see app.core.auth.current_user /
auth_middleware).
"""
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.auth import current_user
from app.core.config import PRIMARY_EMAIL
from app.services import backlog, runtime_settings

router = APIRouter(prefix="/ops", tags=["ops"])

# Relative to the repo root (not the backend package).
_FILES = {
    "todo": "TODO.md",
    "compliance": "docs/compliance/finexer-agent-controls-2026-09.md",
    "pricing": "docs/pricing/tiering-unit-economics-mcp-2026-09.md",
}


def _repo_root() -> Path:
    """backend/app/routers/ops.py -> parents[3] is the repo root that also
    holds TODO.md and docs/ (verified: parents[0]=routers, [1]=app,
    [2]=backend, [3]=repo root). Production runs from the `backend/`
    directory alone (see DEPLOY.md), so that computed path won't contain
    TODO.md there; REPO_ROOT lets an operator point this at a full checkout
    if they ever want the page live in production too. Otherwise the
    missing-file branch in `go_live` below just omits those keys."""
    candidate = Path(__file__).resolve().parents[3]
    if (candidate / "TODO.md").is_file():
        return candidate
    env_root = os.getenv("REPO_ROOT")
    if env_root:
        return Path(env_root)
    return candidate


def _require_owner(user: dict) -> None:
    if (user.get("email") or "").strip().lower() != PRIMARY_EMAIL:
        raise HTTPException(403, "Not authorised")


def _read_doc(root: Path, relpath: str) -> dict | None:
    path = root / relpath
    try:
        if not path.is_file():
            return None
        markdown = path.read_text(encoding="utf-8")
        updated_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return None
    return {"markdown": markdown, "updated_at": updated_at}


def _load_items(todo_path: Path) -> list[dict]:
    if not todo_path.is_file():
        return []
    try:
        doc = backlog.TodoDoc.load(todo_path)
    except OSError:
        return []
    return [doc.items[item_id].to_dict() for item_id in sorted(doc.items)]


def _load_questions(compliance_path: Path, items: list[dict]) -> list[dict]:
    if not compliance_path.is_file():
        return []
    try:
        doc = backlog.ComplianceDoc.load(compliance_path)
    except OSError:
        return []
    unblocked_by: dict[str, list[str]] = {}
    for item in items:
        for q_id in item.get("unblocks") or []:
            unblocked_by.setdefault(q_id, []).append(item["id"])
    for q_id in unblocked_by:
        unblocked_by[q_id] = sorted(unblocked_by[q_id])
    questions = []
    for q_id in sorted(doc.questions):
        q = doc.question_dict(q_id)
        q["unblocked_by"] = unblocked_by.get(q_id, [])
        questions.append(q)
    return questions


async def _go_live_payload(user: dict) -> dict:
    _require_owner(user)
    root = _repo_root()
    files: dict[str, dict] = {}
    for key, relpath in _FILES.items():
        doc = _read_doc(root, relpath)
        if doc is not None:
            files[key] = doc
    items = _load_items(root / _FILES["todo"])
    return {
        "files": files,
        "items": items,
        "questions": _load_questions(root / _FILES["compliance"], items),
    }


@router.get("/go-live")
async def go_live(user: dict = Depends(current_user)):
    return await _go_live_payload(user)


class ItemActionRequest(BaseModel):
    action: Literal[
        "done", "reopen", "start", "block", "reject", "note", "owner", "priority", "unblocks", "todo",
        "uat", "approve", "cancel",
    ]
    reason: Optional[str] = None
    text: Optional[str] = None
    owner: Optional[Literal["kevin", "claude", "codex"]] = None
    commit: Optional[str] = None
    priority: Optional[Literal["p1", "p2", "p3"]] = None
    questions: Optional[list[str]] = None
    link: Optional[str] = None
    choice: Optional[str] = None


class QuestionStatusRequest(BaseModel):
    status: Literal["ready", "needs-kevin", "blocked-deploy", "submitted"]


# The page is owner-only end to end (see _require_owner below), so every
# write it makes is attributed to Kevin regardless of which session's
# browser sent it.
_PAGE_ACTOR = "kevin"


@router.post("/go-live/items/{item_id}")
async def go_live_item_action(item_id: str, body: ItemActionRequest, user: dict = Depends(current_user)):
    _require_owner(user)
    root = _repo_root()
    todo_path = root / _FILES["todo"]
    # H64: only the "note" branch below ever populates this -- add_note is
    # the one action whose write can silently truncate content at
    # NOTE_CAP, so this is the one branch with a truncation fact to
    # surface back to the page.
    note_truncation: Optional[dict] = None

    try:
        if body.action == "done":
            _, committed = backlog.set_done(
                item_id, True, commit=body.commit, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "reopen":
            _, committed = backlog.set_done(item_id, False, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root)
        elif body.action == "todo":
            # Resets the `[state: ...]` tag on a not-done item (board drag
            # from In progress or Blocked back to To do). For a *done* item
            # the board sends "reopen" instead (see BoardView.tsx's drop
            # mapping), which also clears the `done` flag via `set_done` —
            # "todo" deliberately stays a single, single-commit call rather
            # than chaining two writes for a case the frontend never hits.
            _, committed = backlog.set_state(item_id, "todo", actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root)
        elif body.action == "start":
            _, committed = backlog.set_state(
                item_id, "in-progress", actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "block":
            if not body.reason:
                raise HTTPException(400, "reason is required to block an item")
            _, committed = backlog.set_state(
                item_id, "blocked", reason=body.reason, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "reject":
            if not body.reason:
                raise HTTPException(400, "reason is required to reject an item")
            # A reviewer who finds a defect in an item sitting in `review`
            # uses this the moment they find it, since leaving the item in
            # `review` is treated as consent to merge by any integrate
            # pass, including one from a concurrent session (see H25).
            _, committed = backlog.set_rejected(
                item_id, body.reason, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "note":
            if not body.text:
                raise HTTPException(400, "text is required to add a note")
            _, committed, note_truncation = backlog.add_note(
                item_id, body.text, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "owner":
            if not body.owner:
                raise HTTPException(400, "owner is required")
            _, committed = backlog.set_owner(item_id, body.owner, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root)
        elif body.action == "priority":
            if not body.priority:
                raise HTTPException(400, "priority is required")
            _, committed = backlog.set_priority(
                item_id, body.priority, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "unblocks":
            if body.questions is None:
                raise HTTPException(400, "questions is required")
            _, committed = backlog.set_unblocks(
                item_id, body.questions, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "uat":
            if not body.link:
                raise HTTPException(400, "link is required to move an item to uat")
            _, committed = backlog.set_uat(item_id, body.link, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root)
        elif body.action == "approve":
            if not body.choice:
                raise HTTPException(400, "choice is required to approve a uat item")
            _, committed = backlog.set_approved(
                item_id, body.choice, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        elif body.action == "cancel":
            if not body.reason:
                raise HTTPException(400, "reason is required to cancel an item")
            # H80: this page is owner-only end to end (_require_owner
            # above), so _PAGE_ACTOR is hardcoded "kevin" regardless of
            # what an unauthenticated caller might claim — the same real
            # account-owner auth every other write on this route already
            # relies on. backlog.set_cancelled still enforces the
            # actor/reason/not-already-done rules itself either way (see
            # TodoDoc.set_state); this call passes its own actor check
            # today because _PAGE_ACTOR and TodoDoc.CANCEL_ACTOR both
            # happen to be the literal string "kevin", not because the
            # route is structurally guaranteed to agree with that
            # constant forever — a correction round already found one
            # overclaim in this area (the BACKLOG_AGENT check, removed),
            # so this comment states what is true today rather than what
            # can "never" fail.
            _, committed = backlog.set_cancelled(
                item_id, body.reason, actor=_PAGE_ACTOR, todo_path=todo_path, repo_root=root
            )
        else:  # unreachable given the Literal type, kept for clarity
            raise HTTPException(400, f"unknown action: {body.action}")
    except backlog.BacklogError as exc:
        raise HTTPException(404, str(exc)) from exc

    payload = await _go_live_payload(user)
    payload["committed"] = committed
    if note_truncation is not None:
        # H64: only ever set for action == "note" above, and only carries
        # a truthy "truncated" when _collapse_note_text actually cut the
        # text, so the page can warn Kevin instead of reporting bare
        # success on a write that silently lost content.
        payload["note_truncation"] = note_truncation
    return payload


@router.post("/go-live/questions/{q}")
async def go_live_question_status(q: str, body: QuestionStatusRequest, user: dict = Depends(current_user)):
    _require_owner(user)
    root = _repo_root()
    compliance_path = root / _FILES["compliance"]

    try:
        _, committed = backlog.set_question_status(
            q, body.status, actor=_PAGE_ACTOR, compliance_path=compliance_path, repo_root=root
        )
    except backlog.BacklogError as exc:
        raise HTTPException(404, str(exc)) from exc

    payload = await _go_live_payload(user)
    payload["committed"] = committed
    return payload


@router.get("/health")
async def ops_health(user: dict = Depends(current_user)):
    """E6 slice 1: what /ops/health shows from this host. Owner-only, read-only,
    no secrets: build/release, VPS memory/disk/load, a Mongo ping and the
    Sentry issue links (built from SENTRY_ORG/SENTRY_PROJECTS, never the DSN).
    LLM usage and sync stats come from the existing /admin endpoints."""
    _require_owner(user)
    import time as _time
    from app.db.collections import db
    from app.services import host_metrics

    started = _time.perf_counter()
    try:
        await db.command("ping")
        mongo = {"ok": True, "ping_ms": round((_time.perf_counter() - started) * 1000, 1)}
    except Exception:
        mongo = {"ok": False, "ping_ms": None}
    # A167: webhook freshness. Never lets a failure here blank the page.
    try:
        from app.services.finexer_webhooks import webhook_health
        finexer_webhooks = await webhook_health()
    except Exception:
        finexer_webhooks = None
    # A176: how fresh the bank's own data is, per consent. Same rule: a
    # failure here never blanks the page.
    try:
        from app.services.finexer_webhooks import sync_health
        finexer_sync = await sync_health()
    except Exception:
        finexer_sync = None
    # A184: the last List events reconcile (counts only). Never blanks the page.
    try:
        from app.services.finexer_event_reconcile import reconcile_health
        finexer_events = await reconcile_health()
    except Exception:
        finexer_events = None
    # G443: the own-transfer judge's last run counts (aggregate only). Never blanks the page.
    try:
        from app.services.own_transfer_judge import last_run_health
        transfer_judge = await last_run_health()
    except Exception:
        transfer_judge = None
    # G542: payment_link shadow summary, read from what sync stored. Never blanks the page.
    try:
        from app.services.payment_link import health_summary
        payment_links = await health_summary()
    except Exception:
        payment_links = None
    return {**host_metrics.snapshot(), "mongo": mongo, "finexer_webhooks": finexer_webhooks,
            "finexer_sync": finexer_sync, "finexer_events": finexer_events, "finexer_consents": await _finexer_consents_health(),
            "transfer_judge": transfer_judge, "payment_links": payment_links}


@router.post("/health/finexer-events/reconcile")
async def ops_finexer_events_reconcile(user: dict = Depends(current_user)):
    """A184: owner-triggered List events reconcile (the nightly job runs the
    same pass). Owner session only; at most one run every two minutes. Returns
    counts and a short reason code, never event content."""
    _require_owner_session(user)
    from app.services.finexer_event_reconcile import reconcile_events
    return await reconcile_events()


@router.get("/webhooks/recent")
async def ops_recent_webhooks(user: dict = Depends(current_user)):
    """E9: the last 50 provider webhooks and 24 h counts per provider and
    outcome. A separate owner-only GET rather than part of /ops/health, so a
    slow or failing read here can never blank the health summary and the page
    loads it as its own block. See app/services/recent_webhooks.py for the
    outcome mapping and the projection allowlist."""
    _require_owner(user)
    from app.services.recent_webhooks import recent_webhooks
    return await recent_webhooks()


# E7 slice 2: the metrics collectors (app/services/health). Each collector has
# its own time budget and the endpoints never wait on one that hangs.
@router.get("/health/collectors")
async def ops_health_collectors(user: dict = Depends(current_user)):
    _require_owner(user)
    from app.services import health

    collectors = health.default_collectors()
    results = await health.run_all(collectors)
    return {
        "budget_s": health.BUDGET_S,
        "collectors": [results[c.name] | {"title": c.title} for c in collectors],
    }


@router.get("/health/collectors/{name}")
async def ops_health_collector(name: str, user: dict = Depends(current_user)):
    _require_owner(user)
    from app.services import health

    for c in health.default_collectors():
        if c.name == name:
            return await health.run_collector(c) | {"title": c.title}
    raise HTTPException(404, "Unknown collector")


@router.get("/health/trends")
async def ops_health_trends(user: dict = Depends(current_user)):
    _require_owner(user)
    from app.db.collections import health_samples_col
    from app.services.health import samples

    try:
        return {"metrics": await samples.trends(health_samples_col)}
    except Exception:
        return {"metrics": {}, "error": True}


# E8 slice 3: alerts block on /ops/health. Owner-only like the rest.
@router.get("/health/alerts")
async def ops_health_alerts(user: dict = Depends(current_user)):
    _require_owner(user)
    from app.db.collections import alert_state_col
    from app.services.health import alerts

    try:
        return await alerts.snapshot(alert_state_col)
    except Exception:
        return {"enabled": False, "open": [], "history": [], "error": True}


@router.post("/health/alerts/test")
async def ops_health_alerts_test(user: dict = Depends(current_user)):
    """One throttled test push (at most one a minute) to the owner."""
    _require_owner(user)
    from app.db.collections import alert_state_col
    from app.services.health import alerts

    return await alerts.send_test(alert_state_col)


# ── E10: owner-editable runtime settings ────────────────────────────────────
# Owner session only. A bot/service credential is refused outright (it carries
# no email, and is also refused explicitly here so the rule does not depend on
# that). The response is built from the registry, so a denylisted key is never
# listed, and a PUT/DELETE for one answers 404 like any unknown key.


def _require_owner_session(user: dict) -> str:
    if user.get("bot_name") or user.get("scopes") is not None:
        raise HTTPException(403, "Not authorised")
    _require_owner(user)
    return (user.get("email") or "").strip().lower()


class SettingWrite(BaseModel):
    value: Any
    confirm: bool = False


@router.get("/settings")
async def ops_settings(user: dict = Depends(current_user)):
    _require_owner_session(user)
    return {"settings": await runtime_settings.snapshot()}


@router.put("/settings/{key}")
async def ops_settings_put(key: str, body: SettingWrite, user: dict = Depends(current_user)):
    actor = _require_owner_session(user)
    try:
        return await runtime_settings.set_value(key, body.value, actor, confirm=body.confirm)
    except runtime_settings.UnknownSetting:
        raise HTTPException(404, "Unknown setting")
    except runtime_settings.ConfirmRequired:
        raise HTTPException(409, {"code": "confirm_required", "message": "Turning this on needs confirm: true."})
    except runtime_settings.SettingsUnavailable:
        raise HTTPException(503, "Settings store unavailable")
    except runtime_settings.SettingError as exc:
        # Authored by runtime_settings.validate ("Must be at most 40." etc.).
        raise HTTPException(422, exc.args[0])


@router.delete("/settings/{key}")
async def ops_settings_delete(key: str, user: dict = Depends(current_user)):
    """Remove the database override: the key falls back to env, then default."""
    actor = _require_owner_session(user)
    try:
        return await runtime_settings.clear_value(key, actor)
    except runtime_settings.UnknownSetting:
        raise HTTPException(404, "Unknown setting")
    except runtime_settings.SettingsUnavailable:
        raise HTTPException(503, "Settings store unavailable")


async def _finexer_consents_health():
    """A182: per-consent reconfirmation date, history start and failure reason.
    A failure here never blanks the page (kept at the end of the file so the
    line-keyed allowlist in test_no_raw_exception_leak stays valid)."""
    try:
        from app.services.finexer_consent import consent_health
        return await consent_health()
    except Exception:
        return None
