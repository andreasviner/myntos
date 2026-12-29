"""Filing, finding and removing documents in a company's document archive.

Every function takes the company and filters on it (docs/company-isolation.md),
and so does every customer, loan and contract a document is filed under: an id
from another company's books is the same not-found as an id that never existed.

The format is decided from the bytes, as for a bilag. A ``Content-Type`` and a
file extension are both the uploader's choice and neither is evidence.
"""

from __future__ import annotations

import enum
import hashlib
import io
import logging
import re
import zipfile
import zlib
from dataclasses import dataclass
from typing import Final

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.avtaler.errors import ContractNotFoundError
from myntos.domain.avtaler.models import CompanyContract
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError, UnsupportedDocumentError
from myntos.domain.bilag.models import sniff_content_type
from myntos.domain.dokumentarkiv.errors import (
    ArchiveDocumentNotFoundError,
    InvalidArchiveDocumentError,
)
from myntos.domain.dokumentarkiv.models import (
    MAX_DOCUMENT_BYTES,
    TITLE_MAX_LENGTH,
    CompanyDocument,
)
from myntos.domain.identity.models import User
from myntos.domain.laan import service as laan_service
from myntos.domain.laan.errors import LoanNotFoundError
from myntos.domain.laan.models import CompanyLoan
from myntos.domain.ledger import parties
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, Party
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

# --- What may be filed --------------------------------------------------------
#
# Everything a bilag may be (PDF and the photograph formats), plus the office
# formats an agreement is written in: a loan agreement drafted in Word and never
# printed is still the agreement. Each office format is recognised by the members
# its ZIP container must hold, read from the central directory without inflating
# anything, the way an EHF attachment is (myntos.domain.faktura.ehf). A ZIP that
# is none of them is refused rather than stored as "some archive".

DOCX_CONTENT_TYPE: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_CONTENT_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_CONTENT_TYPE: Final = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
)
ODT_CONTENT_TYPE: Final = "application/vnd.oasis.opendocument.text"
ODS_CONTENT_TYPE: Final = "application/vnd.oasis.opendocument.spreadsheet"

_ZIP_MAGIC: Final = b"PK\x03\x04"
# An OpenDocument file names its own type in a stored member called "mimetype".
# Read no more than this: the central directory's size field is the uploader's,
# and a bounded read keeps a forged one from inflating anything.
_MIMETYPE_MAX_BYTES: Final = 128
_OOXML_MAIN_PART: Final = {
    "word/document.xml": DOCX_CONTENT_TYPE,
    "xl/workbook.xml": XLSX_CONTENT_TYPE,
    "ppt/presentation.xml": PPTX_CONTENT_TYPE,
}
_OPENDOCUMENT_TYPES: Final = frozenset({ODT_CONTENT_TYPE, ODS_CONTENT_TYPE})
# Macro-enabled Office containers (.docm/.xlsm/.pptm, Excel 4.0 XLM macro
# sheets, ActiveX controls, and OpenDocument StarBasic/Scripts macros) share
# the same ZIP markers as clean documents; refuse them explicitly so an
# uploaded macro file cannot slip through as a plain document.
_OOXML_MACRO_SUFFIXES: Final = (
    "/vbaproject.bin",
    "/vbadata.xml",
    "/vbasignature.bin",
)
_OOXML_MACRO_PREFIXES: Final = (
    "xl/macrosheets/",
    "xl/dialogsheets/",
    "word/activex/",
    "xl/activex/",
    "ppt/activex/",
)
_ODF_MACRO_PREFIXES: Final = (
    "basic/",
    "scripts/",
)

#: What the file dialog should offer and what a refusal names. Kept beside the
#: sniffer so the two cannot drift apart.
ACCEPTED_EXTENSIONS: Final = (
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".heic",
    ".docx",
    ".xlsx",
    ".pptx",
    ".odt",
    ".ods",
)

#: The extension a nameless upload is given, so a download is still openable.
_EXTENSION_FOR: Final = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    DOCX_CONTENT_TYPE: ".docx",
    XLSX_CONTENT_TYPE: ".xlsx",
    PPTX_CONTENT_TYPE: ".pptx",
    ODT_CONTENT_TYPE: ".odt",
    ODS_CONTENT_TYPE: ".ods",
}

# The bilag archive's rule for a display name (myntos.domain.bilag.service):
# Norwegian letters stay; quotes, slashes, newlines and control characters go,
# because those are what would let a name escape into a path or a header.
_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9æøåÆØÅ._ -]+")
_FILENAME_MAX_LENGTH = 200
_MAX_PG_INT32 = 2_147_483_647


