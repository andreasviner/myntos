# Bank: camt.053 import and reconciliation

The register used to be typed twice: once by the bank and once by the person
reading the bank's screen into Myntos. The bank's half is now data. A camt.053
file is read, checked to add up, archived whole, and each of its lines is set
beside the vouchers already posted, so every movement of money is either
explained by an entry in the books or visibly not.

Code: `backend/src/myntos/domain/bank/` (`camt.py` the camt.053 parser,
`csv_import.py` the Norwegian/international bank CSV parser, `matching.py`
the ranking, `rules.py` per-company bank rules, `multi_match.py` 1-to-many
invoice settlement, `service/` the database and composite splits),
`api/v1/bank/`, `/bank/` in the frontend. Built 2026-10-09; bank rules,
1-to-many invoice settlement and bank-line-to-composite split added 2026-11-29;
CSV bank statement preview/import, `has_verified_balance`, and automatic
stale-aware PSD2 statement fetching on `/bank/` added 2026-12-13.

## The format

ISO 20022 **camt.053** ("BankToCustomerStatement"), the end-of-day statement.
DNB, SpareBank 1, Nordea and Handelsbanken all export it from the nettbank,
mostly as `camt.053.001.02` and increasingly as `.001.08`.

- **Both versions are read by one parser.** The one structural difference that
  reaches the fields we use is the related party: `.02` has `Dbtr/Nm`, the 2019
  versions wrap it as `Dbtr/Pty/Nm`. Both shapes are read, so every
  `camt.053.001.NN` is accepted. Fixtures exist for `.02` and `.08` only
  (`backend/tests/fixtures/bank/`, hand-built, no real bank data); a bank that
  sends another version and breaks something is a fixture to add.
- **camt.052 and camt.054 are refused by name.** camt.052 is an intraday report
  whose entries can still change; camt.054 notifies single movements with no
  balances to check. The refusal says which one the file is and asks for the
  statement instead.
- **Only booked entries are imported** (`Sts` = `BOOK`, or `Sts/Cd` = `BOOK`
  from 2019 on). Pending ones are left out and counted in the answer.
