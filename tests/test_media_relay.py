"""Media relay validation, broadcast file_id caching and support lock."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage

from app.admin_bot.broadcast import broadcast_media, broadcast_message
from app.db.models import User
from app.emojis import apply_premium_emojis
from app.db.repositories import support_repo
from app.services.media_relay import (
    SUPPORT_MAX_FILE_BYTES,
    SUPPORT_MEDIA_TYPES,
    MediaPayload,
    extract_media_from_message,
    relay_media,
)
from tests.admin_helpers import (
    make_document_message,
    make_photo_message,
    seed_rows,
    sqlite_factory,
)
from tests.helpers import FakeBot, FakeState, make_message


def _user() -> User:
    return User(
        telegram_id=555,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("0.00"),
    )


def test_extract_media_validates_size_before_download_and_allows_no_caption() -> None:
    too_big, _ = make_document_message(
        file_name="big.pdf", file_size=SUPPORT_MAX_FILE_BYTES + 1
    )
    result = extract_media_from_message(too_big, SUPPORT_MEDIA_TYPES, SUPPORT_MAX_FILE_BYTES)
    assert result.media is None
    assert "2 MB" in (result.error or "")

    ok_doc, _ = make_document_message(
        file_name="small.pdf", file_size=SUPPORT_MAX_FILE_BYTES
    )
    result = extract_media_from_message(ok_doc, SUPPORT_MEDIA_TYPES, SUPPORT_MAX_FILE_BYTES)
    assert result.error is None
    assert result.media.media_type == "document"
    assert result.media.file_size == SUPPORT_MAX_FILE_BYTES
    assert result.media.caption == ""

    photo, _, _ = make_photo_message()
    result = extract_media_from_message(photo, SUPPORT_MEDIA_TYPES, SUPPORT_MAX_FILE_BYTES)
    assert result.media.media_type == "photo"
    assert result.media.file_name == "photo.jpg"

    text, _ = make_message("just text", user_id=555)
    assert extract_media_from_message(
        text, SUPPORT_MEDIA_TYPES, SUPPORT_MAX_FILE_BYTES
    ).media is None


class _SourceBot:
    def __init__(self, data: bytes = b"x" * 100) -> None:
        self.data = data
        self.downloads = 0

    async def download(self, file_id, destination=None):
        self.downloads += 1
        destination.write(self.data)
        return destination


class _TargetBot:
    def __init__(self, *, flood_first: bool = False, forbidden: bool = False):
        self.sent: list[dict] = []
        self.messages: list[dict] = []
        self.uploads = 0
        self.flood_first = flood_first
        self.forbidden = forbidden

    async def _send(self, media_type: str, **kwargs):
        if self.forbidden:
            raise TelegramForbiddenError(
                method=SendMessage(chat_id=kwargs["chat_id"], text="x"),
                message="blocked",
            )
        if self.flood_first:
            self.flood_first = False
            from aiogram.exceptions import TelegramRetryAfter

            raise TelegramRetryAfter(
                method=SendMessage(chat_id=kwargs["chat_id"], text="x"),
                message="flood",
                retry_after=1,
            )
        payload = kwargs[media_type]
        if not isinstance(payload, str):
            self.uploads += 1
        file_id = payload if isinstance(payload, str) else "target-file-id"
        self.sent.append({"chat_id": kwargs["chat_id"], "file_id": file_id, **kwargs})
        if media_type == "photo":
            return SimpleNamespace(
                photo=[SimpleNamespace(file_id=file_id)]
            )
        return SimpleNamespace(
            **{media_type: SimpleNamespace(file_id=file_id)}
        )

    async def send_photo(self, **kwargs):
        return await self._send("photo", **kwargs)

    async def send_document(self, **kwargs):
        return await self._send("document", **kwargs)

    async def send_voice(self, **kwargs):
        return await self._send("voice", **kwargs)

    async def send_video(self, **kwargs):
        return await self._send("video", **kwargs)

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append({"chat_id": chat_id, "text": text})
        return SimpleNamespace(message_id=99)


@pytest.mark.parametrize("media_type", ["photo", "document", "voice", "video"])
@pytest.mark.asyncio
async def test_relay_media_dispatches_each_type(media_type: str) -> None:
    source = _SourceBot()
    target = _TargetBot()
    media = MediaPayload(media_type, "source-id", 100, "file.bin", "caption")
    result = await relay_media(
        source,
        target,
        media,
        chat_id=111,
        header="Header",
        max_bytes=SUPPORT_MAX_FILE_BYTES,
    )
    assert result.ok is True
    assert result.target_file_id == "target-file-id"
    assert target.sent[0][media_type] is not None
    assert target.sent[0]["caption"] == "Header\n\ncaption"


@pytest.mark.asyncio
async def test_relay_media_can_skip_caption_already_in_header() -> None:
    source = _SourceBot()
    target = _TargetBot()
    caption = "This caption is already inside the ticket header"
    header = f"Support Ticket\n\n💬 Message:\n{caption}"
    media = MediaPayload("document", "source-id", 100, "f.bin", caption)
    result = await relay_media(
        source,
        target,
        media,
        chat_id=111,
        header=header,
        include_media_caption=False,
    )
    assert result.ok is True
    sent_caption = target.sent[0]["caption"]
    assert sent_caption.count(caption) == 1
    assert sent_caption == header


@pytest.mark.asyncio
async def test_relay_media_captionless_media_has_no_empty_message_block() -> None:
    source = _SourceBot()
    target = _TargetBot()
    media = MediaPayload("photo", "source-id", 100, "p.jpg", "")
    result = await relay_media(
        source,
        target,
        media,
        chat_id=111,
        header="Support Ticket #1",
        include_media_caption=False,
    )
    assert result.ok is True
    assert target.sent[0]["caption"] == "Support Ticket #1"
    assert "None" not in target.sent[0]["caption"]
    assert target.messages == []


@pytest.mark.asyncio
async def test_relay_media_splits_oversized_caption() -> None:
    source = _SourceBot()
    target = _TargetBot()
    header = "H" * 1000
    media = MediaPayload("document", "source-id", 100, "f.bin", "C" * 100)
    result = await relay_media(
        source, target, media, chat_id=111, header=header
    )
    assert result.ok is True
    assert result.followup_sent is True
    assert len(target.sent[0]["caption"]) == len(header)
    assert target.messages[-1]["text"] == f"{header}\n\n{'C' * 100}"


@pytest.mark.asyncio
async def test_relay_overflow_split_never_duplicates_caption() -> None:
    source = _SourceBot()
    target = _TargetBot()
    caption = "UNIQUE-CAPTION"
    header = ("H" * 1100) + caption
    media = MediaPayload("document", "source-id", 100, "f.bin", caption)
    result = await relay_media(
        source,
        target,
        media,
        chat_id=111,
        header=header,
        include_media_caption=False,
    )
    assert result.ok is True
    assert result.followup_sent is True
    assert target.messages[-1]["text"].count(caption) == 1
    assert caption not in (target.sent[0]["caption"] or "")


@pytest.mark.asyncio
async def test_broadcast_media_downloads_and_uploads_once_then_reuses_file_id() -> None:
    admin = _SourceBot()
    user = _TargetBot()
    media = MediaPayload("video", "source-id", 100, "v.mp4", "")
    result = await broadcast_media(
        admin,
        user,
        [1, 2, 3, 4, 5],
        media=media,
        caption="hello",
        delay_seconds=0,
    )
    assert result.sent == 5
    assert admin.downloads == 1
    assert user.uploads == 1
    uploads = [item["video"] for item in user.sent]
    assert not isinstance(uploads[0], str)
    assert uploads[1:] == ["target-file-id"] * 4


@pytest.mark.asyncio
async def test_text_broadcast_bypasses_automatic_emoji_mapping() -> None:
    class MappingTextBot:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_message(
            self, chat_id, text, reply_markup=None, parse_mode=None
        ):
            self.sent.append(apply_premium_emojis(text))

    bot = MappingTextBot()
    await broadcast_message(
        bot, [1], kind="text", text="✅ 🔥 hello", delay_seconds=0
    )
    assert bot.sent == ["✅ 🔥 hello"]
    assert "<tg-emoji" not in bot.sent[0]


@pytest.mark.asyncio
async def test_media_caption_broadcast_bypasses_automatic_emoji_mapping() -> None:
    class MappingTargetBot(_TargetBot):
        async def _send(self, media_type: str, **kwargs):
            if kwargs.get("caption"):
                kwargs["caption"] = apply_premium_emojis(kwargs["caption"])
            return await super()._send(media_type, **kwargs)

    target = MappingTargetBot()
    await broadcast_media(
        _SourceBot(),
        target,
        [1],
        media=MediaPayload("document", "source-id", 100, "f.pdf", ""),
        caption="✅ 🔥 caption",
        delay_seconds=0,
    )
    assert target.sent[0]["caption"] == "✅ 🔥 caption"
    assert "<tg-emoji" not in target.sent[0]["caption"]


@pytest.mark.asyncio
async def test_broadcast_media_counts_blocked_and_honours_stop() -> None:
    blocked = await broadcast_media(
        _SourceBot(),
        _TargetBot(forbidden=True),
        [1, 2],
        media=MediaPayload("photo", "source-id", 10, "p.jpg", ""),
        delay_seconds=0,
    )
    assert (blocked.sent, blocked.blocked, blocked.failed) == (0, 2, 0)

    stop = asyncio.Event()
    stop.set()
    target = _TargetBot()
    stopped = await broadcast_media(
        _SourceBot(),
        target,
        [1, 2, 3],
        media=MediaPayload("photo", "source-id", 10, "p.jpg", ""),
        delay_seconds=0,
        stop_event=stop,
    )
    assert stopped.sent == 0
    assert target.sent == []


@pytest.mark.asyncio
async def test_support_pending_lock_unlocks_after_reply_or_close(
    bot_settings,
) -> None:
    from app.user_bot.handlers import support as support_handler

    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            ticket = await support_repo.create_ticket(
                session,
                user_id=555,
                user_message_id=1,
                message_text="first",
                media_type="photo",
                media_file_name="a.jpg",
                media_file_size=1024,
                user_bot_file_id="user-file",
            )
            await support_repo.set_media_file_ids(
                session,
                ticket.id,
                user_bot_file_id="user-file",
                admin_bot_file_id="admin-file",
            )
            stored = await support_repo.get_ticket(session, ticket.id)
            assert stored.media_type == "photo"
            assert stored.user_bot_file_id == "user-file"
            assert stored.admin_bot_file_id == "admin-file"

            blocked, sent = make_message("second", user_id=555)
            await support_handler.support_message_input(
                blocked,
                state=FakeState(),
                session=session,
                user=user,
                settings=bot_settings,
                bot=FakeBot(),
            )
            assert "active support request" in sent[0]["text"]
            assert len(await support_repo.get_open_tickets(session)) == 1

            await support_repo.mark_replied(session, ticket.id)
            unlocked, _ = make_message("third", user_id=555)
            await support_handler.support_message_input(
                unlocked,
                state=FakeState(),
                session=session,
                user=user,
                settings=bot_settings,
                bot=FakeBot(),
            )
            assert len(await support_repo.get_open_tickets(session)) == 1
