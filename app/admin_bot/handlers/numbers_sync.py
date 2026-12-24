"""📱 Numbers & Sync: forced sync, source toggle, uploads and ranges."""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_NUMBERS,
    CB_RANGES,
    CB_RANGES_FILTER_PREFIX,
    CB_RANGES_PAGE_PREFIX,
    CB_RANGE_CONFIRM_PREFIX,
    CB_RANGE_DELETE_PREFIX,
    CB_RANGE_DETAIL_PREFIX,
    CB_RANGE_LABEL_PREFIX,
    CB_RANGE_RATE_PREFIX,
    CB_RANGE_RATE_RESET_PREFIX,
    CB_RANGE_SERVICE_PREFIX,
    CB_RANGE_SERVICE_SET_PREFIX,
    CB_SYNC_NOW,
    CB_UPLOAD,
    CB_UPLOAD_SERVICE_PREFIX,
    MAX_BUTTON_TEXT,
)
from app.admin_bot.keyboards.inline import (
    numbers_keyboard,
    numbers_result_keyboard,
    range_delete_confirm_keyboard,
    range_detail_keyboard,
    range_service_keyboard,
    ranges_filter_keyboard,
    ranges_keyboard,
    upload_cancel_keyboard,
    upload_services_keyboard,
)
from app.admin_bot.states import NumberUploadStates
from app.admin_bot.views import (
    build_numbers_text,
    build_range_delete_confirm_text,
    build_range_detail_text,
    build_ranges_text,
    build_upload_numbers_prompt,
    build_upload_range_prompt,
    build_upload_result_text,
    build_upload_services_text,
)
from app.db.repositories import number_repo, panel_repo, settings_repo
from app.services import settings_service
from app.services.panel_sync import (
    LAST_SYNC_KEY,
    record_sync_summary,
    sync_all_active_panels,
)
from app.services.range_assignment import (
    assign_range_service,
    delete_range_completely,
)
from app.services.settings_service import BotSettings
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, now_utc, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_numbers")

MAX_UPLOAD_FILE_BYTES = 5 * 1024 * 1024
_NUMBER_SPLIT_RE = re.compile(r"[,\n\r]+")


def parse_numbers_text(text: str) -> list[str]:
    """Parse pasted/uploaded numbers: one per line or comma-separated."""
    if not text:
        return []
    numbers: list[str] = []
    for token in _NUMBER_SPLIT_RE.split(text):
        cleaned = token.strip()
        if cleaned:
            numbers.append(cleaned)
    return numbers


def _sync_status(number_sync: Any) -> Any:
    return getattr(number_sync, "status", None) if number_sync is not None else None


async def _panel_stock(
    session: AsyncSession | None,
) -> tuple[list[tuple[str, int, bool]], int]:
    if session is None:
        return [], 0
    panels = await panel_repo.list_panels(session)
    stocks = await number_repo.get_range_stock(
        session, include_inactive_panels=True
    )
    counts: dict[int | None, int] = {}
    for stock in stocks:
        counts[stock.panel_id] = counts.get(stock.panel_id, 0) + stock.total_count
    rows = [
        (panel.name, counts.get(panel.id, 0), panel.is_active)
        for panel in panels
    ]
    return rows, counts.get(None, 0)


