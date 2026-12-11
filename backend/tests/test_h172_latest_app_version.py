"""H172: update_available / latest_version on GET /auth/version-status."""
import pytest

from tests.test_h168_min_app_version import (  # noqa: F401  (fixtures)
    _get, _settings, client, stub_session_checks, _token_for,
)
import app.core.config as config
from app.services import runtime_settings as rs


def test_below_at_above_latest(client, monkeypatch):
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "1.5.0")
    r = _get(client, "ios", "1.4.9")
    assert r["update_available"] is True and r["latest_version"] == "1.5.0"
    assert r["update_required"] is False
    assert _get(client, "ios", "1.5.0")["update_available"] is False
    assert _get(client, "ios", "1.10.0")["update_available"] is False
    assert _get(client, "ios", "1.5.0")["latest_version"] == "1.5.0"


def test_unset_is_quiet(client):
    r = _get(client, "ios", "0.0.1")
    assert r["update_available"] is False and r["latest_version"] is None


def test_unparseable_latest_is_quiet(client, monkeypatch):
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "banana")
    r = _get(client, "ios", "0.0.1")
    assert r["update_available"] is False and r["latest_version"] is None


@pytest.mark.parametrize("version", [None, "", "banana", "1..2"])
def test_unparseable_header(client, monkeypatch, version):
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "9.0.0")
    assert _get(client, "ios", version)["update_available"] is False


@pytest.mark.parametrize("platform", [None, "web", "windows", ""])
def test_web_and_unknown(client, monkeypatch, platform):
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "9.0.0")
    monkeypatch.setenv("LATEST_APP_VERSION_ANDROID", "9.0.0")
    r = _get(client, platform, "0.0.1")
    assert r["update_available"] is False and r["latest_version"] is None


def test_per_platform(client, monkeypatch):
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "2.0.0")
    monkeypatch.setenv("LATEST_APP_VERSION_ANDROID", "1.0.5")
    assert _get(client, "ios", "1.9.0")["update_available"] is True
    assert _get(client, "android", "1.9.0")["update_available"] is False
    assert _get(client, "android", "1.0.4")["update_available"] is True


def test_owner_and_demo_exempt(client, monkeypatch, stub_session_checks):
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "9.0.0")
    for email in (config.PRIMARY_EMAIL, config.DEMO_LOGIN_EMAIL):
        r = _get(client, "ios", "0.0.1", token=_token_for(email))
        assert r["update_available"] is False and r["latest_version"] is None
    assert _get(client, "ios", "0.0.1", token=_token_for("x@example.com"))["update_available"] is True


def test_required_takes_precedence(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "1.4.0")
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "1.6.0")
    r = _get(client, "ios", "1.3.0")
    assert r["update_required"] is True and r["update_available"] is False
    assert r["latest_version"] == "1.6.0"
    r = _get(client, "ios", "1.5.0")
    assert r["update_required"] is False and r["update_available"] is True


def test_min_above_latest_does_not_crash(client, monkeypatch):
    monkeypatch.setenv("MIN_APP_VERSION_IOS", "3.0.0")
    monkeypatch.setenv("LATEST_APP_VERSION_IOS", "1.0.0")
    r = _get(client, "ios", "2.0.0")
    assert r["update_required"] is True and r["update_available"] is False


def test_setting_validator():
    assert rs.validate("LATEST_APP_VERSION_IOS", " 1.5.0 ") == "1.5.0"
    assert rs.validate("LATEST_APP_VERSION_ANDROID", "") == ""
    with pytest.raises(rs.SettingError):
        rs.validate("LATEST_APP_VERSION_IOS", "soon")
