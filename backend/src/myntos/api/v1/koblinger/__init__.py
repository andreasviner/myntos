"""Aggregated FastAPI router for third-party webshop, payment, and POS connectors."""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.v1.koblinger import connections, events, oauth, webhook

router = APIRouter()
router.include_router(connections.router)
router.include_router(events.router)
router.include_router(oauth.router)
router.include_router(webhook.router)

__all__ = ["router"]
