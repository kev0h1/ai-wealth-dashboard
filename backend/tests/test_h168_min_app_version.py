"""H168: minimum supported native app version (GET /auth/version-status).

Fail-open by design: a missing or unparseable header, web, an unset minimum,
the owner and the demo account all return update_required False."""
import pytest
from starlette.testclient import TestClient

import app.core.config as config
import app.main as main_module
from app.services import app_version, runtime_settings as rs


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    rs.reset_cache()
    from app.core import ratelimit
    ratelimit._hits.clear()
    for k in ("MIN_APP_VERSION_IOS", "MIN_APP_VERSION_ANDROID", "LATEST_APP_VERSION_IOS", "LATEST_APP_VERSION_ANDROID"):
        monkeypatch.delenv(k, raising=False)

    async def _noop(*a, **k):
        return None
    monkeypatch.setattr(rs, "ensure_fresh", _noop)
    yield
    rs.reset_cache()


@pytest.fixture
def client():
    return TestClient(main_module.build_app(False))


def _get(client, platform=None, version=None, token=None):
    h = {}
    if platform is not None:
        h["X-Client-Platform"] = platform
    if version is not None:
        h["X-Client-Version"] = version
    if token:
        h["Authorization"] = f"Bearer {token}"
    r = client.get("/auth/version-status", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_below_at_above_minimum_ios(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "1.4.0")
    assert _get(client, "ios", "1.3.9")["update_required"] is True
    assert _get(client, "ios", "1.4.0")["update_required"] is False
    assert _get(client, "ios", "1.4.1")["update_required"] is False
    assert _get(client, "ios", "2.0")["update_required"] is False
    assert _get(client, "ios", "1.10.0")["update_required"] is False  # numeric, not lexical
    assert _get(client, "ios", "1.4")["update_required"] is False  # 1.4 == 1.4.0


def test_per_platform_minimums_are_independent(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "2.0.0")
    monkeypatch.setenv("MIN_APP_VERSION_ANDROID", "1.0.5")
    assert _get(client, "ios", "1.9.0")["update_required"] is True
    assert _get(client, "android", "1.9.0")["update_required"] is False
    assert _get(client, "android", "1.0.4")["update_required"] is True


def test_unset_minimum_is_off(client):
    assert _get(client, "ios", "0.0.1")["update_required"] is False
    assert _get(client, "android", "0.0.1")["update_required"] is False


def test_unparseable_minimum_is_off(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "banana")
    assert _get(client, "ios", "0.0.1")["update_required"] is False


@pytest.mark.parametrize("version", [None, "", "banana", "1.x", "1..2", "-1.0.0"])
def test_missing_or_unparseable_client_version_allows(client, monkeypatch, version):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "9.0.0")
    assert _get(client, "ios", version)["update_required"] is False


@pytest.mark.parametrize("platform", [None, "web", "native", "windows", ""])
def test_web_and_unknown_platforms_never_required(client, monkeypatch, platform):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "9.0.0")
    monkeypatch.setenv("MIN_APP_VERSION_ANDROID", "9.0.0")
    assert _get(client, platform, "0.0.1")["update_required"] is False


def test_database_value_overrides_env(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "1.0.0")
    rs._state["values"] = {"MIN_APP_VERSION_IOS": "3.0.0"}
    assert _get(client, "ios", "2.0.0")["update_required"] is True


def test_store_url_android_default_and_ios_empty(client):
    assert _get(client, "android", "1.0.0")["store_url"].startswith("https://play.google.com/")
    assert _get(client, "ios", "1.0.0")["store_url"] == ""


def test_open_without_session(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "1.4.0")
    assert client.get("/auth/version-status", headers={"X-Client-Platform": "ios", "X-Client-Version": "1.0.0"}).status_code == 200


def _token_for(email):
    return config.serializer.dumps({"email": email, "name": "x"})


async def _no_session_checks(monkeypatch):
    pass


@pytest.fixture
def stub_session_checks(monkeypatch):
    import app.core.auth as auth_mod

    async def _false(*a, **k):
        return False
    monkeypatch.setattr(auth_mod, "is_revoked", _false)
    monkeypatch.setattr(auth_mod, "is_access_revoked", _false)
    import app.services.retention as retention
    monkeypatch.setattr(retention, "stamp_activity", _false)


def test_owner_is_never_required(client, monkeypatch, stub_session_checks):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "9.0.0")
    assert _get(client, "ios", "0.0.1", token=_token_for(config.PRIMARY_EMAIL))["update_required"] is False


def test_demo_account_is_never_required(client, monkeypatch, stub_session_checks):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "9.0.0")
    assert _get(client, "ios", "0.0.1", token=_token_for(config.DEMO_LOGIN_EMAIL))["update_required"] is False


def test_other_signed_in_user_is_required(client, monkeypatch, stub_session_checks):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "9.0.0")
    assert _get(client, "ios", "0.0.1", token=_token_for("someone@example.com"))["update_required"] is True


def test_bad_token_is_treated_as_unknown_not_an_error(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "9.0.0")
    assert _get(client, "ios", "0.0.1", token="garbage")["update_required"] is True


def test_setting_validator():
    assert rs.validate("MIN_APP_VERSION_IOS", " 1.4.0 ") == "1.4.0"
    assert rs.validate("MIN_APP_VERSION_ANDROID", "") == ""
    with pytest.raises(rs.SettingError):
        rs.validate("MIN_APP_VERSION_IOS", "soon")


def test_parse_version():
    assert app_version.parse_version("v1.2.3-beta+4") == (1, 2, 3)
    assert app_version.parse_version("3") == (3, 0, 0)
    assert app_version.parse_version("1.2.3.4") is None
    assert app_version.parse_version(None) is None
