"""Button labels, callback data and small UI constants."""

from __future__ import annotations

# Persistent reply keyboard buttons
BTN_GET_NUMBER = "🎯 𝗚𝗲𝘁 𝗡𝘂𝗺𝗯𝗲𝗿"
BTN_LIVE_TRAFFIC = "📊 𝗟𝗶𝘃𝗲 𝗧𝗿𝗮𝗳𝗳𝗶𝗰"
BTN_BALANCE = "👛 𝗕𝗮𝗹𝗮𝗻𝗰𝗲"
BTN_LEADERBOARD = "🏆 𝗟𝗲𝗮𝗱𝗲𝗿𝗯𝗼𝗮𝗿𝗱"
BTN_SUPPORT = "🔴 𝗦𝘂𝗽𝗽𝗼𝗿𝘁"
BTN_REFER = "👥 𝗥𝗲𝗳𝗲𝗿"
BTN_BONUS = "🎁 𝗕𝗼𝗻𝘂𝘀"

MENU_BUTTONS: tuple[str, ...] = (
    BTN_GET_NUMBER,
    BTN_LIVE_TRAFFIC,
    BTN_LEADERBOARD,
    BTN_BALANCE,
    BTN_REFER,
    BTN_BONUS,
    BTN_SUPPORT,
)

CB_BONUS_REFRESH = "bonus:refresh"
CB_BONUS_CLAIM_PREFIX = "bonus:claim:"  # bonus:claim:daily|weekly

# Shared inline buttons
BTN_BACK = "🔙 Back"
BTN_BACK_COUNTRY = "⏮️ BACK"
BTN_SELECT_SERVICE = "🧭 Select Service"
BTN_REFRESH = "🔄 Refresh"
BTN_CHANGE_NUMBER = "🔁 CHANGE NUMBER"
BTN_RELEASE_NUMBER = "🔓 Release Number"
BTN_COUNTRY = "🌐 COUNTRY"
BTN_VIEW_OTP = "📩 VIEW OTP"
BTN_WITHDRAW = "💸 Withdraw"
BTN_WITHDRAW_HISTORY = "📜 Withdraw History"
BTN_CANCEL = "❌ Cancel"
BTN_REPLY = "💬 Reply"

# Callback data
CB_HOME = "nav:home"
CB_SERVICES = "svc:list"
CB_SERVICE_PREFIX = "svc:"  # svc:{service_index}
CB_RANGE_PREFIX = "rng:"  # rng:{service_index}:{range_key}
CB_CHANGE_PREFIX = "chg:"  # chg:{service_index}:{range_key}
CB_CC_TOGGLE = "num:cc:toggle"
CB_COUNTRY_PREFIX = "ctry:"  # ctry:{service_index}
CB_VIEW_OTP = "otp:view"  # fallback when otp_group_url is not configured
CB_RELEASE = "rel:num"

CB_REFRESH_TRAFFIC = "refresh:traffic"
CB_REFRESH_LEADERBOARD = "refresh:leaderboard"

CB_NAV_BALANCE = "nav:balance"
CB_REFER = "ref:dashboard"
CB_SET_WALLET = "wallet:set"
CB_WALLET_SET_METHOD_PREFIX = "wallet:set:"  # wallet:set:{method_name}
CB_WALLET_HISTORY = "wallet:history"
CB_WALLET_CANCEL = "wallet:cancel"
CB_FJ_VERIFY = "fj:verify"
CB_WITHDRAW_START = "wd:start"
CB_WITHDRAW_METHOD_PREFIX = "wd:method:"  # wd:method:{bkash|nagad|binance}
CB_WITHDRAW_BACK_METHOD = "wd:back:method"
CB_WITHDRAW_BACK_ACCOUNT = "wd:back:account"
CB_WITHDRAW_CANCEL = "wd:cancel"
CB_WITHDRAW_HISTORY = "wd:history"
CB_WITHDRAW_HISTORY_REFRESH = "wd:history:refresh"

CB_SUPPORT_CANCEL = "support:cancel"
CB_SUPPORT_REPLY_PREFIX = "support_reply:"  # support_reply:{ticket_id}:{user_id}
CB_SUPPORT_REPLY_CANCEL = "support_reply:cancel"

# Max length for user-facing inline button labels.
MAX_BUTTON_TEXT = 48