def _has_macro_member(names: set[str], *, odf: bool) -> bool:
    for raw in names:
        normalised = raw.replace("\\", "/").lstrip("/").lower()
        if odf:
            if normalised.startswith(_ODF_MACRO_PREFIXES):
                return True
        elif (
            normalised == "vbaproject.bin"
            or normalised.endswith(_OOXML_MACRO_SUFFIXES)
            or normalised.startswith(_OOXML_MACRO_PREFIXES)
            or "/activex/" in normalised
        ):
            return True
    return False


def _sniff_zip(content: bytes) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
            if "[Content_Types].xml" in names:
                for part, content_type in _OOXML_MAIN_PART.items():
                    if part in names:
                        return None if _has_macro_member(names, odf=False) else content_type
            if "mimetype" in names:
                info = archive.getinfo("mimetype")
                if info.flag_bits & 0x1 or info.file_size > _MIMETYPE_MAX_BYTES:
                    return None
                with archive.open(info) as member:
                    declared = member.read(_MIMETYPE_MAX_BYTES + 1)
                if len(declared) > _MIMETYPE_MAX_BYTES:
                    return None
                mime = declared.strip().decode("ascii", errors="replace")
                if mime in _OPENDOCUMENT_TYPES:
                    return None if _has_macro_member(names, odf=True) else mime
                return None
    except (
        zipfile.BadZipFile,
        EOFError,
        OSError,
        ValueError,
        zlib.error,
        RuntimeError,
        NotImplementedError,
    ):
        return None
    return None


def sniff_archive_content_type(content: bytes) -> str | None:
    """The format these bytes are, or ``None`` if the archive does not take it."""
    detected = sniff_content_type(content)
    if detected is not None:
        return detected
    if content.startswith(_ZIP_MAGIC):
        return _sniff_zip(content)
    return None


def validate_upload(content: bytes) -> str:
    """Check one upload and return the content type its bytes say it is."""
    if not content:
        raise UnsupportedDocumentError("filen er tom")
    if len(content) > MAX_DOCUMENT_BYTES:
        megabytes = MAX_DOCUMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")
    content_type = sniff_archive_content_type(content)
    if content_type is None:
        raise UnsupportedDocumentError("vi tar imot " + ", ".join(ACCEPTED_EXTENSIONS))
    return content_type


def display_filename(filename: str, *, content_type: str) -> str:
    """A name that is safe to store and to echo back in a download header."""
    stem = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    cleaned = _UNSAFE_FILENAME.sub("_", stem).strip(" .")[:_FILENAME_MAX_LENGTH]
    return cleaned or f"dokument{_EXTENSION_FOR.get(content_type, '')}"


def _title_from(filename: str) -> str:
    """The title a document gets when nobody typed one: its name without the extension."""
    stem, dot, _extension = filename.rpartition(".")
    return (stem if dot and stem else filename)[:TITLE_MAX_LENGTH]


def _clean_title(title: str) -> str:
    cleaned = " ".join(title.replace("\x00", "").split())
    if not cleaned:
        raise InvalidArchiveDocumentError("tittelen kan ikke være tom")
    if len(cleaned) > TITLE_MAX_LENGTH:
        raise InvalidArchiveDocumentError(f"tittelen kan være maks {TITLE_MAX_LENGTH} tegn")
    return cleaned


# --- Reading ------------------------------------------------------------------


@dataclass(frozen=True)
class DocumentView:
    """A document with the names of what it is filed under, for one answer."""

    document: CompanyDocument
    party_name: str | None
    loan_name: str | None
    contract_title: str | None
    uploaded_by_name: str | None


# What SQLAlchemy infers for the query below. The four names come through outer
# joins and are None when nothing is joined, which DocumentView says.
_ViewRow = tuple[CompanyDocument, str, str, str, str]


def _view_query() -> Select[_ViewRow]:
    # The names are joined on ids that come off this company's own rows, each
    # checked against the company when it was stored (_check_links), so no id a
    # caller chooses reaches these joins. The uploader's name is the same case as
    # ledger.service._author_names (docs/company-isolation.md).
    return (
        select(
            CompanyDocument,
            Party.name,
            CompanyLoan.name,
            CompanyContract.title,
            User.full_name,
        )
        .outerjoin(
            Party,
            (Party.id == CompanyDocument.party_id)
            & (Party.company_id == CompanyDocument.company_id),
        )
        .outerjoin(
            CompanyLoan,
            (CompanyLoan.id == CompanyDocument.loan_id)
            & (CompanyLoan.company_id == CompanyDocument.company_id),
        )
        .outerjoin(
            CompanyContract,
            (CompanyContract.id == CompanyDocument.contract_id)
            & (CompanyContract.company_id == CompanyDocument.company_id),
        )
        .outerjoin(User, User.id == CompanyDocument.uploaded_by_user_id)
    )


