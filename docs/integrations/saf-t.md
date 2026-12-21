# SAF-T Financial

Researched and verified against official sources (Lovdata, Skatteetaten,
the official GitHub repo) 2026-07-18. Official repo:
`github.com/Skatteetaten/saf-t`, with XSDs (`SAF-T_Financial_1.3` and `…_1.4`),
year-versioned code lists, example files (golden test fixtures),
Skatteetaten's XML validator.

## Versions: the exporter must be version-parameterized

| Version | Status |
| --- | --- |
| v1.30 | Valid for periods from 2025-01-01, usable **until 2026-12-31** |
| v1.40 | Published 2026-04-30, usable **now**, the **only** valid format for periods starting 2027-01-01 |

v1.40 changes: bigger monetary datatype (38 digits), multiple owner account
IDs, higher-precision currency/exchange-rate fields, optional
virtual-currency and country fields, and **NOK debit/credit tax amounts
required when the transaction currency isn't NOK** (VAT is fixed in NOK,
bokføringsforskriften § 4-2). Select the schema by financial year; keep both.
v2.0 is in active design (SourceDocuments, i.e. invoices/payments, targeted
around 2027): keep bilag metadata structured (parties, amounts, dates,
invoice numbers), not just PDF blobs.

## Who is in scope, and when files are sent

Legal chain: bokføringsforskriften **§ 7-8** (standardized export, format set
by Skattedirektoratet) → bokføringsloven **§ 13b** (electronic availability,
3.5 years). The < 5 MNOK exemption lives in bokføringsforskriften
**§ 7-7 tredje ledd**; the 600-bilag rule is a separate provision about
spreadsheet bookkeeping. None of it matters for us: **anyone whose records
are electronically available is in scope** (§ 7-8 second sentence re-captures
them), i.e. *every* Myntos user. Never market the exemptions.

There is **no periodic SAF-T filing**: the file is produced **on demand at an
audit**, uploaded via Altinn form **RF-1363**. Limits: 200 MB/attachment,
2 GB per XML file, max 10 attachments, one financial year per file, naming
`SAF-T Financial_<orgnr>_<yyyymmddhhmiss>_<n>_<total>.xml`, ZIP recommended.
Skatteetaten's api-dokumentasjon (read 2026-11-21) now lists **«Innsending av
kontrollopplysninger (SAFT-regnskap, SAFT-kassasystem og andre
kontrollopplysninger)»** as a reporting API, under the access form's area
«Kontrollopplysninger». So the upload could go from Myntos with a systembruker
instead of the person downloading the file and uploading it themselves. Nothing
is built. If it is, it is a `key_send`, like every filing.

## Account mapping: the old standard kontoplan is DEAD

Since v1.30 (periods from 2025-01-01), the 2-/4-digit `StandardAccountID`
mapping is gone. Each GL account instead carries a mandatory
**`GroupingCategory` + `GroupingCode`**: næringsspesifikasjon
income-statement post numbers (e.g. `salgsinntekt`/3000), `NA` for
unmappable interim accounts. The code lists are **year-versioned** (repo
folders "Grouping Category Code 2024", "… 2025-2026") and the mapping is
**per financial year with history retained**; a single static column on the
account table is insufficient. Ignore older articles (and the repo's legacy
standard-accounts folder) describing the pre-2025 regime.

## VAT

Internal VAT codes are free-form, but the TaxTable must map every internal
code to a Norwegian **`StandardTaxCode`** (mandatory since v1.30), the same
code dimension that feeds the MVA-melding. Classic exporter bug:
`TaxInformation` belongs on the **VAT basis line**, not the VAT-account line
(exception: reverse-charge codes 14/15). `DebitTaxAmount`/`CreditTaxAmount`
are mandatory whenever TaxInformation is present (`0.00` allowed).

## What the database must capture (drives the Phase 1 schema)

- **Header:** company orgnr/name/address/contact, default currency,
  SelectionCriteria (mandatory since v1.30), software info
- **MasterFiles:** GL accounts (ID, description, per-year grouping mapping,
  opening/closing debit/credit balances); customers & suppliers (IDs, orgnr,
  addresses, balance account + opening/closing balances,
  `BalanceAccountStructure`); TaxTable; analysis/dimension types
  (department, project, cost centre…); owners
- **GeneralLedgerEntries:** journal → transaction (ID, period, dates:
  TransactionDate / SystemEntryDate / GLPostingDate, voucher type) → line
  (RecordID, AccountID, Customer/SupplierID, **SourceDocumentID → FK to the
  bilag**, description, debit/credit amounts with currency, TaxInformation,
  repeatable Analysis allocations)
- Store amounts as **debit/credit pairs**, not signed values; keep NOK
  amounts alongside foreign-currency amounts (v1.40 requirement)

Two sharp edges: XSD-"optional" elements become **mandatory for us** for any
data our DB actually holds (official rule); and mandatory-but-missing values
use prescribed placeholders (`NA`/`NotAvailable`, `0001-01-01`, `00:00:00`,
`0.00`); empty elements fail validation.

## Validation strategy

1. XSD validation in CI (vendored schemas)
2. **Own cross-reference validation**: Altinn only checks the XSD; broken
   AccountID/CustomerID/TaxCode references surface at audit otherwise
3. Skatteetaten's `Norwegian_SAF-T_XML_Validator` + their test-submission
   scheme for system suppliers

## Storage & retention (see also ARCHITECTURE.md)

Bokføringsloven § 13: primary material stored **5 years** after year-end
(secondary 3.5), readable and printable throughout; § 13b: electronic
availability 3.5 years. § 7-5 (since 2025-01-27, forskrift 27. januar 2025
nr. 79, in force at once; checked on Lovdata 2026-10-10): storage allowed in
EEA/UK/CH with written notification to skattekontoret; outside that,
individual dispensation. § 7-4: bookkeeping performed abroad must be
transferred to Norway within one month after the annual accounts are adopted,
at latest 7 months after year-end. Export/print access must survive
subscription termination, and both halves are built (`myntos.saft.repatriation`,
`/saft/` and `/slett-selskap/`): the complete repatriation ZIP
(`GET /companies/{id}/eksport/komplett`: all SAF-T XMLs, bilag archive, issued
invoices PDF + frozen EHF XML, bank statements, statutory filings, incoming
EHF/e-mail bilag, imported documents, and `README.txt` with SHA-256 checksums)
and the ready-to-send § 7-5 notification letter
(`GET /companies/{id}/eksport/paragraf-7-5?format=pdf|txt`). Self-hosting is
not the answer either, although the licence allows it since 2026-10-22 (Elastic
License 2.0): somebody leaving the service should not have to run a server to
keep their records readable, so the data has to leave with them.

## What Myntos does (built 2026-10-09)

`backend/src/myntos/saft/`, `/saft/` in the frontend, linked from the note under
the overview's figures (not the menu: the file is made when Skatteetaten asks,
perhaps never).

| Module | Does |
| --- | --- |
| `saft.service` | Reads one company's financial year into an `AuditFile` snapshot. Every query is scoped to the company; vouchers reach it through `Journal.company_id`, so that join is the wall |
| `saft.export` | Writes the snapshot as XML, pure, like `mva.melding`. Version chosen per file |
| `saft.check` | The cross-reference check Altinn does not do. `feil` blocks the download, `merknad` is shown |
| `saft.codes` | Skatteetaten's grouping list and standard tax code list, vendored verbatim in `saft/codes/` and read at runtime |

Routes: `GET /companies/{id}/saft/kontroll?aar=&versjon=` (findings, no file) and
`GET /companies/{id}/saft/fil?aar=&versjon=` (the file, named
`SAF-T Financial_<orgnr>_<yyyymmddhhmmss>_1_1.xml` in Oslo time, or a 422
`saft_not_exportable` carrying the blocking findings). Both need only
`ledger:read`: the person most likely to want the file is a revisor with read
access.

**Versions.** v1.30 by default up to and including 2026, v1.40 offered beside it;
from 2027 only v1.40. Years before 2025 are refused rather than written in a
format whose StandardAccountID regime Myntos never had data for. Every amount is
carried in NOK with any foreign amount alongside, so v1.40's NOK tax structure
never applies and the two files differ only in `AuditFileVersion` (a test pins
that).

**The grouping mapping was wrong until this was built.** The seeded chart had
been written from the list's documented shape without the list, and half its
pairs did not exist: `lonnskostnad` for `loennskostnad`, a post 4000 that is
4005, seven cost posts the list does not have, and `NA` on every balance-sheet
account although the list has a post for each. The XSD accepts all of that,
since it declares the category as a string. Corrected in
`domain/ledger/chart/` and, for rows already seeded, by migration
`b7d40e2c9a15`, which rewrites only rows still holding the old seed's exact pair.
`tests/test_saft_export.py` now checks every seeded pair against the vendored
list, so this cannot drift back. Two choices in there are judgement, not lookup:
2060 Privatkonto maps to `egenkapital/2050` (the list has no drawings post;
drawings reduce equity), and 2710 input VAT maps to `kortsiktigGjeld/2740` like
2700, as Skatteetaten's own example file does.

