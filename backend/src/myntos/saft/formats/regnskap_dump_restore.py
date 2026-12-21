"""Archive review and post-commit artifact restoration for ``regnskap-dump`` ZIPs.

Runs once vouchers parsed by :mod:`myntos.saft.formats.regnskap_dump` are
committed: attaches every original bilag PDF and image directly onto its
imported voucher in :class:`~myntos.domain.bilag.models.Attachment`, restores
§ 5-12 explanations and products idempotently, and archives the remaining
files (invoice PDFs, reports, bank files, payslips, filings) into
:class:`~myntos.saft.models.ImportedDocument`.
"""

from __future__ import annotations

import asyncio
import hashlib
import zipfile
import zlib
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError, UnsupportedDocumentError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, Attachment, VoucherExplanation
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.models import Account, Company, Journal, Transaction
from myntos.domain.produkter.models import Product
from myntos.saft import archive as export_archive
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import ZERO, clean_orgnr, parse_date
from myntos.saft.formats.regnskap_dump import (
    _BATCH,
    DumpManifest,
    Progress,
    _expected_source_document_id,
    _index_members,
    _norm_member,
    _parse_dec,
    _parse_opt_dec,
    _read_json_member,
    _safe_int,
    _short_tx_id,
    _sorted_vouchers,
    inspect_regnskap_dump_zip,
)
from myntos.saft.models import ImportedDocument
from myntos.storage.base import DocumentStorage, StorageError
from myntos.storage.working import WorkingStore


def _collect_voucher_attachment_targets(
    archive: zipfile.ZipFile,
    members: dict[str, zipfile.ZipInfo],
    manifest: DumpManifest,
) -> tuple[dict[str, list[tuple[str, str]]], dict[str, str], set[str]]:
    """Map ``source_document_id`` -> ``[(arc_path, display_name)]`` and explanations."""
    vouchers_raw = _read_json_member(archive, members, "data/bilag.json")
    invoices_raw = _read_json_member(archive, members, "data/fakturaer.json") or []
    if not isinstance(vouchers_raw, list):
        return {}, {}, set()

    invoice_pdf_by_vkey: dict[str, str] = {}
    if isinstance(invoices_raw, list):
        for inv in invoices_raw:
            if not isinstance(inv, dict):
                continue
            vk = str(inv.get("voucher_key") or "").strip()
            pdf_p = _norm_member(str(inv.get("pdf_path") or ""))
            if vk and pdf_p and pdf_p in members and vk not in invoice_pdf_by_vkey:
                invoice_pdf_by_vkey[vk] = pdf_p

    sorted_v = _sorted_vouchers(vouchers_raw)
    by_year: dict[int, list[dict[str, Any]]] = {}
    for v in sorted_v:
        v_date = parse_date(str(v.get("posting_date") or v.get("voucher_date") or ""))
        if v_date is None:
            continue
        j_code = str(v.get("journal_code") or "DIV").strip().upper()
        if j_code == "IB":
            continue
        raw_fy = _safe_int(v.get("fiscal_year"), 0)
        fy = raw_fy if 1900 <= raw_fy <= 2100 else v_date.year
        by_year.setdefault(fy, []).append(v)

    attachments_by_doc_id: dict[str, list[tuple[str, str]]] = {}
    explanations_by_doc_id: dict[str, str] = {}
    attached_arc_paths: set[str] = set()

    for fy, year_vouchers in sorted(by_year.items()):
        used_tx_ids: set[str] = set()
        for seq, v in enumerate(year_vouchers, start=1):
            vkey = str(v.get("voucher_key") or f"{fy}-{seq}")
            tx_id = _short_tx_id(vkey, fy, seq, used_tx_ids)
            doc_id = _expected_source_document_id(manifest.source_program_name, tx_id, fy)

            expl = str(v.get("explanation") or "").strip()
            if expl:
                explanations_by_doc_id[doc_id] = expl

            targets: list[tuple[str, str]] = []
            for att in v.get("attachments") or []:
                if not isinstance(att, dict):
                    continue
                arc = _norm_member(str(att.get("archive_path") or ""))
                if arc and arc in members:
                    fname = str(att.get("filename") or PurePosixPath(arc).name)
                    targets.append((arc, fname))
                    attached_arc_paths.add(arc)

            if not targets and vkey in invoice_pdf_by_vkey:
                inv_pdf = invoice_pdf_by_vkey[vkey]
                targets.append((inv_pdf, PurePosixPath(inv_pdf).name))

            if targets:
                attachments_by_doc_id[doc_id] = targets

    return attachments_by_doc_id, explanations_by_doc_id, attached_arc_paths


