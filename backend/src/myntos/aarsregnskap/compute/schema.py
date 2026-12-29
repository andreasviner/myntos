"""Statutory RR-0002-U line keys, ORID mappings, natural sign sides, and thresholds."""

from __future__ import annotations

from decimal import Decimal

ZERO = Decimal("0.00")
ONE_KR = Decimal("1")

# Organisation forms that file årsregnskap from Myntos.
SUPPORTED_FORMS = frozenset({"AS", "ASA"})

# Minimum statutory share capital (aksjeloven § 3-1, allmennaksjeloven § 3-1).
MIN_SHARE_CAPITAL_AS = 30_000
MIN_SHARE_CAPITAL_ASA = 1_000_000

# Statutory audit opt-out thresholds (aksjeloven § 7-6, forskrift 2023).
AUDIT_THRESHOLD_REVENUE = 7_000_000
AUDIT_THRESHOLD_ASSETS = 27_000_000
AUDIT_THRESHOLD_FTE = Decimal("10")

# Vendored Brønnøysundregistrene RR-0002-U XSD numeric limits:
# - Tallrestriksjon (xs:integer): minInclusive="-999999999999999", maxInclusive="999999999999999"
# - NoteDesimalverdiTolvTegn (Jan 2027 xs:decimal): totalDigits="9", fractionDigits="2"
MAX_TALLRESTRIKSJON = 999_999_999_999_999
MAX_NOTE_DECIMAL_DIGITS = 9

# Allowed keys for manual prior-year overrides (every leaf line in P&L,
# disposition, balance sheet, and off-balance-sheet items).
RESULT_LEAF_KEYS: tuple[str, ...] = (
    "salgsinntekt",
    "annen_driftsinntekt",
    "beholdningsendring_varer",
    "varekostnad",
    "lonnskostnad",
    "avskrivning",
    "nedskrivning",
    "annen_driftskostnad",
    "finansinntekt_konsern",
    "finansinntekt_andre_inv",
    "renteinntekt_konsern",
    "annen_renteinntekt",
    "annen_finansinntekt",
    "verdireduksjon_fin_instr",
    "nedskrivning_fin_eiendeler",
    "rentekostnad_konsern",
    "annen_rentekostnad",
    "annen_finanskostnad",
    "skattekostnad",
    "disp_fond",
    "disp_utbytte",
    "disp_konsernbidrag_mottatt",
    "disp_konsernbidrag_avgitt",
    "disp_udekket_tap",
    "disp_annen_egenkapital",
)

BALANCE_LEAF_KEYS: tuple[str, ...] = (
    "utvikling",
    "konsesjoner_rettigheter",
    "utsatt_skattefordel",
    "goodwill",
    "tomter_bygninger",
    "maskiner_anlegg",
    "skip_rigg_fly",
    "driftslosore_inventar",
    "inv_datterselskap",
    "inv_samme_konsern",
    "laan_samme_konsern",
    "inv_tilknyttet",
    "laan_tilknyttet",
    "inv_aksjer_andeler",
    "obligasjoner",
    "andre_langsiktige_fordringer",
    "varer",
    "kundefordringer",
    "andre_kortsiktige_fordringer",
    "konsernfordringer",
    "markedsbaserte_aksjer",
    "andre_fin_instrumenter",
    "bankinnskudd_kontanter",
    "selskapskapital",
    "egne_aksjer",
    "overkurs",
    "annen_innskutt_egenkapital",
    "fond",
    "avsatt_utbytte",
    "annen_egenkapital",
    "udekket_tap",
    "pensjonsforpliktelser",
    "utsatt_skatt",
    "andre_avsetninger",
    "konvertible_laan_lang",
    "obligasjonslaan",
    "gjeld_kredittinst_lang",
    "langsiktig_konserngjeld",
    "ansvarlig_laanekapital",
    "ovrig_langsiktig_gjeld",
    "gjeld_kredittinst_kort",
    "leverandorgjeld",
    "betalbar_skatt",
    "skyldige_offentlige_avgifter",
    "utbytte_gjeld",
    "kortsiktig_konserngjeld",
    "annen_kortsiktig_gjeld",
)

