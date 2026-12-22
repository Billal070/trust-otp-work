"""Lightweight Fernet encryption for panel API keys."""

from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

logger = logging.getLogger(__name__)

_FERNET: Fernet | None = None
_WARNED = False


def _derive_key(secret: str) -> bytes:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def get_fernet() -> Fernet:
    global _FERNET, _WARNED
    if _FERNET is not None:
        return _FERNET
    settings = get_settings()
    secret = (settings.panel_encryption_key or "").strip()
    if secret:
        _FERNET = Fernet(_derive_key(secret))
    else:
        if not _WARNED:
            logger.warning(
                "PANEL_ENCRYPTION_KEY is not set; deriving a panel key from "
                "the bot token. Set PANEL_ENCRYPTION_KEY before rotating "
                "secrets."
            )
            _WARNED = True
        _FERNET = Fernet(_derive_key(settings.user_bot_token))
    return _FERNET


def reset_key_cache() -> None:
    """Test helper: force re-reading PANEL_ENCRYPTION_KEY."""
    global _FERNET
    _FERNET = None


def encrypt_secret(plaintext: str) -> str:
    return get_fernet().encrypt((plaintext or "").encode("utf-8")).decode()


def decrypt_secret(ciphertext: str) -> str:
    try:
        return (
            get_fernet().decrypt((ciphertext or "").encode("utf-8")).decode()
        )
    except InvalidToken as exc:
        raise ValueError("Invalid encrypted panel secret") from exc
