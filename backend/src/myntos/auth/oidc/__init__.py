"""Federated sign-in over OpenID Connect (Google, Microsoft, BankID through a broker).

:mod:`.client` holds the protocol, :mod:`.providers` holds what differs between
providers. Nothing here knows about Myntos accounts; turning a verified
profile into a session is :mod:`myntos.domain.identity.service`'s job.
"""

from myntos.auth.oidc.apple import (
    AppleIdentityVerifier,
    get_apple_verifier,
    reset_apple_verifier,
)
from myntos.auth.oidc.client import (
    OidcClient,
    OidcError,
    OidcProfile,
    PkcePair,
    ProviderConfig,
    ProviderMisconfiguredError,
    ProviderNotConfiguredError,
    new_pkce_pair,
)
from myntos.auth.oidc.providers import configured_providers, get_oidc_client, reset_clients

__all__ = [
    "AppleIdentityVerifier",
    "OidcClient",
    "OidcError",
    "OidcProfile",
    "PkcePair",
    "ProviderConfig",
    "ProviderMisconfiguredError",
    "ProviderNotConfiguredError",
    "configured_providers",
    "get_apple_verifier",
    "get_oidc_client",
    "new_pkce_pair",
    "reset_apple_verifier",
    "reset_clients",
]