OFF_BALANCE_LEAF_KEYS: tuple[str, ...] = (
    "garantistillelser",
    "pantstillelser",
)

ALL_OVERRIDE_KEYS: frozenset[str] = frozenset(
    (*RESULT_LEAF_KEYS, *BALANCE_LEAF_KEYS, *OFF_BALANCE_LEAF_KEYS)
)

RESULT_LEAF_KEYS_SET: frozenset[str] = frozenset(RESULT_LEAF_KEYS)
BALANCE_LEAF_KEYS_SET: frozenset[str] = frozenset(BALANCE_LEAF_KEYS)

# Natural sign side per leaf line for custom Brønnøysund account mapping.
RESULT_LEAF_SIDE: dict[str, str] = {
    "salgsinntekt": "income",
    "annen_driftsinntekt": "income",
    "beholdningsendring_varer": "cost",
    "varekostnad": "cost",
    "lonnskostnad": "cost",
    "avskrivning": "cost",
    "nedskrivning": "cost",
    "annen_driftskostnad": "cost",
    "finansinntekt_konsern": "income",
    "finansinntekt_andre_inv": "income",
    "renteinntekt_konsern": "income",
    "annen_renteinntekt": "income",
    "annen_finansinntekt": "income",
    "verdireduksjon_fin_instr": "cost",
    "nedskrivning_fin_eiendeler": "cost",
    "rentekostnad_konsern": "cost",
    "annen_rentekostnad": "cost",
    "annen_finanskostnad": "cost",
    "skattekostnad": "cost",
    "disp_fond": "disposition",
    "disp_utbytte": "disposition",
    "disp_konsernbidrag_mottatt": "income",
    "disp_konsernbidrag_avgitt": "disposition",
    "disp_udekket_tap": "disposition",
    "disp_annen_egenkapital": "disposition",
}

BALANCE_LEAF_SIDE: dict[str, str] = {
    **dict.fromkeys(BALANCE_LEAF_KEYS[:23], "asset"),
    **dict.fromkeys(BALANCE_LEAF_KEYS[23:], "claim"),
    "udekket_tap": "loss",
}