**Opening balances come from the ledger, and the opening voucher is not a
transaction.** Nothing writes `AccountOpeningBalance`. A company that brought its
books from another system posts its inngående balanse as one voucher in the `IB`
journal (`domain/arsoppgjor/opening.py`, built 2026-10-09). For the year that
voucher is in, the export adds the `IB` journal's lines to
`OpeningDebitBalance`/`OpeningCreditBalance`, per account and per customer and
supplier (open items on 1500/2400 carry the party), and leaves the journal out
of `GeneralLedgerEntries`. Both at once would count the balance twice: the
file's closing balance has to be its opening plus its transactions, and that is
the first thing anyone reading the file checks. This is our reading of the
standard, not a sentence quoted from Skatteetaten's documentation; a `merknad`
(`inngaende_balanse_fra_bilag`) says in the file's check that it was done, so
nobody has to guess why voucher `IB 2025-0001` is missing from the entries. For
every later year the voucher is simply one of the earlier years' postings.

Profit and loss opens at zero. **Årsavslutning** (`domain/arsoppgjor/closing.py`)
posts the disposition in the `AVS` journal: 8960 against 2050 (and 8990 against
2080 for udekket tap) for an AS, 8800 against 2050 for an ENK, all grouped
`resultatDisponeringForSAF-T`/8800. That brings the year's income and cost
accounts to zero, so for a closed year the derivation finds nothing undisposed.
Where an earlier year in Myntos has *not* been closed, the result it carried is
still placed on 2050 so the opening balance sums to zero, with the
`udisponert_resultat` merknad saying so and pointing at Årsavslutning. The
disposition vouchers *are* transactions of the closed year and appear in its
`GeneralLedgerEntries`, which is what an auditor expects to find there.

**Manual vouchers** (`/manuelt-bilag/`, built 2026-10-15) are their own
journal (`JournalID` `MANUELT`, internal `journal_type` `manuelt`), exported
under Skatteetaten's standard `Type` `GL` with the bilagstekst as the
transaction's `Description`. The written reason each one carries is not in the
file, which has no field for it: it stays in Myntos beside the voucher, as the
documentation bokføringsforskriften § 5-12 asks for, and is produced from there
on request.

**Compliance audit fixes (2026-12-10):** an independent compliance audit
against Skatteetaten's April 2026 Documentation (v1.7), Technical Description
(v1.6), `Skatteetaten/saf-t` commit `10c8fd82a6ff` (PR #99), and Saftlint's
42 semantic rules caught and fixed five critical exporter bugs plus structural
hardening:

1. **Subledger-only `CustomerID`/`SupplierID` and multiple `BalanceAccount`s:**
   Myntos attaches `TransactionLine.party_id` on P&L, cashflow, accrual, and
   loan lines for internal reporting, whereas SAF-T allows `CustomerID` /
   `SupplierID` strictly on subledger (AR/AP) lines matching a declared
   `<BalanceAccount>` on that party. `saft.service` now exports each party's
   primary control account plus any active secondary subledger accounts
   (`2900` customer advances, `1480`/`1570` supplier prepayments, `1500`–`1569`
   / `2400`–`2499`) as repeating `<BalanceAccount>` elements, and emits
   `CustomerID`/`SupplierID` on `<Line>` only for those accounts.
2. **Globally unique `TransactionID` across journals (`KeyTransactionReference`):**
   Because Myntos numbers each journal independently (`2026-0001` in `KONTANT`,
   `SALG`, `KJOP`, `MANUELT`…), `saft.service` exports `TransactionID` as
   `{JournalID}-{transaction_id}` (avoiding double-prefixing) and writes the
   internal numeric key to `<SystemID>`.
3. **Year-scoped `TaxTable` (`KeyTaxCode`):** `saft.service` filters each
   `TaxCode`'s `TaxRate` rows to periods overlapping the exported financial
   year so expired prior-year rates do not emit duplicate `<TaxCode>` elements.
4. **Standard `Journal/Type` & `COUNT_JOURNAL_TYPE`:** `COUNT_JOURNAL_TYPE` in
   `domain/ledger/chart/` was shortened from `"beholdning"` (10 chars, > XSD
   `SAFcodeType` max 9) to `"telling"`, and `saft.service` maps internal
   journal types onto Skatteetaten's standard codes (`AR`, `AP`, `A`, `GL`).
5. **Reverse-charge VAT (`81`–`92`) `TaxInformation`:** Myntos internally keeps
   reverse-charge VAT on the basis line's own side for `domain.mva.melding`.
   `saft.service` now translates it on export: deductible codes (`81, 83, 86,
   88, 91`) emit `0.00` (Skatteetaten Doc v1.7 p. 37, matching `2700 Cr +
   2710 Dr = 0.00`), while non-deductible codes (`82, 84, 87, 89, 92`) swap
   sides (`CreditTaxAmount` on a debit purchase, matching `2700 Cr`).
   `saft.voucher_import.vat_as_kept` handles both conventions cleanly on
   round-trip import.
6. **Structural hygiene:** exact uppercase UTF-8 XML declaration
   (`<?xml version="1.0" encoding="UTF-8"?>`), `FirstName="NotUsed"` for
   unstructured/single-word `ContactPerson` names, `<HeaderComment>`,
   `<UserID>`, optional `<BankAccount>` `BIC`/`CurrencyCode`/
   `GeneralLedgerAccountID`, omitting empty `<GeneralLedgerAccounts>` /
   `<MasterFiles>` / whitespace-only `<Address>`, and quantizing v1.30
   `ExchangeRate` to `SAFexchangerateType`'s 8 fractional digits.
7. **Deep compliance hardening (2026-12-11):**
   - **XML 1.0 control-character sanitization & unsigned `-0.00`:** `saft.export`
     strips forbidden XML 1.0 control characters before element serialization
     and emptiness checks (preventing malformed XML or empty containers), and
     normalizes `Decimal("-0.00")` to `"0.00"`.
   - **Historical VAT status & metadata scoping:** `saft.service` computes
     `<TaxRegistration>` from `vatstatus.was_registered_during(...)` for the
     exported financial year (rather than current `company.vat_registered`),
     emits `<TaxVerificationDate>` from `vat_registered_from` when registered
     in that year, omits future `<AccountCreationDate>` on historical years,
     and omits unused future-only `TaxTable` entries whose rates begin after the
     exported year.
   - **Compact IBAN/BIC & full code-list/XSD validation:** `saft.export`
     compacts internal whitespace in `IBANNumber` and `BIC` consistently with
     `saft.check`. `saft.codes` ships official ISO 3166-1 alpha-2 country and
     ISO 4217 currency sets, and `saft.check` enforces them alongside all
     remaining XSD field limits (`ContactPerson` `FirstName`/`LastName`,
     `JournalDescription`, `TaxCode`/`Description`, `AnalysisDescription`,
     `Owner.RegistrationNumber`), empty keys, non-positive `ExchangeRate`,
     negative/over-precise `TaxBase`, invalid `Analysis/Status`, 11-digit
     personal identity numbers on `Owner`, and `2711` import VAT lines.

**What the check blocks:** an account with no grouping for the year or a pair
not in the year's list; duplicate or empty master keys (`AccountID`,
`CustomerID`, `SupplierID`, `OwnerID`, `(AnalysisType, AnalysisID)`,
`JournalID`, overlapping/expired `TaxCode` periods); a line on an account,
customer, supplier, tax code or dimension the master files do not hold;
`CustomerID` / `SupplierID` together or on a non-subledger account; negative,
dual-sided, or >2-decimal amounts (including `TaxBase`), non-positive
`ExchangeRate`, or invalid `Analysis/Status`; invalid IBAN or official
ISO 3166-1 country / ISO 4217 currency codes; an 11-digit personal identity
number on an `Owner`; an unbalanced voucher, ledger, opening balance, or
closing balance; any GL account or customer/supplier `BalanceAccount`
rollforward mismatch; a duplicate `TransactionID` anywhere across journals or
duplicate `RecordID` on a voucher; and any identifier or text longer than its
XSD limit (refused, never truncated). **What it notes:** a year with no
published grouping list (2027 today: the list is year-versioned, and checking
2027 against 2026's would pass a retired post silently), negative equity under
the positive-equity post, `TaxInformation` on a VAT account line (`2700`,
`2710`, `2711`), subledger-to-GL control-account differences, a period that
disagrees with the date, and the derived result above.

**Owners, Excel workbook export, and saldobalanse PDF archiving (built 2026-11-29):**
`MasterFiles/Owners` is populated from the company's aksjeeierbok (period-end
shareholders with `OwnerID`, name, address, and corporate `RegistrationNumber`
only; natural-person `fnr` is strictly omitted to keep exports zero-PII),
validated against both v1.30 and v1.40 XSDs. Pure-Python OOXML workbook export
(`saft/xlsx_export.py`, formula-injection neutralized, 7 sheets) is included as
`regnskap_{year}.xlsx` inside `GET .../eksport/komplett` and downloadable
standalone via `GET .../eksport/excel`. Opening-balance imports (`POST
.../inngaende-balanse/csv` and `POST .../inngaende-balanse` with source
metadata) archive a clean A4 PDF copy of the imported saldobalanse as a bilag on
the posted `IB` voucher.

