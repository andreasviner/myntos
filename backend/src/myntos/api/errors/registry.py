"""Error hierarchy registry, HTTP status lookup, and catalog export."""

from __future__ import annotations

import re

from fastapi import status

from myntos.auth.oauth_mcp import OAuthMcpError
from myntos.auth.operator import OperatorError
from myntos.auth.passkeys import PasskeyError
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language
from myntos.domain.byraa.errors import ByraaError
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.feedback.errors import FeedbackError
from myntos.domain.identity.errors import IdentityError
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.leverandor.errors import LeverandorError
from myntos.domain.mottak.errors import MottakError
from myntos.domain.notifications.errors import NotificationError
from myntos.domain.peppol.errors import PeppolError
from myntos.domain.produkter.errors import ProduktError
from myntos.domain.server_errors.errors import ServerErrorLogError
from myntos.domain.status.errors import StatusError
from myntos.domain.tilbud.errors import TilbudError
from myntos.domain.timer.errors import TimerError
from myntos.domain.webhooks.errors import WebhookError
from myntos.integrations.brreg import BrregError

from .status_accounting import ACCOUNTING_STATUS_BY_ERROR
from .status_platform import PLATFORM_STATUS_BY_ERROR
from .status_statutory import STATUTORY_STATUS_BY_ERROR

# Errors this module knows how to render. Every hierarchy is handled the same
# way; keeping one table means a new error cannot be given a status code in one
# place and forgotten in another. Optional plugins add their own hierarchies
# through :func:`register_plugin_errors`.
HandledError = (
    IdentityError
    | LedgerError
    | FakturaError
    | ProduktError
    | TilbudError
    | LeverandorError
    | PeppolError
    | MottakError
    | BrregError
    | FeedbackError
    | OperatorError
    | ServerErrorLogError
    | StatusError
    | TimerError
    | WebhookError
    | NotificationError
    | ByraaError
    | PasskeyError
    | OAuthMcpError
)

_HANDLED_ERROR_BASES: list[type[Exception]] = [
    IdentityError,
    LedgerError,
    FakturaError,
    ProduktError,
    TilbudError,
    LeverandorError,
    PeppolError,
    MottakError,
    BrregError,
    FeedbackError,
    OperatorError,
    ServerErrorLogError,
    StatusError,
    TimerError,
    WebhookError,
    NotificationError,
    ByraaError,
    PasskeyError,
    OAuthMcpError,
]

_STATUS_BY_ERROR: dict[type[Exception], int] = {
    **PLATFORM_STATUS_BY_ERROR,
    **ACCOUNTING_STATUS_BY_ERROR,
    **STATUTORY_STATUS_BY_ERROR,
}

_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def register_plugin_errors(
    bases: tuple[type[Exception], ...],
    statuses: dict[type[Exception], int],
) -> None:
    """Register domain error hierarchies and HTTP status mappings from a plugin."""
    for base in bases:
        if base not in _HANDLED_ERROR_BASES:
            _HANDLED_ERROR_BASES.append(base)
    _STATUS_BY_ERROR.update(statuses)


def is_handled_error(exc: BaseException) -> bool:
    """Whether ``exc`` belongs to a registered core or plugin error hierarchy."""
    return isinstance(exc, tuple(_HANDLED_ERROR_BASES))


def error_code(error: type[Exception]) -> str:
    """``InvalidInvitationError`` → ``invalid_invitation``."""
    name = error.__name__.removesuffix("Error")
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def error_catalog() -> list[tuple[str, int, str]]:
    """Sorted list of ``(code, http_status, description)`` for ``GET /api/v1/meta/errors``.

    Derived directly from ``_STATUS_BY_ERROR`` so the published error catalog
    cannot drift from what :func:`domain_error_handler` actually returns.
    """
    seen: dict[str, tuple[int, str]] = {}
    for err_cls, http_status in _STATUS_BY_ERROR.items():
        code = error_code(err_cls)
        doc = (err_cls.__doc__ or "").strip().splitlines()[0] if err_cls.__doc__ else ""
        seen.setdefault(code, (http_status, doc))
    # Add transport-level codes emitted outside ``_STATUS_BY_ERROR``.
    seen.setdefault(
        "approval_pending", (status.HTTP_202_ACCEPTED, "Held for human approval on /godkjenning/.")
    )
    seen.setdefault(
        "request_too_large",
        (status.HTTP_413_CONTENT_TOO_LARGE, "Request body exceeds the route's size limit."),
    )
    seen.setdefault(
        "internal_error", (status.HTTP_500_INTERNAL_SERVER_ERROR, "Unexpected server failure.")
    )
    return sorted((code, st, desc) for code, (st, desc) in seen.items())


def status_for(error: Exception) -> int:
    """The status code for ``error``, walking up its base classes.

    Walking the MRO means a new subclass inherits a sensible code instead of
    silently becoming a 500, and 400 is the fallback for anything genuinely
    unmapped, because every error in these hierarchies describes a rejected
    request.
    """
    for candidate in type(error).__mro__:
        if candidate in _STATUS_BY_ERROR:
            return _STATUS_BY_ERROR[candidate]
    return status.HTTP_400_BAD_REQUEST


def localized_error_detail(code: str, detail: str) -> str:
    """Localize an error ``detail`` for the active request language."""
    return translate_error_detail(code, detail, language=current_language())