def _should_skip_archive_member(path: str, attached_bilag_paths: set[str]) -> bool:
    if path == "manifest.json" or path.startswith("data/"):
        return True
    return path in attached_bilag_paths


def review_dump_archive(working: WorkingStore, key: str, file_name: str) -> dict[str, Any] | None:
    """Build the archive review dict if ``key`` is a ``regnskap-dump`` ZIP, else return None."""
    with working.open_seekable(key) as raw:
        try:
            with zipfile.ZipFile(raw) as archive:
                manifest = inspect_regnskap_dump_zip(archive)
                if manifest is None:
                    return None
                members = _index_members(archive)
                att_map, _, attached_paths = _collect_voucher_attachment_targets(
                    archive, members, manifest
                )
                voucher_att_count = sum(len(items) for items in att_map.values())
                all_entries = export_archive.entries(archive)
                remaining = [
                    entry
                    for entry in all_entries
                    if not _should_skip_archive_member(entry.path, attached_paths)
                ]
                base = export_archive.review(file_name, remaining)
                base["dump_source"] = manifest.source_program
                base["voucher_attachments"] = voucher_att_count
                base["attached"] = None
                base["already_attached"] = None
                base["products_count"] = manifest.product_count
                base["products_added"] = None
                return base
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(
                f"kopien av «{file_name}» hos Myntos kan ikke leses. Last den opp på nytt"
            ) from error


def _read_bounded_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    """Open and read one ZIP member off the event loop, enforcing a byte cap."""
    with archive.open(info) as member:
        return member.read(max_bytes + 1)


