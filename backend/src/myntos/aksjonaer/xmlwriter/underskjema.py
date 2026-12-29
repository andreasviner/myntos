"""Skatteetaten RF-1086-U Underskjema XML builder (skjemanummer="923") and filing bundle."""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal

from myntos.aksjonaer.codes import (
    OVERDRAGELSE_SUBTYPES,
    EventLineRole,
    EventType,
    ShareholderKind,
)
from myntos.aksjonaer.compute import (
    ComputedShareClass,
    ShareholderYearEvent,
    ShareholderYearState,
    event_details,
)
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.xmlwriter.common import (
    _ZERO,
    BuiltFilingXml,
    ContactInfo,
    _add,
    _clean_xml_text,
    _dec_d,
    _event_dt,
    _fmt_decimal,
    _grp,
    _no_isin_d,
    _serialise,
    _split_address,
    _str_d,
)
from myntos.aksjonaer.xmlwriter.hovedskjema import build_hovedskjema
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr

_COUNTRY_2 = re.compile(r"^[A-Z]{2}$")


def _par_delta_for_line(
    computed: ComputedShareClass,
    event_after_map: dict[int, tuple[int, Decimal]],
    se: ShareholderYearEvent,
) -> Decimal:
    """Resolve par-value change per share matching Hovedskjema Post 15/17.

    Par-value events often store ``line.shares == 0`` because share counts do not
    change; falling back to ``ev.total_amount / shares_at`` ensures Underskjema
    Post 27/29 never emits ``0`` when Hovedskjema reports a positive par delta.
    """
    ev = se.event
    if ev.amount_per_share is not None:
        return ev.amount_per_share
    amt = se.line.amount or _ZERO
    if se.line.shares > 0:
        return amt / Decimal(se.line.shares)
    shares_at, par_after = event_after_map.get(ev.id, (0, _ZERO))
    shares_before, par_before = computed.event_before_state.get(ev.id, (0, _ZERO))
    effective_shares = shares_at if shares_at > 0 else shares_before
    if effective_shares > 0 and ev.total_amount is not None:
        return ev.total_amount / Decimal(effective_shares)
    if effective_shares > 0:
        return abs(par_after - par_before)
    return _ZERO


