"""H168: launch-time minimum-version check (see app.services.app_version).

Lives under /auth/ on purpose: that prefix is open to unauthenticated callers
(an old build may be unable to sign in) and already carries the per-IP rate
limit, so no middleware change is needed."""
from fastapi import APIRouter, Request

from app.services import app_version

router = APIRouter(tags=["app"])


async def _optional_email(request: Request) -> str | None:
    """The signed-in email if the request carries a valid session token, else
    None. Any failure means 'unknown', never an error."""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    try:
        from app.core.auth import user_from_session_token
        user = await user_from_session_token(request, auth[7:])
        return user.get("email")
    except Exception:
        return None


@router.get("/auth/version-status")
async def version_status(request: Request):
    email = await _optional_email(request)
    return await app_version.status(
        request.headers.get("X-Client-Platform"),
        request.headers.get("X-Client-Version"),
        email,
    )
