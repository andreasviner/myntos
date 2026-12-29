# Faktura og e-faktura

What a Norwegian sales document must contain, what changes in 2027, and what
this system does and does not do about it.

Sources are linked inline. Where a rule is quoted, it is quoted rather than
paraphrased: the wording is sometimes prescribed.

## The two regimes

**bokføringsforskriften kapittel 5-1 and 5-2**: in force now. Defines what a
salgsdokument must contain, when it must be issued, and how it is corrected.

**Lov 19. juni 2026 nr. 39**: *Lov om endringer i bokføringsloven og enkelte
andre lover på finansmarkedsområdet (pliktig digital bokføring og e-fakturering
mv.)*, [LTI/lov/2026-06-19-39](https://lovdata.no/dokument/LTI/lov/2026-06-19-39).
Documentation of sales of goods and services to another bokføringspliktig must
be issued in an electronic invoice format:

> Dokumentasjon for salg av varer og tjenester til andre bokføringspliktige skal
> utstedes i elektronisk fakturaformat

Dates, from Prop. 62 LS and the departmental transitional rules:

| Date | What |
| --- | --- |
| 2027-01-01 | **Sending** e-invoices to bokføringspliktige buyers becomes mandatory |
| 2030-01-01 | **Receiving** e-invoices becomes mandatory, and all bokføring must be done in an electronic system |

**Adopted 29 September 2026 (`bokføringsforskriften § 1-2`, implementing Lov
19. juni 2026 nr. 39):** the `< 50 000 kr` turnover exemption for entities
that are neither VAT-registered nor accounting-obligated (*ikke
regnskapspliktige*) applies **only when the invoicing system they use lacks
built-in electronic invoicing**. Because Myntos has built-in EHF / Peppol BIS
Billing 3.0 invoicing, Myntos users are not covered by that exemption and still
issue EHF on domestic B2B sales. Consumers (B2C), foreign buyers, private
sellers without bookkeeping obligation, and buyers not yet registered in ELMA
during the 2027–2029 receiving transition remain outside the mandate. That is
why `SalesDocument.buyer_is_business` is asked rather than inferred: a missing
orgnr is evidence of nothing.

## § 5-1-1: what a salgsdokument must contain

Implemented in `myntos.domain.faktura.compliance`, one check per numbered
requirement, each carrying its own rule reference so the interface can say *why*.

1. **Nummer og dokumentasjonsdato.** Assigned by `service.issue()` from the
   company's `DocumentSeries` counter. Never on a draft; see § 5-1-3 below.
2. **Partene** (§ 5-1-2, detail below).
3. **Ytelsens art og omfang.** Every line needs a description and a quantity.
4. **Leveringstidspunkt og leveringssted.** Both mandatory. In EHF these become
   `cac:Delivery/cbc:ActualDeliveryDate` and `cac:DeliveryLocation`.
5. **Vederlag og forfallsdato.** A due date in the past is *lawful* (an invoice
   issued late with terms counted from delivery produces one), so it warns rather
   than blocks, and there is deliberately no database constraint on it.
6. **Merverdiavgift i norske kroner.** VAT must be stated in NOK even on a
   foreign-currency invoice. Supported ISO 4217 currencies (`NOK`, `EUR`,
   `USD`, `GBP`, `SEK`, `DKK`, `CHF`, `CAD`, `AUD`, `JPY`, `PLN`, `ISK`, etc.)
   lock a positive NOK exchange rate (`SalesDocument.exchange_rate` and
   `exchange_rate_date`), auto-fetched from Norges Bank's midkurs at issue when
   omitted (or looked up via `GET .../faktura/valutakurs`). Missing or
   unreachable rates block issue under § 5-1-1 nr. 6. `totals.nok_restatement()`
   computes balanced NOK VAT buckets (absorbing any 0.01 kr rounding gap
   deterministically onto the largest taxable bucket so `sum(debit) ==
   sum(credit)` and `sum(vat_nok) == TaxTotal[NOK] == GL 2700`), writes the
   foreign currency metadata onto `1500` and `3xxx` ledger lines for automatic
   SAF-T export, emits `<cbc:TaxCurrencyCode>NOK</cbc:TaxCurrencyCode>` + a
   second `<cac:TaxTotal><cbc:TaxAmount currencyID="NOK">` in EHF/Peppol BIS
   Billing 3.0 XML, and prints the explicit «Mva i NOK» block on the PDF.
7. **Omvendt avgiftsplikt.** When it applies, the document must be marked. The
   prescribed wording is in `vat.REVERSE_CHARGE_MARKING`; it appears in the PDF
   and as a `cbc:Note` and `TaxExemptionReason` in the XML.

### § 5-1-2: the parties

**Buyer**: name, plus address *or* organisasjonsnummer. The name alone is not
enough.

**Seller**: name and orgnr. When VAT-registered, the orgnr must be followed by
the letters **MVA**, hence `company.vat_registered`, which also gates whether
output VAT may be charged at all (charging it unregistered means owing it
anyway). Aksjeselskap, allmennaksjeselskap and NUF must additionally show the
word **Foretaksregisteret** and the head-office address, hence
`company.in_foretaksregisteret` and `company.organisation_form`, both of which
the signup flow takes from Enhetsregisteret (`registrertIForetaksregisteret`)
rather than asking for. All three are editable afterwards at
`/organisasjon/#selskap`, which is also the only place they can be edited.

### Kontonummer: not in § 5-1, and blocking anyway

A kontonummer is not something the regulation asks for. Having **none** blocks
an issue regardless (`compliance._check_payment_account`), because an invoice
without it is a demand for money with no account on it: the PDF omits the line,
and `cac:PaymentMeans` is left out of the XML **entirely** rather than emitted
incomplete (an empty one fails BR-49), so the KID goes with it. There is no
edit path afterwards; the only correction is a kreditnota and a second invoice.

**A company has as many accounts as its bank gave it**, so this is a table
(`CompanyBankAccount`) and not a column: a driftskonto to invoice against, a
skattetrekkskonto that skattebetalingsloven § 5-12 requires be kept apart from
the operating money, a currency account. It used to be `company.bank_account`,
one column, and everyone with two put the second one nowhere.

Three consequences worth keeping straight, because they are the ones an invoice
depends on:

- **Exactly one account is `is_primary`** for as long as the company has any,
  enforced by a partial unique index and not only by the service. It is where an
  invoice is paid when it names no account itself.
- **A document names its own account** (`SalesDocument.bank_account_id`), and
  that is the choice. `/faktura/` offers the picker **only** when the company has
  more than one account (a select with one option is a question nobody was
  asked), so a one-account company behaves exactly as it did before.
- **`seller_bank_account` on the document is still the snapshot**, and it is what
  the PDF and the XML read. The key is `ON DELETE SET NULL`, so closing a bank
  account cannot change what an issued invoice said, and cannot be blocked by a
  draft from March: the draft falls back to the primary the next time it is
  saved, the issued document beside it notices nothing.

The number is eleven digits with a mod-11 check digit over the first ten,
weighted 2, 3, 4, 5, 6, 7 from the right: the same arithmetic as a MOD11 KID,
which is why `domain/ledger/bankkonto.py` borrows `kid.mod11_check_digit`
instead of writing it twice. Each `CompanyBankAccount` may additionally carry
an optional ISO 13616 **IBAN** (mod-97 validated via `validate_iban`) and ISO
9362 **BIC/SWIFT** (`validate_bic`), snapshotted onto `SalesDocument.seller_iban`
and `seller_bic` at issue. For **domestic Norwegian NOK invoices** (`NO` seller,
`NO` buyer, `NOK` currency, with an 11-digit `seller_bank_account`), EHF always
emits the **11-digit Norwegian BBAN** in `cac:PayeeFinancialAccount/cbc:ID` and
omits `cac:FinancialInstitutionBranch`, because Norwegian ERPs and banks treat
an IBAN in `PayeeFinancialAccount/ID` as incompatible with domestic Norwegian
KID (`cbc:PaymentID`). For **foreign-currency or cross-border invoices**, EHF
emits `seller_iban` (falling back to the Norwegian BBAN) and `seller_bic` in
`cac:FinancialInstitutionBranch/cbc:ID`. The PDF prints both the Norwegian
account number and any stored IBAN/BIC on the international payment line.

### § 5-1-3: numbering

> forhåndsnummerert på trykte blanketter eller ved maskinelt tildelte nummer

The series must be complete enough to check. Three consequences in the code:

- A **draft has no number at all.** Numbering drafts is how a series acquires
  gaps, and a gap reads to an auditor as a deleted invoice. The
  `number_iff_issued` check constraint enforces the pairing in the database
  rather than trusting every code path that writes a status.
- Numbers come from **monotonic counter rows** (`sales_document_series` and, for
  yearly `YYYY-XXXX` series, `sales_document_year_series` keyed by
  `(company_id, year)`), never from `MAX(...) + 1`. The unique constraint on
  `(company_id, document_number)` is the backstop that turns a concurrent
  double-issue into one failed request.
- **Two compliant formats (`DocumentNumberFormat`) with configurable digits &
  separator:** new companies default to `year_sequence` (leading four-digit year
  with configurable `year_digits` 2–6, default 4, and `year_separator` `"-"` or
  `""`, default `"-"`, e.g. `2026-0001`, `2026-001`, or `20260001`, resetting
  each calendar year, globally unique across years because of the year prefix,
  with a per-year counter so backdated December invoices in January keep the
  prior year's sequence unbroken). Existing companies with an active
  `sales_document_series` row stay on `sequential` (`1, 2, 3 …` with
  `sequential_digits = 1`, or optional zero-padding 2–6 digits such as
  `0001, 0002`, or a continued series from another program) unless they switch
  under `/faktura/` → «Innstillinger»
  (`GET`/`PUT /api/v1/companies/{company_id}/faktura/nummerserie`). Neither
  switching format, changing digit width/separator, nor advancing the sequence
  number ever alters already-issued documents or allows a counter to move
  backwards or collide with an already-issued number.

Faktura and kreditnota share one series, so completeness stays provable by
counting.

### Units on EHF XML vs. human-readable PDFs

Lines store UN/ECE Recommendation 20 unit codes (`HUR`, `EA`, `MON`, `MTK`, …)
because EN 16931 / Peppol BIS Billing 3.0 requires `@unitCode` in the EHF XML.
Human-readable surfaces, namely outgoing invoice PDFs (`domain/faktura/pdf/`),
packing slips (`domain/faktura/pakkseddel.py`), the public customer portal
(`domain/faktura/portal.py`), and incoming EHF PDFs
(`domain/peppol/incoming_pdf.py`), translate those codes through
`domain/faktura/catalogue.unit_label()` so recipients read `time` / `hour`,
`stk` / `pcs`, `måned` / `month`, `m²`, or `km` rather than raw UN/ECE codes.

### KID, and why it can only exist after numbering

A KID is not a legal requirement; nothing in § 5-1 asks for one. It is what makes
an incoming payment reconcilable, and it does that by carrying the number of the
invoice it pays:

```
  2 0 2 6 1 1 2 5   1 3 7   4
  └──────┬──────┘   └─┬─┘   ┬
  utstedelsesdato  fakturanr  kontrollsiffer
    (YYYYMMDD)                  (mod10)
```

The **issue date** (`YYYYMMDD`) keeps every KID at least ten digits long without
leading zeros to miscount, and makes the date readable in the reference. The
**invoice number** identifies the document, and through it the customer: the
series is one per company and never reused, so a KID names exactly one invoice
in the books even when a company issues thousands of invoices on the same day.
The **check digit** is what gets a mistyped KID rejected at the keyboard instead
of reconciled against somebody else's invoice.

**Issue date + invoice number, no customer number and no leading zeros (since
2026-11-25).** Before 2026-10-23 the KID was a five-digit customer number and a
six-digit invoice number, both zero-padded (`000000000018`), which forced people
copying off a paper invoice to count long runs of zeros. From 2026-10-23 to
2026-11-25 it was unpadded (`18`), which was shorter than expected on invoices.
Prefixing the eight-digit issue date (`YYYYMMDD`) before the unpadded invoice
number gives a ten-digit minimum KID with no leading zeros (`2026112512` for
invoice 1 on 2026-11-25, `2026112510428` for invoice 1042), and leaves sixteen
digits for the invoice number inside Nets' 25-digit limit so high-volume senders
never collide or run out of space. The customer number still buys nothing the
invoice number does not already give: a partial payment, two invoices in one
transfer and a number off an old reminder all still carry some invoice's KID,
and that invoice names its buyer. Per-account OCR agreements (`ocr_enabled`,
`ocr_kid_format`, `ocr_kid_length`, `ocr_kid_modulus`) are configured on each
bank account (below), and a seller whose bank uses another custom format can
still type their own KID (manual, below). Reading a KID back is a lookup of `payment_reference` on the
issued documents, not a parse by position, so invoices issued before any change
keep the KID they were issued with.

The invoice number puts all of this downstream of § 5-1-3: a draft has no number,
so a draft has no KID either. `myntos.domain.faktura.kid` builds it and
`service.issue()` calls that in the same breath as assigning the number, before
the EHF and the PDF are rendered, since a payment reference the documents do not
show is one nobody can pay by.

Three states, carried by two columns (`payment_reference`,
`payment_reference_auto`):

| State | Columns | Meaning |
| --- | --- | --- |
| automatic | `auto = true`, reference `NULL` until issue | issue assigns a MOD10 KID (default when `CompanyBankAccount.ocr_enabled` is true) |
| manual | `auto = false`, reference set | the seller's own, from their bank agreement |
| none | `auto = false`, reference `NULL` | no KID on this invoice (default when `CompanyBankAccount.ocr_enabled` is false) |

**Per-account OCR opt-in & KID format (`CompanyBankAccount.ocr_enabled`,
`ocr_kid_format`, `ocr_kid_length`, `ocr_kid_modulus`, migrations `j0f1a2b3c430`
and `k1a2b3c4d531`):**
Norwegian banks validate every domestic KID payment against Nets' OCR registry
and reject the payment (`INVALID_OCR: No valid OCR agreement was found`) if the
receiving bank account does not hold an active OCR agreement, or if the KID
length or modulus disagrees with the account's OCR contract (for example DNB's
three fixed length slots and Modulus 10/11 selector). Therefore:

- When `payment_reference_auto` is omitted on draft creation (including manual
  invoices, recurring templates, time/project billing, quotes, and automated KI
  subscription billing), Myntos enables automatic KID **only** for domestic
  Norwegian NOK invoices (`NOK`, `NO` seller and `NO` buyer) when the chosen
  seller bank account has `ocr_enabled = true` (set per account on
  `/organisasjon/#selskap`). Foreign-currency and foreign-buyer drafts default
  KID **off** even when `ocr_enabled = true`, because IBAN/international
  transfers cannot carry a Norwegian KID. Enabling KID manually on an account
  with `ocr_enabled = false`, or on a foreign-currency / cross-border invoice,
  raises a non-blocking compliance warning (`advarsel`) before issue (and
  auto-opens the review details panel on `/faktura/`).
- Each bank account can configure its automatic KID structure to match its bank
  OCR agreement:
  - `ocr_kid_format`: `"dato_faktura"` (`YYYYMMDD` + invoice number + check
    digit, default), `"aar_faktura"` (`YYYY` + invoice number + check digit), or
    `"faktura"` (invoice number + check digit).
  - `ocr_kid_length`: `NULL` (automatic variable length, default) or a fixed
    total digit count (`10–25` for `dato_faktura`, `6–25` for `aar_faktura`,
    `4–25` for `faktura`, including the check digit; zero-pads the invoice
    number so every issued invoice has the exact registered length).
  - `ocr_kid_modulus`: `"mod10"` (Luhn, default) or `"mod11"`.
  - Editable from `/organisasjon/#selskap` and through the shared
    «KID-innstillinger» dialog/panel (`lib/ocr_kid_settings.ts`) on `/faktura/`
    (Avansert & Innstillinger), `/betalinger/` (OCR og camt.054), and the live
    signed-in card on `/kid-og-ocr/`.
- Manual KIDs typed on an invoice are also checked against the receiving bank
  account's configured `ocr_kid_length` and `ocr_kid_modulus` (non-blocking
  `advarsel` on mismatch).

