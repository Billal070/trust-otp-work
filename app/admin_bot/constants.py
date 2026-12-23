"""Admin bot reply-button labels and callback-data constants."""

from __future__ import annotations

# Persistent reply keyboard buttons (exact layout required).
BTN_DASHBOARD = "📊 Dashboard"
BTN_NUMBERS = "📱 Numbers & Sync"
BTN_WITHDRAWS = "💸 Withdraws"
BTN_USERS = "👥 Users"
BTN_SETTINGS = "⚙️ Settings"
BTN_BROADCAST = "📢 Broadcast"
BTN_SUPPORT_TICKETS = "💬 Support Tickets"
BTN_AUDIT = "🧪 Audit"

ADMIN_MENU_ROWS: tuple[tuple[str, ...], ...] = (
    (BTN_DASHBOARD, BTN_NUMBERS),
    (BTN_WITHDRAWS, BTN_USERS),
    (BTN_SETTINGS, BTN_BROADCAST),
    (BTN_SUPPORT_TICKETS, BTN_AUDIT),
)

# Shared labels
BTN_BACK = "🔙 Back"
BTN_CANCEL = "❌ Cancel"
BTN_REPLY = "💬 Reply"
BTN_REFRESH = "🔄 Refresh"

# Navigation / shared callbacks
CB_ADMIN_HOME = "adm:home"
CB_CANCEL = "adm:cancel"

# Dashboard
CB_DASHBOARD = "adm:dashboard"
CB_DASH_REFRESH = "adm:dash:refresh"

# Numbers & sync
CB_NUMBERS = "adm:numbers"
CB_SYNC_NOW = "adm:sync:now"
CB_SOURCE_TOGGLE = "adm:source:toggle"
CB_UPLOAD = "adm:upload"
CB_FILES = "adm:files"
CB_FILES_UPLOAD = "adm:files:up"
CB_FILES_VIEW_PREFIX = "adm:files:v:"  # + file_id
CB_FILES_SERVICE_PREFIX = "adm:files:s:"  # + file_id
CB_FILES_SERVICE_SET_PREFIX = "adm:files:ss:"  # + file_id:index|none
CB_FILES_EXPORT_PREFIX = "adm:files:x:"  # + file_id
CB_FILES_DELETE_PREFIX = "adm:files:d:"  # + file_id
CB_FILES_DELETE_CONFIRM_PREFIX = "adm:files:dk:"  # + file_id
CB_FILES_CLEAR_LEGACY = "adm:files:clear"
CB_FILES_CLEAR_CONFIRM = "adm:files:clearon"
CB_FILES_PANEL_PREFIX = "adm:files:p:"  # + panel_id|none
CB_FILES_UPLOAD_SVC_PREFIX = "adm:files:usvc:"  # + index|none
CB_UPLOAD_SERVICE_PREFIX = "adm:up:svc:"  # + index | "all"
CB_UPLOAD_ALL = "adm:up:svc:all"
CB_RANGES = "adm:ranges"
CB_RANGES_PAGE_PREFIX = "adm:rng:page:"  # + page index
CB_RANGES_FILTER_PREFIX = "adm:rng:f:"  # + panel id | all
CB_RANGE_DETAIL_PREFIX = "adm:rng:view:"  # + range_key
CB_RANGE_DELETE_PREFIX = "adm:rng:del:"  # + range_key
CB_RANGE_CONFIRM_PREFIX = "adm:rng:ok:"  # + range_key
CB_RANGE_LABEL_PREFIX = "adm_edit_range_label:"  # + range_key
CB_RANGE_SERVICE_PREFIX = "adm:rng:svc:"  # + range_key (open assign menu)
CB_RANGE_SERVICE_SET_PREFIX = "adm:rng:svcset:"  # + range_key:service_index|none
CB_RANGE_RATE_PREFIX = "adm:rng:rate:"  # + range_key (open rate FSM)
CB_RANGE_RATE_RESET_PREFIX = "adm:rng:ratereset:"  # + range_key

