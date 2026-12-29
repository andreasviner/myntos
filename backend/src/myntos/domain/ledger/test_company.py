"""Test companies (*testforetak*): synthetic practice books with hard external walls.

A test company lets a user try out bookkeeping, invoicing, payroll, VAT
calculations, and reports freely without polluting real books or risking real
submissions. Internally it is a normal :class:`~myntos.domain.ledger.models.Company`
with ``is_test=True`` and a synthetic MOD-11 ``999xxxxxx`` organisation number
so every local accounting flow (including VAT, Foretaksregisteret, payroll,
local MVA/tax previews, and SAF-T) works identically to a real AS or ENK.

Three invariants keep a test company harmless:

1. **Nothing leaves Myntos.** Every government filing (Altinn, Skatteetaten,
   Brønnøysund, NAV, Tolletaten), Peppol/EHF transmission, outbound customer
   email, share link, live PSD2 Open Banking call, inbound ``@myntos.no`` inbox,
   team invitation, and outbound webhook checks :func:`require_non_test_company`
   and refuses with 409 ``test_company_forbidden``.
2. **No real statutory invoice numbers.** Issued test documents use a
   ``TEST-`` prefixed internal reference to satisfy ledger/uniqueness
   constraints, skip EHF XML and KID generation, and render watermarked
   ``TESTFAKTURA`` PDFs without a statutory invoice number.
3. **Instant deletion, zero retention lock.** Bokføringsloven § 13 applies to
   real books, not practice sandboxes, so deleting a test company removes it
   immediately regardless of posted entries and never blocks GDPR account
   erasure.
"""

from __future__ import annotations

import secrets
from collections.abc import Collection
from typing import Final

from myntos.domain.ledger.errors import InvalidOrgnrError, TestCompanyForbiddenError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import validate_orgnr

MAX_TEST_COMPANIES_PER_USER: Final[int] = 3
TEST_BANK_ACCOUNT: Final[str] = "12345678903"
TEST_ADDRESS_LINE: Final[str] = "Eksempelveien 1"
TEST_POSTAL_CODE: Final[str] = "0150"
TEST_CITY: Final[str] = "Oslo"
TEST_DOCUMENT_PREFIX: Final[str] = "TEST-"

# Friendly, unmistakably fictional Norwegian example company stems used when a
# user creates a test company without typing their own name.
_TEST_NAME_STEMS: Final[tuple[str, ...]] = (
    "Fjordbris Test",
    "Nordlys Øving",
    "Solbakken Eksempel",
    "Vindmølle Test",
    "Lynghei Øving",
    "Snøfnugg Test",
    "Bølgeblikk Eksempel",
    "Skogstjerne Øving",
    "Fjelltopp Test",
    "Sjøbris Eksempel",
)

# Synthetic party orgnrs reserved by developer sandbox seeds so a generated
# test company's orgnr never matches a seeded demo counterparty.
_RESERVED_SYNTHETIC_ORGNRS: Final[frozenset[str]] = frozenset(
    {"999000029", "999000037", "999000045"}
)


def next_synthetic_orgnr(taken: Collection[str]) -> str:
    """Return a unique, Mod-11-valid synthetic Norwegian orgnr in ``999xxxxxx``.

    Shared by both user-created test companies and ``/utvikler/`` developer
    sandboxes so synthetic organisation numbers never collide within an
    organization or with seeded demo counterparties.
    """
    unavailable = set(taken) | _RESERVED_SYNTHETIC_ORGNRS
    for candidate in range(999000010, 999999999):
        raw = str(candidate)
        if raw in unavailable:
            continue
        try:
            return validate_orgnr(raw)
        except InvalidOrgnrError:
            continue
    raise RuntimeError("fant ikke ledig syntetisk test-orgnr")


def generate_test_company_name(
    existing_names: Collection[str] = (),
    *,
    organisation_form: str | None = "AS",
) -> str:
    """Pick an unmistakably fictional Norwegian test company name.

    Avoids colliding with existing company names in the same organization so
    the company switcher stays easy to scan when someone tries several setups.
    """
    raw_form = (organisation_form or "AS").strip().upper()
    if raw_form == "PRIVAT":
        label_suffix = "(privat)"
        fallback_name = "Testkonto (privat)"
    else:
        suffix = raw_form if raw_form in {"AS", "ENK"} else "AS"
        label_suffix = suffix
        fallback_name = f"Testforetak {suffix}"
    taken = {name.strip().casefold() for name in existing_names if name and name.strip()}
    indices = list(range(len(_TEST_NAME_STEMS)))
    start = secrets.randbelow(len(indices))
    ordered = indices[start:] + indices[:start]
    for idx in ordered:
        candidate = f"{_TEST_NAME_STEMS[idx]} {label_suffix}"
        if candidate.casefold() not in taken:
            return candidate
    for counter in range(2, 100):
        candidate = f"{_TEST_NAME_STEMS[0]} {label_suffix} #{counter}"
        if candidate.casefold() not in taken:
            return candidate
    return fallback_name


def require_non_test_company(company: Company, *, feature: str) -> None:
    """Refuse an external transmission, filing, or live integration on a test company.

    ``feature`` is a short Norwegian Bokmål noun phrase describing the blocked
    capability (for example ``"innsending til Altinn og Skatteetaten"`` or
    ``"sending av EHF over Peppol"``) so both UI banners and API clients get an
    actionable explanation without leaking stack details.
    """
    if not getattr(company, "is_test", False):
        return
    raise TestCompanyForbiddenError(
        f"{feature} er ikke tilgjengelig i et testforetak. "
        "Opprett et vanlig foretak når du er klar for ekte regnskap og innsending."
    )


def is_test_document_number(document_number: str | None) -> bool:
    """Return True when ``document_number`` carries the non-statutory ``TEST-`` prefix."""
    return bool(document_number) and str(document_number).upper().startswith(TEST_DOCUMENT_PREFIX)


def strip_test_document_prefix(document_number: str) -> str:
    """Strip a leading ``TEST-`` prefix so numeric sequence bounds parse cleanly."""
    if document_number.upper().startswith(TEST_DOCUMENT_PREFIX):
        return document_number[len(TEST_DOCUMENT_PREFIX) :]
    return document_number
