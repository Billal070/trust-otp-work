"""FSM state groups for the admin bot."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class NumberUploadStates(StatesGroup):
    waiting_range = State()
    waiting_numbers = State()
    waiting_range_label = State()
    waiting_rate = State()


class AdminUserStates(StatesGroup):
    waiting_search = State()
    adding_balance = State()
    cutting_balance = State()
    entering_cut_note = State()
    messaging_user = State()


class AdminSettingsStates(StatesGroup):
    entering_otp_reward = State()
    entering_min_withdraw = State()
    entering_service_name = State()
    entering_welcome = State()
    entering_group_id = State()
    entering_numbers_per_allocation = State()
    entering_otp_group_url = State()
    entering_number_cooldown = State()
    entering_bonus_value = State()


class AdminWithdrawStates(StatesGroup):
    waiting_search = State()
    entering_trx = State()
    entering_reject_reason = State()
    entering_method_name = State()


class AdminRBACStates(StatesGroup):
    waiting_admin_id = State()


class AdminBackupStates(StatesGroup):
    waiting_file = State()


class FileUploadStates(StatesGroup):
    choosing_panel = State()
    choosing_service = State()
    entering_range = State()
    waiting_numbers = State()


class AdminPanelStates(StatesGroup):
    setting_key = State()


class AdminForceJoinStates(StatesGroup):
    adding_title = State()
    adding_chat_id = State()
    adding_invite_url = State()
    editing_title = State()
    editing_chat_id = State()
    editing_invite_url = State()


class AdminSupportReplyStates(StatesGroup):
    waiting_reply = State()


class AdminBroadcastStates(StatesGroup):
    waiting_message = State()
    waiting_button_choice = State()
    waiting_button_text = State()
    preview = State()


class AdminAuditStates(StatesGroup):
    editing_number = State()
    editing_otp = State()
    editing_target = State()
    editing_country = State()