async def _sync_summary(session: AsyncSession | None) -> dict:
    if session is None:
        return {}
    raw = await settings_repo.get_all(session)
    try:
        parsed = json.loads(raw.get(LAST_SYNC_KEY) or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


async def _numbers_text(
    session: AsyncSession | None,
    settings: BotSettings,
    number_sync: Any,
) -> str:
    rows, manual = await _panel_stock(session)
    return build_numbers_text(
        settings,
        _sync_status(number_sync),
        rows,
        manual,
        await _sync_summary(session),
        len(settings.uploaded_files),
    )


async def show_numbers_message(
    message: Message,
    *,
    settings: BotSettings,
    number_sync: Any = None,
    session: AsyncSession | None = None,
) -> None:
    await message.answer(
        await _numbers_text(session, settings, number_sync),
        reply_markup=numbers_keyboard(settings),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_NUMBERS)
async def cb_numbers(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
    number_sync: Any = None,
    session: AsyncSession | None = None,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        await _numbers_text(session, settings, number_sync),
        numbers_keyboard(settings),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_SYNC_NOW)
async def cb_sync_now(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
    number_sync: Any = None,
    session: AsyncSession | None = None,
) -> None:
    await state.clear()
    if session is None:
        if number_sync is None:
            await answer_callback(
                call, "⚠️ Sync service is not available right now.", show_alert=True
            )
            return
        try:
            await number_sync.sync_once(force=True)
        except Exception as exc:  # noqa: BLE001 - surface exact failure
            logger.exception("Manual Lamix sync failed unexpectedly")
            await safe_edit(
                call,
                f"❌ <b>Sync error</b>\n\n"
                f"<code>{esc(truncate(str(exc), 500))}</code>",
                numbers_keyboard(settings),
            )
            await answer_callback(
                call, f"❌ Sync error: {exc}", show_alert=True
            )
            return
        status = _sync_status(number_sync)
        await safe_edit(
            call,
            build_numbers_text(settings, status),
            numbers_keyboard(settings),
        )
        last_result = getattr(status, "last_result", None)
        last_error = getattr(status, "last_error", None)
        if last_error:
            alert = last_result or last_error
            await answer_callback(
                call, f"❌ Sync failed: {alert}", show_alert=True
            )
        elif last_result:
            await answer_callback(call, f"✅ {last_result}")
        else:
            await answer_callback(call, "✅ Sync finished.")
        return

    started = now_utc()
    entries = await sync_all_active_panels(session)
    if entries is None:
        await answer_callback(call, "⏳ Sync already running.")
        return
    summary = await record_sync_summary(session, entries, started_at=started)
    await safe_edit(
        call,
        await _numbers_text(session, settings, number_sync),
        numbers_keyboard(settings),
    )
    await answer_callback(
        call,
        truncate(f"{summary['status']}: {summary['result']}", 190),
        show_alert=bool(summary["status"] != "OK"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Upload numbers FSM
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_UPLOAD)
async def cb_upload(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        build_upload_services_text(settings),
        upload_services_keyboard(settings.enabled_services),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_UPLOAD_SERVICE_PREFIX))
async def cb_upload_choose_service(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    suffix = (call.data or "")[len(CB_UPLOAD_SERVICE_PREFIX) :]
    service_name: str | None
    if suffix == "all":
        service_name = None
    else:
        if not suffix.isdigit():
            await answer_callback(call, "⚠️ Invalid service button.", show_alert=True)
            return
        index = int(suffix)
        if index < 0 or index >= len(settings.enabled_services):
            await answer_callback(
                call,
                "⚠️ The service list changed. Please open 📤 Upload Numbers again.",
                show_alert=True,
            )
            return
        service_name = settings.enabled_services[index]

    await state.clear()
    await state.set_state(NumberUploadStates.waiting_range)
    await state.update_data(upload_service=service_name)
    await safe_edit(
        call,
        build_upload_range_prompt(service_name),
        upload_cancel_keyboard(CB_UPLOAD),
    )
    await answer_callback(call)


@router.message(NumberUploadStates.waiting_range, ~F.text.startswith("/"))
async def upload_range_input(
    message: Message,
    state: FSMContext,
) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer(
            "✍️ Please send a range name as text.",
            reply_markup=upload_cancel_keyboard(CB_UPLOAD),
            parse_mode="HTML",
        )
        return
    if len(text) > 128:
        await message.answer(
            "❌ Range name is too long (maximum 128 characters). Please send a shorter name.",
            reply_markup=upload_cancel_keyboard(CB_UPLOAD),
            parse_mode="HTML",
        )
        return

    data = await state.get_data()
    service_name = data.get("upload_service")
    await state.update_data(upload_range_name=text)
    await state.set_state(NumberUploadStates.waiting_numbers)
    await message.answer(
        build_upload_numbers_prompt(text, service_name),
        reply_markup=upload_cancel_keyboard(CB_UPLOAD),
        parse_mode="HTML",
    )


async def _read_upload_text(message: Message, bot: Bot) -> tuple[str | None, str | None]:
    """Return ``(text, error_message)`` from a pasted message or .txt upload."""
    document = message.document
    if document is not None:
        filename = (document.file_name or "").strip()
        if not filename.lower().endswith(".txt"):
            return None, "❌ Please upload a <b>.txt</b> file containing numbers."
        if document.file_size and document.file_size > MAX_UPLOAD_FILE_BYTES:
            return None, "❌ The file is too large (maximum 5 MB)."
        try:
            stream = await bot.download(document.file_id)
            if stream is None:
                raise RuntimeError("Telegram returned no file content")
            raw = stream.read()
            if isinstance(raw, bytes):
                content = raw.decode("utf-8-sig", errors="replace")
            else:  # pragma: no cover - defensive for unusual download streams
                content = str(raw)
        except Exception:  # noqa: BLE001 - report download failure to the admin
            logger.exception("Could not download uploaded numbers file")
            return None, "❌ Could not download the file. Please try again."
        return content, None

    if message.text is None:
        return None, (
            "✍️ Please paste numbers as text (one per line or comma-separated) "
            "or upload a <b>.txt</b> file."
        )
    return message.text, None


@router.message(NumberUploadStates.waiting_numbers, ~F.text.startswith("/"))
async def upload_numbers_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    data = await state.get_data()
    range_name = data.get("upload_range_name")
    service_name = data.get("upload_service")
    if not range_name:
        await state.clear()
        await message.answer(
            "⚠️ <b>Upload session expired.</b> Please open 📤 Upload Numbers again.",
            reply_markup=numbers_result_keyboard(),
            parse_mode="HTML",
        )
        return

    content, error = await _read_upload_text(message, bot)
    if error is not None or content is None:
        await message.answer(
            error or "❌ Invalid upload. Please send numbers as text or a .txt file.",
            reply_markup=upload_cancel_keyboard(CB_UPLOAD),
            parse_mode="HTML",
        )
        return

    numbers = parse_numbers_text(content)
    if not numbers:
        await message.answer(
            "❌ <b>No numbers found.</b> Paste numbers one per line or "
            "comma-separated, or upload a .txt file with one number per line.",
            reply_markup=upload_cancel_keyboard(CB_UPLOAD),
            parse_mode="HTML",
        )
        return

    added, skipped = await number_repo.upload_numbers(
        session,
        numbers=numbers,
        range_name=str(range_name),
        service_name=service_name,
    )
    await state.clear()
    await message.answer(
        build_upload_result_text(
            range_name=str(range_name),
            service_name=service_name,
            added=added,
            skipped=skipped,
        ),
        reply_markup=numbers_result_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Ranges & stock
# ─────────────────────────────────────────────────────────────────────────────
async def _load_labels(session: AsyncSession) -> dict[str, str]:
    raw = await settings_repo.get_all(session)
    return settings_service.parse_range_display_labels(
        raw.get("range_display_labels")
    )


async def _load_service_map(session: AsyncSession) -> dict[str, str]:
    raw = await settings_repo.get_all(session)
    return settings_service.parse_range_service_map(
        raw.get("range_service_map")
    )


async def _load_rates(session: AsyncSession) -> dict[str, Decimal]:
    raw = await settings_repo.get_all(session)
    return settings_service.parse_range_otp_rates(raw.get("range_otp_rates"))


_RATE_RE = re.compile(r"^\d+(?:\.\d{1,2})?$")


def parse_range_rate(text: str) -> Decimal | None:
    """Parse a non-negative BDT rate with at most 2 decimal places."""
    cleaned = (text or "").strip().replace(",", "")
    if not cleaned or not _RATE_RE.match(cleaned):
        return None
    try:
        value = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value < 0 or value >= Decimal("100000000"):
        return None
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def _save_range_rate(
    session: AsyncSession, range_name: str, rate: Decimal | None
) -> dict[str, Decimal]:
    rates = await _load_rates(session)
    if rate is None or rate == 0:
        rates.pop(range_name, None)
    else:
        rates[range_name] = rate.quantize(Decimal("0.01"))
    await settings_service.update_setting(
        session,
        "range_otp_rates",
        json.dumps(
            {name: f"{value:.2f}" for name, value in rates.items()},
            ensure_ascii=False,
        ),
    )
    return rates


@router.callback_query(F.data == CB_RANGES)
async def cb_ranges(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await state.update_data(ranges_filter=None)
    await _render_ranges(call, session, 0, None)
    await answer_callback(call)


async def _render_ranges(
    call: CallbackQuery,
    session: AsyncSession,
    page: int,
    panel_id: int | None,
) -> None:
    stocks = await number_repo.get_range_stock(session, panel_id=panel_id)
    labels = await _load_labels(session)
    service_map = await _load_service_map(session)
    rates = await _load_rates(session)
    panels = await panel_repo.list_panels(session)
    filter_markup = ranges_filter_keyboard(panels, panel_id)
    range_markup = ranges_keyboard(stocks, labels, page=page)
    combined = InlineKeyboardMarkup(
        inline_keyboard=[
            *filter_markup.inline_keyboard,
            *range_markup.inline_keyboard,
        ]
    )
    await safe_edit(
        call,
        build_ranges_text(stocks, labels, service_map, rates),
        combined,
    )


@router.callback_query(F.data.startswith(CB_RANGES_PAGE_PREFIX))
async def cb_ranges_page(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    raw = (call.data or "")[len(CB_RANGES_PAGE_PREFIX) :]
    page = int(raw) if raw.isdigit() else 0
    data = await state.get_data()
    await _render_ranges(call, session, page, data.get("ranges_filter"))
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_RANGES_FILTER_PREFIX))
async def cb_ranges_filter(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    raw = (call.data or "")[len(CB_RANGES_FILTER_PREFIX) :]
    panel_id = int(raw) if raw.isdigit() else None
    await state.update_data(ranges_filter=panel_id)
    await _render_ranges(call, session, 0, panel_id)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_RANGE_DETAIL_PREFIX))
async def cb_range_detail(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_DETAIL_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return
    labels = await _load_labels(session)
    service_map = await _load_service_map(session)
    rates = await _load_rates(session)
    rate = rates.get(stock.range_name, Decimal("0.00"))
    await safe_edit(
        call,
        build_range_detail_text(
            stock,
            labels.get(stock.range_name),
            service_map.get(stock.range_name),
            rate,
        ),
        range_detail_keyboard(stock, rate),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_RANGE_RATE_PREFIX))
async def cb_range_rate(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_RATE_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return
    rates = await _load_rates(session)
    current = rates.get(stock.range_name, Decimal("0.00"))
    await state.set_state(NumberUploadStates.waiting_rate)
    await state.update_data(
        rate_range_key=stock.key, rate_range_name=stock.range_name
    )
    await safe_edit(
        call,
        "💵 <b>Set BDT Rate per OTP</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌍 <b>Range:</b> <code>{esc(stock.range_name)}</code>\n"
        f"💵 <b>Current:</b> {current:.2f}৳\n\n"
        "Send the new rate with up to 2 decimals "
        "(e.g. <code>0.30</code>, <code>1.50</code>, <code>3</code>, "
        "<code>0</code>).\n"
        "<i>0 or no rate means No Credit (0.00৳).</i>",
        upload_cancel_keyboard(f"{CB_RANGE_DETAIL_PREFIX}{stock.key}"),
    )
    await answer_callback(call)


@router.message(NumberUploadStates.waiting_rate, ~F.text.startswith("/"))
async def range_rate_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    range_name = data.get("rate_range_name")
    range_key = data.get("rate_range_key")
    if not range_name or not range_key:
        await state.clear()
        await message.answer(
            "⚠️ <b>Rate session expired.</b> Open the range again.",
            reply_markup=numbers_result_keyboard(),
            parse_mode="HTML",
        )
        return
    rate = parse_range_rate(message.text or "")
    if rate is None:
        await message.answer(
            "❌ <b>Invalid rate.</b> Send a non-negative number with up to "
            "2 decimals (e.g. <code>0.30</code>, <code>1.50</code>, "
            "<code>0</code>).",
            reply_markup=upload_cancel_keyboard(
                f"{CB_RANGE_DETAIL_PREFIX}{range_key}"
            ),
            parse_mode="HTML",
        )
        return

    await _save_range_rate(session, str(range_name), rate)
    await state.clear()
    stocks = await number_repo.get_range_stock(session)
    fresh = next((item for item in stocks if item.key == range_key), None)
    labels = await _load_labels(session)
    service_map = await _load_service_map(session)
    if fresh is None:
        await message.answer(
            "✅ Rate saved, but the range no longer exists.",
            reply_markup=numbers_result_keyboard(),
            parse_mode="HTML",
        )
        return
    await message.answer(
        f"✅ <b>OTP rate set to {rate:.2f}৳</b> for "
        f"<code>{esc(range_name)}</code>.\n\n"
        + build_range_detail_text(
            fresh,
            labels.get(fresh.range_name),
            service_map.get(fresh.range_name),
            rate,
        ),
        reply_markup=range_detail_keyboard(fresh, rate),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith(CB_RANGE_RATE_RESET_PREFIX))
async def cb_range_rate_reset(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_RATE_RESET_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return
    await _save_range_rate(session, stock.range_name, None)
    stocks = await number_repo.get_range_stock(session)
    fresh = next((item for item in stocks if item.key == range_key), stock)
    labels = await _load_labels(session)
    service_map = await _load_service_map(session)
    await safe_edit(
        call,
        "❌ <b>OTP rate reset to 0.00৳ (No Credit).</b>\n\n"
        + build_range_detail_text(
            fresh,
            labels.get(fresh.range_name),
            service_map.get(fresh.range_name),
            Decimal("0.00"),
        ),
        range_detail_keyboard(fresh, Decimal("0.00")),
    )
    await answer_callback(call, "❌ Rate reset to 0.00৳.")


@router.callback_query(F.data.startswith(CB_RANGE_SERVICE_PREFIX))
async def cb_range_service(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_SERVICE_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return
    service_map = await _load_service_map(session)
    current = service_map.get(stock.range_name)
    current_text = (
        esc(current) if current else "<i>Unassigned (Hidden)</i>"
    )
    await safe_edit(
        call,
        "🧩 <b>Assign Service</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌍 <b>Range:</b> <code>{esc(stock.range_name)}</code>\n"
        f"🧩 <b>Current:</b> {current_text}\n\n"
        "Pick the service that should see this range in the User Bot. "
        "Unassigned ranges stay hidden.",
        range_service_keyboard(
            stock.key, settings.enabled_services, current
        ),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_RANGE_SERVICE_SET_PREFIX))
async def cb_range_service_set(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    payload = (call.data or "")[len(CB_RANGE_SERVICE_SET_PREFIX) :]
    range_key, _, raw_service = payload.rpartition(":")
    if not range_key:
        await answer_callback(call, "⚠️ Invalid service button.", show_alert=True)
        return

    service_name: str | None
    if raw_service == "none":
        service_name = None
    else:
        if not raw_service.isdigit():
            await answer_callback(call, "⚠️ Invalid service button.", show_alert=True)
            return
        index = int(raw_service)
        if index < 0 or index >= len(settings.enabled_services):
            await answer_callback(
                call,
                "⚠️ The service list changed. Please open Assign Service again.",
                show_alert=True,
            )
            return
        service_name = settings.enabled_services[index]

    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return

    updated, _ = await assign_range_service(
        session,
        range_name=stock.range_name,
        service_name=service_name,
        panel_id=stock.panel_id,
    )
    stocks = await number_repo.get_range_stock(session)
    fresh = next((item for item in stocks if item.key == stock.key), stock)
    labels = await _load_labels(session)
    service_map = await _load_service_map(session)
    if service_name:
        notice = (
            f"✅ <b>{esc(service_name)}</b> assigned to "
            f"<code>{esc(stock.range_name)}</code> "
            f"({updated} unused number(s) updated)."
        )
    else:
        notice = (
            f"🚫 <code>{esc(stock.range_name)}</code> unassigned and hidden "
            f"({updated} unused number(s) updated)."
        )
    await safe_edit(
        call,
        notice
        + "\n\n"
        + build_range_detail_text(
            fresh,
            labels.get(fresh.range_name),
            service_map.get(fresh.range_name),
        ),
        range_detail_keyboard(fresh),
    )
    await answer_callback(
        call,
        "✅ Service assigned."
        if service_name
        else "🚫 Range unassigned.",
    )


async def _find_stock(session: AsyncSession, range_key: str):
    stocks = await number_repo.get_range_stock(session)
    for stock in stocks:
        if stock.key == range_key:
            return stock, stocks
    return None, stocks


@router.callback_query(F.data.startswith(CB_RANGE_DELETE_PREFIX))
async def cb_range_delete(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_DELETE_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return
    await safe_edit(
        call,
        build_range_delete_confirm_text(stock),
        range_delete_confirm_keyboard(stock.key),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_RANGE_CONFIRM_PREFIX))
async def cb_range_delete_confirm(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_CONFIRM_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return

    deleted = await delete_range_completely(
        session,
        range_id=stock.range_id,
        range_name=stock.range_name,
        panel_id=stock.panel_id,
    )
    stocks = await number_repo.get_range_stock(session)
    labels = await _load_labels(session)
    service_map = await _load_service_map(session)
    rates = await _load_rates(session)
    banner = (
        f"🗑️ <b>Deleted the entire range locally</b>: "
        f"<code>{esc(truncate(stock.range_name, 60))}</code> "
        f"({deleted} number(s), including used ones).\n"
        "🌐 <b>Lamix was not modified.</b> Tap 🔄 Sync Now to re-fetch it "
        "if it still exists there.\n\n"
    )
    await safe_edit(
        call,
        banner + build_ranges_text(stocks, labels, service_map, rates),
        ranges_keyboard(stocks, labels),
    )
    await answer_callback(
        call,
        f"🗑️ Deleted the entire range locally ({deleted} numbers).",
        show_alert=False,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Custom range display labels
# ─────────────────────────────────────────────────────────────────────────────
async def _save_range_label(
    session: AsyncSession,
    range_name: str,
    value: str | None,
    panel_id: int | None = None,
) -> dict[str, str]:
    labels = await _load_labels(session)
        panel_key = f"panel:{panel_id}:{range_name}" if panel_id is not None else None
    if value is None:
        labels.pop(range_name, None)
        if panel_key:
            labels.pop(panel_key, None)
    else:
        labels[range_name] = value
        if panel_key:
            labels[panel_key] = value

    await settings_service.update_setting(
        session,
        "range_display_labels",
        json.dumps(labels, ensure_ascii=False),
    )
    return labels


@router.callback_query(F.data.startswith(CB_RANGE_LABEL_PREFIX))
async def cb_range_label(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    range_key = (call.data or "")[len(CB_RANGE_LABEL_PREFIX) :]
    stock, _ = await _find_stock(session, range_key)
    if stock is None:
        await answer_callback(
            call, "⚠️ Range not found. It may have been deleted already.", show_alert=True
        )
        return
    labels = await _load_labels(session)
    current_label = labels.get(stock.range_name, stock.range_name)
    await state.set_state(NumberUploadStates.waiting_range_label)
    await state.update_data(
        label_range_key=stock.key,
        label_range_name=stock.range_name,
        label_panel_id=stock.panel_id,
    )
    await safe_edit(
        call,
        "🏷️ <b>Edit Range Label</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌍 <b>Range:</b> <code>{esc(stock.range_name)}</code>\n"
        f"🏷️ <b>Current label:</b> {esc(current_label)}\n\n"
        "✍️ Send the new inline button text with a flag emoji, e.g. "
        "<code>🇧🇩 Bangladesh</code> or <code>🇮🇹 Italy v1 (IT)</code>.\n\n"
        "Send /reset to revert to the raw range name.",
        upload_cancel_keyboard(CB_RANGES),
    )
    await answer_callback(call)


async def _finish_range_label(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    value: str | None,
) -> None:
    data = await state.get_data()
    range_name = data.get("label_range_name")
    if not range_name:
        await state.clear()
        await message.answer(
            "⚠️ <b>Label session expired.</b> Open 📋 Ranges & Stock again.",
            reply_markup=numbers_result_keyboard(),
            parse_mode="HTML",
        )
        return
    labels = await _save_range_label(
        session, str(range_name), value, data.get("label_panel_id")
    )
    stocks = await number_repo.get_range_stock(session)
    service_map = await _load_service_map(session)
    rates = await _load_rates(session)
    await state.clear()
    if value is None:
        banner = f"↩️ Label reset for <code>{esc(range_name)}</code>.\n\n"
    else:
        banner = f"✅ Label saved: {esc(value)}\n\n"
    await message.answer(
        banner + build_ranges_text(stocks, labels, service_map, rates),
        reply_markup=ranges_keyboard(stocks, labels),
        parse_mode="HTML",
    )


@router.message(NumberUploadStates.waiting_range_label, Command("reset"))
async def range_label_reset(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    await _finish_range_label(message, state, session, None)


@router.message(NumberUploadStates.waiting_range_label, ~F.text.startswith("/"))
async def range_label_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    value = (message.text or "").strip()
    if not value or len(value) > MAX_BUTTON_TEXT:
        await message.answer(
            "❌ Send a label between 1 and "
            f"{MAX_BUTTON_TEXT} characters, or /reset.",
            reply_markup=upload_cancel_keyboard(CB_RANGES),
            parse_mode="HTML",
        )
        return
    await _finish_range_label(message, state, session, value)
