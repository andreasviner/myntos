"""RF-1086 XML generation (Hovedskjema + Underskjema) and Skatteetaten prefill parsing.

Every element name, nesting order, ``gruppeid``, ``orid``, and number format
follows Skatteetaten's published XSDs verbatim:
- ``aksjonaerregisteroppgaveHovedskjema.xsd`` (``skjemanummer="890"``, ``RF-1086``)
- ``aksjonaerregisteroppgaveUnderskjema.xsd`` (``skjemanummer="923"``, ``RF-1086-U``)

Note that Skatteetaten's XSDs carry a few historic spellings
(``AksjerLividasjonMvAntall``, ``AksjerSlettedeLividasjonMvTidspunkt``,
``AksjonarUtenlandskIdenifikasjonsnummer``,
``EnhetSlettedeSpleisMvDatterselskaovertakendeOrganisasjonsnumm``,
``EnhetOvertakendeKonsernfusjonKonsernfisjonOrganisasjonnummer``,
``EnhetAksjetypeOvertakendeMorsselskap``,
``AksjerSpleisMvOvetakendeISIN``); those are preserved verbatim so schema
validation succeeds.
"""

from __future__ import annotations

from myntos.aksjonaer.xmlwriter.common import (
    _POSTAL_4,
    _SIX,
    _ZERO,
    BuiltFilingXml,
    ContactInfo,
    _add,
    _clean_phone,
    _dec_d,
    _event_dt,
    _fmt_decimal,
    _grp,
    _int_d,
    _no_isin_d,
    _serialise,
    _split_address,
    _str_d,
)
from myntos.aksjonaer.xmlwriter.hovedskjema import build_hovedskjema
from myntos.aksjonaer.xmlwriter.prefill import (
    _MAX_UPLOAD_UNPACKED_BYTES,
    _ORGNR_DIGITS_RE,
    ParsedPrefill,
    PrefillShareClass,
    PrefillShareholder,
    _find_decimal,
    _find_int,
    _local,
    _read_zip_member_bounded,
    _split_skjema_roots,
    extract_xml_documents_from_uploads,
    parse_prefill_documents,
)
from myntos.aksjonaer.xmlwriter.underskjema import build_filing_xml, build_underskjema

__all__ = [
    "_MAX_UPLOAD_UNPACKED_BYTES",
    "_ORGNR_DIGITS_RE",
    "_POSTAL_4",
    "_SIX",
    "_ZERO",
    "BuiltFilingXml",
    "ContactInfo",
    "ParsedPrefill",
    "PrefillShareClass",
    "PrefillShareholder",
    "_add",
    "_clean_phone",
    "_dec_d",
    "_event_dt",
    "_find_decimal",
    "_find_int",
    "_fmt_decimal",
    "_grp",
    "_int_d",
    "_local",
    "_no_isin_d",
    "_read_zip_member_bounded",
    "_serialise",
    "_split_address",
    "_split_skjema_roots",
    "_str_d",
    "build_filing_xml",
    "build_hovedskjema",
    "build_underskjema",
    "extract_xml_documents_from_uploads",
    "parse_prefill_documents",
]
