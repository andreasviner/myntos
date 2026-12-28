"""Skatteetaten Maskinporten MVA lookup clients.

Three read-only information APIs on Skatteetaten's Maskinporten plane
(``docs/integrations/mva.md``):

1. ``mvaregisteravgiftssubjekt`` (scope ``skatteetaten:mvaregisteravgiftssubjekt``):
   authoritative check of whether a company (``orgnr``) is registered in
   Merverdiavgiftsregisteret, its registration/deregistration dates, reporting
   category (``alminnelig``, ``primaernaering``, etc.), and term length.
2. ``mvameldinginnsendingstatus`` (scope ``skatteetaten:mvameldinginnsendingstatus``):
   submission status per term and year for a company (``orgnr``), showing which
   terms are submitted, due, or overdue.
3. ``mvamelding`` (scope ``skatteetaten:mvamelding``):
   fetch a previously submitted VAT return (``mvaMeldingDto`` XML or JSON) with
   exact ``fastsattMerverdiavgift`` and specification lines for one company and term.

Neither raw upstream payloads nor credentials are logged.
"""

from __future__ import annotations

from ._common import (
    MELDING_SCOPE,
    REGISTER_SCOPE,
    STATUS_SCOPE,
    FiledMvaLine,
    FiledMvaReturn,
    MvaRegisterStatus,
    MvaSubmissionStatusOverview,
    MvaTermSubmissionStatus,
    SkatteetatenMvaLookupError,
    SkatteetatenMvaLookupNotConfiguredError,
    _client,
    is_maskinporten_configured,
    is_melding_fetch_configured,
    is_register_configured,
    is_status_configured,
    melding_base_url,
    register_base_url,
    status_base_url,
)
from .melding import (
    _parse_filed_return_json,
    fetch_filed_mva_melding,
)
from .register import (
    fetch_mva_register_status,
    parse_register_response,
)
from .status import (
    fetch_mva_submission_status,
    parse_submission_status_response,
)

__all__ = [
    "MELDING_SCOPE",
    "REGISTER_SCOPE",
    "STATUS_SCOPE",
    "FiledMvaLine",
    "FiledMvaReturn",
    "MvaRegisterStatus",
    "MvaSubmissionStatusOverview",
    "MvaTermSubmissionStatus",
    "SkatteetatenMvaLookupError",
    "SkatteetatenMvaLookupNotConfiguredError",
    "_client",
    "_parse_filed_return_json",
    "fetch_filed_mva_melding",
    "fetch_mva_register_status",
    "fetch_mva_submission_status",
    "is_maskinporten_configured",
    "is_melding_fetch_configured",
    "is_register_configured",
    "is_status_configured",
    "melding_base_url",
    "parse_register_response",
    "parse_submission_status_response",
    "register_base_url",
    "status_base_url",
]
