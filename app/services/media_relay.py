"""Cross-bot media extraction, validation and relay utilities."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, Message

logger = logging.getLogger(__name__)

SUPPORT_MAX_FILE_BYTES = 2 * 1024 * 1024
BROADCAST_MAX_FILE_BYTES = 20 * 1024 * 1024
SUPPORT_MEDIA_TYPES = frozenset({"photo", "document", "voice", "video"})
BROADCAST_MEDIA_TYPES = frozenset(
    {"photo", "video", "voice", "audio", "document", "animation", "video_note"}
)

_DEFAULT_NAMES = {
    "photo": "photo.jpg",
    "document": "document.bin",
    "voice": "voice.ogg",
    "video": "video.mp4",
    "audio": "audio.mp3",
    "animation": "animation.mp4",
    "video_note": "video_note.mp4",
}
_FILE_ATTRS = {
    "photo": ("photo", True),
    "document": ("document", False),
    "voice": ("voice", False),
    "video": ("video", False),
    "audio": ("audio", False),
    "animation": ("animation", False),
    "video_note": ("video_note", False),
}


@dataclass(frozen=True, slots=True)
class MediaPayload:
    media_type: str
    file_id: str
    file_size: int | None
    file_name: str
    caption: str


@dataclass(frozen=True, slots=True)
class MediaExtraction:
    media: MediaPayload | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class RelayResult:
    ok: bool
    target_file_id: str | None = None
    message: Any = None
    followup_sent: bool = False
    error: str | None = None


def _media_object(message: Message, media_type: str):
    attr, is_photo = _FILE_ATTRS[media_type]
    value = getattr(message, attr, None)
    if value is None:
        return None
    if is_photo:
        return value[-1] if value else None
    return value


def extract_media_from_message(
    message: Message,
    allowed_types: frozenset[str],
    max_bytes: int,
) -> MediaExtraction:
    """Inspect a Telegram message and validate media size before download."""
    for media_type in _FILE_ATTRS:
        media_object = _media_object(message, media_type)
        if media_object is None:
            continue
        if media_type not in allowed_types:
            return MediaExtraction(
                error=f"Unsupported media type: {media_type}."
            )
        file_size = getattr(media_object, "file_size", None)
        if file_size is not None and int(file_size) > max_bytes:
            return MediaExtraction(
                error=(
                    "File too large. Max allowed: "
                    f"{max_bytes // (1024 * 1024)} MB."
                )
            )
        file_name = (
            getattr(media_object, "file_name", None)
            or _DEFAULT_NAMES.get(media_type, "file.bin")
        )
        caption = (message.html_text or message.caption or "").strip()
        return MediaExtraction(
            media=MediaPayload(
                media_type=media_type,
                file_id=media_object.file_id,
                file_size=file_size,
                file_name=file_name,
                caption=caption,
            )
        )
    return MediaExtraction()


def _target_file_id(message, media_type: str) -> str | None:
    if message is None:
        return None
    if media_type == "photo":
        photos = getattr(message, "photo", None)
        return photos[-1].file_id if photos else None
    obj = getattr(message, media_type, None)
    return getattr(obj, "file_id", None) if obj is not None else None


async def relay_media(
    source_bot: Bot,
    target_bot: Bot,
    media: MediaPayload,
    *,
    chat_id: int | str,
    header: str = "",
    reply_markup=None,
    max_bytes: int | None = None,
    include_media_caption: bool = True,
) -> RelayResult:
    """Download once and re-upload media through the other bot."""
    try:
        buffer = BytesIO()
        downloaded = await source_bot.download(media.file_id, destination=buffer)
        data = (
            downloaded.getvalue()
            if hasattr(downloaded, "getvalue")
            else buffer.getvalue()
        )
        if not data:
            return RelayResult(ok=False, error="Empty downloaded file.")
        if max_bytes is not None and len(data) > max_bytes:
            return RelayResult(ok=False, error="File too large after download.")

        full_caption = header
        # Support callers already embed the user's caption in the ticket/reply
        # header; appending media.caption again would duplicate it.
        if include_media_caption and media.caption:
            full_caption = (
                f"{header}\n\n{media.caption}" if header else media.caption
            )
        followup = ""
        media_caption = full_caption
        if len(full_caption) > 1024:
            media_caption = header[:1024]
            followup = full_caption
        if media.media_type == "video_note":
            followup = full_caption
            media_caption = ""

        upload = BufferedInputFile(data, filename=media.file_name)
        kwargs: dict[str, Any] = {
            "chat_id": chat_id,
            "reply_markup": reply_markup,
        }
        if media.media_type != "video_note":
            kwargs["parse_mode"] = "HTML"
        if media.media_type == "photo":
            kwargs["photo"] = upload
        else:
            kwargs[media.media_type] = upload
        if media.media_type != "video_note":
            kwargs["caption"] = media_caption or None
        if media.media_type == "video":
            kwargs["supports_streaming"] = True

        sender = getattr(target_bot, f"send_{media.media_type}")
        sent = await sender(**kwargs)
        target_file_id = _target_file_id(sent, media.media_type)
        followup_sent = False
        if followup:
            await target_bot.send_message(
                chat_id=chat_id, text=followup, parse_mode="HTML"
            )
            followup_sent = True
        return RelayResult(
            ok=True,
            target_file_id=target_file_id,
            message=sent,
            followup_sent=followup_sent,
        )
    except TelegramAPIError as exc:
        logger.warning("Media relay failed: %s", exc)
        return RelayResult(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - never break the caller
        logger.exception("Unexpected media relay error")
        return RelayResult(ok=False, error=str(exc))
