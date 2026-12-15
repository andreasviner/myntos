"""Structured RR-0002-U statement row construction for P&L, disposition, and balance sheet."""

from __future__ import annotations

from decimal import Decimal

from myntos.aarsregnskap.compute.schema import ALL_OVERRIDE_KEYS
from myntos.aarsregnskap.compute.types import StatementLine


def _build_statement_lines(
    *,
    curr: dict[str, int],
    prior_values: dict[str, int | None],
    exact_curr: dict[str, Decimal],
    accounts_by_key: dict[str, list[str]],
    has_prior: bool,
) -> tuple[
    tuple[StatementLine, ...],
    tuple[StatementLine, ...],
    tuple[StatementLine, ...],
    tuple[StatementLine, ...],
    tuple[StatementLine, ...],
]:
    """Build filtered RR-0002-U statement tables (P&L, disposition, assets, eq+liab, off-bal)."""

    def _row(
        key: str,
        label: str,
        section: str,
        orid_curr: int | None,
        orid_prev: int | None,
        *,
        kind: str = "post",
        note_ref: str | None = None,
    ) -> StatementLine:
        return StatementLine(
            key=key,
            label=label,
            kind=kind,
            section=section,
            orid_current=orid_curr,
            orid_prior=orid_prev,
            current=curr[key],
            prior=prior_values.get(key) if has_prior else None,
            exact_current=exact_curr.get(key, Decimal(curr[key])),
            note_ref=note_ref,
            editable_prior=(kind == "post" and key in ALL_OVERRIDE_KEYS),
            accounts=tuple(accounts_by_key.get(key, ())) if kind == "post" else (),
        )

    def _keep(line: StatementLine, *, always: bool = False) -> bool:
        if always or line.kind == "sum":
            return True
        return line.current != 0 or (line.prior is not None and line.prior != 0)

    raw_result = [
        _row("salgsinntekt", "Salgsinntekt", "driftsinntekter", 1340, 7965),
        _row("annen_driftsinntekt", "Annen driftsinntekt", "driftsinntekter", 7709, 7966),
        _row("sum_driftsinntekter", "Sum driftsinntekter", "driftsinntekter", 72, 6972, kind="sum"),
        _row(
            "beholdningsendring_varer",
            "Endring i beholdning av varer under tilvirkning og ferdig varer",
            "driftskostnader",
            16924,
            16925,
        ),
        _row("varekostnad", "Varekostnad", "driftskostnader", 101, 6977),
        _row("lonnskostnad", "Lønnskostnad", "driftskostnader", 81, 6979, note_ref="2"),
        _row(
            "avskrivning",
            "Avskrivning på varige driftsmidler og immaterielle eiendeler",
            "driftskostnader",
            2139,
            10181,
            note_ref="4",
        ),
        _row(
            "nedskrivning",
            "Nedskrivning av varige driftsmidler og immaterielle eiendeler",
            "driftskostnader",
            2354,
            10180,
        ),
        _row("annen_driftskostnad", "Annen driftskostnad", "driftskostnader", 82, 7023),
        _row(
            "sum_driftskostnader",
            "Sum driftskostnader",
            "driftskostnader",
            17126,
            17127,
            kind="sum",
        ),
        _row("driftsresultat", "Driftsresultat", "driftsresultat", 146, 7026, kind="sum"),
        _row(
            "finansinntekt_konsern",
            "Inntekt på investering i datterselskap og tilknyttet selskap",
            "finans",
            27934,
            27935,
        ),
        _row(
            "finansinntekt_andre_inv",
            "Inntekt på andre investeringer",
            "finans",
            27936,
            27937,
        ),
        _row(
            "renteinntekt_konsern",
            "Renteinntekt fra foretak i samme konsern",
            "finans",
            149,
            7029,
        ),
        _row("annen_renteinntekt", "Annen renteinntekt", "finans", 150, 7030),
        _row("annen_finansinntekt", "Annen finansinntekt", "finans", 152, 7032),
        _row("sum_finansinntekter", "Sum finansinntekter", "finans", 153, 7993, kind="sum"),
        _row(
            "verdireduksjon_fin_instr",
            "Verdireduksjon finansielle instrumenter",
            "finans",
            25004,
            25005,
        ),
        _row(
            "nedskrivning_fin_eiendeler",
            "Nedskrivning av finansielle eiendeler",
            "finans",
            7035,
            7036,
        ),
        _row(
            "rentekostnad_konsern",
            "Rentekostnad til foretak i samme konsern",
            "finans",
            7037,
            7038,
        ),
        _row("annen_rentekostnad", "Annen rentekostnad", "finans", 2216, 7039),
        _row("annen_finanskostnad", "Annen finanskostnad", "finans", 156, 7041),
        _row("sum_finanskostnader", "Sum finanskostnader", "finans", 17130, 17131, kind="sum"),
        _row("netto_finans", "Netto finans", "finans", 158, 7999, kind="sum"),
        _row(
            "resultat_for_skatt",
            "Resultat før skattekostnad",
            "resultat",
            167,
            7042,
            kind="sum",
        ),
        _row("skattekostnad", "Skattekostnad", "resultat", 11835, 11836, note_ref="5"),
        _row("aarsresultat", "Årsresultat", "resultat", 172, 7054, kind="sum"),
    ]
    always_result = {"salgsinntekt", "annen_driftskostnad", "skattekostnad"}
    result_lines = tuple(r for r in raw_result if _keep(r, always=r.key in always_result))

    raw_disp = [
        _row("disp_fond", "Overføring til/fra fond", "disponering", 7055, 7056),
        _row("disp_utbytte", "Ordinært utbytte", "disponering", 6112, 9952),
        _row("disp_konsernbidrag_mottatt", "Mottatt konsernbidrag", "disponering", 6113, 10288),
        _row("disp_konsernbidrag_avgitt", "Avgitt konsernbidrag", "disponering", 36636, 36637),
        _row("disp_udekket_tap", "Udekket tap", "disponering", 185, 7070),
        _row(
            "disp_annen_egenkapital",
            "Overføring til/fra annen egenkapital",
            "disponering",
            7065,
            7066,
        ),
        _row(
            "sum_overfoeringer",
            "Sum overføringer og disponeringer",
            "disponering",
            7071,
            7072,
            kind="sum",
        ),
    ]
    disposition_lines = tuple(
        r for r in raw_disp if _keep(r, always=r.key == "disp_annen_egenkapital")
    )

    raw_assets = [
        _row("utvikling", "Utvikling", "immaterielle", 7073, 7074, note_ref="4"),
        _row(
            "konsesjoner_rettigheter",
            "Konsesjoner, patenter, lisenser og rettigheter",
            "immaterielle",
            205,
            7075,
            note_ref="4",
        ),
        _row("utsatt_skattefordel", "Utsatt skattefordel", "immaterielle", 202, 7076),
        _row("goodwill", "Goodwill", "immaterielle", 206, 7077, note_ref="4"),
        _row(
            "sum_immaterielle",
            "Sum immaterielle eiendeler",
            "immaterielle",
            2400,
            8006,
            kind="sum",
        ),
        _row(
            "tomter_bygninger",
            "Tomter, bygninger og annen fast eiendom",
            "varige_driftsmidler",
            1976,
            8007,
            note_ref="4",
        ),
        _row(
            "maskiner_anlegg", "Maskiner og anlegg", "varige_driftsmidler", 1975, 8008, note_ref="4"
        ),
        _row("skip_rigg_fly", "Skip, rigger, fly og lignende", "varige_driftsmidler", 1348, 7084),
        _row(
            "driftslosore_inventar",
            "Driftsløsøre, inventar, verktøy og kontormaskiner",
            "varige_driftsmidler",
            7725,
            8009,
            note_ref="4",
        ),
        _row(
            "sum_varige_driftsmidler",
            "Sum varige driftsmidler",
            "varige_driftsmidler",
            47,
            8010,
            kind="sum",
        ),
        _row(
            "inv_datterselskap",
            "Investering i datterselskap",
            "finansielle_anleggsmidler",
            9686,
            10289,
        ),
        _row(
            "inv_samme_konsern",
            "Investering i annet foretak i samme konsern",
            "finansielle_anleggsmidler",
            7727,
            8012,
        ),
        _row(
            "laan_samme_konsern",
            "Lån til foretak i samme konsern",
            "finansielle_anleggsmidler",
            6500,
            7093,
        ),
        _row(
            "inv_tilknyttet",
            "Investeringer i tilknyttet selskap",
            "finansielle_anleggsmidler",
            7726,
            8013,
        ),
        _row(
            "laan_tilknyttet", "Lån til tilknyttet selskap", "finansielle_anleggsmidler", 7098, 7099
        ),
        _row(
            "inv_aksjer_andeler",
            "Investeringer i aksjer og andeler",
            "finansielle_anleggsmidler",
            7100,
            7101,
        ),
        _row("obligasjoner", "Obligasjoner", "finansielle_anleggsmidler", 27583, 27584),
        _row(
            "andre_langsiktige_fordringer",
            "Andre langsiktige fordringer",
            "finansielle_anleggsmidler",
            203,
            27585,
        ),
        _row(
            "sum_finansielle_anleggsmidler",
            "Sum finansielle anleggsmidler",
            "finansielle_anleggsmidler",
            5267,
            8014,
            kind="sum",
        ),
        _row("sum_anleggsmidler", "Sum anleggsmidler", "anleggsmidler", 217, 7108, kind="sum"),
        _row("varer", "Varer", "omlopsmidler", 326, 797),
        _row("kundefordringer", "Kundefordringer", "omlopsmidler", 116, 6921),
        _row("andre_kortsiktige_fordringer", "Andre fordringer", "omlopsmidler", 282, 7112),
        _row("konsernfordringer", "Konsernfordringer", "omlopsmidler", 7128, 6946),
        _row("sum_fordringer", "Sum fordringer", "omlopsmidler", 80, 8015, kind="sum"),
        _row("markedsbaserte_aksjer", "Markedsbaserte aksjer", "omlopsmidler", 7117, 7118),
        _row(
            "andre_fin_instrumenter", "Andre finansielle instrumenter", "omlopsmidler", 6429, 7123
        ),
        _row("sum_investeringer", "Sum investeringer", "omlopsmidler", 6601, 8018, kind="sum"),
        _row(
            "bankinnskudd_kontanter",
            "Bankinnskudd, kontanter og lignende",
            "omlopsmidler",
            786,
            8019,
            note_ref="7",
        ),
        _row("sum_omlopsmidler", "Sum omløpsmidler", "omlopsmidler", 194, 7126, kind="sum"),
        _row("sum_eiendeler", "SUM EIENDELER", "eiendeler", 219, 7127, kind="sum"),
    ]
    always_assets = {"kundefordringer", "bankinnskudd_kontanter"}
    hide_zero_subtotals = {
        "sum_immaterielle",
        "sum_varige_driftsmidler",
        "sum_finansielle_anleggsmidler",
        "sum_investeringer",
    }
    balance_asset_lines = tuple(
        r
        for r in raw_assets
        if (
            _keep(r, always=r.key in always_assets)
            and (
                r.key not in hide_zero_subtotals
                or r.current != 0
                or (r.prior is not None and r.prior != 0)
            )
        )
    )

    raw_eq_liab = [
        _row("selskapskapital", "Aksjekapital", "innskutt_egenkapital", 20488, 20489, note_ref="3"),
        _row("egne_aksjer", "Beholdning av egne aksjer", "innskutt_egenkapital", 7131, 7132),
        _row("overkurs", "Overkurs", "innskutt_egenkapital", 2585, 7135),
        _row(
            "annen_innskutt_egenkapital",
            "Annen innskutt egenkapital",
            "innskutt_egenkapital",
            17110,
            17111,
        ),
        _row(
            "sum_innskutt_egenkapital",
            "Sum innskutt egenkapital",
            "innskutt_egenkapital",
            3730,
            9984,
            kind="sum",
        ),
        _row("fond", "Fond", "opptjent_egenkapital", 27579, 27580),
        _row("avsatt_utbytte", "Avsatt utbytte", "opptjent_egenkapital", 23857, 23858),
        _row(
            "annen_egenkapital",
            "Annen egenkapital",
            "opptjent_egenkapital",
            3274,
            7140,
            note_ref="6",
        ),
        _row(
            "udekket_tap", "Udekket tap (fratrekk)", "opptjent_egenkapital", 249, 7141, note_ref="6"
        ),
        _row(
            "sum_opptjent_egenkapital",
            "Sum opptjent egenkapital",
            "opptjent_egenkapital",
            9702,
            9985,
            kind="sum",
        ),
        _row(
            "sum_egenkapital", "Sum egenkapital", "egenkapital", 250, 7142, kind="sum", note_ref="6"
        ),
        _row("pensjonsforpliktelser", "Pensjonsforpliktelser", "langsiktig_gjeld", 238, 6685),
        _row("utsatt_skatt", "Utsatt skatt", "langsiktig_gjeld", 237, 7143),
        _row(
            "andre_avsetninger",
            "Andre avsetninger for forpliktelser",
            "langsiktig_gjeld",
            7157,
            7146,
        ),
        _row(
            "konvertible_laan_lang", "Konvertible lån (langsiktig)", "langsiktig_gjeld", 7147, 7148
        ),
        _row("obligasjonslaan", "Obligasjonslån", "langsiktig_gjeld", 6091, 7149),
        _row(
            "gjeld_kredittinst_lang",
            "Gjeld til kredittinstitusjoner (langsiktig)",
            "langsiktig_gjeld",
            7150,
            7151,
        ),
        _row("langsiktig_konserngjeld", "Langsiktig konserngjeld", "langsiktig_gjeld", 2256, 7152),
        _row("ansvarlig_laanekapital", "Ansvarlig lånekapital", "langsiktig_gjeld", 243, 9989),
        _row("ovrig_langsiktig_gjeld", "Øvrig langsiktig gjeld", "langsiktig_gjeld", 242, 7155),
        _row(
            "sum_langsiktig_gjeld",
            "Sum langsiktig gjeld",
            "langsiktig_gjeld",
            86,
            7156,
            kind="sum",
        ),
        _row(
            "gjeld_kredittinst_kort",
            "Gjeld til kredittinstitusjoner (kortsiktig)",
            "kortsiktig_gjeld",
            10926,
            13203,
        ),
        _row("leverandorgjeld", "Leverandørgjeld", "kortsiktig_gjeld", 220, 7162),
        _row("betalbar_skatt", "Betalbar skatt", "kortsiktig_gjeld", 2483, 10293, note_ref="5"),
        _row(
            "skyldige_offentlige_avgifter",
            "Skyldige offentlige avgifter",
            "kortsiktig_gjeld",
            225,
            7170,
        ),
        _row("utbytte_gjeld", "Utbytte", "kortsiktig_gjeld", 235, 7171),
        _row("kortsiktig_konserngjeld", "Kortsiktig konserngjeld", "kortsiktig_gjeld", 2255, 7175),
        _row("annen_kortsiktig_gjeld", "Annen kortsiktig gjeld", "kortsiktig_gjeld", 236, 7182),
        _row(
            "sum_kortsiktig_gjeld",
            "Sum kortsiktig gjeld",
            "kortsiktig_gjeld",
            85,
            7183,
            kind="sum",
        ),
        _row("sum_gjeld", "Sum gjeld", "gjeld", 1119, 7184, kind="sum"),
        _row(
            "sum_egenkapital_og_gjeld",
            "SUM EGENKAPITAL OG GJELD",
            "egenkapital_og_gjeld",
            251,
            7185,
            kind="sum",
        ),
    ]
    always_eq_liab = {"selskapskapital", "annen_egenkapital", "leverandorgjeld"}
    balance_equity_liability_lines = tuple(
        r for r in raw_eq_liab if _keep(r, always=r.key in always_eq_liab)
    )

    off_balance_lines = tuple(
        r
        for r in (
            _row(
                "garantistillelser",
                "Garantistillelser",
                "poster_utenom",
                16920,
                16921,
                note_ref="7",
            ),
            _row("pantstillelser", "Pantstillelser", "poster_utenom", 16922, 16923, note_ref="7"),
        )
        if _keep(r)
    )

    return (
        result_lines,
        disposition_lines,
        balance_asset_lines,
        balance_equity_liability_lines,
        off_balance_lines,
    )
