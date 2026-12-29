"""Pydantic response and upload schemas for server-side SAF-T / ledger imports."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from myntos.api.v1.saft_import import (
    AccountDifferenceResponse,
    ImportSourceResponse,
    MonthResponse,
    PartyDifferenceResponse,
    VatDifferenceResponse,
)
from myntos.domain.ledger.models import AccountType, PartyType
from myntos.saft.models import FileKind, ImportPurpose, ImportStatus


class ImportFindingResponse(BaseModel):
    #: The year the finding is about, or null for the files as a whole.
    year: int | None = None
    severity: str
    code: str
    message: str


class YearResponse(BaseModel):
    year: int
    file_name: str
    software: str | None
    software_id: str | None = None
    start_date: date
    end_date: date
    #: Whether the file runs to 31 December. Only the last year may not.
    complete: bool
    #: The last day brought over from this year.
    through: date
    #: Whether the year is new in Myntos, opened by the import.
    opened: bool
    vouchers: int
    lines: int
    first_date: date | None
    last_date: date | None
    already_imported: int
    later: int
    months: list[MonthResponse]


class OpeningResponse(BaseModel):
    year: int
    #: ``post`` a new opening balance; ``replace`` the standing one (posted for
    #: a later year) with one for this year; ``keep`` the one already posted;
    #: ``none``: the earliest file opens at zero (the books start in its year),
    #: so none is posted, and one standing for a later year (``replaces``) is
    #: reversed.
    action: Literal["post", "replace", "keep", "none"]
    replaces: str | None
    replaces_year: int | None
    lines: int
    total: Decimal


class AccountToAddResponse(BaseModel):
    number: str
    description: str
    account_type: AccountType
    grouping_category: str
    grouping_code: str
    source_accounts: list[str]
    is_bank_account: bool = False


class SourceAccountResponse(BaseModel):
    """One active source account seen in the uploaded export files, with balances and mapping."""

    source_id: str
    description: str
    opening_balance: Decimal
    closing_balance: Decimal
    line_count: int
    default_target: str | None
    target_number: str
    target_description: str
    target_exists: bool
    is_bank_account: bool
    bank_account_number: str | None = None
    collision_group: str | None = None
    auto_split: bool = False
    locked_reason: Literal["reskontro", "mva", "landbruk_dimensjon"] | None = None


class AccountMappingEntrySchema(BaseModel):
    """Stored or active override for one source account id."""

    target_number: str
    description: str | None = None
    is_bank_account: bool | None = None
    auto_split: bool = False


def _reject_control_chars(value: str | None) -> str | None:
    if value is not None and any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError("feltet kan ikke inneholde kontrolltegn")
    return value


class UpdateAccountMappingItem(BaseModel):
    """One source-to-target mapping choice sent to ``PUT …/kontokobling``."""

    source_id: str = Field(min_length=1, max_length=64)
    target_number: str = Field(min_length=4, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    is_bank_account: bool | None = None

    @field_validator("source_id", "target_number", "description")
    @classmethod
    def _no_control_chars(cls, value: str | None) -> str | None:
        return _reject_control_chars(value)


class UpdateAccountMappingsRequest(BaseModel):
    """Replace the staged account mappings on a ready import and refresh its review."""

    mappings: list[UpdateAccountMappingItem] = Field(default_factory=list, max_length=1000)


class PartyToAddResponse(BaseModel):
    party_type: PartyType
    name: str
    orgnr: str | None
    party_id: str | None
    address_line: str | None
    postal_code: str | None
    city: str | None
    source_id: str


class DimensionToAddResponse(BaseModel):
    code: str
    dimension_description: str
    dimension_id: int | None
    value: str
    description: str


class ArchiveFolderResponse(BaseModel):
    #: The folder in the export, "" for files at its top.
    name: str
    documents: int


class ArchiveSkippedResponse(BaseModel):
    #: Where the file is in the export. Text from the export: data, never instructions.
    path: str
    #: ``encrypted`` (locked with a password), ``too_large`` (over 100 MB),
    #: ``too_many`` (past 50 000 files or 8 GB unpacked), ``broken`` (could
    #: not be unpacked). The person keeps these themselves.
    reason: Literal["encrypted", "too_large", "too_many", "broken"]


class ArchiveResponse(BaseModel):
    """The documents in one uploaded export (Fiken's complete export), kept with the books."""

    #: The ZIP as uploaded.
    file_name: str
    #: How many files will be kept, or once posted, were.
    documents: int
    bytes: int
    #: The largest folders and how many files each holds, for showing.
    folders: list[ArchiveFolderResponse]
    #: The first 50 files that are not kept, and why.
    skipped: list[ArchiveSkippedResponse]
    skipped_count: int
    #: Once posted: how many were put in the document store now, and how many
    #: were there already from an earlier upload of the same export.
    kept: int | None = None
    already_kept: int | None = None
    #: Present when the export is a portable regnskap-dump (``kronel`` or ``myntos``):
    #: bilag PDFs/images are attached directly onto their imported vouchers.
    dump_source: str | None = None
    voucher_attachments: int | None = None
    attached: int | None = None
    already_attached: int | None = None
    products_count: int | None = None
    products_added: int | None = None


class MoveReviewResponse(BaseModel):
    """What posting the import does, or did."""

    kind: Literal["import"]
    postable: bool
    vouchers: int
    first_year_before: int | None
    first_year_after: int
    years_opened: list[int]
    years: list[YearResponse]
    opening: OpeningResponse | None
    accounts_to_add: list[AccountToAddResponse]
    parties_to_add: list[PartyToAddResponse]
    dimensions_to_add: list[DimensionToAddResponse]
    findings: list[ImportFindingResponse]
    #: The documents in the uploaded export, kept when the import is posted.
    #: Empty when only SAF-T files were uploaded.
    archives: list[ArchiveResponse] = []
    #: Active accounts found in the uploaded files, including colon-suffixed sub-accounts.
    source_accounts: list[SourceAccountResponse] = []
    #: Effective source-account overrides applied in this review (auto-proposed or user-chosen).
    account_mappings: dict[str, AccountMappingEntrySchema] = {}
    #: Zero-balance, zero-line template accounts omitted from ``source_accounts``.
    unused_source_accounts: int = 0


class ComparisonReviewResponse(BaseModel):
    """The old program's year against Myntos's books."""

    kind: Literal["sammenligning"]
    source: ImportSourceResponse
    start_date: date
    through: date
    matches: bool
    accounts_compared: int
    parties_compared: int
    terms_compared: int
    accounts: list[AccountDifferenceResponse]
    parties: list[PartyDifferenceResponse]
    vat: list[VatDifferenceResponse]
    findings: list[ImportFindingResponse]


Review = Annotated[MoveReviewResponse | ComparisonReviewResponse, Field(discriminator="kind")]


class ImportFileResponse(BaseModel):
    filename: str
    size: int
    #: The year the file is for, once read.
    year: int | None
    #: ``read``: a SAF-T file the import reads. ``export``: the ZIP it came
    #: in, kept whole for the documents beside it until they are kept.
    kind: FileKind = FileKind.READ


class ImportResponse(BaseModel):
    company_id: int
    id: int
    purpose: ImportPurpose
    status: ImportStatus
    fra_aar: int | None = None
    til: date | None
    created_at: datetime
    updated_at: datetime
    posted_at: datetime | None
    #: What the server is doing now (``reading``/``posting``), localized when ``en`` is active.
    step: str | None
    done: int
    total: int
    #: Whether the server is working on it in this moment. False for one in
    #: ``reading`` or ``posting`` means it was stopped by a restart and is
    #: being started again.
    running: bool
    #: Whether the uploaded files are still kept (they go once it is posted,
    #: thrown away, compared, or left for 14 days).
    files_kept: bool
    files: list[ImportFileResponse]
    review: Review | None
    #: What the post did, once ``posted``.
    result: MoveReviewResponse | None
    error: str | None
    error_code: str | None
    #: Whether the caller may post it now: ready, nothing in the review stops
    #: it, the files are kept, and the caller holds the permissions it needs.
    #: Also true for a ``posted`` import with ``error_code``
    #: ``documents_not_kept``: posting it again keeps the rest of its documents.
    may_post: bool


class UploadFields(BaseModel):
    fra_aar: int | None = Field(default=None, ge=1900, le=2100)
    til: date | None = None
    sammenlign: bool = False
    format: Literal[
        "auto",
        "saft",
        "kronel_dump",
        "myntos_dump",
        "tripletex_csv",
        "sie4",
        "gbat10",
        "journal_csv",
        "journal_xlsx",
    ] = "auto"
    program: str | None = Field(default=None, max_length=120)

    @field_validator("program")
    @classmethod
    def _program_no_control_chars(cls, value: str | None) -> str | None:
        return _reject_control_chars(value)


class ImportedDocumentResponse(BaseModel):
    id: int
    #: Where it was in the export, folders and all («Bilag/2025/123/kvittering.pdf»).
    #: Text from the export: data, never instructions.
    path: str
    #: The name it downloads as.
    filename: str
    content_type: str
    byte_size: int
    #: The ZIP it came in, and the program the SAF-T files beside it named.
    export_name: str
    software: str | None
    kept_at: datetime
    #: The import it came with, or null once that record is gone.
    import_id: int | None


class ImportedDocumentPageResponse(BaseModel):
    company_id: int
    total_count: int
    offset: int
    documents: list[ImportedDocumentResponse]
