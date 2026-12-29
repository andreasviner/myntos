"""Statutory filings, receipts, imported documents, and company logo dump sections."""

from __future__ import annotations

from typing import Any

from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.ledger.models import Company
from myntos.saft.archive import safe_relative_path as _safe_relative_path
from myntos.saft.dump_export.common import (
    _EXT_FOR_MIME,
    _DumpWriter,
    _load_or_missing,
    is_enk_skattemelding_filing,
)
from myntos.saft.dump_export.snapshot import DumpSnapshot
from myntos.storage.base import DocumentStorage


async def _export_filings(
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
    snapshot: DumpSnapshot,
    include_unmasked_fnr_filings: bool = True,
) -> None:
    """Export MVA, skattemelding, RF-1086, årsregnskap, and a-melding filings and receipts."""
    filings_json: dict[str, list[dict[str, Any]]] = {
        "mva": [],
        "skattemelding": [],
        "rf1086": [],
        "aarsregnskap": [],
        "amelding": [],
    }
    mva_filings = snapshot.mva_filings
    for mf in mva_filings:
        prefix = f"innleveringer/mva/{mf.year}-termin{mf.period_index}-id{mf.id}"
        mva_xml: str | None = (
            writer.add_bytes(f"{prefix}/melding.xml", mf.melding_xml.encode("utf-8"))
            if mf.melding_xml
            else None
        )
        doc_arcs: list[str] = []
        for mdoc in mf.documents:
            safe_m = f"{sanitise_filename(mdoc.data_type)}_{sanitise_filename(mdoc.filename)}"
            t = f"{prefix}/{safe_m}"
            c, miss = await _load_or_missing(
                storage, mdoc.storage_key, label=f"MVA-dokument id {mdoc.id}"
            )
            if c is not None:
                doc_arcs.append(writer.add_bytes(t, c))
            elif miss is not None:
                writer.add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                writer.warnings.append(f"Mangler MVA-dokument id {mdoc.id}.")
        filings_json["mva"].append(
            {
                "year": mf.year,
                "term": mf.period_index,
                "status": mf.status,
                "xml_path": mva_xml,
                "documents": doc_arcs,
            }
        )

    skatt_filings = snapshot.skatt_filings
    for sf in skatt_filings:
        prefix = f"innleveringer/skattemelding/{sf.year}-id{sf.id}"
        is_enk_filing = is_enk_skattemelding_filing(company, sf)
        omit_enk_skatt = is_enk_filing and not include_unmasked_fnr_filings
        skatt_xml: str | None = (
            writer.add_bytes(f"{prefix}/skattemelding.xml", sf.request_xml.encode("utf-8"))
            if sf.request_xml and not omit_enk_skatt
            else None
        )
        doc_arcs = []
        if not omit_enk_skatt:
            for sdoc in sf.documents:
                safe_s = f"{sanitise_filename(sdoc.data_type)}_{sanitise_filename(sdoc.filename)}"
                t = f"{prefix}/{safe_s}"
                c, miss = await _load_or_missing(
                    storage, sdoc.storage_key, label=f"skattemelding-dokument id {sdoc.id}"
                )
                if c is not None:
                    doc_arcs.append(writer.add_bytes(t, c))
                elif miss is not None:
                    writer.add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                    writer.warnings.append(f"Mangler skattemelding-dokument id {sdoc.id}.")
        filings_json["skattemelding"].append(
            {
                "year": sf.year,
                "status": sf.status,
                "xml_path": skatt_xml,
                "documents": doc_arcs,
            }
        )

    skatt_atts = snapshot.skatt_atts
    for satt in skatt_atts:
        safe_sa = sanitise_filename(satt.filename)
        t = f"innleveringer/skattemelding/{satt.year}_vedlegg_id{satt.id}_{safe_sa}"
        c, miss = await _load_or_missing(
            storage, satt.storage_key, label=f"skattemelding-vedlegg id {satt.id}"
        )
        if c is not None:
            writer.add_bytes(t, c)
        elif miss is not None:
            writer.add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
            writer.warnings.append(f"Mangler skattemelding-vedlegg id {satt.id}.")

    rf_filings = snapshot.rf_filings
    for rf in rf_filings:
        safe_cls = sanitise_filename(rf.share_class_code)
        prefix = f"innleveringer/rf-1086/{rf.year}-klasse{safe_cls}-id{rf.id}"
        rf_xml: str | None = (
            writer.add_bytes(f"{prefix}/hovedskjema.xml", rf.hovedskjema_xml.encode("utf-8"))
            if rf.hovedskjema_xml
            else None
        )
        for rdoc in rf.documents:
            rdtype = rdoc.document_type.lower()
            rfname = rdoc.filename.lower()
            if not include_unmasked_fnr_filings and (
                "underskjema" in rdtype
                or "rf-1086-u" in rdtype
                or "underskjema" in rfname
                or "rf-1086-u" in rfname
            ):
                # RF-1086-U underskjema XMLs contain unmasked shareholder fnr.
                continue
            rtype = sanitise_filename(rdoc.document_type)
            rname = sanitise_filename(rdoc.filename)
            t = f"{prefix}/{rtype}_{rname}"
            c, miss = await _load_or_missing(
                storage, rdoc.storage_key, label=f"RF-1086-dokument id {rdoc.id}"
            )
            if c is not None:
                writer.add_bytes(t, c)
            elif miss is not None:
                writer.add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                writer.warnings.append(f"Mangler RF-1086-dokument id {rdoc.id}.")
        filings_json["rf1086"].append({"year": rf.year, "status": rf.status, "xml_path": rf_xml})

    aars_filings = snapshot.aars_filings
    for af in aars_filings:
        prefix = f"innleveringer/aarsregnskap/{af.year}-id{af.id}"
        aars_xml: str | None = (
            writer.add_bytes(f"{prefix}/hovedskjema.xml", af.hovedskjema_xml.encode("utf-8"))
            if af.hovedskjema_xml
            else None
        )
        if af.underskjema_xml:
            writer.add_bytes(f"{prefix}/underskjema.xml", af.underskjema_xml.encode("utf-8"))
        for adoc in af.documents:
            if not include_unmasked_fnr_filings and (
                "signatur" in adoc.document_type.lower() or "signatur" in adoc.filename.lower()
            ):
                # Signature JSON holds unmasked 11-digit board personNumber.
                continue
            atype = sanitise_filename(adoc.document_type)
            aname = sanitise_filename(adoc.filename)
            t = f"{prefix}/{atype}_{aname}"
            c, miss = await _load_or_missing(
                storage, adoc.storage_key, label=f"årsregnskap-dokument id {adoc.id}"
            )
            if c is not None:
                writer.add_bytes(t, c)
            elif miss is not None:
                writer.add_bytes(f"{t}.mangler.txt", miss.encode("utf-8"))
                writer.warnings.append(f"Mangler årsregnskap-dokument id {adoc.id}.")
        filings_json["aarsregnskap"].append(
            {"year": af.year, "status": af.status, "xml_path": aars_xml}
        )

    amelding_subs = snapshot.amelding_subs
    for am in amelding_subs:
        prefix = f"innleveringer/amelding/{am.period}-id{am.id}"
        if include_unmasked_fnr_filings and am.a02_xml_storage_key:
            c, miss = await _load_or_missing(
                storage, am.a02_xml_storage_key, label=f"a-melding A02 id {am.id}"
            )
            if c is not None:
                writer.add_bytes(f"{prefix}/a02.xml", c)
            elif miss is not None:
                writer.add_bytes(f"{prefix}/a02.xml.mangler.txt", miss.encode("utf-8"))
                writer.warnings.append(f"Mangler A02 XML for a-melding id {am.id}.")
        if include_unmasked_fnr_filings and am.a03_storage_key:
            c, miss = await _load_or_missing(
                storage, am.a03_storage_key, label=f"a-melding A03 id {am.id}"
            )
            if c is not None:
                writer.add_bytes(f"{prefix}/a03.json", c)
            elif miss is not None:
                writer.add_bytes(f"{prefix}/a03.json.mangler.txt", miss.encode("utf-8"))
                writer.warnings.append(f"Mangler A03 kvittering for a-melding id {am.id}.")
        filings_json["amelding"].append({"year": am.year, "month": am.month, "status": am.status})
    writer.add_json("data/innleveringer.json", filings_json)


