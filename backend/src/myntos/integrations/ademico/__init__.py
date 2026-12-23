"""Ademico: the Peppol access point that sends and receives EHF documents.

From 1 January 2027 a sale to another bokføringspliktig is documented by an
e-invoice, and an e-invoice is only delivered when it travels over Peppol.
Peppol is not something a program joins on its own: every sender and receiver
goes through an access point certified by OpenPeppol, and Ademico Software
(Belgium, EEA) is the one this deployment uses.

Myntos writes the outgoing EHF and freezes it at issue
(:mod:`myntos.domain.faktura.ehf`); this package hands that frozen XML to
Ademico unchanged as a multipart UBL submission, follows its delivery status,
manages each company's legal entity and SMP receiving flag, reads the events
Ademico reports for every company in Myntos at once, and tells Ademico where to
push them.

Four choices shape it (docs/integrations/peppol.md):

**The frozen XML, byte for byte.** ``POST /api/peppol/v2/invoices/ubl-submissions``
takes the stored ``ehf_xml`` verbatim. Nothing is rebuilt or e-mailed.

**Send-only by default; receiving is explicit opt-in.** A new company is
created with ``peppolRegistration: false`` and ``publishInPeppolDirectory: false``,
which registers the sender locally at Ademico without touching ELMA or any
existing supplier-invoice inbox. Enabling receiving sets ``peppolRegistration:
true`` on that registration, publishing the company in SML/SMP so supplier
invoices arrive in Myntos.

**Events for the whole workspace.** A delivery or a received document for
*every* legal entity under the deployment's credentials comes through one
channel: pushed to Myntos's webhook, or read from ``GET …/notifications``. Each
polled notification is consumed (``DELETE``) only after Myntos has committed the
result locally (myntos.integrations.peppol_sync); pushed notifications are
acknowledged by returning HTTP 2xx.

**A push is checked against Ademico's own record.** Ademico cannot sign a
webhook body, so :func:`find_document` reads each pushed document back with the
deployment's credentials before anything is believed.

One set of deployment credentials plus the environment token in the
``X-ADEMICO-ENVIRONMENT-TOKEN`` header for the whole deployment: OAuth2 client
credentials (preferred: ``ADEMICO_CLIENT_ID``, ``ADEMICO_CLIENT_SECRET``,
``ADEMICO_TOKEN``, exchanging for a short-lived Bearer JWT cached in memory) or
legacy Basic Auth (``ADEMICO_USER``, ``ADEMICO_PASSWORD``, ``ADEMICO_TOKEN``).
V2 rejects ``accessToken`` in the query string. Logging never carries a
document body or credentials: every request is an invoice and an error body may
quote it.
"""

from __future__ import annotations

from .auth import (
    _auth_config,
    _client,
    _error_code_from_response,
    _fetch_oauth2_token,
    _get_oauth2_token,
    _monotonic,
    _secret,
    _token_lock,
    api_base_url,
    auth_mode,
    is_configured,
    reset_token_cache,
)
from .documents import (
    _document_record,
    _documents,
    _notification,
    _push_items,
    _webhook_settings,
    check_connectivity,
    consume_notification,
    delivery,
    delivery_from_notification,
    delivery_from_status,
    disable_webhook,
    find_document,
    get_invoice_ubl,
    is_webhook_verification,
    list_documents,
    list_notifications,
    notifications_from_push,
    send,
    set_webhook,
    webhook_settings,
)
from .entities import (
    _entity_from_registration,
    _find_registration_id,
    _legal_entity_details,
    _registration_details,
    create_legal_entity,
    find_legal_entity,
    set_receiving,
)
from .transport import (
    _error_details,
    _is_participant_conflict,
    _json_request,
    _raw_request,
    _safe_problem_summary,
    _safe_response_hint,
)
from .types import (
    _DELIVERED_STATUSES,
    _FAILED_STATUSES,
    _GET_RETRY_DELAY,
    _HTTP_TIMEOUT,
    _MAX_PUSHED_NOTIFICATIONS,
    _OAUTH2_EXPIRY_MARGIN_SECONDS,
    _SEND_TIMEOUT,
    _TRANSIENT_GET_STATUSES,
    DEFAULT_BASIC_API_BASE_URL,
    DEFAULT_OAUTH2_API_BASE_URL,
    ENVIRONMENT_TOKEN_HEADER,
    NORWEGIAN_SCHEME,
    SUPPORTED_DOCUMENTS,
    WEBHOOK_PAYLOAD_VERSION,
    WEBHOOK_USER,
    WEBHOOK_VERIFICATION_TYPE,
    AdemicoError,
    AdemicoNotConfiguredError,
    AdemicoNotFoundError,
    AdemicoRefusedError,
    AdemicoUnavailableError,
    Delivery,
    DocumentRecord,
    Notification,
    ParticipantConflictError,
    RecipientUnreachableError,
    RemoteEntity,
    SendTimedOutError,
    SendUncertainError,
    Sent,
    WebhookSettings,
    _ademico_timestamp,
    _BasicCredentials,
    _CachedOAuth2Token,
    _normalize_v2_timestamp,
    _OAuth2Credentials,
    _parse_utc,
    _text,
    logger,
    parse_norwegian_orgnr,
    peppol_address,
)

