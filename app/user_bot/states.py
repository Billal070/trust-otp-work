"""FSM state groups for the user bot."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class WithdrawStates(StatesGroup):
    choosing_method = State()
    entering_account = State()
    entering_amount = State()


class WalletStates(StatesGroup):
    entering_address = State()


class SupportStates(StatesGroup):
    waiting_message = State()


class SupportReplyStates(StatesGroup):
    waiting_reply = State()
