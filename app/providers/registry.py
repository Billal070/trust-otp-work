"""Provider registration and panel instantiation."""

from __future__ import annotations

import json
from collections.abc import Callable

from app.providers.base import BasePanelProvider
from app.security.crypto import decrypt_secret

PROVIDER_REGISTRY: dict[str, type[BasePanelProvider]] = {}


def register_provider(
    provider_type: str,
) -> Callable[[type[BasePanelProvider]], type[BasePanelProvider]]:
    def decorator(cls: type[BasePanelProvider]) -> type[BasePanelProvider]:
        PROVIDER_REGISTRY[provider_type] = cls
        return cls

    return decorator


def list_supported_provider_types() -> list[str]:
    return sorted(PROVIDER_REGISTRY)


def list_registered_providers(
    category: str | None = None,
) -> list[tuple[str, str, str]]:
    """Ordered ``(provider_type, display_name, default_base_url)`` tuples."""
    return [
        (
            provider_type,
            provider_cls.display_name
            or provider_type.replace("_", " ").title(),
            provider_cls.default_base_url,
        )
        for provider_type, provider_cls in PROVIDER_REGISTRY.items()
        if category is None or provider_cls.panel_category == category
    ]


def get_provider_for_panel(panel) -> BasePanelProvider:
    if not (panel.api_key_encrypted or "").strip():
        raise ValueError("API key is not configured for this panel")
    provider_cls = PROVIDER_REGISTRY.get(panel.provider_type)
    if provider_cls is None:
        raise ValueError(
            f"Unsupported panel provider type: {panel.provider_type}"
        )
    extra_config = {}
    if panel.extra_config:
        try:
            parsed = json.loads(panel.extra_config)
            extra_config = parsed if isinstance(parsed, dict) else {}
        except (TypeError, json.JSONDecodeError):
            extra_config = {}
    return provider_cls(
        panel_id=panel.id,
        name=panel.name,
        base_url=panel.base_url,
        api_key=decrypt_secret(panel.api_key_encrypted),
        extra_config=extra_config,
    )
