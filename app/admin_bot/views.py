"""HTML screen and card builders for every admin-bot screen."""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal

from app.admin_bot.constants import (
    BTN_DASHBOARD,
    BTN_NUMBERS,
    BTN_SETTINGS,
    BTN_BROADCAST,
    BTN_SUPPORT_TICKETS,
    BTN_USERS,
    BTN_WITHDRAWS,
)
from app.db.models import Number, User, WithdrawRequest
from app.db.repositories.number_repo import RangeStock
from app.db.repositories.stats_repo import DashboardStats
from app.bd_time import format_bd_datetime
from app.emojis import (
    PREMIUM_EMOJI_MAP,
    payment_method_icon_html,
    premium_emoji_html,
    service_brand_icon_html,
)
from app.premium_emoji_data import WITHDRAW_HISTORY_EMOJI_IDS
from app.services.number_sync import SyncStatus
from app.services.otp_formatting import detect_sms_language, mask_group_number
from app.services.settings_service import BotSettings, resolve_range_setting
from app.user_bot.views import (
    build_support_admin_card,
    build_support_reply_prompt,
    build_support_reply_to_user,
    build_withdraw_admin_card,
)
from app.utils import (
    esc,
    format_bdt,
    format_reward,
    format_utc,
    service_label,
    truncate,
)

# Re-export shared admin cards so admin handlers import from one place.
__all__ = [
    "ADMIN_HOME_TEXT",
    "ADMIN_START_TEXT",
    "BROADCAST_PROMPT_TEXT",
    "USER_SEARCH_PROMPT_TEXT",
    "build_balance_adjusted_notification",
    "build_broadcast_summary",
    "build_dashboard_text",
    "build_no_pending_withdraws_text",
    "build_numbers_text",
    "build_pending_withdraws_header",
    "build_processed_withdraw_card",
    "build_range_delete_confirm_text",
    "build_ranges_text",
    "build_services_manage_text",
    "build_settings_text",
    "build_support_admin_card",
    "build_support_list_header",
    "build_support_reply_prompt",
    "build_support_reply_to_user",
    "build_upload_numbers_prompt",
    "build_upload_range_prompt",
    "build_upload_result_text",
    "build_upload_services_text",
    "build_user_ban_notification",
    "build_user_card",
    "build_user_not_found_text",
    "build_user_release_notification",
    "build_withdraw_admin_card",
    "build_withdraw_user_notification",
]

ADMIN_START_TEXT = (
    "👑 <b>Trust OTP Admin Panel</b>\n"
    "━━━━━━━━━━━━━━━━━━━━\n\n"
    "Use the menu buttons on the keyboard below to manage the bot.\n\n"
    f"• {BTN_DASHBOARD} — live statistics\n"
    f"• {BTN_NUMBERS} — Lamix sync, upload & ranges\n"
    f"• {BTN_WITHDRAWS} — approve or reject requests\n"
    f"• {BTN_USERS} — search, balance, ban & release\n"
    f"• {BTN_SETTINGS} — dynamic bot settings\n"
    f"• {BTN_BROADCAST} — message all users\n"
    f"• {BTN_SUPPORT_TICKETS} — reply to open tickets"
)

ADMIN_HOME_TEXT = (
    "👑 <b>Admin Panel</b>\n"
    "━━━━━━━━━━━━━━━━━━━━\n\n"
    "Choose a section from the keyboard below."
)

USER_SEARCH_PROMPT_TEXT = (
    "👥 <b>Users</b>\n\n"
    "🔍 Send the user's <b>Telegram ID</b> (e.g. <code>123456789</code>) "
    "or <b>@username</b> to open their card."
)

BROADCAST_PROMPT_TEXT = (
    "📢 <b>Broadcast</b>\n\n"
    "✍️ Send the message you want to broadcast to all non-banned users.\n"
    "You can send <b>text</b> (Telegram formatting supported) or a <b>photo</b> "
    "with an optional caption.\n\n"
    "You will see a preview with <b>✅ Send to All Users</b> before anything "
    "is sent."
)


