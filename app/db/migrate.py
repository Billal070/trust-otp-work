"""Programmatic Alembic upgrade used by the bot entrypoint on Railway."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def run_migrations(*, attempts: int = 5, delay_seconds: float = 3.0) -> None:
    """Upgrade the database to the latest revision, retrying transient errors.

    Called synchronously *before* the bot's asyncio loop starts, because
    Alembic's async environment runs its own event loop.
    """
    root_str = str(PROJECT_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_cfg.attributes["configure_logger"] = False
    alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    alembic_cfg.set_main_option("prepend_sys_path", root_str)

    last_error: Exception | None = None
    for attempt in range(1, max(1, attempts) + 1):
        try:
            command.upgrade(alembic_cfg, "head")
            logger.info("Database migrations are up to date")
            return
        except Exception as exc:  # noqa: BLE001 - retried with backoff
            last_error = exc
            if attempt >= attempts:
                break
            wait = delay_seconds * attempt
            logger.warning(
                "Migration attempt %d/%d failed (%s); retrying in %.1fs",
                attempt,
                attempts,
                exc,
                wait,
            )
            time.sleep(wait)
    assert last_error is not None
    raise last_error
