"""Shared response builders, eligibility guards, and test-patchable seams for MVA routes."""

from __future__ import annotations

import logging
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, Response, status
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myntos.api.deps import DbSession
from myntos.api.files import file_response
from myntos.api.v1._altinn_inflight import is_pending_instance_marker
from myntos.api.v1.skatt import government_login_for
from myntos.core.clock import oslo_today as _today
from myntos.core.error_messages_en import localize_text
from myntos.core.i18n import is_english
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.models import User
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.mva import elsewhere, service
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import settlement as settlement_module
from myntos.domain.mva.altinn_import import default_token_fetcher
from myntos.domain.mva.codes import SUPPORTED_CATEGORIES, Meldingskategori
from myntos.domain.mva.errors import (
    FiledElsewhereError,
    FiledLinesWouldMoveError,
    FilingNotFoundError,
    NothingNewToFileError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.domain.mva.melding import Melding, Spesifikasjonslinje, Valideringsresultat
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations.altinn.tokens import (
    AltinnToken,
)
from myntos.integrations.altinn.tokens import (
    exchange_id_porten_token as exchange_id_porten_token,
)
from myntos.integrations.skatteetaten import mva as mva_integration

from .mva_schemas import (
    AccountRef,
    BlockerResponse,
    DocumentResponse,
    ElsewhereResponse,
    FilingResponse,
    FindingResponse,
    LineResponse,
    NaeringResponse,
    PaymentResponse,
    ProposalResponse,
    SecondNaeringResponse,
    SettingsResponse,
)

logger = logging.getLogger("myntos.api.v1.mva")

_NO_LOGIN = "logg inn med ID-porten for å kontrollere og sende mva-meldingen"
_MAX_PG_INT32 = 2_147_483_647
_CODE_DESCRIPTIONS: dict[str, str] = {}


def _code_description(code: str) -> str:
    if not _CODE_DESCRIPTIONS:
        from myntos.domain.ledger.chart import STANDARD_TAX_CODES

        _CODE_DESCRIPTIONS.update({seed.code: seed.description for seed in STANDARD_TAX_CODES})
    return _CODE_DESCRIPTIONS.get(code, f"Mva-kode {code}")


def _line_response(line: Spesifikasjonslinje) -> LineResponse:
    return LineResponse(
        mva_kode=line.mva_kode,
        description=_code_description(line.mva_kode),
        side="inngaaende" if line.is_deduction else "utgaaende",
        grunnlag=line.grunnlag,
        sats_percent=None if line.sats is None else (line.sats * 100).quantize(Decimal("0.01")),
        merverdiavgift=line.merverdiavgift,
        spesifikasjon=line.spesifikasjon,
    )


def _snapshot_line(raw: dict[str, object]) -> LineResponse:
    def dec(value: object) -> Decimal | None:
        return None if value is None else Decimal(str(value))

    sats = dec(raw.get("sats"))
    grunnlag = dec(raw.get("grunnlag"))
    code = str(raw.get("mva_kode"))
    return LineResponse(
        mva_kode=code,
        description=_code_description(code),
        side="inngaaende" if grunnlag is None else "utgaaende",
        grunnlag=grunnlag,
        sats_percent=None if sats is None else (sats * 100).quantize(Decimal("0.01")),
        merverdiavgift=dec(raw.get("merverdiavgift")) or Decimal("0.00"),
        spesifikasjon=None if raw.get("spesifikasjon") is None else str(raw["spesifikasjon"]),
    )


def _findings(result: Valideringsresultat) -> list[FindingResponse]:
    return [
        FindingResponse(
            sti=avvik.sti,
            melding=localize_text(avvik.melding),
            alvorlighet=avvik.alvorlighet,
            kode=avvik.kode,
            mva_kode=avvik.mva_kode,
            detaljer=localize_text(avvik.detaljer) if avvik.detaljer else None,
        )
        for avvik in result.avvik
    ]


def _elsewhere_response(
    filing: MvaFiling, current_fastsatt: Decimal | None
) -> ElsewhereResponse | None:
    # Only these rows have a detail, and a row this request has just made (a
    # check) never loaded the relationship: touching it would lazy-load
    # outside the async context.
    if filing.status not in (FilingStatus.ANNET_PROGRAM.value, FilingStatus.OPPHEVET.value):
        return None
    detail = filing.elsewhere
    if detail is None:
        return None
    # Against the books as they are now when the caller has just built the
    # melding, otherwise against Myntos's figure when the statement was made.
    # Both as booked, in øre, not as Myntos would report them: the other
    # program rounded each line by its own rule (Fiken cuts the øre off), so
    # its kroner and Myntos's can differ where the books do not.
    mine = current_fastsatt if current_fastsatt is not None else filing.fastsatt_merverdiavgift
    return ElsewhereResponse(
        filed_on=detail.filed_on,
        amount=detail.amount,
        voucher_id=detail.voucher_pk,
        withdrawn_at=detail.withdrawn_at.isoformat() if detail.withdrawn_at else None,
        difference=None if detail.amount is None else mine - detail.amount,
        agrees=elsewhere.agrees(mine, detail.amount),
    )


def _payment_response(payment: service.Payment | None) -> PaymentResponse | None:
    if payment is None:
        return None
    return PaymentResponse(
        voucher_id=payment.voucher_pk, voucher_no=payment.voucher_no, date=payment.date
    )


def _filing_response(
    filing: MvaFiling,
    *,
    current_hash: str | None = None,
    current_fastsatt: Decimal | None = None,
    settlement: service.Settlement | None = None,
    settlement_info: service.SettlementVoucherInfo | None = None,
    withdraw_result: elsewhere.WithdrawResult | None = None,
) -> FilingResponse:
    termin = service.termin_of_filing(filing)
    # A term recorded as filed elsewhere sent nothing from here, so there is
    # no answer from Skatteetaten to read; parsing the empty string would call
    # it unreadable, which reads as a refusal.
    sent_nothing = filing.status in (
        FilingStatus.ANNET_PROGRAM.value,
        FilingStatus.OPPHEVET.value,
    )
    result = (
        None
        if sent_nothing
        else melding_module.parse_validation(filing.validation_xml.encode("utf-8"))
    )
    settlement_voucher_no = (
        withdraw_result.settlement_voucher_no
        if withdraw_result is not None
        else (settlement_info.voucher_no if settlement_info is not None else None)
    )
    had_settlement_voucher = (
        withdraw_result.had_settlement_voucher if withdraw_result is not None else None
    )
    settlement_reversed = (
        withdraw_result.settlement_reversed
        if withdraw_result is not None
        else (settlement_info.is_reversed if settlement_info is not None else None)
    )
    reversal_voucher_id = (
        withdraw_result.reversal_voucher_id
        if withdraw_result is not None
        else (settlement_info.reversal_voucher_id if settlement_info is not None else None)
    )
    reversal_voucher_no = (
        withdraw_result.reversal_voucher_no
        if withdraw_result is not None
        else (settlement_info.reversal_voucher_no if settlement_info is not None else None)
    )
    return FilingResponse(
        id=filing.id,
        company_id=filing.company_id,
        year=filing.year,
        termin=filing.period_index,
        period_label=termin.label,
        category=filing.category,
        status=filing.status,
        fastsatt_merverdiavgift=filing.fastsatt_merverdiavgift,
        lines=[_snapshot_line(raw) for raw in filing.lines],
        merknad=filing.merknad,
        validation_status=filing.validation_status,
        validation_blocks=False if result is None else result.blocks_submission,
        findings=[] if result is None else _findings(result),
        validated_at=filing.validated_at.isoformat(),
        submitted_at=filing.submitted_at.isoformat() if filing.submitted_at else None,
        submitted_by_name=filing.submitted_by_name,
        altinn_instance_id=(
            None
            if is_pending_instance_marker(filing.altinn_instance_id)
            else filing.altinn_instance_id
        ),
        feedback_received_at=(
            filing.feedback_received_at.isoformat() if filing.feedback_received_at else None
        ),
        error=localize_text(filing.error) if filing.error else None,
        payment_kid=filing.payment_kid,
        payment_amount=filing.payment_amount,
        payment_due=filing.payment_due,
        payment_account=filing.payment_account,
        settlement_voucher_id=filing.settlement_transaction_pk,
        settlement_voucher_no=settlement_voucher_no,
        had_settlement_voucher=had_settlement_voucher,
        settlement_reversed=settlement_reversed,
        reversal_voucher_id=reversal_voucher_id,
        reversal_voucher_no=reversal_voucher_no,
        unpaid=settlement.unpaid if settlement is not None else None,
        paid_by=_payment_response(settlement.paid_by if settlement is not None else None),
        documents=[
            DocumentResponse(
                data_type=document.data_type,
                filename=document.filename,
                content_type=document.content_type,
                byte_size=document.byte_size,
            )
            for document in filing.documents
        ],
        matches_ledger=(
            None if current_hash is None or sent_nothing else filing.content_hash == current_hash
        ),
        elsewhere=_elsewhere_response(filing, current_fastsatt),
    )


async def _filing_response_with_settlement(
    db: DbSession,
    company: Company,
    filing: MvaFiling,
    *,
    settlement: service.Settlement | None = None,
) -> FilingResponse:
    info_map = (
        await service.settlement_voucher_info(db, company, [filing.settlement_transaction_pk])
        if filing.settlement_transaction_pk is not None
        else {}
    )
    return _filing_response(
        filing,
        settlement=settlement,
        settlement_info=(
            info_map.get(filing.settlement_transaction_pk)
            if filing.settlement_transaction_pk is not None
            else None
        ),
    )


async def _settings_response(
    db: DbSession, company: Company, setup: naering_module.Naeringer | None = None
) -> SettingsResponse:
    if setup is None:
        setup = await naering_module.load(db, company)
    second = None
    if setup.second is not None and setup.second.valid_from is not None:
        second = SecondNaeringResponse(
            category=setup.second.category.value,
            label=setup.second.label,
            period_type=setup.second.period_type.value,
            valid_from=setup.second.valid_from,
            accounts=[
                AccountRef(account_number=account.account_number, name=account.description)
                for account in await naering_module.second_accounts(db, company)
            ],
        )
    return SettingsResponse(
        period_type=setup.main.period_type.value,
        category=setup.main.category.value,
        period_types=[{"value": p.value, "label": p.label} for p in PeriodType],
        categories=[
            {"value": c.value, "label": naering_module.CATEGORY_LABELS[c]}
            for c in Meldingskategori
            if c in SUPPORTED_CATEGORIES
        ],
        second=second,
    )


def _naeringer_response(setup: naering_module.Naeringer) -> list[NaeringResponse]:
    return [
        NaeringResponse(
            category=chosen.category.value,
            label=chosen.label,
            period_type=chosen.period_type.value,
            is_main=chosen.is_main,
            valid_from=chosen.valid_from,
        )
        for chosen in setup.all
    ]


def _proposal_response(proposal: elsewhere.Proposal | None) -> ProposalResponse | None:
    if proposal is None:
        return None
    return ProposalResponse(
        voucher_id=proposal.voucher_pk,
        voucher_no=proposal.voucher_no,
        date=proposal.on,
        description=proposal.description,
        output_vat=proposal.output,
        input_vat=proposal.input,
        amount=proposal.amount,
        matches=proposal.matches,
    )


async def _snapshot_unit(db: DbSession, company: Company) -> Mapping[str, object] | None:
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    if snapshot is not None and isinstance(snapshot.unit, dict):
        return snapshot.unit
    return None


def _term_applicable(
    company: Company,
    termin: Termin,
    *,
    category: Meldingskategori,
    register_unit: Mapping[str, object] | None,
    has_records: bool,
) -> bool:
    """Whether ``termin`` belongs in the company's MVA overview / overdue checks.

    Terms before the company's VAT registration (or after deregistration /
    winding up) are omitted when nothing was booked, proposed, or filed for
    them. Completely unregistered companies keep their overview rows so the page
    can still explain why no ordinary melding is filed.
    """
    if company.wound_up_on is not None and termin.start > company.wound_up_on:
        return has_records
    if category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        return True
    if not company.vat_registered and company.vat_registered_until is None:
        return True
    if not vatstatus.was_registered_during(company, termin.start, termin.end):
        return has_records
    if not vatstatus.was_registered_during(
        company, termin.start, termin.end, register_unit=register_unit
    ):
        return has_records
    return True


def _is_overdue(
    company: Company,
    termin: Termin,
    deadline: date,
    closed: bool,
    today: date,
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
    register_unit: Mapping[str, object] | None = None,
    has_records: bool = False,
) -> bool:
    """Past the deadline with nothing filed: what the page marks «Over fristen».

    A term recorded as filed from another program is not overdue, which is
    half the reason the statement exists. A term outside the company's VAT
    registration window (or after winding up) is never overdue unless it
    actually holds booked VAT or a standing filing attempt.
    """
    if not company.has_orgnr or (
        company.wound_up_on is not None and termin.start > company.wound_up_on
    ):
        active = False
    elif category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        active = True
    elif not vatstatus.was_registered_during(company, termin.start, termin.end):
        active = False
    else:
        active = has_records or vatstatus.was_registered_during(
            company, termin.start, termin.end, register_unit=register_unit
        )
    return active and not closed and deadline < today


def _not_registered_message(company: Company, termin: Termin, *, en: bool = False) -> str:
    if not company.vat_registered and company.vat_registered_until is None:
        if en:
            return (
                "This company is not marked as registered in the Norwegian VAT Register. "
                "An unregistered company does not submit an ordinary VAT return "
                "(choose reverse charge for remote services purchased from abroad)."
            )
        return (
            "Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret. "
            "Et selskap som ikke er registrert, sender ikke ordinær mva-melding "
            "(velg omvendt avgiftsplikt for kjøp av fjernleverbare tjenester fra utlandet)."
        )
    if company.vat_registered_from is not None and termin.end < company.vat_registered_from:
        since = company.vat_registered_from.strftime("%d.%m.%Y")
        if en:
            return (
                f"This company was not VAT-registered during this period "
                f"(registered from {since}). "
                "Adjust 'VAT-registered from' if registration applied earlier."
            )
        return (
            f"Selskapet var ikke mva-registrert i denne terminen (registrert fra {since}). "
            "Juster «Mva-registrert fra» hvis registreringen gjaldt tidligere."
        )
    if company.vat_registered_until is not None and termin.start > company.vat_registered_until:
        until = company.vat_registered_until.strftime("%d.%m.%Y")
        if en:
            return (
                f"This company was not VAT-registered during this period "
                f"(registered through {until})."
            )
        return (
            f"Selskapet var ikke mva-registrert i denne terminen (registrert til og med {until})."
        )
    if en:
        return (
            "This company is not marked as registered in the Norwegian VAT Register "
            "for this period."
        )
    return "Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret for denne terminen."


def _blockers(
    company: Company,
    termin: Termin,
    melding: Melding | None,
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
    filed_elsewhere: bool = False,
) -> list[BlockerResponse]:
    """What stands between this period and a filing, as the backend sees it.

    The same checks the actions make, offered up front so the page can disable
    the button and say why instead of letting someone press it to find out.
    """
    en = is_english()
    blockers: list[BlockerResponse] = []
    if not company.has_orgnr:
        blockers.append(
            BlockerResponse(
                code="company_orgnr_required",
                message=(
                    (
                        "A private individual without an organisation number cannot register "
                        "for VAT or submit a VAT return."
                    )
                    if en
                    else (
                        "Privatperson uten organisasjonsnummer kan ikke registreres for mva "
                        "eller sende mva-melding."
                    )
                ),
            )
        )
    if filed_elsewhere:
        blockers.append(
            BlockerResponse(
                code="filed_elsewhere",
                message=(
                    (
                        "This period is marked as filed from another program. A new return from "
                        "Myntos would replace it at Skatteetaten; withdraw the mark first if "
                        "that is what you intend."
                    )
                    if en
                    else (
                        "Terminen er merket som sendt fra et annet program. En ny melding fra "
                        "Myntos ville erstattet den hos Skatteetaten; angre merkingen først hvis "
                        "det er det du vil."
                    )
                ),
            )
        )
    if (
        not vatstatus.was_registered_during(company, termin.start, termin.end)
        and category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ):
        blockers.append(
            BlockerResponse(
                code="not_vat_registered",
                message=_not_registered_message(company, termin, en=en),
            )
        )
    if not service.is_past(termin, _today()):
        end_str = termin.end.strftime("%d.%m.%Y")
        blockers.append(
            BlockerResponse(
                code="period_not_over",
                message=(
                    (
                        f"This period ends on {end_str}, and the return can be submitted "
                        "from the next day."
                    )
                    if en
                    else (f"Terminen slutter {end_str}, og meldingen kan sendes fra dagen etter.")
                ),
            )
        )
    if getattr(company, "is_test", False):
        blockers.append(
            BlockerResponse(
                code="test_company_forbidden",
                message=(
                    "Test companies cannot submit VAT returns to Skatteetaten or Altinn."
                    if en
                    else "Testforetak kan ikke sende inn mva-melding til Altinn eller Skatteetaten."
                ),
            )
        )
    if melding is None:
        blockers.append(
            BlockerResponse(
                code="not_buildable",
                message=(
                    "The ledger contains a VAT code that cannot be reported in this return type."
                    if en
                    else (
                        "Regnskapet har en mva-kode som ikke kan rapporteres i denne meldingstypen."
                    )
                ),
            )
        )
    return blockers


def _require_fileable(
    company: Company,
    termin: Termin,
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
) -> str:
    require_non_test_company(company, feature="Innsending og kontroll av MVA-melding")
    orgnr = require_company_orgnr(company, feature="MVA-melding")
    if (
        not vatstatus.was_registered_during(company, termin.start, termin.end)
        and category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ):
        raise NotVatRegisteredError(_not_registered_message(company, termin))
    if not service.is_past(termin, _today()):
        raise PeriodNotOverError(
            f"terminen slutter {termin.end.strftime('%d.%m.%Y')}; meldingen kan sendes fra "
            "dagen etter"
        )
    return orgnr


def _refuse_if_nothing_new(filings: list[MvaFiling], termin: Termin, content_hash: str) -> None:
    """A term already filed is filed again only to change it.

    Against the latest melding that reached Skatteetaten, not every one: after
    a correction, going back to the first figures is a change too. The hash is
    over the lines as reported, so øre that move no whole krone are not a
    change either (docs/integrations/mva.md, «Øre alone do not make a melding
    stale»).
    """
    filed = service.latest_filed(filings)
    if filed is not None and filed.content_hash == content_hash:
        raise NothingNewToFileError(
            f"meldingen for {termin.label} er sendt, og regnskapet sier det samme som da. "
            "En ny melding ville erstattet den med de samme tallene. Endrer du regnskapet "
            "for terminen, kan du sende en ny."
        )


def _refuse_if_filed_elsewhere(filings: list[MvaFiling], termin: Termin) -> None:
    """A term the previous program filed is not checked or sent from here.

    A second melding *replaces* the first at Skatteetaten, so sending one
    would overwrite the old program's with Myntos's figures, which during a
    parallel run are often not complete yet. Taking the statement back
    (``…/angre``) is how a correction from Myntos is meant.
    """
    if service.standing_elsewhere(filings) is not None:
        raise FiledElsewhereError(
            f"{termin.label} er merket som sendt fra et annet program; angre merkingen først "
            "hvis du vil sende en ny melding fra Myntos"
        )


def _submission_configured() -> bool:
    try:
        mva_integration.build_client()
    except mva_integration.MvaNotConfiguredError:
        return False
    return True


def _client() -> mva_integration.MvaMeldingClient:
    try:
        return mva_integration.build_client()
    except mva_integration.MvaNotConfiguredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innsending av mva-melding er ikke satt opp på denne installasjonen",
        ) from None


