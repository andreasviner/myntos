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

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from myntos import ext
from myntos.core.clock import as_utc, utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura.errors import InvoiceNotFoundError
from myntos.domain.faktura.models import SUPPORTED_CURRENCIES, SalesDocument
from myntos.domain.ledger import bankkonto
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import InvalidBankAccountError, InvalidOrgnrError
from myntos.domain.ledger.models import Company, Party, PartyType, Transaction
from myntos.domain.ledger.orgnr import require_company_orgnr, validate_orgnr
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.peppol import incoming_pdf, ubl_reader
from myntos.domain.peppol.errors import (
    AlreadySentError,
    CompanyAddressMissingError,
    CompanyNotConfirmedError,
    EhfMonthlyLimitError,
    IncomingInvoiceAlreadyBookedError,
    IncomingInvoiceDismissedError,
    IncomingInvoiceInvalidError,
    IncomingInvoiceNotFoundError,
    NotRegisteredError,
    NotSendableError,
    ReceivingAlreadyClaimedError,
    TransmissionNotFoundError,
)
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_ARCHIVABLE_SUPPORTING_MIMES: frozenset[str] = frozenset(
    {"application/pdf", "image/png", "image/jpeg"}
)
_MAX_ARCHIVED_SUPPORTING_ATTACHMENTS = 10


async def attach_incoming_ehf_documents(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    voucher: Transaction,
    document: PeppolIncomingDocument,
    uploaded_by_user_id: int | None,
) -> int:
    """Attach the visual/summary invoice PDF plus up to 10 supporting EHF files.

    Supporting PDF/PNG/JPEG attachments are deduplicated by SHA-256 against the
    primary PDF and archived best-effort inside nested savepoints so an
    oversized or unreadable supporting file never aborts voucher booking.
    Returns the number of archived supporting attachments.
    """
    pdf_bytes, pdf_name = incoming_pdf.pdf_for(document)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=voucher,
        content=pdf_bytes,
        filename=pdf_name,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    seen_hashes = {hashlib.sha256(pdf_bytes).hexdigest()}
    supporting_count = 0
    for att in ubl_reader.extract_embedded_attachments(document.ehf_xml):
        if supporting_count >= _MAX_ARCHIVED_SUPPORTING_ATTACHMENTS:
            break
        if att.is_invoice_pdf or att.mime_type not in _ARCHIVABLE_SUPPORTING_MIMES:
            continue
        digest = hashlib.sha256(att.content).hexdigest()
        if digest in seen_hashes:
            continue
        try:
            async with db.begin_nested():
                await bilag_service.attach_document(
                    db,
                    storage,
                    company=company,
                    transaction=voucher,
                    content=att.content,
                    filename=att.filename,
                    uploaded_by_user_id=uploaded_by_user_id,
                )
        except Exception:
            logger.warning(
                "Skipped supporting EHF attachment %s on incoming document %s during booking",
                att.index,
                document.id,
            )
            continue
        seen_hashes.add(digest)
        supporting_count += 1
    return supporting_count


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
    """Refuse a private individual or a company not confirmed through Altinn.

    Peppol/EHF requires a 9-digit Norwegian organisasjonsnummer (scheme 0192),
    and without Altinn confirmation a new account that typed somebody else's
    orgnr would be one click from sending or receiving invoices in their name.
    """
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


