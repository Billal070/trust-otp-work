"""Admin Manage Panels UI (fixed-provider control flow)."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import timezone

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_PANEL_CONTROL_PREFIX,
    CB_PANEL_FILTER_PREFIX,
    CB_PANEL_KEY_PREFIX,
    CB_PANEL_REMOVE_CONFIRM_PREFIX,
    CB_PANEL_REMOVE_PREFIX,
    CB_PANEL_SYNC_ALL,
    CB_PANEL_SYNC_PREFIX,
    CB_PANEL_TEST_PREFIX,
    CB_PANEL_TOGGLE_PREFIX,
    CB_PANELS,
    CB_PANELS_AUTO,
    CB_PANELS_BD,
    CB_SOURCE_TOGGLE,
)
from app.admin_bot.keyboards.inline import (
    auto_captcha_panels_keyboard,
    bangladesh_panels_keyboard,
    manage_panels_keyboard,
    panel_key_cancel_keyboard,
    panel_remove_confirm_keyboard,
    provider_control_keyboard,
)
from app.admin_bot.states import AdminPanelStates
from app.bd_time import format_bd_datetime
from app.config import get_settings
from app.db.models import utcnow
from app.db.repositories import panel_repo, settings_repo
from app.db.transaction import atomic
from app.emojis import premium_emoji_html
from app.premium_emoji_data import PANEL_UI_EMOJI_IDS
from app.providers.hadisms import parse_hadisms_credentials
from app.providers.registry import (
    get_provider_for_panel,
    list_registered_providers,
)
from app.security.crypto import decrypt_secret, encrypt_secret
from app.services import settings_service
from app.services.panel_sync import sync_panel_numbers
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_panels")
_SYNC_LOCK = asyncio.Lock()


async def _entries(
    session: AsyncSession, category: str | None = None
) -> list[tuple[str, str, str, object | None]]:
    registered = list_registered_providers(category)
    panels = await panel_repo.get_by_provider_types(
        session, [entry[0] for entry in registered]
    )
    by_type: dict[str, object] = {}
    for panel in panels:
        by_type.setdefault(panel.provider_type, panel)
    return [
        (provider_type, display_name, default_url, by_type.get(provider_type))
        for provider_type, display_name, default_url in registered
    ]


def _masked_key(panel, provider_type: str = "") -> str:
    if panel is None or not (panel.api_key_encrypted or "").strip():
        return "Not Set"
    try:
        plain = decrypt_secret(panel.api_key_encrypted)
    except ValueError:
        return "****"
    if provider_type == "hadisms":
        try:
            username, _ = parse_hadisms_credentials(plain)
        except ValueError:
            return "****"
        masked_user = (
            f"{username[:3]}***" if len(username) > 3 else f"{username[:1]}***"
        )
        return f"User: {masked_user} | Pass: ****"
    return f"****{plain[-4:]}" if len(plain) >= 4 else "****"


def _allocation_filter(panel) -> str:
    if panel is None or not panel.extra_config:
        return "available"
    try:
        config = json.loads(panel.extra_config)
    except (TypeError, json.JSONDecodeError):
        return "available"
    value = config.get("allocation_filter", "available") if isinstance(config, dict) else "available"
    return "all" if value == "all" else "available"


def _effective_url(provider_type: str, default_url: str, panel) -> str:
    if panel is not None and (panel.base_url or "").strip():
        return panel.base_url
    if provider_type == "lamix":
        return get_settings().lamix_api_base_url
    return default_url


def _manage_text(entries) -> str:
    total = len(entries)
    configured = sum(
        1 for _, _, _, panel in entries if panel and (panel.api_key_encrypted or "").strip()
    )
    active = sum(
        1
        for _, _, _, panel in entries
        if panel and (panel.api_key_encrypted or "").strip() and panel.is_active
    )
    chart = premium_emoji_html(PANEL_UI_EMOJI_IDS["chart"], "📊")
    return (
        f"{chart} <b>Manage Panels</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Providers:</b> {total}\n"
        f"🔑 <b>Keys set:</b> {configured} · 🟢 <b>Active:</b> {active}"
    )


def _category_text(entries, title: str, subtitle: str) -> str:
    world = premium_emoji_html(PANEL_UI_EMOJI_IDS["world"], "🌐")
    return (
        f"{world} <b>{esc(title)}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"{esc(subtitle)}\n\n"
        f"📦 <b>{len(entries)}</b> registered provider(s)"
    )


def _bd_text(entries) -> str:
    return _category_text(
        entries,
        "Bangladesh Panels",
        "Manage your local API providers below:",
    )


def _auto_text(entries) -> str:
    return _category_text(
        entries,
        "Auto Captcha Panels",
        "Manage your auto-captcha login panels below:",
    )


def _control_text(
    provider_type: str,
    display_name: str,
    default_url: str,
    panel,
    notice: str | None = None,
    lamix_source: str = "cdrs",
) -> str:
    has_key = panel is not None and bool((panel.api_key_encrypted or "").strip())
    if has_key:
        status = "🟢 <b>Active</b>" if panel.is_active else "🔒 <b>OFF</b>"
    else:
        status = "🔒 <b>Not Set</b>"
    updated = (
        esc(format_bd_datetime(panel.updated_at))
        if panel is not None
        else "Not configured yet"
    )
    cursor = truncate(panel.poll_cursor or "None", 32) if panel else "None"
    lines = [
        f"🔌 <b>{esc(display_name)} Control Panel</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📌 <b>Status:</b> {status}",
        f"🔑 <b>{'Credentials' if provider_type == 'hadisms' else 'API Key'}:</b> "
        f"<code>{_masked_key(panel, provider_type)}</code>",
        f"🌐 <b>Base URL:</b> "
        f"<code>{esc(_effective_url(provider_type, default_url, panel))}</code>",
        f"🎚️ <b>Poll Cursor:</b> <code>{esc(cursor)}</code>",
        f"🕒 <b>Updated:</b> {updated}",
    ]
    if panel is None:
        lines.append("❤️‍🩹 <b>Health:</b> OK · <i>Not configured yet</i>")
    elif int(getattr(panel, "consecutive_failures", 0) or 0) > 0:
        lines.append(
            "❤️‍🩹 <b>Health:</b> Warning "
            f"({panel.consecutive_failures} fails) — "
            f"{esc(panel.last_error or 'unknown error')}"
        )
    else:
        last_ok = getattr(panel, "last_success_at", None)
        suffix = (
            " · "
            + last_ok.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if last_ok is not None
            else ""
        )
        lines.append(f"❤️‍🩹 <b>Health:</b> OK{suffix}")
    if provider_type == "unixsms":
        current_filter = _allocation_filter(panel)
        lines.insert(
            -1,
            f"🔄 <b>Sync Filter:</b> "
            f"{'Available' if current_filter == 'available' else 'All'}",
        )
    if provider_type == "lamix":
        lines.insert(-1, f"🔀 <b>Source:</b> <code>{esc(lamix_source)}</code>")
    if notice:
        lines.extend(["", notice])
    return "\n".join(lines)


async def _show_manage(call: CallbackQuery, session: AsyncSession, notice=None):
    entries = await _entries(session)
    text = _manage_text(entries)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, manage_panels_keyboard())


async def _show_bd(call: CallbackQuery, session: AsyncSession, notice=None):
    entries = await _entries(session, "bangladesh")
    text = _bd_text(entries)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, bangladesh_panels_keyboard(entries))


async def _show_auto(call: CallbackQuery, session: AsyncSession, notice=None):
    entries = await _entries(session, "auto_captcha")
    text = _auto_text(entries)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, auto_captcha_panels_keyboard(entries))


async def _show_control(
    call: CallbackQuery,
    session: AsyncSession,
    provider_type: str,
    notice: str | None = None,
):
    entries = await _entries(session)
    match = next(
        (entry for entry in entries if entry[0] == provider_type), None
    )
    if match is None:
        await answer_callback(call, "⚠️ Unknown provider.", show_alert=True)
        return
    _, display_name, default_url, panel = match
    raw = await settings_repo.get_all(session)
    lamix_source = (raw.get("lamix_number_source") or "cdrs").strip()
    await safe_edit(
        call,
        _control_text(
            provider_type,
            display_name,
            default_url,
            panel,
            notice,
            lamix_source,
        ),
        provider_control_keyboard(
            panel,
            provider_type,
            _allocation_filter(panel),
            lamix_source,
        ),
    )


@router.callback_query(F.data == CB_PANELS)
async def cb_panels(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    await _show_manage(call, session)
    await answer_callback(call)


@router.callback_query(F.data == CB_PANELS_BD)
async def cb_bangladesh_panels(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    await _show_bd(call, session)
    await answer_callback(call)


@router.callback_query(F.data == CB_PANELS_AUTO)
async def cb_auto_captcha_panels(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    await _show_auto(call, session)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_CONTROL_PREFIX))
async def cb_provider_control(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    provider_type = (call.data or "")[len(CB_PANEL_CONTROL_PREFIX) :]
    await state.clear()
    await _show_control(call, session, provider_type)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_KEY_PREFIX))
async def cb_set_key(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    provider_type = (call.data or "")[len(CB_PANEL_KEY_PREFIX) :]
    entries = await _entries(session)
    match = next((entry for entry in entries if entry[0] == provider_type), None)
    if match is None:
        await answer_callback(call, "⚠️ Unknown provider.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminPanelStates.setting_key)
    await state.update_data(panel_provider_type=provider_type)
    instruction = (
        "Send credentials as <code>username:password</code> "
        "(or username on line 1, password on line 2)."
        if provider_type == "hadisms"
        else "Send the API key."
    )
    await safe_edit(
        call,
        f"🔑 {instruction}\n"
        f"Provider: <b>{esc(match[1])}</b>\n"
        "Your message will be deleted immediately and stored encrypted.",
        panel_key_cancel_keyboard(provider_type),
    )
    await answer_callback(call)


@router.message(AdminPanelStates.setting_key, ~F.text.startswith("/"))
async def key_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    api_key = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:  # noqa: BLE001
        pass
    data = await state.get_data()
    provider_type = str(data.get("panel_provider_type") or "")
    entries = await _entries(session)
    match = next((entry for entry in entries if entry[0] == provider_type), None)
    if match is None:
        await state.clear()
        await message.answer("⚠️ Session expired. Open Panels again.")
        return
    if not api_key:
        await message.answer(
            "❌ API key cannot be empty.",
            reply_markup=panel_key_cancel_keyboard(provider_type),
        )
        return
    if provider_type == "hadisms":
        try:
            parse_hadisms_credentials(api_key)
        except ValueError as exc:
            await message.answer(
                f"❌ {esc(str(exc))}",
                reply_markup=panel_key_cancel_keyboard(provider_type),
            )
            return

    _, display_name, default_url, panel = match
    encrypted = encrypt_secret(api_key)
    if panel is None:
        panel = await panel_repo.create(
            session,
            name=display_name,
            provider_type=provider_type,
            base_url=_effective_url(provider_type, default_url, None),
            api_key_encrypted=encrypted,
        )
    else:
        panel = await panel_repo.set_api_key(session, panel, encrypted)
    await state.clear()

    provider = None
    try:
        provider = get_provider_for_panel(panel)
        result = await provider.test_connection()
        notice = (
            f"✅ Connected ({result.latency_ms}ms)"
            if result.ok
            else f"⚠️ Key saved — test failed: {esc(truncate(result.message, 120))}"
        )
    except Exception as exc:  # noqa: BLE001
        notice = f"⚠️ Key saved — test failed: {esc(truncate(str(exc), 120))}"
    finally:
        if provider is not None:
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)

    raw = await settings_repo.get_all(session)
    lamix_source = (raw.get("lamix_number_source") or "cdrs").strip()
    await message.answer(
        _control_text(
            provider_type,
            display_name,
            default_url,
            panel,
            notice,
            lamix_source,
        ),
        reply_markup=provider_control_keyboard(
            panel,
            provider_type,
            _allocation_filter(panel),
            lamix_source,
        ),
    )


@router.callback_query(F.data.startswith(CB_PANEL_REMOVE_PREFIX))
async def cb_remove_key(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    provider_type = (call.data or "")[len(CB_PANEL_REMOVE_PREFIX) :]
    await state.clear()
    await safe_edit(
        call,
        f"🗑️ Remove the API key for <b>{esc(provider_type)}</b>?\n\n"
        "The panel row, cursor and number/OTP references are kept.",
        panel_remove_confirm_keyboard(provider_type),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_REMOVE_CONFIRM_PREFIX))
async def cb_remove_key_confirm(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    provider_type = (call.data or "")[len(CB_PANEL_REMOVE_CONFIRM_PREFIX) :]
    await state.clear()
    panel = await panel_repo.get_by_provider_type(session, provider_type)
    if panel is None:
        await answer_callback(call, "⚠️ Panel not configured.", show_alert=True)
        return
    await panel_repo.clear_api_key(session, panel)
    await _show_control(call, session, provider_type, "🔒 API key removed.")
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_FILTER_PREFIX))
async def cb_toggle_filter(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    provider_type = (call.data or "")[len(CB_PANEL_FILTER_PREFIX) :]
    await state.clear()
    panel = await panel_repo.get_by_provider_type(session, provider_type)
    if panel is None:
        await answer_callback(call, "⚠️ Panel not configured.", show_alert=True)
        return
    try:
        config = json.loads(panel.extra_config) if panel.extra_config else {}
    except (TypeError, json.JSONDecodeError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    current = "all" if config.get("allocation_filter") == "all" else "available"
    fresh = dict(config)
    fresh["allocation_filter"] = "all" if current == "available" else "available"
    async with atomic(session):
        # Assign a fresh dict/JSON string so SQLAlchemy always tracks it.
        panel.extra_config = json.dumps(fresh)
        panel.updated_at = utcnow()
    await _show_control(
        call,
        session,
        provider_type,
        f"✅ Sync filter set to {fresh['allocation_filter'].title()}.",
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_SOURCE_TOGGLE)
async def cb_lamix_source(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    raw = await settings_repo.get_all(session)
    current = (raw.get("lamix_number_source") or "cdrs").strip()
    new_source = "generated" if current == "cdrs" else "cdrs"
    await settings_service.update_setting(
        session, "lamix_number_source", new_source
    )
    await _show_control(
        call,
        session,
        "lamix",
        f"🔀 Lamix source set to <b>{esc(new_source)}</b>.",
    )
    await answer_callback(call, f"Source: {new_source}")


@router.callback_query(F.data.startswith(CB_PANEL_TOGGLE_PREFIX))
async def cb_toggle_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_TOGGLE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.get(session, int(raw))
    if panel is None:
        await answer_callback(call, "⚠️ Panel not found.", show_alert=True)
        return
    if not (panel.api_key_encrypted or "").strip() and not panel.is_active:
        await answer_callback(
            call, "Please set an API key first.", show_alert=True
        )
        return
    panel = await panel_repo.toggle_active(session, panel.id)
    await _show_control(call, session, panel.provider_type)
    await answer_callback(
        call, "✅ Panel activated." if panel.is_active else "🔒 Panel disabled."
    )


@router.callback_query(F.data.startswith(CB_PANEL_TEST_PREFIX))
async def cb_test_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_TEST_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.get(session, int(raw))
    if panel is None or not (panel.api_key_encrypted or "").strip():
        await answer_callback(
            call, "Please set an API key first.", show_alert=True
        )
        return
    provider = None
    try:
        provider = get_provider_for_panel(panel)
        result = await provider.test_connection()
        toast = (
            f"Connected ({result.latency_ms}ms)"
            if result.ok
            else f"Failed: {truncate(result.message, 100)}"
        )
    except Exception as exc:  # noqa: BLE001
        toast = f"Failed: {truncate(str(exc), 100)}"
    finally:
        if provider is not None:
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)
    await answer_callback(call, toast, show_alert=True)


@router.callback_query(F.data.startswith(CB_PANEL_SYNC_PREFIX))
async def cb_sync_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_SYNC_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.get(session, int(raw))
    if panel is None or not (panel.api_key_encrypted or "").strip():
        await answer_callback(
            call, "Please set an API key first.", show_alert=True
        )
        return
    if _SYNC_LOCK.locked():
        await answer_callback(call, "⏳ Sync already running.")
        return
    await answer_callback(call, "⏳ Syncing numbers… please wait.")
    async with _SYNC_LOCK:
        result = await sync_panel_numbers(panel, session)
    if result.error:
        notice = f"❌ Sync failed: {esc(truncate(result.error, 100))}"
    else:
        notice = (
            f"✅ Synced: {result.fetched} fetched "
            f"({result.added} new)."
        )
        if (
            result.fetched == 0
            and panel.provider_type == "unixsms"
            and _allocation_filter(panel) == "available"
        ):
            notice += (
                "\n💡 Tip: Try switching Filter to All if numbers are "
                "assigned in UnixSMS."
            )
    await _show_control(call, session, panel.provider_type, notice)


@router.callback_query(F.data == CB_PANEL_SYNC_ALL)
async def cb_sync_all(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    if _SYNC_LOCK.locked():
        await answer_callback(call, "⏳ Sync already running.")
        return
    await answer_callback(call, "🔄 Syncing all panels… please wait.")
    async with _SYNC_LOCK:
        panels = [
            panel
            for panel in await panel_repo.list_active(session)
            if (panel.api_key_encrypted or "").strip()
        ]
        if not panels:
            await _show_manage(
                call,
                session,
                "ℹ️ No active panels have API keys set.",
            )
            return
        results = []
        for panel in panels:
            result = await sync_panel_numbers(panel, session)
            results.append(
                f"{panel.name}: "
                + (
                    f"❌ {truncate(result.error, 30)}"
                    if result.error
                    else f"{result.fetched} fetched ({result.added} new)"
                )
            )
    await _show_manage(
        call, session, "🔄 <b>Sync All</b>\n" + "\n".join(results)
    )