__all__ = [
    "DEFAULT_BASIC_API_BASE_URL",
    "DEFAULT_OAUTH2_API_BASE_URL",
    "ENVIRONMENT_TOKEN_HEADER",
    "NORWEGIAN_SCHEME",
    "SUPPORTED_DOCUMENTS",
    "WEBHOOK_PAYLOAD_VERSION",
    "WEBHOOK_USER",
    "WEBHOOK_VERIFICATION_TYPE",
    "_DELIVERED_STATUSES",
    "_FAILED_STATUSES",
    "_GET_RETRY_DELAY",
    "_HTTP_TIMEOUT",
    "_MAX_PUSHED_NOTIFICATIONS",
    "_OAUTH2_EXPIRY_MARGIN_SECONDS",
    "_SEND_TIMEOUT",
    "_TRANSIENT_GET_STATUSES",
    "AdemicoError",
    "AdemicoNotConfiguredError",
    "AdemicoNotFoundError",
    "AdemicoRefusedError",
    "AdemicoUnavailableError",
    "Delivery",
    "DocumentRecord",
    "Notification",
    "ParticipantConflictError",
    "RecipientUnreachableError",
    "RemoteEntity",
    "SendTimedOutError",
    "SendUncertainError",
    "Sent",
    "WebhookSettings",
    "_BasicCredentials",
    "_CachedOAuth2Token",
    "_OAuth2Credentials",
    "_ademico_timestamp",
    "_auth_config",
    "_client",
    "_document_record",
    "_documents",
    "_entity_from_registration",
    "_error_code_from_response",
    "_error_details",
    "_fetch_oauth2_token",
    "_find_registration_id",
    "_get_oauth2_token",
    "_is_participant_conflict",
    "_json_request",
    "_legal_entity_details",
    "_monotonic",
    "_normalize_v2_timestamp",
    "_notification",
    "_parse_utc",
    "_push_items",
    "_raw_request",
    "_registration_details",
    "_safe_problem_summary",
    "_safe_response_hint",
    "_secret",
    "_text",
    "_token_lock",
    "_webhook_settings",
    "api_base_url",
    "auth_mode",
    "check_connectivity",
    "consume_notification",
    "create_legal_entity",
    "delivery",
    "delivery_from_notification",
    "delivery_from_status",
    "disable_webhook",
    "find_document",
    "find_legal_entity",
    "get_invoice_ubl",
    "is_configured",
    "is_webhook_verification",
    "list_documents",
    "list_notifications",
    "logger",
    "notifications_from_push",
    "parse_norwegian_orgnr",
    "peppol_address",
    "reset_token_cache",
    "send",
    "set_receiving",
    "set_webhook",
    "webhook_settings",
]