`GET /faktura/neste-nummer` accepts optional `?on=YYYY-MM-DD` and
`?bank_account_id=<id>` to preview the number and KID the next issue would
produce for that account, so the form can show it. It **reserves nothing**:
reserving on sight would let an abandoned draft take a number out of the series,
which is the gap § 5-1-3 is about, so the interface labels what it shows as a
preview.

A kreditnota gets no KID: it reverses a payment rather than asking for one.

### § 5-1-5: separate presentation

Taxable, zero-rated and exempt sales must each appear and be summed *for
themselves*, and each rate separately. This is one grouping (by VAT category
and rate), and it is the same structure EN 16931 wants as `TaxSubtotal`, so
`myntos.domain.faktura.totals.breakdown` serves the regulation and the standard
with one computation instead of two that could disagree.

## § 5-2: when, and how it is corrected

- **§ 5-2-2**: issue *snarest mulig og senest en måned etter levering*. Past the
  deadline this system **warns** and issues anyway: the document is late either
  way, and refusing would leave the sale undocumented, which is the worse breach.
- **§ 5-2-7**: a sales document being replaced or adjusted is corrected by a
  **kreditnota**. There is therefore no edit and no delete path for an issued
  document. The credit note is issued immediately (never a draft) and carries a
  `BillingReference` back to the original invoice:
  - **Full kreditnota (1-click default):** when no custom lines are supplied and
    no credit note has been issued for the invoice yet, copies the original's
    lines and document discount at the original's rates and reverses through
    `posting.build_reversal` (`reverses_transaction_pk` set).
  - **Partial kreditnota (`delkreditnota`):** custom `lines` (subset of lines,
    smaller quantities, or reduced prices, with optional document discount) post
    a mirrored `SALG` voucher debiting revenue and output VAT and crediting
    account `1500` (`settles_document_pk` linked via `credits_document_pk`).
    Multiple partial credit notes are permitted against one invoice as long as
    the cumulative credited gross total never exceeds the original invoice's
    payable total (`remaining_creditable`). `payments.settlements()` deducts
    issued credit notes from open receivables automatically and transitions the
    invoice to `kreditert` once credited in full.