**Not exported yet:** `Assets`, `TaxDeclarationPeriod`, `ValueDate`. All
optional in the schema. `Header/Company/Contact` is mandatory and names the
person who produced the file.

**Tests.** The vendored XSDs (`Skatteetaten/saf-t` commit `10c8fd82a6ff`) and
Skatteetaten's example files live in `backend/tests/fixtures/saft/` (see its
README). The examples are validated first as a control; our output is validated
against both schemas with `lxml.etree.XMLSchema` and `xmllint`, from a
hand-built snapshot (`test_saft_export.py`, also checking every account in both
`STANDARD_ACCOUNTS` and `KNOWN_ACCOUNTS` against the published grouping list),
from real postings through the API (`test_saft_api.py`, `test_arsoppgjor_api.py`),
and through an independent zero-trust compliance verifier
(`test_saft_compliance.py`) that enforces all semantic rules, official ISO
3166-1/4217 code sets, namespace-aware `xs:key`/`xs:keyref` identity constraints
(which standard XSD 1.0 validators miss due to unprefixed XPaths in the OECD
schema), GL and subledger rollforwards, subledger-to-GL control tie-out,
VAT-to-GL `2700+2710+2711` reconciliation (ordinary, credit notes, reversals,
MVA adjustments, proportional VAT, customs `81`/`82`, border VAT `14`, and
reverse charge `86`/`87`), FX invoicing/revaluation, AS year-end closing,
historical VAT registration windows, empty non-VAT ENKs, and round-trip parsing
through `saft.reader` and `saft.voucher_import`. The examples are not compared
byte for byte: they are generated test data with fields Myntos does not hold,
so a diff would test the example and not the exporter.

**When Skatteetaten publishes the 2027 grouping list:** add the file to
`saft/codes/`, an entry to `codes.GROUPING_LISTS`, run
`test_every_seeded_account_is_grouped_under_a_published_post`, and if it fails,
correct the chart and write a migration for the 2027 rows. **Not one exactly
like `b7d40e2c9a15`:** that one inferred that a row holding the old seed's pair
was the seed's, because nothing let a person edit a grouping. Since the
kontoplan became editable that is false, and the new migration must also
require `account_grouping.chosen_at IS NULL`, which exists for exactly this.

## Reading another program's file (built 2026-10-12)

The other direction: a company moving to Myntos brings the SAF-T file its old
program writes, and the **opening balance** is read from it. Built for the farm
pilot, whose Tripletex files were the first ones read (docs/landbruk.md), and
general: every rule below is something that file did.

`POST /companies/{id}/inngaende-balanse/saft` (`KEY_PREVIEW`, `ledger:write`)
takes the XML or the ZIP and answers with the review the saldobalanse upload
gives, plus `accounts_to_add` and `parties_to_add`. The page adds those through
the ordinary kontoplan and party routes and reads the file again; posting is
the existing `POST …/inngaende-balanse`. Nothing is stored, the file included.

| Module | Does |
| --- | --- |
| `saft.reader` | Pure package (`types`, `archives`, `parser`). `read`: the header and the balances, and nothing after: parsing stops where `GeneralLedgerEntries` starts, so a year of vouchers costs nothing, and at most 64 MB is read before that. `read_entries`: the vouchers too, each `Transaction` built as a small tree, converted and dropped, at most 1 GB of XML and 300 000 lines; the file's own `NumberOfEntries` and `TotalDebit` are checked against what was read, so a download cut short is refused rather than read as a shorter year. Expat with every DTD refused, as `domain/bank/camt.py` does. Also parses structured `<Header><Company><BankAccount>` entries (`BankAccountNumber`/`IBANNumber`, `BankAccountName`, `GeneralLedgerAccountID`) into `SaftBalances.bank_account_details` (`SourceBankAccount`). A ZIP is opened (one XML, or part 1 of a genuinely split `_1_n` set with `1 <= part <= total <= 50`; for the vouchers, a file in several parts is refused, while non-split suffixes such as Conta's `_<orgnr>_<yyyymmddhhmmss>.xml`, `_1_1.xml`, and year/month ranges are never mistaken for split parts) |
| `saft.mapping` | Single source of truth for source-to-target account mapping across opening import, voucher import, server moves, and parallel-run comparisons: default four-digit resolution, statutory locks (`reskontro`, `mva`, `landbruk_dimensjon`), automatic multi-bank sub-account split proposals (`propose_bank_splits`), synchronous validation (`validate_account_mappings`), `SourceAccountSummary` building, and durable per-company `saft_account_mapping` persistence |
| `saft.opening_import` | What the balances become in these books, with findings |
| `saft.voucher_import` | The year's vouchers as vouchers of the `IMPORT` journal: the review, and the post |
| `saft.compare` | The old program's year so far against Myntos's, per account, party and VAT term |

**What it refuses outright:** another company's file (`saft_wrong_company`,
by organisasjonsnummer; nothing of it is shown), and a file that is neither the
company's first year in Myntos (its opening balances are read) nor the whole
year before it (its closing balances, with the income statement summed into
the result). Both readings of the farm's files give the same voucher.

**The decisions, each with its reason in the module:**

- **Account ids: the first four digits.** Tripletex's farm module writes
  NIBIO's department and product after them (`145120512`); the rest goes into
  the line's text, and several ids on one account stay separate lines.
- **New accounts take the file's grouping only when it is usable:** in the
  year's list, of a category the account's class can hold, and not an IFRS
  post. Tripletex grouped a driftskreditt as «Positiv egenkapital» and an ENK's
  cash deposit on «Avsatt utbytte - IFRS» (account 2055, post 2055); both get
  Myntos's default by number, with a `merknad`. A pair that passes every rule
  and is still wrong (NIBIO's 118x installations on post 1180
  «Investeringseiendommer») is the accountant's to see, which is why every
  difference between the file's grouping and Myntos's is reported.
- **The undisposed result goes on 2050**, and only when the file proves that is
  what the gap is: a first-year file whose own movements balance, or a
  year-before file whose gap equals its income statement. Tripletex leaves the
  year's result off equity in the next year's opening, so a file read straight
  does not balance.
- **Open items per party** only when the file's sub-ledger adds up to the
  account exactly; parties are matched by organisasjonsnummer, then name, and
  new ones keep the old program's number when it is free.
- **VAT accounts** (2700, 2710, anything the file groups as «Skyldig
  merverdiavgift») go on 2740, as the review already requires.
- **The company's own bank account** found in an account's text on another
  account than 1920 is a `merknad`, not a move. The merknad asks the person to
  mark that account as a bank account on `/kontoplan/` (this route stores
  nothing, so it cannot mark it itself), or to move the line to 1920 if the
  accountant prefers. It goes away once the account is marked.

**Checked against the real file.** `regnaskaps_tests/saft_pilot.py`
(gitignored, beside the file) reads the farm's 2026 and 2025 files through the
API, adds what they ask for, posts, exports Myntos's own 2026 file, validates it
against the 1.40 XSD and compares every account's and party's opening balance
with Tripletex's: no differences, from either file. `tests/test_saft_import.py`
is the same flow on a synthetic file in Tripletex's shape.

**Not read:** the documents behind any voucher, which are not in SAF-T. From
Tripletex they come over from its printout since 2026-10-22, below («The
documents behind the vouchers»). Earlier years' vouchers are read since
2026-10-13, below.

### The year so far, and the parallel run (built 2026-10-12)