async def restore_dump_artifacts(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage,
    working: WorkingStore,
    *,
    key: str,
    file_name: str,
    company_id: int,
    import_pk: int,
    software: str | None,
    user_id: int | None,
    progress: Progress,
) -> dict[str, Any] | None:
    """Restore bilag attachments onto posted vouchers, products, and remaining documents.

    Returns ``None`` if ``key`` is not a ``regnskap-dump`` archive so the caller
    falls back to standard :func:`myntos.saft.archive.keep`.
    """
    source: BinaryIO = await asyncio.to_thread(working.open_seekable, key)
    archive: zipfile.ZipFile | None = None
    try:
        try:
            archive = await asyncio.to_thread(zipfile.ZipFile, source)
        except zipfile.BadZipFile as error:
            raise InvalidSaftFileError(
                f"kopien av «{file_name}» hos Myntos kan ikke leses. Last den opp på nytt"
            ) from error

        manifest = await asyncio.to_thread(inspect_regnskap_dump_zip, archive)
        if manifest is None:
            return None

        members = await asyncio.to_thread(_index_members, archive)
        att_map, expl_map, attached_paths = await asyncio.to_thread(
            _collect_voucher_attachment_targets, archive, members, manifest
        )
        products_raw = await asyncio.to_thread(
            _read_json_member, archive, members, "data/produkter.json"
        )
        all_entries = await asyncio.to_thread(export_archive.entries, archive)
        remaining_entries = [
            entry
            for entry in all_entries
            if not _should_skip_archive_member(entry.path, attached_paths)
        ]

        result = export_archive.review(file_name, remaining_entries)
        result["dump_source"] = manifest.source_program
        total_voucher_atts = sum(len(v) for v in att_map.values())
        result["voucher_attachments"] = total_voucher_atts
        result["products_count"] = manifest.product_count

        to_keep = [entry for entry in remaining_entries if entry.skip is None]
        total_work = total_voucher_atts + len(to_keep)
        done_work = 0
        attached_count = 0
        already_attached = 0
        products_added = 0
        processed_docs = 0
        decompressed_bytes = 0
        step1_skipped: list[dict[str, str]] = []
        actually_attached_paths: set[str] = set()
        failed_step1_paths: set[str] = set()

        # Step 1: Attach bilag PDFs/images directly to imported vouchers + explanations + products
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == company_id))
            if company is None:
                raise InvalidSaftFileError("finner ikke selskapet innlesingen gjelder")
            if not company.is_private and manifest.company_orgnr:
                dump_orgnr = clean_orgnr(manifest.company_orgnr)
                target_orgnr = clean_orgnr(company.orgnr or "")
                if dump_orgnr and target_orgnr and dump_orgnr != target_orgnr:
                    raise InvalidSaftFileError(
                        "regnskapsdumpen tilhører et annet organisasjonsnummer enn dette selskapet"
                    )

            tx_rows = list(
                await db.scalars(
                    select(Transaction)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Journal.company_id == company_id,
                        Journal.journal_id == IMPORT_JOURNAL_ID,
                        Transaction.source_document_id.is_not(None),
                    )
                )
            )
            txs_by_doc_id: dict[str, list[Transaction]] = {}
            for tx in tx_rows:
                if tx.source_document_id:
                    txs_by_doc_id.setdefault(tx.source_document_id, []).append(tx)

            existing_att_shas: dict[int, set[str]] = {}
            if tx_rows:
                tx_pks = [tx.id for tx in tx_rows]
                for tx_pk, sha in (
                    await db.execute(
                        select(Attachment.transaction_pk, Attachment.sha256).where(
                            Attachment.company_id == company_id,
                            Attachment.transaction_pk.in_(tx_pks),
                            Attachment.removed_at.is_(None),
                        )
                    )
                ).tuples():
                    existing_att_shas.setdefault(tx_pk, set()).add(sha)

                existing_expl_pks = set(
                    await db.scalars(
                        select(VoucherExplanation.transaction_pk).where(
                            VoucherExplanation.company_id == company_id,
                            VoucherExplanation.transaction_pk.in_(tx_pks),
                        )
                    )
                )
            else:
                existing_expl_pks = set()

            # Restore § 5-12 explanations
            for doc_id, expl_text in expl_map.items():
                for tx in txs_by_doc_id.get(doc_id, []):
                    if tx.id not in existing_expl_pks:
                        db.add(
                            VoucherExplanation(
                                company_id=company_id,
                                transaction_pk=tx.id,
                                text=expl_text[:2000],
                                created_by_user_id=user_id,
                            )
                        )
                        existing_expl_pks.add(tx.id)

            # Attach every PDF/image directly onto its matching imported voucher(s)
            for doc_id, targets in att_map.items():
                matched_txs = txs_by_doc_id.get(doc_id, [])
                for arc_path, disp_name in targets:
                    if done_work % _BATCH == 0:
                        await db.commit()
                        await progress(done_work, max(total_work, 1))
                    done_work += 1
                    if not matched_txs:
                        continue
                    processed_docs += 1
                    if processed_docs > export_archive.MAX_DOCUMENTS:
                        await db.commit()
                        raise InvalidSaftFileError(
                            "eksportfilen inneholder for mange bilagsvedlegg og ble stoppet av "
                            "sikkerhetshensyn"
                        )
                    info = members.get(arc_path)
                    if info is None:
                        continue
                    if info.flag_bits & 0x1:
                        step1_skipped.append(
                            {"path": arc_path, "reason": export_archive.Skip.ENCRYPTED.value}
                        )
                        failed_step1_paths.add(arc_path)
                        continue
                    if info.file_size > MAX_ATTACHMENT_BYTES:
                        step1_skipped.append(
                            {"path": arc_path, "reason": export_archive.Skip.TOO_LARGE.value}
                        )
                        failed_step1_paths.add(arc_path)
                        continue
                    try:
                        content = await asyncio.to_thread(
                            _read_bounded_member, archive, info, MAX_ATTACHMENT_BYTES
                        )
                    except (
                        zipfile.BadZipFile,
                        EOFError,
                        zlib.error,
                        RuntimeError,
                        NotImplementedError,
                    ):
                        step1_skipped.append(
                            {"path": arc_path, "reason": export_archive.Skip.BROKEN.value}
                        )
                        failed_step1_paths.add(arc_path)
                        continue
                    if not content:
                        step1_skipped.append(
                            {"path": arc_path, "reason": export_archive.Skip.BROKEN.value}
                        )
                        failed_step1_paths.add(arc_path)
                        continue
                    if len(content) > MAX_ATTACHMENT_BYTES:
                        step1_skipped.append(
                            {"path": arc_path, "reason": export_archive.Skip.TOO_LARGE.value}
                        )
                        failed_step1_paths.add(arc_path)
                        continue
                    decompressed_bytes += len(content)
                    if decompressed_bytes > export_archive.MAX_EXPORT_BYTES:
                        await db.commit()
                        raise InvalidSaftFileError(
                            "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av "
                            "sikkerhetshensyn"
                        )
                    digest = hashlib.sha256(content).hexdigest()
                    any_attached = False
                    for tx in matched_txs:
                        tx_shas = existing_att_shas.setdefault(tx.id, set())
                        if digest in tx_shas:
                            already_attached += 1
                            any_attached = True
                            continue
                        try:
                            await bilag_service.attach_document(
                                db,
                                storage,
                                company=company,
                                transaction=tx,
                                content=content,
                                filename=disp_name,
                                uploaded_by_user_id=user_id,
                            )
                        except UnsupportedDocumentError:
                            step1_skipped.append(
                                {
                                    "path": arc_path,
                                    "reason": export_archive.Skip.BROKEN.value,
                                }
                            )
                            failed_step1_paths.add(arc_path)
                            continue
                        except DocumentTooLargeError:
                            step1_skipped.append(
                                {
                                    "path": arc_path,
                                    "reason": export_archive.Skip.TOO_LARGE.value,
                                }
                            )
                            failed_step1_paths.add(arc_path)
                            continue
                        except StorageError:
                            await db.commit()
                            raise
                        tx_shas.add(digest)
                        attached_count += 1
                        any_attached = True
                    if any_attached:
                        actually_attached_paths.add(arc_path)
                    del content

            # Restore products idempotently (bounded & validated against chart/VAT rules)
            _max_restore_products = 5_000
            _max_money = Decimal("999999999999.99")
            if isinstance(products_raw, list):
                existing_pnums = set(
                    await db.scalars(
                        select(Product.product_number).where(Product.company_id == company_id)
                    )
                )
                valid_account_nums = set(
                    await db.scalars(
                        select(Account.account_number).where(
                            Account.company_id == company_id,
                            Account.is_active.is_(True),
                        )
                    )
                )
                default_sales_acc = (
                    "3000"
                    if "3000" in valid_account_nums
                    else (
                        next(
                            iter(sorted(a for a in valid_account_nums if a.startswith("3"))), "3000"
                        )
                    )
                )
                for pr in products_raw[:_max_restore_products]:
                    if not isinstance(pr, dict):
                        continue
                    pnum = str(pr.get("code") or "").strip()[:64]
                    pname = str(pr.get("name") or "").strip()[:255]
                    if not pnum or not pname or pnum in existing_pnums:
                        continue
                    unit_price = min(
                        _max_money,
                        max(ZERO, _parse_dec(pr.get("unit_price")).quantize(Decimal("0.01"))),
                    )
                    cost_raw = _parse_opt_dec(pr.get("cost_price"))
                    cost_price = (
                        min(_max_money, max(ZERO, cost_raw.quantize(Decimal("0.01"))))
                        if cost_raw is not None
                        else None
                    )
                    if company.is_private or not company.vat_registered:
                        tax_code = "0"
                    else:
                        cand_tax = str(pr.get("vat_code") or "3").strip()[:16] or "3"
                        tax_code = cand_tax if cand_tax in SALES_TAX_OPTIONS_BY_CODE else "3"
                    cand_acc = str(pr.get("sales_account") or "").strip()[:32]
                    sales_acc = cand_acc if cand_acc in valid_account_nums else default_sales_acc
                    db.add(
                        Product(
                            company_id=company_id,
                            product_number=pnum,
                            name=pname,
                            description=str(pr.get("description") or "").strip() or None,
                            unit=str(pr.get("unit") or "stk").strip()[:16] or "stk",
                            unit_price=unit_price,
                            cost_price=cost_price,
                            tax_code=tax_code,
                            sales_account_number=sales_acc,
                            active=bool(pr.get("is_active", True)),
                        )
                    )
                    existing_pnums.add(pnum)
                    products_added += 1

            await db.commit()

        # Step 2: Archive remaining documents (invoices, reports, bank, payslips, filings,
        # plus any bilag files whose voucher fell outside a partial fra_aar/til import).
        unmatched_bilag_entries = [
            entry
            for entry in all_entries
            if entry.path in attached_paths
            and entry.path not in actually_attached_paths
            and entry.path not in failed_step1_paths
            and entry.skip is None
        ]
        if unmatched_bilag_entries:
            to_keep = [*to_keep, *unmatched_bilag_entries]
            result["documents"] += len(unmatched_bilag_entries)
            result["bytes"] += sum(entry.info.file_size for entry in unmatched_bilag_entries)
        kept = 0
        already = 0
        kept_bytes = decompressed_bytes
        broken: list[export_archive.Entry] = []
        async with sessions() as db:
            there = {
                (path, digest)
                for path, digest in (
                    await db.execute(
                        select(ImportedDocument.path, ImportedDocument.sha256).where(
                            ImportedDocument.company_id == company_id
                        )
                    )
                ).tuples()
            }
            for entry in to_keep:
                if done_work % _BATCH == 0:
                    await db.commit()
                    await progress(done_work, max(total_work, 1))
                done_work += 1
                processed_docs += 1
                if processed_docs > export_archive.MAX_DOCUMENTS:
                    await db.commit()
                    raise InvalidSaftFileError(
                        "eksportfilen inneholder for mange dokumenter og ble stoppet av "
                        "sikkerhetshensyn"
                    )
                try:
                    content = await asyncio.to_thread(
                        export_archive._read_member, archive, entry.info
                    )
                except export_archive._BrokenMemberError:
                    broken.append(
                        export_archive.Entry(
                            info=entry.info, path=entry.path, skip=export_archive.Skip.BROKEN
                        )
                    )
                    continue
                kept_bytes += len(content)
                if kept_bytes > export_archive.MAX_EXPORT_BYTES:
                    await db.commit()
                    raise InvalidSaftFileError(
                        "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av "
                        "sikkerhetshensyn"
                    )
                digest = hashlib.sha256(content).hexdigest()
                if (entry.path, digest) in there:
                    already += 1
                    continue
                ctype = export_archive.content_type_of(content)
                fname = bilag_service.sanitise_filename(entry.path, content_type=ctype)
                try:
                    stored_key = await storage.save(
                        content=content, filename=fname, content_type=ctype
                    )
                except StorageError:
                    await db.commit()
                    raise
                db.add(
                    ImportedDocument(
                        company_id=company_id,
                        import_id=import_pk,
                        software=software or manifest.source_program_name,
                        export_name=file_name[:255],
                        path=entry.path,
                        filename=fname,
                        content_type=ctype,
                        byte_size=len(content),
                        sha256=digest,
                        storage_key=stored_key,
                        kept_by_user_id=user_id,
                    )
                )
                there.add((entry.path, digest))
                kept += 1
                del content
            await db.commit()

        await progress(max(total_work, 1), max(total_work, 1))
    finally:
        if archive is not None:
            await asyncio.to_thread(archive.close)
        await asyncio.to_thread(source.close)

    if step1_skipped:
        listed = result["skipped"]
        room = max(0, export_archive._LISTED - len(listed))
        listed.extend(step1_skipped[:room])
        result["skipped_count"] += len(step1_skipped)
    if broken:
        listed = result["skipped"]
        room = max(0, export_archive._LISTED - len(listed))
        listed.extend(
            {"path": entry.path, "reason": export_archive.Skip.BROKEN.value}
            for entry in broken[:room]
        )
        result["skipped_count"] += len(broken)
        result["documents"] -= len(broken)
        result["bytes"] -= sum(entry.info.file_size for entry in broken)
    result["kept"] = kept
    result["already_kept"] = already
    result["attached"] = attached_count
    result["already_attached"] = already_attached
    result["products_added"] = products_added
    return result