- What is read per entry: booking date, value date, amount and `CdtDbtInd`
  (stored as a positive amount plus `inn`/`ut`, the register's own shape),
  currency, counterparty (`Dbtr` for money in, `Cdtr` for money out, `Ultmt*`
  as fallback; none for a batch whose transactions name different parties),
  every `Ustrd`, the structured `CdtrRefInf/Ref` (the KID), `EndToEndId`
  (`NOTPROVIDED` read as none), `AcctSvcrRef`, and `AddtlNtryInf`.
- The account is `Acct/Id/IBAN` or `Acct/Id/Othr/Id`, normalised through
  `validate_bank_account`, so a Norwegian IBAN and the bare BBAN are the same
  eleven digits. A foreign account is refused.

## What the import refuses

All before anything is written. One request is one import, so a file is all of
its statements or none of them.

| Refusal | Code | Why |
| --- | --- | --- |
| A DTD anywhere in the file | `invalid_bank_statement` | See below |
| Not camt.053, malformed, a missing balance or date | `invalid_bank_statement` | |
| Opening + booked entries ≠ closing | `unbalanced_bank_statement` | A file that disagrees with itself is truncated, edited or filtered, and reconciling against it would mark entries matched against an account that never looked like that |
| `TxsSummry` sums ≠ the entries | `unbalanced_bank_statement` | Catches a file cut off at a line boundary whose closing balance was cut with it |
| Unsupported currency, or mixed currencies within one statement | `unsupported_statement_currency` | `camt.053` accepts NOK and supported foreign ISO 4217 currencies (`SUPPORTED_STATEMENT_CURRENCIES`, converted via Norges Bank rates); unsupported currencies or statements mixing currencies across balances and entries are refused whole |
| An account not registered on the company | `unknown_statement_account` | Which accounts are the company's is set on `/organisasjon/#selskap` with `organization:manage`. An uploaded file is not evidence that an account is theirs, and the wrong client's statement is exactly the file that arrives by mistake. The page links there |
| A known bank reference with a different amount, date or direction | `bank_statement_conflict` (409) | The reference is the same booking; one that changed is a bank rewriting history or two files mixed up, and keeping whichever came first without saying so is not an answer |

The opening balance is `OPBD`, or `PRCD` (the previous day's close, which
several banks send instead). Available balances (`OPAV`, `CLAV`, `ITAV`) are
never what is checked: they include reservations.

### No DTD, ever

The file comes from a download folder, not from the bank over a channel we
authenticate, so it is untrusted input to an XML parser: the home of entity
expansion bombs and external entities that read local files. A bank statement
never carries a DTD, so the parser refuses the document the moment it meets
`<!DOCTYPE`, before any entity can be declared. That is stricter than
`defusedxml` (which tolerates a DTD and refuses its entities) and needs no new
dependency: the stdlib's expat is driven directly, every declaration handler set
to refuse, parameter entities off. The MVA module's note on `ElementTree` is
about XML from Skatteetaten over TLS; it does not apply here.

## Idempotency: the dedup key

`bank_statement_line` is unique on `(bank_account_id, dedup_key)`, and that
constraint is the whole mechanism.

**`ref:` + `AcctSvcrRef` when the bank gave one.** The account servicer's
reference is the bank's own identifier for the booking, unique per account at
that bank, and the same in every file the booking appears in whatever period
the export covered. It is the one key under which a re-import and an
overlapping import are both recognised for what they are. The entry's own
`AcctSvcrRef` is used, or the transaction's when the entry has none and exactly
one transaction; with several, any one reference names a part, not the booking.
`NtryRef` is not used: banks number it within the file.

**`fp:` + SHA-256 of the movement's fields + an ordinal when it did not.**
Booking and value date, direction, amount, currency, counterparty, message,
KID, end-to-end id and the bank's free text, hashed. The ordinal keeps two
genuinely identical bookings apart (two 25-krone card fees on one day): within
a statement they are the first and second of that fingerprint, and an
overlapping statement covering the same day numbers them the same way, because
a statement always covers whole booking days. What the fingerprint cannot do is
tell a booking the bank silently changed from a new one, which is why the
reference wins whenever it exists.

Rejected alternatives: the statement's `Id` (banks reuse it across re-exports);
the file's hash alone (catches the same file, not an overlapping one; it is
still used for that, below); `EndToEndId` (set by the payer, often
`NOTPROVIDED`, not unique).

**The same file twice** is caught earlier, by `(company_id, sha256)` on
`bank_statement_file`, and answered with the first import (`already_imported`)
rather than refused: pressing the button twice is not an error. Per company, so
the ENK and the AS that took over its account can each import the same file.

**Cross-source and unstable-reference deduplication (`domain/bank/service/dedup.py`,
since 2026-12-17).** Exact `dedup_key` matching alone fails whenever the same
bank movement arrives through two different sources (for example CSV → PSD2,
`camt.053` → PSD2, or PSD2 → `camt.053` where ZTL `transactionId` differs from
`AcctSvcrRef` or a CSV fingerprint) or when a PSD2 bank rotates an encrypted
`enc!!` `transactionId`, assigns a `transactionId` after an initial
`transactionId`-less booking, enriches metadata on a `fp:` row, or shifts a
booking date by 1–2 days across midnight/settlement while keeping the same
strong `EndToEndId` or KID. All three import paths (`ztl-v2`, `camt.053`, and
`csv-v1`) therefore share `plan_bank_lines`:

1. **Pass 1 (exact `dedup_key`):** keeps strict `409 bank_statement_conflict`
   enforcement whenever a known reference changes amount, date, or direction,
   and fills missing descriptive metadata / repairs legacy 128-char truncated
   ZTL references.
