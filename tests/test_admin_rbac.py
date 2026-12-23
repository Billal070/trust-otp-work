"""Owner/dynamic-admin RBAC, alert routing and Manage Admins flows."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from app.admin_bot.constants import (
    CB_MA_REMOVE_CONFIRM_PREFIX,
    CB_MA_REMOVE_PREFIX,
    CB_MA_TOGGLE_PREFIX,
)
from app.admin_bot.handlers import admins as admins_handler
from app.admin_bot.views import (
    build_settings_general_text,
    format_welcome_preview,
)
from app.admin_bot.keyboards.inline import (
    admin_control_keyboard,
    alert_settings_keyboard,
    manage_admins_keyboard,
    settings_general_keyboard,
)
from app.admin_bot.constants import BTN_BROADCAST, BTN_NUMBERS, BTN_SUPPORT_TICKETS
from app.services import admin_rbac, settings_service
from app.services.settings_service import BotSettings
from tests.admin_helpers import sqlite_factory
from tests.helpers import FakeBot, FakeState, make_callback, make_editable_message, make_message


def _settings(**overrides) -> BotSettings:
    base = BotSettings(
        otp_reward_bdt=Decimal("2"),
        min_withdraw_bdt=Decimal("50"),
        welcome_message="w",
        otp_group_id=None,
        maintenance_mode=False,
        credit_on_pending=True,
        enabled_services=("Facebook",),
        admin_ids=(111, 222),
    )
    return replace(base, **overrides)


def test_scope_guard_references_only_existing_constants() -> None:
    import ast
    from pathlib import Path

    from app.admin_bot import constants

    path = Path(__file__).resolve().parents[1] / "app" / "admin_bot" / "scope_guard.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    missing: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "c"
            and not hasattr(constants, node.attr)
        ):
            missing.append(node.attr)
    assert missing == []


@pytest.mark.asyncio
async def test_every_callback_constant_is_scope_guard_safe(app_settings) -> None:
    from app.admin_bot import constants
    from app.admin_bot.scope_guard import ScopeGuardMiddleware, scope_for_callback

    values = sorted(
        {
            value
            for name, value in vars(constants).items()
            if name.startswith("CB_") and isinstance(value, str)
        }
    )
    payloads = values + [
        f"{value}:123" for value in values
    ] + [f"{value}_test" for value in values] + ["unknown:xyz", ""]

    # Pure classifier must never raise.
    for payload in payloads:
        scope_for_callback(payload)

    owner = app_settings.admin_ids[0]
    roles = {
        owner: _settings(),
        owner + 1000: _settings(
            dynamic_admins={
                str(owner + 1000): {
                    "label": "Super",
                    "scopes": [],
                    "is_superadmin": True,
                    "added_by": owner,
                    "added_at": "",
                }
            }
        ),
        owner + 2000: _settings(
            dynamic_admins={
                str(owner + 2000): {
                    "label": "Support",
                    "scopes": ["support"],
                    "is_superadmin": False,
                    "added_by": owner,
                    "added_at": "",
                }
            }
        ),
    }
    middleware = ScopeGuardMiddleware(app_settings)
    for user_id, settings in roles.items():
        for payload in payloads[: len(values) + 1] + ["unknown:xyz"]:
            called = False

            async def handler(event, data):
                nonlocal called
                called = True

            msg, _ = make_editable_message(chat_id=user_id)
            callback, _ = make_callback(payload, user_id=user_id, message=msg)
            await middleware(handler, callback, {"settings": settings})
            assert called in (True, False)  # reached without an exception


def test_scope_matrix_and_owner_protection(app_settings) -> None:
    settings = _settings(
        dynamic_admins={
            "999": {
                "label": "Support",
                "scopes": ["support"],
                "is_superadmin": False,
                "added_by": 111,
                "added_at": "",
            },
            "888": {
                "label": "Super",
                "scopes": [],
                "is_superadmin": True,
                "added_by": 111,
                "added_at": "",
            },
        }
    )
    owner = app_settings.admin_ids[0]
    assert admin_rbac.is_owner(app_settings, owner)
    assert admin_rbac.has_scope(app_settings, settings, owner, "manage_admins")
    assert not admin_rbac.has_scope(app_settings, settings, 888, "manage_admins")
    assert not admin_rbac.has_scope(app_settings, settings, 999, "manage_admins")
    assert admin_rbac.has_scope(app_settings, settings, 888, "general")
    assert not admin_rbac.has_scope(app_settings, settings, 999, "general")
    assert admin_rbac.has_scope(app_settings, settings, 999, "support")
    assert not admin_rbac.has_scope(app_settings, settings, 999, "numbers")
    assert admin_rbac.has_scope(app_settings, settings, 999, "general") is False


def test_scoped_home_labels(app_settings) -> None:
    from app.admin_bot.handlers.menu import _allowed_reply_labels

    support_only = _settings(
        dynamic_admins={
            "999": {
                "label": "",
                "scopes": ["support"],
                "is_superadmin": False,
                "added_by": 111,
                "added_at": "",
            }
        }
    )
    assert _allowed_reply_labels(app_settings, support_only, 999) == {
        BTN_SUPPORT_TICKETS
    }
    numbers_only = replace(
        support_only,
        dynamic_admins={
            "999": {
                **support_only.dynamic_admins["999"],
                "scopes": ["numbers"],
            }
        },
    )
    assert _allowed_reply_labels(app_settings, numbers_only, 999) == {
        BTN_NUMBERS
    }
    superadmin = replace(
        support_only,
        dynamic_admins={
            "998": {
                "label": "",
                "scopes": [],
                "is_superadmin": True,
                "added_by": 111,
                "added_at": "",
            }
        },
    )
    assert BTN_BROADCAST in _allowed_reply_labels(app_settings, superadmin, 998)


def test_alert_routing_and_zero_loss_fallback(app_settings) -> None:
    settings = _settings(
        dynamic_admins={
            "999": {
                "label": "WD",
                "scopes": ["withdrawals"],
                "is_superadmin": False,
                "added_by": 111,
                "added_at": "",
            },
            "888": {
                "label": "Super",
                "scopes": [],
                "is_superadmin": True,
                "added_by": 111,
                "added_at": "",
            },
        },
        owner_alert_prefs={"111": {"withdrawals": False}},
    )
    assert admin_rbac.resolve_alert_recipients(
        app_settings, settings, "withdrawals"
    ) == [999, 888, 222]

    no_admins = replace(
        settings,
        dynamic_admins={},
        owner_alert_prefs={
            "111": {"withdrawals": False},
            "222": {"withdrawals": False},
        },
    )
    assert admin_rbac.resolve_alert_recipients(
        app_settings, no_admins, "withdrawals"
    ) == list(app_settings.admin_ids)


@pytest.mark.asyncio
async def test_blocked_recipient_does_not_stop_others(app_settings) -> None:
    settings = _settings(
        dynamic_admins={
            "999": {
                "label": "",
                "scopes": ["support"],
                "is_superadmin": False,
                "added_by": 111,
                "added_at": "",
            }
        }
    )

    class Bot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, **kwargs):
            if chat_id == 999:
                raise RuntimeError("blocked")
            self.sent.append(chat_id)

    bot = Bot()
    delivered = await admin_rbac.notify_admins_for_scope(
        bot, app_settings, settings, "support", "hello"
    )
    assert 999 not in delivered
    assert delivered == list(app_settings.admin_ids)


def test_bot_general_preview_is_clean_and_manage_admins_emojis(
    app_settings,
) -> None:
    from app.emojis import PREMIUM_EMOJI_MAP

    raw = (
        'Hello <tg-emoji emoji-id="123">👋</tg-emoji> <b>world</b>'
        + " X" * 100
    )
    preview = format_welcome_preview(raw)
    assert "<tg-emoji" not in preview
    assert "</tg-em" not in preview
    assert "👋" in preview and "world" in preview
    assert "\n" not in preview
    assert preview.endswith("…")
    assert len(preview) <= 90

    general = build_settings_general_text(_settings())
    assert "Lamix Number Source" not in general
    assert "Welcome Message" in general

    settings = _settings(
        dynamic_admins={
            "888": {
                "label": "Super",
                "scopes": [],
                "is_superadmin": True,
                "added_by": 111,
                "added_at": "",
            }
        }
    )
    assert "5217822164362739968" in admins_handler._overview_text(
        app_settings, settings
    )
    assert "5217822164362739968" in admins_handler._control_text(
        "888", settings.dynamic_admins["888"]
    )

    manage = manage_admins_keyboard(settings.dynamic_admins)
    alert_button = next(
        button
        for row in manage.inline_keyboard
        for button in row
        if button.text == "My Alert Settings"
    )
    assert alert_button.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["🔔"]


def test_bot_general_grid_owner_only_manage_admins() -> None:
    settings = _settings()
    owner_markup = settings_general_keyboard(settings, is_owner=True)
    labels_owner = [
        button.text
        for row in owner_markup.inline_keyboard
        for button in row
    ]
    assert any("Manage Admins" in label for label in labels_owner)
    assert all(len(row) <= 2 for row in owner_markup.inline_keyboard)
    assert all(
        button.style in {"primary", "success", "danger"}
        for row in owner_markup.inline_keyboard
        for button in row
    )
    normal_markup = settings_general_keyboard(settings, is_owner=False)
    labels_normal = [
        button.text
        for row in normal_markup.inline_keyboard
        for button in row
    ]
    assert all("Manage Admins" not in label for label in labels_normal)

    manage = manage_admins_keyboard({"999": {"label": "A", "scopes": ["support"]}})
    control = admin_control_keyboard(
        999, {"label": "A", "scopes": ["support"], "is_superadmin": False}
    )
    alerts = alert_settings_keyboard({"support": True, "numbers": False, "withdrawals": True})
    for markup in (manage, control, alerts):
        assert all(
            button.style in {"primary", "success", "danger"}
            for row in markup.inline_keyboard
            for button in row
        )


@pytest.mark.asyncio
async def test_manage_admins_add_toggle_remove_and_owner_protection(
    app_settings,
) -> None:
    owner = app_settings.admin_ids[0]
    async with sqlite_factory() as factory:
        async with factory() as session:
            settings = await settings_service.load_settings(session, app_settings)
            bot = FakeBot()
            state = FakeState()
            add_msg, _ = make_message("999 New Admin", user_id=owner)
            await admins_handler.add_admin_id_input(
                add_msg,
                state=state,
                session=session,
                settings=settings,
                app_settings=app_settings,
                bot=bot,
            )
            loaded = await settings_service.load_settings(session, app_settings)
            assert loaded.dynamic_admins["999"]["label"] == "New Admin"

            toggle_msg, _ = make_editable_message(chat_id=owner)
            toggle_cb, _ = make_callback(
                f"{CB_MA_TOGGLE_PREFIX}999:support",
                user_id=owner,
                message=toggle_msg,
            )
            await admins_handler.cb_toggle_admin_scope(
                toggle_cb,
                settings=loaded,
                app_settings=app_settings,
                session=session,
            )
            loaded = await settings_service.load_settings(session, app_settings)
            assert loaded.dynamic_admins["999"]["scopes"] == ["support"]

            # Forged removal of an Owner is rejected.
            owner_msg, _ = make_editable_message(chat_id=owner)
            owner_cb, owner_answered = make_callback(
                f"{CB_MA_REMOVE_PREFIX}{owner}",
                user_id=owner,
                message=owner_msg,
            )
            await admins_handler.cb_remove_admin(
                owner_cb, settings=loaded, app_settings=app_settings
            )
            assert "protected" in owner_answered[-1]["text"].lower()

            remove_msg, _ = make_editable_message(chat_id=owner)
            remove_cb, _ = make_callback(
                f"{CB_MA_REMOVE_CONFIRM_PREFIX}999",
                user_id=owner,
                message=remove_msg,
            )
            await admins_handler.cb_remove_admin_confirm(
                remove_cb,
                settings=loaded,
                app_settings=app_settings,
                session=session,
                bot=bot,
            )
            loaded = await settings_service.load_settings(session, app_settings)
            assert "999" not in loaded.dynamic_admins