async def filer_name(db: DbSession, user: User) -> str:
    """Who the envelope says created the filing: ID-porten's name if we have it."""
    identity = await identity_service.government_identity_for(db, user.id)
    if identity is not None and identity.full_name:
        return identity.full_name
    return user.full_name


_filer_name = filer_name


def _xml_download(content: bytes, filename: str) -> Response:
    return file_response(
        content,
        media_type="application/xml",
        filename=filename,
        disposition="attachment",
        fallback="mva-melding.xml",
    )


async def lock_company_and_mva_filing(db: DbSession, company: Company, filing_id: int) -> MvaFiling:
    """Acquire canonical ``Company -> MvaFiling FOR UPDATE`` with fresh session state."""
    if filing_id < 1 or filing_id > _MAX_PG_INT32:
        raise FilingNotFoundError("fant ingen slik mva-melding")
    identity = sa_inspect(company).identity
    company_id: int = int(identity[0]) if identity else company.id
    await db.execute(select(Company.id).where(Company.id == company_id).with_for_update())
    await db.scalar(
        select(Company).where(Company.id == company_id).execution_options(populate_existing=True)
    )
    row: MvaFiling | None = await db.scalar(
        select(MvaFiling)
        .where(MvaFiling.id == filing_id, MvaFiling.company_id == company_id)
        .options(selectinload(MvaFiling.documents))
        .with_for_update(of=MvaFiling)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise FilingNotFoundError("fant ingen slik mva-melding")
    return row


async def resolve_locked_mva_target(
    db: DbSession, company: Company, filing: MvaFiling, termin: Termin
) -> tuple[naering_module.Naeringer, naering_module.Naering, str]:
    """Reload MVA næring setup and validate fileability for ``filing`` against fresh state."""
    setup = await naering_module.load(db, company)
    base_chosen = setup.get(filing.category) if setup.is_split else setup.main
    effective = await service.effective_naering_for_year(
        db, company, base_chosen, setup, termin.year
    )
    if effective.period_type is not termin.period_type:
        raise FiledLinesWouldMoveError(
            f"året {termin.year} har allerede sendte mva-meldinger med "
            f"«{effective.period_type.label.lower()}», så en melding med annen terminlengde "
            "kan ikke sendes for samme år"
        )
    chosen = replace(base_chosen, period_type=termin.period_type)
    if not chosen.has(termin):
        assert chosen.valid_from is not None  # noqa: S101 - has() is True without valid_from
        raise FiledLinesWouldMoveError(
            f"meldingen for {chosen.label.lower()} begynner "
            f"{chosen.valid_from.strftime('%d.%m.%Y')}, og {termin.label} er før det"
        )
    orgnr = _require_fileable(company, termin, category=chosen.category)
    return setup, chosen, orgnr


async def resolve_settlement_target(
    db: DbSession, company: Company, filing: MvaFiling, termin: Termin
) -> tuple[naering_module.Naeringer, naering_module.Naering]:
    """Resolve fresh ``(setup, chosen)`` for settling an already-filed ``MvaFiling``."""
    return await settlement_module.resolve_settlement_target(db, company, filing, termin)


_lookup_token = default_token_fetcher


async def _call_government_login_for(
    db: DbSession,
    user: User,
    *,
    missing: str,
    purpose: Any = None,
) -> tuple[Any, str]:
    """Dispatch through ``myntos.api.v1.mva.government_login_for`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.mva")
    fn: Callable[..., Awaitable[tuple[Any, str]]] = getattr(
        mod, "government_login_for", government_login_for
    )
    return await fn(db, user, missing=missing, purpose=purpose)


async def _call_exchange_id_porten_token(government_token: str) -> AltinnToken:
    """Dispatch through ``myntos.api.v1.mva.exchange_id_porten_token`` for test monkeypatches."""
    mod = sys.modules.get("myntos.api.v1.mva")
    fn: Callable[[str], Awaitable[AltinnToken]] = getattr(
        mod, "exchange_id_porten_token", exchange_id_porten_token
    )
    return await fn(government_token)


def _resolve_lookup_token_fn() -> Callable[[DbSession, Company, str], Awaitable[str]]:
    """Resolve ``myntos.api.v1.mva._lookup_token`` dynamically so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.mva")
    fn: Callable[[DbSession, Company, str], Awaitable[str]] = getattr(
        mod, "_lookup_token", _lookup_token
    )
    return fn


def _call_client() -> mva_integration.MvaMeldingClient:
    """Dispatch through ``myntos.api.v1.mva._client`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.mva")
    fn: Callable[[], mva_integration.MvaMeldingClient] = getattr(mod, "_client", _client)
    return fn()