# Brønnøysund RR-0002-U leaf line ORIDs: leaf_key -> (orid_current, orid_prior).
LEAF_ORID_MAP: dict[str, tuple[int, int]] = {
    # Resultatregnskap
    "salgsinntekt": (1340, 7965),
    "annen_driftsinntekt": (7709, 7966),
    "beholdningsendring_varer": (16924, 16925),
    "varekostnad": (101, 6977),
    "lonnskostnad": (81, 6979),
    "avskrivning": (2139, 10181),
    "nedskrivning": (2354, 10180),
    "annen_driftskostnad": (82, 7023),
    "finansinntekt_konsern": (27934, 27935),
    "finansinntekt_andre_inv": (27936, 27937),
    "renteinntekt_konsern": (149, 7029),
    "annen_renteinntekt": (150, 7030),
    "annen_finansinntekt": (152, 7032),
    "verdireduksjon_fin_instr": (25004, 25005),
    "nedskrivning_fin_eiendeler": (7035, 7036),
    "rentekostnad_konsern": (7037, 7038),
    "annen_rentekostnad": (2216, 7039),
    "annen_finanskostnad": (156, 7041),
    "skattekostnad": (11835, 11836),
    "disp_fond": (7055, 7056),
    "disp_utbytte": (6112, 9952),
    "disp_konsernbidrag_mottatt": (6113, 10288),
    "disp_konsernbidrag_avgitt": (36636, 36637),
    "disp_udekket_tap": (185, 7070),
    "disp_annen_egenkapital": (7065, 7066),
    # Balanse: eiendeler
    "utvikling": (7073, 7074),
    "konsesjoner_rettigheter": (205, 7075),
    "utsatt_skattefordel": (202, 7076),
    "goodwill": (206, 7077),
    "tomter_bygninger": (1976, 8007),
    "maskiner_anlegg": (1975, 8008),
    "skip_rigg_fly": (1348, 7084),
    "driftslosore_inventar": (7725, 8009),
    "inv_datterselskap": (9686, 10289),
    "inv_samme_konsern": (7727, 8012),
    "laan_samme_konsern": (6500, 7093),
    "inv_tilknyttet": (7726, 8013),
    "laan_tilknyttet": (7098, 7099),
    "inv_aksjer_andeler": (7100, 7101),
    "obligasjoner": (27583, 27584),
    "andre_langsiktige_fordringer": (203, 27585),
    "varer": (326, 797),
    "kundefordringer": (116, 6921),
    "andre_kortsiktige_fordringer": (282, 7112),
    "konsernfordringer": (7128, 6946),
    "markedsbaserte_aksjer": (7117, 7118),
    "andre_fin_instrumenter": (6429, 7123),
    "bankinnskudd_kontanter": (786, 8019),
    # Balanse: egenkapital og gjeld
    "selskapskapital": (20488, 20489),
    "egne_aksjer": (7131, 7132),
    "overkurs": (2585, 7135),
    "annen_innskutt_egenkapital": (17110, 17111),
    "fond": (27579, 27580),
    "avsatt_utbytte": (23857, 23858),
    "annen_egenkapital": (3274, 7140),
    "udekket_tap": (249, 7141),
    "pensjonsforpliktelser": (238, 6685),
    "utsatt_skatt": (237, 7143),
    "andre_avsetninger": (7157, 7146),
    "konvertible_laan_lang": (7147, 7148),
    "obligasjonslaan": (6091, 7149),
    "gjeld_kredittinst_lang": (7150, 7151),
    "langsiktig_konserngjeld": (2256, 7152),
    "ansvarlig_laanekapital": (243, 9989),
    "ovrig_langsiktig_gjeld": (242, 7155),
    "gjeld_kredittinst_kort": (10926, 13203),
    "leverandorgjeld": (220, 7162),
    "betalbar_skatt": (2483, 10293),
    "skyldige_offentlige_avgifter": (225, 7170),
    "utbytte_gjeld": (235, 7171),
    "kortsiktig_konserngjeld": (2255, 7175),
    "annen_kortsiktig_gjeld": (236, 7182),
    # Poster utenom balansen
    "garantistillelser": (16920, 16921),
    "pantstillelser": (16922, 16923),
}

RESULT_LINE_LABELS: dict[str, str] = {
    "salgsinntekt": "Salgsinntekt",
    "annen_driftsinntekt": "Annen driftsinntekt",
    "beholdningsendring_varer": "Endring i beholdning av varer under tilvirkning og ferdig varer",
    "varekostnad": "Varekostnad",
    "lonnskostnad": "Lønnskostnad",
    "avskrivning": "Avskrivning på varige driftsmidler og immaterielle eiendeler",
    "nedskrivning": "Nedskrivning av varige driftsmidler og immaterielle eiendeler",
    "annen_driftskostnad": "Annen driftskostnad",
    "finansinntekt_konsern": "Inntekt på investering i datterselskap og tilknyttet selskap",
    "finansinntekt_andre_inv": "Inntekt på andre investeringer",
    "renteinntekt_konsern": "Renteinntekt fra foretak i samme konsern",
    "annen_renteinntekt": "Annen renteinntekt",
    "annen_finansinntekt": "Annen finansinntekt",
    "verdireduksjon_fin_instr": "Verdireduksjon finansielle instrumenter",
    "nedskrivning_fin_eiendeler": "Nedskrivning av finansielle eiendeler",
    "rentekostnad_konsern": "Rentekostnad til foretak i samme konsern",
    "annen_rentekostnad": "Annen rentekostnad",
    "annen_finanskostnad": "Annen finanskostnad",
    "skattekostnad": "Skattekostnad",
    "disp_fond": "Overføring til/fra fond",
    "disp_utbytte": "Ordinært utbytte",
    "disp_konsernbidrag_mottatt": "Mottatt konsernbidrag",
    "disp_konsernbidrag_avgitt": "Avgitt konsernbidrag",
    "disp_udekket_tap": "Udekket tap",
    "disp_annen_egenkapital": "Overføring til/fra annen egenkapital",
}

