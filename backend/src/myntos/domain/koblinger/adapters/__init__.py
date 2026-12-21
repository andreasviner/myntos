"""Pluggable provider registry for third-party webshop, payment, and POS connectors.

Adding a new third-party integration requires only two steps:
1. Create a new adapter subclassing :class:`BaseConnectorAdapter` in this package.
2. Add an instance to :data:`_ALL_ADAPTERS` below.

The catalog endpoint (``GET /api/v1/companies/{company_id}/koblinger/katalog``)
and the frontend setup dialog render dynamically from this registry.
"""

from __future__ import annotations

from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
    ConnectorManifest,
    FieldOption,
)
from myntos.domain.koblinger.adapters.generic_webhook import GenericWebhookAdapter
from myntos.domain.koblinger.adapters.klarna import KlarnaAdapter
from myntos.domain.koblinger.adapters.shopify import ShopifyAdapter
from myntos.domain.koblinger.adapters.stripe import StripeAdapter
from myntos.domain.koblinger.adapters.sumup import SumUpAdapter
from myntos.domain.koblinger.adapters.vipps import VippsAdapter
from myntos.domain.koblinger.adapters.woocommerce import WooCommerceAdapter
from myntos.domain.koblinger.adapters.zettle import ZettleAdapter
from myntos.domain.koblinger.errors import UnknownConnectorProviderError

_ALL_ADAPTERS: tuple[BaseConnectorAdapter, ...] = (
    ShopifyAdapter(),
    WooCommerceAdapter(),
    StripeAdapter(),
    VippsAdapter(),
    KlarnaAdapter(),
    ZettleAdapter(),
    SumUpAdapter(),
    GenericWebhookAdapter(),
)

ADAPTERS_BY_SLUG: dict[str, BaseConnectorAdapter] = {
    adapter.manifest.slug: adapter for adapter in _ALL_ADAPTERS
}


def list_adapters() -> tuple[BaseConnectorAdapter, ...]:
    """Return every registered third-party connector adapter in display order."""
    return _ALL_ADAPTERS


def get_adapter(slug: str) -> BaseConnectorAdapter:
    """Resolve one registered adapter by slug or raise :class:`UnknownConnectorProviderError`."""
    cleaned = slug.strip().lower()
    adapter = ADAPTERS_BY_SLUG.get(cleaned)
    if adapter is None:
        raise UnknownConnectorProviderError(f"ukjent tredjepartstilkobling: {slug!r}")
    return adapter


__all__ = [
    "ADAPTERS_BY_SLUG",
    "BaseConnectorAdapter",
    "ConnectionTestResult",
    "ConnectorFieldSpec",
    "ConnectorManifest",
    "FieldOption",
    "GenericWebhookAdapter",
    "KlarnaAdapter",
    "ShopifyAdapter",
    "StripeAdapter",
    "SumUpAdapter",
    "VippsAdapter",
    "WooCommerceAdapter",
    "ZettleAdapter",
    "get_adapter",
    "list_adapters",
]