# Withdraws (exact callback prefixes required)
CB_WITHDRAW_LIST = "adm:withdraws"
CB_WITHDRAW_PAGE_PREFIX = "adm:wd:page:"  # + status:page
CB_WD_TAB_PREFIX = "adm:wd:tab:"  # + pending|approved|rejected
CB_WD_VIEW_PREFIX = "adm:wd:view:"  # + request_id
CB_WD_SEARCH = "adm:wd:search"
CB_WD_PAUSE = "adm:wd:pause"
CB_WD_METHODS = "adm:wd:methods"
CB_WD_METHOD_TOGGLE_PREFIX = "adm:wd:meth:toggle:"  # + index
CB_WD_METHOD_DELETE_PREFIX = "adm:wd:meth:del:"  # + index
CB_WD_METHOD_ADD = "adm:wd:meth:add"
CB_WD_ADMIN_APPROVE_PREFIX = "adm:wd:approve:"  # + request_id
CB_WD_ADMIN_APPROVE_TRX_PREFIX = "adm:wd:approve_trx:"  # + request_id
CB_WD_ADMIN_REJECT_PREFIX = "adm:wd:reject:"  # + request_id
CB_WD_REASON_PREFIX = "adm:wd:reason:"  # + request_id:preset
CB_WD_APPROVE_PREFIX = "wd_approve:"  # wd_approve:{request_id}
CB_WD_REJECT_PREFIX = "wd_reject:"  # wd_reject:{request_id}

# Support tickets
CB_SUPPORT_LIST = "adm:support"
CB_SUPPORT_PAGE_PREFIX = "adm:sup:page:"  # + page index
CB_SUPPORT_REPLY_PREFIX = "adm_support_reply:"  # adm_support_reply:{ticket_id}:{user_id}
CB_SUPPORT_REPLY_CANCEL = "adm_support_cancel"
CB_SUPPORT_CLOSE_PREFIX = "support_close:"  # + ticket_id

# Users
CB_USERS_SEARCH = "adm:usr:search"
CB_USERS_DIR = "adm:usr:dir"
CB_USERS_PAGE_PREFIX = "adm:usr:page:"  # + page
CB_USERS_EXPORT = "adm:usr:export"
CB_USERS_OPEN_PREFIX = "adm:usr:open:"  # + page:telegram_id
CB_USERS_WITHDRAW_HISTORY_PREFIX = "adm:usr:wdh:"  # + telegram_id:page
CB_USERS_MESSAGE_PREFIX = "adm:usr:msg:"  # + telegram_id
CB_USERS_BAN_CONFIRM_PREFIX = "adm:usr:banok:"  # + telegram_id
CB_USERS_PAGE_NOOP = "adm:usr:noop"
CB_USER_VIEW_PREFIX = "adm:usr:view:"  # + telegram_id
CB_USER_ADD_PREFIX = "adm:usr:add:"  # + telegram_id
CB_USER_CUT_PREFIX = "adm:usr:cut:"  # + telegram_id
CB_USER_BAN_PREFIX = "adm:usr:ban:"  # + telegram_id (toggles)
CB_USER_RELEASE_PREFIX = "adm:usr:release:"  # + telegram_id

# Settings
CB_SETTINGS = "adm:settings"
CB_RAW_SETTINGS = "adm:set:raw"
CB_SETTINGS_ECONOMY = "adm:set:cat:economy"
CB_SETTINGS_ALLOCATION = "adm:set:cat:allocation"
CB_SETTINGS_GENERAL = "adm:set:cat:general"
CB_SET_REWARD = "adm:set:reward"
CB_SET_MIN_WITHDRAW = "adm:set:minwd"
CB_SET_SERVICES = "adm:set:svc"
CB_SET_SERVICE_ADD = "adm:set:svc:add"
CB_SET_SERVICE_DELETE_PREFIX = "adm:set:svc:del:"  # + index
CB_SET_WELCOME = "adm:set:welcome"
CB_SET_GROUP = "adm:set:group"
CB_SET_NUMBERS_PER_ALLOC = "adm:set:npalloc"
CB_SET_OTP_GROUP_URL = "adm:set:groupurl"
CB_SET_NUMBER_COOLDOWN = "adm:set:cooldown"
CB_BONUS_SETTINGS = "adm:bonus"
CB_BONUS_EDIT_PREFIX = "adm:bonus:edit:"  # daily_target|daily_reward|...
CB_BONUS_TOGGLE_PREFIX = "adm:bonus:toggle:"  # daily|weekly
CB_TOGGLE_CREDIT = "adm:set:toggle:credit"
CB_TOGGLE_MAINTENANCE = "adm:set:toggle:maint"

# Force Join management
CB_FORCE_JOIN = "adm:fj"
CB_FJ_ADD = "adm:fj:add"
CB_FJ_VIEW_PREFIX = "adm:fj:view:"  # + channel id
CB_FJ_EDIT_TITLE_PREFIX = "adm:fj:et:"  # + channel id
CB_FJ_EDIT_CHAT_PREFIX = "adm:fj:ec:"  # + channel id
CB_FJ_EDIT_URL_PREFIX = "adm:fj:eu:"  # + channel id
CB_FJ_TOGGLE_PREFIX = "adm:fj:t:"  # + channel id
CB_FJ_DELETE_PREFIX = "adm:fj:d:"  # + channel id
CB_FJ_DELETE_CONFIRM_PREFIX = "adm:fj:dk:"  # + channel id
CB_FJ_BACK = "adm:fj:back"

