"""Read a SAF-T Financial file from another program, for the balances and vouchers in it.

The other half of :mod:`myntos.saft.export`. A company moving to Myntos brings
its books as the SAF-T file its old program writes (Tripletex, Fiken, Conta,
PowerOffice, Visma and the rest all do, because bokføringsforskriften § 7-8
requires it), and the file says, per account and per customer and supplier,
what the balance was when the year opened and when it closed.

Pure: bytes in, a snapshot out, no database. What the balances become in this
company's books (which account, which party, what is missing) is decided by
:mod:`myntos.saft.opening_import` and :mod:`myntos.saft.voucher_import`.

**Versions.** The element names this reads are the same from 1.10 to 1.40.
Grouping (``GroupingCategory``/``GroupingCode``) exists from 1.30; an older
file has none, and the import then proposes Myntos's own default by number.
"""

from __future__ import annotations

from myntos.saft.reader.archives import (
    _saft,
    _xml_stream,
    document_element,
    nested_saft_members,
    open_nested_saft_stream,
    read_zip_member_bounded,
    refuse_unless_saft,
    saft_header_year_span,
    saft_members,
    split_saft_part,
    without_saft,
)
from myntos.saft.reader.parser import (
    read,
    read_balances_xml,
    read_bytes,
    read_entries,
    read_entries_bytes,
    read_entries_xml,
)
from myntos.saft.reader.types import (
    MAX_DOCUMENT_BYTES,
    MAX_HEAD_BYTES,
    MAX_LINES,
    MAX_SPLIT_PARTS,
    MAX_UPLOAD_BYTES,
    ZERO,
    AnalysisRecord,
    NestedSaftMember,
    PartyKind,
    PartyRecord,
    Readable,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceBankAccount,
    SourceLine,
    SourceParty,
    SourceTax,
    SourceTransaction,
    ZipMemberTooLargeError,
)

__all__ = [
    "MAX_DOCUMENT_BYTES",
    "MAX_HEAD_BYTES",
    "MAX_LINES",
    "MAX_SPLIT_PARTS",
    "MAX_UPLOAD_BYTES",
    "ZERO",
    "AnalysisRecord",
    "NestedSaftMember",
    "PartyKind",
    "PartyRecord",
    "Readable",
    "SaftBalances",
    "SaftEntries",
    "SourceAccount",
    "SourceAnalysis",
    "SourceBankAccount",
    "SourceLine",
    "SourceParty",
    "SourceTax",
    "SourceTransaction",
    "ZipMemberTooLargeError",
    "_saft",
    "_xml_stream",
    "document_element",
    "nested_saft_members",
    "open_nested_saft_stream",
    "read",
    "read_balances_xml",
    "read_bytes",
    "read_entries",
    "read_entries_bytes",
    "read_entries_xml",
    "read_zip_member_bounded",
    "refuse_unless_saft",
    "saft_header_year_span",
    "saft_members",
    "split_saft_part",
    "without_saft",
]