async def list_documents(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int | None = None,
    loan_id: int | None = None,
    contract_id: int | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[DocumentView]:
    """The archive, newest first, optionally only what is filed under one thing."""
    for filter_id in (party_id, loan_id, contract_id):
        if filter_id is not None and (filter_id < 1 or filter_id > _MAX_PG_INT32):
            return []
    query = _view_query().where(CompanyDocument.company_id == company.id)
    if party_id is not None:
        query = query.where(CompanyDocument.party_id == party_id)
    if loan_id is not None:
        query = query.where(CompanyDocument.loan_id == loan_id)
    if contract_id is not None:
        query = query.where(CompanyDocument.contract_id == contract_id)
    query = query.order_by(CompanyDocument.uploaded_at.desc(), CompanyDocument.id.desc())
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    rows = (await db.execute(query)).tuples()
    return [
        DocumentView(
            document=document,
            party_name=party_name,
            loan_name=loan_name,
            contract_title=contract_title,
            uploaded_by_name=uploaded_by_name,
        )
        for document, party_name, loan_name, contract_title, uploaded_by_name in rows
    ]


async def get_document(
    db: AsyncSession, *, company: Company, document_id: int, for_update: bool = False
) -> CompanyDocument:
    """One document of ``company``'s, or :class:`ArchiveDocumentNotFoundError`."""
    if document_id < 1 or document_id > _MAX_PG_INT32:
        raise ArchiveDocumentNotFoundError("finner ikke dokumentet i dokumentarkivet")
    stmt = select(CompanyDocument).where(
        CompanyDocument.id == document_id, CompanyDocument.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    document = await db.scalar(stmt)
    if document is None:
        raise ArchiveDocumentNotFoundError("finner ikke dokumentet i dokumentarkivet")
    return document


async def describe(db: AsyncSession, *, company: Company, document_id: int) -> DocumentView:
    """One document with the names of what it is filed under."""
    if document_id < 1 or document_id > _MAX_PG_INT32:
        raise ArchiveDocumentNotFoundError("finner ikke dokumentet i dokumentarkivet")
    row = (
        (
            await db.execute(
                _view_query().where(
                    CompanyDocument.id == document_id, CompanyDocument.company_id == company.id
                )
            )
        )
        .tuples()
        .first()
    )
    if row is None:
        raise ArchiveDocumentNotFoundError("finner ikke dokumentet i dokumentarkivet")
    document, party_name, loan_name, contract_title, uploaded_by_name = row
    return DocumentView(
        document=document,
        party_name=party_name,
        loan_name=loan_name,
        contract_title=contract_title,
        uploaded_by_name=uploaded_by_name,
    )


# --- Writing ------------------------------------------------------------------


async def _require_open_company(db: AsyncSession, *, company: Company) -> None:
    """Lock ``company`` ``FOR SHARE`` and refuse writes against a closed or deleted company."""
    stmt = (
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update(read=True)
    )
    if await db.scalar(stmt) is None:
        raise CompanyNotFoundError("finner ikke selskapet")


async def _check_links(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int | None,
    loan_id: int | None,
    contract_id: int | None,
) -> None:
    """Refuse a customer, loan or contract that is not in these books.

    Each with that thing's own not-found error, which is also what a caller
    gets for an id that never existed.
    """
    if party_id is not None:
        await parties.get_party(db, company=company, party_pk=party_id)
    if loan_id is not None:
        if loan_id < 1 or loan_id > _MAX_PG_INT32:
            raise LoanNotFoundError("finner ikke lånet i dette regnskapet")
        await laan_service.get_loan_row(db, company=company, loan_id=loan_id)
    if contract_id is not None:
        if contract_id < 1 or contract_id > _MAX_PG_INT32:
            raise ContractNotFoundError("finner ikke avtalen")
        await avtaler_service.get_contract(db, company=company, contract_id=contract_id)


async def upload_document(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    content: bytes,
    filename: str,
    title: str | None,
    party_id: int | None,
    loan_id: int | None,
    contract_id: int | None,
    uploaded_by_user_id: int | None,
) -> CompanyDocument:
    """Store a file and file it in ``company``'s archive.

    Everything that can be refused is checked before the file is written, and
    the file is written before the row: a refusal then stores nothing, and a
    failed write never leaves a row that names nothing.
    """
    content_type = validate_upload(content)
    display_name = display_filename(filename, content_type=content_type)
    clean_title = (
        _clean_title(title) if title is not None and title.replace("\x00", "").strip() else None
    )
    if company.closed_at is not None:
        raise CompanyNotFoundError("finner ikke selskapet")
    await _check_links(
        db, company=company, party_id=party_id, loan_id=loan_id, contract_id=contract_id
    )
    await release_db_before_io(db)
    key = await storage.save(content=content, filename=display_name, content_type=content_type)
    document = CompanyDocument(
        company_id=company.id,
        title=clean_title or _title_from(display_name),
        party_id=party_id,
        loan_id=loan_id,
        contract_id=contract_id,
        filename=display_name,
        content_type=content_type,
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=key,
        uploaded_by_user_id=uploaded_by_user_id,
    )
    try:
        # Re-verify open company (FOR SHARE) and links after releasing the DB
        # connection for storage I/O so a concurrently closed/deleted company or
        # deleted party/loan/contract returns 404 (and cleans up the orphan
        # blob) instead of writing into closed books or tripping a raw FK 500.
        await _require_open_company(db, company=company)
        await _check_links(
            db, company=company, party_id=party_id, loan_id=loan_id, contract_id=contract_id
        )
        db.add(document)
        await db.flush()
    except BaseException:
        await bilag_service.cleanup_orphan_blobs(db, storage, [key])
        raise
    return document


class _Unchanged(enum.Enum):
    """The type of :data:`UNCHANGED`."""

    UNCHANGED = enum.auto()


#: "Not given" in :func:`update_document`, where ``None`` for a link means
#: "file it under nothing" and so cannot also mean "leave it".
UNCHANGED: Final = _Unchanged.UNCHANGED


async def update_document(
    db: AsyncSession,
    *,
    company: Company,
    document_id: int,
    title: str | _Unchanged = UNCHANGED,
    party_id: int | _Unchanged | None = UNCHANGED,
    loan_id: int | _Unchanged | None = UNCHANGED,
    contract_id: int | _Unchanged | None = UNCHANGED,
) -> CompanyDocument:
    """Rename a document or file it elsewhere. The file itself never changes.

    A field left :data:`UNCHANGED` stays as it is; ``None`` for a link takes
    the document out from under that thing.
    """
    await _require_open_company(db, company=company)
    document = await get_document(db, company=company, document_id=document_id, for_update=True)
    new_party = document.party_id if isinstance(party_id, _Unchanged) else party_id
    new_loan = document.loan_id if isinstance(loan_id, _Unchanged) else loan_id
    new_contract = document.contract_id if isinstance(contract_id, _Unchanged) else contract_id
    # Only what changed is checked: a document filed under a loan that was this
    # company's when it was stored still is, and one whose customer has since
    # been deleted (SET NULL) has nothing left to check.
    await _check_links(
        db,
        company=company,
        party_id=new_party if new_party != document.party_id else None,
        loan_id=new_loan if new_loan != document.loan_id else None,
        contract_id=new_contract if new_contract != document.contract_id else None,
    )
    if not isinstance(title, _Unchanged):
        document.title = _clean_title(title)
    document.party_id = new_party
    document.loan_id = new_loan
    document.contract_id = new_contract
    await db.flush()
    return document


async def delete_document(db: AsyncSession, *, company: Company, document_id: int) -> str:
    """Delete a document's row and return the storage key of its file.

    The caller commits and then removes the file (:func:`discard_file`). That
    order is the one that cannot lose track of anything: if the commit fails,
    the row and its file are both still there; if removing the file fails
    after the commit, a file is left that no row names, which the log says.
    Removing the file first would, on a failed commit, leave a row that names
    a file that is gone.
    """
    await _require_open_company(db, company=company)
    document = await get_document(db, company=company, document_id=document_id, for_update=True)
    key = document.storage_key
    await db.delete(document)
    await db.flush()
    return key


async def discard_file(storage: DocumentStorage, key: str) -> None:
    """Remove a deleted document's file, logging rather than raising on failure.

    The person's delete has already happened when this runs (the row is
    committed away), so a storage hiccup must not turn it into an error page
    for something that did succeed. The key is opaque and names nobody, so it
    is safe in the log.
    """
    try:
        await storage.delete(key)
    except Exception:
        logger.exception("Could not remove the file of a deleted archive document: %s", key)
