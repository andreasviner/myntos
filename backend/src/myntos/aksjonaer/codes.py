"""Official Skatteetaten RF-1086 code tables and identifier validators.

Every code value below matches Skatteetaten's published XSDs
(``aksjonaerregisteroppgaveHovedskjema.xsd`` and
``aksjonaerregisteroppgaveUnderskjema.xsd``). Keeping the closed sets and their
Norwegian labels in one module guarantees the API, pre-flight checks, XML
builder, and frontend always agree.
"""

from __future__ import annotations

import enum
import re

from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.pii import validate_fnr

# Skatteetaten's KodelisteAksjeklasse (01..13).
SHARE_CLASS_CODES: dict[str, str] = {
    "01": "Ordinære aksjer",
    "02": "A-aksjer",
    "03": "B-aksjer",
    "04": "C-aksjer",
    "05": "Preferanseaksjer",
    "06": "Andre aksjer",
    "07": "D-aksjer",
    "08": "E-aksjer",
    "09": "F-aksjer",
    "10": "G-aksjer",
    "11": "H-aksjer",
    "12": "I-aksjer",
    "13": "J-aksjer",
}

_CLASS_CODE_ALIASES: dict[str, str] = {
    "ord": "01",
    "ordinaer": "01",
    "ordinær": "01",
    "ordinære": "01",
    "ordinære aksjer": "01",
    "a": "02",
    "a-aksjer": "02",
    "b": "03",
    "b-aksjer": "03",
    "c": "04",
    "c-aksjer": "04",
    "pref": "05",
    "preferanse": "05",
    "preferanseaksjer": "05",
    "andre": "06",
    "andre aksjer": "06",
    "d": "07",
    "d-aksjer": "07",
    "e": "08",
    "e-aksjer": "08",
    "f": "09",
    "f-aksjer": "09",
    "g": "10",
    "g-aksjer": "10",
    "h": "11",
    "h-aksjer": "11",
    "i": "12",
    "i-aksjer": "12",
    "j": "13",
    "j-aksjer": "13",
}


class ShareholderKind(enum.StrEnum):
    PERSON = "person"
    SELSKAP = "selskap"
    UTENLANDSK = "utenlandsk"


class EventType(enum.StrEnum):
    STIFTELSE = "stiftelse"
    NYEMISJON = "nyemisjon"
    OVERDRAGELSE = "overdragelse"
    UTBYTTE = "utbytte"
    SPLITT = "splitt"
    SPLEIS = "spleis"
    FONDSEMISJON = "fondsemisjon"
    KAPITALFORHOYELSE_PALYDENDE = "kapitalforhoyelse_palydende"
    KAPITALNEDSETTELSE = "kapitalnedsettelse"
    LIKVIDASJON = "likvidasjon"
    FUSJON_TILGANG = "fusjon_tilgang"
    FISJON_TILGANG = "fisjon_tilgang"
    FUSJON_AVGANG = "fusjon_avgang"
    FISJON_AVGANG = "fisjon_avgang"
    UTFISJONERING_PALYDENDE = "utfisjonering_palydende"
    KLASSEENDRING = "klasseendring"
    TILBAKEBETALING_KAPITAL = "tilbakebetaling_kapital"


class EventLineRole(enum.StrEnum):
    MOTTAKER = "mottaker"
    AVGIVER = "avgiver"


# Post 8 (Hovedskjema) dividend event types (KodelisteSKD_RF1086_TransTyper_p8).
UTBYTTE_SUBTYPES: dict[str, str] = {
    "Y": "Ordinært eller tilleggsutbytte",
    "Z": "Skattepliktig lån eller annen utdeling",
    "13": "Annen skatterettslig utdeling (kode 13)",
}

# Post 9 (Hovedskjema) and Post 23 (Underskjema) issuance types (KodelisteSKD_RF1086_TransTyper_p9).
EMISJON_SUBTYPES: dict[str, str] = {
    "N": "Stiftelse eller nyemisjon (kontantinnskudd)",
    "NF": "Stiftelse eller nyemisjon med tingsinnskudd (f.eks. aksjebytte)",
    "NK": "Nyemisjon ved konvertering av fordring",
    "NAK": "Nyemisjon rettet mot ansatte",
    "TN": "Stiftelse eller nyemisjon med skatteinsentiv for oppstartsselskap",
    "T": "Skattefri omdanning av ENK eller ANS/DA til AS",
    "M": "Nyemisjon ved konsernintern overføring",
    "FS": "Nyemisjon ved fusjon eller fisjon",
    "IP": "Nyemisjon ved skattepliktig fusjon",
    "UP": "Nyemisjon ved skattepliktig fisjon",
}

