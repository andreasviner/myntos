"""Skatteetaten A-melding API HTTP client (A02 submission, A03 feedback, A07 reconciliation).

Uses Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resources
``ske-innrapportering-amelding`` and ``ske-avstemmingsinformasjon-amelding``).

Endpoints:
- Innrapportering A-melding API (``skatteetaten/innrapportering-amelding-api``
  v0.1.2, hosted at ``https://innrapporteringamelding.api.skatteetaten.no/v1``
  in production and ``https://innrapporteringamelding.api.skatteetaten-test.no/v1``
  in test):
  ``POST /innsending/{periode}/{opplysningspliktig}`` with ``idempotencyKey``
  header and OpenAPI 3.0.3 JSON body; returns ``Leveransebekreftelse``
  (``dialogId``, ``forsendelseId``, ``meldingsId``).
- A-melding tilbakemelding API (``skatteetaten/amelding-tilbakemelding-api``
  v0.1.0, hosted at ``https://ameldingtilbakemelding.api.skatteetaten.no/v1``
  in production and ``https://ameldingtilbakemelding.api.skatteetaten-test.no/v1``
  in test):
  ``GET /forsendelser/{forsendelseId}`` (discovered via Dialogporten
  transmissions on ``dialogId``) retrieves ``A-meldingTilbakemelding`` status,
  ``avvik``, and ``innbetalingsinformasjon`` (KID, account ``76940524802``,
  due dates).
- Avstemmingsrapport A-melding API (``skatteetaten/avstemmingsrapport-amelding-api``
  v1.0.2, hosted at ``https://ameldingavstemmingsrapport.api.skatteetaten.no/v1``
  in production and ``https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1``
  in test):
  1. ``POST /bestillinger`` with ``Bestilling`` JSON (``utenInntektsmottakere=True``).
  2. ``GET /bestillinger/{id}`` polling while ``status == "OPPRETTES"``.
  3. ``GET /rapporter/{id}`` returning ``A07AOrdningenAvstemmingsinformasjon`` JSON
     (or ``INGEN_DATA`` / HTTP 204 when no submissions exist for the period).

Neither employee fødselsnummer nor raw XML/A03/A07 personal payloads are ever logged.
"""

from __future__ import annotations

from .a03_parser import (
    extract_dialog_a03_forsendelse_id,
    parse_a03_feedback,
)
from .a07_parser import (
    _parse_a07_months,
    _parse_a07_report,
    _parse_bool,
    parse_a07_detailed_json,
    parse_a07_file,
    parse_a07_xml,
)
from .client import (
    fetch_a03_feedback,
    fetch_a07_detailed,
    fetch_a07_reconciliation,
    submit_amelding,
)
from .pdf_parser import (
    _NB_MONTHS,
    _extract_pdf_labeled_amount,
    _extract_pdf_months,
    _parse_pdf_amount,
    parse_amelding_pdf_text,
)
from .types import (
    _HTTP_TIMEOUT,
    _ORGNR_DIGITS_RE,
    _VALID_EMPLOYMENT_TYPES,
    MAX_A07_FILE_BYTES,
    RESOURCE,
    SCOPE,
    A03Feedback,
    A03PaymentInfo,
    A07DetailedReport,
    A07ImportedEmployment,
    A07ImportedRecipient,
    A07MonthlyRow,
    A07Report,
    AmeldingSubmitReceipt,
    SkatteetatenAmeldingError,
    SkatteetatenAmeldingNotConfiguredError,
    _client,
    _parse_error,
    _parse_json_decimal,
    _sleep,
    avstemming_base_url,
    base_url,
    innrapportering_base_url,
    is_configured,
    tilbakemelding_base_url,
)

__all__ = [
    "MAX_A07_FILE_BYTES",
    "RESOURCE",
    "SCOPE",
    "_HTTP_TIMEOUT",
    "_NB_MONTHS",
    "_ORGNR_DIGITS_RE",
    "_VALID_EMPLOYMENT_TYPES",
    "A03Feedback",
    "A03PaymentInfo",
    "A07DetailedReport",
    "A07ImportedEmployment",
    "A07ImportedRecipient",
    "A07MonthlyRow",
    "A07Report",
    "AmeldingSubmitReceipt",
    "SkatteetatenAmeldingError",
    "SkatteetatenAmeldingNotConfiguredError",
    "_client",
    "_extract_pdf_labeled_amount",
    "_extract_pdf_months",
    "_parse_a07_months",
    "_parse_a07_report",
    "_parse_bool",
    "_parse_error",
    "_parse_json_decimal",
    "_parse_pdf_amount",
    "_sleep",
    "avstemming_base_url",
    "base_url",
    "extract_dialog_a03_forsendelse_id",
    "fetch_a03_feedback",
    "fetch_a07_detailed",
    "fetch_a07_reconciliation",
    "innrapportering_base_url",
    "is_configured",
    "parse_a03_feedback",
    "parse_a07_detailed_json",
    "parse_a07_file",
    "parse_a07_xml",
    "parse_amelding_pdf_text",
    "submit_amelding",
    "tilbakemelding_base_url",
]
