"""Approved transactional email markup, independent of provider credentials."""
from __future__ import annotations

from html import escape
from pathlib import Path
import re
from string import Template


_SIGNIN = Template(
    (Path(__file__).resolve().parents[1] / "templates" / "email_signin.html").read_text(encoding="utf-8")
)


def signin_code_html(code: str, minutes: int) -> str:
    """Render A201's approved A with one code and its actual expiry.

    No recipient or code is placed in a URL. Reject malformed internal inputs
    without including them in the error, so the sender's failure log stays safe.
    """
    if not isinstance(code, str) or re.fullmatch(r"[0-9]{6}", code) is None:
        raise ValueError("Invalid sign-in code")
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 1:
        raise ValueError("Invalid sign-in expiry")
    return _SIGNIN.substitute(code=escape(code), minutes=escape(str(minutes)))


_POLICY = Template(
    (Path(__file__).resolve().parents[1] / "templates" / "email_policy_notice.html").read_text(encoding="utf-8")
)


def policy_notice_html(*, heading: str, summary: str, effective: str, links: list[tuple[str, str]]) -> str:
    """F45: the material policy change email, in A201's style. Plain links to
    the public pages only: no tracking, no sign-in link. Every value is escaped."""
    link_html = "".join(
        f'<p style="margin:0 0 12px;font-family:Arial, Helvetica, sans-serif;font-size:16px;line-height:24px;">'
        f'<a class="email-link" href="{escape(url, quote=True)}" style="color:#4f46e5;">{escape(label)}</a></p>'
        for label, url in links
    )
    return _POLICY.substitute(
        title=escape(heading), heading=escape(heading), summary=escape(summary).replace("\n", "<br />"),
        effective=escape(effective), links=link_html,
    )
