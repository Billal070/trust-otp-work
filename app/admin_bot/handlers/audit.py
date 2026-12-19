"""🧪 Audit: end-to-end OTP test tool (inbox + group + real BDT credit)."""

from __future__ import annotations

import logging
import secrets
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    BTN_AUDIT,
    CB_AUDIT_BACK,
    CB_AUDIT_CANCEL,
    CB_AUDIT_EDIT_COUNTRY,
    CB_AUDIT_EDIT_NUMBER,
    CB_AUDIT_EDIT_OTP,
    CB_AUDIT_EDIT_TARGET,
    CB_AUDIT_SEND_BOTH,
    CB_AUDIT_SEND_GROUP,
    CB_AUDIT_SEND_INBOX,
    CB_AUDIT_TOGGLE_CREDIT,
)
from app.admin_bot.keyboards.inline import audit_keyboard, fsm_cancel_keyboard
from app.admin_bot.states import AdminAuditStates
from app.admin_bot.views import ADMIN_HOME_TEXT, build_audit_panel_text
from app.db.models import User
from app.db.repositories import number_repo, user_repo
from app.services.otp_formatting import (
    build_group_forward_card,
    build_user_inbox_card,
    digits_only,
    extract_otp,
    get_user_bot_username,
    set_user_bot_username,
)
from app.emojis import plain_button_text
from app.services.settings_service import BotSettings
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, format_bdt, format_reward, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_audit")

DRAFT_KEY = "audit_draft"
SAMPLE_MSISDN = "8801496610532"
PANEL_HINT = (
    "\n\n<i>Editing opens a prompt; tap ❌ Cancel there to return to this "
    "panel with your draft intact.</i>"
)


async def _default_draft(
    session: AsyncSession, settings: BotSettings, admin_id: int
) -> dict:
    target = admin_id
    locked = await number_repo.get_locked_numbers(session, target)
    if locked:
        msisdn = locked[0].msisdn
    else:
        msisdn = SAMPLE_MSISDN
    service = settings.enabled_services[0] if settings.enabled_services else "Facebook"
    stocks = await number_repo.get_range_stock(session)
    range_label = (
        settings.range_label(stocks[0].range_name)
        if stocks
        else "Unknown Range"
    )
    otp_code = str(secrets.randbelow(900000) + 100000)
    return {
        "target_user_id": target,
        "msisdn": msisdn,
        "otp_code": otp_code,
        "sms_content": f"{otp_code} is your {service} code",
        "service": service,
        "range_label": range_label,
        "credit_bdt": True,
        "custom_sms": False,
    }


async def _draft(state: FSMContext) -> dict | None:
    data = await state.get_data()
    draft = data.get(DRAFT_KEY)
    return dict(draft) if isinstance(draft, dict) else None


async def _store(state: FSMContext, draft: dict) -> None:
    await state.update_data(**{DRAFT_KEY: dict(draft)})


def _panel_text(draft: dict, settings: BotSettings, notice: str | None = None) -> str:
    text = build_audit_panel_text(draft, reward_bdt=settings.otp_reward_bdt)
    if notice:
        text = f"{esc(notice)}\n\n{text}"
    return text + PANEL_HINT


async def _send_panel(
    message: Message,
    state: FSMContext,
    draft: dict,
    settings: BotSettings,
    notice: str | None = None,
) -> None:
    await _store(state, draft)
    await message.answer(
        _panel_text(draft, settings, notice),
        reply_markup=audit_keyboard(bool(draft.get("credit_bdt", True))),
        parse_mode="HTML",
    )