async def _export_imported_docs_and_logo(
    storage: DocumentStorage,
    writer: _DumpWriter,
    *,
    company: Company,
    snapshot: DumpSnapshot,
) -> str | None:
    """Export previously imported documents and the company logo, returning logo archive path."""
    for imp_doc in snapshot.imported_docs:
        rel = _safe_relative_path(imp_doc.path, fallback=imp_doc.filename)
        target = f"importerte-dokumenter/{rel}"
        c, miss = await _load_or_missing(
            storage, imp_doc.storage_key, label=f"importert dokument id {imp_doc.id}"
        )
        if c is not None:
            writer.add_bytes(target, c)
        elif miss is not None:
            writer.add_bytes(f"{target}.mangler.txt", miss.encode("utf-8"))
            writer.warnings.append(f"Mangler importert dokument id {imp_doc.id}.")

    logo_arc: str | None = None
    if company.logo_storage_key:
        ext = _EXT_FOR_MIME.get(company.logo_content_type or "", ".jpg")
        logo_bytes, logo_missing = await _load_or_missing(
            storage, company.logo_storage_key, label="selskapslogo"
        )
        if logo_bytes is not None:
            logo_arc = writer.add_bytes(f"selskap/logo{ext}", logo_bytes)
        elif logo_missing is not None:
            writer.warnings.append("Mangler selskapslogo i dokumentlageret.")
    return logo_arc
