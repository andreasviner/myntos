"""Year overview and prior-year carry-forward / import routes for skattemelding."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_send,
    key_write,
)
from myntos.api.files import read_upload_capped
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import codes, naeringsspesifikasjon, prior_import, service
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from myntos.skattemelding.models import SkattemeldingStatus

from .auth_guards import lock_company_for_skattemelding_write
from .helpers import (
    _approved_skattemelding_systemuser,
    _attachment_response,
    _call_client,
    _call_today,
    _current_hash_for,
    _default_year,
    _filing_response,
    _finding,
    _personinntekt_response,
    _redact_text,
    _require_pid,
    _resolve_read_or_validate_auth,
    _submission_configured,
    _Year,
)
from .schemas import (
    CodeOptionResponse,
    DifferenceResponse,
    FetchPriorSkattemeldingPayload,
    FormueResponse,
    FormueValuationSummaryResponse,
    FritaksmetodenSummaryResponse,
    LandbrukSkattekortSummaryResponse,
    LinearAssetResponse,
    NonDepreciableAssetResponse,
    PostResponse,
    SaldoResponse,
    SavePriorValuesPayload,
    SkattemeldingPriorImportResponse,
    TempDiffOptionResponse,
    TemporaryDifferenceResponse,
    YearResponse,
)

router = APIRouter(tags=["skattemelding"])


async def _build_year_response(
    db: DbSession,
    *,
    company: Company,
    user: User,
    year: int,
) -> YearResponse:
    today = _call_today()
    filings = await service.filings_for(db, company, year)
    attachments = await service.list_attachments(db, company=company, year=year)
    prepared = await service.prepare(
        db,
        company=company,
        year=year,
        user=user,
        auditor_answer=filings[0].has_auditor if filings else None,
    )
    nsp = prepared.nsp
    code_year = nsp.effective_schema_year
    payout = naeringsspesifikasjon.payout(nsp)
    naeringstyper = (
        [
            CodeOptionResponse(code=item.code, name=item.name)
            for item in codes.codes(code_year, codes.NAERINGSTYPE)
        ]
        if nsp.is_enk
        else []
    )
    temp_diff_options = [
        TempDiffOptionResponse(
            code=item.code,
            name=item.name,
            tilleggskategori=item.tilleggskategori,
            adds=item.kategori == "tillegg",
        )
        for item in codes.codes(code_year, codes.TEMPORARY_DIFFERENCE)
        if not item.petroleum_only
        and item.allows(
            regnskapsplikt=nsp.regnskapsplikt.value,
            business_type=nsp.business_type.value,
        )
    ]
    sys_approved = await _approved_skattemelding_systemuser(db, company) is not None
    return YearResponse(
        company_id=company.id,
        year=year,
        supported_years=service.supported_years_for(company),
        organisation_form=company.organisation_form,
        year_closed=not any(f.code == "aret_er_apent" for f in nsp.findings),
        last_day=service.last_day(company, year),
        is_over=service.is_over(company, year, today),
        forhaandsfastsetting=service.is_final(company, year),
        likvidasjonsvederlag_forslag=payout,
        revisor_unknown=prepared.auditor.deleted,
        submission_available=(not getattr(company, "is_test", False) and _submission_configured()),
        systembruker_approved=sys_approved,
        regnskapsplikt=nsp.regnskapsplikt.value,
        rules=nsp.rules,
        has_auditor=prepared.auditor.has_auditor,
        auditor_name=prepared.auditor.name,
        posts=[
            PostResponse(
                category=p.category,
                code=p.code,
                name=p.name,
                amount=p.amount,
                subtracted=p.subtracted,
                accounts=list(p.accounts),
            )
            for p in nsp.posts
        ],
        saldi=[
            SaldoResponse(
                key=s.key,
                saldogruppe=s.saldogruppe,
                label=s.label,
                opening=s.opening,
                additions=s.additions,
                grants=s.grants,
                disposals=s.disposals,
                basis=s.basis,
                depreciation=s.depreciation,
                income=s.income,
                closing=s.closing,
                rate_percent=s.rate_percent,
            )
            for s in nsp.saldi
        ],
        permanent_differences=[
            DifferenceResponse(type=d.type, name=d.name, amount=d.amount, adds=d.adds)
            for d in nsp.permanent
        ],
        equity_opening=nsp.equity_opening,
        equity_changes=[
            DifferenceResponse(type=c.type, name=c.name, amount=c.amount, adds=c.adds)
            for c in nsp.equity_changes
        ],
        equity_closing=nsp.equity_closing,
        aarsresultat=nsp.result,
        tillegg=nsp.additions,
        fradrag=nsp.deductions,
        skattemessig_resultat=nsp.taxable_result,
        formue=FormueResponse(
            with_discount=prepared.formue.with_discount,
            without_discount=prepared.formue.without_discount,
            debt=prepared.formue.debt,
        ),
        findings=[_finding(f) for f in prepared.findings],
        blocked=prepared.blocked,
        filings=[
            _filing_response(
                f,
                current_hash=(
                    _current_hash_for(prepared, f)
                    if f.status == SkattemeldingStatus.VALIDERT.value
                    else None
                ),
                is_enk=nsp.is_enk,
            )
            for f in filings
        ],
        er_enk=nsp.is_enk,
        naeringstype_forslag=prepared.naeringstype_forslag,
        naeringstyper=naeringstyper,
        kommunenummer_forslag=prepared.kommunenummer_forslag,
        naeringsbeskrivelse_forslag=prepared.naeringsbeskrivelse_forslag,
        antall_maaneder_forslag=prepared.antall_maaneder_forslag,
        andel_innehaver_forslag=prepared.andel_innehaver_forslag,
        personinntekt=_personinntekt_response(prepared.personinntekt),
        landbruk_skattekort=(
            LandbrukSkattekortSummaryResponse(
                saved=prepared.farm_tax_card.saved,
                driftsenhet=prepared.farm_tax_card.driftsenhet,
                kommunenummer=prepared.farm_tax_card.kommunenummer,
                jordbrukskonto_aktiv=prepared.farm_tax_card.jordbrukskonto.aktiv,
                jordbruk_utgaaende_saldo=prepared.farm_tax_card.jordbrukskonto.utgaaende_saldo,
                jordbruk_skattemessig_effekt=(
                    prepared.farm_tax_card.jordbrukskonto.skattemessig_effekt
                ),
                toemmerkonto_aktiv=prepared.farm_tax_card.toemmerkonto.aktiv,
                toemmer_utgaaende_saldo=prepared.farm_tax_card.toemmerkonto.utgaaende_saldo,
                toemmer_skattemessig_effekt=(
                    prepared.farm_tax_card.toemmerkonto.skattemessig_effekt
                ),
                jordbruksfradrag_vilkaar_oppfylt=(
                    prepared.farm_tax_card.jordbruksfradrag.vilkaar_oppfylt
                ),
                jordbruksfradrag_totalt=prepared.farm_tax_card.jordbruksfradrag.totalt_fradrag,
                jordbruksfradrag_innehaver=(
                    prepared.farm_tax_card.jordbruksfradrag.innehaver_fradrag
                ),
                jordbruksfradrag_ektefelle=(
                    prepared.farm_tax_card.jordbruksfradrag.ektefelle_fradrag
                ),
                ektefelle_andel_prosent=(
                    prepared.farm_tax_card.jordbruksfradrag.ektefelle_andel_prosent
                ),
            )
            if prepared.farm_tax_card is not None
            else None
        ),
        linear_assets=[
            LinearAssetResponse(
                key=a.key,
                label=a.label,
                acquired_on=a.acquired_on,
                disposed_on=a.disposed_on,
                opening=a.opening,
                additions=a.additions,
                cost=a.cost,
                useful_life_years=a.useful_life_years,
                grants=a.grants,
                disposals=a.disposals,
                basis=a.basis,
                depreciation=a.depreciation,
                closing=a.closing,
            )
            for a in nsp.linear_assets
        ],
        non_depreciable_assets=[
            NonDepreciableAssetResponse(
                key=a.key,
                label=a.label,
                acquired_on=a.acquired_on,
                disposed_on=a.disposed_on,
                opening=a.opening,
                additions=a.additions,
                grants=a.grants,
                disposals=a.disposals,
                basis=a.basis,
                closing=a.closing,
            )
            for a in nsp.non_depreciable_assets
        ],
        attachments=[_attachment_response(a) for a in attachments],
        formue_valuations=[
            FormueValuationSummaryResponse(
                id=v.id,
                tax_year=v.tax_year,
                asset_kind=v.asset_kind,
                label=v.label,
                kommune_nr=v.kommune_nr,
                gnr_bnr=v.gnr_bnr,
                book_value=v.book_value,
                formue_value=v.formue_value,
            )
            for v in prepared.formue_valuations
        ],
        fritaksmetoden=(
            FritaksmetodenSummaryResponse(
                exempt_dividends=prepared.fritaksmetoden.exempt_dividends,
                taxable_three_percent=prepared.fritaksmetoden.taxable_three_percent,
                exempt_realized_gain=prepared.fritaksmetoden.exempt_realized_gain,
                non_deductible_realized_loss=prepared.fritaksmetoden.non_deductible_realized_loss,
                security_count=prepared.fritaksmetoden.security_count,
            )
            if prepared.fritaksmetoden is not None
            else None
        ),
        async_threshold_bytes=get_settings().skattemelding_async_threshold_bytes,
        fremfoert_underskudd=prepared.fremfoert_underskudd,
        midlertidige_forskjeller=[
            TemporaryDifferenceResponse(
                type=td.type,
                name=td.name,
                tilleggskategori=td.tilleggskategori,
                adds=td.adds,
                regnskapsmessig=td.regnskapsmessig,
                skattemessig=td.skattemessig,
                regnskapsmessig_forrige=td.regnskapsmessig_forrige,
                skattemessig_forrige=td.skattemessig_forrige,
                beskrivelse=td.beskrivelse,
                forskjell=td.forskjell,
                forskjell_forrige=td.forskjell_forrige,
                endring=td.endring,
            )
            for td in nsp.temporary_differences
        ],
        midlertidig_forskjell_endring=nsp.temporary_change,
        inngaaende_egenkapital_overstyring=prepared.opening_equity_override,
        midlertidig_forskjellstyper=temp_diff_options,
        prior_import_source=dict(prepared.prior_import_source),
    )


@router.get("/companies/{company_id}/skattemelding", openapi_extra=KEY_READ)
async def year_overview(
    context: CurrentCompany, user: CurrentUser, db: DbSession, aar: _Year = None
) -> YearResponse:
    """An aksjeselskap's or enkeltpersonforetak's næringsspesifikasjon for one income year.

    The næringsspesifikasjon is the part of the yearly tax return (the
    skattemelding) that comes from the books: the result and the balance summed
    per post of Skatteetaten's list (the post each account is grouped on in
    the chart of accounts), the saldo specification from the fixed-asset
    register, the permanent and temporary differences between book and taxable
    result (for AS), the equity reconciliation, and (for ENK) beregnet
    personinntekt with skjermingsgrunnlag and omløpsmiddel specifications. Read
    it before the person checks it with Skatteetaten.

    ``aar`` is the income year, last year when left out. Amounts are decimal
    strings in kroner. ``aarsresultat``, ``tillegg``, ``fradrag`` and
    ``skattemessig_resultat`` are computed the way Skatteetaten computes them,
    and are shown, never sent: Skatteetaten derives them itself.
    ``formue`` is what the skattemelding will state (for AS) or transfer (for
    ENK) as assets (``with_discount`` the ones that get the valuation discount)
    and debt, in whole kroner; real estate and shares are left out and named in
    ``findings``.

    For an enkeltpersonforetak (``er_enk`` true), ``personinntekt`` holds the
    computed skjermingsgrunnlag lines, skjermingsrente, skjermingsfradrag,
    finance adjustments and beregnet personinntekt (skatteloven § 12-10 ff.),
    while ``naeringstyper``, ``naeringstype_forslag``, ``kommunenummer_forslag``,
    ``naeringsbeskrivelse_forslag`` and ``antall_maaneder_forslag`` suggest the
    check inputs.

    ``findings`` say what stops the check (``severity`` ``feil``, with
    ``blocked`` true) and what to read (``merknad``). Each ``code`` is stable;
    the ``message`` says what to do, in Norwegian. The common ones:
    ``aret_er_apent`` (close the year first), ``konto_uten_post`` (an account
    with a balance and no post), ``revisor_ukjent`` (fetch the company from
    Enhetsregisteret), ``post_ikke_tillatt`` (a post not allowed for the
    company's organisation form and regnskapsplikt).

    **A wound-up AS's last year** (the company was dissolved, oppløst,
    and its books end on ``last_day`` instead of 31 December; set with ``POST
    /companies/{company_id}/arsavslutning/opplosning``) has
    ``forhaandsfastsetting`` true: its skattemelding is filed as soon as
    ``last_day`` is past, before the ordinary assessment, as
    skatteforvaltningsloven § 8-2 asks. ``likvidasjonsvederlag_forslag`` is
    what the books say the shareholders were paid when it was dissolved (the
    equity that left other than through the result), for the person to
    confirm; the merknad ``utbetaling_ved_opplosning`` says the same.
    ``revisor_unknown`` is true when Enhetsregisteret has deleted the company
    and no longer lists its roles (merknad ``revisor_ukjent_slettet``): the
    check then asks whether it had a revisor. ``filings`` are the year's checks and
    submissions, newest first, as ``GET
    /companies/{company_id}/skattemelding/innsendinger/{filing_id}`` describes
    them; ``matches_books`` on a checked one says whether the books still
    build what was checked.

    Refusals: 404 ``financial_year_not_found``; 422
    ``skattemelding_year_not_supported`` for a year Myntos has no schema for
    (``supported_years`` in a successful answer lists them). Needs
    ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    year = aar if aar is not None else _default_year(company, _call_today())
    return await _build_year_response(db, company=company, user=user, year=year)


