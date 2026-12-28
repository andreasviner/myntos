"""Pydantic request and response schemas for OAuth 2.1, Remote MCP, and Sandboxes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class OAuthAuthorizeClientInfoResponse(BaseModel):
    """Verified OAuth 2.1 client metadata shown on ``/oauth-godkjenn/`` before consent."""

    client_id: str
    client_name: str
    redirect_uri: str
    issuer: str


class OAuthMetadataResponse(BaseModel):
    """RFC 8414 OAuth 2.1 Authorization Server Metadata document."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    revocation_endpoint: str
    mcp_endpoint: str
    response_types_supported: list[str]
    response_modes_supported: list[str]
    grant_types_supported: list[str]
    code_challenge_methods_supported: list[str]
    token_endpoint_auth_methods_supported: list[str]
    scopes_supported: list[str]
    authorization_response_iss_parameter_supported: bool = True


class OAuthProtectedResourceMetadataResponse(BaseModel):
    """RFC 9728 OAuth 2.0 Protected Resource Metadata for Remote MCP discovery."""

    resource: str
    authorization_servers: list[str]
    bearer_methods_supported: list[str]
    scopes_supported: list[str]
    resource_name: str
    resource_documentation: str


class DynamicOAuthClientRegistrationRequest(BaseModel):
    """RFC 7591 Dynamic Client Registration request for public OAuth 2.1 + PKCE clients."""

    model_config = ConfigDict(extra="ignore")

    client_name: str | None = Field(default=None, max_length=120)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    grant_types: list[str] | None = Field(default=None, max_length=16)
    response_types: list[str] | None = Field(default=None, max_length=16)
    token_endpoint_auth_method: str | None = Field(default=None, max_length=64)


class DynamicOAuthClientRegistrationResponse(BaseModel):
    """RFC 7591 §3.2.1 Dynamic Client Registration response for a public PKCE client."""

    client_id: str
    client_name: str
    redirect_uris: list[str]
    grant_types: list[str]
    response_types: list[str]
    token_endpoint_auth_method: Literal["none"] = "none"  # noqa: S105 - OAuth method name
    client_id_issued_at: int


class CreateOAuthClientRequest(BaseModel):
    """Register a public OAuth 2.1 + PKCE client."""

    name: str = Field(min_length=1, max_length=120)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)


class OAuthClientResponse(BaseModel):
    """Registered OAuth 2.1 public client."""

    client_id: str
    name: str
    redirect_uris: list[str]
    created_at: datetime


class OAuthAuthorizeRequest(BaseModel):
    """Human consent submission from ``/oauth-godkjenn/`` to mint an authorization code."""

    client_id: str = Field(min_length=1, max_length=64)
    company_id: int = Field(ge=1)
    redirect_uri: str = Field(min_length=1, max_length=512)
    scopes: list[str] = Field(default_factory=lambda: ["read"], max_length=16)
    approval_scopes: list[str] = Field(default_factory=list, max_length=16)
    code_challenge: str = Field(min_length=43, max_length=128)
    code_challenge_method: Literal["S256"] = "S256"
    # AI hosts such as ChatGPT encode signed JSON in OAuth ``state`` (often >512 chars).
    state: str | None = Field(default=None, max_length=4096)
    resource: str | None = Field(default=None, max_length=512)


class OAuthAuthorizeResponse(BaseModel):
    """Single-use authorization code returned to the consent page for client redirection."""

    code: str
    redirect_uri: str
    state: str | None
    issuer: str
    company_id: int
    scopes: list[str]
    approval_scopes: list[str]
    expires_at: datetime


class OAuthTokenRequest(BaseModel):
    """OAuth 2.1 token exchange (authorization_code + PKCE S256) or refresh_token rotation."""

    model_config = ConfigDict(extra="ignore")

    grant_type: Literal["authorization_code", "refresh_token"]
    client_id: str | None = Field(default=None, max_length=64)
    code: str | None = Field(default=None, max_length=256)
    redirect_uri: str | None = Field(default=None, max_length=512)
    code_verifier: str | None = Field(default=None, max_length=128)
    refresh_token: str | None = Field(default=None, max_length=256)
    resource: str | None = Field(default=None, max_length=512)


class OAuthTokenResponse(BaseModel):
    """OAuth 2.1 token response backed by a rotating AgentKey chain."""

    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - OAuth scheme name, not a secret
    expires_in: int
    refresh_token: str
    refresh_token_expires_in: int
    scope: str
    approval_scope: str
    company_id: int
    company_name: str


class CreateSandboxRequest(BaseModel):
    """Create a synthetic Norwegian developer sandbox company."""

    name: str | None = Field(default=None, max_length=200)
    template: Literal["as_demo"] = "as_demo"


class SandboxCompanyResponse(BaseModel):
    """Isolated developer sandbox company summary."""

    company_id: int
    name: str
    orgnr: str | None
    template: str
    agent_access_enabled: bool
    created_at: datetime
    last_reset_at: datetime | None