A company that moves in October needs January to September in Myntos, and one
that books in both programs for a while (the farm pilot's parallel run) needs
that and a way to see whether the two agree. Both read the same file, uploaded
with every call and kept by nobody (`api/v1/saft_import.py`):

| Route | Key | Does |
| --- | --- | --- |
| `POST …/saft/bilag/kontroll` | `KEY_PREVIEW`, `ledger:write` | What the import would post, per month, with `accounts_to_add`, `parties_to_add` and findings |
| `POST …/saft/bilag` | `key_post`, `ledger:write` | Posts it, all or nothing, into the `IMPORT` journal |
| `POST …/saft/sammenligning` | `KEY_READ`, `ledger:read` | The file's year so far against Myntos's books |

The page is `/tidligere-program/`.

**The import's decisions** (`saft.voucher_import`, each with its reason there):

- **The opening balance first, and nothing else in the period.** Any posted
  voucher outside `IB` and `IMPORT` between 1 January and `til` is
  `bilag_i_perioden`: the same trade would be booked twice. Once a parallel
  run has started, the import cannot run over it, which is the point; the
  comparison takes over.
- **One voucher per date.** Tripletex adds a payment to the invoice's voucher,
  each line dated by `ValueDate`. Split by date when every date balances on its
  own (the farm's 467 vouchers became 596, all balanced); taken whole on
  `GLPostingDate` otherwise.
- **The old program's numbers:** `2026-240`, and `2026-1-0109` for a later
  date. Unique in the journal, so a second import skips what is there.
  `SourceDocumentID` points at the old archive («Tripletex bilag 240-2026»).
- **Accounts** as the opening balance placed them: the first four digits, unless
  the standing `IB` voucher moved that file account (its lines' text starts with
  the file's id), as when the accountant has the driftskreditt put on 1920.
  270x goes on 2700 and 271x on 2710, because Myntos's MVA page and settlement
  read those two (Tripletex keeps 15 % input VAT on 2711).
- **VAT copied, not recomputed:** code (the file's `StandardTaxCode`), rate,
  basis and both amounts. `UTTAK-`, `TAP-`, `JUST-` and `TILB-` codes become
  the melding's spesifikasjon; `-K` compensation codes are refused.
- **Fiken's VAT is read as Fiken meant it** (`vat_as_kept`), because Fiken's
  files write it in a way that, read literally, is wrong on every line. Found
  2026-10-28 by running the first Fiken customer's complete export (ten years)
  through a scratch copy with his permission:
  - **A reverse charge is two entries** of code 86 on the cost line, the VAT as
    debit (the deduction) and as credit (what is owed). Read as written that
    nets to nothing. It becomes the one entry Myntos and Skatteetaten's
    examples use, on the purchase's side, and the melding makes both the output
    line and the deduction (`omvendt_avgift_samlet`). This was what stopped
    that customer's import (`flere_mva_koder`, 2026-10-27), not several codes.
  - **The VAT is always a debit**, a sale's too. Read as written, a sale is a
    deduction. An ordinary code's VAT is put on its line's side, so a sale is
    owed and a kreditnota takes it back (`mva_paa_linjens_side`). This is only
    done where the VAT is the code's rate of the line's amount to the øre: a
    code written on the customer's line instead of the sale's would otherwise
    become a deduction. A code with a spesifikasjon is left alone, because its
    direction is the spesifikasjon's.
  - **The base is always 0.00.** A lone code's base becomes the line's amount
    where the VAT is the rate of it (`mva_grunnlag_fra_linjen`). At 0 % that
    always holds, so code 5 and 6 sales get their base too.

  **The comparison could not see any of this.** It reads the file through the
  same function, and before the function existed it read it as wrongly as the
  import posted it, so it said `stemmer` on books whose melding was off by
  tens of thousands a term. The check that caught it was the MVA page's
  reconciliation of the melding against 2700 and 2710. After the fix all 44
  of that export's terms with VAT reconcile to 0.00, including one where
  kreditnotaer outweighed sales and the output VAT is negative, as Fiken
  settled it. Tripletex writes none of this, and the Reime Gard pilot is
  unchanged.
- **A line with several codes becomes a line per code** (`vat_parts`), on the
  same account, party and dimensions, each with its code's base as its amount
  and its `TaxInformation` as the file has it; what the bases leave of the
  line goes with the largest. SAF-T allows any number of `TaxInformation` on a
  line; Myntos keeps one code on a line (`mva_koder_delt`). The balances stay
  the file's and so does every VAT figure, code by code, which is how the
  comparison reads the file. When the bases add up to more than the line
  (beyond an øre per code) it is still refused (`flere_mva_koder`): then the
  codes are not parts of the line, and which part is which is not in the file.
- **The old program's settlements stay settlements.** A voucher of VAT accounts
  against 2740 with only rounding beside it gets the settlement's voucher type
  (`mva_avregning`), and `ledger.service.not_a_settlement()` leaves it out of
  the year's VAT figures and the MVA page's reconciliation as it does Myntos's
  own. Without it every term the old program filed would reconcile to nothing.
  The rounding allowed is under a krone for each VAT line settled, not a krone
  in all: the old melding took each post in whole kroner, and Fiken settled a
  term with input VAT of 223.50 and 70.93 as 223 and 70, with 1.43 on 7740.
  Under the old one-krone limit that voucher counted as the term's VAT, because
  it was dated on the term's last day, and the whole payable amount showed up
  as a difference.
- **Not in the register**, which lists what was registered in Myntos and cannot
  read another program's voucher back as a category; the register refuses to
  reverse one (`cannot_reverse_here`). It counts everywhere else.

**The comparison** (`saft.compare`) compares *movements* from 1 January to the
file's last voucher (or `til`), the opening balance left out of both sides, so
the decisions made there (VAT on 2740, the result on 2050, the bank on 1920) are
not differences. All VAT accounts are one row, because each program settles a
term into 2740 only when it files it; whether the VAT agrees is compared per
term and code instead. Parties are compared on 1500 and 2400 only, since the
register names the party on the cost line too. Each differing account says in
which months it parts.

**Checked against the real file.** `saft_pilot.py` takes the farm's 2026 file
through all of it: opening balance, 61 accounts and 62 parties added, 596
vouchers posted, a second read finding nothing new, the comparison finding no
difference in 93 accounts, 81 parties and 5 terms, each term's melding in Myntos
equal to the settlement Tripletex posted when it filed it (terms 1-4), Myntos's
own 2026 file valid against the 1.40 XSD, and every closing balance per account
and party equal to the opening plus Tripletex's movement.
`tests/test_saft_voucher_import.py` is the same on a synthetic file.

**The PDFs** are not in SAF-T; Tripletex's come over from its printout (below,
«The documents behind the vouchers»). The terms the old program filed are
marked «Sendt fra et annet program» on the MVA page since 2026-10-15, proposed
from the imported `mva_avregning` vouchers and then refused a check and a
submission ([mva.md](mva.md) «Filed elsewhere»).

## The books brought over, on the server (built 2026-10-13)

The farm pilot's farmer uploaded his Tripletex files himself and wrote back
that the accounts had come over and he could not tell whether the vouchers had,
and could find no overview of the payments. Three things were wrong, and this
is what each became:

- **Earlier years were refused.** The vouchers could only be read for the
  company's first year in Myntos, and the files he had were the years before
  it as well. Now every file comes over: `saft.move` takes one file per year,
  the years in a row and only the last unfinished, posts the opening balance
  from the earliest file's opening balances and every year's vouchers, and
  opens the years before Myntos's first one to take them
  (`ledger.service.open_earlier_years`). There is no floor on how far back.
  The seeded VAT rates move back to the earliest opened year for all 0 % codes
  and to `max(first, 2022)` for positive standard codes (Norway's current 25 /
  15 / 12 / 11.11 % rates have applied continuously since 2022-01-01). For
  pre-2022 years, positive rates move back only for codes whose every line in
  the files had today's rate: the low rate was 6 % for much of 2020-2021, and a
  rate nobody proved is not claimed. A pre-2022 positive code without proof has
  no rate, and a new entry with it there is refused (`tax_rate_not_found`, 422),
  while `GET .../manuelt-bilag` filters usable codes by active rate so reading
  or posting VAT-free vouchers never fails.
- **It was slow, and the page had to stay open.** The page uploaded the file to
  read it, added 120 accounts and parties one request at a time, uploaded it
  again to read it again, and a third time to post; the avdelinger a farm file
  needs had no button at all, so its import stopped at `dimensjoner_mangler`.
  Now the files are uploaded once (`saft_import`, `saft_import_file`) and read
  and posted on the server (`saft.jobs`, see ARCHITECTURE.md § Work done after
  the answer): accounts, parties and dimension values are added by the post
  itself, in the same transaction as the vouchers. The review is that posting,
  rolled back, so the two cannot disagree; the post runs it again on the books
  as they then are, and posts nothing if they changed (`review_changed`).
- **Imported vouchers were nowhere to be seen.** The register lists payments
  registered in Myntos, and the overview's «Siste bevegelser» is the register.
  `/bilag/` (`GET …/bilag`, `domain/ledger/vouchers.py`) lists every voucher of
  every journal, and narrowed to an account carries its balance: 1920 is the
  bank's ins and outs.

| Route | Key | Does |
| --- | --- | --- |
| `POST …/saft/innlesing` | `KEY_PREVIEW`, `ledger:write` (`ledger:read` with `sammenlign=true`) | Upload one file per year, or a ZIP with them (Fiken's complete export), 2 GB in all; or one to compare; 202, read in the background |
| `GET …/saft/innlesing`, `GET …/saft/innlesing/{import_id}` | `KEY_READ` | The imports, their progress, the review (including `source_accounts`, `account_mappings`, `unused_source_accounts`), the result |
| `PUT …/saft/innlesing/{import_id}/kontokobling` | `KEY_PREVIEW`, `ledger:write` | Validate and replace staged source-to-target account mappings on a `ready` import without re-uploading files; 202, refreshes review in the background |
| `POST …/saft/innlesing/{import_id}/foring` | `key_post`, `ledger:write` (+ `ledger:chart` when accounts are added) | Post it, all or nothing (and persist confirmed mappings to `saft_account_mapping`); 202 |
| `DELETE …/saft/innlesing/{import_id}` | `key_write` | Throw away one not posted |
| `GET …/saft/dokumenter`, `GET …/saft/dokumenter/{document_id}` | `KEY_READ`, `ledger:read` | The documents kept from an old program's complete export, by path with `sok`; one as a download |

The upload is a preview for a key: it changes nothing in the books, and holding
a 2 GB upload for approval would not fit the approval's 30 MB anyway. The post
that waits for approval is a request with no body.

**The opening balance.** Posted from the earliest file when none stands; kept
when one stands for that year (the person may have checked it line by line);
**replaced** when one stands for a later year, reversed and posted anew in one
step, or that year's balance would count twice, once from the postings and
once from the voucher. An account the person had moved in the replaced one
(the driftskreditt onto 1920) is moved in the new one too, read off its lines'
text the way the vouchers already follow it.

**Year-end of an imported year.** A complete earlier year comes over open, and
`closing.plan_closing` takes the tax cost and disposition its file carries as
booked: Tripletex's own year-end vouchers stand, and Myntos disposes only what
is left (`avsluttet_i_tidligere_program`). They used to be refused as
`allerede_disponert`, which would have kept such a year, and every later one,
open for good.

**The bank where the files say it is** (2026-10-15). An account whose text
carries one of the files' own bank account numbers (the header's
`BankAccount`), other than 1920 and 1900, is marked as a bank account
(`account.is_bank_account`, migration `f3a9c6e2b814`) with the `merknad`
`bankkonto_merket`; without `ledger:chart` it is the `merknad`
`bankkonto_utenfor_1920` asking an administrator to do it. The farm's only bank
account is a driftskreditt Tripletex keeps on 2390, and the overview, which
counted money only on 1920 and 1900, read «Inn i år 0,00» for a year of bank
lines. Marking moves nothing (the vouchers stay where Tripletex put them, and
new payments still go to 1920) and is undone on `/kontoplan/`. A flag on the
ledger account rather than a link from `company_bank_account`, because that
table is where invoices are paid to and no import or key may add to it
(agents-and-api.md rule 5). Not yet changed: the bank reconciliation matches a
statement against vouchers on 1920 only, so a camt.053 for the driftskreditt
finds no candidates among the vouchers on 2390.

**The single-file routes stay** (`…/inngaende-balanse/saft`, `…/saft/bilag`,
`…/saft/sammenligning`): an agent may want an answer in the same call, and
`/api/v1` is additive. They still bring only the first year.

**Checked against:** `tests/test_saft_innlesing.py`, an earlier year with a
sale and Tripletex's year-end and the running year cut at February, brought
over in one go, closed, compared, and listed. Not yet run on the farm's real
files: `regnaskaps_tests/saft_pilot.py` drives the single-file routes and needs
a variant for the import.

### Fiken's complete export, and files kept outside the database (built 2026-10-27)

The first person to try Myntos from Fiken uploaded «regnskapet mitt fra Fiken»,
350 MB, and was told it was over the limit of 201 MB; another company of theirs
was nearly 600 MB. That was almost certainly Fiken's complete export
(`fiken-komplett-<firma>.zip`, «Excel og SAF-T i en ZIP-fil» for every year,
beside every document in the books), and the reader would have refused it for
its contents too: more than one XML. Three things changed.

- **A ZIP is opened for every SAF-T file in it** (`saft/intake.py`,
  `reader.saft_members`): each `.xml` whose document element is `AuditFile`,
  found by content because Fiken publishes neither its folders nor its file
  names, and an EHF invoice is XML too. Each becomes a file of the import, one
  per year. A file in parts is refused here as the reader refuses it.
- **Those are kept in a store of their own** (`storage/working.py`: a
  second R2 bucket, `R2_WORKING_BUCKET`, EU jurisdiction), as gzip-compressed
  XML, written in 16 MB parts and parsed as it downloads
  (`reader.read_entries_xml`). A ZIP with more in it than its SAF-T files is
  kept there whole as well, for its documents (below). The database column the files were in (`saft_import_file.content`) is read for
  rows from before and goes in a later migration. Deleted once posted, thrown
  away, or 14 days after the upload; `jobs.sweep`, from the daily loop in
  `main.py`, deletes whatever no row points at, and the bucket's lifecycle
  rule is the backstop.
- **2 GB on this route only**, read by the route itself after the membership
  check (FastAPI would otherwise spool it for anybody first), and named «2 GB»
  in the 413. The one-file routes and the printouts keep 200 MB.

**Wrong files are told what they are.** Before anything is kept, an upload
that is not a SAF-T file is refused with what it is instead
(`reader.refuse_unless_saft`, `reader.without_saft`): a printout
(`printout_not_saft`, «goes under «Vedlegg fra Tripletex»»), a camt bank
statement, an EHF invoice, a spreadsheet, a ZIP of documents with no SAF-T
file (with Fiken's own names for what does have them). A SAF-T file sent to the
printout route answers `saft_not_printout`. The one-file routes name the years
in a ZIP with several instead of «nøyaktig én». The page sorts files before
any of this (`lib/uploadkind.ts`): a printout dropped on the SAF-T box moves
to «Vedlegg fra Tripletex», a SAF-T file the other way, and a file whose
header (or name, for Fiken's export) names another program than the one chosen
changes the choice, as an import read since does.

**What did not change: one year is at most 300 000 voucher lines.** Measured
through the routes on SQLite, 30 000 lines (10 000 vouchers) took 16.5 s to
read and review and 17.3 s to post, with the process 355 MB larger at its
peak. The review is the posting rolled back, so a year is posted twice, all of
it in memory and in one transaction: 300 000 lines is about three minutes and
3.5 GB each time, and a million would want the move to post in batches, which
it does not. A year past the line cap is refused with «Ta ut SAF-T-filen for
en kortere periode», which Fiken can do (`saft-<firma>.xml` for a chosen
period).

### The documents in the complete export, kept on no voucher (built 2026-10-27)

The first version told the person to keep the export themselves, five years,
and they asked why Myntos did not. Fiken publishes the export's file names but
not how a PDF in it is tied to a voucher: its «Postering» is the voucher and
its «Vedlegg»/«bilagsnummer» the attachment, and only a real export will say
which of them a file or folder name carries. The bilag archive is append-only,
so a document put on the wrong voucher is there for good, under a voucher an
auditor then believes it documents. So the documents are **kept, but on no
voucher** (`saft/archive.py`, table `imported_document`):

- **The ZIP is kept whole** beside the SAF-T files taken out of it
  (`saft_import_file.kind` `export`, `intake._keep_saft`), when it holds
  anything else (`archive.has_documents`; what an operating system leaves,
  `__MACOSX/`, `.DS_Store`, is not a document). Not for a comparison.
- **The review counts them** (`review.archives`): files, bytes, the export's
  folders, and what will not be kept and why (locked with a password, over
  100 MB, past 50 000 files or 8 GB unpacked). Read from the ZIP's central
  directory alone, after `move.apply` has checked the SAF-T files are this
  company's, so another company's export never gets this far. The ZIP is read
  from R2 in 8 MB ranges (`WorkingStore.open_seekable`): the box's `/tmp` is
  tmpfs, so spooling 600 MB there is spooling it to memory.
- **On the yes, after the books**, every file is copied into the document
  store (`DocumentStorage.save`, the bilag bucket) with its path in the
  export, its SHA-256 and the type its bytes are (`sniff_content_type`, else
  XML by its start, else `application/octet-stream`; never by the name, since
  it is served back with that type). A path is text: UTF-8 when the ZIP wrote
  it as such without saying so, `\` as `/`, no `..`, printable characters only.
- **Kept once.** The same path with the same bytes is skipped, so sending an
  export twice adds nothing, and a second post after a stop carries on.
- **The books are not posted twice.** `posted_at` and `result` are set in the
  books' own transaction, so a restart while the documents are copied resumes
  with the documents (`jobs.post`). A store that stops answering leaves the
  import `posted` with `error_code` `documents_not_kept`, the rows kept so far
  committed and the files kept; posting it again keeps the rest.
- **Books already brought over** can have their export's documents kept:
  uploaded again, the review has nothing to post and the archives, and the
  post (`jobs.postable`) keeps the documents alone. A `feil` stops it, as it
  would the books.
- **Found, not filed.** `GET …/saft/dokumenter` lists them by path, with a
  substring search on it; `GET …/saft/dokumenter/{document_id}` downloads one
  as an attachment, whatever it is. No route deletes one. They go with the
  company at the purge (`closure._stored_keys`).

**Not built: matching them to the vouchers.** Once a real export has shown how
Fiken names them, the rows here carry the path and the bytes, so the documents
can be put on their vouchers from the store with nothing uploaded again.

## The documents behind the vouchers, from Tripletex's printout (built 2026-10-22)

The farm pilot asked Tripletex for the original attachments as a ZIP and was
told there is no such export; Tripletex's help article «Hvordan laster jeg ned
regnskapsdataene mine?» prints them instead: «Bilag → Bilagsoversikt», choose
the period, tick the box in the «Dato» column, «Skriv ut valgte bilag», and
download the PDF. In it every voucher starts with a page Tripletex draws itself
(«Bilag nummer 240-2026» twice, «Firma», «Org.nr.», the voucher's date and its
posting lines under «Konteringssammendrag»), and its attachments follow until
the next such page: a supplier's PDF as its pages, a scan as an image, an EHF
as Tripletex's rendering of it. The pilot's September was 110 pages, 16 MB, 51
vouchers, 34 of them with attachments.

| Module | Does |
| --- | --- |
| `saft.printout` | Pure. Finds the cover pages (header and «Konteringssammendrag»), the pages after each, the org.nr., date and debit total on each cover, and cuts each voucher with attachments into a PDF of its pages, cover first. pypdf, as every PDF from outside |
| `saft.documents` | Finds each printed voucher's vouchers in Myntos and makes the plan; puts the documents in the bilag archive (`bilag_service.attach_document`) |
| `saft.jobs` | `read_documents`, `post_documents`: the same background work, states and resume as the SAF-T import, on the same `saft_import` table with `purpose` `vedlegg` (no migration) |

| Route | Key | Does |
| --- | --- | --- |
| `POST …/saft/vedlegg` | `KEY_PREVIEW`, `ledger:write` | Upload one or more printouts (24 at most, 200 MB for the request, the SAF-T upload's limit in `main._SAFT_UPLOAD_PATHS`); 202, read in the background |
| `GET …/saft/vedlegg`, `GET …/saft/vedlegg/{import_id}` | `KEY_READ` | The uploads, the review, the result |
| `POST …/saft/vedlegg/{import_id}/arkivering` | `key_post`, `ledger:write` | Put the documents in the archive; 202 |
| `DELETE …/saft/vedlegg/{import_id}` | `key_write` | Throw an upload away before archiving |

The SAF-T routes see only SAF-T uploads and these only printouts
(`jobs.get(…, purposes=…)`), so neither can read, post or throw away the
other's. The page is the card «Vedlegg fra Tripletex» on `/tidligere-program/`,
shown when «Tripletex» is chosen under «Programmet du kommer fra»
(`lib/programs.ts`: chosen already from the Tripletex move guide's
`?fra=tripletex`, from an upload of printouts, or from the SoftwareCompanyName
of SAF-T files already read). The documents show on `/bilag/` (`documents` on
each voucher of `GET …/bilag`), since an imported voucher is not in the
register, and `med_dokument=true` lists only the vouchers that have one: the
pilot's 48 documents went in on the first try, and were reported missing,
because a year of 596 vouchers listed from January put September on the fifth
page (2026-10-22). «Se bilagene med dokument» after archiving opens that list.

**The decisions, each with its reason in the module:**

- **Matched by the number the import kept, never by what the document says.**
  `voucher_import._document` wrote «Tripletex bilag 240-2026» as every imported
  voucher's `SourceDocumentID`; the printout heads the voucher with the same
  number. The lookup is that key in the company's `IMPORT` journal, posted and
  not a reversal. A printed voucher Myntos does not have is reported
  (`bilag_finnes_ikke`) and left out, never placed by reading the invoice.
- **Two checks beside the number.** Every cover's «Org.nr.» must be the
  company's (`printout_wrong_company`, the whole file refused, like another
  company's SAF-T file), and the cover's debit total is compared with the
  books' (`belop_avviker`, a note: the voucher was changed in Tripletex after
  the SAF-T file was taken, and the document still belongs to the number).
  The pilot's September: all 51 numbers found among the vouchers brought
  over, all 51 totals equal.
- **Cover included.** The voucher's PDF is its pages as printed, Tripletex's
  own page first: it is the old program's record of the posting and of who
  booked it, and an auditor holding the attachment wants it beside it. Pages
  are copied, never redrawn.
- **Only vouchers with attachments.** One printed alone is Tripletex's page of
  posting lines Myntos already holds; in the archive it would look like
  documentation and be none (`uten_vedlegg`). 17 of the pilot's 51.
- **Every part of a split voucher.** The import splits a Tripletex voucher by
  date (`2026-246`, `2026-246-1010`); each part gets the document, because each
  is a voucher an auditor may open alone. 10 of the pilot's 34, so its 34
  vouchers with attachments are 48 documents.
- **Nothing twice, by digest.** pypdf cuts the same pages into the same bytes
  every time (no file id, no date), so a document already on a voucher is
  recognised by its SHA-256 and skipped, and uploading a month again is
  harmless. One trap, found on the real file: reading a page's text changes
  pypdf's objects for it, and a page cut after that is other bytes than the
  same page cut fresh, so `read` cuts from a second reader.
- **The review is the plan, not the post rolled back.** The archive cannot
  roll back, so `documents.plan` writes nothing and runs for the review and
  again for the post; the post goes ahead only while the (voucher, digest)
  pairs are the ones the review showed, else `review_changed`. Each document is
  cut again file by file at the post and refused if its digest changed, so a
  year of documents is never held in memory between the two.
- **Not read: a cover running onto a second page.** Handled when the same
  header continues before any attachment, but not seen in a real printout yet
  (the pilot's longest cover, 25 lines, fit on one). January's printout, with
  the opening of the year, is the one to check against.

**Checked against:** `tests/test_saft_vedlegg.py`, a hand-written printout in
the pilot's shape (a scan as a page with no text, the amounts' no-break spaces,
«Sum debet» printed and not) against two years brought over: the documents on
the right vouchers and both parts of a split one, the downloaded file the
cover and its two pages with the digest the review gave, the same printout
again finding nothing new, another company's refused, the post stopped by a
document attached in between. And the real thing:
`regnaskaps_tests/vedlegg_pilot.py` (gitignored, beside `saft_pilot.py`) brings
the pilot's 2025 and 2026 SAF-T files over through the server import (724
vouchers), uploads its real September printout and archives it: 51 vouchers
read, every number found and every debit total equal, 48 documents on the 48
vouchers the review named, each with as many pages as the printout gave it, and
the same printout uploaded again finding nothing new. Reading the 110 pages
takes 1.3 s and cutting the 34 documents 0.4 s.

**Not done:** another program's printout (Fiken, PowerOffice and Conta each
have their own export of the documents; none has been seen), and the
documents of vouchers posted in Myntos from a bank line or a manual entry,
which have their own upload.

## Dimensions: the file's analysis, both ways (built 2026-10-15)

A line's `Analysis` is a dimension in Myntos (`domain/ledger/dimensions.py`,
`TransactionLineAnalysis`): an avdeling, a prosjekt, a farm's driftsgren. The
`AnalysisType` is the dimension's code (Myntos's own are `AVDELING`,
`PROSJEKT`, `DRIFTSGR`, `PRODUKT`, nine characters at most, which is what
`SAFcodeType` allows) and the `AnalysisID` the value's.

**Out.** `saft.service` writes every dimension's values in the
`AnalysisTypeTable`, with `Status` `Active` or `Closed` (switched off, the
value or its whole dimension; after `AnalysisIDDescription`, where the
schema's sequence puts it, since Myntos keeps no `StartDate`), and each line's
allocation as `Analysis` with `DebitAnalysisAmount` or `CreditAnalysisAmount`
on the line's side, for the line's whole amount. Only the category's income or
cost line carries it, never the bank or VAT lines. Validated against both XSDs
in `tests/test_dimensions_api.py`.

**In.** `saft.reader` reads the `AnalysisTypeTable` and each line's
`Analysis`. `saft.voucher_import` keeps a line's analysis when the file's name
for the type is one Myntos knows (`driftsgrener.kind_of`: «Avdeling»,
«Prosjekt», «Driftsgren», «Produkt», English too), and leaves the rest with a
note (`dimensjoner_utelatt`): Tripletex's `B` «Bilagsart» repeats the voucher
type, and its `E` «Ansatte» names employees, which a second program has no
business copying. A value the company lacks blocks the one-file route
(`dimensjoner_mangler`, listed in `dimensions_to_add`), because a posted line
cannot be given a dimension afterwards; the server import adds them itself in
the same transaction, if the person may set up dimensions (`ledger:chart`,
else `dimensjoner_krever_administrator`). Each line gets the value for its
whole amount: Tripletex writes `DebitAnalysisAmount` on credit lines too, so
the file's own amount says nothing the line does not.

**A farm's account id.** In books with the farming add-on, a six- or nine-digit
Tripletex id (`402020`, `145120512`) whose fifth and sixth digits are a NIBIO
department gives the line that avdeling, and the last three a «Produkt» named
from the account's parenthesis («Kyr tilført i året»). The line's own
`Analysis` wins where the two disagree: in the pilot's file they do on about a
hundred balance lines and on two result lines in 2025, and the line is what
Tripletex reported on. Outside the add-on six digits stay only a sub-account.
The opening balance carries no dimension: it touches no income or cost
account, which is all the result per value reads.

**Checked against:** `tests/test_dimensions_api.py` and the dimension tests in
`tests/test_saft_voucher_import.py` (a line's «Avdeling» kept, «Bilagsart» and
«Ansatte» dropped; a farm's account id; six digits outside the add-on), and
the farm's real 2026 file through `regnaskaps_tests/saft_pilot.py`
(2026-10-15): eight values added (three avdelinger, five products), the
comparison and every VAT term still equal to Tripletex's, the result per
avdeling adding up to the year's, and Myntos's file valid against the XSD.

## The kontoplan is editable (built 2026-10-09)

`domain/ledger/kontoplan.py`, `/kontoplan/`, routes under
`/companies/{id}/kontoplan` (reading needs `ledger:read`, every change
`ledger:chart`, held by owners and admins: see `domain/identity/access.py`).

- **Accounts** are four-digit NS 4102 numbers in classes 1-8; the type follows
  from the class and may only be one the class can hold. The number never
  changes. An account with postings, an opening balance or a party settling
  against it is never deleted, only deactivated, which hides it from new
  entries and nothing else. The accounts the code refers to by number (1900,
  1920, 1500, 2400, 2700, 2710, 2740, 2050) cannot be deactivated at all.
- **Groupings** are chosen from the published list per year
  (`codes.grouping_entries`), and a pair not in it is refused, so the export
  check keeps passing. A year with no list yet takes its choices from the
  nearest published one (`codes.latest_published_year`); the check still marks
  that year as unchecked.
- **A closed year's grouping is refused** (409 `closed_financial_year`). Its
  næringsspesifikasjon has been filed from those groupings, and a SAF-T file for
  the year that disagreed with the filing would have nothing in it to say why.
  Correcting a filed mapping starts with reopening the year, which is the
  explicit step. Myntos does not record the skattemelding itself, so "closed"
  stands in for "filed".
- **A new account** is grouped for every open year, by the person's choice or by
  `kontoplan.default_grouping` (the seed's pair; the list's post with the same
  number; the seeded neighbour in the same NS 4102 group; the nearest post
  below; never a petroleum, group or reinvoicing post). Closed years get
  nothing, and the export leaves an account created after a year's end, with no
  grouping and no balance in it, out of that year's file.
- **Who chose** is `chosen_at`/`chosen_by_user_id`. A chosen pair carries forward
  when the next year opens; an unchosen seeded account takes the seed's current
  pair, which is how a corrected seed reaches the next year.

The cash-flow register may book a category to another active account of the
**same type** (`account_number` on the entry), which is how an added account is
used; a type mismatch, a locked account or a deactivated one is refused.

## Multi-program import & auto-detection (built 2026-11-30)

Every Norwegian accounting program exports SAF-T Financial, and several also
offer program-specific dumps, Nordic SIE4, Norwegian GBAT10, or spreadsheet
exports. Myntos now supports importing all of these through the same
preview-then-post pipeline (`saft.move` / `saft.jobs`), converting every
non-SAF-T ledger export into canonical `SaftEntries` objects so all balance,
account, party, VAT, and immutability invariants apply identically.

| Module | Does |
| --- | --- |
| `saft.xlsx_reader` | Zero-dependency, DTD-safe Expat OOXML `.xlsx` reader (`read_xlsx`, `read_xlsx_sheet_names`, `is_xlsx`); handles `sharedStrings.xml`, inline strings, Excel serial dates (1900 & 1904 systems), and zip-bomb caps |
| `saft.formats.common` | Canonical registry of 18 accounting programs (`PROGRAMS`, `identify_program`), CP1252/UTF-8 decoding, CSV delimiter sniffing, Norwegian/international amount & date parsing, VAT code normalization |
| `saft.formats.tripletex_csv` | Parses Tripletex `Årsregnskap (YYYY) - Åpent.zip` (and loose `Kontospesifikasjon` + `Bilagsoversikt` + `Saldobalanse` CSVs uploaded together and auto-bundled into a ZIP), cross-joining voucher headers, parties, dimensions, VAT codes, and opening/closing balances |
| `saft.formats.sie4` | Parses Nordic SIE types 1-4 (`.se`/`.si`, CP437/PC8 and UTF-8): `#ORGNR`, `#RAR`, `#KONTO`, `#IB`/`#UB`, `#DIM`/`#OBJEKT`, `#VER`/`#TRANS`/`#RTRANS` (skips `#BTRANS`) |
| `saft.formats.gbat10` | Parses Norwegian `GBAT10` voucher batches (multi-year splitting, parties, dimensions, VAT) |
| `saft.formats.journal_tabular` | Parses Hovedbok/General Ledger CSV and `.xlsx` exports from PowerOffice Go, Fiken (with companion `Saldobalanse` sheet), Conta, Visma, Uni/DNB/SB1, 24SevenOffice, Duett, Xledger, Luca, Systima, Xero, QuickBooks, and generic layouts |
| `saft.detect` & `api.v1.import_detect` | Pure content-based auto-detector across 19 `export_type` values and 9 `target_route` values, exposed via `POST /companies/{id}/import/gjenkjenn` (`KEY_PREVIEW`, auth-first) and `GET /companies/{id}/import/formater` (`KEY_READ`) |

**SAF-T & migration upgrades:**
- **1-level nested SAF-T ZIP extraction** (`saft.reader.nested_saft_members`)
  handles Visma eAccounting complete exports that wrap each year's SAF-T XML
  inside an inner `.zip`.
- **Software identification** (`SaftBalances.software_id` from
  `Header/SoftwareID`) distinguishes platforms that share a vendor name (Visma
  eAccounting vs Business/Global/Net; Uni Economy vs DNB vs SpareBank 1).
- **Multi-journal colliding `TransactionID` disambiguation**
  (`saft.voucher_import`): only when two `<Journal>` blocks share the same
  `(period_year, transaction_id)` are voucher numbers prefixed with
  `JournalID` (`2025-K-1`, `2025-L-1`); non-colliding exports (Tripletex, Fiken)
  keep `2026-240`.
- **Zero-padded `StandardTaxCode` & 5-digit leading-zero accounts** (`"03"` →
  `"3"`, `"01920"` → `"1920"`).
- **Excel `.xlsx` + banner-row skipping** added to `saldobalanse`, `parter-csv`,
  and `produkter-csv`, plus `Bilag-240-2026.pdf` and date-split voucher matching
  in `bilag-zip`.
- **Hardened `bilag-zip` voucher matching & EHF XML archiving (2026-12-14):**
  Because `bilag_attachment` is append-only (bokføringsloven § 13), `_match_vouchers`
  in `domain/skatt_ekstra/migrering/` resolves structured voucher paths first
  (Fiken's `bilag/<year>/<nr>-...`, `bilag/<year>/<nr>/...`, and Myntos dumps
  `bilag/<year>/<tx_id>_...` — authoritative per year, never falling through when
  a voucher is missing), never matches filenames inside non-voucher folders
  (`lønnsslipp/`, `ehf/`, `innboks/`, `bank/`, `mva/`, `skatt/`, etc.), strips
  full ISO and European calendar dates before filename matching, enforces strict
  non-alphanumeric token boundaries (so `Invoice_NO2023-13325.pdf` cannot match
  `2023-13`), requires explicit voucher context for `YYYY-MM`-shaped IDs (`01`–`12`),
  and drops unlabeled number guessing (`_ANY_NUM_RE`). Files already stored in
  `ImportedDocument` without a voucher link (e.g. from an earlier Fiken SAF-T
  complete export) still attach onto their matched vouchers cleanly, while original
  EHF/UBL XML documents (`Invoice`, `CreditNote`, `StandardBusinessDocument`,
  `Reminder`, DTD-safe) are archived byte-for-byte in `ImportedDocument` instead
  of being refused as unsupported.
- **`POST /companies/{id}/saft/innlesing`** accepts optional `fra_aar` (start
  year `1900–2100`, skipping earlier years during both SAF-T intake via
  `<Header>` sniffing and `move.order_files` for multi-year dumps/tabular
  exports, persisted on `saft_import.fra_aar`), `til`, `format` (`auto`,
  `saft`, `tripletex_csv`, `sie4`, `gbat10`, `journal_csv`, `journal_xlsx`),
  and `program` fields alongside up to 200 uploaded files and **100 years** per
  import (`move.MAX_FILES = 100`, `_MAX_NESTED_ZIPS = 100`,
  `_MAX_SNIFF_MEMBERS = 100`), bounded by a cumulative **`1 000 000`-line**
  transaction budget (`move.MAX_TOTAL_LINES = 1_000_000`). **Year-by-year
  streaming (2026-12-17):** `saft/jobs/ledger_worker.py` inspects stored SAF-T
  XML files with header-only `reader.read_balances_xml`, then `saft/move/`
  streams each year's vouchers on demand via `SourceFile.load()`, adds missing
  accounts/parties/dimensions per year, flushes and expunges posted
  `Transaction`/`TransactionLine`/`TransactionLineAnalysis` ORM rows in
  `voucher_import/poster.py`, discards the year's parsed objects before loading
  the next year, and extends proven pre-2022 VAT rates afterward via
  `ledger_service.extend_observed_tax_rates` — keeping memory flat across
  multi-decade imports while preserving one atomic database transaction. When
  `fra_aar` filters SAF-T members in a ZIP, `export_archive.has_documents`
  still receives all SAF-T members so skipped annual XMLs are never mistaken
  for archive documents, and `regnskap_dump` resets P&L classes `3–8` to zero
  per year so imports starting at a later `fra_aar` open cleanly.
- **Pre-import account mapping & multi-bank sub-account auto-splitting (built 2026-12-17):**
  Programs such as Fiken export multiple bank accounts under the same four-digit
  NS 4102 prefix with colon suffixes (`1920:01` Nordea, `1920:02` DNB).
  Truncating unconditionally to four digits silently collapsed every bank onto
  `1920` and turned inter-bank transfers into self-canceling `1920 ↔ 1920`
  postings. The unified mapping engine (`saft/mapping.py`) and migration
  `d0b1c2d3e450` (`saft_import.account_mappings` JSON/JSONB + durable table
  `saft_account_mapping`) resolve this end-to-end across opening balances,
  vouchers, subsequent years, and parallel-run comparisons:
  - **Structured header bank accounts:** `saft.reader.parser._balances` extracts
    `<Header><Company><BankAccount>` `BankAccountNumber`/`IBANNumber`,
    `BankAccountName`, and `GeneralLedgerAccountID` into
    `SaftBalances.bank_account_details` (`SourceBankAccount`), preserving
    `bank_accounts` for backward compatibility.
  - **Automatic multi-bank split (`propose_bank_splits`):** when 2+ active
    non-locked bank sub-accounts share a base in `{"1920", "1950", "1960"}` (or
    are linked by `Header/Company/BankAccount/GeneralLedgerAccountID` in
    classes 1–2), Myntos keeps the primary sub-account on the base (preferring
    an already-linked `CompanyBankAccount.ledger_account_number`, then
    `CompanyBankAccount.is_primary`, exact 4-digit ID, operating-account names
    like *driftskonto*/*brukskonto*, then ascending `source_id`) and allocates
    free four-digit slots (`1921..1929`, `1960..1989`; `1951..1959` for `1950`;
    `1961..1989` for `1960`) marked `is_bank_account = True` with cleaned
    descriptions and `merknad("bankkontoer_fordelt")`. A single bank
    sub-account (e.g. only `1920:01`) stays cleanly on `1920` with no split.
    Non-bank colliding sub-accounts default to merging onto their four-digit
    account with `merknad("kontoer_slatt_sammen")` (also emitted on voucher-only
    zero-opening imports) and can be split before posting.
  - **Pre-posting override route & guardrails:** `PUT /companies/{id}/saft/innlesing/{import_id}/kontokobling`
    (`KEY_PREVIEW`, `ledger:write`) validates mappings synchronously
    (`validate_account_mappings`, 422 `invalid_account_mapping`) before
    re-running the rolled-back review on the already-stored files (202
    `status: reading`). Guardrails enforce four-digit NS 4102 numbers (classes
    1–8), no cross-mapping between balance sheet (classes 1–2) and P&L (classes
    3–8), active existing targets only, `is_bank_account=True` only on classes
    1–2 non-reserved accounts, and statutory locks for `reskontro`
    (`1500`/`2400`), `mva` (`270x`/`271x`/`2740`), and Tripletex farm NIBIO
    codes (`landbruk_dimensjon`). Passing `{"mappings": []}` stores `{}` on
    `SaftImport.account_mappings`, explicitly overriding auto-split back to
    four-digit defaults (`1920`).
  - **Atomic persistence & comparison/year-2 inheritance:** inside
    `ledger_worker._post_books`, posting locks to the exact mappings reviewed
    (`job.account_mappings` if set, else `review["account_mappings"]`) and calls
    `save_company_mappings` in the same DB transaction before commit.
    `saft.compare` and subsequent `move.apply` runs load `saft_account_mapping`
    scoped by `company_id` (taking precedence over standing `IB` description
    heuristics), so parallel-run comparisons (`POST .../saft/sammenligning` and
    `sammenlign=true`) and year-2 uploads route `1920:02` identically even when
    year 1 opened at zero. Importing never creates `CompanyBankAccount` rows
    (agents-and-api.md Rule 5).
- **Hardened SAF-T ZIP split-part detection & zero-PII anomaly logging (2026-12-16, expanded 2026-12-17):**
  The legacy `_(\d+)_(\d+)\.xml$` regex mistook Conta's timestamped XML inside
  `SAFT-01.01.YYYY-31.12.YYYY-v1.40.zip` (`…_<orgnr>_<yyyymmddhhmmss>.xml`) for
  a file split into `20261216112507` parts, and `_1_\d+\.xml$` mistook two
  unsplit `_1_1.xml` annual files in one ZIP for a 2-part split file.
  `saft.reader.split_saft_part` now enforces unpadded 1–2 digit part numbers
  (`1 <= part <= total <= 50`, `total > 1`) with sibling-set checking and a
  lone `<year>_<m1>_<m2>.xml` month-range guard. Split-part refusals,
  SAF-T-named ZIPs yielding no recognized export during `/import/gjenkjenn` or
  `/saft/innlesing`, ZIP extraction errors, structural `<AuditFile>` parse
  failures, operational limit refusals (`MAX_FILES`, `MAX_UPLOAD_BYTES`,
  `MAX_DOCUMENT_BYTES`, `MAX_HEAD_BYTES`, `MAX_LINES`, `MAX_TOTAL_LINES`,
  nested ZIP / sniff caps, active-import cap), non-SAF-T ledger parse failures,
  missing working-store objects, vendor-format blocking review findings
  (`flere_mva_koder`, `bilag_i_ubalanse`, `ukjent_konto`, `mva_kode_ukjent`),
  and unexpected background read/post domain errors now log zero-PII `ERROR`
  records (static templates, counts/codes only) so real export limits and
  vendor quirks surface immediately in `/drift/` and trigger the operator mail
  ping, while routine user mistakes (`SaftWrongCompanyError`, PDF in SAF-T box,
  empty upload, `fra_aar` out of range, user-state review blockers) stay quiet.
- **Non-SAF-T intake/worker parity & English job-error localization (2026-12-19):**
  `ledger_worker._inspect_stored` recognizes UTF-16 LE/BE XML (matching Expat
  sniffing in `detect` and `intake`) so UTF-16 SAF-T XML files never fall
  through into `parse_non_saft_ledger`. `journal_tabular.has_parseable_journal_rows`
  is shared by `pick_journal_sheet`, `can_parse_as_ledger`, and `detect_file`
  so non-GL spreadsheets or empty leading Excel tabs are skipped rather than
  accepted as `202` and failing asynchronously, while section-grouped Hovedbok
  rows, NBSP-separated accounts, and timestamped Norwegian/slash dates parse
  cleanly; standalone Tripletex subledger CSVs (`Kundespesifikasjon`,
  `Leverandørspesifikasjon`, `Ansattspesifikasjon`) are likewise excluded from
  primary ledger routing. Non-SAF-T parse failures log static zero-PII
  `(format_hint, payload_kind, reason)` tokens, and `core/findings_en/saft_errors.py`
  plus recursive wrapper localization in `core/error_messages_en.py` translate
  all SAF-T, non-SAF-T, printout, and `«filename»: ...` / `Ingenting ble ført: ...`
  background job errors cleanly in English across `/saft/innlesing` and
  `/saft/vedlegg`.
- **SAF-T `StandardTaxCode="NA"` placeholder & tabular VAT column normalization (2026-12-19):**
  Per Skatteetaten's SAF-T v1.30/v1.40 XSD, `<StandardTaxCode>NA</StandardTaxCode>`
  marks internal codes without a standard mapping. `saft.voucher_import.vat.resolve_tax_code`
  (shared by `vat.py`, `planner.py`, `compare.py`, and `move/setup.py`) and
  `saft.reader.parser._tax_codes` ensure `NA`/placeholder entries never
  overwrite real `TaxTable` mappings or shadow standard codes already in
  `<TaxCode>`, match `TaxTable` case-insensitively, and drop unmapped `0 %` /
  `0.00 kr` `NA` codes cleanly while continuing to block `-K` compensation
  codes and unknown codes carrying non-zero VAT. For non-SAF-T tabular imports
  (`saft.formats.vat`, `journal_tabular`, `tripletex_csv`, `gbat10`),
  `normalize_vat_code` and `resolve_tabular_vat_code` normalize code-plus-label
  strings (`"3 - Utgående mva 25%"`), Excel `.0` numbers, dash/`Ingen`/`0%`
  placeholders, percentages (`"15%"` → `31`/`11`, never code `15`), Fiken enums,
  and ambiguous `"MVA"` columns that actually hold monetary VAT amounts, and
  `ledger_worker` emits a companion zero-PII `WARNING` with static source/program
  and VAT-code shape tokens whenever a vendor-format blocker fires.