@router.put(
    "/companies/{company_id}/skattemelding/fjoraret",
    openapi_extra=key_write("oppdatere fjorårets verdier for skattemeldingen"),
)
async def save_prior_year_values(
    payload: SavePriorValuesPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> YearResponse:
    """Save prior-year carry-forward values (underskudd, midlertidige forskjeller, IB EK).

    Persists ``fremfoert_underskudd`` (sent in ``underskuddTilFremfoering`` when
    Skatteetaten's draft has no section yet), ``midlertidige_forskjeller``
    (emitted in ``naeringsspesifikasjon`` and included in ``skattemessig_resultat``),
    and optional ``inngaaende_egenkapital_overstyring``.

    Does not touch the general ledger or contact Skatteetaten. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields_set = payload.model_fields_set
    temp_inputs = (
        [
            naeringsspesifikasjon.TemporaryDifferenceInput(
                type=item.type,
                regnskapsmessig=item.regnskapsmessig,
                skattemessig=item.skattemessig,
                regnskapsmessig_forrige=item.regnskapsmessig_forrige,
                skattemessig_forrige=item.skattemessig_forrige,
                beskrivelse=item.beskrivelse,
            )
            for item in payload.midlertidige_forskjeller
        ]
        if payload.midlertidige_forskjeller is not None
        else None
    )
    await service.upsert_grunnlag(
        db,
        company=context.company,
        year=payload.aar,
        user_id=user.id,
        fremfoert_underskudd=payload.fremfoert_underskudd,
        set_fremfoert_underskudd="fremfoert_underskudd" in fields_set,
        midlertidige_forskjeller=temp_inputs,
        inngaaende_egenkapital_overstyring=payload.inngaaende_egenkapital_overstyring,
        set_inngaaende_egenkapital="inngaaende_egenkapital_overstyring" in fields_set,
    )
    return await _build_year_response(db, company=context.company, user=user, year=payload.aar)


@router.post(
    "/companies/{company_id}/skattemelding/importer-fjoraret",
    openapi_extra=key_write("importere fjorårets skattemelding og næringsspesifikasjon fra fil"),
)
async def import_prior_year_skattemelding(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    files: Annotated[list[UploadFile], File(...)],
    aar: Annotated[int | None, Form(ge=2000, le=2100)] = None,
) -> SkattemeldingPriorImportResponse:
    """Import prior-year skattemelding / næringsspesifikasjon XML or ZIP files.

    Accepts standalone ``naeringsspesifikasjon`` XML, ``skattemeldingUpersonlig``
    / ``skattemeldingPersonlig`` XML, Skatteetaten Request/Response envelopes
    (base64 ``<dokument>``), or a ZIP archive containing them.

    Carries forward:
    - Saldogruppe closing balances (a, b, c, c2, d, j) and gevinst- og tapskonto
      into the fixed-asset register's opening balances for ``aar`` (when open).
    - ``midlertidigForskjell`` rows (shifting prior year's closing values into
      ``ForrigeInntektsaar``).
    - ``fremfoerbartUnderskuddIInntekt`` into ``fremfoert_underskudd``.
    - Prior year's closing equity into ``inngaaende_egenkapital_overstyring``.

    Does not post vouchers or contact Skatteetaten. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    year = aar if aar is not None else _default_year(company, _call_today())
    service.require_supported(year, company=company)

    if len(files) > prior_import._MAX_UPLOAD_FILES:
        raise InvalidSkattemeldingImportError(
            f"du kan laste opp høyst {prior_import._MAX_UPLOAD_FILES} filer om gangen"
        )
    uploads: list[tuple[str, bytes]] = []
    total_bytes = 0
    for upload in files:
        remaining = prior_import._MAX_UNPACKED_BYTES - total_bytes
        if remaining <= 0:
            raise InvalidSkattemeldingImportError(
                "opplastede filer overstiger maksgrensen på 25 MB samlet"
            )
        data = await read_upload_capped(upload, max_bytes=remaining)
        if len(data) > remaining:
            raise InvalidSkattemeldingImportError(
                "opplastede filer overstiger maksgrensen på 25 MB samlet"
            )
        total_bytes += len(data)
        uploads.append((upload.filename or "skattemelding.xml", data))

    imported = prior_import.parse_prior_year_documents(
        uploads,
        for_year=year,
        expected_orgnr=company.orgnr,
        source="xml_upload",
    )
    row, notes, saldi_imported = await service.apply_prior_year_import(
        db,
        company=company,
        year=year,
        user_id=user.id,
        imported=imported,
    )
    overview = await _build_year_response(db, company=company, user=user, year=year)
    return SkattemeldingPriorImportResponse(
        source=imported.source,
        source_year=imported.source_year,
        saldi_imported=saldi_imported,
        temp_diffs_imported=len(row.midlertidige_forskjeller or []),
        fremfoert_underskudd=row.fremfoert_underskudd,
        inngaaende_egenkapital=row.inngaaende_egenkapital_overstyring,
        notes=notes,
        overview=overview,
    )


@router.post(
    "/companies/{company_id}/skattemelding/hent-fjoraret",
    openapi_extra=key_send(
        "hente fjorårets skattemelding fra Skatteetaten",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def fetch_prior_year_from_skatteetaten(
    payload: FetchPriorSkattemeldingPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SkattemeldingPriorImportResponse:
    """Fetch last year's assessed skattemelding from Skatteetaten and carry values forward.

    Uses the caller's active ID-porten login (``purpose="skattemelding"``) when
    present; for an aksjeselskap (AS) with an approved Altinn 3 systembruker
    covering ``app_skd_formueinntekt-skattemelding-v2``, falls back to
    Maskinporten systembruker without requiring ID-porten. ENK always requires
    ID-porten because it fetches on the owner's fødselsnummer. For an agent
    key, the request always waits on /godkjenning/ (``key_send(...,
    id_porten=True)``).

    Fetches ``aar - 1`` (``fastsatt`` or ``gjeldende``) from Skatteetaten's API
    on the company's orgnr (AS) or the logged-in owner's fødselsnummer (ENK).
    If Myntos also holds a prior-year filing for ``aar - 1``, its
    næringsspesifikasjon is merged so saldogrupper, midlertidige forskjeller,
    fremførbart underskudd, and closing equity are all carried into ``aar``.

    Does not submit anything to Skatteetaten. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Henting av skattemelding fra Skatteetaten")
    orgnr = require_company_orgnr(company, feature="Skattemelding for næringsdrivende (AS/ENK)")
    year = payload.aar
    prior_year = year - 1
    service.require_supported(year, company=company)

    auth = await _resolve_read_or_validate_auth(
        db,
        company,
        user,
        missing="Logg inn med ID-porten for å hente fjorårets skattemelding fra Skatteetaten.",
    )
    er_enk = service.is_enk(company)
    identifier = _require_pid(auth.attempt) if er_enk else orgnr
    company_id = company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None
    client = _call_client()
    await release_db_before_io(db)

    fetched_docs: list[tuple[str, bytes]] = []
    try:
        try:
            if auth.systemuser_org is not None:
                raw_xml = await client.fetch(
                    inntektsaar=prior_year,
                    identifier=identifier,
                    variant="fastsatt",
                    id_porten_token=auth.id_porten_token,
                    systemuser_org=auth.systemuser_org,
                    external_ref=auth.external_ref,
                )
            else:
                raw_xml = await client.fetch(
                    inntektsaar=prior_year,
                    identifier=identifier,
                    variant="fastsatt",
                    id_porten_token=auth.id_porten_token,
                )
            fetched_docs.append((f"skattemelding-{prior_year}-fastsatt.xml", raw_xml))
        except skattemelding_integration.SkatteetatenError as first_err:
            if first_err.status_code in (403, 404):
                if auth.systemuser_org is not None:
                    raw_xml = await client.fetch(
                        inntektsaar=prior_year,
                        identifier=identifier,
                        variant="gjeldende",
                        id_porten_token=auth.id_porten_token,
                        systemuser_org=auth.systemuser_org,
                        external_ref=auth.external_ref,
                    )
                else:
                    raw_xml = await client.fetch(
                        inntektsaar=prior_year,
                        identifier=identifier,
                        variant="gjeldende",
                        id_porten_token=auth.id_porten_token,
                    )
                fetched_docs.append((f"skattemelding-{prior_year}-gjeldende.xml", raw_xml))
            else:
                raise
    except (skattemelding_integration.SkatteetatenError, MaskinportenError) as err:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=_redact_text(
                f"Klarte ikke å hente skattemelding for {prior_year} fra Skatteetaten: {err}"
            ),
        ) from None

    # Re-lock User -> Company FOR NO KEY UPDATE post-I/O and verify live auth,
    # membership, 2FA, open non-test company, orgnr, and organisation form before writing.
    company, _, user = await lock_company_for_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature="Henting av skattemelding fra Skatteetaten",
        expected_orgnr=orgnr,
        expected_is_enk=er_enk,
    )

    # Also include prior-year næringsspesifikasjon from Myntos's own filing history if present.
    prior_filings = await service.filings_for(db, company, prior_year)
    latest_prior = service.latest_filed(prior_filings) or (
        prior_filings[0] if prior_filings else None
    )
    if latest_prior is not None and latest_prior.request_xml:
        fetched_docs.append(
            (f"myntos-{prior_year}-request.xml", latest_prior.request_xml.encode("utf-8"))
        )

    imported = prior_import.parse_prior_year_documents(
        fetched_docs,
        for_year=year,
        expected_orgnr=company.orgnr,
        source="skatteetaten_api",
    )
    row, notes, saldi_imported = await service.apply_prior_year_import(
        db,
        company=company,
        year=year,
        user_id=user.id,
        imported=imported,
    )
    overview = await _build_year_response(db, company=company, user=user, year=year)
    return SkattemeldingPriorImportResponse(
        source=imported.source,
        source_year=imported.source_year,
        saldi_imported=saldi_imported,
        temp_diffs_imported=len(row.midlertidige_forskjeller or []),
        fremfoert_underskudd=row.fremfoert_underskudd,
        inngaaende_egenkapital=row.inngaaende_egenkapital_overstyring,
        notes=notes,
        overview=overview,
    )
