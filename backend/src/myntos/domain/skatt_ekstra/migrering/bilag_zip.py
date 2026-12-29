"""Generic bilag ZIP unpacker, voucher attachment linker, and § 13 document archiver."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import zipfile
import zlib
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, Attachment, sniff_content_type
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.skatt_ekstra._common import (
    PostIoCompanyVerifier,
    has_nul_byte,
    reload_open_company,
)
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.migrering.bilag_matcher import (
    _base_voucher_key,
    _match_vouchers,
    _VoucherMatchResult,
)
from myntos.saft.archive import is_junk_zip_member
from myntos.saft.archive import path_of as zip_path_of
from myntos.saft.formats.common import identify_program
from myntos.saft.models import ImportedDocument
from myntos.saft.reader import document_element as saft_document_element
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

MAX_ZIP_FILES = 500
MAX_ZIP_RAW_ENTRIES = 10_000  # Central-directory cap blocking junk/directory entry floods
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024  # 100 MiB uncompressed safety ceiling

# EHF / Peppol UBL XML root elements archived byte-for-byte in ImportedDocument
# (bokføringsloven § 13 primary electronic documentation). HTML/SVG and DTDs are
# never archived here.
_ARCHIVABLE_XML_ROOTS = frozenset({"Invoice", "CreditNote", "StandardBusinessDocument", "Reminder"})
_IGNORED_XML_ROOTS = frozenset({"html", "svg"})
_XML_CONTENT_TYPE = "application/xml"
_SAFE_XML_ROOT_RE = re.compile(r"[^A-Za-z0-9_.:-]")

# Thresholds for zero-PII anomaly logging at ERROR (reaches /drift/ without
# firing on ordinary valid or partial-year uploads).
_ANOMALY_COLLAPSE_THRESHOLD = 10
_ANOMALY_STRUCTURED_UNPARSED_MIN = 10
_ANOMALY_STRUCTURED_ZERO_MATCH_MIN = 10
_ANOMALY_UNSUPPORTED_XML_MIN = 3


@dataclass(frozen=True)
class BilagZipItemOutcome:
    path: str
    filename: str
    content_type: str | None
    byte_size: int
    # "matched" | "archived_unmatched" | "skipped_duplicate" | "skipped_unsupported" | "error"
    status: str
    message: str
    matched_voucher_id: int | None = None
    matched_voucher_no: str | None = None
    attachment_id: int | None = None
    imported_document_id: int | None = None


@dataclass(frozen=True)
class BilagZipImportResult:
    export_name: str
    dry_run: bool
    total_files: int
    matched_count: int
    archived_unmatched_count: int
    skipped_count: int
    items: tuple[BilagZipItemOutcome, ...]


def _sniff_archivable_xml(content: bytes) -> tuple[str | None, str | None]:
    """Return ``("application/xml", None)`` for EHF/UBL XML, or ``(None, unknown_root)``."""
    element = saft_document_element(io.BytesIO(content))
    if element is None:
        return None, None
    _, local = element
    if local in _ARCHIVABLE_XML_ROOTS:
        return _XML_CONTENT_TYPE, None
    if local.lower() in _IGNORED_XML_ROOTS:
        return None, None
    safe_root = _SAFE_XML_ROOT_RE.sub("", local)[:40]
    return None, safe_root or None


def _safe_software_label(software: str | None) -> str:
    """Zero-PII software label for server logs (never logs arbitrary user text)."""
    if not software or not software.strip():
        return "none"
    prog = identify_program(software=software)
    return prog.slug if prog is not None else "custom"


@dataclass(frozen=True)
class _UnpackedMember:
    """One inspected ZIP member produced off the event loop by :func:`_unpack_bilag_zip`."""

    early_outcome: BilagZipItemOutcome | None = None
    member_path: str = ""
    display_name: str = ""
    content_type: str = ""
    content: bytes = b""
    digest: str = ""
    is_xml_doc: bool = False


@dataclass(frozen=True)
class _UnpackedZipBatch:
    members: tuple[_UnpackedMember, ...]
    processed_files: int
    skipped_count: int
    unrecognized_xml_count: int
    unrecognized_xml_roots: tuple[str, ...]
    extract_error_count: int


def _unpack_bilag_zip(raw_zip: bytes) -> _UnpackedZipBatch:
    """Synchronously decompress, hash, and magic/XML-sniff ZIP members in a worker thread."""
    if not raw_zip:
        raise InvalidMigrationDataError("ZIP-filen er tom")
    if len(raw_zip) > MAX_ZIP_TOTAL_BYTES:
        raise InvalidMigrationDataError("ZIP-filen er for stor (maks 100 MB)")
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw_zip))
    except (zipfile.BadZipFile, zlib.error, OSError, EOFError) as error:
        raise InvalidMigrationDataError("filen er ikke et gyldig ZIP-arkiv") from error

    members: list[_UnpackedMember] = []
    skipped_count = 0
    total_unpacked = 0
    processed_files = 0
    unrecognized_xml_count = 0
    unrecognized_xml_roots: list[str] = []
    extract_error_count = 0

    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_RAW_ENTRIES:
            raise InvalidMigrationDataError(
                f"ZIP-arkivet inneholder for mange filer (maks {MAX_ZIP_RAW_ENTRIES} oppføringer)"
            )
        for info in infos:
            member_path = zip_path_of(info)
            if is_junk_zip_member(info, member_path):
                continue
            processed_files += 1
            if processed_files > MAX_ZIP_FILES:
                skipped_count += 1
                members.append(
                    _UnpackedMember(
                        early_outcome=BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=info.file_size,
                            status="error",
                            message=f"overstiger grensen på {MAX_ZIP_FILES} filer per opplasting",
                        )
                    )
                )
                break
            if info.flag_bits & 0x1:
                skipped_count += 1
                members.append(
                    _UnpackedMember(
                        early_outcome=BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=info.file_size,
                            status="error",
                            message="filen er passordbeskyttet",
                        )
                    )
                )
                continue
            if info.file_size > MAX_ATTACHMENT_BYTES:
                skipped_count += 1
                members.append(
                    _UnpackedMember(
                        early_outcome=BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=info.file_size,
                            status="error",
                            message="filen er større enn 25 MB",
                        )
                    )
                )
                continue

            # Stream-decompress in chunks so a spoofed ZIP header file_size can
            # never exhaust RAM past MAX_ATTACHMENT_BYTES or MAX_ZIP_TOTAL_BYTES,
            # counting every decompressed chunk toward total_unpacked even when a
            # member exceeds 25 MB or fails partway through.
            pieces: list[bytes] = []
            member_bytes = 0
            too_large_member = False
            try:
                with archive.open(info) as stream:
                    while chunk := stream.read(65536):
                        chunk_len = len(chunk)
                        member_bytes += chunk_len
                        total_unpacked += chunk_len
                        if total_unpacked > MAX_ZIP_TOTAL_BYTES:
                            raise InvalidMigrationDataError(
                                "ZIP-arkivet pakker ut mer enn 100 MB og ble stoppet av "
                                "sikkerhetshensyn"
                            )
                        if member_bytes > MAX_ATTACHMENT_BYTES:
                            too_large_member = True
                            break
                        pieces.append(chunk)
            except (
                zipfile.BadZipFile,
                RuntimeError,
                EOFError,
                zlib.error,
                NotImplementedError,
            ) as error:
                skipped_count += 1
                extract_error_count += 1
                members.append(
                    _UnpackedMember(
                        early_outcome=BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=info.file_size,
                            status="error",
                            message=f"kunne ikke pakke ut filen: {error}",
                        )
                    )
                )
                continue

            if too_large_member:
                skipped_count += 1
                members.append(
                    _UnpackedMember(
                        early_outcome=BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=member_bytes,
                            status="error",
                            message="filen er større enn 25 MB",
                        )
                    )
                )
                continue

            content = b"".join(pieces)
            if not content or len(content) > MAX_ATTACHMENT_BYTES:
                skipped_count += 1
                members.append(
                    _UnpackedMember(
                        early_outcome=BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=len(content),
                            status="skipped_unsupported",
                            message="filen er tom eller for stor",
                        )
                    )
                )
                continue

            sniffed = sniff_content_type(content)
            is_xml_doc = False
            if sniffed is None:
                xml_type, unknown_xml_root = _sniff_archivable_xml(content)
                if xml_type is not None:
                    sniffed = xml_type
                    is_xml_doc = True
                else:
                    if unknown_xml_root is not None:
                        unrecognized_xml_count += 1
                        if (
                            unknown_xml_root not in unrecognized_xml_roots
                            and len(unrecognized_xml_roots) < 5
                        ):
                            unrecognized_xml_roots.append(unknown_xml_root)
                    skipped_count += 1
                    members.append(
                        _UnpackedMember(
                            early_outcome=BilagZipItemOutcome(
                                path=member_path,
                                filename=member_path.rsplit("/", 1)[-1],
                                content_type=None,
                                byte_size=len(content),
                                status="skipped_unsupported",
                                message=(
                                    "ikke støttet bilagsformat "
                                    "(bare PDF, bilder og EHF/XML støttes)"
                                ),
                            )
                        )
                    )
                    continue

            display_name = bilag_service.sanitise_filename(member_path, content_type=sniffed)
            digest = hashlib.sha256(content).hexdigest()
            members.append(
                _UnpackedMember(
                    member_path=member_path,
                    display_name=display_name,
                    content_type=sniffed,
                    content=content,
                    digest=digest,
                    is_xml_doc=is_xml_doc,
                )
            )

    return _UnpackedZipBatch(
        members=tuple(members),
        processed_files=processed_files,
        skipped_count=skipped_count,
        unrecognized_xml_count=unrecognized_xml_count,
        unrecognized_xml_roots=tuple(unrecognized_xml_roots),
        extract_error_count=extract_error_count,
    )


async def import_bilag_zip(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    raw_zip: bytes,
    export_name: str = "bilag-eksport.zip",
    software: str | None = None,
    dry_run: bool = False,
    uploaded_by_user_id: int | None = None,
    post_io_verify: PostIoCompanyVerifier | None = None,
) -> BilagZipImportResult:
    """Unpack a generic accounting bilag ZIP, match to posted vouchers, and archive the rest."""
    if has_nul_byte(software):
        raise InvalidMigrationDataError("feltet inneholder ugyldige tegn")
    safe_software = (
        strip_illegal_xml_chars(software).strip()[:255] or None if software is not None else None
    )
    safe_export_name = strip_illegal_xml_chars(export_name).strip()[:255] or "bilag-eksport.zip"
    company_id = company.id
    # Release any idle read transaction before CPU-heavy ZIP decompression (up to 100 MiB).
    await release_db_before_io(db)
    unpacked = await asyncio.to_thread(_unpack_bilag_zip, raw_zip)
    company = await reload_open_company(
        db, company_id=company_id, lock=False, post_io_verify=post_io_verify
    )

    # Load company's posted non-reversal vouchers strictly scoped to company.id.
    import_journal_id = await db.scalar(
        select(Journal.id).where(
            Journal.company_id == company_id, Journal.journal_id == IMPORT_JOURNAL_ID
        )
    )
    vouchers = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
            )
        )
    )
    by_exact_tx_id: dict[str, list[Transaction]] = {}
    by_source_doc: dict[str, list[Transaction]] = {}
    by_year_and_num: dict[tuple[int, int], list[Transaction]] = {}
    by_plain_num: dict[int, list[Transaction]] = {}

    for tx in vouchers:
        tx_key = tx.transaction_id.strip().lower()
        if tx_key:
            by_exact_tx_id.setdefault(tx_key, []).append(tx)
        if tx.source_document_id and tx.source_document_id.strip():
            s_key = tx.source_document_id.strip().lower()
            by_source_doc.setdefault(s_key, []).append(tx)
        base = _base_voucher_key(tx)
        if base is not None:
            yr, num = base
            by_year_and_num.setdefault((yr, num), []).append(tx)
            by_plain_num.setdefault(num, []).append(tx)

    existing_att_hashes: set[tuple[int, str]] = {
        (int(row[0]), str(row[1]))
        for row in (
            await db.execute(
                select(Attachment.transaction_pk, Attachment.sha256).where(
                    Attachment.company_id == company.id,
                    Attachment.removed_at.is_(None),
                )
            )
        ).all()
    }
    existing_imp_hashes: set[tuple[str, str]] = {
        (str(row[0]), str(row[1]))
        for row in (
            await db.execute(
                select(ImportedDocument.path, ImportedDocument.sha256).where(
                    ImportedDocument.company_id == company.id
                )
            )
        ).all()
    }

    # Phase 1: Snapshot DB state and match every member in memory (zero R2 I/O).
    # Planned operations preserve original member ordering in ``items``.
    planned_outcomes: list[BilagZipItemOutcome | None] = []
    matched_uploads: list[tuple[int, _UnpackedMember, list[Transaction], str]] = []
    unmatched_uploads: list[tuple[int, _UnpackedMember]] = []
    matched_count = 0
    archived_unmatched_count = 0
    skipped_count = unpacked.skipped_count
    processed_files = unpacked.processed_files
    voucher_years: set[int] = {tx.financial_year for tx in vouchers}
    structured_existing_year_total = 0
    structured_existing_year_matched = 0
    structured_existing_year_unparsed = 0
    unstructured_voucher_hits: dict[int, int] = {}
    unrecognized_xml_count = unpacked.unrecognized_xml_count
    unrecognized_xml_roots = list(unpacked.unrecognized_xml_roots)
    extract_error_count = unpacked.extract_error_count

    for entry in unpacked.members:
        if entry.early_outcome is not None:
            planned_outcomes.append(entry.early_outcome)
            continue

        member_path = entry.member_path
        display_name = entry.display_name
        sniffed = entry.content_type
        content = entry.content
        digest = entry.digest
        is_xml_doc = entry.is_xml_doc

        if is_xml_doc:
            # EHF/UBL XML documents cannot be stored on bilag_attachment
            # (which accepts PDF and images only); archive them byte-for-byte
            # in the append-only ImportedDocument store for § 13 retention.
            match_result = _VoucherMatchResult(vouchers=[])
        else:
            match_result = _match_vouchers(
                member_path,
                by_exact_tx_id=by_exact_tx_id,
                by_source_doc=by_source_doc,
                by_year_and_num=by_year_and_num,
                by_plain_num=by_plain_num,
                import_journal_id=import_journal_id,
            )
            if (
                match_result.structured_year is not None
                and match_result.structured_year in voucher_years
            ):
                structured_existing_year_total += 1
                if match_result.vouchers:
                    structured_existing_year_matched += 1
                elif not match_result.structured_key_parsed:
                    structured_existing_year_unparsed += 1
        matched_txs = match_result.vouchers

        if matched_txs:
            primary_tx = matched_txs[0]
            if not match_result.structured_key_parsed:
                unstructured_voucher_hits[primary_tx.id] = (
                    unstructured_voucher_hits.get(primary_tx.id, 0) + 1
                )
            pending_txs = [tx for tx in matched_txs if (tx.id, digest) not in existing_att_hashes]
            if not pending_txs:
                skipped_count += 1
                planned_outcomes.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="skipped_duplicate",
                        message=f"allerede vedlagt bilag {primary_tx.transaction_id}",
                        matched_voucher_id=primary_tx.id,
                        matched_voucher_no=primary_tx.transaction_id,
                    )
                )
                continue
            voucher_label = (
                primary_tx.transaction_id
                if len(pending_txs) == 1
                else ", ".join(tx.transaction_id for tx in pending_txs)
            )
            for target_tx in pending_txs:
                existing_att_hashes.add((target_tx.id, digest))
            matched_count += 1
            if dry_run:
                planned_outcomes.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="matched",
                        message=f"matcher bilag {voucher_label} (forhåndsvisning)",
                        matched_voucher_id=primary_tx.id,
                        matched_voucher_no=primary_tx.transaction_id,
                    )
                )
                continue
            slot = len(planned_outcomes)
            planned_outcomes.append(None)
            matched_uploads.append((slot, entry, pending_txs, voucher_label))
        else:
            if (member_path, digest) in existing_imp_hashes:
                skipped_count += 1
                dup_msg = (
                    "allerede lagret i dokumentarkivet (EHF/XML)"
                    if is_xml_doc
                    else "allerede lagret i dokumentarkivet (ingen bilagsmatch)"
                )
                planned_outcomes.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="skipped_duplicate",
                        message=dup_msg,
                    )
                )
                continue
            existing_imp_hashes.add((member_path, digest))
            archived_unmatched_count += 1
            if dry_run:
                preview_msg = (
                    "EHF/XML-dokument; lagres i dokumentarkivet"
                    if is_xml_doc
                    else "ingen bilagsmatch; lagres i uavhengig bilagsarkiv"
                )
                planned_outcomes.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="archived_unmatched",
                        message=preview_msg,
                    )
                )
                continue
            slot = len(planned_outcomes)
            planned_outcomes.append(None)
            unmatched_uploads.append((slot, entry))

    # Phase 2 & 3 (non-dry-run): Release DB connection BEFORE multi-file R2 PUTs,
    # upload every blob outside any DB transaction, then lock Company, re-check
    # live hashes to prevent concurrent duplicate inserts/blobs, and commit. On
    # any error or cancellation before commit, roll back DB and delete every
    # uploaded blob via run_uninterruptible cleanup_orphan_blobs.
    if not dry_run and (matched_uploads or unmatched_uploads):
        released_before_io = await release_db_before_io(db)
        uploaded_keys: list[str] = []
        duplicate_keys: list[str] = []
        committed = False
        failed = False
        prepared_matched: list[
            tuple[
                int,
                _UnpackedMember,
                list[tuple[Transaction, bilag_service.PreparedAttachment]],
                str,
            ]
        ] = []
        uploaded_unmatched: list[tuple[int, _UnpackedMember, str]] = []
        try:
            for slot, entry, pending_txs, voucher_label in matched_uploads:
                prepared_pairs: list[tuple[Transaction, bilag_service.PreparedAttachment]] = []
                for target_tx in pending_txs:
                    prepared = await bilag_service.prepare_attachment(
                        storage,
                        content=entry.content,
                        filename=entry.display_name,
                        content_type=entry.content_type,
                    )
                    uploaded_keys.append(prepared.storage_key)
                    prepared_pairs.append((target_tx, prepared))
                prepared_matched.append((slot, entry, prepared_pairs, voucher_label))

            for slot, entry in unmatched_uploads:
                storage_key = await storage.save(
                    content=entry.content,
                    filename=entry.display_name,
                    content_type=entry.content_type,
                )
                uploaded_keys.append(storage_key)
                uploaded_unmatched.append((slot, entry, storage_key))

            # Phase 3: lock User -> Company FOR NO KEY UPDATE, re-verify live
            # auth & open company status, and re-read live hashes under lock so
            # duplicate uploads never create duplicate rows or leaked R2 blobs.
            company = await reload_open_company(
                db, company_id=company_id, lock=True, post_io_verify=post_io_verify
            )

            live_att_hashes: set[tuple[int, str]] = {
                (int(row[0]), str(row[1]))
                for row in (
                    await db.execute(
                        select(Attachment.transaction_pk, Attachment.sha256).where(
                            Attachment.company_id == company.id,
                            Attachment.removed_at.is_(None),
                        )
                    )
                ).all()
            }
            live_imp_hashes: set[tuple[str, str]] = {
                (str(row[0]), str(row[1]))
                for row in (
                    await db.execute(
                        select(ImportedDocument.path, ImportedDocument.sha256).where(
                            ImportedDocument.company_id == company.id
                        )
                    )
                ).all()
            }

            for slot, entry, prepared_pairs, _voucher_label in prepared_matched:
                primary_tx = prepared_pairs[0][0]
                live_pairs: list[tuple[Transaction, bilag_service.PreparedAttachment]] = []
                for target_tx, prepared in prepared_pairs:
                    if (target_tx.id, entry.digest) in live_att_hashes:
                        duplicate_keys.append(prepared.storage_key)
                    else:
                        live_pairs.append((target_tx, prepared))
                if not live_pairs:
                    matched_count -= 1
                    skipped_count += 1
                    planned_outcomes[slot] = BilagZipItemOutcome(
                        path=entry.member_path,
                        filename=entry.display_name,
                        content_type=entry.content_type,
                        byte_size=len(entry.content),
                        status="skipped_duplicate",
                        message=f"allerede vedlagt bilag {primary_tx.transaction_id}",
                        matched_voucher_id=primary_tx.id,
                        matched_voucher_no=primary_tx.transaction_id,
                    )
                    continue
                first_att_id: int | None = None
                for target_tx, prepared in live_pairs:
                    att = await bilag_service.link_prepared_attachment(
                        db,
                        company=company,
                        transaction=target_tx,
                        prepared=prepared,
                        uploaded_by_user_id=uploaded_by_user_id,
                    )
                    live_att_hashes.add((target_tx.id, entry.digest))
                    if first_att_id is None:
                        first_att_id = att.id
                live_primary = live_pairs[0][0]
                live_label = (
                    live_primary.transaction_id
                    if len(live_pairs) == 1
                    else ", ".join(tx.transaction_id for tx, _ in live_pairs)
                )
                planned_outcomes[slot] = BilagZipItemOutcome(
                    path=entry.member_path,
                    filename=entry.display_name,
                    content_type=entry.content_type,
                    byte_size=len(entry.content),
                    status="matched",
                    message=f"vedlagt bilag {live_label}",
                    matched_voucher_id=live_primary.id,
                    matched_voucher_no=live_primary.transaction_id,
                    attachment_id=first_att_id,
                )

            now = utc_now()
            created_docs: list[tuple[int, _UnpackedMember, ImportedDocument]] = []
            for slot, entry, storage_key in uploaded_unmatched:
                if (entry.member_path, entry.digest) in live_imp_hashes:
                    duplicate_keys.append(storage_key)
                    archived_unmatched_count -= 1
                    skipped_count += 1
                    dup_msg = (
                        "allerede lagret i dokumentarkivet (EHF/XML)"
                        if entry.is_xml_doc
                        else "allerede lagret i dokumentarkivet (ingen bilagsmatch)"
                    )
                    planned_outcomes[slot] = BilagZipItemOutcome(
                        path=entry.member_path,
                        filename=entry.display_name,
                        content_type=entry.content_type,
                        byte_size=len(entry.content),
                        status="skipped_duplicate",
                        message=dup_msg,
                    )
                    continue
                live_imp_hashes.add((entry.member_path, entry.digest))
                doc = ImportedDocument(
                    company_id=company.id,
                    import_id=None,
                    software=safe_software,
                    export_name=safe_export_name,
                    path=entry.member_path[:1024],
                    filename=entry.display_name[:255],
                    content_type=entry.content_type[:127],
                    byte_size=len(entry.content),
                    sha256=entry.digest,
                    storage_key=storage_key,
                    kept_at=now,
                    kept_by_user_id=uploaded_by_user_id,
                )
                db.add(doc)
                created_docs.append((slot, entry, doc))
            if created_docs:
                await db.flush()
                for slot, entry, doc in created_docs:
                    archived_msg = (
                        "EHF/XML-dokument lagret i dokumentarkivet"
                        if entry.is_xml_doc
                        else "lagret i uavhengig bilagsarkiv (ingen direkte bilagsmatch)"
                    )
                    planned_outcomes[slot] = BilagZipItemOutcome(
                        path=entry.member_path,
                        filename=entry.display_name,
                        content_type=entry.content_type,
                        byte_size=len(entry.content),
                        status="archived_unmatched",
                        message=archived_msg,
                        imported_document_id=doc.id,
                    )
            if released_before_io:

                async def _commit_phase3() -> None:
                    nonlocal committed
                    await db.commit()
                    committed = True

                await run_uninterruptible(_commit_phase3())
        except BaseException:
            failed = True
            if not committed:
                await bilag_service.cleanup_orphan_blobs(db, storage, uploaded_keys)
            raise
        finally:
            if duplicate_keys and (committed or (not failed and not released_before_io)):

                async def _delete_dup_blobs() -> None:
                    for key in duplicate_keys:
                        try:
                            await storage.delete(key)
                        except Exception:
                            logger.warning(
                                "Could not delete concurrent duplicate bilag ZIP blob %s",
                                key,
                                exc_info=True,
                            )

                await run_uninterruptible(_delete_dup_blobs())

    items: list[BilagZipItemOutcome] = [o for o in planned_outcomes if o is not None]

    software_label = _safe_software_label(software)
    max_unstructured_hits = max(unstructured_voucher_hits.values(), default=0)
    if max_unstructured_hits >= _ANOMALY_COLLAPSE_THRESHOLD:
        logger.error(
            "Bilag ZIP matcher collapsed %d unstructured files onto a single voucher "
            "(software=%s, dry_run=%s)",
            max_unstructured_hits,
            software_label,
            dry_run,
        )
    if (
        structured_existing_year_unparsed >= _ANOMALY_STRUCTURED_UNPARSED_MIN
        and structured_existing_year_matched == 0
    ):
        logger.error(
            "Bilag ZIP matcher could not parse %d structured bilag/<year> files for "
            "existing voucher years (software=%s, dry_run=%s)",
            structured_existing_year_unparsed,
            software_label,
            dry_run,
        )
    elif (
        structured_existing_year_total >= _ANOMALY_STRUCTURED_ZERO_MATCH_MIN
        and structured_existing_year_matched == 0
    ):
        logger.error(
            "Bilag ZIP matcher matched 0 of %d structured bilag/<year> files for "
            "existing voucher years (software=%s, dry_run=%s)",
            structured_existing_year_total,
            software_label,
            dry_run,
        )
    if unrecognized_xml_count >= _ANOMALY_UNSUPPORTED_XML_MIN:
        logger.error(
            "Bilag ZIP import skipped %d unrecognized XML document(s) "
            "(roots=%s, software=%s, dry_run=%s)",
            unrecognized_xml_count,
            ",".join(unrecognized_xml_roots),
            software_label,
            dry_run,
        )
    if extract_error_count > 0:
        logger.error(
            "Bilag ZIP import failed to extract %d archive member(s) (software=%s, dry_run=%s)",
            extract_error_count,
            software_label,
            dry_run,
        )

    logger.info(
        "Bilag ZIP import (software=%s, dry_run=%s) processed %d files for company %d: "
        "%d matched, %d archived",
        software_label,
        dry_run,
        processed_files,
        company.id,
        matched_count,
        archived_unmatched_count,
    )
    return BilagZipImportResult(
        export_name=safe_export_name,
        dry_run=dry_run,
        total_files=processed_files,
        matched_count=matched_count,
        archived_unmatched_count=archived_unmatched_count,
        skipped_count=skipped_count,
        items=tuple(items),
    )