## EHF / Peppol BIS Billing 3.0

EHF is Norway's profile of Peppol BIS Billing 3.0, itself a CEN **EN 16931**
implementation on **OASIS UBL 2.1**. `myntos.domain.faktura.ehf` writes it
directly, for the same reason `myntos.storage.sigv4` signs its own requests.

Fixed identifiers:

```
CustomizationID  urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0
ProfileID        urn:fdc:peppol.eu:2017:poacc:billing:01:1.0
```

Norwegian orgnr is Peppol scheme **0192**; that identifier is what an access
point routes on, which is why a B2B invoice without the buyer's orgnr cannot be
delivered and the compliance check says so.

Things that bite:

- **UBL is `xsd:sequence`.** Right elements in the wrong order is an invalid
  document. `Invoice` and `CreditNote` do not share an order.
- **Root namespace.** ElementTree's `default_namespace=` cannot be used: it
  rejects unqualified *attribute* names, and `currencyID`, `schemeID` and
  `unitCode` are all unqualified. The root is built with a literal `xmlns`
  attribute instead.
- **Zero-rate categories need a reason** (BR-E-10, BR-G-10, BR-AE-10),
  **except `Z`, which must not have one** (BR-Z-10): a zero rate is a rate, not
  an exemption. The PDF prints the reason for `Z` anyway; the XML leaves it out.