async def require_receiving_claimable(db: AsyncSession, *, company: Company) -> None:
    """Refuse enabling receiving when another active Myntos company holds this orgnr's inbox.

    Incoming supplier invoices arrive from Peppol addressed only to
    ``0192:<orgnr>``. Allowing two active sets of books to claim the same
    orgnr's inbox would make routing ambiguous or leak supplier invoices across
    accounts.
    """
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
    if other is not None:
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
    """Keep the company's record at Ademico, found or created."""
    if registration is None:
        registration = PeppolRegistration(
            company_id=company.id,
            remote_company_id=remote_company_id,
            remote_registration_id=remote_registration_id,
            orgnr=company.orgnr,
            receiving_enabled=bool(receiving_enabled),
        )
        db.add(registration)
    else:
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
    document = await db.scalar(
        select(SalesDocument)
        .options(undefer(SalesDocument.ehf_xml))
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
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


_OSLO = ZoneInfo("Europe/Oslo")


@dataclass(frozen=True)
class EhfMonthlyQuota:
    """Monthly Peppol EHF fair-use usage and cap for one company."""

    used: int
    sent: int
    received: int
    limit: int | None
    resets_at: datetime
    plan_code: str | None

    @property
    def remaining(self) -> int | None:
        if self.limit is None:
            return None
        return max(self.limit - self.used, 0)

    @property
    def exceeded(self) -> bool:
        return self.limit is not None and self.used >= self.limit


def month_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Start and end (UTC) of the current Norwegian calendar month."""
    moment = as_utc(now or utc_now()).astimezone(_OSLO)
    start_local = datetime(moment.year, moment.month, 1, tzinfo=_OSLO)
    if moment.month == 12:
        next_local = datetime(moment.year + 1, 1, 1, tzinfo=_OSLO)
    else:
        next_local = datetime(moment.year, moment.month + 1, 1, tzinfo=_OSLO)
    return start_local.astimezone(UTC), next_local.astimezone(UTC)


_MONTHS_NB = (
    "januar",
    "februar",
    "mars",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "desember",
)


def _format_norwegian_day(day: date) -> str:
    return f"{day.day}. {_MONTHS_NB[day.month - 1]} {day.year}"


async def monthly_ehf_quota(
    db: AsyncSession, company_id: int, *, now: datetime | None = None
) -> EhfMonthlyQuota:
    """Count sent (non-failed) + received EHFs this Norwegian calendar month against the tier cap.

    Incoming EHFs are always stored (never dropped) and count toward the
    company's monthly fair-use total; outgoing sends enforce the cap. When no
    plan plugin is installed, ``limit`` is ``None`` (unlimited).
    """
    moment = as_utc(now or utc_now())
    month_start, month_end = month_bounds(moment)

    sent_count = int(
        (
            await db.scalar(
                select(func.count(PeppolTransmission.id)).where(
                    PeppolTransmission.company_id == company_id,
                    PeppolTransmission.status != TransmissionStatus.FAILED,
                    PeppolTransmission.sent_at >= month_start,
                    PeppolTransmission.sent_at < month_end,
                )
            )
        )
        or 0
    )
    received_count = int(
        (
            await db.scalar(
                select(func.count(PeppolIncomingDocument.id)).where(
                    PeppolIncomingDocument.company_id == company_id,
                    PeppolIncomingDocument.created_at >= month_start,
                    PeppolIncomingDocument.created_at < month_end,
                )
            )
        )
        or 0
    )

    policy = await ext.ehf_plan_policy(db, company_id, now=moment)
    return EhfMonthlyQuota(
        used=sent_count + received_count,
        sent=sent_count,
        received=received_count,
        limit=policy.limit,
        resets_at=month_end,
        plan_code=policy.plan_code,
    )


def _format_nb_int(value: int) -> str:
    return f"{value:,}".replace(",", " ")


async def require_ehf_monthly_quota(
    db: AsyncSession, company_id: int, *, now: datetime | None = None
) -> EhfMonthlyQuota:
    """Raise :class:`EhfMonthlyLimitError` if the company has reached its monthly EHF safeguard."""
    moment = as_utc(now or utc_now())
    quota = await monthly_ehf_quota(db, company_id, now=moment)
    if quota.exceeded and quota.limit is not None:
        reset_day = _format_norwegian_day(quota.resets_at.astimezone(_OSLO).date())
        used_txt = _format_nb_int(quota.used)
        limit_txt = _format_nb_int(quota.limit)
        brand = ext.brand()
        if quota.plan_code is None:
            raise EhfMonthlyLimitError(
                f"selskapet har nådd standard sikkerhetssperre mot misbruk for EHF ({used_txt} av "
                f"{limit_txt} sendte og mottatte EHF denne måneden). EHF over Peppol er 100 % "
                f"gratis i {brand.name} uten EHF-grense: send en e-post til {brand.contact_email}, "
                f"så fjerner vi sperren kostnadsfritt. Sperren nullstilles også automatisk "
                f"{reset_day}, og du kan alltid laste ned PDF- og EHF-filen selv"
            )
        policy = await ext.ehf_plan_policy(db, company_id, now=moment)
        plan_label = policy.plan_label or quota.plan_code
        raise EhfMonthlyLimitError(
            f"selskapet har nådd en sikkerhetssperre for EHF på {plan_label} ({used_txt} av "
            f"{limit_txt} sendte og mottatte EHF denne måneden). Sperren nullstilles "
            f"{reset_day}. Send en e-post til {brand.contact_email} dersom du trenger å fjerne "
            "sperren, eller last ned PDF- og EHF-filen selv"
        )
    return quota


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
        remote_document_id=remote_document_id,
        recipient=recipient,
        status=status,
        failure_category=failure_category,
        failure_message=failure_message,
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
    db: AsyncSession, *, company: Company, document_pk: int
) -> PeppolTransmission:
    """The document's latest transmission, as stored."""
    exists = await db.scalar(
        select(SalesDocument.id).where(
            SalesDocument.id == document_pk, SalesDocument.company_id == company.id
        )
    )
    if exists is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    latest = (await latest_transmissions(db, company=company, document_pks=[document_pk])).get(
        document_pk
    )
    if latest is None:
        raise TransmissionNotFoundError("fakturaen er ikke sendt som EHF")
    return latest


async def find_transmission_by_remote_id(
    db: AsyncSession, *, remote_document_id: str
) -> PeppolTransmission | None:
    """Find an outgoing transmission by Ademico's ``transmissionId`` (pushed or swept events)."""
    transmission: PeppolTransmission | None = await db.scalar(
        select(PeppolTransmission).where(
            PeppolTransmission.remote_document_id == remote_document_id
        )
    )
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
        )
        .order_by(PeppolTransmission.sent_at)
        .limit(limit)
    )
    return list(rows)