# Transfer subtypes: maps domain key to (buyer Post 23 code, seller Post 25 code, label).
OVERDRAGELSE_SUBTYPES: dict[str, tuple[str, str, str]] = {
    "salg": ("K", "R", "Kjøp og salg"),
    "arv": ("A", "A", "Arv (uten kontinuitet)"),
    "gave": ("G", "G", "Gave (uten kontinuitet)"),
    "arv_gave_kontinuitet": ("GK", "GK", "Avgiftsfri arv eller gave med kontinuitet"),
    "avgiftspliktig_arv_gave": ("AK", "AK", "Avgiftspliktig arv eller gave med kontinuitet"),
    "gavesalg": ("GS", "GS", "Gavesalg (med kontinuitet)"),
    "overforing_kontinuitet": ("OK", "OK", "Overføring med skattemessig kontinuitet"),
    "skilsmisse": ("ES", "ES", "Fordeling mellom ektefeller ved skilsmisse"),
    "konsernintern": ("O", "O", "Konsernintern overføring"),
    "aksjebytte_fusjon_fisjon": ("FS", "FS", "Aksjebytte eller overføring ved fusjon/fisjon"),
}

# Transfer codes whose Skatteetaten business validation requires counterparty ID
# on Post 23 / Post 25 (docs/api/innrapportering-aksjonaerregisteroppgave.md).
CONTINUITY_FNR_REQUIRED: frozenset[str] = frozenset({"AK", "GS", "ES"})
CONTINUITY_ANY_ID_REQUIRED: frozenset[str] = frozenset({"OK", "GK"})

# Fondsemisjon subtypes: new shares (Post 10/24) vs increased par value (Post 14).
FONDSEMISJON_SUBTYPES: dict[str, str] = {
    "nye_aksjer": "Fondsemisjon med nye aksjer",
    "okning_palydende": "Fondsemisjon ved økning av pålydende",
}

# Post 15 & Post 29 (KodelisteSKD_RF1086_TransTyper_p29).
KAPITALFORHOYELSE_PALYDENDE_SUBTYPES: dict[str, str] = {
    "6": "Nyemisjon ved økning av pålydende (kontantinnskudd)",
    "8": "Skattefri fisjon ved økning av pålydende",
    "9": "Skattefri fusjon ved økning av pålydende",
    "11": "Forenklet mor-datter-fusjon ved økning av pålydende",
    "12": "Konvertering av fordring ved økning av pålydende",
    "13": "Tingsinnskudd eller annen økning av pålydende",
}

# Kapitalnedsettelse subtypes (Post 17+27, Post 16, Post 13+28).
KAPITALNEDSETTELSE_SUBTYPES: dict[str, str] = {
    "utbetaling": "Nedsettelse av pålydende med utbetaling til aksjonærene",
    "tapsdekning": "Nedsettelse av pålydende til dekning av tap",
    "overkurs": "Tilbakebetaling av tidligere innbetalt overkurs",
}

# Post 11 & Post 25 deletion / liquidation subtypes (KodelisteSKD_RF1086_TransTyper_p11).
LIKVIDASJON_SUBTYPES: dict[str, str] = {
    "L": "Likvidasjon (oppløsning og sletting av hele selskapet)",
    "PLD": "Partiell likvidasjon (innløsning av aksjer med utbetaling)",
    "PLS": "Partiell likvidasjon (sletting av aksjer)",
    "W": "Sletting av egne aksjer (tapsdekning / avsetning til fond)",
    "IP": "Skattepliktig fusjon (sletting av aksjer)",
    "UP": "Skattepliktig fisjon (sletting av aksjer)",
    "UII": "Skattepliktig innløsning ved skattefri fisjon/fusjon",
    "FS": "Fusjon eller fisjon (avgang)",
}

# Post 10 & Post 24 tax-free merger issuance (KodelisteSKD_RF1086_TransTyper_p10/p24).
FUSJON_TILGANG_SUBTYPES: dict[str, str] = {
    "U": "Skattefri fusjon (utstedelse av vederlagsaksjer)",
    "US": "Skattefri fusjon med sletting av egne aksjer",
}

# Post 10 & Post 24 tax-free demerger issuance.
FISJON_TILGANG_SUBTYPES: dict[str, str] = {
    "I": "Skattefri fisjon (utstedelse av vederlagsaksjer i overtakende/nytt selskap)",
}