BALANCE_LINE_LABELS: dict[str, str] = {
    "utvikling": "Utvikling",
    "konsesjoner_rettigheter": "Konsesjoner, patenter, lisenser og rettigheter",
    "utsatt_skattefordel": "Utsatt skattefordel",
    "goodwill": "Goodwill",
    "tomter_bygninger": "Tomter, bygninger og annen fast eiendom",
    "maskiner_anlegg": "Maskiner og anlegg",
    "skip_rigg_fly": "Skip, rigger, fly og lignende",
    "driftslosore_inventar": "Driftsløsøre, inventar, verktøy og kontormaskiner",
    "inv_datterselskap": "Investering i datterselskap",
    "inv_samme_konsern": "Investering i annet foretak i samme konsern",
    "laan_samme_konsern": "Lån til foretak i samme konsern",
    "inv_tilknyttet": "Investeringer i tilknyttet selskap",
    "laan_tilknyttet": "Lån til tilknyttet selskap",
    "inv_aksjer_andeler": "Investeringer i aksjer og andeler",
    "obligasjoner": "Obligasjoner",
    "andre_langsiktige_fordringer": "Andre langsiktige fordringer",
    "varer": "Varer",
    "kundefordringer": "Kundefordringer",
    "andre_kortsiktige_fordringer": "Andre fordringer",
    "konsernfordringer": "Konsernfordringer",
    "markedsbaserte_aksjer": "Markedsbaserte aksjer",
    "andre_fin_instrumenter": "Andre finansielle instrumenter",
    "bankinnskudd_kontanter": "Bankinnskudd, kontanter og lignende",
    "selskapskapital": "Aksjekapital",
    "egne_aksjer": "Beholdning av egne aksjer",
    "overkurs": "Overkurs",
    "annen_innskutt_egenkapital": "Annen innskutt egenkapital",
    "fond": "Fond",
    "avsatt_utbytte": "Avsatt utbytte",
    "annen_egenkapital": "Annen egenkapital",
    "udekket_tap": "Udekket tap (fratrekk)",
    "pensjonsforpliktelser": "Pensjonsforpliktelser",
    "utsatt_skatt": "Utsatt skatt",
    "andre_avsetninger": "Andre avsetninger for forpliktelser",
    "konvertible_laan_lang": "Konvertible lån (langsiktig)",
    "obligasjonslaan": "Obligasjonslån",
    "gjeld_kredittinst_lang": "Gjeld til kredittinstitusjoner (langsiktig)",
    "langsiktig_konserngjeld": "Langsiktig konserngjeld",
    "ansvarlig_laanekapital": "Ansvarlig lånekapital",
    "ovrig_langsiktig_gjeld": "Øvrig langsiktig gjeld",
    "gjeld_kredittinst_kort": "Gjeld til kredittinstitusjoner (kortsiktig)",
    "leverandorgjeld": "Leverandørgjeld",
    "betalbar_skatt": "Betalbar skatt",
    "skyldige_offentlige_avgifter": "Skyldige offentlige avgifter",
    "utbytte_gjeld": "Utbytte",
    "kortsiktig_konserngjeld": "Kortsiktig konserngjeld",
    "annen_kortsiktig_gjeld": "Annen kortsiktig gjeld",
}
