"""HTTP API routes for OAuth 2.1 + PKCE, Streamable HTTP Remote MCP Server,
and Developer Sandbox Companies.
"""

from __future__ import annotations

from fastapi import APIRouter

from . import discovery, mcp_routes, oauth_routes, sandbox_routes
from .discovery import _trusted_api_base, discovery_router

router = APIRouter()
router.include_router(oauth_routes.router)
router.include_router(mcp_routes.router)
router.include_router(sandbox_routes.router)

__all__ = [
    "_trusted_api_base",
    "discovery",
    "discovery_router",
    "mcp_routes",
    "oauth_routes",
    "router",
    "sandbox_routes",
]