# Post 12 & Post 26 tax-free merger deletion (KodelisteSKD_RF1086_TransTyper_p12).
FUSJON_AVGANG_SUBTYPES: dict[str, str] = {
    "U": "Skattefri fusjon eller trekantfusjon (overdragende selskap slettes)",
    "US": "Skattefri fusjon med sletting av egne aksjer",
    "UM": "Forenklet mor-datter-fusjon (avgang)",
}

# Post 12 & Post 26 tax-free demerger deletion (sletting av aksjer).
FISJON_AVGANG_SUBTYPES: dict[str, str] = {
    "I": "Skattefri fisjon med sletting av aksjer",
}

# Post 18 & Post 30 tax-free demerger via par-value reduction (KodelisteSKD_RF1086_TransTyper_p18).
UTFISJONERING_SUBTYPES: dict[str, str] = {
    "IR": "Skattefri utfisjonering ved reduksjon av pålydende (standard / trekantfisjon)",
    "IRO": "Skattefri utfisjonering ved reduksjon av pålydende (uten overtakende org.nr.)",
}

# Post 10/12 & Post 24/26 share class merge/split or ISIN correction.
KLASSEENDRING_SUBTYPES: dict[str, str] = {
    "SD_INN": "Sammenslåing eller deling av aksjeklasse - tilgang (Post 10/24)",
    "SD_UT": "Sammenslåing eller deling av aksjeklasse - avgang (Post 12/26)",
    "C": "Korrigering av aksjeklasse eller ISIN (Post 10)",
}

# Post 22 repayment of previously paid-in capital without par-value reduction.
TILBAKEBETALING_KAPITAL_SUBTYPES: dict[str, str] = {
    "10": "Tilbakebetaling av tidligere innbetalt kapital",
    "AT": "Annen tilbakebetaling av innbetalt kapital",
    "ET": "Ekstraordinær tilbakebetaling av innbetalt kapital",
}

