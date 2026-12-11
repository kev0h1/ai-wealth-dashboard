"""H168: minimum supported native app version.

The native app sends its build version in `X-Client-Version` (and its platform
in `X-Client-Platform`) when it calls GET /auth/version-status on launch. This
module decides whether that build is below the configured minimum.

Settings (runtime settings, owner-editable on /ops/health, or the environment):
`MIN_APP_VERSION_IOS` and `MIN_APP_VERSION_ANDROID`, e.g. "1.4.0". Unset or
empty means the gate is OFF for that platform.

Fail-open doctrine (deliberate, do not "fix"): every doubtful input allows the
app through. A missing or unparseable client version, an unparseable or unset
minimum, an unknown or web platform, the owner and the demo account all return
update_required=False. A forced-update screen on a false positive locks a real
person out of their money, while a false negative only means an old build runs
a little longer. The gate therefore only bites builds that send a readable
version, i.e. builds released after this change shipped; older installed builds
send no version and are always allowed through.

Pre-sign-in the account is unknown (an old build may be unable to sign in at
all), so the endpoint is unauthenticated and the gate applies by version only.
If the request does carry a valid session token, the owner and the store-review
demo account are exempted by identity. Pre-sign-in, store reviewers are covered
by shipping a review build at or above the minimum.
"""
from __future__ import annotations

import re

from app.services import runtime_settings

PLAY_STORE_URL = "https://play.google.com/store/apps/details?id=co.uk.auriqltd.sorted"

_VERSION_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+][0-9A-Za-z.\-+]*)?$")

SETTING_BY_PLATFORM = {"ios": "MIN_APP_VERSION_IOS", "android": "MIN_APP_VERSION_ANDROID"}
LATEST_SETTING_BY_PLATFORM = {"ios": "LATEST_APP_VERSION_IOS", "android": "LATEST_APP_VERSION_ANDROID"}


def parse_version(raw) -> tuple[int, int, int] | None:
    """'1.4' -> (1, 4, 0); '2.0.1-beta' -> (2, 0, 1); anything else -> None."""
    if not isinstance(raw, str):
        return None
    m = _VERSION_RE.match(raw.strip())
    if not m:
        return None
    return tuple(int(g) if g else 0 for g in m.groups())  # type: ignore[return-value]


def validate_min_version(value: str) -> str:
    """Runtime-setting validator: empty (gate off) or a dotted version."""
    v = value.strip()
    if v and parse_version(v) is None:
        raise runtime_settings.SettingError("Must be empty (off) or a version such as 1.4.0.")
    return v


def normalise_platform(raw) -> str | None:
    p = (raw or "").strip().lower() if isinstance(raw, str) else ""
    return p if p in SETTING_BY_PLATFORM else None


def store_url_for(platform: str | None) -> str:
    return PLAY_STORE_URL if platform == "android" else ""


def is_exempt_identity(email: str | None) -> bool:
    """The owner and the store-review demo account are never forced to update."""
    if not email:
        return False
    from app.core.config import resolve_owner_email
    from app.core.demo import is_demo_user
    return bool(resolve_owner_email(email)) or is_demo_user(email)


async def status(platform_header, version_header, email: str | None = None) -> dict:
    """{update_required, store_url, latest_version, update_available}. Never raises.

    H172: `latest_version` is the configured LATEST_APP_VERSION_* string (null
    when unset or unparseable) and `update_available` is True only when the
    client sends a readable version strictly below it, on a native platform,
    for a non-exempt identity. It drives a gentle, dismissible prompt.
    `update_required` takes precedence: when it is True, update_available is
    False so the client shows one screen only. If MIN > LATEST is
    misconfigured nothing crashes; each flag is computed independently
    against its own setting (a client below MIN gets update_required True,
    update_available False).
    """
    platform = normalise_platform(platform_header)
    result = {
        "update_required": False,
        "store_url": store_url_for(platform),
        "latest_version": None,
        "update_available": False,
    }
    if platform is None or is_exempt_identity(email):
        return result
    try:
        await runtime_settings.ensure_fresh()
        minimum = parse_version(runtime_settings.setting(SETTING_BY_PLATFORM[platform]))
        latest_raw = runtime_settings.setting(LATEST_SETTING_BY_PLATFORM[platform])
        latest = parse_version(latest_raw)
    except Exception:
        return result
    if latest is not None:
        result["latest_version"] = latest_raw.strip()
    current = parse_version(version_header)
    if current is None:
        return result
    if minimum is not None and current < minimum:
        result["update_required"] = True
        return result
    if latest is not None and current < latest:
        result["update_available"] = True
    return result