async def record_delivery(
    db: AsyncSession,
    transmission: PeppolTransmission,
    *,
    status: TransmissionStatus,
    failure_category: str | None,
    failure_message: str | None,
) -> None:
    """Keep a fresh answer about a pending transmission, and when it came."""
    transmission.status = status
    transmission.failure_category = failure_category
    transmission.failure_message = failure_message
    transmission.status_checked_at = utc_now()
    await db.flush()


# --- Receiving incoming EHF --------------------------------------------------------


async def incoming_exists(db: AsyncSession, *, transmission_id: str) -> bool:
    """Whether any company already holds the received document with this transmissionId.

    Across companies on purpose: a Peppol transmission has one receiver, so a
    document stored once is never stored again, not even for another company
    that claimed the same orgnr after the first gave it up.
    """
    found = await db.scalar(
        select(PeppolIncomingDocument.id)
        .where(PeppolIncomingDocument.transmission_id == transmission_id)
        .limit(1)
    )
    return found is not None


async def store_incoming(
    db: AsyncSession,
    *,
    company: Company,
    transmission_id: str,
    sbdh_transmission_id: str | None,
    raw_xml: bytes,
    received_at: datetime,
    fallback_sender: str = "",
) -> tuple[PeppolIncomingDocument, bool]:
    """Store a received EHF idempotently, returning ``(document, created)``.

    Keyed by ``(company.id, transmission_id)`` so the same document seen again,
    pushed twice, swept after a push, or read off the queue after a crash before
    ``DELETE``, never creates a duplicate invoice.
    """
    existing = await db.scalar(
        select(PeppolIncomingDocument).where(
            PeppolIncomingDocument.company_id == company.id,
            PeppolIncomingDocument.transmission_id == transmission_id,
        )
    )
    if existing is not None:
        return existing, False

    parsed = ubl_reader.parse_ehf(raw_xml, fallback_sender=fallback_sender)
    document = PeppolIncomingDocument(
        company_id=company.id,
        transmission_id=transmission_id,
        sbdh_transmission_id=sbdh_transmission_id,
        document_type=parsed.document_type,
        invoice_number=parsed.invoice_number,
        issue_date=parsed.issue_date,
        due_date=parsed.due_date,
        currency=parsed.currency,
        net_amount=parsed.net_amount,
        vat_amount=parsed.vat_amount,
        gross_amount=parsed.gross_amount,
        seller_name=parsed.seller_name,
        seller_orgnr=parsed.seller_orgnr,
        seller_peppol_id=parsed.seller_peppol_id,
        buyer_reference=parsed.buyer_reference,
        order_reference=parsed.order_reference,
        payment_reference=parsed.payment_reference,
        seller_bank_account=parsed.seller_bank_account,
        note=parsed.note,
        lines_json=parsed.lines_json(),
        tax_subtotals_json=parsed.tax_subtotals_json(),
        ehf_xml=raw_xml.decode("utf-8", errors="replace"),
        ehf_sha256=hashlib.sha256(raw_xml).hexdigest(),
        has_embedded_pdf=parsed.has_embedded_pdf,
        status=IncomingStatus.NY,
        received_at=received_at,
    )
    db.add(document)
    await db.flush()
    return document, True


