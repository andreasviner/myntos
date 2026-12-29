"""Who may register a company with Peppol, send its invoices, and receive/book incoming EHFs.

Three acts, with different rules behind each:

- **Registering and toggling receiving** are an admin's (``ORGANIZATION_MANAGE``)
  and never a key's. The company must have been confirmed through Altinn first:
  Ademico answers to the deployment's credentials whatever orgnr is named, so
  Myntos is the wall proving the caller may act for that business. Receiving
  also enforces a single active inbox per orgnr across the whole database so an
  incoming supplier invoice can never be routed to the wrong set of books.
- **Sending** is anybody's who may write the books, once per issued document,
  and for an AI agent's key it always waits for a person's yes (``key_send``
  on the route). The one exception, the owner's decision of 2026-11-26
  (docs/agents-and-api.md rule 15): a server's integration key, made by an
  owner, bound to IP addresses and limited to invoicing, sends an invoice on
  its own.
- **Receiving and booking** store incoming UBL XML verbatim with its SHA-256
  digest (append-only for bokføringsloven § 13) and book an incoming EHF into
  the ledger as a voucher with a readable PDF archived in the bilag store.

Nothing here calls Ademico or Peppol SMP. The endpoints in
:mod:`myntos.api.v1.peppol` and the webhook and sweep in
:mod:`myntos.integrations.peppol_sync` do, between these checks and storing
what came back (docs/ARCHITECTURE.md, «Backend layout»).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos.core.clock import as_utc, utc_now
from myntos.domain.faktura.errors import InvoiceNotFoundError
from myntos.domain.faktura.models import DocumentType, SalesDocument
from myntos.domain.identity.errors import NotForIntegrationKeysError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.peppol._quota import (
    EhfMonthlyQuota,
    month_bounds,
    monthly_ehf_quota,
    require_ehf_monthly_quota,
)
from myntos.domain.peppol.errors import (
    AlreadySentError,
    CompanyAddressMissingError,
    CompanyNotConfirmedError,
    NotRegisteredError,
    NotSendableError,
    ReceivingAlreadyClaimedError,
    TransmissionNotFoundError,
    TransmissionNotUncertainError,
)
from myntos.domain.peppol.incoming_service import (
    _resolve_or_create_supplier,
    book_incoming,
    check_single_rate_ehf_booking,
    dismiss_incoming,
    get_incoming,
    incoming_exists,
    list_incoming,
    match_supplier_parties,
    reopen_incoming,
    store_incoming,
)
from myntos.domain.peppol.models import (
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)

logger = logging.getLogger(__name__)


# --- Registration ------------------------------------------------------------------


@dataclass(frozen=True)
class Standing:
    """Whether the company can send and receive over Peppol, and what step is missing."""

    # The deployment has an access point configured at all.
    available: bool
    # Confirmed through Altinn, which registering requires.
    company_confirmed: bool
    registration: PeppolRegistration | None

    @property
    def registered(self) -> bool:
        return self.registration is not None

    @property
    def verified(self) -> bool:
        return self.registration is not None and self.registration.is_verified

    @property
    def can_send(self) -> bool:
        return self.available and self.verified

    @property
    def can_receive(self) -> bool:
        return (
            self.available and self.registration is not None and self.registration.receiving_enabled
        )


async def get_registration(db: AsyncSession, *, company: Company) -> PeppolRegistration | None:
    registration: PeppolRegistration | None = await db.scalar(
        select(PeppolRegistration).where(PeppolRegistration.company_id == company.id)
    )
    return registration


def mark_verified(registration: PeppolRegistration) -> None:
    """Stamp the registration as ready to send."""
    if registration.verified_at is None:
        registration.verified_at = utc_now()


def require_registrable(company: Company) -> None:
    """Refuse a test company, private individual, or company not confirmed through Altinn.

    Peppol/EHF requires a 9-digit Norwegian organisasjonsnummer (scheme 0192),
    and without Altinn confirmation a new account that typed somebody else's
    orgnr would be one click from sending or receiving invoices in their name.
    """
    require_non_test_company(company, feature="E-faktura over Peppol (EHF)")
    require_company_orgnr(company, feature="E-faktura over Peppol (EHF)")
    if not company.is_verified:
        raise CompanyNotConfirmedError(
            "selskapet må bekreftes med ID-porten før det kan registreres for e-faktura, "
            "så bare de som kan handle for selskapet kan sende og motta fakturaer i dets navn"
        )


def registered_address(company: Company) -> tuple[str, str, str]:
    """The business address the access point registers the company under."""
    if not (company.address_line and company.postal_code and company.city):
        raise CompanyAddressMissingError(
            "tilgangspunktet trenger selskapets forretningsadresse. "
            "Hent opplysningene fra Enhetsregisteret på nytt under Selskap"
        )
    return company.address_line, company.postal_code, company.city


async def has_other_receiving_company(db: AsyncSession, *, company: Company) -> bool:
    """Whether another active Myntos company currently holds receiving for ``company.orgnr``."""
    orgnr = require_company_orgnr(company, feature="Mottak av e-faktura (EHF)")
    other = await db.scalar(
        select(PeppolRegistration.id)
        .join(Company, Company.id == PeppolRegistration.company_id)
        .where(
            PeppolRegistration.orgnr == orgnr,
            PeppolRegistration.receiving_enabled.is_(True),
            PeppolRegistration.company_id != company.id,
            Company.closed_at.is_(None),
        )
    )
    return other is not None


async def require_receiving_claimable(db: AsyncSession, *, company: Company) -> None:
    """Refuse enabling receiving when another active Myntos company holds this orgnr's inbox.

    Incoming supplier invoices arrive from Peppol addressed only to
    ``0192:<orgnr>``. Allowing two active sets of books to claim the same
    orgnr's inbox would make routing ambiguous or leak supplier invoices across
    accounts.
    """
    if await has_other_receiving_company(db, company=company):
        raise ReceivingAlreadyClaimedError(
            "dette organisasjonsnummeret tar allerede imot e-faktura i et annet regnskap i "
            "Myntos. Slå av mottak der først før du slår det på her"
        )


async def record_registration(
    db: AsyncSession,
    *,
    company: Company,
    registration: PeppolRegistration | None,
    remote_company_id: str,
    remote_registration_id: str | None = None,
    verified: bool = True,
    receiving_enabled: bool | None = None,
) -> PeppolRegistration:
    """Keep the company's record at Ademico, found or created.

    Handles concurrent inserts for the same ``company_id`` via a savepoint so
    double-clicking registration never fails with an unhandled IntegrityError.
    """
    if registration is None:
        new_reg = PeppolRegistration(
            company_id=company.id,
            remote_company_id=remote_company_id,
            remote_registration_id=remote_registration_id,
            orgnr=company.orgnr,
            receiving_enabled=bool(receiving_enabled),
        )
        if verified:
            mark_verified(new_reg)
        if receiving_enabled is not None:
            set_receiving_state(new_reg, enabled=receiving_enabled)
        try:
            async with db.begin_nested():
                db.add(new_reg)
                await db.flush()
            return new_reg
        except IntegrityError:
            existing = await db.scalar(
                select(PeppolRegistration)
                .where(PeppolRegistration.company_id == company.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if existing is None:
                raise
            registration = existing
    registration.remote_company_id = remote_company_id
    if remote_registration_id is not None:
        registration.remote_registration_id = remote_registration_id
    registration.orgnr = company.orgnr
    if verified:
        mark_verified(registration)
    if receiving_enabled is not None:
        set_receiving_state(registration, enabled=receiving_enabled)
    await db.flush()
    return registration


def set_receiving_state(registration: PeppolRegistration, *, enabled: bool) -> None:
    """Update the stored SMP/ELMA receiving state for ``registration``."""
    registration.receiving_enabled = enabled
    registration.receiving_enabled_at = utc_now() if enabled else None


async def find_receiving_company(db: AsyncSession, *, orgnr: str) -> Company | None:
    """The single active Myntos company configured to receive EHF for ``orgnr``, if any."""
    company: Company | None = await db.scalar(
        select(Company)
        .join(PeppolRegistration, PeppolRegistration.company_id == Company.id)
        .where(
            PeppolRegistration.orgnr == orgnr,
            PeppolRegistration.receiving_enabled.is_(True),
            Company.closed_at.is_(None),
        )
    )
    return company


# --- Sending -----------------------------------------------------------------------


@dataclass(frozen=True)
class Sendable:
    """An issued document that may go, and the registration it goes under."""

    document: SalesDocument
    registration: PeppolRegistration
    xml: str
    buyer_orgnr: str


async def prepare_send(db: AsyncSession, *, company: Company, document_pk: int) -> Sendable:
    """Check that the document may go, holding its row until the request ends.

    The document row is locked first, so two presses of the button in two tabs
    cannot both get past the check for an earlier transmission: the second waits
    for the first to commit, then finds it.
    """
    require_non_test_company(company, feature="Sending av e-faktura over Peppol (EHF)")
    document = await db.scalar(
        select(SalesDocument)
        .options(
            selectinload(SalesDocument.lines),
            selectinload(SalesDocument.party),
            selectinload(SalesDocument.project),
            undefer(SalesDocument.ehf_xml),
        )
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if document is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    if not document.is_issued or document.ehf_xml is None:
        raise NotSendableError(
            "fakturaen er ikke utstedt ennå. Utsted den først, så sendes EHF-en som ble laget da"
        )
    if not document.buyer_orgnr:
        raise NotSendableError(
            "kunden har ikke organisasjonsnummer på fakturaen, og over Peppol er det adressen. "
            "Send PDF-en til kunden selv"
        )

    registration = await get_registration(db, company=company)
    if registration is None:
        raise NotRegisteredError(
            "selskapet er ikke registrert for e-faktura ennå. "
            "En administrator gjør det under Selskap, E-faktura"
        )

    earlier = await db.scalar(
        select(PeppolTransmission).where(
            PeppolTransmission.document_pk == document.id,
            PeppolTransmission.status != TransmissionStatus.FAILED,
        )
    )
    if earlier is not None:
        raise AlreadySentError(
            "fakturaen er allerede sendt som EHF. En faktura som sendes to ganger, "
            "kan bli betalt to ganger"
        )
    return Sendable(
        document=document,
        registration=registration,
        xml=document.ehf_xml,
        buyer_orgnr=document.buyer_orgnr,
    )


def require_verified(registration: PeppolRegistration) -> None:
    if not registration.is_verified:
        raise NotRegisteredError(
            "registreringen for e-faktura er ikke fullført. "
            "En administrator fullfører den under Selskap, E-faktura"
        )


UNCERTAIN_FAILURE_CATEGORIES: frozenset[str] = frozenset(
    {"send_timeout", "send_uncertain", "send_in_progress"}
)
UNCERTAIN_REMOTE_ID_PREFIXES: tuple[str, ...] = (
    "timeout-uncertain-",
    "uncertain-",
    "sending-",
)
# Wait at least 3 minutes before letting an operator manually settle an active
# ``send_in_progress`` reservation, safely above Ademico's HTTP timeout.
IN_PROGRESS_SETTLE_MIN_AGE_SECONDS = 180


def is_uncertain_transmission(transmission: PeppolTransmission) -> bool:
    """Whether ``transmission`` is a local placeholder or uncertain send Ademico does not know."""
    return transmission.failure_category in UNCERTAIN_FAILURE_CATEGORIES or (
        transmission.remote_document_id.startswith(UNCERTAIN_REMOTE_ID_PREFIXES)
    )


def _is_in_progress_transmission(transmission: PeppolTransmission) -> bool:
    return transmission.failure_category == "send_in_progress" or (
        transmission.remote_document_id.startswith("sending-")
    )


async def _find_other_live_transmission(
    db: AsyncSession, transmission: PeppolTransmission
) -> int | None:
    """Return another non-FAILED transmission ID for the same document, if any."""
    found: int | None = await db.scalar(
        select(PeppolTransmission.id)
        .where(
            PeppolTransmission.company_id == transmission.company_id,
            PeppolTransmission.document_pk == transmission.document_pk,
            PeppolTransmission.id != transmission.id,
            PeppolTransmission.status != TransmissionStatus.FAILED,
        )
        .limit(1)
    )
    return found


@dataclass(frozen=True)
class ReservedSend:
    """Snapshot of a reserved outgoing EHF send, safe to hold across a DB commit before I/O."""

    transmission_id: int
    document_id: int
    document_number: str | None
    document_type: DocumentType
    xml: str
    buyer_orgnr: str
    recipient: str


async def reserve_send(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    forbid_credit_note: bool = False,
) -> ReservedSend:
    """Validate and claim a unique live transmission row before slow Ademico network I/O.

    Locks the invoice briefly, checks registration and monthly quota, and inserts
    a ``PENDING`` placeholder row (claiming ``uq_peppol_transmission_live``).
    The caller MUST commit immediately afterwards so the database connection and
    row lock are released before uploading to Ademico.
    """
    sendable = await prepare_send(db, company=company, document_pk=document_pk)
    require_verified(sendable.registration)
    await require_ehf_monthly_quota(db, company_id=company.id)
    if forbid_credit_note and sendable.document.document_type is DocumentType.KREDITNOTA:
        raise NotForIntegrationKeysError(
            "en integrasjonsnøkkel sender bare fakturaer, ikke kreditnotaer. En person må sende "
            "kreditnotaen selv, innlogget i Myntos."
        )
    recipient = f"0192:{sendable.buyer_orgnr}"
    placeholder_id = f"sending-{sendable.document.id}-{uuid4().hex[:12]}"
    try:
        async with db.begin_nested():
            transmission = await record_transmission(
                db,
                company=company,
                document=sendable.document,
                remote_document_id=placeholder_id,
                recipient=recipient,
                status=TransmissionStatus.PENDING,
                failure_category="send_in_progress",
                failure_message="Sender til Peppol-tilgangspunkt...",
            )
    except IntegrityError as exc:
        existing_live = await db.scalar(
            select(PeppolTransmission.id)
            .where(
                PeppolTransmission.document_pk == sendable.document.id,
                PeppolTransmission.status != TransmissionStatus.FAILED,
            )
            .limit(1)
        )
        if existing_live is not None:
            raise AlreadySentError(
                "fakturaen er allerede sendt som EHF. En faktura som sendes to ganger, "
                "kan bli betalt to ganger"
            ) from exc
        raise
    return ReservedSend(
        transmission_id=transmission.id,
        document_id=sendable.document.id,
        document_number=sendable.document.document_number,
        document_type=sendable.document.document_type,
        xml=sendable.xml,
        buyer_orgnr=sendable.buyer_orgnr,
        recipient=recipient,
    )


def _clean_text(value: str | None, *, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = value.replace("\x00", "")
    return cleaned[:limit] if cleaned else None


async def complete_reserved_send(
    db: AsyncSession,
    *,
    company_id: int,
    transmission_id: int,
    remote_document_id: str,
    status: TransmissionStatus,
    failure_category: str | None,
    failure_message: str | None,
) -> PeppolTransmission:
    """Finalize a reserved transmission after Ademico returned a real ``transmissionId``."""
    transmission = await db.scalar(
        select(PeppolTransmission)
        .where(
            PeppolTransmission.id == transmission_id,
            PeppolTransmission.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if transmission is None:  # pragma: no cover - row was committed in phase 1
        raise TransmissionNotFoundError("finner ikke EHF-sendingen")
    clean_remote_id = remote_document_id.replace("\x00", "")[:128]
    clean_category = _clean_text(failure_category, limit=32)
    clean_message = _clean_text(failure_message, limit=1000)
    # Never downgrade an already-DELIVERED transmission (e.g., if a fast webhook
    # beat Phase-2 finalization after Ademico accepted the document).
    if transmission.status == TransmissionStatus.DELIVERED:
        if not transmission.remote_document_id or transmission.remote_document_id.startswith(
            ("pending-", "sending-", "uncertain-", "timeout-uncertain-")
        ):
            transmission.remote_document_id = clean_remote_id
            await db.flush()
        return transmission
    if transmission.status == TransmissionStatus.FAILED and status != TransmissionStatus.FAILED:
        other_live = await _find_other_live_transmission(db, transmission)
        if other_live is not None:
            # Preserve Ademico's real transmissionId without violating uq_peppol_transmission_live.
            transmission.remote_document_id = clean_remote_id
            transmission.status_checked_at = utc_now()
            await db.flush()
            return transmission
        prev_category = transmission.failure_category
        prev_message = transmission.failure_message
        try:
            async with db.begin_nested():
                transmission.remote_document_id = clean_remote_id
                transmission.status = status
                transmission.failure_category = clean_category
                transmission.failure_message = clean_message
                transmission.status_checked_at = None
                await db.flush()
            return transmission
        except IntegrityError:
            other_live = await _find_other_live_transmission(db, transmission)
            if other_live is None:
                raise
            transmission.status = TransmissionStatus.FAILED
            transmission.remote_document_id = clean_remote_id
            transmission.failure_category = prev_category
            transmission.failure_message = prev_message
            transmission.status_checked_at = utc_now()
            await db.flush()
            return transmission
    transmission.remote_document_id = clean_remote_id
    transmission.status = status
    transmission.failure_category = clean_category
    transmission.failure_message = clean_message
    transmission.status_checked_at = None
    await db.flush()
    return transmission


async def fail_reserved_send(
    db: AsyncSession,
    *,
    company_id: int,
    transmission_id: int,
    failure_category: str,
    failure_message: str,
) -> PeppolTransmission | None:
    """Mark a reserved send as ``FAILED`` after a definitive pre-send refusal so retry works."""
    transmission = await db.scalar(
        select(PeppolTransmission)
        .where(
            PeppolTransmission.id == transmission_id,
            PeppolTransmission.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if transmission is None:
        return None
    if transmission.status == TransmissionStatus.DELIVERED:
        return transmission
    transmission.status = TransmissionStatus.FAILED
    transmission.failure_category = _clean_text(failure_category, limit=32)
    transmission.failure_message = _clean_text(failure_message, limit=1000)
    transmission.status_checked_at = utc_now()
    await db.flush()
    return transmission


async def discard_reserved_send(
    db: AsyncSession,
    *,
    company_id: int,
    transmission_id: int,
) -> None:
    """Remove an unused placeholder when the recipient is not on Peppol and nothing went."""
    transmission = await db.scalar(
        select(PeppolTransmission)
        .where(
            PeppolTransmission.id == transmission_id,
            PeppolTransmission.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    # Only discard while still PENDING so a late error never deletes an already
    # settled DELIVERED or manually FAILED audit row.
    if transmission is not None and transmission.status == TransmissionStatus.PENDING:
        await db.delete(transmission)
        await db.flush()


async def mark_reserved_send_uncertain(
    db: AsyncSession,
    *,
    company_id: int,
    transmission_id: int,
    document_id: int,
    failure_category: str = "send_uncertain",
    failure_message: str,
) -> PeppolTransmission | None:
    """Keep a reserved send ``PENDING`` with an uncertain marker so blind retries stay blocked."""
    transmission = await db.scalar(
        select(PeppolTransmission)
        .where(
            PeppolTransmission.id == transmission_id,
            PeppolTransmission.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if transmission is None:
        return None
    # Never overwrite an already-settled DELIVERED or FAILED transmission (for
    # example if an operator settled a stale send_in_progress as FAILED and
    # started a new retry before the hung request aborted).
    if transmission.status != TransmissionStatus.PENDING:
        return transmission
    prefix = "timeout-uncertain" if failure_category == "send_timeout" else "uncertain"
    transmission.status = TransmissionStatus.PENDING
    transmission.remote_document_id = f"{prefix}-{document_id}-{transmission.id}"
    transmission.failure_category = _clean_text(failure_category, limit=32)
    transmission.failure_message = _clean_text(failure_message, limit=1000)
    transmission.status_checked_at = None
    await db.flush()
    return transmission


async def settle_uncertain_transmission(
    db: AsyncSession,
    *,
    company: Company,
    transmission_id: int,
    outcome: Literal["delivered", "failed"],
    note: str | None = None,
) -> PeppolTransmission:
    """Resolve an uncertain Peppol transmission once the user has confirmed with the customer.

    Setting ``outcome='delivered'`` marks the send delivered and clears the
    uncertainty warning. Setting ``outcome='failed'`` marks it failed (recording
    the optional note), which frees the unique live transmission index so the
    invoice can be sent again safely.
    """
    transmission = await db.scalar(
        select(PeppolTransmission)
        .where(
            PeppolTransmission.id == transmission_id,
            PeppolTransmission.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if transmission is None:
        raise TransmissionNotFoundError("finner ikke EHF-sendingen")
    if transmission.status != TransmissionStatus.PENDING or not is_uncertain_transmission(
        transmission
    ):
        raise TransmissionNotUncertainError(
            "bare usikre EHF-sendinger som venter på avklaring kan avklares manuelt"
        )
    if _is_in_progress_transmission(transmission):
        age_seconds = (as_utc(utc_now()) - as_utc(transmission.sent_at)).total_seconds()
        if age_seconds < IN_PROGRESS_SETTLE_MIN_AGE_SECONDS:
            raise TransmissionNotUncertainError(
                "EHF-sendingen pågår fortsatt. Vent noen minutter før du avklarer den manuelt."
            )
    if outcome == "delivered":
        transmission.status = TransmissionStatus.DELIVERED
        transmission.failure_category = None
        transmission.failure_message = None
    else:
        clean_note = (note or "").replace("\x00", "").strip()[:1000] or None
        transmission.status = TransmissionStatus.FAILED
        transmission.failure_category = "manual_failed"
        transmission.failure_message = (
            clean_note or "Avklart som ikke levert etter kontroll med kunden"
        )
    transmission.status_checked_at = utc_now()
    await db.flush()
    return transmission


async def record_transmission(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    remote_document_id: str,
    recipient: str,
    status: TransmissionStatus,
    failure_category: str | None,
    failure_message: str | None,
) -> PeppolTransmission:
    """Keep what the access point answered to a send."""
    transmission = PeppolTransmission(
        company_id=company.id,
        document_pk=document.id,
        remote_document_id=remote_document_id.replace("\x00", "")[:128],
        recipient=recipient.replace("\x00", "")[:64],
        status=status,
        failure_category=_clean_text(failure_category, limit=32),
        failure_message=_clean_text(failure_message, limit=1000),
        sent_at=utc_now(),
    )
    db.add(transmission)
    await db.flush()
    return transmission


async def latest_transmissions(
    db: AsyncSession, *, company: Company, document_pks: Sequence[int]
) -> dict[int, PeppolTransmission]:
    """The most recent transmission of each document, as stored."""
    if not document_pks:
        return {}
    rows = await db.scalars(
        select(PeppolTransmission)
        .where(
            PeppolTransmission.company_id == company.id,
            PeppolTransmission.document_pk.in_(document_pks),
        )
        .order_by(PeppolTransmission.id)
    )
    # Ascending, so the last one written for each document wins.
    return {row.document_pk: row for row in rows}


async def latest_transmission(
    db: AsyncSession, *, company: Company, document_pk: int, lock: bool = False
) -> PeppolTransmission:
    """The document's latest transmission, as stored."""
    exists = await db.scalar(
        select(SalesDocument.id).where(
            SalesDocument.id == document_pk, SalesDocument.company_id == company.id
        )
    )
    if exists is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    if lock:
        latest = await db.scalar(
            select(PeppolTransmission)
            .where(
                PeppolTransmission.company_id == company.id,
                PeppolTransmission.document_pk == document_pk,
            )
            .order_by(PeppolTransmission.id.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        latest = (await latest_transmissions(db, company=company, document_pks=[document_pk])).get(
            document_pk
        )
    if latest is None:
        raise TransmissionNotFoundError("fakturaen er ikke sendt som EHF")
    return latest


async def get_transmission(
    db: AsyncSession, *, company: Company, transmission_id: int, lock: bool = False
) -> PeppolTransmission | None:
    """Load one outgoing transmission by id, optionally locking ``FOR UPDATE``."""
    stmt = select(PeppolTransmission).where(
        PeppolTransmission.id == transmission_id,
        PeppolTransmission.company_id == company.id,
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    transmission: PeppolTransmission | None = await db.scalar(stmt)
    return transmission


async def find_transmission_by_remote_id(
    db: AsyncSession, *, remote_document_id: str, lock: bool = False
) -> PeppolTransmission | None:
    """Find an outgoing transmission by Ademico's ``transmissionId`` (pushed or swept events)."""
    stmt = select(PeppolTransmission).where(
        PeppolTransmission.remote_document_id == remote_document_id
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    transmission: PeppolTransmission | None = await db.scalar(stmt)
    return transmission


async def pending_transmission_ids(
    db: AsyncSession, *, sent_after: datetime, sent_before: datetime, limit: int
) -> list[str]:
    """Ademico's ids for outgoing sends still pending, oldest first, across all companies.

    For the sweep behind the webhook (myntos.integrations.peppol_sync), which
    asks Ademico about each. Sends younger than ``sent_before`` are left to the
    push that is probably on its way; older than ``sent_after`` are left alone,
    since a send nobody has heard of in a month will not be settled by asking
    again every fifteen minutes.
    """
    rows = await db.scalars(
        select(PeppolTransmission.remote_document_id)
        .where(
            PeppolTransmission.status == TransmissionStatus.PENDING,
            PeppolTransmission.sent_at >= sent_after,
            PeppolTransmission.sent_at < sent_before,
            or_(
                PeppolTransmission.failure_category.is_(None),
                PeppolTransmission.failure_category.not_in(UNCERTAIN_FAILURE_CATEGORIES),
            ),
            ~PeppolTransmission.remote_document_id.startswith("timeout-uncertain-"),
            ~PeppolTransmission.remote_document_id.startswith("uncertain-"),
            ~PeppolTransmission.remote_document_id.startswith("sending-"),
        )
        .order_by(PeppolTransmission.sent_at)
        .limit(limit)
    )
    return [
        remote_id for remote_id in rows if not remote_id.startswith(UNCERTAIN_REMOTE_ID_PREFIXES)
    ]


async def record_delivery(
    db: AsyncSession,
    transmission: PeppolTransmission,
    *,
    status: TransmissionStatus,
    failure_category: str | None,
    failure_message: str | None,
) -> None:
    """Keep a fresh answer about a pending transmission, and when it came.

    ``DELIVERED`` is terminal: an older ``pending``/``failed`` poll or delayed
    webhook answer must never downgrade an already-delivered transmission.
    ``FAILED`` is also never downgraded back to ``PENDING``; promoting a
    ``FAILED`` row to ``DELIVERED`` is skipped if another live non-``FAILED``
    transmission already exists for the same ``document_pk`` (preventing
    ``uq_peppol_transmission_live`` violations).
    """
    clean_category = _clean_text(failure_category, limit=32)
    clean_message = _clean_text(failure_message, limit=1000)
    if (
        transmission.status == TransmissionStatus.DELIVERED
        and status != TransmissionStatus.DELIVERED
    ):
        return
    if transmission.status == TransmissionStatus.FAILED:
        if status == TransmissionStatus.PENDING:
            return
        if status == TransmissionStatus.DELIVERED:
            other_live = await _find_other_live_transmission(db, transmission)
            if other_live is not None:
                return
            prev_category = transmission.failure_category
            prev_message = transmission.failure_message
            prev_checked_at = transmission.status_checked_at
            try:
                async with db.begin_nested():
                    transmission.status = status
                    transmission.failure_category = clean_category
                    transmission.failure_message = clean_message
                    transmission.status_checked_at = utc_now()
                    await db.flush()
            except IntegrityError:
                other_live = await _find_other_live_transmission(db, transmission)
                if other_live is None:
                    raise
                transmission.status = TransmissionStatus.FAILED
                transmission.failure_category = prev_category
                transmission.failure_message = prev_message
                transmission.status_checked_at = prev_checked_at
            return
    transmission.status = status
    transmission.failure_category = clean_category
    transmission.failure_message = clean_message
    transmission.status_checked_at = utc_now()
    await db.flush()


__all__ = [
    "EhfMonthlyQuota",
    "_resolve_or_create_supplier",
    "book_incoming",
    "check_single_rate_ehf_booking",
    "dismiss_incoming",
    "get_incoming",
    "incoming_exists",
    "list_incoming",
    "match_supplier_parties",
    "month_bounds",
    "monthly_ehf_quota",
    "reopen_incoming",
    "require_ehf_monthly_quota",
    "store_incoming",
]