2. **Pass 2 (1-to-1 semantic multiset pairing):** pairs remaining incoming
   entries against unconsumed existing rows on the same `bank_account_id`
   matching exact `(booking_date, direction, amount, currency)` (or ±2 days
   when carrying the exact same strong `EndToEndId` or >=5-digit KID), scoring
   on `EndToEndId`/KID/text/value-date/reconciled-row affinity and refusing to
   pair entries with conflicting non-empty KIDs or `EndToEndId`s. Because the
   pairing is 1-to-1 per multiset, two genuinely identical movements on the
   same day (such as two 25 kr card fees) are both preserved. For `camt.053`
   imports, Pass 2 only pairs against cross-source (`ztl-v2`/`csv-v1`) or
   `fp:` rows so distinct `AcctSvcrRef` entries across two `camt.053` files
   remain independent.
3. **Pass 3 (PSD2 self-healing):** during live `ztl-v2` syncs, if an earlier
   ID rotation or cross-source import left excess duplicate rows across
   separate statements for a date/direction/amount where the bank's live
   response proves fewer movements exist, excess **unmatched** duplicate rows
   are pruned automatically. A reconciled row (`is_matched`) is always kept
   (receiving the fresher ZTL `bank_reference` and `dedup_key` before the
   unmatched duplicate is removed), and archived `BankStatementFile` documents
   and posted vouchers are never touched.

## The archive

The file is primary documentation: the bank's own account of what moved. It is
stored through `myntos.storage` like every bilag (R2, `jurisdiction=eu`, in
production), with its SHA-256, its size and the camt version in
`bank_statement_file`, and there is no delete path. It is downloadable byte for
byte from `/bank/kontoutskrifter/{id}/fil`.

It is not a row in `bilag_attachment`, whose `transaction_pk` is NOT NULL
because an attachment documents one voucher. A statement documents every voucher
on the account for a period, including the ones nobody has entered yet. It
follows `MvaFilingDocument` instead: same storage, same digest, same rule.

Deleting a `CompanyBankAccount` cascades to its statements and lines, which are
the reconciliation work. The file hangs off the company, not the account, so the
bank's record stays in the archive and can be imported again.

## Reconciliation

**A match is a link, never a posting.** `bank_statement_line.transaction_pk`
points at the voucher that books the movement. Setting it touches nothing in the
ledger; a posted voucher is history, and the bank agreeing with it is no reason
to change it. Clearing the link (`DELETE .../avstemming`) is allowed for the
same reason: it was our claim, not the ledger's.

**Suggestions** (`matching.py`) are ranked, never applied:

- Requirements, not points: the same amount to the øre, the same direction, the
  voucher moving the statement's mapped bank GL account
  (`CompanyBankAccount.effective_ledger_account`, `1920` by default or a mapped
  bank/credit-line account such as `1921`, `1922`, `1960`, or `2390`; a cash
  payment on `1900` is a coincidence, never a match, and vouchers on another
  bank GL account are not cross-suggested), still standing (not a reversal, not
  reversed), not already linked to another line, and dated within 14 days
  before to 7 days after the booking date. Lopsided because a card purchase is
  entered on the receipt's date and booked by the bank days later.
- Points: the date (same day, within 3, within 7), the bank's counterparty name
  sharing a word with the voucher's party or description (company forms such as
  `AS` and `NORGE` do not count), the bank's free text doing the same (weaker),
  and the KID appearing in the description. Each comes with the sentence that
  earned it, and the page shows those rather than a number.

**Confirming** re-checks every requirement (posted, standing, net bank movement
on `1920` / the bank account's mapped ledger account / any `is_bank_account`
account, and exact amount + direction; including manual and SAF-T-imported
bank vouchers, with no date window so users can confirm a single existing
voucher even when dates differ), because the voucher id arrives from
the browser and a suggestion is not a promise. The voucher is looked up through
the company (`get_voucher`), so one from the company next door is a 404. One
voucher explains at most one line (unique on `transaction_pk`): two lines on one
voucher would make the register look reconciled while the account held twice
the difference.

**Posting from a line** (`POST .../bilag`) goes through `record_cash_flow`, the
register's own path, so the type catalogue decides the account and the VAT
exactly as on `/kontantstrom/`. The amount, the date (booking date) and the
direction are the bank's and are not in the request; the type must go the same
way as the money. The link is recorded as `opprettet` rather than `bekreftet`,
because to an auditor "the entry was made from this movement" and "a person
agreed this entry explains this movement" are different statements.

