"""RF-1086 Hovedskjema Post 13-18 XML builder (Endringer i aksjekapital og overkurs)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

from myntos.aksjonaer.compute import ComputedShareClass, event_details
from myntos.aksjonaer.xmlwriter.common import (
    _ZERO,
    _add,
    _dec_d,
    _event_dt,
    _fmt_decimal,
    _grp,
    _int_d,
    _no_isin_d,
    _str_d,
)


def _append_capital_changes(
    root: ET.Element,
    computed: ComputedShareClass,
    *,
    post13_evs: list[tuple[Any, int, Decimal]],
    post14_evs: list[tuple[Any, int, Decimal]],
    post15_evs: list[tuple[Any, int, Decimal]],
    post16_evs: list[tuple[Any, int, Decimal]],
    post17_evs: list[tuple[Any, int, Decimal]],
    post18_evs: list[tuple[Any, int, Decimal]],
) -> None:
    """Append Post 13-18 (EndringerIAksjekapitalOgOverkurs-grp-3460) to Hovedskjema root."""
    if not any((post13_evs, post14_evs, post15_evs, post16_evs, post17_evs, post18_evs)):
        return

    endr = _grp(root, "EndringerIAksjekapitalOgOverkurs-grp-3460", gruppeid="3460")
    for ev, _, _ in post13_evs:
        row = _grp(
            endr,
            "NedsettelseAvInnbetaltOverkursMedTilbakebetalingTilAksjonarene-grp-3461",
            gruppeid="3461",
        )
        _add(
            row,
            "AksjerOverkursNedsettelse-datadef-17707",
            orid="17707",
            text=_fmt_decimal(ev.total_amount or _ZERO),
        )
        _add(
            row,
            "AksjerOverkursNedsettelseTidspunkt-datadef-17708",
            orid="17708",
            text=_event_dt(computed, ev),
        )
    for ev, shares_at, par_after in post14_evs:
        row = _grp(endr, "ForhoyelseAvAKVedOkningAvPalydende-grp-3462", gruppeid="3462")
        amt = ev.total_amount or _ZERO
        delta_par = (
            ev.amount_per_share
            if ev.amount_per_share is not None
            else (amt / Decimal(shares_at) if shares_at > 0 else _ZERO)
        )
        _add(
            row,
            "AksjekapitalForhoyelseFondsemisjon-datadef-17709",
            orid="17709",
            text=_fmt_decimal(amt),
        )
        _add(
            row,
            "AksjeFondsemisjonPalydendeForhoyelse-datadef-23956",
            orid="23956",
            text=_fmt_decimal(delta_par, max_decimals=6),
        )
        _add(
            row,
            "AksjePalydendeEtterFondsemisjon-datadef-23957",
            orid="23957",
            text=_fmt_decimal(par_after, max_decimals=6),
        )
        _add(
            row,
            "AksjeFondsemisjonTidspunkt-datadef-17712",
            orid="17712",
            text=_event_dt(computed, ev),
        )
    for ev, shares_at, par_after in post15_evs:
        d = event_details(ev)
        row = _grp(endr, "ForhoyelseAvAKVedOkningAvPalydende-grp-3463", gruppeid="3463")
        amt = ev.total_amount or _ZERO
        delta_par = (
            ev.amount_per_share
            if ev.amount_per_share is not None
            else (amt / Decimal(shares_at) if shares_at > 0 else _ZERO)
        )
        _add(
            row,
            "AksjekapitalNyemisjonForhoyelse-datadef-17713",
            orid="17713",
            text=_fmt_decimal(amt),
        )
        _add(
            row,
            "AksjeNyemisjonPalydendeForhoyelse-datadef-23958",
            orid="23958",
            text=_fmt_decimal(delta_par, max_decimals=6),
        )
        _add(
            row,
            "AksjePalydendeEtterNyemisjon-datadef-23959",
            orid="23959",
            text=_fmt_decimal(par_after, max_decimals=6),
        )
        _add(
            row,
            "AksjekapitalForhoyelsePalydendeHendelsestype-datadef-28268",
            orid="28268",
            text=(ev.subtype or "6").strip(),
        )
        _add(
            row,
            "AksjeNyemisjonTidspunkt-datadef-17716",
            orid="17716",
            text=_event_dt(computed, ev),
        )
        if ev.premium_amount and ev.premium_amount > _ZERO:
            _add(
                row,
                "AksjeOverkursForhoyelse-datadef-22071",
                orid="22071",
                text=_fmt_decimal(ev.premium_amount),
            )
        cp_orgnr = _str_d(d, "counterparty_orgnr")
        cp_isin = _no_isin_d(d, "counterparty_isin")
        cp_class = _str_d(d, "counterparty_share_class")
        if cp_orgnr:
            _add(
                row,
                "EnhetOverdragendeNyemisjonMvOrganisasjonsnummer-datadef-28213",
                orid="28213",
                text=cp_orgnr,
            )
        if cp_isin:
            _add(
                row,
                "AksjerNyutstedteNyemisjonMvISIN-datadef-28214",
                orid="28214",
                text=cp_isin,
            )
        if cp_class:
            _add(
                row,
                "AksjerNyutstedteNyemisjonMvAksjetype-datadef-28215",
                orid="28215",
                text=cp_class,
            )
    for ev, shares_at, par_after in post16_evs:
        row = _grp(endr, "NedsettelseAvInnbetaltOgFondsemittertAK-grp-3464", gruppeid="3464")
        amt = ev.total_amount or _ZERO
        delta_par = (
            ev.amount_per_share
            if ev.amount_per_share is not None
            else (amt / Decimal(shares_at) if shares_at > 0 else _ZERO)
        )
        _add(
            row,
            "AksjekapitalInnbetaltNedsettelse-datadef-17717",
            orid="17717",
            text=_fmt_decimal(amt),
        )
        _add(
            row,
            "AksjePalydendeNedsettelseTapsdekning-datadef-23960",
            orid="23960",
            text=_fmt_decimal(delta_par, max_decimals=6),
        )
        _add(
            row,
            "AksjePalydendeEtterNedsettelseTapsdekning-datadef-23961",
            orid="23961",
            text=_fmt_decimal(par_after, max_decimals=6),
        )
        _add(
            row,
            "AksjeNedsettelseTidspunkt-datadef-17720",
            orid="17720",
            text=_event_dt(computed, ev),
        )
    for ev, shares_at, par_after in post17_evs:
        row = _grp(endr, "NedsettelseAKVedReduksjonAvPalydende-grp-3465", gruppeid="3465")
        amt = ev.total_amount or _ZERO
        delta_par = (
            ev.amount_per_share
            if ev.amount_per_share is not None
            else (amt / Decimal(shares_at) if shares_at > 0 else _ZERO)
        )
        _add(
            row,
            "AksjekapitalUtbetalingNedsettelse-datadef-17722",
            orid="17722",
            text=_fmt_decimal(amt),
        )
        _add(
            row,
            "AksjePalydendeNedsettelseUtbetaling-datadef-23962",
            orid="23962",
            text=_fmt_decimal(delta_par, max_decimals=6),
        )
        _add(
            row,
            "AksjePalydendeEtterNedsettelseUtbetaling-datadef-23963",
            orid="23963",
            text=_fmt_decimal(par_after, max_decimals=6),
        )
        _add(
            row,
            "AksjeNedsettelseTidspunkt-datadef-17725",
            orid="17725",
            text=_event_dt(computed, ev),
        )
    for ev, shares_at, par_after in post18_evs:
        d = event_details(ev)
        row = _grp(endr, "NedsettelseAvAKVedReduksjonUtfisjonering-grp-3466", gruppeid="3466")
        amt = ev.total_amount or _ZERO
        delta_par = (
            ev.amount_per_share
            if ev.amount_per_share is not None
            else (amt / Decimal(shares_at) if shares_at > 0 else _ZERO)
        )
        sub = (ev.subtype or "IR").strip().upper()
        _add(
            row,
            "AksjekapitalUtfisjoneringNedsettelse-datadef-17726",
            orid="17726",
            text=_fmt_decimal(amt),
        )
        _add(
            row,
            "AksjePalydendeNedsettelseUtfisjonering-datadef-23964",
            orid="23964",
            text=_fmt_decimal(delta_par, max_decimals=6),
        )
        _add(
            row,
            "AksjePalydendeEtterNedsettelseUtfisjonering-datadef-23965",
            orid="23965",
            text=_fmt_decimal(par_after, max_decimals=6),
        )
        _add(row, "AksjeUtfisjoneringHendelsestype-datadef-37825", orid="37825", text=sub)
        _add(
            row,
            "AksjeNedsettelseUtfisjoneringTidspunkt-datadef-17729",
            orid="17729",
            text=_event_dt(computed, ev),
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
                "EnhetOvertakendeOrganisasjonsnummer-datadef-17730",
                orid="17730",
                text=cp_orgnr,
            )
        if not parent_orgnr:
            if cp_isin:
                _add(row, "EnhetOvertakendeISIN-datadef-17731", orid="17731", text=cp_isin)
            if cp_class:
                _add(row, "EnhetOvertakendeAksjetype-datadef-19903", orid="19903", text=cp_class)
            if cp_shares is not None and cp_shares > 0:
                _add(
                    row,
                    "AksjerOvertakendeVederlagAntall-datadef-17732",
                    orid="17732",
                    text=str(cp_shares),
                )
            if cp_par is not None:
                _add(
                    row,
                    "AksjerOvertakendeVederlagPalydende-datadef-23966",
                    orid="23966",
                    text=_fmt_decimal(cp_par, max_decimals=6),
                )
        else:
            _add(
                row,
                "EnhetMorselskapOvertakendeOrganisasjonsnummer-datadef-17734",
                orid="17734",
                text=parent_orgnr,
            )
            if parent_isin:
                _add(
                    row,
                    "EnhetISINOvertakendeMorselskap-datadef-17735",
                    orid="17735",
                    text=parent_isin,
                )
            if parent_class:
                _add(
                    row,
                    "EnhetAksjetypeOvertakendeMorsselskap-datadef-19904",
                    orid="19904",
                    text=parent_class,
                )
            if parent_shares is not None and parent_shares > 0:
                _add(
                    row,
                    "AksjerMorselskapOvertakendeVederlagAntall-datadef-17736",
                    orid="17736",
                    text=str(parent_shares),
                )
            if parent_par is not None:
                _add(
                    row,
                    "AksjerMorselskapOvertakendeVederlagPalydende-datadef-23967",
                    orid="23967",
                    text=_fmt_decimal(parent_par, max_decimals=6),
                )
