"""HTML screen builders for every user-bot screen."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number, OTPLog, SupportTicket, User, WithdrawRequest
from app.db.repositories import (
    number_repo,
    otp_repo,
    user_repo,
    withdraw_repo,
)
from app.bd_time import format_bd_datetime
from app.db.repositories.number_repo import RangeOption
from app.emojis import (
    PREMIUM_EMOJI_MAP,
    payment_method_icon_html,
    premium_emoji_html,
    service_brand_icon_html,
)
from app.premium_emoji_data import (
    WAITING_OTP_EMOJI_ID,
    WITHDRAW_HISTORY_EMOJI_IDS,
)
from app.services.settings_service import BotSettings
from app.utils import (
    esc,
    format_bdt,
    format_reward,
    format_utc,
    mask_msisdn,
    render_welcome,
    service_label,
    split_leading_flag,
    truncate,
)

HOME_TEXT = (
    "🏠 <b>Main Menu</b>\n\n"
    "Use the buttons on the keyboard below, or tap <b>✅ Select Service</b> "
    "to get a virtual number."
)

RELEASED_TEXT = (
    "🔓 <b>Number Released</b>\n\n"
    "Your number is no longer reserved for you. You can take a new number anytime."
)

SUPPORT_PROMPT_TEXT = (
    "🔴 <b>Support Center</b>\n\n"
    "✍️ Send your message below. You can also attach a <b>Photo</b>, "
    "<b>File</b>, <b>Voice</b> or <b>Video</b> (max 2 MB), with or without a "
    "caption. Our team will reply here as soon as possible.\n\n"
    "<i>Tip: include your number, the issue and any relevant details.</i>"
)


def _short_time(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%d %b, %H:%M UTC")


async def _fresh_user(session: AsyncSession, telegram_id: int) -> User | None:
    stmt = (
        select(User)
        .where(User.telegram_id == telegram_id)
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)


# ─────────────────────────────────────────────────────────────────────────────
# Start / numbers
# ─────────────────────────────────────────────────────────────────────────────
def build_welcome_text(user: User, settings: BotSettings) -> str:
    return render_welcome(
        settings.welcome_message,
        full_name=user.full_name or "Friend",
        reward_bdt=settings.otp_reward_bdt,
        min_withdraw_bdt=settings.min_withdraw_bdt,
    )


def build_services_text(settings: BotSettings) -> str:
    if not settings.enabled_services:
        return (
            "📞 <b>Get Number</b>\n\n"
            "😕 <b>No services are enabled right now.</b>\n"
            "Please check back a little later."
        )
    return (
        "📞 <b>Get Number</b>\n"
        "<b>Step 1 of 2 · Choose a service</b>\n\n"
        "Which service do you want to receive an OTP for?"
    )


def build_ranges_text(service_name: str, ranges: list[RangeOption]) -> str:
    header = f"🗺️ <b>Select Country for: {esc(service_name)}:</b>"
    if not ranges:
        return header + (
            "\n\n😕 <b>No numbers are available for this service right now.</b>\n"
            "Please try another service or check back soon."
        )
    return header


def build_numbers_text(
    numbers: list[Number],
    service_name: str,
    settings: BotSettings,
    *,
    display_label: str | None = None,
    rate_bdt: Decimal | None = None,
) -> str:
    """Card for one multi-number allocation (country label + waiting note)."""
    range_name = numbers[0].range_name if numbers else service_name
    # Always prefer the Admin-edited label; the raw name is only the final
    # fallback inside settings.range_label().
    label = display_label or settings.range_label(range_name)
    flag, _ = split_leading_flag(label)
    range_label_text = label[len(flag) :].strip() if flag else label
    flag = flag or "🚩"
    flag_icon = premium_emoji_html(PREMIUM_EMOJI_MAP.get(flag), flag)
    platform_icon = service_brand_icon_html(service_name)
    rate = rate_bdt if rate_bdt is not None else Decimal("0.00")
    header = " ".join(
        part
        for part in [
            platform_icon,
            f"<b>{esc(service_name)}</b>",
            "·",
            flag_icon,
            f"<b>{esc(range_label_text)}</b>",
        ]
        if part
    )
    waiting_icon = premium_emoji_html(WAITING_OTP_EMOJI_ID, "⏳")
    return (
        f"{header}\n"
        "────────────────────────\n"
        f"{waiting_icon} <i>Waiting for OTP...</i>\n"
        f"💸 <b>৳{rate:.2f}</b> Per OTP\n"
        "🔥 <i>Stay active &amp; keep earning!</i>"
    )


def build_number_text(
    number: Number,
    service_name: str,
    settings: BotSettings,
    *,
    changed: bool = False,
) -> str:
    title = "🔄 <b>Number Changed!</b>" if changed else "✅ <b>Number Allocated!</b>"
    return (
        f"{title}\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 <b>Service:</b> {esc(service_label(service_name))}\n"
        f"🌍 <b>Range:</b> {esc(number.range_name)}\n"
        f"☎️ <b>Your Number:</b> <code>{esc(number.msisdn)}</code>\n\n"
        "🔐 <i>This number is locked for you. When an OTP arrives, it will be "
        "sent to your inbox and your reward will be credited automatically.</i>\n\n"
        f"🎁 <b>Reward per OTP:</b> <code>{esc(format_reward(settings.otp_reward_bdt))} BDT</code>\n\n"
        "Tap the number above to copy it."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Live traffic
# ─────────────────────────────────────────────────────────────────────────────
def _traffic_log_line(
    index: int, log: OTPLog, settings: BotSettings | None = None
) -> str:
    if log.api_status == "cleared":
        badge = "✅"
    elif log.api_status == "pending":
        badge = "⏳"
    else:
        badge = "ℹ️"
    service = truncate(log.cli or "Unknown", 24)
    raw_range = log.range_name or "Unknown"
    range_name = truncate(
        settings.range_label(raw_range) if settings is not None else raw_range, 28
    )
    return (
        f"{index}. <b>{esc(service)}</b> · <code>{esc(mask_msisdn(log.msisdn))}</code>\n"
        f"   🌍 {esc(range_name)} · {badge} {esc(log.api_status.title())} · "
        f"{esc(_short_time(log.api_time))}"
    )


async def build_traffic_text(
    session: AsyncSession, settings: BotSettings | None = None
) -> str:
    logs = await otp_repo.get_recent_logs(session, limit=10)
    ranges = await number_repo.get_available_ranges_overview(session)

    lines: list[str] = [
        "📊 <b>Live Traffic</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🕒 <i>Updated {esc(_short_time(datetime.now(timezone.utc)))}</i>",
        "",
        "🔔 <b>Recent OTPs</b>",
    ]
    if logs:
        lines.extend(
            _traffic_log_line(i, log, settings)
            for i, log in enumerate(logs, start=1)
        )
    else:
        lines.append("• <i>No OTP activity yet.</i>")

    total_available = sum(count for _, count in ranges)
    lines.extend(
        [
            "",
            "🌍 <b>Active Ranges</b>",
            f"📦 <b>{total_available}</b> number(s) available right now",
        ]
    )
    if ranges:
        for range_name, count in ranges[:8]:
            display = (
                settings.range_label(range_name)
                if settings is not None
                else range_name
            )
            lines.append(
                f"• {esc(truncate(display, 36))} — <b>{count}</b> available"
            )
        if len(ranges) > 8:
            lines.append(f"• <i>…and {len(ranges) - 8} more range(s)</i>")
    else:
        lines.append("• <i>No numbers are currently available.</i>")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Balance / withdrawals
# ─────────────────────────────────────────────────────────────────────────────
async def build_balance_text(
    session: AsyncSession, telegram_id: int, settings: BotSettings
) -> str:
    user = await _fresh_user(session, telegram_id)
    if user is None:
        return "💰 <b>Your Wallet</b>\n\n<i>Account not found.</i>"
    total_withdrawn = await user_repo.get_total_withdrawn(session, telegram_id)
    pending = await user_repo.get_pending_withdrawn(session, telegram_id)
    return (
        "💰 <b>Your Wallet</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👛 <b>Current Balance:</b> <code>{format_bdt(user.balance_bdt)} BDT</code>\n"
        f"🔢 <b>Total OTPs:</b> <code>{user.total_otps}</code>\n"
        f"📈 <b>Total Earned:</b> <code>{format_bdt(user.total_earned_bdt)} BDT</code>\n"
        f"📤 <b>Total Withdrawn:</b> <code>{format_bdt(total_withdrawn)} BDT</code>\n"
        f"⏳ <b>Pending Withdrawals:</b> <code>{format_bdt(pending)} BDT</code>\n\n"
        f"🎁 <b>Reward per OTP:</b> <code>{format_reward(settings.otp_reward_bdt)} BDT</code>\n"
        f"📉 <b>Minimum Withdrawal:</b> <code>{format_bdt(settings.min_withdraw_bdt)} BDT</code>"
    )


def build_withdraw_methods_text(balance: Decimal, settings: BotSettings) -> str:
    return (
        "💸 <b>Withdraw Funds</b>\n"
        "<b>Step 1 of 3 · Choose a method</b>\n\n"
        f"💵 <b>Available Balance:</b> <code>{format_bdt(balance)} BDT</code>\n"
        f"📉 <b>Minimum Withdrawal:</b> <code>{format_bdt(settings.min_withdraw_bdt)} BDT</code>\n\n"
        "Where would you like to receive your money?"
    )


def build_withdraw_account_prompt(method: str) -> str:
    if method == "bKash":
        detail = (
            "Enter the <b>bKash personal number</b> (11 digits, e.g. "
            "<code>01XXXXXXXXX</code>)."
        )
    elif method == "Nagad":
        detail = (
            "Enter the <b>Nagad personal number</b> (11 digits, e.g. "
            "<code>01XXXXXXXXX</code>)."
        )
    elif method == "Binance":
        detail = (
            "Enter your <b>Binance Pay ID</b> (your Binance Pay email or numeric ID)."
        )
    else:
        detail = f"Enter your <b>{esc(method)}</b> account details."
    return (
        f"💳 <b>{payment_method_icon_html(method)} {esc(method)} Withdrawal</b>\n"
        "<b>Step 2 of 3 · Account details</b>\n\n"
        f"{detail}\n\n"
        "⚠️ <i>Please double-check the details — withdrawals cannot be reversed.</i>"
    )


def build_withdraw_amount_prompt(
    method: str, account_info: str, balance: Decimal, settings: BotSettings
) -> str:
    return (
        "💰 <b>Withdraw Amount</b>\n"
        "<b>Step 3 of 3 · Enter the amount</b>\n\n"
        f"🏦 <b>Method:</b> {payment_method_icon_html(method)} {esc(method)}\n"
        f"📝 <b>Account:</b> <code>{esc(account_info)}</code>\n"
        f"💵 <b>Available:</b> <code>{format_bdt(balance)} BDT</code>\n"
        f"📉 <b>Minimum:</b> <code>{format_bdt(settings.min_withdraw_bdt)} BDT</code>\n\n"
        "Type the amount in BDT (for example <code>500</code> or <code>500.50</code>):"
    )


def build_withdraw_success_text(request: WithdrawRequest) -> str:
    icons = {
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
        "pending": premium_emoji_html(PREMIUM_EMOJI_MAP.get("❗️"), "❗️"),
    }
    return (
        f"{icons['submitted']} <b>Withdrawal Request Submitted!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{icons['request']} <b>Request ID:</b> <code>#{request.id}</code>\n"
        f"{payment_method_icon_html(request.method)} <b>Method:</b> "
        f"{esc(request.method)}\n"
        f"{icons['account']} <b>Account:</b> "
        f"<code>{esc(request.account_info)}</code>\n"
        f"{icons['amount']} <b>Amount:</b> "
        f"<code>{format_bdt(request.amount_bdt)} BDT</code>\n"
        f"{icons['pending']} <b>Status:</b> Pending\n"
        f"{icons['calendar']} "
        f"{esc(format_bd_datetime(request.created_at))}\n\n"
        "<i>Your request is pending admin review. The amount has been deducted "
        "from your balance and will be processed shortly.</i>"
    )


def _history_icon(emoji_id: str, fallback: str) -> str:
    return premium_emoji_html(emoji_id, fallback)


async def build_withdraw_history_text(
    session: AsyncSession, telegram_id: int
) -> str:
    requests = await withdraw_repo.get_history(session, telegram_id, limit=10)
    lines = ["📜 <b>Withdraw History</b>", "━━━━━━━━━━━━━━━━━━━━", ""]
    if not requests:
        lines.append("• <i>No withdrawal requests yet.</i>")
        return "\n".join(lines)

    payout_icon = _history_icon(WITHDRAW_HISTORY_EMOJI_IDS["payout"], "💳")
    status_prefix = _history_icon(
        WITHDRAW_HISTORY_EMOJI_IDS["status_prefix"], "🔹"
    )
    approved_icon = _history_icon(
        WITHDRAW_HISTORY_EMOJI_IDS["approved"], "✅"
    )
    calendar_icon = _history_icon(
        WITHDRAW_HISTORY_EMOJI_IDS["calendar"], "📅"
    )

    for request in requests:
        if request.status == "approved":
            badge = f"{approved_icon} Approved"
        elif request.status == "rejected":
            badge = "❌ Rejected"
        else:
            badge = "❗️ Pending"
        lines.extend(
            [
                f"{payment_method_icon_html(request.method)} "
                f"<b>{esc(request.method)}</b> · "
                f"<b>{request.amount_bdt:.2f}৳</b>",
                f"{payout_icon} <code>{esc(request.account_info)}</code>",
                f"{status_prefix} {badge} · {calendar_icon} "
                f"{esc(format_bd_datetime(request.created_at))}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


# ─────────────────────────────────────────────────────────────────────────────
# Leaderboard
# ─────────────────────────────────────────────────────────────────────────────
async def build_leaderboard_text(session: AsyncSession, telegram_id: int) -> str:
    top_users = await user_repo.get_leaderboard(session, limit=10)
    rank = await user_repo.get_user_rank(session, telegram_id)
    me = await _fresh_user(session, telegram_id)

    lines: list[str] = [
        "🏆 <b>Leaderboard — Top Earners</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
    ]
    if not top_users:
        lines.append("<i>No users on the leaderboard yet.</i>")
    else:
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        for position, member in enumerate(top_users, start=1):
            badge = medals.get(position, f"{position}.")
            name = truncate((member.full_name or "Unnamed user").strip(), 24)
            handle = (
                f" (@{esc(truncate(member.username, 20))})" if member.username else ""
            )
            lines.append(
                f"{badge} <b>{esc(name)}</b>{handle}\n"
                f"    🔢 {member.total_otps} OTPs · 💰 {format_bdt(member.total_earned_bdt)} BDT"
            )

    lines.extend(["", "━━━━━━━━━━━━━━━━━━━━"])
    if me is not None:
        rank_label = f"#{rank}" if rank else "Unranked"
        lines.extend(
            [
                f"👤 <b>Your Rank:</b> <b>{rank_label}</b>",
                f"🔢 <b>Your OTPs:</b> {me.total_otps} · "
                f"💰 <b>Earned:</b> {format_bdt(me.total_earned_bdt)} BDT",
            ]
        )
    else:
        lines.append("👤 <b>Your Rank:</b> Unranked")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Support
# ─────────────────────────────────────────────────────────────────────────────
def build_support_ticket_submitted_text(ticket_id: int) -> str:
    return (
        "✅ <b>Support Ticket Submitted!</b>\n\n"
        f"🆔 <b>Ticket ID:</b> <code>#{ticket_id}</code>\n\n"
        "Your message has been sent to our support team. We will reply to you "
        "right here in this chat as soon as possible."
    )


def build_support_admin_card(ticket: SupportTicket, user: User | None) -> str:
    if user is not None:
        handle = f" (@{user.username})" if user.username else ""
        who = f"{esc(user.full_name or 'Unnamed user')}{esc(handle)} · <code>{ticket.user_id}</code>"
    else:
        who = f"<code>{ticket.user_id}</code>"
    lines = [
        f"🆘 <b>New Support Ticket #{ticket.id}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"👤 <b>User:</b> {who}",
        f"🕒 <b>Time:</b> {esc(format_utc(ticket.created_at))}",
    ]
    media_type = getattr(ticket, "media_type", None)
    if media_type:
        size = getattr(ticket, "media_file_size", None) or 0
        file_name = getattr(ticket, "media_file_name", None) or "file"
        lines.append(
            f"📎 <b>Attachment:</b> {esc(media_type)} · "
            f"{esc(truncate(file_name, 60))} ({size / 1024:.1f} KB)"
        )
    message_text = (ticket.message_text or "").strip()
    if message_text:
        lines.extend(
            [
                "",
                f"💬 <b>Message:</b>\n"
                f"{esc(truncate(message_text, 3000))}",
            ]
        )
    return "\n".join(lines)


def build_support_reply_prompt(
    ticket: SupportTicket, target: User | None
) -> str:
    if target is not None:
        handle = f" (@{target.username})" if target.username else ""
        who = (
            f"{esc(target.full_name or 'Unnamed user')}{esc(handle)} · "
            f"<code>{target.telegram_id}</code>"
        )
    else:
        who = f"<code>{ticket.user_id}</code>"
    return (
        f"✍️ <b>Replying to Ticket #{ticket.id}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>To:</b> {who}\n\n"
        f"💬 <b>Their message:</b>\n<i>{esc(truncate(ticket.message_text, 1200))}</i>\n\n"
        "Type your reply below and send it. It will be delivered directly to "
        "the user's inbox."
    )


def build_support_reply_to_user(ticket_id: int, reply_text: str) -> str:
    return (
        f"💬 <b>Support Reply</b> · Ticket #{ticket_id}\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{esc(reply_text)}\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<i>Need more help? Press 🔴 Support in the main menu.</i>"
    )


def build_withdraw_admin_card(request: WithdrawRequest, user: User | None) -> str:
    if user is not None:
        full_name = esc(user.full_name or "Unnamed user")
        handle = f" (@{esc(user.username)})" if user.username else ""
        username = f"@{esc(user.username)}" if user.username else "—"
        who = f"{full_name}{handle}"
    else:
        username = "—"
        who = "Unnamed user"
    return (
        f"💸 <b>New Withdraw Request #{request.id}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🆔 <b>Request ID:</b> #{request.id}\n"
        f"👤 <b>User:</b> {who}\n"
        f"🪪 <b>User ID:</b> <code>{request.user_id}</code>\n"
        f"🔗 <b>Username:</b> {username}\n"
        f"🏦 <b>Method:</b> {payment_method_icon_html(request.method)} {esc(request.method)}\n"
        f"📝 <b>Account Info:</b> <code>{esc(request.account_info)}</code>\n"
        f"💵 <b>Amount:</b> <code>{format_bdt(request.amount_bdt)} BDT</code>\n"
        f"🕒 <b>Requested:</b> {esc(format_utc(request.created_at))}\n\n"
        "<i>The amount has already been deducted from the user's balance. "
        "Review and process it from the Phase 2 Admin Panel.</i>"
    )