- **Category `O` cannot be mixed** (BR-O-11). Norwegian *unntatt* omsetning is
  therefore mapped to `E`, which is mixable, not to `O`.
- **One `cbc:Note`** (PEPPOL-EN16931-R002). The markings (Foretaksregisteret,
  omvendt avgiftsplikt, Kreditnota) and the free text are joined into it, one
  per line. A kreditnota for an AS used to carry three and would have been
  refused.
- **A buyer reference or an order reference is mandatory** (PEPPOL-EN16931-R003),
  though nothing in § 5-1 asks for either and most small buyers never give one.
  When the document has neither, `BuyerReference` says `Ikke oppgitt`, not the
  buyer's name or our invoice number, because BT-10 is the *buyer's* routing key
  and a plausible value that is not theirs would be routed on as if it were.
- **`OrderReference/ID` is the buyer's PO (BT-13) and nothing else.** Until
  December 2026 a draft made from a quote carried the quote number there and
  one made from hours the project code, so a buyer matching invoices to
  purchase orders received a "PO" they never issued. Our quote/order number is
  now `SalesOrderID` (BT-14) in the same element, with `ID` set to `NA` when
  there is no PO, as BIS 3.0's `sales-order-example.xml` does; the project code
  is `ProjectReference` (BT-11), on invoices only, because UBL's CreditNote has
  no such element. `NA` is never used to satisfy R003 in our own reasoning: the
  `Ikke oppgitt` fallback above looks at the real PO only.
