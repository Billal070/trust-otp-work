"""FSM state groups for the admin bot."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class NumberUploadStates(StatesGroup):
    waiting_range = State()
    waiting_numbers = State()
    waiting_range_label = State()


class AdminUserStates(StatesGroup):
    waiting_search = State()
    adding_balance = State()
    cutting_balance = State()


class AdminSettingsStates(StatesGroup):
    entering_otp_reward = State()
    entering_min_withdraw = State()
    entering_service_name = State()
    entering_welcome = State()
    entering_group_id = State()
    entering_numbers_per_allocation = State()
    entering_otp_group_url = State()


class AdminSupportReplyStates(StatesGroup):
    waiting_reply = State()


class AdminBroadcastStates(StatesGroup):
    waiting_message = State()
    preview = State()


class AdminAuditStates(StatesGroup):
    editing_number = State()
    editing_otp = State()
    editing_target = State()
    editing_country = State()
