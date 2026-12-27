"""Pure helpers for native notification text.

Notifications are a visible surface, so every string that reaches one is
redacted, collapsed to one line and bounded.  The desktop shell's WebKit
notifications and the DSH plugin's background notifications deliberately share
this privacy rule: never expose a launch token or a secret-looking value.
"""
from __future__ import annotations

from .host import redact_text

FALLBACK_TITLE = "DeepSeek Harness"
MAX_TITLE_CHARS = 120
MAX_BODY_CHARS = 300


def clean_text(text: str | None, *, limit: int) -> str:
    """Return a redacted single-line string bounded to *limit* characters."""

    value = redact_text(str(text or ""))
    value = " ".join(value.split())
    if len(value) > limit:
        value = value[: max(0, limit - 1)].rstrip() + "…"
    return value


def notification_payload(title: str | None, body: str | None) -> tuple[str, str]:
    """Sanitize title/body for a native notification."""

    clean_title = clean_text(title, limit=MAX_TITLE_CHARS) or FALLBACK_TITLE
    clean_body = clean_text(body, limit=MAX_BODY_CHARS)
    return clean_title, clean_body
