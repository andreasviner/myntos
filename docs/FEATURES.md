# What is missing: features the other programs have

A ranked list of everything Fiken, Tripletex and the other Norwegian programs
(PowerOffice Go, 24SevenOffice, Conta, Visma eAccounting, Uni Economy / DNB
Regnskap, Duett, Finago, Luca Regnskap) offer that Myntos does not (or only
partially covers). Originally compiled 2026-10-10 and refreshed **2026-11-30**
after Waves 1–4 shipped most of the original backlog. Sources are at the end.

**How this differs from [ROADMAP.md](ROADMAP.md).** The roadmap is what is
being built, phase by phase (and Wave 5+ in the pipeline), and why it was built
the way it was. This file is the backlog behind it: the whole remaining gap,
most important first. Original item numbers `#1`–`#68` are preserved so existing
cross-references in the roadmap and codebase never break; fully shipped items
are listed in [Shipped from this backlog](#shipped-from-this-backlog) at the
end, and newly identified gaps start at `#69`.

## How the order was decided

1. **The law, with a date on it.** Things a Norwegian AS or ENK must be able
   to do, where the alternative to the accounting program has been closed.
   Without these Myntos is not an accounting program for that company at all.
2. **What a business needs before it will switch.** Every competitor has it,
   the customer uses it every week, and its absence is the first thing they
   notice.
3. **Daily convenience.** Widely offered, saves real time, but a company can
   run its books without it.
4. **Where Myntos could be better, not just equal.** Things competitors
   charge extra for or do badly, and things Myntos's own rules (EEA, Løynd,
   immutable vouchers) make it good at.
5. **Niche and industry modules.** Real demand, but from a segment.

Inside a tier, items are ordered by how many customers they touch.

## What Myntos already has (not in the gap tables)

- **Identity, tenancy & access:** Email/password (Argon2id), TOTP 2FA with
  recovery codes, WebAuthn passkeys, Google, Microsoft, Apple and BankID
  (through a broker, built and awaiting Idura activation), address confirmation,
  password reset, self-service sessions and GDPR account/company erasure;
  company-as-tenant with roles (`owner`, `admin`, `regnskapsforer`, `member`,
  `viewer`, read-only `revisor`, sales-only `faktura` and `tilbud`, and
  zero-books `ansatt`), invitations, multi-client `/klienter/` portfolio
  overview, Altinn 3 client delegations, company setup from Enhetsregisteret,
  and ID-porten / Altinn 3 systembruker onboarding.
