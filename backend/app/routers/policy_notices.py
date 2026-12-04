"""F45: material policy change notices.

  /ops/policy-notices*   owner SESSION only (same gate as the other /ops routes:
                         ops._require_owner_session; bots and scoped tokens refused).
  /policy-notice*        any signed-in user, scoped to themselves.

Nothing here sends on its own. See app/services/policy_notices.py.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.auth import current_user
from app.routers.ops import _require_owner_session
from app.services import policy_notices as svc

router = APIRouter(tags=["policy-notices"])


class NoticeIn(BaseModel):
    documents: list[str]
    version: str
    effective_date: str
    summary: str


class PublishIn(BaseModel):
    dry_run: bool = True  # safe default: counts only
    confirm: bool = False


def _bad(exc: svc.NoticeError) -> HTTPException:
    if "switched off" in str(exc):
        return HTTPException(409, "Policy notices are switched off")
    return HTTPException(
        400, "Invalid notice: documents must be privacy and/or terms, with a version, a summary and a YYYY-MM-DD effective date"
    )


@router.post("/ops/policy-notices")
async def create_notice(body: NoticeIn, user: dict = Depends(current_user)):
    actor = _require_owner_session(user)
    try:
        doc = await svc.create_notice(
            documents=body.documents, version=body.version,
            effective_date=body.effective_date, summary=body.summary, created_by=actor,
        )
    except svc.NoticeError as exc:
        raise _bad(exc)
    return {**svc.public_notice(doc), "published": False}


@router.post("/ops/policy-notices/{notice_id}/publish")
async def publish_notice(notice_id: str, body: PublishIn, user: dict = Depends(current_user)):
    _require_owner_session(user)
    if not body.dry_run and not body.confirm:
        raise HTTPException(400, "confirm is required for a real publish")
    try:
        return await svc.publish(notice_id, dry_run=body.dry_run)
    except svc.NoticeError as exc:
        if str(exc) == "not found":
            raise HTTPException(404, "Not found")
        raise _bad(exc)


@router.get("/policy-notice")
async def get_policy_notice(user: dict = Depends(current_user)):
    uid = user.get("email")
    if not uid:
        return {"notice": None}
    return {"notice": await svc.active_notice_for(uid)}


@router.post("/policy-notice/{notice_id}/acknowledge")
async def acknowledge_policy_notice(notice_id: str, user: dict = Depends(current_user)):
    uid = user.get("email")
    if not uid or not await svc.acknowledge(uid, notice_id):
        raise HTTPException(404, "Not found")
    return {"acknowledged": True}