A matched voucher that is reversed later keeps its link, and the line says
`voucher_reversed`: the link was true when made, and the reversal is the event
worth showing.

**KID → invoice.** When an incoming line's KID equals an issued invoice's
`payment_reference`, the line names the invoice, with what is left on it
(`outstanding`) and whether it is paid (`payment_state`).

**Settling the invoice from the line** (`POST .../linjer/{line_id}/faktura/
{document_id}`, since 2026-11-19) posts an `innbetaling_faktura` voucher with
the line's date and amount, debit the bank and credit 1500 naming the invoice
(`domain/faktura/payments/`), and links the line `opprettet`, in one
transaction. The invoice is named in the request rather than taken from the
KID, so a payment without a KID, or with a mistyped one, goes the same way
once the person has said which invoice it was. Refused: a line going out
(`bank_match_mismatch`), a line already matched, an invoice that is not owed
anything (`not_payable`) and a line larger than what is left
(`payment_exceeds_outstanding`), which stays unmatched; the excess is the
customer's money or another invoice's, and which is the person's call. Both
ids are looked up in the caller's company before either is judged, so another
company's invoice is "not found" whatever state the line is in. The same payment registered by hand on `/faktura/` before the statement arrived
is a voucher like any other, and the line is confirmed against it (`bekreftet`)
rather than settled a second time.

**Bank rules (`domain/bank/rules.py`, migration `e4b9a2f71c38`, since
2026-11-29).** Per-company rules (`bank_rule`) match unmatched lines in
ascending `priority` order using regex-free case-insensitive substring filters
(`match_text`, `match_counterparty`), direction (`inn`, `ut`, `begge`) and
optional `min_amount`/`max_amount`. Built-in starter templates (Bankgebyr,
Kontohold, Renteinntekt, Rentekostnad) can be added idempotently via
`POST .../bank/regler/standard`. Matching rules attach `rule_suggestion` only
when no existing voucher suggestion, open KID customer invoice or open supplier
invoice suggestion already won. Rules never auto-post on import: the user
explicitly confirms one line (`POST .../linjer/{line_id}/bokfor-regel`) or a
batch (`POST .../bank/regler/bokfor-forslag`, atomic all-or-nothing), posting
through `record_cash_flow` on `line.booking_date` and obeying period locks.

**1-to-many invoice settlement (`domain/bank/multi_match.py`, since
2026-11-29).** `POST .../linjer/{line_id}/flere-fakturaer` settles multiple
open customer invoices on `1500` from an incoming bank line (or multiple open
supplier invoices on `2400` from an outgoing bank line, or supplier credit-note
refunds on `2400` from an incoming line) in one balanced multi-line voucher:
one `1920` bank line plus N `1500`/`2400` lines each carrying its own
`party_id` and `settles_document_pk` / `settles_supplier_invoice_pk`. Every
allocation is checked to be positive and `<= outstanding`, and the shares must
sum to `line.amount` to the exact øre. Reversing that single voucher reopens
every settled invoice atomically, and `statutory.subledger()` reconciles to
`1500`/`2400` to the exact øre.

**Bank line to composite entry (`POST .../linjer/{line_id}/sammensatt`, since
2026-11-29).** Books a single bank movement (such as a Tine/Fatland/Felleskjøpet
farm settlement or a Vipps/Stripe payout less fees) directly into a composite
multi-line voucher via `ledger_service.record_composite` dated on
`line.booking_date`, after verifying that the net signed cash impact of the
lines equals the bank line's signed amount to the exact øre, and links the bank
line `opprettet` atomically.

