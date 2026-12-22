"""Panel provider plugin architecture."""

from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
    ProviderNumber,
    ProviderOTP,
)
from app.providers.registry import (
    PROVIDER_REGISTRY,
    get_provider_for_panel,
    list_supported_provider_types,
    register_provider,
)

# Import adapters so their decorators run on package import.
from app.providers import lamix as _lamix  # noqa: F401,E402
from app.providers import unixsms as _unixsms  # noqa: F401,E402
from app.providers import pscall as _pscall  # noqa: F401,E402
from app.providers import hadisms as _hadisms  # noqa: F401,E402

__all__ = [
    "BasePanelProvider",
    "ConnectionTestResult",
    "PROVIDER_REGISTRY",
    "PollResult",
    "ProviderNumber",
    "ProviderOTP",
    "get_provider_for_panel",
    "list_supported_provider_types",
    "register_provider",
]
