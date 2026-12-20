"""Admin Force Join channel CRUD (Settings -> 🔔 Force Join)."""

from __future__ import annotations

import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_FJ_ADD,
    CB_FJ_BACK,
    CB_FJ_DELETE_CONFIRM_PREFIX,
    CB_FJ_DELETE_PREFIX,
    CB_FJ_EDIT_CHAT_PREFIX,
    CB_FJ_EDIT_TITLE_PREFIX,
    CB_FJ_EDIT_URL_PREFIX,
    CB_FJ_TOGGLE_PREFIX,
    CB_FJ_VIEW_PREFIX,
    CB_FORCE_JOIN,
)
from app.admin_bot.keyboards.inline import (
    force_join_cancel_keyboard,
    force_join_delete_confirm_keyboard,
    force_join_detail_keyboard,
    force_join_hub_keyboard,
)
from app.admin_bot.states import AdminForceJoinStates
from app.db.models import ForceJoinChannel
from app.db.repositories import force_join_repo
from app.services.force_join import invalidate_force_join_cache
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, truncate

router = Router(name="admin_force_join")

_CHAT_ID_RE = re.compile(r"^(?:-100\d+|@[A-Za-z][A-Za-z0-9_]{4,31})$")
_URL_RE = re.compile(r"^https?://t\.me/", re.IGNORECASE)


def validate_chat_id(value: str) -> str | None:
    cleaned = (value or "").strip()
    return cleaned if _CHAT_ID_RE.match(cleaned) else None


def validate_invite_url(value: str) -> str | None:
    cleaned = (value or "").strip()
    return cleaned if _URL_RE.match(cleaned) else None


def _hub_text(channels: list[ForceJoinChannel]) -> str:
    active = sum(1 for channel in channels if channel.is_active)
    lines = [
        "🔔 <b>Force Join Management</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📦 <b>Configured:</b> {len(channels)} · ✅ <b>Active:</b> {active}",
        "",
    ]
    if channels:
        for channel in channels:
            lines.append(
                f"{'✅' if channel.is_active else '❌'} "
                f"<b>{esc(truncate(channel.title, 40))}</b>\n"
                f"   🆔 <code>{esc(channel.chat_id)}</code>\n"
                f"   🌐 {esc(truncate(channel.invite_url, 80))}"
            )
    else:
        lines.append("<i>No channels/groups configured yet.</i>")
    lines.extend(
        [
            "",
            "💡 <i>Add the User Bot as an administrator in each channel/"
            "group so membership checks work reliably.</i>",
        ]
    )
    return "\n".join(lines)


def _detail_text(channel: ForceJoinChannel) -> str:
    status = "✅ Active" if channel.is_active else "❌ Disabled"
    return (
        f"🔔 <b>Force Join Channel #{channel.id}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📛 <b>Title:</b> {esc(channel.title)}\n"
        f"🆔 <b>Chat ID:</b> <code>{esc(channel.chat_id)}</code>\n"
        f"🌐 <b>Invite URL:</b> {esc(truncate(channel.invite_url, 120))}\n"
        f"📌 <b>Status:</b> {status}"
    )


async def show_force_join_hub(
    message: Message, *, session: AsyncSession
) -> None:
    channels = await force_join_repo.list_all(session)
    await message.answer(
        _hub_text(channels),
        reply_markup=force_join_hub_keyboard(channels),
        parse_mode="HTML",
    )


async def _edit_hub(
    call: CallbackQuery,
    session: AsyncSession,
    notice: str | None = None,
) -> None:
    channels = await force_join_repo.list_all(session)
    text = _hub_text(channels)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, force_join_hub_keyboard(channels))


async def _edit_detail(
    call: CallbackQuery,
    session: AsyncSession,
    channel_id: int,
    notice: str | None = None,
) -> ForceJoinChannel | None:
    channel = await force_join_repo.get(session, channel_id)
    if channel is None:
        await answer_callback(call, "⚠️ Channel not found.", show_alert=True)
        return None
    text = _detail_text(channel)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, force_join_detail_keyboard(channel))
    return channel


