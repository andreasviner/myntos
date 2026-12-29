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
import logging
import zipfile
import zlib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any, BinaryIO

from sqlalchemy import CursorResult, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.core.clock import utc_now
from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError, UnsupportedDocumentError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, Attachment, VoucherExplanation
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.lookups import MAX_EXPLANATION
from myntos.domain.ledger.models import Account, AccountType, Company, Journal, Transaction
from myntos.domain.produkter.models import Product
from myntos.saft import archive as export_archive
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import ZERO, clean_orgnr, normalize_vat_code, parse_date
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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _PreparedDoc:
    entry_path: str
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    storage_key: str


def _insert_ignore(db: AsyncSession, model: Any) -> Any:
    """Return a dialect-specific INSERT builder supporting ``on_conflict_do_nothing``."""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        return pg_insert(model)
    return sqlite_insert(model)


async def _delete_orphan_keys(storage: DocumentStorage, keys: list[str]) -> None:
    """Delete uncommitted R2 objects inside ``run_uninterruptible`` (no DB tx open)."""
    if not keys:
        return
    to_delete = list(keys)
    keys.clear()

    async def _run() -> None:
        for obj_key in to_delete:
            try:
                await storage.delete(obj_key)
            except Exception:
                logger.warning(
                    "Could not clean up orphaned storage blob %s", obj_key, exc_info=True
                )

    await run_uninterruptible(_run())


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
            raw_atts = v.get("attachments")
            for att in raw_atts if isinstance(raw_atts, list) else ():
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

        # Step 1a: Short DB snapshot + idempotent DB-only restores (explanations & products).
        # No R2 or ZIP I/O happens while this transaction is open.
        tx_pks_by_doc_id: dict[str, list[int]] = {}
        existing_att_shas: dict[int, set[str]] = {}
        async with sessions() as db:
            company = await db.scalar(
                select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
            )
            if company is None:
                raise InvalidSaftFileError("finner ikke selskapet innlesingen gjelder")
            dump_orgnr = clean_orgnr(manifest.company_orgnr) or ""
            target_orgnr = "" if company.is_private else (clean_orgnr(company.orgnr or "") or "")
            if dump_orgnr != target_orgnr:
                raise InvalidSaftFileError(
                    "regnskapsdumpen tilhører et annet organisasjonsnummer enn dette selskapet"
                )

            tx_rows = list(
                (
                    await db.execute(
                        select(Transaction.id, Transaction.source_document_id)
                        .join(Journal, Journal.id == Transaction.journal_id)
                        .where(
                            Journal.company_id == company_id,
                            Journal.journal_id == IMPORT_JOURNAL_ID,
                            Transaction.posted_at.is_not(None),
                            Transaction.reverses_transaction_pk.is_(None),
                            Transaction.source_document_id.is_not(None),
                        )
                    )
                ).tuples()
            )
            for tx_pk, doc_id_val in tx_rows:
                if doc_id_val:
                    tx_pks_by_doc_id.setdefault(str(doc_id_val), []).append(int(tx_pk))

            if tx_rows:
                for tx_pk, sha in (
                    await db.execute(
                        select(Attachment.transaction_pk, Attachment.sha256)
                        .join(Transaction, Transaction.id == Attachment.transaction_pk)
                        .join(Journal, Journal.id == Transaction.journal_id)
                        .where(
                            Attachment.company_id == company_id,
                            Journal.company_id == company_id,
                            Journal.journal_id == IMPORT_JOURNAL_ID,
                            Transaction.posted_at.is_not(None),
                            Transaction.reverses_transaction_pk.is_(None),
                            Transaction.source_document_id.is_not(None),
                            Attachment.removed_at.is_(None),
                        )
                    )
                ).tuples():
                    existing_att_shas.setdefault(int(tx_pk), set()).add(str(sha))

            # Restore § 5-12 explanations idempotently via ON CONFLICT DO NOTHING
            # (VoucherExplanation has no created_by_user_id column and caps at MAX_EXPLANATION).
            seen_expl_txs: set[int] = set()
            for doc_id, expl_text in expl_map.items():
                for tx_pk in tx_pks_by_doc_id.get(doc_id, []):
                    if tx_pk in seen_expl_txs:
                        continue
                    seen_expl_txs.add(tx_pk)
                    await db.execute(
                        _insert_ignore(db, VoucherExplanation)
                        .values(
                            company_id=company_id,
                            transaction_pk=tx_pk,
                            text=expl_text[:MAX_EXPLANATION],
                        )
                        .on_conflict_do_nothing(index_elements=["transaction_pk"])
                    )

            # Restore products idempotently via ON CONFLICT DO NOTHING.
            # Never silently force an unknown/missing VAT code to 25 % ("3") on a
            # VAT-registered company (Rule 12): default safely to "0" so the user
            # is prompted before charging VAT.
            _max_restore_products = 5_000
            _max_money = Decimal("999999999999.99")
            if isinstance(products_raw, list):
                valid_account_nums = set(
                    await db.scalars(
                        select(Account.account_number).where(
                            Account.company_id == company_id,
                            Account.is_active.is_(True),
                            Account.account_type == AccountType.INNTEKT,
                        )
                    )
                )
                default_sales_acc = (
                    "3000"
                    if "3000" in valid_account_nums
                    else (
                        next(
                            iter(sorted(a for a in valid_account_nums if a.startswith("3"))),
                            next(iter(sorted(valid_account_nums)), "3000"),
                        )
                    )
                )
                seen_pnums: set[str] = set()
                now = utc_now()
                for pr in products_raw[:_max_restore_products]:
                    if not isinstance(pr, dict):
                        continue
                    pnum = str(pr.get("code") or "").strip()[:64]
                    pname = str(pr.get("name") or "").strip()[:255]
                    if not pnum or not pname or pnum in seen_pnums:
                        continue
                    seen_pnums.add(pnum)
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
                        raw_vat = str(pr.get("vat_code") or "").strip()
                        cand_tax = normalize_vat_code(raw_vat)[:16] if raw_vat else ""
                        tax_code = cand_tax if cand_tax in SALES_TAX_OPTIONS_BY_CODE else "0"
                    cand_acc = str(pr.get("sales_account") or "").strip()[:32]
                    sales_acc = cand_acc if cand_acc in valid_account_nums else default_sales_acc
                    insert_res = await db.execute(
                        _insert_ignore(db, Product)
                        .values(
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
                            created_at=now,
                            updated_at=now,
                        )
                        .on_conflict_do_nothing(index_elements=["company_id", "product_number"])
                    )
                    if isinstance(insert_res, CursorResult) and insert_res.rowcount:
                        products_added += 1

            await db.commit()

        # Step 1b: Prepare & upload bilag attachments OUTSIDE any DB transaction,
        # committing Attachment rows in short batches with BaseException orphan cleanup.
        pending_atts: list[tuple[int, bilag_service.PreparedAttachment]] = []
        pending_att_keys: list[str] = []

        async def _flush_pending_attachments() -> None:
            if not pending_atts:
                return
            batch_items = list(pending_atts)
            batch_keys = list(pending_att_keys)
            committed = False
            async with sessions() as db:
                try:
                    for tx_pk, prepared in batch_items:
                        db.add(
                            Attachment(
                                company_id=company_id,
                                transaction_pk=tx_pk,
                                filename=prepared.filename,
                                content_type=prepared.content_type,
                                byte_size=prepared.byte_size,
                                sha256=prepared.sha256,
                                storage_key=prepared.storage_key,
                                uploaded_by_user_id=user_id,
                            )
                        )

                    # Shield commit and clear tracked keys inside the uninterruptible
                    # section before session __aexit__ so cancellation during commit or
                    # teardown can never delete already-committed § 13 R2 blobs.
                    async def _commit_batch() -> None:
                        nonlocal committed
                        await db.commit()
                        committed = True
                        pending_atts.clear()
                        pending_att_keys.clear()

                    await run_uninterruptible(_commit_batch())
                except BaseException:
                    if not committed:
                        pending_atts.clear()
                        pending_att_keys.clear()
                        await bilag_service.cleanup_orphan_blobs(db, storage, batch_keys)
                    raise

        try:
            for doc_id, targets in att_map.items():
                matched_tx_pks = tx_pks_by_doc_id.get(doc_id, [])
                for arc_path, disp_name in targets:
                    if done_work % _BATCH == 0:
                        await _flush_pending_attachments()
                        await progress(done_work, max(total_work, 1))
                    done_work += 1
                    if not matched_tx_pks:
                        continue
                    processed_docs += 1
                    if processed_docs > export_archive.MAX_DOCUMENTS:
                        await _flush_pending_attachments()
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
                        await _flush_pending_attachments()
                        raise InvalidSaftFileError(
                            "eksportfilen pakker ut mer enn 8 GB dokumenter og ble stoppet av "
                            "sikkerhetshensyn"
                        )
                    digest = hashlib.sha256(content).hexdigest()
                    any_attached = False
                    for tx_pk in matched_tx_pks:
                        tx_shas = existing_att_shas.setdefault(tx_pk, set())
                        if digest in tx_shas:
                            already_attached += 1
                            any_attached = True
                            continue
                        try:
                            prepared = await bilag_service.prepare_attachment(
                                storage,
                                content=content,
                                filename=disp_name,
                            )
                        except UnsupportedDocumentError:
                            step1_skipped.append(
                                {
                                    "path": arc_path,
                                    "reason": export_archive.Skip.BROKEN.value,
                                }
                            )
                            failed_step1_paths.add(arc_path)
                            break
                        except DocumentTooLargeError:
                            step1_skipped.append(
                                {
                                    "path": arc_path,
                                    "reason": export_archive.Skip.TOO_LARGE.value,
                                }
                            )
                            failed_step1_paths.add(arc_path)
                            break
                        except StorageError:
                            await _flush_pending_attachments()
                            raise
                        pending_atts.append((tx_pk, prepared))
                        pending_att_keys.append(prepared.storage_key)
                        tx_shas.add(digest)
                        attached_count += 1
                        any_attached = True
                    if any_attached:
                        actually_attached_paths.add(arc_path)
                    del content
            await _flush_pending_attachments()
        except BaseException:
            await _delete_orphan_keys(storage, pending_att_keys)
            pending_atts.clear()
            raise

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

        # Snapshot existing ImportedDocument (path, sha256) in a short read-only session.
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

        pending_docs: list[_PreparedDoc] = []
        pending_doc_keys: list[str] = []

        async def _flush_pending_docs() -> None:
            if not pending_docs:
                return
            batch_items = list(pending_docs)
            batch_keys = list(pending_doc_keys)
            committed = False
            async with sessions() as db:
                try:
                    for item in batch_items:
                        db.add(
                            ImportedDocument(
                                company_id=company_id,
                                import_id=import_pk,
                                software=(software or manifest.source_program_name)[:255],
                                export_name=file_name[:255],
                                path=item.entry_path,
                                filename=item.filename,
                                content_type=item.content_type,
                                byte_size=item.byte_size,
                                sha256=item.sha256,
                                storage_key=item.storage_key,
                                kept_by_user_id=user_id,
                            )
                        )

                    # Shield commit and clear tracked keys before session __aexit__ so
                    # cancellation during commit or teardown never deletes committed blobs.
                    async def _commit_batch() -> None:
                        nonlocal committed
                        await db.commit()
                        committed = True
                        pending_docs.clear()
                        pending_doc_keys.clear()

                    await run_uninterruptible(_commit_batch())
                except BaseException:
                    if not committed:
                        pending_docs.clear()
                        pending_doc_keys.clear()
                        await bilag_service.cleanup_orphan_blobs(db, storage, batch_keys)
                    raise

        try:
            for entry in to_keep:
                if done_work % _BATCH == 0:
                    await _flush_pending_docs()
                    await progress(done_work, max(total_work, 1))
                done_work += 1
                processed_docs += 1
                if processed_docs > export_archive.MAX_DOCUMENTS:
                    await _flush_pending_docs()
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
                    await _flush_pending_docs()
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
                    await _flush_pending_docs()
                    raise
                pending_docs.append(
                    _PreparedDoc(
                        entry_path=entry.path,
                        filename=fname,
                        content_type=ctype,
                        byte_size=len(content),
                        sha256=digest,
                        storage_key=stored_key,
                    )
                )
                pending_doc_keys.append(stored_key)
                there.add((entry.path, digest))
                kept += 1
                del content
            await _flush_pending_docs()
        except BaseException:
            await _delete_orphan_keys(storage, pending_doc_keys)
            pending_docs.clear()
            raise

        await progress(max(total_work, 1), max(total_work, 1))
    finally:
        try:
            if archive is not None:
                await asyncio.to_thread(archive.close)
        finally:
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
