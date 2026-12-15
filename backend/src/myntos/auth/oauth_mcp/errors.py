"""Domain errors for OAuth 2.1, Remote MCP, and Developer Sandbox operations."""

from __future__ import annotations


class OAuthMcpError(Exception):
    """Base error for OAuth 2.1, Remote MCP, and Sandbox operations."""


class OAuthClientNotFoundError(OAuthMcpError):
    """No active OAuth client with that client_id was found."""


class InvalidOAuthRequestError(OAuthMcpError):
    """OAuth 2.1 request parameters, redirect URI, or PKCE challenge are invalid."""


class InvalidPkceVerifierError(OAuthMcpError):
    """PKCE S256 code_verifier did not match the authorized code_challenge."""


class InvalidAuthCodeError(OAuthMcpError):
    """The authorization code is unknown, expired, already used, or mismatched."""


class SandboxNotFoundError(OAuthMcpError):
    """No sandbox company with that id belongs to the caller."""


class SandboxLimitError(OAuthMcpError):
    """The user has reached the maximum number of active developer sandboxes."""


class InvalidSandboxRequestError(OAuthMcpError):
    """Invalid sandbox template or parameters."""