async def list_incoming(
    db: AsyncSession,
    *,
    company: Company,
    status: IncomingStatus | None = None,
    sok: str | None = None,
    fra: date | None = None,
    til: date | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[PeppolIncomingDocument]:
    """List received EHF documents for ``company``, newest first."""
    query = select(PeppolIncomingDocument).where(PeppolIncomingDocument.company_id == company.id)
    if status is not None:
        query = query.where(PeppolIncomingDocument.status == status)
    if fra is not None:
        fra_dt = datetime(fra.year, fra.month, fra.day, tzinfo=UTC)
        query = query.where(
            or_(
                and_(
                    PeppolIncomingDocument.issue_date.is_not(None),
                    PeppolIncomingDocument.issue_date >= fra,
                ),
                and_(
                    PeppolIncomingDocument.issue_date.is_(None),
                    PeppolIncomingDocument.received_at >= fra_dt,
                ),
            )
        )
    if til is not None:
        next_day = til + timedelta(days=1)
        til_dt = datetime(next_day.year, next_day.month, next_day.day, tzinfo=UTC)
        query = query.where(
            or_(
                and_(
                    PeppolIncomingDocument.issue_date.is_not(None),
                    PeppolIncomingDocument.issue_date <= til,
                ),
                and_(
                    PeppolIncomingDocument.issue_date.is_(None),
                    PeppolIncomingDocument.received_at < til_dt,
                ),
            )
        )
    if sok is not None and sok.strip():
        escaped = sok.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.where(
            or_(
                PeppolIncomingDocument.seller_name.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.seller_orgnr.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.invoice_number.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.payment_reference.ilike(pattern, escape="\\"),
                PeppolIncomingDocument.note.ilike(pattern, escape="\\"),
            )
        )
    rows = await db.scalars(
        query.order_by(PeppolIncomingDocument.received_at.desc(), PeppolIncomingDocument.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows)


async def get_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """One received EHF belonging to ``company``, or :class:`IncomingInvoiceNotFoundError`."""
    document: PeppolIncomingDocument | None = await db.scalar(
        select(PeppolIncomingDocument).where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    return document


async def match_supplier_parties(
    db: AsyncSession, *, company: Company, orgnrs: Sequence[str]
) -> dict[str, int]:
    """Map supplier ``orgnr`` -> ``Party.id`` for ``company``'s existing suppliers."""
    wanted = {orgnr for orgnr in orgnrs if orgnr}
    if not wanted:
        return {}
    rows = await db.scalars(
        select(Party).where(
            Party.company_id == company.id,
            Party.party_type == PartyType.LEVERANDOR,
            Party.orgnr.in_(wanted),
        )
    )
    return {party.orgnr: party.id for party in rows if party.orgnr}


async def dismiss_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """Dismiss an unbooked incoming EHF (kept in the database, never deleted)."""
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError(
            "e-fakturaen er allerede bokført og kan ikke avvises"
        )
    if document.status is not IncomingStatus.AVVIST:
        document.status = IncomingStatus.AVVIST
        document.dismissed_at = utc_now()
        await db.flush()
    return document


async def reopen_incoming(
    db: AsyncSession, *, company: Company, incoming_id: int
) -> PeppolIncomingDocument:
    """Return a dismissed incoming EHF to ``ny`` so it can be booked."""
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
    document.status = IncomingStatus.NY
    document.dismissed_at = None
    await db.flush()
    return document


async def _resolve_or_create_supplier(
    db: AsyncSession, *, company: Company, document: PeppolIncomingDocument
) -> int | None:
    """Find an existing supplier matching ``document.seller_orgnr`` or create one."""
    if document.seller_orgnr:
        existing = await db.scalar(
            select(Party.id).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.LEVERANDOR,
                Party.orgnr == document.seller_orgnr,
            )
        )
        if existing is not None:
            return int(existing)

    # Validate orgnr before passing to create_party; a foreign or test orgnr
    # that fails mod-11 is omitted rather than failing the booking.
    valid_orgnr: str | None = None
    if document.seller_orgnr:
        try:
            valid_orgnr = validate_orgnr(document.seller_orgnr)
        except InvalidOrgnrError:
            valid_orgnr = None

    parsed = ubl_reader.parse_ehf(
        document.ehf_xml.encode("utf-8"), fallback_sender=document.seller_peppol_id
    )
    party = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name=document.seller_name,
        orgnr=valid_orgnr,
        address_line=parsed.seller_address_line,
        postal_code=parsed.seller_postal_code,
        city=parsed.seller_city,
        country=parsed.seller_country,
    )
    return party.id


async def book_incoming(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    incoming_id: int,
    type_code: str,
    occurred_on: date | None = None,
    gross_amount: Decimal | None = None,
    description: str | None = None,
    tax_code: str | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    party_id: int | None = None,
    create_supplier: bool = False,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
    as_supplier_invoice: bool = False,
    due_date: date | None = None,
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
) -> tuple[PeppolIncomingDocument, Transaction]:
    """Book a received EHF into the ledger and archive its readable PDF bilag.

    Locks the incoming row ``FOR UPDATE`` so two concurrent presses cannot book
    the same supplier invoice twice. The PDF attached to the voucher is the
    supplier's embedded PDF when the EHF carried one, or Myntos's rendered A4
    summary otherwise; the original UBL XML remains frozen on this row.

    When ``as_supplier_invoice`` is true, posts an unpaid supplier invoice (or
    supplier credit note) onto account 2400 in journal ``KJOP`` instead of a
    paid cash-flow voucher against 1920/1900, pre-filling due date, KID and
    supplier bank account from the EHF unless overridden.
    """
    document = await db.scalar(
        select(PeppolIncomingDocument)
        .where(
            PeppolIncomingDocument.id == incoming_id,
            PeppolIncomingDocument.company_id == company.id,
        )
        .with_for_update()
    )
    if document is None:
        raise IncomingInvoiceNotFoundError("finner ikke den innkommende e-fakturaen")
    if document.status is IncomingStatus.BOKFORT:
        raise IncomingInvoiceAlreadyBookedError("e-fakturaen er allerede bokført")
    if document.status is IncomingStatus.AVVIST:
        raise IncomingInvoiceDismissedError(
            "e-fakturaen er avvist. Åpne den på nytt før du bokfører den"
        )

    booking_date = occurred_on or document.issue_date
    if booking_date is None:
        raise IncomingInvoiceInvalidError("oppgi dato for bokføringen")

    doc_currency = (document.currency or "NOK").upper()
    booking_currency = "NOK"
    if doc_currency == "NOK":
        if exchange_rate is not None:
            raise IncomingInvoiceInvalidError(
                "valutakurs kan bare oppgis for fakturaer i utenlandsk valuta"
            )
        amount = abs(document.gross_amount) if gross_amount is None else gross_amount
    elif as_supplier_invoice and doc_currency in SUPPORTED_CURRENCIES:
        # When booking an unpaid foreign-currency supplier invoice onto 2400:
        # - If gross_amount is omitted, book in the invoice's original currency
        #   (Norges Bank midkurs is resolved automatically unless exchange_rate
        #   is supplied).
        # - If exchange_rate is supplied alongside gross_amount, treat
        #   gross_amount as the invoice-currency total at that rate.
        # - If gross_amount is supplied without exchange_rate, keep backwards
        #   compatibility by booking that explicit NOK amount in NOK.
        if gross_amount is None:
            booking_currency = doc_currency
            amount = abs(document.gross_amount)
        elif exchange_rate is not None:
            booking_currency = doc_currency
            amount = gross_amount
        else:
            booking_currency = "NOK"
            amount = gross_amount
    else:
        if gross_amount is None:
            raise IncomingInvoiceInvalidError(
                f"fakturaen er i {document.currency}. Oppgi beløpet i norske kroner (NOK) slik det "
                "ble betalt"
            )
        amount = gross_amount

    kind = "kreditnota" if document.document_type is IncomingDocumentType.KREDITNOTA else "faktura"
    text = (description or f"{document.seller_name}, {kind} {document.invoice_number}").strip()[
        :255
    ]

    resolved_party_id = party_id
    if resolved_party_id is None and (create_supplier or as_supplier_invoice):
        resolved_party_id = await _resolve_or_create_supplier(
            db, company=company, document=document
        )

    if as_supplier_invoice:
        assert resolved_party_id is not None  # noqa: S101 - created above when missing
        if due_date is not None:
            resolved_due_date = due_date
        elif document.due_date is not None and document.due_date >= booking_date:
            resolved_due_date = document.due_date
        else:
            resolved_due_date = booking_date

        resolved_kid = (
            payment_reference if payment_reference is not None else document.payment_reference
        )
        resolved_bank: str | None = supplier_bank_account
        if resolved_bank is None and document.seller_bank_account:
            try:
                resolved_bank = bankkonto.validate_bank_account(document.seller_bank_account)
            except InvalidBankAccountError:
                resolved_bank = None

        supplier_invoice = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=resolved_party_id,
            invoice_number=document.invoice_number,
            invoice_date=booking_date,
            due_date=resolved_due_date,
            lines=[
                SupplierInvoiceLineInput(
                    type_code=type_code,
                    gross_amount=amount,
                    tax_code=tax_code,
                    account_number=account_number,
                    description=text,
                    dimension_value_ids=tuple(dimension_value_ids),
                )
            ],
            description=text,
            payment_reference=resolved_kid,
            supplier_bank_account=resolved_bank,
            currency=booking_currency,
            exchange_rate=exchange_rate if booking_currency != "NOK" else None,
            exchange_rate_date=exchange_rate_date if booking_currency != "NOK" else None,
            is_credit_note=document.document_type is IncomingDocumentType.KREDITNOTA,
            created_by_user_id=created_by_user_id,
        )
        voucher = supplier_invoice.transaction
    else:
        voucher = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=type_code,
            occurred_on=booking_date,
            gross_amount=amount,
            description=text,
            tax_code=tax_code,
            payment_method=payment_method,
            party_pk=resolved_party_id,
            created_by_user_id=created_by_user_id,
            account_number=account_number,
            dimension_value_ids=dimension_value_ids,
        )
    if created_via_agent_key_id is not None:
        voucher.created_via_agent_key_id = created_via_agent_key_id

    await attach_incoming_ehf_documents(
        db,
        storage,
        company=company,
        voucher=voucher,
        document=document,
        uploaded_by_user_id=created_by_user_id,
    )

    document.status = IncomingStatus.BOKFORT
    document.voucher_id = voucher.id
    document.booked_at = utc_now()
    await db.flush()
    return document, voucher