# Manage Admins (Owner only)
CB_MANAGE_ADMINS = "adm:ma"
CB_MA_ADD = "adm:ma:add"
CB_MA_ALERTS = "adm:ma:alerts"
CB_MA_VIEW_PREFIX = "adm:ma:view:"  # + admin telegram id
CB_MA_TOGGLE_PREFIX = "adm:ma:tg:"  # + id:scope|super
CB_MA_REMOVE_PREFIX = "adm:ma:rm:"  # + id
CB_MA_REMOVE_CONFIRM_PREFIX = "adm:ma:rmok:"  # + id
CB_MA_ALERT_TOGGLE_PREFIX = "adm:ma:al:"  # + scope

# Owner-only Backup & Restore
CB_BACKUP = "adm:backup"
CB_BACKUP_NOW = "adm:backup:now"
CB_BACKUP_RESTORE = "adm:backup:restore"
CB_BACKUP_AUTO_TOGGLE = "adm:backup:auto"
CB_BACKUP_CONFIRM = "adm:backup:confirm"
CB_BACKUP_CANCEL = "adm:backup:cancel"

# Multi-panel management
CB_PANELS = "adm:panels"
CB_PANELS_BD = "adm:panels:bd"
CB_PANELS_AUTO = "adm:panels:auto"
CB_PANEL_ADD = "adm:panel:add"
CB_PANEL_SYNC_ALL = "adm:panel:syncall"
CB_PANEL_CONTROL_PREFIX = "adm:panel:ctl:"  # + provider_type
CB_PANEL_KEY_PREFIX = "adm:panel:key:"  # + provider_type
CB_PANEL_REMOVE_PREFIX = "adm:panel:rm:"  # + provider_type
CB_PANEL_REMOVE_CONFIRM_PREFIX = "adm:panel:rmok:"  # + provider_type
CB_PANEL_FILTER_PREFIX = "adm:panel:filter:"  # + provider_type
CB_PANEL_NEW_PROVIDER_PREFIX = "adm:panel:new:"  # + provider_type
CB_PANEL_VIEW_PREFIX = "adm:panel:view:"  # + panel id
CB_PANEL_TOGGLE_PREFIX = "adm:panel:t:"  # + panel id
CB_PANEL_TEST_PREFIX = "adm:panel:test:"  # + panel id
CB_PANEL_SYNC_PREFIX = "adm:panel:sync:"  # + panel id
CB_PANEL_EDIT_URL_PREFIX = "adm:panel:eu:"  # + panel id
CB_PANEL_EDIT_KEY_PREFIX = "adm:panel:ek:"  # + panel id
CB_PANEL_DELETE_PREFIX = "adm:panel:d:"  # + panel id
CB_PANEL_DELETE_CONFIRM_PREFIX = "adm:panel:dk:"  # + panel id

# Audit (end-to-end OTP test tool)
CB_AUDIT_EDIT_NUMBER = "adm:audit:num"
CB_AUDIT_EDIT_OTP = "adm:audit:otp"
CB_AUDIT_EDIT_TARGET = "adm:audit:user"
CB_AUDIT_EDIT_COUNTRY = "adm:audit:country"
CB_AUDIT_TOGGLE_CREDIT = "adm:audit:credit"
CB_AUDIT_SEND_BOTH = "adm:audit:send:both"
CB_AUDIT_SEND_INBOX = "adm:audit:send:inbox"
CB_AUDIT_SEND_GROUP = "adm:audit:send:group"
CB_AUDIT_CANCEL = "adm:audit:cancel"
CB_AUDIT_BACK = "adm:audit:back"

# Broadcast
CB_BROADCAST_START = "adm:bc:start"
CB_BROADCAST_SEND = "adm:bc:send"
CB_BROADCAST_CANCEL = "adm:bc:cancel"
CB_BROADCAST_ADD_BUTTON = "adm:bc:btn"
CB_BROADCAST_SKIP_BUTTON = "adm:bc:skip"
CB_BROADCAST_STOP = "adm:bc:stop"
CB_BROADCAST_AUDIENCE_ALL = "adm:bc:aud:all"
CB_BROADCAST_AUDIENCE_ACTIVE = "adm:bc:aud:active"

MAX_BUTTON_TEXT = 48