def _short_time(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")


# ─────────────────────────────────────────────────────────────────────────────
# Dashboard
# ─────────────────────────────────────────────────────────────────────────────
def _sync_status_lines(sync: SyncStatus | None) -> list[str]:
    if sync is None or sync.last_attempt_at is None:
        return ["• Status: <i>No sync recorded yet</i>"]
    ok = sync.last_result is not None and sync.last_error is None
    status_badge = "✅ OK" if ok else "❌ Error"
    lines = [
        f"• Status: {status_badge}",
        f"• Last attempt: {esc(_short_time(sync.last_attempt_at))}",
    ]
    if sync.last_source:
        lines.append(f"• Source: <code>{esc(sync.last_source)}</code>")
    if sync.last_result:
        lines.append(f"• Result: <code>{esc(truncate(sync.last_result, 200))}</code>")
    if sync.last_error:
        lines.append(f"• Error: {esc(truncate(sync.last_error, 300))}")
    if sync.paused:
        lines.append(
            f"• Cooldown: {sync.paused_seconds_remaining // 60} min remaining"
        )
    return lines


def build_dashboard_text(
    stats: DashboardStats, sync: SyncStatus | None = None
) -> str:
    lines = [
        "📊 <b>Admin Dashboard</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🕒 <i>{esc(format_utc(datetime.now(timezone.utc)))}</i>",
        "",
        "👥 <b>Users</b>",
        f"• Total Users: <b>{stats.total_users}</b>",
        f"• Banned Users: <b>{stats.banned_users}</b>",
        "",
        "📱 <b>Numbers</b>",
        f"• Available: <b>{stats.available_numbers}</b>",
        f"• Used: <b>{stats.locked_numbers}</b>",
        f"• Inactive: <b>{stats.inactive_numbers}</b>",
        "",
        "🔔 <b>OTPs</b>",
        f"• Today's OTPs: <b>{stats.today_otps}</b>",
        f"• All-Time OTPs: <b>{stats.all_time_otps}</b>",
        f"• Total BDT Credited: <b>{format_bdt(stats.total_credited_bdt)} BDT</b>",
        "",
        "🔌 <b>Panel Breakdown</b>",
        *(
            [
                f"• {esc(item.name)} "
                f"<i>({esc(item.provider_type)}{' · OFF' if not item.is_active else ''})</i> "
                f"· ✅ {item.available} / 🔒 {item.allocated} "
                f"· OTP {item.total_otps} (today {item.today_otps})"
                for item in stats.panel_breakdown
                if item.available
                or item.allocated
                or item.total_otps
            ]
            or ["• <i>No panel activity yet.</i>"]
        ),
        "",
        "💸 <b>Pending Withdraws</b>",
        f"• Count: <b>{stats.pending_withdraw_count}</b>",
        f"• Total: <b>{format_bdt(stats.pending_withdraw_total_bdt)} BDT</b>",
        "",
        "🔄 <b>Last Lamix Sync</b>",
        *_sync_status_lines(sync),
    ]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Numbers & Sync
# ─────────────────────────────────────────────────────────────────────────────
def build_numbers_text(
    settings: BotSettings,
    sync: SyncStatus | None = None,
    panel_rows: list[tuple[str, int, bool]] | None = None,
    manual_count: int = 0,
    multi_summary: dict | None = None,
    file_count: int = 0,
) -> str:
    from app.premium_emoji_data import PANEL_UI_EMOJI_IDS

    active_icon = premium_emoji_html(PANEL_UI_EMOJI_IDS["active"], "🟢")
    off_icon = premium_emoji_html(PANEL_UI_EMOJI_IDS["off"], "🔒")
    lines = [
        "📱 <b>Numbers &amp; Sync</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        "🔌 <b>Panels</b>",
    ]
    if panel_rows:
        for name, count, active in panel_rows:
            status = "ON" if active else "OFF (hidden)"
            icon = active_icon if active else off_icon
            lines.append(f"• {icon} {esc(name)}: {count} number(s) — {status}")
    else:
        lines.append("• <i>No panels configured.</i>")
    if manual_count > 0 or file_count > 0:
        lines.append(
            f"• Files: {manual_count} ({file_count} file(s))"
        )

    lines.extend(["", "🔄 <b>Last Sync</b>"])
    if multi_summary:
        status = esc(str(multi_summary.get("status") or "UNKNOWN"))
        lines.extend(
            [
                f"• Status: <b>{status}</b>",
                f"• Last attempt: "
                f"<code>{esc(str(multi_summary.get('attempt_at') or '—'))}</code>",
                f"• Result: {esc(str(multi_summary.get('result') or '—'))}",
                f"• Last success: "
                f"<code>{esc(str(multi_summary.get('last_success') or '—'))}</code>",
            ]
        )
    elif sync is not None and sync.last_attempt_at is not None:
        # Legacy fallback only when no multi-panel summary exists.
        lines.extend(_sync_status_lines(sync))
    else:
        lines.append("• <i>No sync attempt recorded yet.</i>")
    lines.extend(
        [
            "",
            "<i>Tap 🔄 Sync All Panels to fetch every active panel now.</i>",
        ]
    )
    return "\n".join(lines)


def build_upload_services_text(settings: BotSettings) -> str:
    return (
        "📤 <b>Upload Numbers</b>\n"
        "<b>Step 1 of 3 · Choose target service</b>\n\n"
        "Pick a service, or upload unassigned numbers that stay hidden from "
        "users until the range is assigned. Uploaded numbers are stored as "
        "<b>available</b>; existing numbers (including used ones) are left "
        "untouched.\n\n"
        "<i>Uploaded numbers are saved as Files stock, independent "
        "of panel ON/OFF toggles.</i>"
    )


def build_upload_range_prompt(service_name: str | None) -> str:
    target = (
        "🚫 Unassigned (Hidden)"
        if service_name is None
        else service_label(service_name)
    )
    return (
        "📤 <b>Upload Numbers</b>\n"
        "<b>Step 2 of 3 · Range name</b>\n\n"
        f"📱 <b>Target:</b> {esc(target)}\n\n"
        "✍️ Send the <b>range name</b> for these numbers (e.g. "
        "<code>UK Mobile</code>).\n\n"
        "<i>Files stock is independent of panel ON/OFF toggles.</i>"
    )


def build_upload_numbers_prompt(range_name: str, service_name: str | None) -> str:
    target = (
        "🚫 Unassigned (Hidden)"
        if service_name is None
        else service_label(service_name)
    )
    return (
        "📤 <b>Upload Numbers</b>\n"
        "<b>Step 3 of 3 · Numbers</b>\n\n"
        f"📱 <b>Target:</b> {esc(target)}\n"
        f"🌍 <b>Range:</b> <code>{esc(range_name)}</code>\n\n"
        "Paste numbers <b>one per line</b> or <b>comma-separated</b>, or "
        "upload a <b>.txt</b> file containing numbers.\n\n"
        "<i>Example: 447700900001, 447700900002</i>"
    )


def build_upload_result_text(
    *,
    range_name: str,
    service_name: str | None,
    added: int,
    skipped: int,
) -> str:
    target = (
        "🚫 Unassigned (Hidden)"
        if service_name is None
        else service_label(service_name)
    )
    return (
        "✅ <b>Number Upload Complete</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 <b>Target:</b> {esc(target)}\n"
        f"🌍 <b>Range:</b> <code>{esc(range_name)}</code>\n"
        f"➕ <b>Added:</b> {added}\n"
        f"⏭️ <b>Skipped:</b> {skipped}\n\n"
        "<i>Existing/locked numbers were not modified.</i>"
    )


def build_ranges_text(
    stocks: Sequence[RangeStock],
    labels: Mapping[str, str] | None = None,
    service_map: Mapping[str, str] | None = None,
    rates: Mapping[str, Decimal] | None = None,
) -> str:
    lines = [
        "📋 <b>Ranges & Stock</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
    ]
    if not stocks:
        lines.append("<i>No ranges found in the local inventory.</i>")
        return "\n".join(lines)

    total_available = sum(stock.available_count for stock in stocks)
    total_locked = sum(stock.locked_count for stock in stocks)
    lines.append(
        f"📦 <b>{len(stocks)}</b> range(s) · "
        f"✅ <b>{total_available}</b> available · 🔑 <b>{total_locked}</b> used"
    )
    lines.append("")
    custom = labels or {}
    assigned_services = service_map or {}
    for stock in stocks:
        display = resolve_range_setting(
            custom, stock.panel_id, stock.range_name
        ) or stock.range_name
        label_line = (
            f"\n   🏷️ Label: {esc(truncate(display, 48))}"
            if stock.range_name in custom
            else ""
        )
        assigned = resolve_range_setting(
            assigned_services, stock.panel_id, stock.range_name
        )
        service_line = (
            f"\n   🧩 Service: {service_brand_icon_html(assigned)}"
            f"{esc(truncate(assigned, 40))}"
            if assigned
            else "\n   🧩 Service: <i>Unassigned (Hidden)</i>"
        )
        rate = resolve_range_setting(
            rates or {}, stock.panel_id, stock.range_name
        ) or Decimal("0.00")
        panel_name = getattr(stock, "panel_name", None) or "Files"
        lines.append(
            f"🌍 <b>{esc(truncate(stock.range_name, 40))}</b> "
            f"<i>[{esc(panel_name)}]</i>{label_line}"
            f"{service_line}\n"
            f"   ✅ {stock.available_count} avail · "
            f"🔑 {stock.locked_count} used · "
            f"⏸ {stock.inactive_count} inactive · "
            f"💵 {rate:.2f}৳"
        )
    lines.extend(
        [
            "",
            "<i>Open a range to edit its label or delete its unlocked "
            "numbers. Used numbers are always preserved.</i>",
        ]
    )
    return "\n".join(lines)


def build_range_detail_text(
    stock: RangeStock,
    label: str | None = None,
    service_name: str | None = None,
    rate_bdt: Decimal | None = None,
) -> str:
    display = label or stock.range_name
    rate = rate_bdt or Decimal("0.00")
    rate_line = (
        f"💵 <b>OTP Rate:</b> {rate:.2f}৳"
        if rate > 0
        else "💵 <b>OTP Rate:</b> 0.00৳ (No Credit)"
    )
    service_line = (
        f"🧩 <b>Service:</b> {service_brand_icon_html(service_name)}"
        f"{esc(truncate(service_name, 48))}"
        if service_name
        else "🧩 <b>Service:</b> <i>Unassigned (Hidden)</i>"
    )
    return (
        "🌍 <b>Range Detail</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🏷️ <b>Display Label:</b> {esc(truncate(display, 60))}\n"
        f"📛 <b>Raw Name:</b> <code>{esc(truncate(stock.range_name, 60))}</code>\n"
        f"🔑 <b>Range Key:</b> <code>{esc(truncate(stock.key, 48))}</code>\n"
        f"{service_line}\n"
        f"{rate_line}\n\n"
        f"✅ <b>Available:</b> {stock.available_count}\n"
        f"🔑 <b>Used:</b> {stock.locked_count}\n"
        f"⏸ <b>Inactive:</b> {stock.inactive_count}\n"
        f"📦 <b>Total:</b> {stock.total_count}"
    )


def build_range_delete_confirm_text(stock: RangeStock) -> str:
    return (
        "⚠️ <b>Delete Entire Range?</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌍 <b>Range:</b> <code>{esc(stock.range_name)}</code>\n"
        f"📦 <b>Total local numbers:</b> {stock.total_count} "
        f"(✅ {stock.available_count} available · "
        f"🔑 {stock.locked_count} used · "
        f"⏸ {stock.inactive_count} inactive)\n\n"
        "🗑️ This removes the <b>entire range from the bot's local "
        "database</b>, including used numbers, and clears its custom label "
        "and service assignment.\n"
        "🌐 <b>Lamix is NOT touched.</b> If the range still exists on Lamix, "
        "clicking 🔄 <b>Sync Now</b> later will re-fetch it."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Withdraws
# ─────────────────────────────────────────────────────────────────────────────
def build_pending_withdraws_header(
    count: int, total_bdt: Decimal, *, page: int = 0, total_pages: int = 1
) -> str:
    page_line = f"\n📄 <b>Page:</b> {page + 1}/{total_pages}" if total_pages > 1 else ""
    return (
        "💸 <b>Pending Withdraw Requests</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⏳ <b>Pending:</b> {count}\n"
        f"💵 <b>Total:</b> <code>{format_bdt(total_bdt)} BDT</code>"
        f"{page_line}\n\n"
        "Use the buttons below to approve or reject & refund."
    )


def build_no_pending_withdraws_text() -> str:
    return (
        "💸 <b>Withdraw Requests</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✅ <i>No pending withdrawal requests right now.</i>"
    )


def build_processed_withdraw_card(
    request: WithdrawRequest,
    *,
    approved: bool,
    refunded_amount: Decimal | None = None,
    processed_at: datetime | None = None,
) -> str:
    if approved:
        title = f"✅ <b>Withdraw Request #{request.id} Approved</b>"
    else:
        title = f"❌ <b>Withdraw Request #{request.id} Rejected &amp; Refunded</b>"
    lines = [
        title,
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"🆔 <b>Request ID:</b> #{request.id}",
        f"👤 <b>User ID:</b> <code>{request.user_id}</code>",
        f"🏦 <b>Method:</b> {payment_method_icon_html(request.method)} {esc(request.method)}",
        f"📝 <b>Account Info:</b> <code>{esc(request.account_info)}</code>",
        f"💵 <b>Amount:</b> <b>{format_bdt(request.amount_bdt)} BDT</b>",
    ]
    if not approved:
        refunded = refunded_amount if refunded_amount is not None else request.amount_bdt
        lines.append(f"💸 <b>Refunded:</b> <b>{format_bdt(refunded)} BDT</b>")
        reason = getattr(request, "reject_reason", None)
        if reason:
            lines.append(f"📝 <b>Reason:</b> {esc(reason)}")
    else:
        note = getattr(request, "admin_note", None)
        if note:
            lines.append(f"🧾 <b>TrxID / Note:</b> <code>{esc(note)}</code>")
    lines.append(
        f"🕒 <b>Processed:</b> {esc(format_utc(processed_at or request.processed_at))}"
    )
    return "\n".join(lines)


def _withdraw_card_icons() -> dict[str, str]:
    return {
        "approved": premium_emoji_html(
            WITHDRAW_HISTORY_EMOJI_IDS["approved"], "✅"
        ),
        "rejected": premium_emoji_html(PREMIUM_EMOJI_MAP.get("❌"), "❌"),
        "submitted": premium_emoji_html(PREMIUM_EMOJI_MAP.get("✉️"), "✉️"),
        "request": premium_emoji_html(
            WITHDRAW_HISTORY_EMOJI_IDS["status_prefix"], "🔹"
        ),
        "account": premium_emoji_html(
            WITHDRAW_HISTORY_EMOJI_IDS["payout"], "💳"
        ),
        "amount": premium_emoji_html(PREMIUM_EMOJI_MAP.get("💸"), "💸"),
        "calendar": premium_emoji_html(
            WITHDRAW_HISTORY_EMOJI_IDS["calendar"], "📅"
        ),
    }


def build_withdraw_user_notification(
    request: WithdrawRequest,
    *,
    approved: bool,
    refunded_amount: Decimal | None = None,
    new_balance: Decimal | None = None,
) -> str:
    icons = _withdraw_card_icons()
    method_icon = payment_method_icon_html(request.method)
    timestamp = esc(
        format_bd_datetime(request.processed_at or request.created_at)
    )
    if approved:
        lines = [
            f"{icons['approved']} <b>Withdrawal Approved!</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"{icons['request']} <b>Request ID:</b> #{request.id}",
            f"{method_icon} <b>Method:</b> {esc(request.method)}",
            f"{icons['account']} <b>Account:</b> "
            f"<code>{esc(request.account_info)}</code>",
            f"{icons['amount']} <b>Amount:</b> "
            f"<b>{format_bdt(request.amount_bdt)} BDT</b>",
            f"{icons['calendar']} {timestamp}",
        ]
        note = getattr(request, "admin_note", None)
        if note:
            lines.append(f"🧾 <b>TrxID / Note:</b> <code>{esc(note)}</code>")
        lines.extend(
            ["", "Your withdrawal has been approved and is being processed."]
        )
        return "\n".join(lines)

    refunded = refunded_amount if refunded_amount is not None else request.amount_bdt
    lines = [
        f"{icons['rejected']} <b>Withdrawal Rejected</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"{icons['request']} <b>Request ID:</b> #{request.id}",
        f"{method_icon} <b>Method:</b> {esc(request.method)}",
        f"{icons['account']} <b>Account:</b> "
        f"<code>{esc(request.account_info)}</code>",
        f"{icons['amount']} <b>Amount:</b> "
        f"<b>{format_bdt(request.amount_bdt)} BDT</b>",
        f"{icons['calendar']} {timestamp}",
    ]
    reason = getattr(request, "reject_reason", None)
    if reason:
        lines.append(f"📝 <b>Reason:</b> {esc(reason)}")
    lines.extend(
        [
            "",
            f"{icons['amount']} <b>{format_bdt(refunded)} BDT</b> "
            "has been refunded to your balance.",
        ]
    )
    if new_balance is not None:
        lines.append(
            f"👛 <b>Current Balance:</b> <code>{format_bdt(new_balance)} BDT</code>"
        )
    return "\n".join(lines)


def build_withdraw_hub_text(summary, paused: bool = False) -> str:
    status = "⏸️ Paused" if paused else "🟢 Active"
    return "\n".join(
        [
            "💸 <b>Withdraws Hub</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            f"📡 <b>Status:</b> {status}",
            "",
            f"💵 <b>Today's Paid:</b> {summary.today_paid_count} reqs • "
            f"{format_bdt(summary.today_paid_bdt)} BDT",
            f"⏳ <b>Currently Pending:</b> {summary.pending_count} reqs • "
            f"{format_bdt(summary.pending_bdt)} BDT",
            f"🏦 <b>Lifetime Total Paid:</b> {summary.lifetime_paid_count} reqs • "
            f"{format_bdt(summary.lifetime_paid_bdt)} BDT",
        ]
    )


_STATUS_BADGES = {
    "pending": "⏳ Pending",
    "approved": "✅ Approved",
    "rejected": "❌ Rejected",
}


def build_withdraw_tab_header(
    status: str,
    *,
    count: int,
    total_bdt: Decimal,
    page: int = 0,
    total_pages: int = 1,
) -> str:
    label = _STATUS_BADGES.get(status, status.title())
    page_line = f"\n📄 <b>Page:</b> {page + 1}/{total_pages}" if total_pages > 1 else ""
    return (
        f"💸 <b>Withdraws · {label}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📦 <b>Requests:</b> {count}\n"
        f"💵 <b>Total:</b> <code>{format_bdt(total_bdt)} BDT</code>"
        f"{page_line}\n\n"
        "Tap a request to open its detail card."
    )


def build_withdraw_detail_text(
    request: WithdrawRequest,
    user: User | None,
    *,
    prior_approved_count: int = 0,
    prior_approved_bdt: Decimal = Decimal("0.0000"),
) -> str:
    username = f"@{esc(user.username)}" if user and user.username else "—"
    name = esc(user.full_name or "Unnamed user") if user else "Unknown user"
    status = _STATUS_BADGES.get(request.status, request.status.title())
    lines = [
        f"💸 <b>Withdraw Request #{request.id}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📌 <b>Status:</b> {status}",
        f"💵 <b>Amount:</b> <code>{format_bdt(request.amount_bdt)} BDT</code>",
        f"🏦 <b>Method:</b> {payment_method_icon_html(request.method)}"
        f"{esc(request.method)}",
        f"📝 <b>Account / Wallet:</b> <code>{esc(request.account_info)}</code>",
        "",
        f"👤 <b>User:</b> {name}",
        f"🆔 <b>User ID:</b> <code>{request.user_id}</code>",
        f"🔗 <b>Username:</b> {username}",
        f"🕒 <b>Created:</b> {esc(format_utc(request.created_at))}",
        f"🕒 <b>Processed:</b> {esc(format_utc(request.processed_at))}",
    ]
    if request.status == "approved":
        note = getattr(request, "admin_note", None)
        lines.append(f"🧾 <b>TrxID / Note:</b> {esc(note) if note else '—'}")
    elif request.status == "rejected":
        reason = getattr(request, "reject_reason", None)
        lines.append(f"📝 <b>Reason:</b> {esc(reason) if reason else '—'}")

    balance = format_bdt(user.balance_bdt) if user else "0.00"
    total_otps = user.total_otps if user else 0
    total_earned = format_bdt(user.total_earned_bdt) if user else "0.00"
    lines.extend(
        [
            "",
            "🛡️ <b>User Trust Snapshot</b>",
            f"• 👛 Current Balance: <code>{balance} BDT</code>",
            f"• Total OTPs: <b>{total_otps}</b> · "
            f"Total Earned: <code>{total_earned} BDT</code>",
            f"• Previous Approved Withdraws: <b>{prior_approved_count}</b> · "
            f"<code>{format_bdt(prior_approved_bdt)} BDT</code>",
        ]
    )
    return "\n".join(lines)


def build_withdraw_reject_reason_text(request: WithdrawRequest) -> str:
    return (
        f"❌ <b>Reject Withdraw #{request.id}?</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💵 <b>Amount:</b> <code>{format_bdt(request.amount_bdt)} BDT</code>\n"
        f"📝 <b>Account:</b> <code>{esc(request.account_info)}</code>\n\n"
        "Pick a reason below. The amount is refunded to the user's balance "
        "atomically."
    )


def build_withdraw_trx_prompt(request: WithdrawRequest) -> str:
    return (
        f"🧾 <b>Approve Withdraw #{request.id}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💵 <b>Amount:</b> <code>{format_bdt(request.amount_bdt)} BDT</code>\n\n"
        "✍️ Send the TrxID / payment note shown to the user."
    )


def build_payment_methods_text(
    methods: Mapping[str, bool], paused: bool = False
) -> str:
    lines = [
        "💳 <b>Payment Methods</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📡 <b>Withdraws:</b> {'⏸️ Paused' if paused else '🟢 Active'}",
        "",
    ]
    if not methods:
        lines.append("<i>No payment methods configured.</i>")
    else:
        for name, enabled in methods.items():
            lines.append(
                f"{'✅' if enabled else '🚫'} "
                f"{payment_method_icon_html(name)}{esc(name)}"
            )
    lines.extend(
        [
            "",
            "<i>Toggle a method to enable/disable it, or delete it. "
            "Changes apply to the User Bot immediately.</i>",
        ]
    )
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Support tickets
# ─────────────────────────────────────────────────────────────────────────────
def build_support_list_header(
    count: int, *, page: int = 0, total_pages: int = 1
) -> str:
    page_line = f"\n📄 <b>Page:</b> {page + 1}/{total_pages}" if total_pages > 1 else ""
    return (
        "💬 <b>Support Tickets</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📬 <b>Open / unreplied:</b> {count}"
        f"{page_line}\n\n"
        "Tap 💬 Reply below to answer the user."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Users
# ─────────────────────────────────────────────────────────────────────────────
def build_user_card(
    user: User, locked_number: Number | Sequence[Number] | None
) -> str:
    username = f"@{esc(user.username)}" if user.username else "—"
    defined_name = esc(truncate(user.full_name or "Unnamed user", 64))
    if user.is_banned:
        status_line = "🚫 <b>Banned</b>"
    else:
        status_line = "✅ <b>Active</b>"
    if isinstance(locked_number, Number):
        used_numbers = [locked_number]
    else:
        used_numbers = list(locked_number or [])
    if used_numbers:
        shown = ", ".join(
            f"<code>{esc(number.msisdn)}</code> ({esc(number.range_name)})"
            for number in used_numbers[:5]
        )
        more = (
            f" … +{len(used_numbers) - 5} more"
            if len(used_numbers) > 5
            else ""
        )
        locked_text = f"{len(used_numbers)} number(s): {shown}{more}"
    else:
        locked_text = "—"
    lines = [
        "👤 <b>User Card</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"📝 <b>Name:</b> {defined_name}",
        f"🆔 <b>ID:</b> <code>{user.telegram_id}</code>",
        f"🔗 <b>Username:</b> {username}",
        f"💰 <b>Balance:</b> <code>{format_bdt(user.balance_bdt)} BDT</code>",
        f"🔢 <b>Total OTPs:</b> <code>{user.total_otps}</code>",
        f"📈 <b>Total Earned:</b> <code>{format_bdt(user.total_earned_bdt)} BDT</code>",
        f"🚦 <b>Status:</b> {status_line}",
    ]
    if used_numbers:
        lines.append(f"📱 <b>Used Numbers:</b> {locked_text}")
    return "\n".join(lines)


def build_user_not_found_text(query: str) -> str:
    return (
        "❌ <b>User not found.</b>\n\n"
        f"No user matches <code>{esc(truncate(query, 64))}</code>.\n"
        "Send another <b>Telegram ID</b> or <b>@username</b>."
    )


def build_balance_adjusted_notification(
    *, added: bool, amount: Decimal, new_balance: Decimal
) -> str:
    if added:
        return (
            "💰 <b>Balance Added</b>\n\n"
            f"➕ <b>{format_bdt(amount)} BDT</b> has been added to your balance.\n"
            f"💵 <b>New Balance:</b> <code>{format_bdt(new_balance)} BDT</code>"
        )
    return (
        "💸 <b>Balance Adjusted</b>\n\n"
        f"➖ <b>{format_bdt(amount)} BDT</b> has been deducted from your balance.\n"
        f"💵 <b>New Balance:</b> <code>{format_bdt(new_balance)} BDT</code>"
    )


def build_user_ban_notification(*, banned: bool) -> str:
    if banned:
        return (
            "🚫 <b>Your account has been banned.</b>\n\n"
            "If you believe this is a mistake, please contact support."
        )
    return (
        "✅ <b>Your account has been unbanned.</b>\n\n"
        "You can use the bot normally again."
    )


def build_user_release_notification(*, released_count: int) -> str:
    return (
        "🔓 <b>Number Released</b>\n\n"
        f"An administrator released your held number"
        f"{'s' if released_count != 1 else ''} ({released_count}). "
        "You can take a new number anytime."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────────────
def build_settings_text(
    settings: BotSettings, raw: Mapping[str, str] | None = None
) -> str:
    """Compact operational summary (raw values live behind Raw / Debug)."""
    services = ", ".join(settings.enabled_services) or "—"
    raw = raw or {}
    group_text = "Not set"
    if settings.otp_group_id is not None:
        db_value = str(raw.get("otp_group_id") or "").strip()
        source = " (env)" if not db_value else ""
        group_text = f"<code>{settings.otp_group_id}</code>{source}"
    group_url = settings.otp_group_url or ""
    group_link = (
        f'<a href="{esc(group_url)}">{esc(truncate(group_url, 48))}</a>'
        if group_url
        else "Not set"
    )
    daily = (
        f"ON ({settings.daily_bonus_target} OTP → "
        f"৳{settings.daily_bonus_reward_bdt:.2f})"
        if settings.daily_bonus_enabled
        else "OFF"
    )
    weekly = (
        f"ON ({settings.weekly_bonus_target} OTP → "
        f"৳{settings.weekly_bonus_reward_bdt:.2f})"
        if settings.weekly_bonus_enabled
        else "OFF"
    )
    return "\n".join(
        [
            "⚙️ <b>Bot Settings</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            "💰 <b>Economy &amp; Bonus</b>",
            f"• OTP Reward: <code>৳{settings.otp_reward_bdt:.2f}</code>",
            f"• Min Withdraw: <code>৳{settings.min_withdraw_bdt:.2f}</code>",
            f"• Withdrawals: {'Paused' if settings.withdraws_paused else 'Active'}",
            f"• Daily Bonus: {daily}",
            f"• Weekly Bonus: {weekly}",
            "",
            "📱 <b>Allocation &amp; OTP</b>",
            f"• Services: {esc(services)}",
            f"• Per Allocation: <code>{settings.numbers_per_allocation}</code> "
            f"| Cooldown: <code>{settings.number_cooldown_seconds}s</code>",
            f"• Credit on Pending: "
            f"{'ON' if settings.credit_on_pending else 'OFF'} "
            f"| Source: <code>{esc(settings.lamix_number_source)}</code>",
            "",
            "🛠️ <b>System &amp; Group</b>",
            f"• Maintenance: "
            f"{'ON' if settings.maintenance_mode else 'OFF'}",
            f"• OTP Group: {group_text}",
            f"• Group Link: {group_link}",
        ]
    )


def build_raw_settings_text(
    raw: Mapping[str, str],
    *,
    per_value_limit: int = 400,
    escaped_budget: int = 3200,
) -> str:
    """Every bot_settings row, escaped and safely bounded below 4096 chars."""
    header = "🗂️ <b>Raw / Debug · bot_settings</b>\n\n"
    accepted: list[str] = []
    used = 0
    truncated = False
    for key in sorted(raw):
        value = str(raw[key]).replace("\n", " ")
        if len(value) > per_value_limit:
            value = value[:per_value_limit] + "… (truncated)"
        line = f"{key} = {value}"
        cost = len(esc(line)) + 1
        if used + cost > escaped_budget:
            truncated = True
            break
        accepted.append(line)
        used += cost
    if truncated:
        accepted.append("… more rows truncated")
    body = esc("\n".join(accepted))
    return f"{header}<pre>{body}</pre>"


def build_settings_economy_text(settings: BotSettings) -> str:
    credit_state = "ON" if settings.credit_on_pending else "OFF"
    return (
        "💰 <b>Economy &amp; Rewards</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 <b>OTP Reward:</b> <code>{format_reward(settings.otp_reward_bdt)} BDT</code>\n"
        f"💸 <b>Min Withdraw:</b> <code>{format_bdt(settings.min_withdraw_bdt)} BDT</code>\n"
        f"⏳ <b>Credit on Pending:</b> {credit_state}\n\n"
        "<i>Changes apply immediately to the user bot and OTP poller.</i>"
    )


def build_settings_allocation_text(settings: BotSettings) -> str:
    services = ", ".join(settings.enabled_services) or "—"
    group_id = str(settings.otp_group_id) if settings.otp_group_id is not None else "—"
    group_url = settings.otp_group_url or "—"
    return (
        "📱 <b>Allocation &amp; Services</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🔢 <b>Numbers Per Allocation:</b> <code>{settings.numbers_per_allocation}</code>\n"
        f"🧩 <b>Enabled Services:</b> {esc(services)}\n"
        f"📢 <b>OTP Group ID:</b> <code>{esc(group_id)}</code>\n"
        f"🔗 <b>OTP Group Link:</b> <code>{esc(truncate(group_url, 120))}</code>\n\n"
        "<i>These settings control number locking and OTP delivery.</i>"
    )


_TG_EMOJI_BLOCK_RE = re.compile(
    r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.IGNORECASE | re.DOTALL
)
_ANY_TAG_RE = re.compile(r"<[^>]+>")


def format_welcome_preview(raw: str, max_len: int = 90) -> str:
    """Strip premium/HTML wrappers first, then cleanly truncate and escape."""
    text = _TG_EMOJI_BLOCK_RE.sub(lambda match: match.group(1), raw or "")
    text = _ANY_TAG_RE.sub("", text)
    text = html.unescape(text)
    text = " ".join(text.split())
    if not text:
        return "Default"
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return esc(text)


def build_settings_general_text(settings: BotSettings) -> str:
    maintenance_state = "ON" if settings.maintenance_mode else "OFF"
    return (
        "🛠️ <b>Bot &amp; General</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🛠️ <b>Maintenance Mode:</b> {maintenance_state}\n"
        f"⏱️ <b>Number Cooldown:</b> "
        f"{settings.number_cooldown_seconds}s"
        f"{' (disabled)' if settings.number_cooldown_seconds == 0 else ''}\n\n"
        "📝 <b>Welcome Message:</b>\n"
        f"<i>{format_welcome_preview(settings.welcome_message)}</i>"
    )


def build_bonus_settings_text(settings: BotSettings) -> str:
    def line(title: str, enabled: bool, target: int, reward: Decimal) -> str:
        state = "✅ Active" if enabled else "❌ Disabled"
        return (
            f"<b>{title}</b>\n"
            f"• Status: {state}\n"
            f"• Target: <code>{target} OTP</code>\n"
            f"• Reward: <code>৳{reward:.2f}</code>"
        )

    return (
        "🎁 <b>Bonus Settings</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        + line(
            "Daily Bonus",
            settings.daily_bonus_enabled,
            settings.daily_bonus_target,
            settings.daily_bonus_reward_bdt,
        )
        + "\n\n"
        + line(
            "Weekly Bonus",
            settings.weekly_bonus_enabled,
            settings.weekly_bonus_target,
            settings.weekly_bonus_reward_bdt,
        )
        + "\n\n"
        "🕒 <i>Daily resets 12:00 AM BD · Weekly resets Monday "
        "12:00 AM BD.</i>"
    )


def build_services_manage_text(settings: BotSettings) -> str:
    lines = [
        "🧩 <b>Manage Services</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
    ]
    if settings.enabled_services:
        lines.append("Active services:")
        for index, name in enumerate(settings.enabled_services):
            lines.append(
                f"{index + 1}. {service_brand_icon_html(name)}"
                f"{esc(service_label(name))}"
            )
    else:
        lines.append("<i>No services are enabled right now.</i>")
    lines.extend(
        [
            "",
            "<i>Tap ➖ Remove Service below to delete one, or ➕ Add Service "
            "to add a new one. Duplicate names are ignored.</i>",
        ]
    )
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Audit
# ─────────────────────────────────────────────────────────────────────────────
def build_audit_panel_text(
    draft: Mapping[str, object], *, reward_bdt: Decimal | None = None
) -> str:
    credit_on = bool(draft.get("credit_bdt", True))
    credit_line = "ON" if credit_on else "OFF"
    if reward_bdt is not None:
        credit_line += f" ({format_reward(reward_bdt)} BDT)"
    sms_content = str(draft.get("sms_content") or "")
    language_flag, language_name = detect_sms_language(sms_content)
    return "\n".join(
        [
            "🧪 <b>Audit · End-to-End OTP Test</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            "",
            f"👤 <b>Target User:</b> <code>{esc(draft.get('target_user_id'))}</code>",
            f"📱 <b>Number:</b> <code>+{esc(draft.get('msisdn'))}</code>",
            f"🔢 <b>OTP Code:</b> <code>{esc(draft.get('otp_code'))}</code>",
            f"💬 <b>SMS:</b> <i>{esc(truncate(sms_content, 120))}</i>",
            f"🗣️ <b>Detected Language:</b> {language_flag} {language_name}",
            f"🌍 <b>Country Label:</b> {esc(truncate(str(draft.get('range_label') or ''), 60))}",
            f"🧩 <b>Service:</b> {esc(draft.get('service'))}",
            f"💰 <b>Credit BDT:</b> {credit_line}",
            "",
            "👁️ <b>Group Preview</b>",
            f"{esc(truncate(str(draft.get('range_label') or ''), 40))} "
            f"{mask_group_number(str(draft.get('msisdn') or ''))}",
        ]
    )


# ─────────────────────────────────────────────────────────────────────────────
# Broadcast
# ─────────────────────────────────────────────────────────────────────────────
def build_broadcast_preview_text(
    *,
    kind: str,
    recipients: int,
    audience: str,
    file_size: int | None = None,
    caption: str = "",
    button_label: str | None = None,
    button_url: str | None = None,
) -> str:
    size_line = (
        f"\n📦 <b>File size:</b> {file_size / (1024 * 1024):.2f} MB"
        if file_size
        else ""
    )
    cta_line = (
        f"\n🔗 <b>CTA:</b> {esc(button_label)} → <code>{esc(button_url)}</code>"
        if button_label and button_url
        else "\n🔗 <b>CTA:</b> none"
    )
    return (
        "📢 <b>Broadcast Preview</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🧩 <b>Type:</b> {esc(kind)}{size_line}\n"
        f"👥 <b>Audience:</b> "
        f"{'🌐 All Users' if audience == 'all' else '🔥 Active (Last 7d)'}\n"
        f"📬 <b>Recipients:</b> {recipients}{cta_line}\n\n"
        f"💬 <b>Caption / Text:</b>\n"
        f"<i>{esc(truncate(caption or '—', 400))}</i>\n\n"
        "Review below, then confirm to send."
    )


def build_broadcast_summary(
    *, total: int, sent: int, blocked: int, failed: int
) -> str:
    return (
        "📢 <b>Broadcast Finished</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 <b>Recipients:</b> {total}\n"
        f"✅ <b>Sent:</b> {sent}\n"
        f"🚫 <b>Blocked:</b> {blocked}\n"
        f"❌ <b>Failed:</b> {failed}"
    )
