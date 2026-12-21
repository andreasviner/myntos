"""OAuth 2.1 + PKCE (S256), Streamable HTTP Remote MCP Server, and Developer Sandboxes.

Three cohesive developer-platform primitives:

1. **OAuth 2.1 + PKCE (S256 mandatory)**: public clients (MCP clients, desktop
   assistants, developer apps) authenticate through a human browser consent
   screen bound to one specific ``company_id`` and explicit scopes, then
   exchange ``code + code_verifier`` for a real Myntos :class:`AgentKey` token
   pair (``myntos_at_…`` + rotating ``myntos_rt_…``). Every Myntos agent rule
   (rule 5, approval gates, company pin, rate limit, voucher stamp) applies
   automatically.
2. **Streamable HTTP Remote MCP Server** (:func:`handle_mcp_jsonrpc`): JSON-RPC
   2.0 handler supporting ``initialize``, ``ping``, ``tools/list``, and
   ``tools/call`` over Bearer ``myntos_at_…`` tokens, strictly pinned to the
   token's ``company_id`` and never bypassing approval gates or rule 5.
3. **Developer Sandbox Companies**: creates real, isolated synthetic Norwegian AS
   demo companies tagged in ``sandbox_company`` with deterministic demo data
   (kontoplan, 3 parties, 2 products, 5 cash-flow vouchers, 2 invoice drafts)
   plus safe 1-click reset and deletion that can never touch production books.
"""

from __future__ import annotations

from .errors import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    InvalidPkceVerifierError,
    InvalidSandboxRequestError,
    OAuthClientNotFoundError,
    OAuthMcpError,
    SandboxLimitError,
    SandboxNotFoundError,
)
from .mcp_accounting import _mcp_tool_err, _mcp_tool_ok, _parse_decimal_arg
from .mcp_employee import _HHMM_RE, _OSLO_TZ, _parse_mcp_clock_or_iso
from .mcp_idempotency import (
    MCP_IDEMPOTENCY_METHOD,
    canonical_decimal,
    canonical_mcp_request_hash,
    run_idempotent_mcp_tool,
    validate_mcp_idempotency_key,
)
from .mcp_server import _call_mcp_tool, _jsonrpc_error, _jsonrpc_ok, handle_mcp_jsonrpc
from .mcp_tools import (
    ACCOUNTING_MCP_TOOLS,
    EMPLOYEE_MCP_TOOLS,
    MCP_PROTOCOL_VERSION,
    MCP_TOOLS,
    SUPPORTED_MCP_PROTOCOL_VERSIONS,
    _tools_for_role,
)
from .mcp_widgets import (
    MCP_APP_MIME_TYPE,
    WIDGET_SPECS,
    list_widget_resources,
    render_widget_html,
    tool_meta_for_widget,
    widget_uri_for_tool,
)
from .oauth import (
    _LOOPBACK_HOSTS,
    _PKCE_CHALLENGE_RE,
    _PKCE_VERIFIER_RE,
    _SUPPORTED_OAUTH_GRANT_TYPES,
    MAX_OAUTH_CLIENTS_PER_USER,
    OAUTH_CLIENT_PREFIX,
    OAUTH_CODE_LIFETIME,
    IssuedAuthCode,
    _decode_oauth_scopes,
    _encode_oauth_scopes,
    authorize_oauth,
    compute_pkce_s256_challenge,
    exchange_oauth_code,
    get_active_oauth_client,
    list_oauth_clients,
    parse_redirect_uris,
    prune_unused_dynamic_oauth_clients,
    register_dynamic_oauth_client,
    register_oauth_client,
    revoke_oauth_client,
    validate_redirect_uri,
    verify_oauth_authorize_client,
    verify_oauth_refresh_client,
    verify_pkce_s256,
)
from .sandbox import (
    MAX_SANDBOX_COMPANIES_PER_USER,
    SANDBOX_BANK_ACCOUNT,
    SandboxSummary,
    _clear_sandbox_transactional_data,
    _find_user_organization,
    _load_owned_sandbox,
    _next_synthetic_orgnr,
    _seed_sandbox_data,
    create_sandbox_company,
    delete_sandbox_company,
    list_sandbox_companies,
    reset_sandbox_company,
)

__all__ = [
    "ACCOUNTING_MCP_TOOLS",
    "EMPLOYEE_MCP_TOOLS",
    "MAX_OAUTH_CLIENTS_PER_USER",
    "MAX_SANDBOX_COMPANIES_PER_USER",
    "MCP_APP_MIME_TYPE",
    "MCP_IDEMPOTENCY_METHOD",
    "MCP_PROTOCOL_VERSION",
    "MCP_TOOLS",
    "OAUTH_CLIENT_PREFIX",
    "OAUTH_CODE_LIFETIME",
    "SANDBOX_BANK_ACCOUNT",
    "SUPPORTED_MCP_PROTOCOL_VERSIONS",
    "WIDGET_SPECS",
    "_HHMM_RE",
    "_LOOPBACK_HOSTS",
    "_OSLO_TZ",
    "_PKCE_CHALLENGE_RE",
    "_PKCE_VERIFIER_RE",
    "_SUPPORTED_OAUTH_GRANT_TYPES",
    "InvalidAuthCodeError",
    "InvalidOAuthRequestError",
    "InvalidPkceVerifierError",
    "InvalidSandboxRequestError",
    "IssuedAuthCode",
    "OAuthClientNotFoundError",
    "OAuthMcpError",
    "SandboxLimitError",
    "SandboxNotFoundError",
    "SandboxSummary",
    "_call_mcp_tool",
    "_clear_sandbox_transactional_data",
    "_decode_oauth_scopes",
    "_encode_oauth_scopes",
    "_find_user_organization",
    "_jsonrpc_error",
    "_jsonrpc_ok",
    "_load_owned_sandbox",
    "_mcp_tool_err",
    "_mcp_tool_ok",
    "_next_synthetic_orgnr",
    "_parse_decimal_arg",
    "_parse_mcp_clock_or_iso",
    "_seed_sandbox_data",
    "_tools_for_role",
    "authorize_oauth",
    "canonical_decimal",
    "canonical_mcp_request_hash",
    "compute_pkce_s256_challenge",
    "create_sandbox_company",
    "delete_sandbox_company",
    "exchange_oauth_code",
    "get_active_oauth_client",
    "handle_mcp_jsonrpc",
    "list_oauth_clients",
    "list_sandbox_companies",
    "list_widget_resources",
    "parse_redirect_uris",
    "prune_unused_dynamic_oauth_clients",
    "register_dynamic_oauth_client",
    "register_oauth_client",
    "render_widget_html",
    "reset_sandbox_company",
    "revoke_oauth_client",
    "run_idempotent_mcp_tool",
    "tool_meta_for_widget",
    "validate_mcp_idempotency_key",
    "validate_redirect_uri",
    "verify_oauth_authorize_client",
    "verify_oauth_refresh_client",
    "verify_pkce_s256",
    "widget_uri_for_tool",
]