- **Core bookkeeping & bilag:** Cash-flow register (`/kontantstrom/`) with type
  catalogue, gross-to-net VAT split, composite multi-line entries, manual
  vouchers (`/manuelt-bilag/` + batch API), dimensions (`/avdelinger/`),
  editable kontoplan (`/kontoplan/`), monthly accruals (`/periodisering/`),
  monthly period locks and exportable chronological event log (`/perioder/`),
  append-only bilag archive (PDF, PNG, JPEG, WebP, GIF, HEIC with EXIF-stripped
  thumbnails), Løynd KI bilag reading in the EEA (with foreign-currency
  receipts at Norges Bank's rate), unified «Mottatt» inbox (`/innkommende/`)
  combining received Peppol EHF and per-company `@myntos.no` email intake, and
  private Expo iOS/Android companion app (`myntos-mobile`) with biometric
  login, receipt scanning, offline queue, KI chat, weekly `timelister` &
  stopwatch, native GPS kjørebok, private outlays & travel claims, native
  `attestering` & AI `godkjenning` approvals, mobile invoicing & quotes, and
  employee self-service (`/min-lonn`, `/fravaer`, `/vakter`).
- **Sales, receivables & purchases:** Products register (`/produkter/`), quotes
  and order confirmations (`/tilbud/`) with 1-click invoice conversion, full
  project accounting, WIP, margin & employee timesheets (`/timer/`,
  `/timelister/`), § 5-1 compliant invoicing
  (`/faktura/`) with gapless numbering, EHF / Peppol BIS Billing 3.0 sending
  and receiving via Ademico, KID generation, full and partial kreditnota, line
  and document discounts, English PDFs, company logo, customizable recurring
  invoice templates (with live PDF + email/EHF preview, dynamic period
  placeholders, execution history, and opt-in automatic drafts or automatic
  issuing and delivery via EHF over Peppol and EEA email), foreign-currency
  customer invoicing (Norges Bank midkurs, § 5-1-1
  nr. 6 NOK VAT restatement, dual TaxTotal, IBAN/BIC, agio/disagio), payment
  settlement (full, partial, 1-to-many bank match, `2900` overpayments,
  credit-note refunds), manual statutory reminders (`betalingspåminnelse`,
  `purring`, `inkassovarsel`, `forsinkelsesrente`) and bad-debt write-off
  (`7830`), unpaid supplier invoices/credit notes/prepayments on `2400`
  (`/leverandorfaktura/`), and configurable purchase/expense approval flows with
  two-person double approval (`/attestering/`).
- **Bank, payments, settlements & cash:** live Open Banking / PSD2 bank
  integration via ZTL Payment V2 (`/organisasjon/#bankintegrasjon`, `/bank/`,
  `/leverandorfaktura/`, `/lonn/`, `/mva/`, `/meldinger/`, dashboard &
  `/likviditet/`): 90 Norwegian banks, live booked/available balances, scheduled
  AIS sync up to 4×/day (PSD2 RTS Art. 36(5)), direct BankID domestic/FX/payroll/
  supplier/MVA/tax payments, `EndToEndId` reconciliation & 1-click booking,
  and signed webhooks (available on paid plans in production; open in sandbox /
  self-hosted); permanent `0 kr` manual `camt.053` import (`/bank/`), Nets OCR /
  `camt.054` KID matching, and ISO 20022 `pain.001`/`pain.002` payment batches
  (`/betalinger/`); Vipps/Stripe/Klarna/Zettle/SumUp/Shopify CSV settlements
  and daily cash Z-reports (`/oppgjor/`).
- **Payroll, travel & expenses:** Fixed and variable-line payroll (`/lonn/`)
  implementing the 2026 forskuddstrekk reform, AGA zones, tabelltrekk/prosent/
  frikort/kildeskatt, electronic Skattekort, feriepenger (incl. 60+ 6G cap and
  June settlement), OTP, NAV sick/parental refund tracking, payslip &
  Sammenstillingsoppgave PDFs, A-melding A02/A03/A07 (`/amelding/`) including
  employee, employment (`arbeidsforhold`), settings and reconciliation
  bootstrap from Skatteetaten A07 (live API or Altinn JSON/XML upload), domestic
  travel claims, employee outlays and ENK kjørebok (`/reise/`) wired into
  payroll and A02.
- **Tax, statutory filings & year-end:** MVA-melding (`/mva/`) with two-næring
  support, `omvendtAvgiftsplikt`, deterministic pre-filing deviation checks,
  `/mva-justeringer/`, production Altinn filing, live Altinn/Skatteetaten
  submission sync and `mvaMeldingDto` XML import with line-by-line ledger
  comparison; SAF-T 1.30/1.40 export and import (`/saft/`, `/tidligere-program/`)
  plus flat CSV/Excel sales invoice & expense import (no debit/credit required),
  full repatriation ZIP, OOXML Excel workbooks and § 7-5 EEA notice; opening balance (`/inngaende-balanse/`),
  fixed-asset register (`/anlegg/`) with saldo groups `a`–`j` + `c2`, monthly
  straight-line depreciation and write-downs, loans & AS dividends (`/laan/`),
  securities & formue valuations (`/verdipapirer/`), year-end closing &
  deferred tax (`/arsavslutning/`), AS and ENK skattemelding with
  næringsspesifikasjon (`/skattemelding/`), aksjeeierbok and RF-1086
  (`/aksjonaer/`), årsregnskap RR-0002 to Regnskapsregisteret (`/aarsregnskap/`),
  statutory reports (`/regnskap/`), reconciliation center with auditor ZIP &
  guided tax bookings (`/avstemming/`), deadlines with Norwegian holidays,
  Skatteetaten Frister API & `.ics` feed (`/frister/`), and Altinn Dialogporten
  + Skatteetaten Krav og betalinger (`/meldinger/`).
- **Analyse, KI, Help & API:** `/analyse/` with charts, background KI
  categorisation, «Dyp analyse» and «KI-revisor» anomaly review; `/ki/`
  multi-thread chat with inline charts; P&L, balance sheet, liquidity, scenario
  and dimension budgets (`/budsjett/`); multi-month cash flow forecast
  (`/likviditet/`); Kontohjelp, Regnskapsordbok & `? Hjelp` contextual drawer
  (`/kontohjelp/`); public OpenAPI 3.1 developer portal (`/api/`), agent keys
  with `/godkjenning/`, OAuth 2.1 + Remote MCP (`/oauth-godkjenn/`,
  `/api/v1/mcp`), developer sandbox companies (`/utvikler/`), invoicing
  integration keys, `Idempotency-Key`, and live 12-event HMAC-signed webhooks
  (`/webhooks/`).
- **Farming add-on (`landbruk`):** NIBIO accounts & categories, livestock/feed
  year-end valuation (`/buskap/`), private uttak (`/private-uttak/`), farm tax
  cards (`jordbrukskonto`, `skogOgToemmerkonto`, `jordbruksfradrag` + spouse
  split), and dual VAT returns ([landbruk.md](landbruk.md)).

---

## Tier 1: The law, with a date on it

All original AS and ENK statutory items (`#1`–`#8`) are now **built** (see
[Shipped from this backlog](#shipped-from-this-backlog); remaining operational
smoke tests and DPA sign-off live in [ROADMAP.md](ROADMAP.md)). Statutory
support for other Norwegian legal forms (DA/ANS, NUF, SA, Stiftelse, Forening)
is tracked under `#61`, and RF-1321 / RF-1199 under `#62`.

---

## Remaining open gaps (external integrations, agreements & mobile repo)

> **Wave 5–9 code delivery (2026-11-30):** All self-contained product features from Waves 5–9 (`#11`, `#16`, `#17`, `#19`, `#23b`, `#25`, `#26`, `#30`, `#32`, `#40`, `#46`, `#50`, `#51`, `#53`, `#54`, `#56`, `#58`, `#59`, `#60`, `#61`, `#62`, `#66`, `#67`, `#68`, `#69`, `#70`, `#71`, `#72`, `#73`, `#74`, `#76`, `#77`, `#78`, `#79`, `#80`, `#82`, `#83`, `#85`, `#86`, `#88`) are now built in code and moved into [Shipped from this backlog](#shipped-from-this-backlog) below. The items left in the tables below are strictly those that require **external commercial agreements, licensed aggregator/partner credentials, government Maskinporten scope approvals, legal certification, or the separate private `myntos-mobile` repository**.

## Tier 2: Remaining commercial / external-provider switchers

| # | Feature | What remains (external dependency) | Who has it |
|---|---|---|---|
| 15 | **Debt collection API hand-off** *(auto-purring & inkasso export built)* | Direct API partner agreements with Norwegian inkasso agencies (Kravia, Kredinor, Intrum, Svea) for 1-click live case submission & status sync | All of them |
| 29 | **eFaktura 2.0 (B2C), AvtaleGiro, Vipps invoice, SMS & postal delivery** | Commercial agreements with Nets/Mastercard (eFaktura 2.0 / AvtaleGiro), Vipps MobilePay, EEA SMS gateway and print/postal dispatch partner | Fiken, Tripletex, PowerOffice Go, Conta, Uni, Luca |

---

## Tier 3 & 4: Remaining partner / government-scope / signing items

| # | Feature | What remains (external dependency) | Who has it |
|---|---|---|---|
| 81 | **Electronic signing with BankID (`e-signering`)** *(parked for now, 2026-12-13)* | Moved away from BankID signing for now; printable PDFs and online quote acceptance cover the workflow without Idura/Signicat signing brokerage | Tripletex (Penneo), PowerOffice Go, Fiken |
| 52 | **Start a company (`stiftelse`)** *(parked for now)* | Brønnøysundregistrene stiftelse API agreement + electronic signing (`#81`, parked) + bank share-capital verification partner | Fiken, Tripletex (Stiftemaskinen) |
| 39 | **Paid credit bureau checks** *(free Brreg check built)* | Commercial API contract with Creditsafe, Dun & Bradstreet (Bisnode) or Experian | Fiken, Tripletex, PowerOffice Go |
| 84 | **Cloud storage sync & scheduled archive backup** | Live OAuth apps for Dropbox, Google Drive, and Microsoft OneDrive / SharePoint | Fiken, PowerOffice / Tripletex connectors |
| 63 | **OTP pension provider API sync** | Partner API agreements with Duvi, Storebrand, DNB, Gjensidige or Nordea Liv | Fiken (Duvi), Tripletex, PowerOffice Go |

---

## Tier 5: Remaining external ecosystem & certified POS modules

| # | Feature | What remains (external dependency) | Segment |
|---|---|---|---|
| 87 | **Certified cash register / mobile POS (`kassasystem`)** | Certified counter/mobile POS software complying with kassasystemlova + SAF-T Cash Register export | Retail, salons, cafes |
| 65 | **Electrical, plumbing & trades package (`håndverker`)** | Commercial licensing for EFO / NRF wholesaler price catalogues and Boligmappa API integration | Electrical, plumbing, construction |
| 64 | **Embedded finance** | Commercial banking/lending partner agreements (factoring, Aprila overdraft, Folio business account) | Partner revenue / SMBs |

---

## Landbruk: what is left for a farm

| Feature | Law or wish | Status |
| --- | --- | --- |
| Settlements and tilskudd from Landbrukets Dataflyt | Wish (~325 000–505 000 kr/yr to join, [integrations/landbrukets-dataflyt.md](integrations/landbrukets-dataflyt.md)) | Owner's commercial decision |
| Accounts report and bank report to Dataflyt, NIBIO and the bank | Wish | Rests on Dataflyt decision |
| Backup of the bilag archive, EHF originals and SAF-T to OneDrive / SharePoint | Wish | Rests on `#84` |

*(Shipped Landbruk items: two VAT returns `#23b`, livestock/feed count `/buskap/`, fixed assets with husdyrbygg 6 % & investeringstilskudd `/anlegg/`, `jordbrukskonto` + `skogOgToemmerkonto` + `jordbruksfradrag` + spouse split, private uttak `/private-uttak/`, `kår` pay code in `/lonn/` `#72`, and physical line quantities per driftsgren on `/toll-og-mva/` `#58`.)*

---

## Shipped from this backlog

Original `#1`–`#68` items whose core feature has shipped (preserved here with
their original numbers so all cross-references in `ROADMAP.md`, docs and code
comments remain unambiguous):

| # | Feature | Built | Where / Notes |
|---|---|---|---|
| 1 | Send and receive EHF over Peppol | 2026-11-25 / 28 | Ademico Software ([integrations/peppol.md](integrations/peppol.md)); DPA (Annex 2) countersigned 2026-11-25, listed on `/personvern/` & `/databehandleravtale/` |
| 2 | Skattemelding for AS and ENK, with næringsspesifikasjon | 2026-10-22 / 11-28 | `/skattemelding/`, `/verdipapirer/` ([integrations/skatteetaten.md](integrations/skatteetaten.md)); TT02 ENK smoke test pending |
| 3 | Aksjonærregisteroppgaven (RF-1086) | 2026-11-27 | `/aksjonaer/`, `/organisasjon/#altinn` ([integrations/aksjonaer.md](integrations/aksjonaer.md)) |
| 4 | Årsregnskap to Regnskapsregisteret (RR-0002) | 2026-11-28 | `/aarsregnskap/` ([integrations/aarsregnskap.md](integrations/aarsregnskap.md)); BankID minutes e-signing tracked in `#81` |
| 5 | Statutory reports and specifications | 2026-11-28 | `/regnskap/`, `/bilag/` (PDF + Excel CSV) |
| 6 | Settle invoices against payments (`kundereskontro`) | 2026-11-19 / 29 | `/faktura/`, `/bank/` (full, partial, 1-to-many, `2900` overpayments, credit-note refunds, `7830` bad-debt write-off) |
| 7 | Fixed assets and depreciation (`anleggsregister`) | 2026-10-15 / 11-29 | `/anlegg/` ([anlegg.md](anlegg.md)); per-næring/kommune saldo tracked in `#83` |
| 8 | Prove MVA filing in production | 2026-11-02 | Filed live in production ([integrations/mva.md](integrations/mva.md)) |
| 9 | Live bank integration (PSD2 / Open Banking via ZTL Payment V2) | 2026-12-12 | `/organisasjon/#bankintegrasjon`, `/bank/`, `/leverandorfaktura/`, `/lonn/`, `/mva/`, `/meldinger/`, `/likviditet/`, `/avstemming/`, `/klienter/` ([integrations/ztl.md](integrations/ztl.md)); 90 Norwegian banks, live balances, scheduled AIS sync (max 4×/day), direct BankID domestic/FX/payroll/tax payments, `EndToEndId` 1-click booking, webhooks (paid plans in production; `camt.053`/OCR/`pain.001` remain `0 kr` forever) |
| 10 | Supplier invoices and unpaid purchases (`leverandørreskontro`) | 2026-11-28 / 29 | `/leverandorfaktura/` (`2400`, prepayments, credit notes); non-NOK supplier invoices tracked in `#74` |
| 12 | Inbox for incoming documents (`Mottatt`) | 2026-12-16 | `/innkommende/` (EHF + `@myntos.no` email intake + direct upload `last-opp`, HTML/plain-text receipt-to-PDF rendering, 30-day 300-item FIFO `Søppelpost` quarantine, duplicate detection `Mulig duplikat`, trust-tier 500/hr cap + `masseimport` override, zero-approval `mottak/antall` counts, approval-gated external agent reads + direct built-in KI reading, [integrations/mottak.md](integrations/mottak.md)); cloud-drive sync in `#84` |
| 13 | Receive EHF | 2026-11-25 | Opt-in ELMA registration + Ademico webhook + `/innkommende/` |
| 14 | Payroll and a-melding (core MVP) | 2026-11-29 | `/lonn/`, `/amelding/` (2026 forskuddstrekk reform, AGA zones, Skattekort, feriepenger, OTP, variable lines, travel payout, NAV refunds, A02/A03/A07); extensions in `#70`, `#71`, `#72`, `#76` |
| 18 | Mobile receipt capture (`myntos-mobile`) | 2026-11-29 | Private Expo iOS/Android app + biometric API (`/konto/`); additional mobile modules in `#75` |
| 20 | Accruals (`periodisering`) | 2026-11-29 | `/periodisering/` (`1700`, `2970`/`2900`, `PERIOD` journal) |
| 21 | Period locking and event log | 2026-11-29 | `/perioder/` (central `409 period_locked`, CSV audit log) |
| 23 | Accountant and auditor access (core) | 2026-11-29 | `revisor` role, `/klienter/`, Altinn client delegations; full bureau workspace in `#82` |
| 23a | Manual vouchers (`manuelt bilag`) | 2026-10-15 | `/manuelt-bilag/` + batch API |
| 24 | Products register | 2026-11-29 | `/produkter/` |
| 27 | Partial kreditnota, discounts, English PDF, logo | 2026-11-29 | `/faktura/` (Schematron-validated `AllowanceCharge` + `BillingReference`) |
| 28 | Foreign-currency customer invoicing | 2026-11-29 | `/faktura/` (Norges Bank midkurs, § 5-1-1 nr. 6 NOK VAT, dual `TaxTotal`, IBAN/BIC, `8060`/`8160`); supplier FX in `#74` |
| 31 | Bank rules and posting suggestions | 2026-11-29 | `/bank/` (`bank_rule`, starter templates, batch confirm, composite split) |
| 33 | Daily cash settlement (Z-report) | 2026-11-29 | `/oppgjor/` (`dagsoppgjør`, multi-VAT, `kassedifferanse`) |
| 34 | Travel, expenses and ENK kjørebok (domestic) | 2026-11-29 | `/reise/` (2026 Norwegian rates, outlays, ENK kjørebok, payroll/A02 link); foreign per diem / GPS / AutoPASS in `#79` |
| 35 | Budget and budget vs. actual (P&L) | 2026-11-29 | `/budsjett/` (monthly P&L budgets, variance, PDF/CSV); balance/liquidity/dimension budgets in `#80` |
| 36 | Purchase and expense approval flow (`attestering`) | 2026-11-29 | `/attestering/` (rules, 2-person double approval, optional payment blocking) |
| 37 | Dimensions (`avdelinger` / `prosjekter`) | 2026-10-15 | `/avdelinger/`, SAF-T analysis dimensions |
| 38 | Basic project time tracking and re-invoicing | 2026-11-29 | `/timer/` (projects, decimal hours, rebill outlays with markup, 1-click draft invoice); full employee `timelister` in `#70` and project accounting/WIP in `#78` |
| 41 | Forskuddsskatt and skatteoppgjør | 2026-11-29 | `/meldinger/` (Dialogporten + Krav og betalinger) and `/avstemming/` guided bookings |
| 42 | Loans, owner accounts, shares and dividends | 2026-11-29 | `/laan/`, `/verdipapirer/` |
| 43 | Reconciliation module (`avstemming`) | 2026-11-29 | `/avstemming/` (6 checks + auditor documentation ZIP) |
| 44 | Full export | 2026-11-28 / 29 | `/saft/` (complete ZIP, per-year OOXML `.xlsx`, § 7-5 EEA notice) |
| 45 | Dashboard and cash flow forecast (`likviditet`) | 2026-11-29 | `/likviditet/`, `/frister/`, `/meldinger/` + dashboard tile |
| 47 | Anomaly detection (`KI-revisor`) | 2026-11-29 | `/analyse/` (10 deterministic checks + Løynd explanation + dismissal memory) |
| 48 | MVA reconciliation with deviation detection | 2026-11-29 | `/mva/` deterministic pre-filing control card |
| 49 | Year-end and tax return included, not an add-on | 2026-11-28 | Pricing/product decision: 0 kr including AS/ENK skattemelding, RF-1086 & RR-0002 |
| 55 | Help in the product (`Kontohjelp` & `? Hjelp` drawer) | 2026-11-29 | `/kontohjelp/`, 370+ help articles in slide-over drawer, switching guides |
| 11 | In-app payment batches (`remittering`, ISO 20022 `pain.001`/`pain.002`) | 2026-11-30 | `/betalinger/` (four-eyes human approval, `pain.001.001.03` XML export, `pain.002` import) |
| 16 | Nets OCR Giro & `camt.054` incoming KID matching | 2026-11-30 | `/betalinger/` (fixed-width OCR + `camt.054` XML auto-matching & 1-click settlement) |
| 17 | Bulk CSV/ZIP migration & invoice start-number continuation | 2026-11-30 | `/toll-og-mva/` (products/parties CSV, bilag ZIP archive import, invoice start number) |
| 19 | WebAuthn passkeys & mandatory company 2FA policy | 2026-11-30 | `/konto/#passnokler`, `/byraa/` (pure-Python WebAuthn ES256/RS256 + company 2FA rule) |
| 23b | Proportional input VAT split (`forholdsmessig fradrag`) | 2026-11-30 | `/toll-og-mva/` (automated proportional VAT deduction preview & booking) |
| 25 | Customer groups, mass draft invoicing & extra invoice attachments | 2026-11-30 | `/massefakturering/` (`kundegrupper`, batch draft invoicing, extra PDF attachments) |
| 26 | Delivery notes (`pakkseddel`) & online quote acceptance | 2026-11-30 | `/massefakturering/`, `/vis-dokument/` (A4 `pakkseddel` PDF + 1-click online quote acceptance) |
| 30 | Customer invoice & quote portal (`fakturalenke`) | 2026-11-30 | `/vis-dokument/` (opaque 256-bit share links, PDF/attachments, read receipts, quote acceptance) |
| 32 | Zettle, SumUp & Shopify Payments CSV settlement parsers | 2026-11-30 | `/oppgjor/` (alongside Vipps, Stripe, Klarna CSV with VAT-free fee splitting) |
| 40 | Customs declarations & live Tolletaten Altinn 3 TVINN feed (`81`–`85`) | 2026-11-30 / 12-13 | `/toll-og-mva/` (register, XML/CSV/ZIP import, export skipping, live Altinn 3 Correspondence `deklarasjonsoversikt-altinn3` pull, 1-click booking) |
| 46 | Opt-in automatic invoice posting (`autopost`) & EHF line coding | 2026-11-30 | `/autopost/` (off by default, supplier coding rules, confidence/amount caps, audit log) |
| 50 | Standalone AS year-end checklist from SAF-T | 2026-11-30 | `/avvikling/` (guides SAF-T import -> årsavslutning -> skattemelding/RF-1086/RR-0002) |
| 51 | Actionable AI assistant proposals in `/ki/` chat | 2026-11-30 | `/ki/` (confirm-before-execute invoice, quote, cashflow & manual voucher draft cards) |
| 53 | Guided AS liquidation wizard (`avvikling`) | 2026-11-30 | `/avvikling/` (checklist, dissolution steps & board/GM resolution protocol PDF) |
| 54 | OAuth 2.1 + PKCE, Remote MCP server & developer sandbox companies | 2026-11-30 | `/utvikler/`, `/oauth-godkjenn/`, `POST /api/v1/mcp` |
| 56 | Inventory, purchasing & logistics (`lager og innkjøp`) | 2026-11-30 | `/lager/` (multi-warehouse, FIFO/weighted avg, varetelling, pick lists, PO PDF & goods receipt) |
| 58 | Fishing 11.11 % settlements & physical line quantities | 2026-11-30 | `/toll-og-mva/` (11.11 % fiskeri settlement booking & litres/kg/head per driftsgren) |
| 59 | Associations & nonprofits (`lag og forening`) | 2026-11-30 | `/forening/` (member register, batch kontingent, § 6-50 gaveinnberetning CSV/XML, momskompensasjon) |
| 60 | Group consolidation (`konsernregnskap`) & eliminations | 2026-11-30 | `/konsern/` (multi-company consolidation, eliminations, minority interest, PDF/CSV) |
| 61 | DA/ANS `deltakerfastsetting` & nonprofit year-end tooling | 2026-11-30 | `/konsern/`, `/forening/` |
| 62 | Advanced AS tax schedules, `mellombalanse` & RF-1321 XML | 2026-11-30 | `/konsern/` (SkatteFUNN, konsernbidrag, rentebegrensning, mellombalanse PDF, RF-1321 XML) |
| 66 | Control forms & HMS checklists | 2026-11-30 | `/avtaler/` (Norwegian HMS vernerunde starter template, deviations & sign-off) |
| 67 | Shift scheduling (`vaktplan / turnus`) & resource capacity | 2026-11-30 | `/vaktplan/` (weekly shifts, publish, swap requests, project capacity allocation) |
| 68 | Climate & ESG accounting (`klimaregnskap`) | 2026-11-30 | `/klimaregnskap/` (Scope 1–3 spend + activity overrides, EFRAG VSME PDF & Excel CSV) |
| 69 | Dedicated EEA outbound document email delivery | 2026-11-30 | `core/doc_mail.py`, `/massefakturering/` (EEA SMTP/HTTP transport + audit log; awaits live credentials) |
| 70 | Employee timesheets (`timelister`), `stempling` & payroll transfer | 2026-11-30 | `/timelister/` (Mon–Sun grid, stopwatch, flexitime, manager approval/lock, 1-click payroll transfer) |
| 71 | Vacation, sick leave & absence management (`ferie og fravær`) | 2026-11-30 | `/fravaer/` (`feriesaldo`, absence workflow, 16-day/week 4/7/26/52 alerts, 1-click NAV refund drafts) |
| 72 | Complete Norwegian payroll depth & employee portal (`Min lønn`) | 2026-11-30 | `/lonn/`, `/min-lonn/` (`naturalytelser`, `utleggstrekk`, custom `lønnsarter`, `styrehonorar`/`frilanser`/`kår`) |
| 73 | Multi-bank-account GL mapping, FX `camt.053` & voucher splits | 2026-11-30 | `/betalinger/`, `/bank/` (GL account per bank account, FX statements, many-to-one voucher splits) |
| 74 | Foreign-currency supplier invoices (`2400`) & year-end `valutavurdering` | 2026-11-30 | `/leverandorfaktura/` (FX bills, `8060`/`8160` realized agio/disagio, year-end revaluation) |
| 75 | Full mobile app module parity (`myntos-mobile`) | 2026-12-23 | Private Expo iOS/Android repo (`myntos-mobile`): weekly `timelister` & stopwatch, native GPS kjørebok, private outlays & travel claims, native push-linked `attestering` & AI `godkjenning` approvals, mobile invoicing & quotes (`tilbud`), and employee self-service (`/min-lonn`, `/fravaer`, `/vakter`) |
| 76 | Live NAV Inntektsmelding & Sykmelding LPS API integration | 2026-11-30 / 12-13 | `/fravaer/` (live Sykepenger, Foreldrepenger & K9/SIF LPS API sync, sykmelding import/PDF, A-inntekt comparison, direct NAV submission & status polling, plus XML/A4 PDF fallback; [integrations/nav-inntektsmelding.md](integrations/nav-inntektsmelding.md)) |
| 77 | Corporate credit cards (`firmakort`) | 2026-11-30 | `/firmakort/` (Eurocard/DNB/Nordea/Pleo/Mynt CSV, receipt matching, `2385`/`1920`, settlement) |
| 78 | Full project accounting (`prosjektregnskap`, fastpris, WIP & margin) | 2026-11-30 | `/timer/` (a-konto milestones, NOK budgets, internal cost rates, gross margin, WIP, sub-projects) |
| 79 | Foreign travel per diem (`utenlandsdietter`), FX outlays & AutoPASS CSV | 2026-11-30 | `/reise/` (country per diem rates, Norges Bank FX outlays, AutoPASS CSV import) |
| 80 | Budget scenarios, dimension budgets & balance/liquidity budgets | 2026-11-30 | `/budsjett/` (`resultat`/`balanse`/`likviditet`, scenarios, department/project dimensions) |
| 82 | Accounting bureau workspace (`byråfunksjonalitet`) | 2026-11-30 | `/byraa/` (AML/KYC, GRFS `oppdragsavtale` PDF, checklists, voucher comments) |
| 83 | MVA-kompensasjon, OSS/VOEC & per-næring/kommune fixed assets | 2026-11-30 | `/toll-og-mva/` |
| 85 | HR & personnel module (`HR / personal`) | 2026-11-30 | `/hr/` (`personalmappe`, aml. § 14-6 contract PDF, onboarding checklists, certificates, equipment) |
| 86 | CRM & sales pipeline (`salgspipeline`) | 2026-11-30 | `/crm/` (contact persons, deal stages, weighted forecast, activities) |
| 88 | Contract vault & property/lease management (`avtaler og utleie`) | 2026-11-30 | `/avtaler/` (renewal alerts, leases, SSB KPI rent indexation, batch monthly rent invoicing) |
| 89 | Company document archive (`dokumentarkiv`) | 2026-12-11 | `/dokumentarkiv/` plus inline «Dokumenter» panels on `/laan/`, `/avtaler/`, and `/parter/` (PDF, images, DOCX/XLSX/PPTX/ODT/ODS up to 25 MB, rename/refile/delete, included in complete export) |
| 57 | Live webshop, payment & POS connectors (`koblinger`) | 2026-12-18 | `/organisasjon/#tredjepart`, `/oppgjor/#synkronisert` (pluggable canonical translation layer + 8 Wave-1 adapters: Stripe, Shopify, WooCommerce, Vipps MobilePay, Klarna, Zettle, SumUp, and generic signed JSON webhook; review queue + opt-in auto-post; OAuth 2.0 hooks; `0 kr` on all plans) |

---

## Things competitors do that Myntos will not copy

- **Deleting a posted voucher.** Tripletex lets the last voucher in a series be
  deleted, permanently. Myntos corrects by reversal only (CLAUDE.md rule 3).
- **Sending books to non-EEA model providers by default.** Tripletex's
  Assistant runs on Claude, Gemini and GPT. Myntos runs all built-in KI
  strictly inside the EEA (Løynd in Norway/France for «Lite», «Medium», «Smart»,
  plus Google Cloud Vertex AI in the EU for optional «Ultra» on KI
  Pro/Ekspert; digital PDFs extract locally via `pypdf` and each level reads
  EXIF-stripped images and scanned PDFs natively) or nothing (ARCHITECTURE § KI); a custom endpoint is strictly
  opt-in by an owner/admin under `/utvikler/`.
- **ID-porten as the product login.** Digdir's terms for private customers do
  not allow it; BankID comes through a broker instead.
- **A payslip PDF whose password is the employee's fødselsnummer.** Fiken's
  default. Anyone who has the number has the payslip; Myntos never uses `fnr`
  as a PDF password or prints `fnr` on payslips.

## Price points, for planning

| | Fiken | Tripletex | PowerOffice Go | Conta | eAccounting |
|---|---|---|---|---|---|
| Base | 219 kr/mo, one plan | 199 / 309 / 479 / 669 kr/mo (Basis/Smart/Pro/Komplett, 2027), 500 vouchers/yr | 425 kr/mo + per voucher; micro 1 195–2 495 kr/yr | 209 / 339 kr/mo | 159 / 279 kr/mo (Faktura free 12 months) |
| Bank | 69 kr/mo | 79 kr/mo + 4 kr/payment | included | included | Smart only |
| Payroll | 69 kr/user/mo | 69 kr/user/mo | 195 kr + 35 kr/employee | 49 kr/employee | - |
| Year-end, AS | 1 590 kr/yr | 1 190 kr/yr | January 2027 | 1 499 kr | 109 kr/mo |
| EHF out | free | 5 kr | included | from 3.38 kr | 4 kr |
| Users | unlimited, free | per user | unlimited | - | 89 kr/extra user |

## Sources

- Fiken: [fiken.no/priser](https://fiken.no/priser), help centre index
  [hjelp.fiken.no/llms.txt](https://hjelp.fiken.no/llms.txt) (about 130
  articles read), [API spec](https://api.fiken.no/api/v2/docs/swagger.yaml).
- Tripletex: [tripletex.no/priser](https://www.tripletex.no/priser/),
  [transaksjonspriser](https://www.tripletex.no/transaksjonspriser/), help
  centre (1 714 articles indexed, about 90 read), release notes
  [produktnyheter](https://www.tripletex.no/produktnyheter/) (255 items,
  2024-01 to 2026-09), [OpenAPI spec](https://tripletex.no/v2/openapi.json).
- PowerOffice Go: [priser](https://poweroffice.no/priser),
  [årsoppgjør](https://poweroffice.no/arsoppgjor),
  [help centre](https://hjelpesenter.poweroffice.no/) (Timeregistrering, Lønn,
  Ferie og fravær, Prosjekt, Inntektsmelding, AutoPay).
- 24SevenOffice: [24sevenoffice.com](https://24sevenoffice.com/) (CRM,
  Prosjekt, 24Payroll, Self-Service, Inntektsmelding, Lager, Konsern).
- Conta: [priser](https://conta.no/priser),
  [årsoppgjør](https://www.conta.no/regnskap/arsoppgjor).
- Visma eAccounting: [priser](https://www.eaccounting.no/priser/),
  [årsoppgjør](https://www.eaccounting.no/funksjoner/arsoppgjor/).
- Finago: [priser](https://finago.no/priser) (Finago Office, Payday, Busy).
- Uni Economy / DNB Regnskap: [byråpriser](https://unimicro.no/byrapriser),
  [dnb.no/bedrift/regnskap](https://www.dnb.no/bedrift/regnskap).
- Duett: [regnskapsprogram](https://www.duett.no/regnskapsprogram).
- Luca Regnskap: [lucaregnskap.no](https://www.lucaregnskap.no/).
- The legal dates: aksjonærregisteroppgaven via system only from June 2026
  ([Skatteetaten RF-1086](https://www.skatteetaten.no/en/forms/aksjonarregisteroppgaven));
  companies' skattemelding only from a program
  ([Revisorforeningen](https://www.revisorforeningen.no/revisornytt/skattemeldingen---selskaper/));
  the duty to receive e-invoices from 2030-01-01
  ([regjeringen.no, 2026-09-25](https://www.regjeringen.no/no/aktuelt/fastsetter-overgangsregel-om-plikten-til-a-motta-e-faktura-og-skattedirektoratet-delegeres-myndighet/id3173725/));
  sending from 2027-01-01 per docs/integrations/efaktura.md.

Prices are as published in October 2026, excluding VAT. Fiken's own pages
disagree on three prices (AS year-end 1 490/1 590 kr, credit check 15/19 kr,
payroll per user or per employee); the price page's figure or the range is
shown.