**Multi-voucher bank matching (`POST .../linjer/{line_id}/flere-bilag`, migration
`a410f3c8b201`, since 2026-11-29).** Matches one bank statement line against two
or more already-posted vouchers via `bank_line_voucher_match` (`unique` on
`transaction_pk`), without modifying any voucher. Validates company isolation
(404 on foreign voucher), open period and financial year, standing posted
vouchers, bank-account movement (`1920` or `is_bank_account`) in the line's
direction, and exact `Decimal` sum equality to the øre. Sets
`match_kind = "flere_bilag"` and exposes all linked vouchers in
`LineResponse.matched_vouchers`. `DELETE .../linjer/{line_id}/avstemming`
removes all multi-voucher links and frees the vouchers again. `GET .../bank/uavstemte-bilag`
lists available standing unmatched bank vouchers (with optional `retning`,
`fra_dato`, `til_dato`, `sok`, and `limit`), powering «Koble til eksisterende
bilag» on `/bank/` for both single-voucher matching (`POST .../avstemming`, even
when dates differ outside the suggestion window) and multi-voucher matching
(`POST .../flere-bilag`).

**Bank-first Mottatt matching & atomic booking (`domain/bank/matching.py`,
`domain/bank/service/`, since 2026-12-14).** Unmatched bank lines also score
and rank unhandled (`status=ny`) incoming EHF documents
(`incoming_ehf_suggestions`: KID, exact NOK gross amount respecting
`faktura` → `ut` / `kreditnota` → `inn`, invoice number, seller name overlap,
date proximity) and unhandled Mottatt e-mail / directly uploaded receipts
(`incoming_mail_suggestions`: deterministic local `hint_*` KID/amount/invoice
number/date plus sender/subject/filename word overlap and `received_at`
proximity). Three atomic booking routes reconcile a bank line and archive
documentation in one transaction (each using the line's exact `booking_date`,
`amount`, `direction`, and mapped GL payment account):
- `POST .../bank/linjer/{line_id}/ehf/{incoming_id}` locks both rows
  `FOR UPDATE`, posts the voucher, matches/creates the supplier, archives the
  EHF PDF(s), marks the EHF `bokfort`, and links the bank line `opprettet`.
- `POST .../bank/linjer/{line_id}/mottak/{mail_id}` locks both rows
  `FOR UPDATE`, posts the voucher, copies the Mottatt file into the bilag
  archive, marks the Mottatt row `bokfort`, and links the bank line `opprettet`.
- `POST .../bank/linjer/{line_id}/bilag-med-vedlegg` accepts `multipart/form-data`
  with 1-10 receipt files, validates all magic bytes before posting, books the
  voucher, archives every attachment, and reconciles the line atomically.

**Internal transfers, built-in bank fees, and card-purchase triage (`domain/bank/transfers.py`,
`domain/bank/smart_suggestions.py`, migration `d6e7f8a9b056`, since 2026-12-20).**
- **Internal bank transfers (`bank_line_transfer_pair`, `match_kind="overforing"`):**
  `suggest_internal_transfers` pairs unmatched opposite-direction movements of
  the exact same amount and currency across two different `CompanyBankAccount`
  rows within ±3 days. `POST .../bank/overforinger` and
  `POST .../bank/overforinger/masse` reconcile one or many pairs atomically:
  when the two bank accounts map to different GL accounts (e.g. `1920` and
  `1921`), one balanced `kontooverforing` voucher (`Dr to_gl / Cr from_gl`,
  VAT `0`) is posted and linked to both lines; when both share the same GL
  account, both lines are linked with `transaction_pk=NULL` (zero net GL
  effect). `DELETE .../linjer/{line_id}/avstemming` unlinks both lines cleanly.
- **Built-in bank fee & interest detection (`smart_suggestions.py`):**
  Detects Norwegian bank/card fees (including SpareBank 1 / Nets `VAREKJØP ...
  TRANS(ER) TYPE 714/709`, `kontohold`, `gebyr`, `kortavgift`) and bank
  interest (`kreditrente` / `debetrente`) without requiring manual bank-rule
  setup (user bank rules still take precedence).
  `POST .../bank/smartforslag/bokfor` books confirmed lines atomically, by
  default grouping same-account, same-day fees into one combined voucher linked
  to all lines via `BankVoucherSplitLine` (`match_kind="splittet_bilag"`).