- **Foretaksregisteret is a tax registration, to Peppol.** NO-R-002 reads the
  word from `PartyTaxScheme` with scheme `TAX` (BT-32), not from a note. It is
  written there and in the note.
- **A seller outside Merverdiavgiftsregisteret states its orgnr as BT-32.** Its
  lines are category `E`, and BR-E-02 refuses an `E` line from a seller with no
  tax identifier at all. The orgnr is the identifier Skatteetaten knows it by;
  XRechnung does the same for the German Kleinunternehmer with the Steuernummer.
  A seller in Foretaksregisteret already has the marking in that slot, and
  UBL-SR-13 allows one.
- **No buyer orgnr, no Peppol document** (PEPPOL-EN16931-R010). The buyer's
  `EndpointID` is mandatory, and for a buyer without a Norwegian orgnr (a
  consumer, or typically a foreign business), there is nothing honest to put in
  it. The XML is still produced (it is the frozen record of what was issued),
  but it fails R010, and the compliance check is what stops it being sent to a
  business: a warning now, blocking from 2027-01-01. The validation test pins
  both halves, so the refusal cannot be loosened by making the XML look valid.
- **Embedded supporting attachments (`cac:AdditionalDocumentReference`).** Files
  attached to a draft (`InvoiceExtraAttachment`) before issue with a
  Peppol-allowed MIME type (`PEPPOL-EN16931-CL001`: `application/pdf`,
  `image/png`, `image/jpeg`, `text/csv`, `.xlsx`, `.ods`) are loaded from
  storage before numbering and embedded Base64-encoded inside
  `cac:AdditionalDocumentReference` (placed after `cac:BillingReference` and
  before `cac:AccountingSupplierParty` in both `Invoice` and `CreditNote`),
  with case-insensitively deduplicated filenames. Embedded attachments are
  capped at 10 MB per file and 15 MB raw total (~20 MB Base64), stamped
  `included_in_ehf = True`, and locked against deletion (409
  `locked_ehf_attachment`) so the stored attachment list matches the frozen
  XML. `SalesDocument.ehf_xml` is SQLAlchemy `deferred` (with a SQL
  `ehf_xml IS NOT NULL` presence property) so invoice listings never transfer
  multi-megabyte XML payloads unless explicitly undeferred. Non-Peppol formats
  such as `image/webp` trigger a compliance warning on business drafts and stay
  portal/email-only; attachments uploaded *after* issue remain portal/email-only
  and deletable.

