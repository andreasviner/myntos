"""The year so far, brought from the previous program's SAF-T file.

The opening balance (:mod:`myntos.saft.opening_import`) is enough for a company
that moves on 1 January. One that moves in October, or that keeps its old
program for a while and runs Myntos beside it to see whether the two agree,
needs January to September as well, and the same file holds them: every
voucher, line by line, with its VAT. This reads them into vouchers of the
``IMPORT`` journal, reviewed first and posted only when nothing in the review
stops it.

Built for the farm pilot, whose Tripletex file was the first one read
(docs/landbruk.md), and written for every program that writes SAF-T. The rules,
each one a thing that file did or a way a second import could go wrong:

**The opening balance first, and nothing else in the period.** The vouchers
are the year's movements; without the balance they move from, every account is
wrong by its opening. And a voucher already registered in Myntos in the same
weeks would be the same purchase twice, so the import refuses to run over one
and says from which day it may.

**One voucher per date.** Tripletex adds an invoice's payment to the invoice's
own voucher, each line dated the day it happened (``ValueDate``), so voucher 1
is a cost on 8 January and its payment on 9 January. A voucher in Myntos has one
date, and an entry has to land on the day it happened or the VAT period and the
bank balance are wrong on every day in between. So the lines are split by date,
provided every date's lines balance on their own. Where they do not, the
program meant something else by the date, and the voucher is taken whole on its
posting date instead.

**The old program's numbers.** ``2026-240`` is Tripletex's bilag 240 of 2026,
and a part on another date carries the date after it (``2026-1-0109``). The
documentation stays in the old program's archive, and the number is how it is
found there. The numbers are also what makes a second import safe: a voucher
already brought over is skipped, so a later file can bring the weeks since.

**The accounts the opening balance used.** The same four digits, unless the
opening balance moved one: when the accountant had the driftskreditt's row put
on 1920, its payments go to 1920 too, or the bank would start right and drift
from the first payment. The old account id stays in each line's text.

**Output VAT on 2700 and input VAT on 2710.** Tripletex keeps a sub-account
per rate (2711 for 15 % input VAT); Myntos keeps one of each, and the MVA page
reconciles the return against those two. A line on 2701-2709 goes on 2700 and
one on 2711-2719 on 2710, with the old account in its text.

**VAT as the old program reported it.** Each line's tax information is copied
as it stands (code, rate, basis and the two amounts), because those are the
figures behind the VAT returns already filed. The code is the file's standard
code, and Tripletex's ``UTTAK-3``, ``TAP-1``, ``JUST-1`` and ``TILB-1`` become
code 3 or 1 with the melding's spesifikasjon, which is what they stand for.
A non-reportable code with no VAT on it (0, 7, 20-22) is left off rather than
refused. Compensation codes (``-K``) belong to a category Myntos does not file,
and are refused.

**A line with several codes becomes a line per code.** SAF-T lets one line
carry several ``TaxInformation``. Myntos keeps one code on a line, so each
code gets a line of its own on the same account, its base as its amount and its
tax information as the file has it (:func:`vat_parts`). Every balance stays the
file's, and so does every VAT figure, code by code, which is how
:mod:`myntos.saft.compare` reads the file. A line whose bases add up to more
than its amount is still refused: then the codes are not parts of it.

**Fiken's VAT is read as Fiken meant it, not as it is written.** The first
person to bring their books over from Fiken could post none of their vouchers,
because lines that looked like several codes stopped the whole import, and
they were not several codes at all. Fiken writes a service bought
abroad as two entries of code 86 on the cost line, both with a base of 0.00:
the VAT as debit, which is the deduction, and the same VAT as credit, which is
what is owed. Split as above that is twice the base and no VAT. Running the
whole export through the VAT page then showed two habits more, on every line:
the base is always 0.00, and the VAT is always a debit, a sale's too, so a
sale read as written is a deduction and a term's melding came out tens of
thousands away from the VAT accounts, while the comparison, reading the file
the same wrong way, saw nothing. :func:`vat_as_kept` reads each back: the reverse charge as
the single entry Myntos and Skatteetaten's examples use, an ordinary code's
VAT on its line's side, and a base of 0 as the line's amount where the VAT is
the rate of it to the øre. The comparison reads the file through it too, so
the independent check of this is the VAT page's, against 2700 and 2710.

**Avdelinger, prosjekter and driftsgrener come along; the rest of the file's
dimensions do not.** A line's ``Analysis`` is kept when the file's name for the
dimension says it is one Myntos knows (:func:`myntos.domain.ledger.driftsgrener.kind_of`):
Tripletex's ``A`` «Avdeling» is. Its ``B`` «Bilagsart» repeats the voucher type
and its ``E`` «Ansatte» names employees, which the books do not need copied into
a second program, so both stay behind with a note. Each line gets the value for
its whole amount: Tripletex writes a debit analysis amount on credit lines too,
so the file's own amount says nothing the line does not.

**On a farm, the account id carries the avdeling and the product.**
Tripletex's farm chart writes NIBIO's department after the four digits and,
on some accounts, its own three-digit product code after that (``145120512``:
1451, avdeling 20, product 512 «Kyr tilført i året»). In books with the farming
add-on, such an id gives the line an «Avdeling» and a «Produkt», unless the line
names its avdeling itself, which wins: the two disagree on some balance lines,
and the line is what the old program reported on. Outside the add-on six
digits are only a sub-account, as they always were.

**Dimensions the books lack are added first, like accounts and parties.** A
posted line cannot be given a dimension afterwards, so a value the company
does not have yet stops the import (``dimensjoner_mangler``) and the review
lists it in ``dimensions_to_add``, to be added through the dimension routes.

**What is not checked.** Whether the old program booked it right. The import
copies; :mod:`myntos.saft.compare` is what says whether the two programs agree.
"""

