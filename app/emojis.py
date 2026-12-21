"""Telegram Premium custom emoji registry and HTML injection helpers.

The data comes from ``premium_emojis.txt`` (generated into
:mod:`app.premium_emoji_data`). Variation selectors (``\ufe0f``) are treated
as optional everywhere, and multi-codepoint sequences (country flags, tag
flags such as England/Scotland/Wales) are matched longest-first.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.enums import ParseMode
from aiogram.methods import EditMessageText, SendMessage

from app.config import get_settings
from app.premium_emoji_data import (
    BACK_BTN_EMOJI_ID,
    PAYMENT_METHOD_BRAND_PATTERNS,
    PREMIUM_EMOJI_ROWS,
    SERVICE_BRAND_PATTERNS,
)

_VARIATION_SELECTORS = ("\ufe0f", "\ufe0e")
_BYPASS_PREMIUM_EMOJIS: ContextVar[bool] = ContextVar(
    "bypass_premium_emojis", default=False
)


@contextmanager
def bypass_premium_emojis():
    """Send broadcast text/captions exactly as the admin wrote them."""
    token = _BYPASS_PREMIUM_EMOJIS.set(True)
    try:
        yield
    finally:
        _BYPASS_PREMIUM_EMOJIS.reset(token)


def premium_emojis_bypassed() -> bool:
    return _BYPASS_PREMIUM_EMOJIS.get()


def normalize_emoji(value: str) -> str:
    """Drop Unicode variation selectors so ⚙️ and ⚙ compare equal."""
    text = value or ""
    for selector in _VARIATION_SELECTORS:
        text = text.replace(selector, "")
    return text


_SERVICE_BRAND_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), emoji_id)
    for pattern, emoji_id in SERVICE_BRAND_PATTERNS.values()
)


def get_service_custom_emoji_id(service_name: str | None) -> str | None:
    """Return the brand app-icon ID for a service name, if one matches."""
    name = (service_name or "").strip()
    if not name:
        return None
    for rule, emoji_id in _SERVICE_BRAND_RULES:
        if rule.search(name):
            return emoji_id
    return None


def service_brand_icon_html(
    service_name: str | None,
    fallback: str = "",
    *,
    enabled: bool | None = None,
) -> str:
    """Brand app icon as ``<tg-emoji>`` HTML (or ``fallback``).

    The neutral 🔹 glyph is intentionally unmapped, so ``apply_premium_emojis``
    never double-wraps the generated tag.
    """
    if enabled is None:
        enabled = get_settings().premium_emojis_enabled
    emoji_id = get_service_custom_emoji_id(service_name)
    if enabled and emoji_id:
        return f'<tg-emoji emoji-id="{emoji_id}">🔹</tg-emoji>'
    return fallback


def premium_emoji_html(emoji_id: str | None, fallback: str) -> str:
    """Render one custom emoji as ``<tg-emoji>`` when enabled."""
    if not get_settings().premium_emojis_enabled or not emoji_id:
        return fallback
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'


_PAYMENT_BRAND_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), emoji_id)
    for pattern, emoji_id in PAYMENT_METHOD_BRAND_PATTERNS.values()
)


def get_payment_method_custom_emoji_id(
    method_name: str | None,
) -> str | None:
    """Return the brand icon ID for a payment method name, if any."""
    name = (method_name or "").strip()
    if not name:
        return None
    for rule, emoji_id in _PAYMENT_BRAND_RULES:
        if rule.search(name):
            return emoji_id
    return None


def payment_method_icon_html(
    method_name: str | None, fallback: str = "💵"
) -> str:
    """Brand icon as ``<tg-emoji>`` HTML for a payment method.

    Unmatched custom methods fall back to the registered 💵 premium emoji.
    """
    if not get_settings().premium_emojis_enabled:
        return fallback
    emoji_id = get_payment_method_custom_emoji_id(method_name)
    if emoji_id:
        return f'<tg-emoji emoji-id="{emoji_id}">🔹</tg-emoji>'
    fallback_id = PREMIUM_EMOJI_MAP.get(fallback)
    if fallback_id:
        return f'<tg-emoji emoji-id="{fallback_id}">{fallback}</tg-emoji>'
    return fallback


# Primary ID per emoji (first occurrence wins). Both the raw file form and
# the variation-selector-free form are valid lookup keys.
PREMIUM_EMOJI_MAP: dict[str, str] = {}
_IDS_BY_NORMALIZED: dict[str, list[str]] = {}

for _emoji, _emoji_id in PREMIUM_EMOJI_ROWS:
    _normalized = normalize_emoji(_emoji)
    PREMIUM_EMOJI_MAP.setdefault(_emoji, _emoji_id)
    PREMIUM_EMOJI_MAP.setdefault(_normalized, _emoji_id)
    _IDS_BY_NORMALIZED.setdefault(_normalized, []).append(_emoji_id)

# Multiple IDs from the file (e.g. 🔥, ⚠️, 💬, 💎), default first.
EMOJI_VARIANTS: dict[str, tuple[str, ...]] = {
    key: tuple(ids) for key, ids in _IDS_BY_NORMALIZED.items() if len(ids) > 1
}

# Logical upgrades for common emojis that are not in the premium file. The
# button/text keeps its meaning while the registered premium icon is used.
EMOJI_ALIASES: dict[str, str] = {
    "📋": "✔️",
    "💰": "💵",
    "🔄": "⚙️",
    "📱": "🌐",
    "👤": "💎",
    "👥": "💎",
    "📢": "🔔",
    "📤": "➕",
    "⏳": "❗️",
    "🔍": "📌",
    "🧾": "💵",
    "✏️": "🎚️",
    "🗑️": "❌",
    "🔙": "❌",
    "➡️": "🔥",
    "⬅️": "🎚️",
    "🧩": "🎚️",
    "⏸️": "🎚️",
    "▶️": "🎚️",
    "🚫": "❌",
    "🏆": "🥇",
    "🔴": "💬",
    "📩": "✉️",
    "📜": "📊",
    "🛠️": "⚙️",
    "🔗": "🌐",
    "🔢": "🎚️",
    "💳": "💵",
    "🗣️": "💬",
    "🔓": "✔️",
    "🎁": "⭐",
    "💸": "💵",
    "📝": "✉️",
    "🕒": "📌",
    "🔐": "✔️",
    "☎️": "📌",
    "📦": "💎",
    "🔑": "✔️",
    "🗂️": "📊",
    "👇": "❗️",
    "🚀": "🔥",
    "🏦": "💵",
    "🪪": "💎",
    "🆔": "📌",
    "📄": "📊",
    "📡": "🎚️",
    "👁️": "📌",
    "↩️": "❌",
    "🔀": "🎚️",
    "➖": "❌",
    "🌍": "🌐",
    "⏮️": "❌",
    "◀️": "❌",
    "🧪": "🎚️",
}

# Longest-first match table: raw form, normalized form and normalized+FE0F.
_MATCH_VARIANTS: dict[str, str] = {}
for _emoji, _emoji_id in PREMIUM_EMOJI_ROWS:
    _normalized = normalize_emoji(_emoji)
    for _variant in (_emoji, _normalized, f"{_normalized}\ufe0f"):
        if _variant:
            _MATCH_VARIANTS.setdefault(_variant, _emoji_id)
_SORTED_MATCHES: tuple[tuple[str, str], ...] = tuple(
    sorted(_MATCH_VARIANTS.items(), key=lambda item: len(item[0]), reverse=True)
)

_ALIAS_VARIANTS: dict[str, str] = {}
for _source, _target in EMOJI_ALIASES.items():
    for _variant in (_source, normalize_emoji(_source), f"{normalize_emoji(_source)}\ufe0f"):
        if _variant:
            _ALIAS_VARIANTS.setdefault(_variant, _target)
_SORTED_ALIASES: tuple[tuple[str, str], ...] = tuple(
    sorted(_ALIAS_VARIANTS.items(), key=lambda item: len(item[0]), reverse=True)
)

_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_TAG_NAME_RE = re.compile(r"^</?\s*([A-Za-z][\w-]*)")


def _match_at(text: str, index: int) -> tuple[int, str | None, str | None]:
    """Return ``(consumed, fallback_text, emoji_id)`` at ``index``.

    Direct registry matches win; unknown-but-aliased emojis are replaced by
    their logical registered premium emoji.
    """
    for variant, emoji_id in _SORTED_MATCHES:
        if text.startswith(variant, index):
            return len(variant), variant, emoji_id
    for variant, target in _SORTED_ALIASES:
        if text.startswith(variant, index):
            return len(variant), target, PREMIUM_EMOJI_MAP.get(target)
    return 0, None, None


def find_leading_emoji(text: str) -> tuple[str, str | None]:
    """Return the longest mapped/aliased emoji at the start of ``text``."""
    consumed, _, emoji_id = _match_at(text, 0)
    return text[:consumed], emoji_id


def button_icon(text: str) -> tuple[str, str | None]:
    """Split a leading premium emoji off a button label.

    Returns ``(clean_text, icon_custom_emoji_id)``. A button containing only
    an emoji is left untouched (never stripped to an empty label). Any button
    whose clean label starts with ``Back`` uses the global Back emoji ID.
    """
    raw = text or ""
    variant, emoji_id = find_leading_emoji(raw)
    rest = raw
    if variant:
        rest = raw[len(variant) :]
        if rest.startswith(" "):
            rest = rest[1:]
    if not rest.strip():
        return text, None
    if rest.lstrip().lower().startswith("back"):
        emoji_id = BACK_BTN_EMOJI_ID
    return rest, emoji_id


def plain_button_text(text: str) -> str:
    """Reply-keyboard text Telegram sends back after icon stripping.

    NFKD folds Unicode mathematical-bold labels (𝗚𝗲𝘁) back to ASCII so the
    same handler matches both the new bold keyboard and legacy plain buttons.
    """
    return unicodedata.normalize("NFKD", button_icon(text)[0])


def button_text_matches(expected: str):
    """Aiogram-compatible filter comparing normalized incoming button text.

    ``F.text == plain_button_text(...)`` compares the raw bold string against
    an ASCII-normalized constant and never matches. This predicate normalizes
    both sides so bold and legacy labels route to the same handler.
    """
    target = plain_button_text(expected)

    def _predicate(event) -> bool:
        text = getattr(event, "text", None)
        return text is not None and plain_button_text(text) == target

    return _predicate


def _convert_text_segment(segment: str) -> str:
    if not segment:
        return segment
    result: list[str] = []
    index = 0
    length = len(segment)
    while index < length:
        consumed, fallback, emoji_id = _match_at(segment, index)
        if consumed and emoji_id is not None and fallback is not None:
            result.append(
                f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'
            )
            index += consumed
        else:
            result.append(segment[index])
            index += 1
    return "".join(result)


def apply_premium_emojis(html_text: str) -> str:
    """Wrap mapped emojis in ``<tg-emoji>`` without touching markup.

    HTML tags/attributes are left untouched, existing ``<tg-emoji>`` content
    is never double-wrapped, and ``<code>`` / ``<pre>`` blocks stay plain.
    """
    if not html_text or _BYPASS_PREMIUM_EMOJIS.get():
        return html_text

    output: list[str] = []
    position = 0
    code_depth = 0
    pre_depth = 0
    tg_depth = 0

    for match in _TAG_RE.finditer(html_text):
        segment = html_text[position : match.start()]
        if code_depth == 0 and pre_depth == 0 and tg_depth == 0:
            output.append(_convert_text_segment(segment))
        else:
            output.append(segment)

        tag = match.group(0)
        output.append(tag)
        name_match = _TAG_NAME_RE.match(tag)
        name = (name_match.group(1) if name_match else "").lower()
        closing = tag.startswith("</")
        if name == "code":
            code_depth = max(0, code_depth + (-1 if closing else 1))
        elif name == "pre":
            pre_depth = max(0, pre_depth + (-1 if closing else 1))
        elif name == "tg-emoji":
            tg_depth = max(0, tg_depth + (-1 if closing else 1))
        position = match.end()

    tail = html_text[position:]
    if code_depth == 0 and pre_depth == 0 and tg_depth == 0:
        output.append(_convert_text_segment(tail))
    else:
        output.append(tail)
    return "".join(output)


def _effective_parse_mode(bot: Bot, method) -> str | None:
    parse_mode = getattr(method, "parse_mode", None)
    if isinstance(parse_mode, Default):
        parse_mode = bot.default.parse_mode
    if parse_mode is None:
        parse_mode = bot.default.parse_mode
    if isinstance(parse_mode, ParseMode):
        return parse_mode.value
    return str(parse_mode) if parse_mode is not None else None


class PremiumEmojiMiddleware(BaseRequestMiddleware):
    """Inject premium emojis into outgoing HTML Send/EditMessage requests.

    ``AnswerCallbackQuery`` is deliberately not handled: alert popups are
    plain text and would show raw ``<tg-emoji>`` tags.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    async def __call__(self, make_request, bot: Bot, method):  # type: ignore[override]
        if (
            self.enabled
            and not _BYPASS_PREMIUM_EMOJIS.get()
            and isinstance(method, (SendMessage, EditMessageText))
            and (_effective_parse_mode(bot, method) or "").lower() == "html"
        ):
            text = getattr(method, "text", None)
            if isinstance(text, str) and text:
                method.text = apply_premium_emojis(text)
        return await make_request(bot, method)


def register_premium_emoji_middleware(bot: Bot, *, enabled: bool = True) -> None:
    """Attach the HTML premium-emoji injector to a bot's request pipeline."""
    bot.session.middleware.register(PremiumEmojiMiddleware(enabled=enabled))


def iter_premium_emojis() -> Iterator[tuple[str, str]]:
    """Iterate every raw ``(emoji, id)`` row from the source file."""
    yield from PREMIUM_EMOJI_ROWS


# Convenience for callers that want both button types without importing them.
__all__ = [
    "EMOJI_ALIASES",
    "EMOJI_VARIANTS",
    "PREMIUM_EMOJI_MAP",
    "PremiumEmojiMiddleware",
    "apply_premium_emojis",
    "button_icon",
    "button_text_matches",
    "bypass_premium_emojis",
    "find_leading_emoji",
    "get_payment_method_custom_emoji_id",
    "get_service_custom_emoji_id",
    "iter_premium_emojis",
    "normalize_emoji",
    "plain_button_text",
    "payment_method_icon_html",
    "premium_emoji_html",
    "register_premium_emoji_middleware",
    "service_brand_icon_html",
]