async def _edit_panel(
    call: CallbackQuery,
    state: FSMContext,
    draft: dict,
    settings: BotSettings,
    notice: str | None = None,
) -> None:
    await _store(state, draft)
    await safe_edit(
        call,
        _panel_text(draft, settings, notice),
        audit_keyboard(bool(draft.get("credit_bdt", True))),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────
@router.message(F.text == plain_button_text(BTN_AUDIT))
async def menu_audit(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    admin_id = message.from_user.id if message.from_user else 0
    draft = await _default_draft(session, settings, admin_id)
    await _send_panel(message, state, draft, settings)


# ─────────────────────────────────────────────────────────────────────────────
# Editing fields
# ─────────────────────────────────────────────────────────────────────────────
async def _require_draft(call: CallbackQuery, state: FSMContext) -> dict | None:
    draft = await _draft(state)
    if draft is None:
        await answer_callback(
            call,
            "⚠️ Audit session expired. Send 🧪 Audit from the menu again.",
            show_alert=True,
        )
    return draft


@router.callback_query(F.data == CB_AUDIT_EDIT_NUMBER)
async def cb_edit_number(call: CallbackQuery, state: FSMContext) -> None:
    if await _require_draft(call, state) is None:
        return
    await state.set_state(AdminAuditStates.editing_number)
    await safe_edit(
        call,
        "📱 <b>Edit Number</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Send the number (digits only, with or without +).",
        fsm_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminAuditStates.editing_number, ~F.text.startswith("/"))
async def number_input(
    message: Message, state: FSMContext, settings: BotSettings
) -> None:
    draft = await _draft(state)
    if draft is None:
        await state.set_state(None)
        await message.answer("⚠️ Audit session expired. Open 🧪 Audit again.")
        return
    digits = digits_only(message.text)
    if not 6 <= len(digits) <= 15:
        await message.answer(
            "❌ Send a valid number (6–15 digits).",
            reply_markup=fsm_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    draft["msisdn"] = digits
    await state.set_state(None)
    await _send_panel(message, state, draft, settings, "✅ Number updated.")


@router.callback_query(F.data == CB_AUDIT_EDIT_OTP)
async def cb_edit_otp(call: CallbackQuery, state: FSMContext) -> None:
    if await _require_draft(call, state) is None:
        return
    await state.set_state(AdminAuditStates.editing_otp)
    await safe_edit(
        call,
        "🔢 <b>Edit OTP / SMS</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Send the OTP code, or <code>code | custom SMS text</code>.",
        fsm_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminAuditStates.editing_otp, ~F.text.startswith("/"))
async def otp_input(
    message: Message, state: FSMContext, settings: BotSettings
) -> None:
    draft = await _draft(state)
    if draft is None:
        await state.set_state(None)
        await message.answer("⚠️ Audit session expired. Open 🧪 Audit again.")
        return
    raw = (message.text or "").strip()
    old_code = str(draft.get("otp_code") or "")
    old_sms = str(draft.get("sms_content") or "")

    if "|" in raw:
        # Explicit ``code | SMS`` form.
        code_part, _, sms_part = raw.partition("|")
        code = digits_only(code_part)
        custom_sms = sms_part.strip()
        if not 4 <= len(code) <= 8:
            extracted = extract_otp(custom_sms)
            code = extracted or old_code
        if not 4 <= len(code) <= 8:
            await message.answer(
                "❌ Send a 4–8 digit OTP code (optionally <code>code | SMS</code>).",
                reply_markup=fsm_cancel_keyboard(),
                parse_mode="HTML",
            )
            return
        draft["otp_code"] = code
        if custom_sms:
            draft["sms_content"] = custom_sms
            draft["custom_sms"] = True
        else:
            draft["sms_content"] = (
                f"{code} is your {draft.get('service')} code"
            )
            draft["custom_sms"] = False
    elif digits_only(raw) and not any(char.isalpha() for char in raw):
        # Case A: digits only -> new OTP, keeping a custom SMS in sync.
        code = digits_only(raw)
        if not 4 <= len(code) <= 8:
            await message.answer(
                "❌ Send a 4–8 digit OTP code.",
                reply_markup=fsm_cancel_keyboard(),
                parse_mode="HTML",
            )
            return
        draft["otp_code"] = code
        if draft.get("custom_sms") and old_code and old_code in old_sms:
            draft["sms_content"] = old_sms.replace(old_code, code)
        else:
            draft["sms_content"] = (
                f"{code} is your {draft.get('service')} code"
            )
            draft["custom_sms"] = False
    else:
        # Case B: full SMS text -> preserve it exactly and extract the OTP.
        draft["sms_content"] = raw
        draft["custom_sms"] = True
        extracted = extract_otp(raw)
        if extracted:
            draft["otp_code"] = extracted

    await state.set_state(None)
    await _send_panel(message, state, draft, settings, "✅ OTP / SMS updated.")


@router.callback_query(F.data == CB_AUDIT_EDIT_TARGET)
async def cb_edit_target(call: CallbackQuery, state: FSMContext) -> None:
    if await _require_draft(call, state) is None:
        return
    await state.set_state(AdminAuditStates.editing_target)
    await safe_edit(
        call,
        "👤 <b>Edit Target User</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Send the target Telegram user ID.",
        fsm_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminAuditStates.editing_target, ~F.text.startswith("/"))
async def target_input(
    message: Message, state: FSMContext, session: AsyncSession, settings: BotSettings
) -> None:
    draft = await _draft(state)
    if draft is None:
        await state.set_state(None)
        await message.answer("⚠️ Audit session expired. Open 🧪 Audit again.")
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "❌ Send a numeric Telegram user ID.",
            reply_markup=fsm_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    target_id = int(raw)
    target = await session.get(User, target_id)
    if target is None:
        await message.answer(
            "❌ No user with that Telegram ID. They must start the user bot first.",
            reply_markup=fsm_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    draft["target_user_id"] = target_id
    locked = await number_repo.get_locked_numbers(session, target_id)
    if locked:
        draft["msisdn"] = locked[0].msisdn
    await state.set_state(None)
    await _send_panel(message, state, draft, settings, "✅ Target user updated.")


@router.callback_query(F.data == CB_AUDIT_EDIT_COUNTRY)
async def cb_edit_country(call: CallbackQuery, state: FSMContext) -> None:
    if await _require_draft(call, state) is None:
        return
    await state.set_state(AdminAuditStates.editing_country)
    await safe_edit(
        call,
        "🌍 <b>Edit Country &amp; Service</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Send <code>country label | service</code>, e.g. "
        "<code>🇮🇹 Italy v1 (IT) | Facebook</code>.",
        fsm_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminAuditStates.editing_country, ~F.text.startswith("/"))
async def country_input(
    message: Message, state: FSMContext, settings: BotSettings
) -> None:
    draft = await _draft(state)
    if draft is None:
        await state.set_state(None)
        await message.answer("⚠️ Audit session expired. Open 🧪 Audit again.")
        return
    label, _, service = (message.text or "").strip().partition("|")
    label = label.strip()
    service = service.strip() or str(draft.get("service") or "")
    if not label:
        await message.answer(
            "❌ Send <code>country label | service</code>.",
            reply_markup=fsm_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    draft["range_label"] = truncate(label, 48)
    draft["service"] = truncate(service, 64)
    await state.set_state(None)
    await _send_panel(message, state, draft, settings, "✅ Country / service updated.")


# ─────────────────────────────────────────────────────────────────────────────
# Toggle / cancel / back
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_AUDIT_TOGGLE_CREDIT)
async def cb_toggle_credit(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    draft = await _require_draft(call, state)
    if draft is None:
        return
    draft["credit_bdt"] = not bool(draft.get("credit_bdt", True))
    await _edit_panel(call, state, draft, settings)
    await answer_callback(
        call,
        f"💰 Credit BDT: {'ON' if draft['credit_bdt'] else 'OFF'}",
    )


@router.callback_query(F.data == CB_AUDIT_CANCEL)
async def cb_audit_cancel(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    draft = await _draft(state)
    await state.set_state(None)
    if draft is None:
        await safe_edit(call, ADMIN_HOME_TEXT, fsm_cancel_keyboard())
        await answer_callback(call)
        return
    await _edit_panel(call, state, draft, settings, "❌ Edit cancelled.")
    await answer_callback(call)


@router.callback_query(F.data == CB_AUDIT_BACK)
async def cb_audit_back(
    call: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    from app.admin_bot.keyboards.inline import home_keyboard

    await safe_edit(call, ADMIN_HOME_TEXT, home_keyboard())
    await answer_callback(call)


# ─────────────────────────────────────────────────────────────────────────────
# Sending the audit cards
# ─────────────────────────────────────────────────────────────────────────────
async def _ensure_username(user_bot: Bot | None) -> None:
    if get_user_bot_username() or user_bot is None:
        return
    get_me = getattr(user_bot, "get_me", None)
    if get_me is None:
        return
    try:
        me = await get_me()
        set_user_bot_username(getattr(me, "username", None))
    except Exception:  # noqa: BLE001 - username is best effort
        logger.debug("Could not resolve user bot username", exc_info=True)


async def _send_inbox(
    user_bot: Bot | None, draft: dict, settings: BotSettings
) -> tuple[bool, str]:
    if user_bot is None:
        return False, "user bot not available"
    reward = (
        settings.otp_reward_bdt
        if bool(draft.get("credit_bdt", True))
        else Decimal("0.0000")
    )
    card = build_user_inbox_card(
        msisdn=str(draft.get("msisdn") or ""),
        cli=str(draft.get("service") or "Unknown"),
        range_label=str(draft.get("range_label") or ""),
        otp_code=str(draft.get("otp_code") or ""),
        content=str(draft.get("sms_content") or ""),
        reward_bdt=reward,
    )
    try:
        await user_bot.send_message(
            chat_id=int(draft.get("target_user_id") or 0),
            text=card.text,
            reply_markup=card.reply_markup,
            parse_mode="HTML",
        )
        return True, "OK"
    except TelegramForbiddenError:
        return False, "user blocked the bot"
    except TelegramAPIError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - report exact error to admin
        return False, str(exc)


async def _send_group(
    user_bot: Bot | None, draft: dict, settings: BotSettings
) -> tuple[bool, str]:
    if user_bot is None:
        return False, "user bot not available"
    if settings.otp_group_id is None:
        return False, "OTP_GROUP_ID is not configured"
    await _ensure_username(user_bot)
    card = build_group_forward_card(
        msisdn=str(draft.get("msisdn") or ""),
        cli=str(draft.get("service") or "Unknown"),
        range_label=str(draft.get("range_label") or ""),
        otp_code=str(draft.get("otp_code") or ""),
        content=str(draft.get("sms_content") or ""),
    )
    try:
        await user_bot.send_message(
            chat_id=settings.otp_group_id,
            text=card.text,
            reply_markup=card.reply_markup,
            parse_mode="HTML",
        )
        return True, "OK"
    except TelegramAPIError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - report exact error to admin
        return False, str(exc)


@router.callback_query(
    F.data.in_({CB_AUDIT_SEND_BOTH, CB_AUDIT_SEND_INBOX, CB_AUDIT_SEND_GROUP})
)
async def cb_audit_send(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
    user_bot: Bot | None = None,
) -> None:
    draft = await _require_draft(call, state)
    if draft is None:
        return
    mode = call.data or ""
    send_inbox = mode in {CB_AUDIT_SEND_BOTH, CB_AUDIT_SEND_INBOX}
    send_group = mode in {CB_AUDIT_SEND_BOTH, CB_AUDIT_SEND_GROUP}

    lines = ["🧪 <b>Audit Result</b>", "━━━━━━━━━━━━━━━━━━━━", ""]
    if send_inbox:
        ok, detail = await _send_inbox(user_bot, draft, settings)
        lines.append(f"📩 <b>Inbox:</b> {'✅ OK' if ok else f'❌ {esc(detail)}'}")
        if ok and bool(draft.get("credit_bdt", True)):
            credited = await user_repo.credit_otp_reward(
                session,
                int(draft.get("target_user_id") or 0),
                reward_bdt=settings.otp_reward_bdt,
            )
            if credited is None:
                lines.append("💰 <b>Credit:</b> ❌ user not found")
            else:
                lines.append(
                    f"💰 <b>Credit:</b> ✅ {format_reward(settings.otp_reward_bdt)} "
                    f"BDT → new balance "
                    f"<code>{format_bdt(credited.balance_bdt)} BDT</code>"
                )
        elif ok:
            lines.append("💰 <b>Credit:</b> skipped (OFF)")

    if send_group:
        ok, detail = await _send_group(user_bot, draft, settings)
        lines.append(f"📢 <b>Group:</b> {'✅ OK' if ok else f'❌ {esc(detail)}'}")

    if call.message is not None:
        await call.message.answer("\n".join(lines), parse_mode="HTML")
    await answer_callback(call, "🧪 Audit finished")
