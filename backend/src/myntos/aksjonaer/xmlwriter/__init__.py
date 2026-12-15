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
    _NO_ISIN,
    _PHONE_CLEAN,
    _PHONE_VALID,
    _POSTAL_4,
    _SIX,
    _TWO,
    _ZERO,
    BuiltFilingXml,
    ContactInfo,
    _add,
    _clean_phone,
    _dec_d,
    _event_dt,
    _fmt_decimal,
    _fmt_dt,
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
    _MAX_UPLOAD_XML_DOCS,
    _ORGNR_DIGITS_RE,
    _XML_ENCODING_RE,
    _ZIP_CHUNK_BYTES,
    ParsedPrefill,
    PrefillShareClass,
    PrefillShareholder,
    _decode_xml_fallback,
    _find_decimal,
    _find_int,
    _find_text,
    _local,
    _normalise_class_code,
    _read_zip_member_bounded,
    _split_skjema_roots,
    extract_xml_documents_from_uploads,
    parse_prefill_documents,
)
from myntos.aksjonaer.xmlwriter.underskjema import build_filing_xml, build_underskjema

__all__ = [
    "_MAX_UPLOAD_UNPACKED_BYTES",
    "_MAX_UPLOAD_XML_DOCS",
    "_NO_ISIN",
    "_ORGNR_DIGITS_RE",
    "_PHONE_CLEAN",
    "_PHONE_VALID",
    "_POSTAL_4",
    "_SIX",
    "_TWO",
    "_XML_ENCODING_RE",
    "_ZERO",
    "_ZIP_CHUNK_BYTES",
    "BuiltFilingXml",
    "ContactInfo",
    "ParsedPrefill",
    "PrefillShareClass",
    "PrefillShareholder",
    "_add",
    "_clean_phone",
    "_dec_d",
    "_decode_xml_fallback",
    "_event_dt",
    "_find_decimal",
    "_find_int",
    "_find_text",
    "_fmt_decimal",
    "_fmt_dt",
    "_grp",
    "_int_d",
    "_local",
    "_no_isin_d",
    "_normalise_class_code",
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