### Validation against the published rule sets

`backend/tests/test_faktura_ehf_validation.py` runs what the real code path
produces (company, draft, issue and kreditnota over HTTP, then the frozen XML
off the download endpoint) through the three validators an access point runs:

| Layer | Artefact | Version |
| --- | --- | --- |
| Syntax | OASIS UBL 2.1 XSD (lxml) | UBL 2.1 OS |
| Semantic model | CEN EN 16931 UBL Schematron, CEN's own compiled XSLT (Saxon-HE) | 1.3.16 |
| Peppol + Norwegian rules | Peppol BIS Billing 3.0 Schematron, compiled with SchXslt (Saxon-HE) | 3.0.21 |

Vendored unmodified under `backend/tests/fixtures/ehf/`, with sources,
licences and checksums in the README there. SAF-T output is validated the same
way, against vendored schemas with the official examples as a control
([saf-t.md](saf-t.md#what-myntos-does-built-2026-10-09), **Tests**).

Shapes covered: every rate and zero category on one invoice, zero-rated alone,
fractional quantities with a four-decimal price and a discount (including 100 %
line discounts), document-level percentage discounts and fixed NOK discounts
allocated proportionally across mixed VAT buckets (`cac:AllowanceCharge` with
reason code `95` and `cbc:AllowanceTotalAmount`), reverse charge, full and
partial kreditnota referencing the original invoice via `BillingReference`
(with and without document discounts), embedded supporting attachments
(`cac:AdditionalDocumentReference` with PDF, PNG, JPEG, CSV, XLSX, ODS,
descriptions and duplicate-filename deduplication), payment means with and
without KID, a seller outside the VAT register, a seller in Foretaksregisteret,
and the buyer-without-orgnr case above.

Two controls keep the test honest. Every official Peppol example (and the
Norwegian national example) must pass: if one fails, the validator is broken,
not the generator. And a deliberately broken document must fail at each layer
(BR-CO-16, PEPPOL-EN16931-R010, an XSD sequence error), because a validator
that passes everything is worse than none.

**When Peppol publishes a new release** (twice a year, May and November), drop
the new `.sch` and examples in a new versioned directory, point the test at it,
and fix what fires. The release notes say which CEN version it adopts.

### Warnings left standing

Fatal findings are all fixed. One warning is accepted, and the test fails on
any other:

- **NO-R-002** ("most invoice issuers are required to append
  Foretaksregisteret") fires for every seller *not* in Foretaksregisteret.
  § 5-1-2 requires the word only of the forms registered there (AS, ASA, NUF);
  an enkeltpersonforetak outside the register that wrote it would be stating
  something untrue on its own invoice.

The XML is **frozen at issue** and stored on the row. From 2027 it *is* the sales
document for a business customer; a document rebuilt on every download is one
that can quietly differ from what was sent.

### Transmission

Myntos **produces** the EHF file here and **sends** (and receives) it elsewhere:
the frozen `ehf_xml` goes, unchanged, to Ademico, which carries it over Peppol
to the buyer's orgnr. Who may register, opt into receiving and send, why it is
never e-mail, and what is still owed before a customer relies on it
are in [peppol.md](peppol.md). A deployment without an access point offers the
file to download, to be handed to whatever channel the business already uses.

## The PDF

`myntos.domain.faktura.pdf` writes the readable copy with no PDF library: a
fixed layout in the base-14 Helvetica, which every conforming reader has, so
no fonts are embedded. It is filed into the append-only bilag archive at issue,
because bokføringsloven § 13 wants the document readable for five years and XML
is not what a person opens in 2031.

Text is **WinAnsi (cp1252)**, not UTF-8: a base-14 Type1 font maps single
bytes, and UTF-8 produces mojibake on exactly æ, ø and å.

- **Languages (`nb` and `en`)**: `SalesDocument.language` defaults to `"nb"`
  (and inherits `Party.invoice_language` when set on a customer). Setting
  `"en"` renders clean English headings, column headers, totals and payment
  instructions while retaining mandatory Norwegian § 5-1 legal disclosures
  (`Org.nr. … MVA`, `Foretaksregisteret`, reverse-charge wording).
- **Company logo (`domain/faktura/logo.py`)**: an optional PNG, JPEG or WebP
  logo (capped at 2 MB, magic-byte validated and normalised to baseline RGB JPEG
  in an isolated child process) is stored in `DocumentStorage` and embedded as
  a pure-Python PDF Image XObject (`/DCTDecode`, `/DeviceRGB`) in the top-left
  header of newly rendered and archived invoice, credit note, quote, packing
  slip and payment reminder PDFs, and reused via `GET /api/v1/companies/logos`
  to represent each company in the web company selector.

## Recurring invoice templates

`myntos.domain.faktura.recurring` manages `RecurringInvoice` templates
(`maanedlig`, `kvartalsvis`, `halvaarlig`, `aarlig`) with `Decimal`-string line
specs. Generating from a template (`POST .../faste-fakturaer/{id}/generer` or
batch `POST .../faste-fakturaer/generer-forfalte`) always creates a normal
draft `SalesDocument` and advances `next_issue_date` cleanly (auto-pausing once
past `end_date`). It never silently issues or transmits over Peppol.

## Reminders, statutory default interest, and bad-debt write-offs

`myntos.domain.faktura.reminders` and `myntos.domain.faktura.reminders_pdf`
extend issued sales invoices with Norwegian receivables follow-up:

- **Three notice levels** (`betalingspaminnelse`, `purring`, `inkassovarsel`),
  enforcing inkassoforskriften §§ 1-2 and 1-3 (fee allowed earliest 14 days
  after due date and 14 days after any prior fee-bearing notice, capped at
  1/20 of the date-effective `inkassosats` rounded half-up to whole kroner:
  `35.00 kr` in 2020-2025 on `700 kr`, `38.00 kr` from 2026 on `750 kr`; max
  two fee-bearing notices per invoice) and inkassoloven § 9 (inkassovarsel
  allowed >= 14 days after due date, mandatory >= 14-day payment deadline, and
  mandatory collection warning wording printed on the PDF).
- **Statutory default interest** (`forsinkelsesrente`, forsinkelsesrenteloven
  § 3): date-effective half-yearly rate table (2024 H1 through 2026 H2),
  computed daily with `Decimal` as `(principal * annual_rate * days) / 365`,
  strictly on unpaid invoice principal (never compounding prior fees or
  interest) and billed incrementally across reminders.
- **PDF archiving & VAT-exempt booking**: every reminder renders a pure-Python
  WinAnsi PDF archived in append-only `DocumentStorage` (included in complete
  repatriation ZIP exports and purged on retention expiry). Non-zero fees and
  interest post a balanced VAT-exempt voucher in `SALG` (debit `1500` with
  `party` and `settles_document_pk`, credit `3900` fee / `8050` interest) so
  customer payments and kundespesifikasjon include the charges automatically.
- **Bad-debt write-off** (`POST .../faktura/{document_id}/tapsfor`): posts an
  immutable `SALG` voucher crediting `1500` (moving the invoice to
  `payment_state = tapsfort`), debiting `7830 Tap på fordringer`, and
  reclaiming output VAT proportionately on `2710` with
  `vat_specification = tapPåKrav` (mval. § 4-7) when VAT-registered, so the
  MVA-melding reports the deduction directly without double-counting under
  `/mva-justeringer/`.

## Foreign-currency settlement, overpayments, and credit-note refunds

`myntos.domain.faktura.payments` handles three receivables settlement flows on
top of standard full and partial NOK payments:

- **Agio (8060) / Disagio (8160) on foreign-currency invoices**: `POST
  .../faktura/{id}/innbetalinger` accepts `paid_nok` (actual NOK received in
  bank) and optional `settled_foreign_amount` (defaults to the remaining foreign
  balance). On final settlement, exact remaining NOK on `1500` is relieved so
  `1500` zeroes cleanly, and `paid_nok - settled_receivable_nok` posts VAT-free
  to `8060 Valutagevinst` (Cr) or `8160 Valutatap` (Dr).
- **Customer overpayments (`allow_overpayment: true`)**: by default paying more
  than `outstanding` is refused (`payment_exceeds_outstanding`). When
  `allow_overpayment=true` is explicitly supplied, `1500` is credited up to the
  open receivable (closing the invoice as `betalt`) and the excess is credited
  VAT-free to `2900 Forskudd fra kunder` (auto-seeded on demand) with the
  customer's `party_id`.
- **Credit-note refunds (`POST .../faktura/{credit_note_id}/refusjon`)**: posts
  an immutable `refusjon_kreditnota` voucher in `KONTANT` (`Dr 1500` with
  customer `party_id` and `settles_document_pk = credit_note.id` / `Cr 1920` or
  `1900`, plus realized `8060`/`8160` for FX credit notes), capped at the
  credit note total and fully reversible.

## Editable invoice date and atomic date change (`/endre-dato`)

Drafts accept an optional `issue_date` (`Fakturadato`, defaulting to today at
issue; `POST .../utsted` also accepts an optional `{"issue_date": "YYYY-MM-DD"}`
body). `check_with_books()` enforces open financial years and unlocked monthly
periods (`period_locks`) as blocking checks, and emits warnings for:

- **bokføringsforskriften § 5-1-3 tredje ledd**: backdating a new sales document
  outside the first 15 Norwegian business days of the month (calculated with
  `myntos.core.holidays.is_norwegian_business_day`) or to any date other than
  the last calendar day of the preceding month (when delivered by then).
- **merverdiavgiftsloven § 15-10 tredje ledd**: dating a VAT-bearing invoice
  earlier than its `delivery_date`.
- **Filed MVA terms** (`MvaFiling` with status `sendt`, `mottatt`, or
  `annet_program`) and non-chronological dates within the same year.

For an already-issued invoice (`POST .../faktura/{id}/endre-dato/forhandsvis`
and `POST .../faktura/{id}/endre-dato`), Myntos preserves statutory immutability
(bokføringsforskriften § 5-2-7 and GBS 1 *Kreditnota*) by executing one atomic
transaction:

1. Issues a full `kreditnota` dated **today** (GBS 1; never backdated).
2. Creates and issues a replacement `faktura` copied from the original (carrying
   any extra EHF attachments) with the chosen `issue_date`, shifted `due_date`,
   new gapless document number, fresh KID, frozen EHF XML, archived PDF, and
   `SALG` voucher on `issue_date`.
3. When standing customer payments exist on the original invoice, posts one
   balanced `omforing_innbetaling` voucher in `SALG` (`Dr 1500` relieving the
   credited invoice / `Cr 1500` settling the replacement invoice, plus realized
   `8060`/`8160` if an FX rate changed) so `1920`/`1900` and bank reconciliation
   remain untouched.

## Known gaps

- **Document-level charges (surcharges)** are not modelled; line-level discounts
  (0 to 100 %) and document-level discounts (percentage or fixed NOK ex VAT) are
  supported and Schematron-validated.
- **A buyer without a Norwegian orgnr cannot be addressed in Peppol** (above).
  Foreign buyers need their own Peppol participant id (another EAS scheme) on
  the party before their EHF can validate or be sent.
- *(Resolved 2026-11-25)* **Ademico PROD DPA:** Annex 2 Data Processing
  Agreement was countersigned 2026-11-25 and Ademico Software is listed as a
  subprocessor on `/personvern/` and `/databehandleravtale/` ([peppol.md](peppol.md)).
- *(Resolved)* **Per-account KID-avtale:** `ocr_enabled`, `ocr_kid_format`,
  `ocr_kid_length`, and `ocr_kid_modulus` are modelled per bank account (see
  «Per-account OCR opt-in & KID format» above).
- *(Settled 2026-09-29)* **Exemption thresholds (`bokføringsforskriften § 1-2`):**
  the `< 50 000 kr` non-VAT, non-accounting-obligated exemption applies only
  when the seller's invoicing system lacks built-in e-invoicing; because Myntos
  ships built-in EHF, no turnover-threshold exemption applies to Myntos users.
