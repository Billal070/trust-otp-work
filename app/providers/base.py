"""Normalized provider DTOs and the panel adapter interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class ProviderNumber:
    phone_number: str
    range_name: str
    country: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProviderOTP:
    phone_number: str
    sms_text: str
    otp_code: str | None
    sender: str
    received_at: datetime
    external_id: str
    range_name: str = ""


@dataclass(frozen=True, slots=True)
class PollResult:
    otps: list[ProviderOTP]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class ConnectionTestResult:
    ok: bool
    message: str
    latency_ms: int | None = None


class BasePanelProvider(ABC):
    """One adapter per panel provider type (Lamix, HadiSms, ...)."""

    display_name: str = ""
    default_base_url: str = ""
    panel_category: str = "bangladesh"

    def __init__(
        self,
        *,
        panel_id: int,
        name: str,
        base_url: str,
        api_key: str,
        extra_config: dict[str, Any] | None = None,
    ) -> None:
        self.panel_id = panel_id
        self.name = name
        self.base_url = base_url
        self._api_key = api_key
        self.extra_config = extra_config or {}

    @abstractmethod
    async def test_connection(self) -> ConnectionTestResult:
        raise NotImplementedError

    @abstractmethod
    async def fetch_numbers(self) -> list[ProviderNumber]:
        raise NotImplementedError

    @abstractmethod
    async def poll_otps(self, cursor: str | None) -> PollResult:
        raise NotImplementedError

    @abstractmethod
    async def close(self) -> None:
        raise NotImplementedError
