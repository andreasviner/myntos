"""Skatteetaten RF-1086 Hovedskjema XML builder (skjemanummer="890")."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal

from myntos.aksjonaer.codes import EventType
from myntos.aksjonaer.compute import ComputedShareClass, event_details
from myntos.aksjonaer.xmlwriter.common import (
    _POSTAL_4,
    _SIX,
    _ZERO,
    ContactInfo,
    _add,
    _clean_phone,
    _clean_xml_text,
    _dec_d,
    _event_dt,
    _fmt_decimal,
    _grp,
    _int_d,
    _no_isin_d,
    _serialise,
    _str_d,
)
from myntos.aksjonaer.xmlwriter.hovedskjema_capital import _append_capital_changes
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr


def build_hovedskjema(
    computed: ComputedShareClass,
    company: Company,
    contact: ContactInfo | None = None,
) -> str:
    """Build Skatteetaten RF-1086 Hovedskjema XML for one share class and year."""
    sc = computed.share_class
    root = ET.Element(
        "Skjema",
        {
            "skjemanummer": "890",
            "spesifikasjonsnummer": "12144",
            "blankettnummer": "RF-1086",
            "tittel": "Aksjonærregisteroppgaven",
            "gruppeid": "2586",
            "etatid": "974761076",
        },
    )

    orgnr = require_company_orgnr(company, feature="Aksjonærregisteroppgaven (RF-1086)")
    gen = _grp(root, "GenerellInformasjon-grp-2587", gruppeid="2587")
    selskap = _grp(gen, "Selskap-grp-2588", gruppeid="2588")
    _add(selskap, "EnhetOrganisasjonsnummer-datadef-18", orid="18", text=orgnr)
    c_company_name = _clean_xml_text(company.name)[:175]
    if c_company_name:
        _add(selskap, "EnhetNavn-datadef-1", orid="1", text=c_company_name)
    c_address = _clean_xml_text(company.address_line)[:105]
    if c_address:
        _add(selskap, "EnhetAdresse-datadef-15", orid="15", text=c_address)
    postal = _clean_xml_text(company.postal_code)
    if _POSTAL_4.match(postal):
        _add(selskap, "EnhetPostnummer-datadef-6673", orid="6673", text=postal)
    c_city = _clean_xml_text(company.city)[:35]
    if c_city:
        _add(selskap, "EnhetPoststed-datadef-6674", orid="6674", text=c_city)
    c_isin = _clean_xml_text(sc.isin)[:35]
    if c_isin:
        _add(selskap, "EnhetISINNummer-datadef-17513", orid="17513", text=c_isin)
    _add(selskap, "AksjeType-datadef-17659", orid="17659", text=sc.code)
    _add(selskap, "Inntektsar-datadef-692", orid="692", text=str(computed.year))

    c_email = _clean_xml_text((contact.email if contact else None) or company.email)[:100]
    c_name = _clean_xml_text(contact.name if contact else None)[:150]
    c_role = _clean_xml_text(contact.role if contact else None)[:40]
    c_phone = _clean_phone((contact.phone if contact else None) or company.phone)
    if any((c_name, c_role, c_email, c_phone)):
        kp = _grp(gen, "Kontaktperson-grp-3442", gruppeid="3442")
        if c_name:
            _add(kp, "KontaktpersonSkjemaNavn-datadef-33918", orid="33918", text=c_name)
        if c_role:
            _add(kp, "KontaktpersonSkjemaRolle-datadef-33915", orid="33915", text=c_role)
        if c_email:
            _add(kp, "KontaktpersonSkjemaEPost-datadef-30533", orid="30533", text=c_email)
        if c_phone:
            _add(kp, "KontaktpersonSkjemaTelefonnummer-datadef-33916", orid="33916", text=c_phone)

    # Selskapsopplysninger (Post 1 - 6).
    oppl = _grp(root, "Selskapsopplysninger-grp-2589", gruppeid="2589")

    # Post 1: Aksjekapital for hele selskapet.
    ak_hele = _grp(oppl, "AksjekapitalForHeleSelskapet-grp-3443", gruppeid="3443")
    _add(
        ak_hele,
        "AksjekapitalFjoraret-datadef-7129",
        orid="7129",
        text=_fmt_decimal(computed.company_opening_capital),
    )
    _add(
        ak_hele,
        "Aksjekapital-datadef-87",
        orid="87",
        text=_fmt_decimal(computed.company_closing_capital),
    )

    # Post 2: Aksjekapital i denne aksjeklassen.
    ak_kl = _grp(oppl, "AksjekapitalIDenneAksjeklassen-grp-3444", gruppeid="3444")
    _add(
        ak_kl,
        "AksjekapitalISINAksjetypeFjoraret-datadef-17663",
        orid="17663",
        text=_fmt_decimal(computed.opening.share_capital),
    )
    _add(
        ak_kl,
        "AksjekapitalISINAksjetype-datadef-17664",
        orid="17664",
        text=_fmt_decimal(computed.closing.share_capital),
    )

    # Post 3: Pålydende per aksje.
    pal = _grp(oppl, "PalydendePerAksje-grp-3447", gruppeid="3447")
    _add(
        pal,
        "AksjeMvPalydendeFjoraret-datadef-23944",
        orid="23944",
        text=_fmt_decimal(computed.opening.par_value, max_decimals=6),
    )
    _add(
        pal,
        "AksjeMvPalydende-datadef-23945",
        orid="23945",
        text=_fmt_decimal(computed.closing.par_value, max_decimals=6),
    )

    # Post 4: Antall aksjer i denne aksjeklassen.
    ant = _grp(oppl, "AntallAksjerIDenneAksjeklassen-grp-3445", gruppeid="3445")
    _add(
        ant, "AksjerMvAntallFjoraret-datadef-29166", orid="29166", text=str(computed.opening.shares)
    )
    _add(ant, "AksjerMvAntall-datadef-29167", orid="29167", text=str(computed.closing.shares))

    # Post 5: Innbetalt aksjekapital i denne aksjeklassen.
    innb = _grp(oppl, "InnbetaltAksjekapitalIDenneAksjeklassen-grp-3446", gruppeid="3446")
    _add(
        innb,
        "AksjekapitalInnbetaltFjoraret-datadef-8020",
        orid="8020",
        text=_fmt_decimal(computed.opening.paid_in_capital),
    )
    _add(
        innb,
        "AksjekapitalInnbetalt-datadef-5867",
        orid="5867",
        text=_fmt_decimal(computed.closing.paid_in_capital),
    )

    # Post 6: Innbetalt overkurs i denne aksjeklassen (required = 0 on liquidation).
    ovk = _grp(oppl, "InnbetaltOverkursIDenneAksjeklassen-grp-3448", gruppeid="3448")
    _add(
        ovk,
        "AksjeOverkursISINAksjetypeFjoraret-datadef-17662",
        orid="17662",
        text=_fmt_decimal(computed.opening.paid_in_premium),
    )
    _add(
        ovk,
        "AksjeOverkursISINAksjetype-datadef-17661",
        orid="17661",
        text=_fmt_decimal(computed.closing.paid_in_premium),
    )

    # Partition corporate events into Skatteetaten's exact Hovedskjema sections.
    utbytte_evs = [
        item for item in computed.year_events if item[0].event_type == EventType.UTBYTTE.value
    ]
    post9_evs = [
        item
        for item in computed.year_events
        if item[0].event_type in (EventType.STIFTELSE.value, EventType.NYEMISJON.value)
    ]
    post10_evs = [
        item
        for item in computed.year_events
        if item[0].event_type
        in (
            EventType.SPLITT.value,
            EventType.FUSJON_TILGANG.value,
            EventType.FISJON_TILGANG.value,
        )
        or (
            item[0].event_type == EventType.FONDSEMISJON.value
            and (item[0].subtype or "nye_aksjer").strip().casefold() == "nye_aksjer"
        )
        or (
            item[0].event_type == EventType.KLASSEENDRING.value
            and (item[0].subtype or "SD_INN").strip().upper() in ("SD_INN", "C")
        )
    ]
    post11_evs = [
        item for item in computed.year_events if item[0].event_type == EventType.LIKVIDASJON.value
    ]
    post12_evs = [
        item
        for item in computed.year_events
        if item[0].event_type
        in (
            EventType.SPLEIS.value,
            EventType.FUSJON_AVGANG.value,
            EventType.FISJON_AVGANG.value,
        )
        or (
            item[0].event_type == EventType.KLASSEENDRING.value
            and (item[0].subtype or "").strip().upper() == "SD_UT"
        )
    ]
    post13_evs = [
        item
        for item in computed.year_events
        if item[0].event_type == EventType.KAPITALNEDSETTELSE.value
        and (item[0].subtype or "").strip().casefold() == "overkurs"
    ]
    post14_evs = [
        item
        for item in computed.year_events
        if item[0].event_type == EventType.FONDSEMISJON.value
        and (item[0].subtype or "").strip().casefold() == "okning_palydende"
    ]
    post15_evs = [
        item
        for item in computed.year_events
        if item[0].event_type == EventType.KAPITALFORHOYELSE_PALYDENDE.value
    ]
    post16_evs = [
        item
        for item in computed.year_events
        if item[0].event_type == EventType.KAPITALNEDSETTELSE.value
        and (item[0].subtype or "").strip().casefold() == "tapsdekning"
    ]
    post17_evs = [
        item
        for item in computed.year_events
        if item[0].event_type == EventType.KAPITALNEDSETTELSE.value
        and (item[0].subtype or "utbetaling").strip().casefold() == "utbetaling"
    ]
    post18_evs = [
        item
        for item in computed.year_events
        if item[0].event_type == EventType.UTFISJONERING_PALYDENDE.value
    ]

    # Post 8: Utbytte.
    if utbytte_evs:
        utb_wrap = _grp(root, "Utbytte-grp-3449", gruppeid="3449")
        for ev, shares_at, _ in utbytte_evs:
            row = _grp(
                utb_wrap,
                "UtdeltSkatterettsligUtbytteILopetAvInntektsaret-grp-3451",
                gruppeid="3451",
            )
            total = ev.total_amount or _ZERO
            sub = (ev.subtype or "Y").strip().upper()
            _add(
                row,
                "AksjeUtbytteISINAksjetype-datadef-17665",
                orid="17665",
                text=_fmt_decimal(total),
            )
            if sub == "Y":
                if ev.amount_per_share is not None:
                    per_share = ev.amount_per_share
                else:
                    # Divide by dividend-bearing shares (excluding egne aksjer which
                    # receive no dividend under aksjeloven § 8-1 / § 9-2).
                    dividend_shares = sum(
                        int(line.shares or 0)
                        for line in ev.lines
                        if int(line.shares or 0) > 0 and (line.amount or _ZERO) > _ZERO
                    )
                    if dividend_shares <= 0:
                        dividend_shares = sum(
                            int(line.shares or 0) for line in ev.lines if int(line.shares or 0) > 0
                        )
                    if dividend_shares <= 0:
                        own_shares = sum(
                            hs.closing_shares
                            for hs in computed.shareholders
                            if hs.shareholder.is_own_shares
                        )
                        dividend_shares = max(0, shares_at - own_shares) or shares_at
                    per_share = (
                        (total / Decimal(dividend_shares)).quantize(_SIX, rounding=ROUND_HALF_UP)
                        if dividend_shares > 0
                        else _ZERO
                    )
                _add(
                    row,
                    "AksjeUtbyttePerAksje-datadef-23946",
                    orid="23946",
                    text=_fmt_decimal(per_share, max_decimals=6),
                )
            _add(row, "AksjeUtbytteHendelsestype-datadef-36564", orid="36564", text=sub)
            _add(
                row,
                "AksjeUtbytteTidspunkt-datadef-17667",
                orid="17667",
                text=_event_dt(computed, ev),
            )

    # Post 9: Stiftelse / nyemisjon / omdanning / skattepliktig fusjon-fisjon.
    if post9_evs:
        p9_wrap = _grp(root, "UtstedelseAvAksjerIfmStiftelseNyemisjonMv-grp-3452", gruppeid="3452")
        for ev, shares_after, par_after in post9_evs:
            d = event_details(ev)
            row = _grp(p9_wrap, "AntallNyutstedteAksjer-grp-3453", gruppeid="3453")
            new_cnt = int(ev.total_shares or 0)
            sub = (ev.subtype or "N").strip().upper()
            _add(
                row,
                "AksjerNyutstedteStiftelseMvAntall-datadef-17668",
                orid="17668",
                text=str(new_cnt),
            )
            _add(
                row,
                "AksjerStiftelseMvAntall-datadef-17669",
                orid="17669",
                text=str(max(1, shares_after)),
            )
            _add(row, "AksjerNyutstedteStiftelseMvType-datadef-17670", orid="17670", text=sub)
            _add(
                row,
                "AksjerNyutstedteStiftelseMvTidspunkt-datadef-17671",
                orid="17671",
                text=_event_dt(computed, ev),
            )
            _add(
                row,
                "AksjerNyutstedteStiftelseMvPalydende-datadef-23947",
                orid="23947",
                text=_fmt_decimal(par_after, max_decimals=6),
            )
            if ev.premium_amount and ev.premium_amount > _ZERO and new_cnt > 0:
                ovk_per = (ev.premium_amount / Decimal(new_cnt)).quantize(
                    _SIX, rounding=ROUND_HALF_UP
                )
                _add(
                    row,
                    "AksjerNyutstedteStiftelseMvOverkurs-datadef-23948",
                    orid="23948",
                    text=_fmt_decimal(ovk_per, max_decimals=6),
                )
            own_transferred = _int_d(d, "own_shares_transferred")
            if own_transferred and own_transferred > 0:
                _add(
                    row,
                    "AksjerNyutstedteStiftelseMvOverfortEgneAntall-datadef-17674",
                    orid="17674",
                    text=str(own_transferred),
                )

    # Post 10: Fondsemisjon (nye aksjer) / Splitt / Skattefri fusjon-fisjon (tilgang) / SD / C.
    if post10_evs:
        p10_wrap = _grp(root, "UtstedelseAvAksjerIfmFondsemisjonSplittMv-grp-3454", gruppeid="3454")
        for ev, shares_after, par_after in post10_evs:
            d = event_details(ev)
            row = _grp(p10_wrap, "NyutstedteAksjerOmfordeling-grp-3455", gruppeid="3455")
            new_cnt = int(ev.total_shares or 0)
            if ev.event_type == EventType.SPLITT.value:
                code = "S"
            elif ev.event_type == EventType.FONDSEMISJON.value:
                code = "E"
            elif ev.event_type == EventType.FUSJON_TILGANG.value:
                code = (ev.subtype or "").strip().upper() or "U"
            elif ev.event_type == EventType.FISJON_TILGANG.value:
                code = (ev.subtype or "").strip().upper() or "I"
            else:
                code = "C" if (ev.subtype or "").strip().upper() == "C" else "SD"

            if code != "C":
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvAntall-datadef-17677",
                    orid="17677",
                    text=str(new_cnt),
                )
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvAntallEtter-datadef-17678",
                    orid="17678",
                    text=str(max(1, shares_after)),
                )
            _add(row, "AksjerNyutstedteFondsemisjonMvType-datadef-17679", orid="17679", text=code)
            _add(
                row,
                "AksjerNyutstedteFondsemisjonMvTidspunkt-datadef-17680",
                orid="17680",
                text=_event_dt(computed, ev),
            )
            if code != "C":
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvPalydende-datadef-23949",
                    orid="23949",
                    text=_fmt_decimal(par_after, max_decimals=6),
                )
            own_transferred = _int_d(d, "own_shares_transferred")
            if own_transferred is not None and own_transferred > 0:
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvEgneOverfortAntall-datadef-17682",
                    orid="17682",
                    text=str(own_transferred),
                )
            cp_orgnr = _str_d(d, "counterparty_orgnr")
            cp_isin = _no_isin_d(d, "counterparty_isin")
            cp_class = _str_d(d, "counterparty_share_class")
            cp_shares = _int_d(d, "counterparty_shares")
            cp_par = _dec_d(d, "counterparty_par_value")
            parent_orgnr = _str_d(d, "parent_orgnr")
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
            if cp_shares is not None and cp_shares > 0:
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvInnlosteAntall-datadef-17685",
                    orid="17685",
                    text=str(cp_shares),
                )
            if cp_par is not None:
                _add(
                    row,
                    "AksjerNyutstedteFondsemisjonMvInnlostPalydende-datadef-23950",
                    orid="23950",
                    text=_fmt_decimal(cp_par, max_decimals=6),
                )
            if parent_orgnr:
                _add(
                    row,
                    "EnhetOvertakendeKonsernfusjonKonsernfisjonOrganisasjonnummer-datadef-17687",
                    orid="17687",
                    text=parent_orgnr,
                )

    # Post 11: Likvidasjon, partiell likvidasjon, sletting egne aksjer, skattepliktig fusjon/fisjon.
    if post11_evs:
        p11_wrap = _grp(
            root, "SlettingAvAksjerIfmLikvidasjonPartiellLikvidasjonMv-grp-3456", gruppeid="3456"
        )
        for ev, shares_after, _ in post11_evs:
            d = event_details(ev)
            row = _grp(p11_wrap, "SlettedeAksjerAvgang-grp-3457", gruppeid="3457")
            shares_before, par_before = computed.event_before_state.get(
                ev.id, (computed.opening.shares, computed.opening.par_value)
            )
            deleted = max(1, int(ev.total_shares or shares_before or 1))
            par_deleted = ev.amount_per_share if ev.amount_per_share is not None else par_before
            sub = (ev.subtype or "L").strip().upper()
            _add(
                row,
                "AksjerSlettedeLikvidasjonMvAntall-datadef-17688",
                orid="17688",
                text=str(deleted),
            )
            _add(
                row, "AksjerLividasjonMvAntall-datadef-17689", orid="17689", text=str(shares_after)
            )
            _add(
                row,
                "AksjerSlettedeLikvidasjonMvPalydende-datadef-23951",
                orid="23951",
                text=_fmt_decimal(par_deleted, max_decimals=6),
            )
            _add(row, "AksjerSlettedeLikvidasjonMvType-datadef-17691", orid="17691", text=sub)
            _add(
                row,
                "AksjerSlettedeLividasjonMvTidspunkt-datadef-17692",
                orid="17692",
                text=_event_dt(computed, ev),
            )
            avg_prem = _dec_d(d, "deleted_avg_premium")
            if avg_prem is not None and avg_prem > _ZERO:
                _add(
                    row,
                    "AksjerSlettedeLikvidasjonMvInnbetaltOverkurs-datadef-28212",
                    orid="28212",
                    text=_fmt_decimal(avg_prem, max_decimals=6),
                )
            if ev.total_amount is not None:
                _add(
                    row,
                    "AksjerSlettedeLikvidasjonMvVederlag-datadef-17770",
                    orid="17770",
                    text=_fmt_decimal(ev.total_amount),
                )

    # Post 12: Spleis / Skattefri fusjon-fisjon (avgang) / SD_UT.
    if post12_evs:
        p12_wrap = _grp(
            root, "SlettingAvAksjerIfmSpleisSkattefriFusjonFisjon-grp-3458", gruppeid="3458"
        )
        for ev, shares_after, par_after in post12_evs:
            d = event_details(ev)
            row = _grp(p12_wrap, "SlettedeAksjerOmfordeling-grp-3459", gruppeid="3459")
            shares_before, par_before = computed.event_before_state.get(
                ev.id, (computed.opening.shares, computed.opening.par_value)
            )
            deleted = max(1, int(ev.total_shares or shares_before or 1))
            if ev.event_type == EventType.SPLEIS.value:
                code = "V"
            elif ev.event_type == EventType.FUSJON_AVGANG.value:
                code = (ev.subtype or "").strip().upper() or "U"
            elif ev.event_type == EventType.FISJON_AVGANG.value:
                code = (ev.subtype or "").strip().upper() or "I"
            else:
                code = "SD"
            _add(row, "AksjerSlettedeSpleisMvAntall-datadef-17693", orid="17693", text=str(deleted))
            _add(row, "AksjerSpleisAntall-datadef-17694", orid="17694", text=str(shares_after))
            _add(row, "AksjerSlettedeSpleisMvType-datadef-17695", orid="17695", text=code)
            _add(
                row,
                "AksjerSlettedeSpleisMvTidspunkt-datadef-17696",
                orid="17696",
                text=_event_dt(computed, ev),
            )
            if code == "V":
                _add(
                    row,
                    "AksjerSlettedeSpleisPalydende-datadef-23953",
                    orid="23953",
                    text=_fmt_decimal(par_after, max_decimals=6),
                )
            else:
                par_deleted = ev.amount_per_share if ev.amount_per_share is not None else par_before
                _add(
                    row,
                    "AksjerSlettedeFisjonPalydende-datadef-23952",
                    orid="23952",
                    text=_fmt_decimal(par_deleted, max_decimals=6),
                )
                cp_orgnr = _str_d(d, "counterparty_orgnr")
                cp_isin = _no_isin_d(d, "counterparty_isin")
                cp_class = _str_d(d, "counterparty_share_class")
                cp_shares = _int_d(d, "counterparty_shares")
                cp_par = _dec_d(d, "counterparty_par_value")
                parent_orgnr = _str_d(d, "parent_orgnr")
                parent_isin = _no_isin_d(d, "parent_isin")
                parent_class = _str_d(d, "parent_share_class")
                parent_shares = _int_d(d, "parent_shares")
                parent_par = _dec_d(d, "parent_par_value")

                if cp_orgnr:
                    _add(
                        row,
                        "EnhetSlettedeSpleisMvDatterselskaovertakendeOrganisasjonsnumm-datadef-20373",
                        orid="20373",
                        text=cp_orgnr,
                    )
                if not parent_orgnr:
                    if cp_isin:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvDatterselskapOvertakendeISINType-datadef-20374",
                            orid="20374",
                            text=cp_isin,
                        )
                    if cp_class:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvDatterselskapOvertakendeAksjetype-datadef-20375",
                            orid="20375",
                            text=cp_class,
                        )
                    if cp_shares is not None and cp_shares > 0:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvOvertakendeAntall-datadef-17701",
                            orid="17701",
                            text=str(cp_shares),
                        )
                    if cp_par is not None:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvOvertakendePalydende-datadef-23954",
                            orid="23954",
                            text=_fmt_decimal(cp_par, max_decimals=6),
                        )
                else:
                    _add(
                        row,
                        "EnhetSlettedeSpleisMvMorselskapOvertakendeOrganisasjonsnumm-datadef-17703",
                        orid="17703",
                        text=parent_orgnr,
                    )
                    if parent_isin:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvMorselskapOvertakendeISINType-datadef-17704",
                            orid="17704",
                            text=parent_isin,
                        )
                    if parent_class:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvMorselskapOvertakendeAksjetype-datadef-19907",
                            orid="19907",
                            text=parent_class,
                        )
                    if parent_shares is not None and parent_shares > 0:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvMorselskapOvertakendeAntall-datadef-17705",
                            orid="17705",
                            text=str(parent_shares),
                        )
                    if parent_par is not None:
                        _add(
                            row,
                            "AksjerSlettedeSpleisMvMorselskapOvertakendePalydende-datadef-23955",
                            orid="23955",
                            text=_fmt_decimal(parent_par, max_decimals=6),
                        )

    # Post 13 - 18: Endringer i aksjekapital og overkurs.
    _append_capital_changes(
        root,
        computed,
        post13_evs=post13_evs,
        post14_evs=post14_evs,
        post15_evs=post15_evs,
        post16_evs=post16_evs,
        post17_evs=post17_evs,
        post18_evs=post18_evs,
    )

    return _serialise(root)
