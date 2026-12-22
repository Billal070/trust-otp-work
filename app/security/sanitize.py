"""Secret-safe error sanitizing for panel health and admin alerts."""

from __future__ import annotations

import re
from collections.abc import Iterable

_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_COOKIE_RE = re.compile(r"(?i)(PHPSESSID|sesskey)=([^;\s&]+)")
_QUERY_RE = re.compile(
    r"(?i)([?&](?:token|api_key|key|password|secret)=)([^&\s]+)"
)
_ASSIGN_RE = re.compile(
    r"(?i)\b(password|passwd|token|api_key|secret)=([^&\s]+)"
)


def sanitize_panel_error(
    err: Exception | str, secrets: Iterable[str] = ()
) -> str:
    text = str(err or "")
    for secret in secrets:
        if secret:
            text = text.replace(str(secret), "***")
    text = _BEARER_RE.sub("Bearer ***", text)
    text = _COOKIE_RE.sub(lambda match: f"{match.group(1)}=***", text)
    text = _QUERY_RE.sub(lambda match: f"{match.group(1)}***", text)
    text = _ASSIGN_RE.sub(lambda match: f"{match.group(1)}=***", text)
    return text[:300]
