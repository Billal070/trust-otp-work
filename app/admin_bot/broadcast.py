"""Paced broadcast sender used by the admin bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from io import BytesIO

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import BufferedInputFile

from app.emojis import bypass_premium_emojis
from app.services.media_relay import MediaPayload

logger = logging.getLogger(__name__)

# ~20 messages per second.
BROADCAST_DELAY_SECONDS = 0.05


@dataclass(frozen=True, slots=True)
class BroadcastResult:
    total: int
    sent: int
    blocked: int
    failed: int


async def broadcast_message(
    bot: Bot,
    user_ids: Sequence[int],
    *,
    kind: str,
    text: str = "",
    photo_file_id: str | None = None,
    reply_markup=None,
    delay_seconds: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    stop_event: asyncio.Event | None = None,
    progress: Callable[[int, int, int, int], Awaitable[None]] | None = None,
) -> BroadcastResult:
    """Send a text/photo message to every user ID at ~20 messages/second.

    ``TelegramForbiddenError`` counts as blocked, ``TelegramBadRequest`` and
    other API errors count as failed; the loop always continues to the next
    recipient. Never raises for per-recipient errors.
    """
    ids = [int(user_id) for user_id in user_ids]
    delay = BROADCAST_DELAY_SECONDS if delay_seconds is None else delay_seconds
    sent = 0
    blocked = 0
    failed = 0

    for index, user_id in enumerate(ids):
        if stop_event is not None and stop_event.is_set():
            logger.info("Broadcast stopped by admin after %d users", index)
            break
        try:
            with bypass_premium_emojis():
                if kind == "photo":
                    await bot.send_photo(
                        chat_id=user_id,
                        photo=photo_file_id or "",
                        caption=text or None,
                        parse_mode="HTML",
                        reply_markup=reply_markup,
                    )
                else:
                    await bot.send_message(
                        chat_id=user_id,
                        text=text,
                        parse_mode="HTML",
                        reply_markup=reply_markup,
                    )
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
            logger.info("Broadcast skipped blocked user %s", user_id)
        except TelegramBadRequest as exc:
            failed += 1
            logger.warning("Broadcast bad request for user %s: %s", user_id, exc)
        except TelegramAPIError as exc:
            failed += 1
            logger.warning("Broadcast API error for user %s: %s", user_id, exc)
        except Exception:  # noqa: BLE001 - broadcast must continue
            failed += 1
            logger.exception("Unexpected broadcast error for user %s", user_id)

        if progress is not None and ((index + 1) % 25 == 0 or index + 1 == len(ids)):
            await progress(sent, blocked, failed, index + 1)
        if delay > 0 and index < len(ids) - 1:
            await sleep(delay)

    return BroadcastResult(
        total=len(ids), sent=sent, blocked=blocked, failed=failed
    )


def _extract_file_id(message, media_type: str) -> str | None:
    if message is None:
        return None
    if media_type == "photo":
        photos = getattr(message, "photo", None)
        return photos[-1].file_id if photos else None
    obj = getattr(message, media_type, None)
    return getattr(obj, "file_id", None) if obj is not None else None


async def _send_media(
    bot: Bot,
    *,
    chat_id: int,
    media_type: str,
    file: str | BufferedInputFile,
    caption: str | None,
    reply_markup,
):
    kwargs = {"chat_id": chat_id, "reply_markup": reply_markup}
    key = "photo" if media_type == "photo" else media_type
    kwargs[key] = file
    if media_type != "video_note":
        kwargs["caption"] = caption
        kwargs["parse_mode"] = "HTML"
    if media_type == "video":
        kwargs["supports_streaming"] = True
    return await getattr(bot, f"send_{media_type}")(**kwargs)


async def broadcast_media(
    admin_bot: Bot,
    user_bot: Bot,
    user_ids: Sequence[int],
    *,
    media: MediaPayload,
    caption: str = "",
    reply_markup=None,
    delay_seconds: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    stop_event: asyncio.Event | None = None,
    progress: Callable[[int, int, int, int], Awaitable[None]] | None = None,
) -> BroadcastResult:
    """Broadcast media with single-download / single-upload file_id caching."""
    ids = [int(user_id) for user_id in user_ids]
    delay = BROADCAST_DELAY_SECONDS if delay_seconds is None else delay_seconds
    sent = blocked = failed = 0
    processed = 0

    buffer = BytesIO()
    await admin_bot.download(media.file_id, destination=buffer)
    data: bytes | None = buffer.getvalue()
    buffer.close()
    cached_file_id: str | None = None
    media_caption = (caption or "")[:1024] or None

    for index, user_id in enumerate(ids):
        if stop_event is not None and stop_event.is_set():
            logger.info("Broadcast stopped by admin after %d users", processed)
            break
        attempt = 0
        while True:
            attempt += 1
            try:
                with bypass_premium_emojis():
                    if cached_file_id is not None:
                        await _send_media(
                            user_bot,
                            chat_id=user_id,
                            media_type=media.media_type,
                            file=cached_file_id,
                            caption=media_caption,
                            reply_markup=reply_markup,
                        )
                    else:
                        if data is None:
                            raise RuntimeError(
                                "Broadcast media bytes were released"
                            )
                        sent_message = await _send_media(
                            user_bot,
                            chat_id=user_id,
                            media_type=media.media_type,
                            file=BufferedInputFile(
                                data, filename=media.file_name
                            ),
                            caption=media_caption,
                            reply_markup=reply_markup,
                        )
                        cached_file_id = _extract_file_id(
                            sent_message, media.media_type
                        )
                    # Release the raw bytes as soon as the reusable file_id is
                    # captured (remaining users upload nothing).
                    data = None
                sent += 1
                break
            except TelegramRetryAfter as exc:
                if attempt >= 3:
                    failed += 1
                    break
                await sleep(float(exc.retry_after) + 1.0)
            except TelegramForbiddenError:
                blocked += 1
                break
            except TelegramBadRequest as exc:
                failed += 1
                logger.warning("Broadcast media bad request for %s: %s", user_id, exc)
                break
            except TelegramAPIError as exc:
                failed += 1
                logger.warning("Broadcast media API error for %s: %s", user_id, exc)
                break
            except Exception:  # noqa: BLE001 - broadcast must continue
                failed += 1
                logger.exception("Unexpected broadcast media error for %s", user_id)
                break

        processed += 1
        if progress is not None and (processed % 25 == 0 or processed == len(ids)):
            await progress(sent, blocked, failed, processed)
        if delay > 0 and index < len(ids) - 1:
            await sleep(delay)

    return BroadcastResult(
        total=len(ids), sent=sent, blocked=blocked, failed=failed
    )