_FOREIGN_ID_RE = re.compile(r"^UTL[0-9]{9}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_ISIN_RE = re.compile(r"^[A-Z0-9]{1,35}$")
_NO_ISIN_RE = re.compile(r"^NO[0-9]{10}$")
_TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$")


def normalize_share_class_code(raw: str | None) -> str:
    """Normalise Skatteetaten share-class hints ('1', '01', 'A-aksjer', 'ordinaer')."""
    if not raw:
        return "01"
    cleaned = raw.strip()
    if cleaned in SHARE_CLASS_CODES:
        return cleaned
    if cleaned.isdigit():
        padded = cleaned.zfill(2)
        if padded in SHARE_CLASS_CODES:
            return padded
    alias = _CLASS_CODE_ALIASES.get(cleaned.casefold())
    if alias is not None:
        return alias
    if cleaned.casefold().startswith("ordin"):
        return "01"
    return "01"


def validate_share_class_code(code: str) -> str:
    cleaned = code.strip()
    if cleaned not in SHARE_CLASS_CODES:
        raise InvalidAksjonaerDataError(
            "aksjeklassekode må være en gyldig kode fra Skatteetatens liste (01 til 13)"
        )
    return cleaned


def validate_country_code(code: str) -> str:
    cleaned = code.strip().upper()
    if not _COUNTRY_RE.match(cleaned):
        raise InvalidAksjonaerDataError("landkode må være to store bokstaver (for eksempel NO)")
    return cleaned


def validate_isin(isin: str | None) -> str | None:
    if isin is None:
        return None
    cleaned = isin.strip().upper()
    if not cleaned:
        return None
    if not _ISIN_RE.match(cleaned):
        raise InvalidAksjonaerDataError(
            "ISIN kan bare inneholde bokstaver og siffer (maks 35 tegn)"
        )
    return cleaned


def validate_no_isin(isin: str | None) -> str | None:
    """Validate Norwegian 12-character ISIN required by RF-1086 restructuring fields."""
    if isin is None:
        return None
    cleaned = isin.strip().upper()
    if not cleaned:
        return None
    if not _NO_ISIN_RE.match(cleaned):
        raise InvalidAksjonaerDataError(
            "ISIN ved fusjon/fisjon må ha formatet NO etterfulgt av 10 siffer "
            "(for eksempel NO0010000001)"
        )
    return cleaned


def validate_event_time(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if not _TIME_RE.match(cleaned):
        raise InvalidAksjonaerDataError(
            "klokkeslett må ha formatet TT:MM:SS (for eksempel 12:00:00)"
        )
    return cleaned


def validate_national_id(raw: str) -> str:
    """Normalise and mod-11 check a Norwegian fødselsnummer or D-nummer.

    Checks both control digits (k1 and k2). Accepts real fødselsnumre,
    D-numre (day +40), and Skatteetaten Tenor synthetic numbers (month +80),
    all of which satisfy the standard Norwegian mod-11 weights.
    """
    try:
        return validate_fnr(raw)
    except InvalidPayrollDataError as err:
        raise InvalidAksjonaerDataError(str(err)) from err


def mask_national_id(national_id: str | None) -> str | None:
    """Return ``DDMMYY *****`` so lists never expose the personal suffix."""
    if not national_id or len(national_id) != 11:
        return None
    return f"{national_id[:6]} *****"


def validate_shareholder_orgnr(raw: str) -> str:
    try:
        return validate_orgnr(raw)
    except InvalidOrgnrError as err:
        raise InvalidAksjonaerDataError(str(err)) from err


def validate_foreign_id(raw: str) -> str:
    cleaned = raw.strip().upper().replace(" ", "")
    if not _FOREIGN_ID_RE.match(cleaned):
        raise InvalidAksjonaerDataError(
            "utenlandsk aksjonær-ID må ha formen UTL etterfulgt av 9 siffer"
        )
    return cleaned


EVENT_SUBTYPES: dict[EventType, tuple[str, ...]] = {
    EventType.STIFTELSE: tuple(EMISJON_SUBTYPES),
    EventType.NYEMISJON: tuple(EMISJON_SUBTYPES),
    EventType.OVERDRAGELSE: tuple(OVERDRAGELSE_SUBTYPES),
    EventType.UTBYTTE: tuple(UTBYTTE_SUBTYPES),
    EventType.FONDSEMISJON: tuple(FONDSEMISJON_SUBTYPES),
    EventType.KAPITALFORHOYELSE_PALYDENDE: tuple(KAPITALFORHOYELSE_PALYDENDE_SUBTYPES),
    EventType.KAPITALNEDSETTELSE: tuple(KAPITALNEDSETTELSE_SUBTYPES),
    EventType.LIKVIDASJON: tuple(LIKVIDASJON_SUBTYPES),
    EventType.FUSJON_TILGANG: tuple(FUSJON_TILGANG_SUBTYPES),
    EventType.FISJON_TILGANG: tuple(FISJON_TILGANG_SUBTYPES),
    EventType.FUSJON_AVGANG: tuple(FUSJON_AVGANG_SUBTYPES),
    EventType.FISJON_AVGANG: tuple(FISJON_AVGANG_SUBTYPES),
    EventType.UTFISJONERING_PALYDENDE: tuple(UTFISJONERING_SUBTYPES),
    EventType.KLASSEENDRING: tuple(KLASSEENDRING_SUBTYPES),
    EventType.TILBAKEBETALING_KAPITAL: tuple(TILBAKEBETALING_KAPITAL_SUBTYPES),
}


def validate_event_subtype(event_type: EventType, subtype: str | None) -> str | None:
    """Validate and canonicalise ``subtype`` against the allowed RF-1086 code table."""
    if subtype is None:
        return None
    cleaned = subtype.strip()
    if not cleaned:
        return None
    allowed = EVENT_SUBTYPES.get(event_type)
    if allowed is None:
        raise InvalidAksjonaerDataError(
            f"hendelsestypen «{event_type.value}» støtter ikke undertype ({cleaned})"
        )
    canonical_by_folded = {code.casefold(): code for code in allowed}
    matched = canonical_by_folded.get(cleaned.casefold())
    if matched is None:
        valid_list = ", ".join(allowed)
        raise InvalidAksjonaerDataError(
            f"ugyldig undertype «{cleaned}» for hendelsestypen «{event_type.value}» "
            f"(tillatte verdier: {valid_list})"
        )
    return matched


def event_requires_positive_line_shares(event_type: EventType, subtype: str | None) -> bool:
    """Whether every shareholder line on this event must carry at least 1 share."""
    if event_type in (
        EventType.STIFTELSE,
        EventType.NYEMISJON,
        EventType.OVERDRAGELSE,
        EventType.SPLITT,
        EventType.SPLEIS,
        EventType.LIKVIDASJON,
        EventType.FUSJON_TILGANG,
        EventType.FISJON_TILGANG,
        EventType.FUSJON_AVGANG,
        EventType.FISJON_AVGANG,
    ):
        return True
    if event_type is EventType.FONDSEMISJON:
        return (subtype or "nye_aksjer").strip().casefold() == "nye_aksjer"
    if event_type is EventType.KLASSEENDRING:
        return (subtype or "SD_INN").strip().upper() in ("SD_INN", "SD_UT")
    return False