from __future__ import annotations

from myntos.saft.voucher_import.dimensions import (
    _company_dimensions as _company_dimensions,
)
from myntos.saft.voucher_import.dimensions import (
    _Dimensions as _Dimensions,
)
from myntos.saft.voucher_import.dimensions import (
    _journal as _journal,
)
from myntos.saft.voucher_import.dimensions import (
    _product_name as _product_name,
)
from myntos.saft.voucher_import.dimensions import (
    account_map,
)
from myntos.saft.voucher_import.planner import plan
from myntos.saft.voucher_import.poster import _line as _line
from myntos.saft.voucher_import.poster import post
from myntos.saft.voucher_import.types import (
    _BASE_ROUNDING as _BASE_ROUNDING,
)
from myntos.saft.voucher_import.types import (
    _FARM_ACCOUNT as _FARM_ACCOUNT,
)
from myntos.saft.voucher_import.types import (
    _NAMED as _NAMED,
)
from myntos.saft.voucher_import.types import (
    _PARENTHETICAL as _PARENTHETICAL,
)
from myntos.saft.voucher_import.types import (
    _RATE as _RATE,
)
from myntos.saft.voucher_import.types import (
    _RECORD_ID_LENGTH as _RECORD_ID_LENGTH,
)
from myntos.saft.voucher_import.types import (
    _SILENT_CODES as _SILENT_CODES,
)
from myntos.saft.voucher_import.types import (
    _SPESIFIKASJON_PREFIXES as _SPESIFIKASJON_PREFIXES,
)
from myntos.saft.voucher_import.types import (
    VAT_SETTLEMENT_ACCOUNT as VAT_SETTLEMENT_ACCOUNT,
)
from myntos.saft.voucher_import.types import (
    ZERO as ZERO,
)
from myntos.saft.voucher_import.types import (
    DimensionToAdd,
    ImportedVouchers,
    ImportSource,
    MonthCount,
    PlannedLine,
    PlannedVoucher,
    VoucherImport,
    parts_by_date,
    voucher_number,
)
from myntos.saft.voucher_import.types import (
    _day as _day,
)
from myntos.saft.voucher_import.types import (
    _document as _document,
)
from myntos.saft.voucher_import.types import (
    _record_id as _record_id,
)
from myntos.saft.voucher_import.types import (
    _settles_vat as _settles_vat,
)
from myntos.saft.voucher_import.types import (
    _shared as _shared,
)
from myntos.saft.voucher_import.vat import (
    _base_of as _base_of,
)
from myntos.saft.voucher_import.vat import (
    _is_rate_of as _is_rate_of,
)
from myntos.saft.voucher_import.vat import (
    _ordinary as _ordinary,
)
from myntos.saft.voucher_import.vat import (
    _reverse_charge_merged as _reverse_charge_merged,
)
from myntos.saft.voucher_import.vat import (
    _reverse_charge_single as _reverse_charge_single,
)
from myntos.saft.voucher_import.vat import (
    is_placeholder_tax_code,
    normalize_standard_tax_code,
    resolve_tax_code,
    split_code,
    vat_home,
)
from myntos.saft.voucher_import.vat import (
    vat_as_kept as vat_as_kept,
)
from myntos.saft.voucher_import.vat import (
    vat_parts as vat_parts,
)

__all__ = [
    "DimensionToAdd",
    "ImportSource",
    "ImportedVouchers",
    "MonthCount",
    "PlannedLine",
    "PlannedVoucher",
    "VoucherImport",
    "account_map",
    "is_placeholder_tax_code",
    "normalize_standard_tax_code",
    "parts_by_date",
    "plan",
    "post",
    "resolve_tax_code",
    "split_code",
    "vat_home",
    "voucher_number",
]