- **Concatenated card merchants, foreign-currency Inbox matching, and refund
  hints (`domain/bank/matching.py`, `domain/bank/service/suggestions.py`):** Matches concatenated card names
  (e.g. `ALIEXPRESSCOM` <-> `AliExpress`), foreign currency amounts printed in
  card text (e.g. `EUR 158.78` against `ai_suggestion_json` / EHF foreign
  totals and FX-spread NOK estimates), and flags same-account opposite-amount
  merchant refunds within 45 days (`refund_hint`).
- **On-demand KI triage (`myntos-ki`, `POST .../bank/ki-forslag`):**
  Read-only (`KEY_PREVIEW`) AI proposal for up to 25 unexplained bank lines
  using recent posted voucher history, the company's catalogue/parties, and
  open Innboks items, validated strictly server-side before returning.

## Direct bank connections

A bank with an open API can be connected with the company's own key, without PSD2 and
at 0 kr on every plan, under `/organisasjon/#tilkoblinger` («Bank»). Booked movements
and balances then go straight into `BankStatement` / `BankStatementLine` on `/bank/`.
Folio is the first such bank. Nothing outside its adapter depends on which bank it is.

| What | Where |
|---|---|
| What a bank must offer (`BankConnectorAdapter`, `BankFeed*`) | `domain/koblinger/adapters/bank.py` |
| The one sync for every bank: account matching, currency, deduplication (`plan_bank_lines`), archived JSON statement, KID settling | `domain/koblinger/bank_connection_sync.py` |
| What Myntos holds from the bank per account (`bank_account_sources`) | `domain/bank/service/sources.py` |

**Ask `bank_account_sources(db, company=…)` before using bank figures.** It answers per
account and from the database alone: `tilkoblet` (PSD2 or a direct connection), `fil` (an
uploaded statement) or `ingen`, with the balance, the day the balance is true for, the
name of the bank and the newest day with lines. `direct_connections_by_account` and
`direct_bank_names_by_company` answer the same for many companies at once. A page that
asks for a PSD2 consent instead forgets everyone who is connected another way.

**A balance belongs to one day.** A bank's current balance is only true for the Oslo day it
was fetched. A sync that ends on an earlier day stores its lines, but the balance is marked
as verified only when the bank gave a balance for that very day. It is never worked back
from today's figure. The PSD2 sync follows the same rule. Statements from before
2026-12-24 with `camt_version="ztl-v2"` whose `imported_at` (Oslo date) is not their
`to_date` carry a balance from another day, and `bank_account_sources` passes them over. Code that
reads `closing_balance` itself must ask `has_known_balance(statement)` first (or
`closing_balance_holds()` in a query) and fall back to the newest statement that passes.

### Add a bank

1. Write `domain/koblinger/adapters/<bank>.py` with one subclass of
   `BankConnectorAdapter`: a `manifest` with `category=ConnectorCategory.BANK` and
   `config_fields=bank_config_fields(name)`, an `api_version`, and `fetch_accounts`,
   `fetch_account_transactions` and `fetch_account_balance`. Raise `ConnectorAuthError`
   when the bank refuses the key and `ConnectorSyncError` for other failures, with the
   same sentences as `folio.py`; those have English patterns that carry the bank's name.
2. Add it to `_ALL_ADAPTERS` in `domain/koblinger/adapters/__init__.py`.
3. Test the adapter against the bank's documented answers (`tests/test_koblinger_folio.py`).

That is all. The catalogue, the background sync, `/bank/`, `/avstemming/`, `/likviditet/`,
`/klienter/`, the setup list and the front page follow by themselves, which
`tests/test_direct_bank_connection.py` proves with a bank that exists only there. The same
file fails when code outside the adapters names a connector or imports one. If a bank
needs something special, give the interface or the manifest a field for it.

`statement_format` (`<slug>-<api_version>`, at most 16 characters) is stored on every
statement, so slug and version stay as they are once a bank is live.

## Related & follow-ups