def build_underskjema(
    computed: ComputedShareClass,
    state: ShareholderYearState,
    company: Company,
) -> str:
    """Build Skatteetaten RF-1086-U Underskjema XML for one shareholder."""
    sc = computed.share_class
    holder = state.shareholder
    root = ET.Element(
        "Skjema",
        {
            "skjemanummer": "923",
            "spesifikasjonsnummer": "12232",
            "blankettnummer": "RF-1086-U",
            "tittel": "Aksjonærregisteroppgaven - underskjema",
            "gruppeid": "3983",
            "etatid": "974761076",
        },
    )

    orgnr = require_company_orgnr(company, feature="Aksjonærregisteroppgaven (RF-1086)")
    top = _grp(root, "SelskapsOgAksjonaropplysninger-grp-3987", gruppeid="3987")
    sid = _grp(top, "Selskapsidentifikasjon-grp-3986", gruppeid="3986")
    _add(sid, "EnhetOrganisasjonsnummer-datadef-18", orid="18", text=orgnr)
    _add(sid, "AksjeType-datadef-17659", orid="17659", text=sc.code)
    c_isin = _clean_xml_text(sc.isin)[:35]
    if c_isin:
        _add(sid, "EnhetISINNummer-datadef-17513", orid="17513", text=c_isin)
    _add(sid, "Inntektsar-datadef-692", orid="692", text=str(computed.year))

    aksj = _grp(top, "NorskUtenlandskAksjonar-grp-3988", gruppeid="3988")
    # Skatteetaten rule: emit at most ONE identifier (fnr OR orgnr OR UTL id).
    h_fnr = _clean_xml_text(holder.national_id)
    h_org = _clean_xml_text(holder.orgnr)
    h_utl = _clean_xml_text(holder.foreign_id)
    if holder.kind == ShareholderKind.PERSON.value and h_fnr:
        _add(aksj, "AksjonarFodselsnummer-datadef-1156", orid="1156", text=h_fnr)
    elif holder.kind == ShareholderKind.SELSKAP.value and h_org:
        _add(aksj, "AksjonarOrganisasjonsnummer-datadef-7597", orid="7597", text=h_org)
    elif holder.kind == ShareholderKind.UTENLANDSK.value and h_utl:
        _add(
            aksj,
            "AksjonarUtenlandskIdenifikasjonsnummer-datadef-26626",
            orid="26626",
            text=h_utl,
        )

    h_name = _clean_xml_text(holder.name)[:35]
    if h_name:
        _add(aksj, "AksjonarNavn-datadef-1153", orid="1153", text=h_name)
    h_postal = _clean_xml_text(holder.postal_code)[:15]
    if h_postal:
        _add(
            aksj,
            "AksjonarPostnummer-datadef-7598",
            orid="7598",
            text=h_postal,
        )
    h_city = _clean_xml_text(holder.city)[:35]
    if h_city:
        _add(aksj, "AksjonarPoststed-datadef-7599", orid="7599", text=h_city)
    h_country = _clean_xml_text(holder.country_code).upper()
    if _COUNTRY_2.match(h_country):
        _add(
            aksj,
            "AksjonarLandkode-datadef-17740",
            orid="17740",
            text=h_country,
        )
    for addr_line in _split_address(holder.address):
        addr_grp = _grp(aksj, "Adresse-grp-7722", gruppeid="7722")
        _add(addr_grp, "AksjonarAdresse-datadef-1154", orid="1154", text=addr_line)

    # Antall aksjer, utbytte og tilbakebetaling (Post 20, 21, 22).
    ant_utb = _grp(
        root,
        "AntallAksjerUtbytteOgTilbakebetalingAvTidligereInnbetaltKapit-grp-3990",
        gruppeid="3990",
    )
    ant_grp = _grp(ant_utb, "AntallAksjerPerAksjonar-grp-3989", gruppeid="3989")
    _add(
        ant_grp, "AksjerAntallFjoraret-datadef-29168", orid="29168", text=str(state.opening_shares)
    )
    _add(
        ant_grp, "AksjonarAksjerAntall-datadef-17741", orid="17741", text=str(state.closing_shares)
    )

    div_entries = [se for se in state.events if se.event.event_type == EventType.UTBYTTE.value]
    wt_country: str | None = None
    wt_rate: int | None = None
    for se in div_entries:
        u_grp = _grp(ant_utb, "UtdeltUtbyttePerAksjonar-grp-3991", gruppeid="3991")
        _add(
            u_grp,
            "Aksjeutbytte-datadef-29169",
            orid="29169",
            text=_fmt_decimal(se.line.amount or _ZERO),
        )
        _add(u_grp, "AksjerUtbytteAntall-datadef-17742", orid="17742", text=str(se.line.shares))
        _add(
            u_grp,
            "AksjerUtbytteTidspunkt-datadef-17769",
            orid="17769",
            text=_event_dt(computed, se.event),
        )
        if se.line.withholding_tax is not None:
            wt_whole = int(se.line.withholding_tax.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            _add(u_grp, "Kildeskatt-datadef-17743", orid="17743", text=str(wt_whole))
            raw_country = _clean_xml_text(se.line.withholding_tax_country).upper()
            line_country = raw_country if _COUNTRY_2.match(raw_country) else None
            raw_rate = se.line.withholding_tax_rate
            line_rate = raw_rate if (raw_rate is not None and 0 <= raw_rate <= 100) else None
            if line_country is not None and line_rate is not None:
                if (
                    wt_country is not None
                    and wt_rate is not None
                    and (line_country != wt_country or line_rate != wt_rate)
                ):
                    raise InvalidAksjonaerDataError(
                        f"Aksjonæren «{holder.name}» har ulike kildeskattesatser eller "
                        "landkoder på flere utbytter i samme år. Skatteetatens RF-1086-U "
                        "tillater bare en kildeskattesats og landkode per aksjonær i året."
                    )
                wt_country = line_country
                wt_rate = line_rate
        _add(u_grp, "AutomatiskMotregningOnskerIkke-datadef-37159", orid="37159", text="0")

    if wt_country and wt_rate is not None:
        ks_grp = _grp(ant_utb, "UtdeltUtbytteKildeskatt-grp-9347", gruppeid="9347")
        _add(ks_grp, "KildeskattLandkode-datadef-17744", orid="17744", text=wt_country)
        _add(ks_grp, "KildeskattProsent-datadef-2280", orid="2280", text=str(wt_rate))

    # Post 22: Tilbakebetaling av tidligere innbetalt kapital.
    post22 = [
        se for se in state.events if se.event.event_type == EventType.TILBAKEBETALING_KAPITAL.value
    ]
    if post22:
        p22_wrap = _grp(
            ant_utb, "TilbakebetalingAvTidligereInnbetaltKapital-grp-7633", gruppeid="7633"
        )
        for se in post22:
            row = _grp(
                p22_wrap, "TilbakebetalingAvTidligereInnbetaltKapital-grp-7865", gruppeid="7865"
            )
            _add(
                row,
                "KapitalTidligereInnbetaltTilbakebetaling-datadef-30396",
                orid="30396",
                text=_fmt_decimal(se.line.amount or _ZERO),
            )
            _add(
                row,
                "KapitalTidligereInnbetaltTilbakebetaltHendelsestype-datadef-36658",
                orid="36658",
                text=(se.event.subtype or "10").strip().upper(),
            )
            _add(
                row,
                "KapitalTidligereInnbetaltTilbakebetalingDato-datadef-30397",
                orid="30397",
                text=_event_dt(computed, se.event),
            )

    # Post 23: Tilgang (stiftelse, nyemisjon, kjøp/arv/gave/kontinuitet/omdanning).
    post23 = [
        se
        for se in state.events
        if se.line.shares > 0
        and (
            se.event.event_type in (EventType.STIFTELSE.value, EventType.NYEMISJON.value)
            or (
                se.event.event_type == EventType.OVERDRAGELSE.value
                and se.line.role == EventLineRole.MOTTAKER.value
            )
        )
    ]
    if post23:
        tr_wrap = _grp(root, "Transaksjoner-grp-3992", gruppeid="3992")
        kjop_wrap = _grp(tr_wrap, "KjopArvGaveStiftelseNyemisjonMv-grp-3993", gruppeid="3993")
        for se in post23:
            row = _grp(kjop_wrap, "AntallAksjerITilgang-grp-3998", gruppeid="3998")
            if se.event.event_type == EventType.OVERDRAGELSE.value:
                in_code, _, _ = OVERDRAGELSE_SUBTYPES.get(
                    (se.event.subtype or "salg").strip().casefold(), ("K", "R", "")
                )
            else:
                in_code = (se.event.subtype or "N").strip().upper()
            _add(row, "AksjerKjopAntall-datadef-12153", orid="12153", text=str(se.line.shares))
            _add(row, "AksjeErvervType-datadef-17745", orid="17745", text=in_code)
            _add(
                row,
                "AksjerErvervsdato-datadef-17746",
                orid="17746",
                text=_event_dt(computed, se.event),
            )
            if se.line.amount is not None:
                _add(
                    row,
                    "AksjeAnskaffelsesverdi-datadef-17636",
                    orid="17636",
                    text=_fmt_decimal(se.line.amount),
                )
            if se.line.counterparty_national_id:
                _add(
                    row,
                    "AksjonarTidligereFodselsnummer-datadef-26530",
                    orid="26530",
                    text=se.line.counterparty_national_id,
                )
            elif se.line.counterparty_orgnr:
                _add(
                    row,
                    "AksjonarTidligereOrganisasjonsnummer-datadef-26531",
                    orid="26531",
                    text=se.line.counterparty_orgnr,
                )

    # Post 24: Tilgang ved fondsemisjon (nye aksjer) / splitt / skattefri fusjon-fisjon / SD_INN.
    post24 = [
        se
        for se in state.events
        if se.line.shares > 0
        and (
            se.event.event_type
            in (
                EventType.SPLITT.value,
                EventType.FUSJON_TILGANG.value,
                EventType.FISJON_TILGANG.value,
            )
            or (
                se.event.event_type == EventType.FONDSEMISJON.value
                and (se.event.subtype or "nye_aksjer").strip().casefold() == "nye_aksjer"
            )
            or (
                se.event.event_type == EventType.KLASSEENDRING.value
                and (se.event.subtype or "SD_INN").strip().upper() == "SD_INN"
            )
        )
    ]
    if post24:
        p24_wrap = _grp(
            root,
            "FondsemisjonSplittSkattefriFusjonFisjonSammenslaingDelingAv-grp-3994",
            gruppeid="3994",
        )
        for se in post24:
            d = event_details(se.event)
            row = _grp(p24_wrap, "AntallAksjerITilgangIfmOmfordeling-grp-3999", gruppeid="3999")
            if se.event.event_type == EventType.SPLITT.value:
                code = "S"
            elif se.event.event_type == EventType.FONDSEMISJON.value:
                code = "E"
            elif se.event.event_type == EventType.FUSJON_TILGANG.value:
                code = (se.event.subtype or "").strip().upper() or "U"
            elif se.event.event_type == EventType.FISJON_TILGANG.value:
                code = (se.event.subtype or "").strip().upper() or "I"
            else:
                code = "SD"
            _add(
                row,
                "AksjerTilgangFondsemisjonMvAntall-datadef-17748",
                orid="17748",
                text=str(se.line.shares),
            )
            _add(row, "AksjerTilgangFondsemisjonMvType-datadef-17749", orid="17749", text=code)
            _add(
                row,
                "AksjerTilgangFondsemisjonMvTidspunkt-datadef-17750",
                orid="17750",
                text=_event_dt(computed, se.event),
            )
            cp_orgnr = _str_d(d, "counterparty_orgnr")
            cp_isin = _no_isin_d(d, "counterparty_isin")
            cp_class = _str_d(d, "counterparty_share_class")
            cp_par = _dec_d(d, "counterparty_par_value")
            if cp_orgnr:
                _add(
                    row,
                    "EnhetOverdragendeFondsemisjonMvOrganisasjonsnummer-datadef-17683",
                    orid="17683",
                    text=cp_orgnr,
                )
            if cp_isin:
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvISIN-datadef-17684",
                    orid="17684",
                    text=cp_isin,
                )
            if cp_class:
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvAksjetype-datadef-19905",
                    orid="19905",
                    text=cp_class,
                )
            if cp_par is not None:
                _add(
                    row,
                    "AksjerFondsemisjonPalydende-datadef-23968",
                    orid="23968",
                    text=_fmt_decimal(cp_par, max_decimals=6),
                )

    # Post 25: Avgang (salg, arv, gave, kontinuitet, likvidasjon, partiell likvidasjon).
    post25 = [
        se
        for se in state.events
        if se.line.shares > 0
        and (
            se.event.event_type == EventType.LIKVIDASJON.value
            or (
                se.event.event_type == EventType.OVERDRAGELSE.value
                and se.line.role == EventLineRole.AVGIVER.value
            )
        )
    ]
    if post25:
        p25_wrap = _grp(
            root, "SalgArvGaveLikvidasjonPartiellLikvidasjonMv-grp-3995", gruppeid="3995"
        )
        for se in post25:
            row = _grp(p25_wrap, "AksjerIAvgang-grp-4002", gruppeid="4002")
            if se.event.event_type == EventType.LIKVIDASJON.value:
                out_code = (se.event.subtype or "L").strip().upper()
            else:
                _, out_code, _ = OVERDRAGELSE_SUBTYPES.get(
                    (se.event.subtype or "salg").strip().casefold(), ("K", "R", "")
                )
            _add(
                row, "AksjerArvMvOmsattAntall-datadef-17752", orid="17752", text=str(se.line.shares)
            )
            _add(row, "AksjerArvMvOmsattType-datadef-17753", orid="17753", text=out_code)
            _add(
                row,
                "AksjerArvMvOmsattTidspunkt-datadef-17754",
                orid="17754",
                text=_event_dt(computed, se.event),
            )
            if se.line.amount is not None:
                _add(
                    row,
                    "AksjerArvMvOmsatt-datadef-17755",
                    orid="17755",
                    text=_fmt_decimal(se.line.amount),
                )
            if se.line.counterparty_national_id:
                _add(
                    row,
                    "AksjonarOvertakendeFodselsnummer-datadef-26532",
                    orid="26532",
                    text=se.line.counterparty_national_id,
                )
            elif se.line.counterparty_orgnr:
                _add(
                    row,
                    "AksjonarOvertakendeOrganisasjonsnummer-datadef-26533",
                    orid="26533",
                    text=se.line.counterparty_orgnr,
                )

    # Post 26: Avgang ved spleis / skattefri fusjon-fisjon / SD_UT.
    post26 = [
        se
        for se in state.events
        if se.line.shares > 0
        and (
            se.event.event_type
            in (
                EventType.SPLEIS.value,
                EventType.FUSJON_AVGANG.value,
                EventType.FISJON_AVGANG.value,
            )
            or (
                se.event.event_type == EventType.KLASSEENDRING.value
                and (se.event.subtype or "").strip().upper() == "SD_UT"
            )
        )
    ]
    if post26:
        p26_wrap = _grp(root, "SpleisSkattefriFusjonOgSkattefriFisjon-grp-3996", gruppeid="3996")
        for se in post26:
            d = event_details(se.event)
            row = _grp(p26_wrap, "AntallAksjerIAvgangVedOmfordeling-grp-4003", gruppeid="4003")
            if se.event.event_type == EventType.SPLEIS.value:
                code = "V"
            elif se.event.event_type == EventType.FUSJON_AVGANG.value:
                code = (se.event.subtype or "").strip().upper() or "U"
            elif se.event.event_type == EventType.FISJON_AVGANG.value:
                code = (se.event.subtype or "").strip().upper() or "I"
            else:
                code = "SD"
            _add(
                row,
                "AksjerSpleisMvAvgangAntall-datadef-24007",
                orid="24007",
                text=str(se.line.shares),
            )
            _add(row, "AksjerSpleisMvType-datadef-17758", orid="17758", text=code)
            _add(
                row,
                "AksjerSpleisMvTidspunkt-datadef-17759",
                orid="17759",
                text=_event_dt(computed, se.event),
            )
            if code != "V":
                # For trekantfusjon/-fisjon, Post 26 records the parent (vederlagsutsteder).
                parent_orgnr = _str_d(d, "parent_orgnr")
                target_org = parent_orgnr or _str_d(d, "counterparty_orgnr")
                target_isin = _no_isin_d(d, "parent_isin" if parent_orgnr else "counterparty_isin")
                target_class = _str_d(
                    d, "parent_share_class" if parent_orgnr else "counterparty_share_class"
                )
                target_par = _dec_d(
                    d, "parent_par_value" if parent_orgnr else "counterparty_par_value"
                )
                if target_org:
                    _add(
                        row,
                        "EnhetOvertakendeFisjonOrganisasjonsnummer-datadef-17699",
                        orid="17699",
                        text=target_org,
                    )
                if target_isin:
                    _add(
                        row,
                        "AksjerSpleisMvOvetakendeISIN-datadef-17700",
                        orid="17700",
                        text=target_isin,
                    )
                if target_class:
                    _add(
                        row,
                        "AksjerSpleisMvOvertakendeAksjetype-datadef-19906",
                        orid="19906",
                        text=target_class,
                    )
                if target_par is not None:
                    _add(
                        row,
                        "AksjerSpleisMvPalydende-datadef-23969",
                        orid="23969",
                        text=_fmt_decimal(target_par, max_decimals=6),
                    )

    # Post 27 - 30: Endringer i aksjekapital og overkurs per aksjonær.
    post27 = [
        se
        for se in state.events
        if se.event.event_type == EventType.KAPITALNEDSETTELSE.value
        and (se.event.subtype or "utbetaling").strip().casefold() == "utbetaling"
    ]
    post28 = [
        se
        for se in state.events
        if se.event.event_type == EventType.KAPITALNEDSETTELSE.value
        and (se.event.subtype or "").strip().casefold() == "overkurs"
    ]
    post29 = [
        se
        for se in state.events
        if se.event.event_type == EventType.KAPITALFORHOYELSE_PALYDENDE.value
    ]
    post30 = [
        se for se in state.events if se.event.event_type == EventType.UTFISJONERING_PALYDENDE.value
    ]
    if any((post27, post28, post29, post30)):
        event_after_map = {
            ev.id: (shares_at, par_after) for ev, shares_at, par_after in computed.year_events
        }
        endr = _grp(root, "EndringerIAksjekapitalOgOverkurs-grp-3997", gruppeid="3997")
        for se in post27:
            row = _grp(
                endr,
                "TilbakebetaltInnbetaltOgFondsemittertAKVedReduksjonAvPalydende-grp-4000",
                gruppeid="4000",
            )
            amt = se.line.amount or _ZERO
            delta_par = _par_delta_for_line(computed, event_after_map, se)
            _add(
                row,
                "AksjekapitalNedsettelseTilbakebetalt-datadef-17761",
                orid="17761",
                text=_fmt_decimal(amt),
            )
            _add(
                row,
                "AksjePalydendeRedusert-datadef-23970",
                orid="23970",
                text=_fmt_decimal(delta_par, max_decimals=6),
            )
            _add(
                row,
                "AksjeTilbakebetaltTidspunkt-datadef-17763",
                orid="17763",
                text=_event_dt(computed, se.event),
            )
        for se in post28:
            row = _grp(
                endr, "TilbakebetaltTidligereInnbetaltOverkursForAksjen-grp-4001", gruppeid="4001"
            )
            _add(
                row,
                "OverkursTilbakebetalt-datadef-17765",
                orid="17765",
                text=_fmt_decimal(se.line.amount or _ZERO),
            )
            _add(
                row,
                "OverkursTilbakebetaltTidspunkt-datadef-17766",
                orid="17766",
                text=_event_dt(computed, se.event),
            )
        for se in post29:
            d = event_details(se.event)
            row = _grp(endr, "ForhoyelseAvInnbetaltAksjekapitalVedOkning-grp-4987", gruppeid="4987")
            amt = se.line.amount or _ZERO
            delta_par = _par_delta_for_line(computed, event_after_map, se)
            _add(
                row,
                "AksjekapitalNyemisjonForhoyelseAksjonar-datadef-22073",
                orid="22073",
                text=_fmt_decimal(amt),
            )
            if se.line.paid_in_premium and se.line.paid_in_premium > _ZERO:
                _add(
                    row,
                    "AksjeOverkursForhoyelseAksjonar-datadef-22076",
                    orid="22076",
                    text=_fmt_decimal(se.line.paid_in_premium),
                )
            _add(
                row,
                "AksjeNyemisjonPalydendeForhoyelseAksjonar-datadef-23971",
                orid="23971",
                text=_fmt_decimal(delta_par, max_decimals=6),
            )
            _add(
                row,
                "AksjekapitalNyemisjonForhoyelsePalydendeTransaksjonstype-datadef-28267",
                orid="28267",
                text=(se.event.subtype or "6").strip(),
            )
            _add(
                row,
                "AksjeNyemisjonTidspunktAksjonar-datadef-22075",
                orid="22075",
                text=_event_dt(computed, se.event),
            )
            cp_orgnr = _str_d(d, "counterparty_orgnr")
            cp_isin = _no_isin_d(d, "counterparty_isin")
            cp_class = _str_d(d, "counterparty_share_class")
            if cp_orgnr:
                _add(
                    row,
                    "EnhetOverdragendeNyemisjonMvOrganisasjonsnummerAksjonar-datadef-28216",
                    orid="28216",
                    text=cp_orgnr,
                )
            if cp_isin:
                _add(
                    row,
                    "AksjerNyutstedteNyemisjonMvISINAksjonar-datadef-28217",
                    orid="28217",
                    text=cp_isin,
                )
            if cp_class:
                _add(
                    row,
                    "AksjerNyutstedteNyemisjonMvAksjetypeAksjonar-datadef-28218",
                    orid="28218",
                    text=cp_class,
                )
        for se in post30:
            d = event_details(se.event)
            row = _grp(endr, "ReduksjonInnbetaltAksjekapital-grp-9857", gruppeid="9857")
            sub = (se.event.subtype or "IR").strip().upper()
            parent_orgnr = _str_d(d, "parent_orgnr")
            target_org = parent_orgnr or _str_d(d, "counterparty_orgnr")
            target_isin = _no_isin_d(d, "parent_isin" if parent_orgnr else "counterparty_isin")
            target_class = _str_d(
                d, "parent_share_class" if parent_orgnr else "counterparty_share_class"
            )
            _add(
                row,
                "AksjekapitalReduksjon-datadef-37826",
                orid="37826",
                text=_fmt_decimal(se.line.amount or _ZERO),
            )
            _add(row, "AksjekapitalReduksjonTransaksjonstype-datadef-37827", orid="37827", text=sub)
            _add(
                row,
                "AksjekapitalReduksjonTidspunkt-datadef-37828",
                orid="37828",
                text=_event_dt(computed, se.event),
            )
            if target_org:
                _add(
                    row,
                    "EnhetOverdragendeKapitalreduksjonOrganisasjonsnummer-datadef-37829",
                    orid="37829",
                    text=target_org,
                )
            if target_isin:
                _add(row, "AksjerReduksjonISIN-datadef-37830", orid="37830", text=target_isin)
            if target_class:
                _add(
                    row,
                    "AksjerReduksjonAksjeklasse-datadef-37831",
                    orid="37831",
                    text=target_class,
                )

    return _serialise(root)


def build_filing_xml(
    computed: ComputedShareClass,
    company: Company,
    contact: ContactInfo | None = None,
) -> BuiltFilingXml:
    """Build Hovedskjema + all Underskjemaer and hash them deterministically."""
    hoved = build_hovedskjema(computed, company, contact)
    unders: list[tuple[int, str, str]] = []
    hasher = hashlib.sha256()
    hasher.update(hoved.encode("utf-8"))
    for holder_state in computed.shareholders:
        xml = build_underskjema(computed, holder_state, company)
        unders.append((holder_state.shareholder.id, holder_state.shareholder.name, xml))
        hasher.update(b"\n---\n")
        hasher.update(xml.encode("utf-8"))
    return BuiltFilingXml(
        hovedskjema_xml=hoved,
        underskjemaer=tuple(unders),
        content_hash=hasher.hexdigest(),
    )
