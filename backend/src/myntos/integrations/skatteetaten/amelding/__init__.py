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
    _as_dict_list,
    _clean_aga_zone,
    _extract_innsendinger,
    _extract_recipient_name,
    _is_wage_income_item,
    _merge_employment,
    _parse_a07_aga_block,
    _parse_a07_aga_block_detailed,
    _parse_a07_months,
    _parse_a07_report,
    _parse_bool,
    _parse_employment,
    _parse_recipient_incomes,
    _parse_year_month,
    _xml_element_to_data,
    parse_a07_detailed_json,
    parse_a07_file,
    parse_a07_xml,
)
from .client import (
    _empty_a07_detailed_report,
    _empty_a07_report,
    _parse_a07_order_response,
    fetch_a03_feedback,
    fetch_a07_detailed,
    fetch_a07_reconciliation,
    submit_amelding,
)
from .pdf_parser import (
    _AMELDING_PDF_MARKERS,
    _NB_MONTHS,
    _PDF_AMOUNT_TOKEN_RE,
    _PDF_DAY_OF_MONTH_PREFIX_RE,
    _PDF_NON_AMOUNT_PREFIX_RE,
    _PDF_NON_PERIOD_LINE_RE,
    _PDF_PAYMENT_METADATA_KEYWORDS,
    _extract_pdf_labeled_amount,
    _extract_pdf_months,
    _is_plausible_pdf_amount_token,
    _parse_pdf_amount,
    parse_amelding_pdf_text,
)
from .types import (
    _A07_POLL_DELAYS,
    _AVSTEMMING_PROD_BASE_URL,
    _AVSTEMMING_TEST_BASE_URL,
    _BASE_PATH,
    _HTTP_TIMEOUT,
    _INNRAPPORTERING_PROD_BASE_URL,
    _INNRAPPORTERING_TEST_BASE_URL,
    _ORGNR_DIGITS_RE,
    _TILBAKEMELDING_PROD_BASE_URL,
    _TILBAKEMELDING_TEST_BASE_URL,
    _VALID_AGA_ZONES,
    _VALID_EMPLOYMENT_TYPES,
    _XML_LIST_TAGS,
    _YEAR_MONTH_RE,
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
    _clean_orgnr,
    _client,
    _dec,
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
    "_A07_POLL_DELAYS",
    "_AMELDING_PDF_MARKERS",
    "_AVSTEMMING_PROD_BASE_URL",
    "_AVSTEMMING_TEST_BASE_URL",
    "_BASE_PATH",
    "_HTTP_TIMEOUT",
    "_INNRAPPORTERING_PROD_BASE_URL",
    "_INNRAPPORTERING_TEST_BASE_URL",
    "_NB_MONTHS",
    "_ORGNR_DIGITS_RE",
    "_PDF_AMOUNT_TOKEN_RE",
    "_PDF_DAY_OF_MONTH_PREFIX_RE",
    "_PDF_NON_AMOUNT_PREFIX_RE",
    "_PDF_NON_PERIOD_LINE_RE",
    "_PDF_PAYMENT_METADATA_KEYWORDS",
    "_TILBAKEMELDING_PROD_BASE_URL",
    "_TILBAKEMELDING_TEST_BASE_URL",
    "_VALID_AGA_ZONES",
    "_VALID_EMPLOYMENT_TYPES",
    "_XML_LIST_TAGS",
    "_YEAR_MONTH_RE",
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
    "_as_dict_list",
    "_clean_aga_zone",
    "_clean_orgnr",
    "_client",
    "_dec",
    "_empty_a07_detailed_report",
    "_empty_a07_report",
    "_extract_innsendinger",
    "_extract_pdf_labeled_amount",
    "_extract_pdf_months",
    "_extract_recipient_name",
    "_is_plausible_pdf_amount_token",
    "_is_wage_income_item",
    "_merge_employment",
    "_parse_a07_aga_block",
    "_parse_a07_aga_block_detailed",
    "_parse_a07_months",
    "_parse_a07_order_response",
    "_parse_a07_report",
    "_parse_bool",
    "_parse_employment",
    "_parse_error",
    "_parse_json_decimal",
    "_parse_pdf_amount",
    "_parse_recipient_incomes",
    "_parse_year_month",
    "_sleep",
    "_xml_element_to_data",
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