- **PSD2 / Open Banking (ZTL Payment V2):** live company onboarding, BankID
  consents (90/180 days), real-time balances, instant initial AIS sync on
  consent activation, booked AIS transaction sync into `BankStatement` /
  `BankStatementLine` using the exact same `camt.dedup_keys` deduplication,
  automatic exact KID + exact amount NOK settlement of unambiguous open
  customer (`1500`) and supplier (`2400`) invoices during AIS sync
  (`auto_settle_exact_kid_matches`), and direct domestic, basket, payroll, and
  cross-border FX payments are documented in [`docs/integrations/ztl.md`](./ztl.md).
- **Foreign-currency statements & multi-account GL mapping:** foreign-currency
  `camt.053` statements (converted via Norges Bank rates), per-account GL
  mappings (`1920`, `1921`, `1925`, `2390`), account-to-GL reconciliation, and
  many-to-one voucher-to-bank-line splits are implemented in
  `domain/bank/` (`pain001.py`, `transfers.py`, `service/`) and `api/v1/bank_payments.py`.
- **CSV bank statement import (`domain/bank/csv_import.py`, migration
  `l2b3c4d5e632`, since 2026-12-13):** supports DNB, SpareBank 1, Nordea,
  Sbanken, Handelsbanken, Folio, Danske Bank, Bulder, Revolut, Wise, and
  generic bank CSVs through a two-step preview (`POST .../bank/kontoutskrifter/forhandsvis-csv`,
  `KEY_PREVIEW`) and confirm (`POST .../bank/kontoutskrifter/csv`, `key_post`)
  flow with auto-detected dialects, optional column-mapping overrides,
  cross-source overlap skipping (`skip_existing_matches=true` matches existing
  `camt.053`/PSD2 lines by `(booking_date, direction, amount)` multiset so
  switching formats never duplicates lines), and byte-for-byte `text/csv`
  archiving (`camt_version="csv-v1"`). `BankStatement.has_verified_balance`
  is `True` only when the CSV includes a running `Saldo` column that verifies
  row-by-row to the exact øre; balance-less CSVs store `has_verified_balance=False`
  so `/avstemming/` and bank-to-GL reconciliation never compare ledger `1920`
  against a fabricated `0.00` closing balance while still surfacing every
  unmatched CSV bank line.
- **PDF bank statement import (`domain/bank/pdf_import.py`, `api/v1/bank/pdf_statements.py`,
  `camt_version="pdf-v1"`):** supports digital Norwegian bank statement PDFs
  (DNB, SpareBank 1, Nordea, Sbanken, Folio, and generic date/text/amount
  tables) through two-step preview (`POST .../bank/pdf/forhandsvis`,
  `KEY_PREVIEW`) and confirm (`POST .../bank/pdf`, `key_post`) with isolated
  text extraction, optional KI structured-extraction fallback when
  `company.ki_enabled` is true, strict server-side `Decimal` balance
  verification (`has_verified_balance`), `plan_bank_lines` cross-source
  deduplication, and byte-for-byte PDF archiving (`camt_version="pdf-v1"`).
- **Direct bank connections:** see [the section above](#direct-bank-connections).
- **Automated background & on-visit PSD2 AIS fetching:** implemented in
  `integrations/ztl_sync.py` (running hourly inside the FastAPI lifespan loop,
  auto-linking unlinked connected accounts whose BBAN/IBAN matches a registered
  `CompanyBankAccount`, with manual trigger via
  `python -m myntos.integrations.ztl_sync sweep`) and automatically on `/bank/`
  load via `POST .../betalinger/bankkobling/synkroniser-alle` with
  `only_if_stale_minutes=15` (interactive PSU-present incremental sync with a
  15-minute per-company `sessionStorage` cooldown). Respects each consent's
  `auto_sync_enabled` flag, runs background syncs on Oslo wall-clock slots
  (`ZTL_AUTO_SYNC_TIMES_OSLO`, default `00:15,12:15` with
  `ZTL_AUTO_SYNC_MAX_PER_DAY=2`, staying safely within PSD2 RTS Art. 36(5)'s
  4/24h limit), and passes `psu=None` without spoofing PSU headers. On-demand
  sync remains available via «Synkroniser alle kontoer» / «Synkroniser fra bank
  (PSD2)» and `POST .../synkroniser`.