@router.callback_query(F.data == CB_FORCE_JOIN)
async def cb_force_join(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await _edit_hub(call, session)
    await answer_callback(call)


@router.callback_query(F.data == CB_FJ_BACK)
async def cb_force_join_back(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await _edit_hub(call, session, "❌ Action cancelled.")
    await answer_callback(call)


# ─────────────────────────────────────────────────────────────────────────────
# Add flow
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_FJ_ADD)
async def cb_force_join_add(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminForceJoinStates.adding_title)
    await safe_edit(
        call,
        "➕ <b>Add Channel / Group</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Step 1/3 · Send the <b>Display Title</b> "
        "(e.g. <code>Official Channel</code>).",
        force_join_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminForceJoinStates.adding_title, ~F.text.startswith("/"))
async def add_title_input(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not 1 <= len(title) <= 120:
        await message.answer(
            "❌ Send a title between 1 and 120 characters.",
            reply_markup=force_join_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    await state.update_data(fj_title=title)
    await state.set_state(AdminForceJoinStates.adding_chat_id)
    await message.answer(
        "Step 2/3 · Send the <b>Chat ID or @username</b> "
        "(e.g. <code>-1001234567890</code> or <code>@mychannel</code>).",
        reply_markup=force_join_cancel_keyboard(),
        parse_mode="HTML",
    )


@router.message(AdminForceJoinStates.adding_chat_id, ~F.text.startswith("/"))
async def add_chat_id_input(message: Message, state: FSMContext) -> None:
    chat_id = validate_chat_id(message.text or "")
    if chat_id is None:
        await message.answer(
            "❌ Invalid chat ID. Send <code>-100...</code> or "
            "<code>@username</code>.",
            reply_markup=force_join_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    await state.update_data(fj_chat_id=chat_id)
    await state.set_state(AdminForceJoinStates.adding_invite_url)
    await message.answer(
        "Step 3/3 · Send the <b>Invite URL</b> "
        "(<code>https://t.me/...</code>).",
        reply_markup=force_join_cancel_keyboard(),
        parse_mode="HTML",
    )


@router.message(AdminForceJoinStates.adding_invite_url, ~F.text.startswith("/"))
async def add_invite_url_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    invite_url = validate_invite_url(message.text or "")
    if invite_url is None:
        await message.answer(
            "❌ Invalid invite URL. It must start with "
            "<code>https://t.me/</code>.",
            reply_markup=force_join_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    data = await state.get_data()
    channel = await force_join_repo.create(
        session,
        title=str(data.get("fj_title") or ""),
        chat_id=str(data.get("fj_chat_id") or ""),
        invite_url=invite_url,
    )
    invalidate_force_join_cache()
    await state.clear()
    await message.answer(
        "✅ Channel added.\n\n" + _detail_text(channel),
        reply_markup=force_join_detail_keyboard(channel),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Detail / edit / toggle / delete
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith(CB_FJ_VIEW_PREFIX))
async def cb_force_join_view(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_FJ_VIEW_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid channel ID.", show_alert=True)
        return
    await _edit_detail(call, session, int(raw))
    await answer_callback(call)


async def _begin_edit(
    call: CallbackQuery,
    state: FSMContext,
    *,
    prefix: str,
    new_state,
    prompt: str,
) -> None:
    raw = (call.data or "")[len(prefix) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid channel ID.", show_alert=True)
        return
    await state.clear()
    await state.set_state(new_state)
    await state.update_data(fj_channel_id=int(raw))
    await safe_edit(call, prompt, force_join_cancel_keyboard())
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FJ_EDIT_TITLE_PREFIX))
async def cb_edit_title(
    call: CallbackQuery, state: FSMContext
) -> None:
    await _begin_edit(
        call,
        state,
        prefix=CB_FJ_EDIT_TITLE_PREFIX,
        new_state=AdminForceJoinStates.editing_title,
        prompt="⚙️ Send the new <b>Title</b> (1–120 characters).",
    )


@router.message(AdminForceJoinStates.editing_title, ~F.text.startswith("/"))
async def edit_title_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    title = (message.text or "").strip()
    data = await state.get_data()
    channel_id = data.get("fj_channel_id")
    if not title or len(title) > 120:
        await message.answer(
            "❌ Send a title between 1 and 120 characters.",
            reply_markup=force_join_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    await force_join_repo.update(session, int(channel_id), title=title)
    invalidate_force_join_cache()
    await state.clear()
    channel = await force_join_repo.get(session, int(channel_id))
    if channel is not None:
        await message.answer(
            "✅ Title updated.\n\n" + _detail_text(channel),
            reply_markup=force_join_detail_keyboard(channel),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith(CB_FJ_EDIT_CHAT_PREFIX))
async def cb_edit_chat(call: CallbackQuery, state: FSMContext) -> None:
    await _begin_edit(
        call,
        state,
        prefix=CB_FJ_EDIT_CHAT_PREFIX,
        new_state=AdminForceJoinStates.editing_chat_id,
        prompt="📌 Send the new <b>Chat ID or @username</b>.",
    )


@router.message(AdminForceJoinStates.editing_chat_id, ~F.text.startswith("/"))
async def edit_chat_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    chat_id = validate_chat_id(message.text or "")
    if chat_id is None:
        await message.answer(
            "❌ Invalid chat ID. Send <code>-100...</code> or "
            "<code>@username</code>.",
            reply_markup=force_join_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    data = await state.get_data()
    channel_id = int(data.get("fj_channel_id"))
    await force_join_repo.update(session, channel_id, chat_id=chat_id)
    invalidate_force_join_cache()
    await state.clear()
    channel = await force_join_repo.get(session, channel_id)
    if channel is not None:
        await message.answer(
            "✅ Chat ID updated.\n\n" + _detail_text(channel),
            reply_markup=force_join_detail_keyboard(channel),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith(CB_FJ_EDIT_URL_PREFIX))
async def cb_edit_url(call: CallbackQuery, state: FSMContext) -> None:
    await _begin_edit(
        call,
        state,
        prefix=CB_FJ_EDIT_URL_PREFIX,
        new_state=AdminForceJoinStates.editing_invite_url,
        prompt="🌐 Send the new <b>Invite URL</b> (<code>https://t.me/...</code>).",
    )


@router.message(AdminForceJoinStates.editing_invite_url, ~F.text.startswith("/"))
async def edit_url_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    invite_url = validate_invite_url(message.text or "")
    if invite_url is None:
        await message.answer(
            "❌ Invalid invite URL. It must start with "
            "<code>https://t.me/</code>.",
            reply_markup=force_join_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    data = await state.get_data()
    channel_id = int(data.get("fj_channel_id"))
    await force_join_repo.update(
        session, channel_id, invite_url=invite_url
    )
    invalidate_force_join_cache()
    await state.clear()
    channel = await force_join_repo.get(session, channel_id)
    if channel is not None:
        await message.answer(
            "✅ Invite URL updated.\n\n" + _detail_text(channel),
            reply_markup=force_join_detail_keyboard(channel),
            parse_mode="HTML",
        )


@router.callback_query(F.data.startswith(CB_FJ_TOGGLE_PREFIX))
async def cb_toggle_channel(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_FJ_TOGGLE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid channel ID.", show_alert=True)
        return
    channel = await force_join_repo.toggle_active(session, int(raw))
    invalidate_force_join_cache()
    if channel is None:
        await answer_callback(call, "⚠️ Channel not found.", show_alert=True)
        return
    await _edit_detail(
        call,
        session,
        channel.id,
        f"{'✅ Enabled' if channel.is_active else '❌ Disabled'}.",
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FJ_DELETE_PREFIX))
async def cb_delete_channel(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_FJ_DELETE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid channel ID.", show_alert=True)
        return
    channel = await force_join_repo.get(session, int(raw))
    if channel is None:
        await answer_callback(call, "⚠️ Channel not found.", show_alert=True)
        return
    await safe_edit(
        call,
        f"❌ <b>Delete {esc(channel.title)}?</b>\n\n"
        "This removes the channel from the Force Join gate.",
        force_join_delete_confirm_keyboard(channel.id),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FJ_DELETE_CONFIRM_PREFIX))
async def cb_delete_channel_confirm(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_FJ_DELETE_CONFIRM_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid channel ID.", show_alert=True)
        return
    deleted = await force_join_repo.delete(session, int(raw))
    invalidate_force_join_cache()
    if not deleted:
        await answer_callback(call, "⚠️ Channel not found.", show_alert=True)
        return
    await _edit_hub(call, session, "❌ Channel deleted.")
    await answer_callback(call)
