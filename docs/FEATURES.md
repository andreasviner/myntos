# What is missing: features the other programs have

A ranked list of everything Fiken, Tripletex and the other Norwegian programs
(PowerOffice Go, Conta, Visma eAccounting, Uni Economy / DNB Regnskap, Duett,
Finago) offer that Myntos does not, compiled 2026-10-10 from their product
pages, price lists, help centres, release notes and API specs. Sources are at
the end.

**How this differs from [ROADMAP.md](ROADMAP.md).** The roadmap is what is
being built, phase by phase, and why it was built the way it was. This file is
the backlog behind it: the whole gap, most important first. When work on an
item starts, it gets a roadmap entry; when it ships, it leaves this file.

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

## What Myntos already has (not in the list)

Sign-in with password, Google, Microsoft or BankID (through a broker, built
but not yet switched on), address confirmation and
password reset, sessions and account deletion; one account with many
companies, roles, invitations; company setup from Enhetsregisteret and
ID-porten confirmation of who may act for it. The kontantstrøm register with a
type catalogue, gross-to-net VAT split, KI reading of bilag (PDF, photo, HEIC)
through Løynd, foreign-currency receipts at Norges Bank's rate. Customers and
suppliers. An append-only bilag archive with thumbnails. Invoicing with
§ 5-1 checks, gapless numbering, full kreditnota, EHF generated and validated
against the XSD and both Schematrons, PDF. MVA-melding built from the ledger,
validated live in TT02, settlement onto 2740, spesifikasjon (uttak, tap på
krav, justering, tilbakeføring), VAT registration with an effective date. SAF-T
1.30/1.40 export. Bank import from camt.053 with confirmed matching. Opening
balance (typed or saldobalanse CSV), year-end closing and reopening for AS and
ENK, an editable kontoplan. Composite entries: one payment split into lines,
each with its own category and VAT (a settlement with deductions, a payout less
fees, a receipt with two rates). Manual vouchers (manuelt bilag, formerly 23a,
built 2026-10-15): accounts with debit and credit for the year-end adjustments
and reclassifications, a written reason as their documentation, review before
posting, correction and reversal with a reason. Dimensions (formerly 37, built
2026-10-15): avdelinger, prosjekter or a sorting of the company's own, one value
per dimension on a line, chosen on the register and per line of a composite
entry, the result per value by month on `/avdelinger/`, and the SAF-T file's
analysis both ways. The farming add-on (landbruk): NIBIO's
accounts, farm categories with the farm VAT rates, settlements read as sales
([landbruk.md](landbruk.md)).

---

## Tier 1 — The law, with a date on it

| # | Feature | What it means | Who has it | Why it is here |
|---|---|---|---|---|
| 1 | **Send and receive EHF over Peppol** | Deliver the EHF Myntos generates to the buyer's access point, look the buyer up in Peppol SML/SMP (ELMA), show delivery status, and receive/book supplier EHFs | Fiken (free), Tripletex (4 kr), PowerOffice, Conta, eAccounting | Mandatory for B2B sales from **2027-01-01** (receiving from 2030). **Built through Ademico** ([integrations/peppol.md](integrations/peppol.md)): sent as the invoice is issued, buyer looked up via public SML/SMP first, delivery status followed, and opt-in receiving into `/innkommende/` with direct booking and PDF archiving (ROADMAP Phase 1d) |
| 2 | **Skattemelding for AS and ENK, with næringsspesifikasjon** | Build the næringsspesifikasjon from the ledger, fetch the draft, validate, submit with the person's ID-porten login; ENK business part plus hand-off to the personal part; correction after submission | Fiken (ENK 1 290 kr/yr, AS 1 590 kr/yr), Tripletex (990 kr/yr), Conta, eAccounting, PowerOffice (ENK only; AS "January 2027") | **Companies can no longer file on skatteetaten.no**; it must come from a program. **AS built 2026-10-22, ENK built 2026-11-28, ENK farm tax cards built 2026-11-29** ([integrations/skatteetaten.md](integrations/skatteetaten.md#filing-from-myntos-built-2026-10-22), `/skattemelding/`): AS næringsspesifikasjon + `skattemeldingUpersonlig` on orgnr (filed end to end in TT02) and ENK næringsspesifikasjon + `skattemeldingPersonlig` on the owner's fødselsnummer with beregnet personinntekt, skjermingsgrunnlag, omløpsmidler (including `buskap.year_count`), farm cards (`jordbrukskonto`, `skogOgToemmerkonto`, `jordbruksfradrag` + spouse split), personal posts preserved untouched, `ikkeKomplett` hand-off to skatteetaten.no (or `komplett`), and XSD validation for 2025/2026. Open: real estate and shares in the formue and live TT02 ENK smoke test |
| 3 | **Aksjonærregisteroppgaven (RF-1086)** | An aksjeeierbok (shareholders, transfers, capital changes, dividends), the oppgave generated from it with checks, submitted via systembruker | Fiken, Tripletex, eAccounting, Uni | **Since June 2026 it can only be filed through an end-user system**, including corrections for earlier years. Every AS needs it every January. **Built 2026-11-27** ([integrations/aksjonaer.md](integrations/aksjonaer.md), `/aksjonaer/` and `/organisasjon/#altinn`): aksjeeierbok (share classes, shareholders, 10 event types), ledger account `2000` cross-check, XSD-validated RF-1086/RF-1086-U XML, Skatteetaten prefill, Altinn 3 systembruker request/approval flow, direct RF-1086 API v1.3.0 submission with archived XMLs, and `/frister/` status. Pending live TT02 verification after deploying migration `b8e4c2a19d07` |
| 4 | **Årsregnskap to Regnskapsregisteret** | Resultat and balanse from the closed year, mandatory small-company notes plus own notes, prior-year figures, board/general-meeting minutes templates, BankID signing by the board, submission via Altinn | Fiken (in the AS bundle), Tripletex (Penneo signing), Conta, eAccounting | Every AS files it after year-end. **Built 2026-11-28** ([integrations/aarsregnskap.md](integrations/aarsregnskap.md), `/aarsregnskap/`): resultatregnskap, disponeringer and balanse from the closed year with comparative prior-year figures (auto from prior year or manual overrides), mandatory small-company notes (regnskapsloven § 7-35 ff.) plus custom notes, printable årsregnskap and board/general-meeting minutes PDFs, XSD-validated RR-0002 + RR-0002-U XML (current and Jan 2027 schemas), Altinn 3 `brg/aarsregnskap-vanlig-202406` two-step systembruker preparation + ID-porten board signing (and direct ID-porten flow), archived receipts, and `/frister/` status. Pending live TT02 verification after deploying migration `c9f3a7d21e40` |
| 5 | **Statutory reports and specifications** | Resultatregnskap, balanse, saldobalanse, hovedbok, bilagsjournal, kunde- and leverandørspesifikasjon (open items, aged), MVA report; per period; PDF and Excel | All of them, in the base price | Bokføringsloven § 5 requires the bokføringsspesifikasjoner to be producible. **Built 2026-11-28** (`/regnskap/` and `/bilag/`, `domain/ledger/report.py`, `statutory.py`, `report_pdf.py`, `report_csv.py`): bilagsjournal on `/bilag/`; period-filtered and year-by-year resultatregnskap and balanse, saldobalanse (proving debit == credit with `IB`/`AVS` semantics), hovedbok (kontospesifikasjon), kunde- og leverandørspesifikasjon (open items and 5-bucket aging reconciled to 1500/2400), and MVA-spesifikasjon (SAF-T code summary + voucher lines), each with pure-Python PDF and Norwegian Excel CSV exports |
| 6 | **Settle invoices against payments (kundereskontro)** | Register a payment on an issued invoice (full, partial, overpaid, refunded, written off), from the bank line or by hand; open items closed against each other | All of them | An issued invoice posts a receivable that, until 2026-11-19, nothing in Myntos cleared. **Payments built 2026-11-19** (`domain/faktura/payments.py`): full or partial, by hand on `/faktura/` or from the bank line whose KID names the invoice, with «Ubetalt», «Delvis betalt», «Betalt», «Forfalt» and «Tapsført» on the list. **Bad-debt write-off (`tap på fordring`, konto 7830) built 2026-11-28** (`domain/faktura/reminders.py`, `POST .../faktura/{id}/tapsfor`): closes open `1500` receivable against `7830` and reclaims proportional output VAT on `2710` (`tapPåKrav`, mval. § 4-7) directly into the MVA-melding with reversal support. **1-to-many bank line matching built 2026-11-29** (`domain/bank/multi_match.py`, `POST .../bank/linjer/{line_id}/flere-fakturaer`, «Fordel på flere fakturaer» on `/bank/`): settles multiple open customer invoices on `1500` (or supplier invoices on `2400`) from one bank line in a single balanced voucher with subledger reconciliation and atomic reversal. **Overpayments (`2900 Forskudd fra kunder`) and credit-note refunds (`POST .../faktura/{id}/refusjon`) built 2026-11-29** (`domain/faktura/payments.py`, `/faktura/`): explicit `allow_overpayment` books excess to auto-seeded `2900` with customer `party_id`, and issued credit notes accept full or partial bank/cash refunds (`Dr 1500` / `Cr 1920`, capped at credit note total, reversible). Aged kundespesifikasjon built under item 5 |
| 7 | **Fixed assets and depreciation** | Asset register, monthly straight-line booking, tax depreciation by saldogruppe for the skattemelding, sale and write-down | Fiken (base), Tripletex (Smart), eAccounting (Smart), PowerOffice, Finago | Year-end and næringsspesifikasjon are wrong for any company that owns equipment. **Built 2026-10-15** ([anlegg.md](anlegg.md), `/anlegg/`): the register, saldo per group a–j with the raised h rates, investeringstilskudd, sales and the gevinst- og tapskonto, opening saldi from the old program, the year's voucher with the books following the tax figures, and `saldo.specification` for item 2. Open: monthly booking, accounting depreciation that differs from tax, write-down, a saldo per næring and kommune |
| 8 | **Prove MVA filing in production** | A TT02 test company Skatteetaten's MVA register knows, the second `process/next`, then production | (all file today) | **Proven in production 2026-11-02** (`docs/integrations/mva.md`, «Sendt og mottatt»). Open: a TT02 MVA-registered test organisation from Skatteetaten's SBS support for automated TT02 submission runs |

## Tier 2 — What a business needs before it will switch

| # | Feature | What it means | Who has it | Why it is here |
|---|---|---|---|---|
| 9 | **Live bank integration** | Daily transactions and balances from the bank via an aggregator (Aritma, ZTL), not a camt.053 download; consent renewal every 90 days | Fiken 69 kr/mo (80+ banks via Aritma), Tripletex 49 kr/mo (ZTL), PowerOffice (~40 banks), Uni (all banks via Aritma), Conta | The first question every switcher asks is "does it talk to my bank". camt upload works but nobody does it monthly |
| 10 | **Supplier invoices and unpaid purchases (leverandørreskontro)** | Register a purchase as owed with a due date, see what is unpaid, pay it later, supplier credit notes and prepayments | All of them | **Built 2026-11-28** (`/leverandorfaktura/`, `domain/leverandor/`): register unpaid supplier invoices and credit notes (single or multi-line, VAT split, optional bilag) onto `2400 Leverandørgjeld` in journal `KJOP`, derived payment state (`ubetalt` / `delvis_betalt` / `betalt` / `forfalt` / `reversert`) from `2400` lines, full/partial payment and reversal, outgoing bank-line matching and settlement in `/bank/`, direct booking of received EHF / e-mail invoices from `/innkommende/` as unpaid supplier invoices, and aged leverandørspesifikasjon export (item 5). Open: supplier prepayments |
| 11 | **Pay bills from the program** | Send supplier invoices, salary, tax and VAT to the bank for payment; approve in the program (RGB) or in the bank; status back | Fiken (bank add-on), Tripletex (4 kr/payment), PowerOffice (double approval), Uni, Duett | Pairs with 9 and 10; removes retyping KID and account numbers |
| 12 | **Inbox for incoming documents** | One place where photos, PDFs, forwarded e-mails (own address per company) and EHF land, waiting to be booked | Fiken (Innboks, Dropbox sync), Tripletex (Bilagsmottak), PowerOffice | **Built 2026-11-25** — unified «Mottatt» tab (`/innkommende/`) combining Peppol EHF and per-company `@myntos.no` email intake (`test@myntos.no` / `testas@myntos.no`), source toggle, sender identity + SPF/DKIM/DMARC security checks, optional strict allowlist mode, and direct booking ([integrations/mottak.md](integrations/mottak.md), ROADMAP Phase 2; requires deploying `infra/cloudflare/email-worker/` + `INBOUND_EMAIL_WEBHOOK_SECRET` in production) |
| 13 | **Receive EHF** | Register in ELMA, receive EHF invoices and credit notes into the inbox, pre-fill the purchase from the XML | Fiken (free), Tripletex (4 kr), PowerOffice, eAccounting | **Built 2026-11-25** via Ademico ([integrations/peppol.md](integrations/peppol.md)): opt-in ELMA registration, Ademico webhook with a 15-minute sweep behind it, `/innkommende/` inbox with booking and PDF archiving |
| 14 | **Payroll and a-melding** | Employees and employments, tax cards from Skatteetaten, payroll run, a-melding to Altinn, AGA by zone, feriepenger, OTP, payslips, annual summary, NAV refunds | Fiken 69 kr/user, Tripletex 65 kr/user, PowerOffice 195 kr + 35 kr/employee, Conta 49 kr/employee, Finago 49 kr/payslip | Any company with one employee, including the owner of an AS taking salary, files a-melding monthly. **Fixed-salary AS MVP built 2026-11-29** (`domain/lonn/`, `amelding/`, `/lonn/`, `/amelding/`, migration `e9b4c7a12f80`, skills `myntos-lonn` & `myntos-amelding`): 2026 forskuddstrekk reform (no `1950` skattetrekkskonto; direct payment to Skatteetaten `7694 05 24802` next Norwegian business day after payday), 2026 AGA zones (`1`..`5` incl. `1a` 850k fribeløp), 2026 tabelltrekk / prosentkort / frikort / kildeskatt / 50 % fallback, feriepenger (10.2-14.3 % incl. 60+ 6G cap & June settlement), Nov/Dec halv skatt, OTP, Fernet-encrypted `fnr`, electronic Skattekort fetch + manual fallback, immutable `LONN` vouchers (`5000`/`5020`/`5400`/`5401`/`5940`/`2600`/`2770`/`2780`/`2930`/`2940`/`2950`) with reversals, payslip PDFs (zero `fnr`), A02 XML + direct Skatteetaten submission + A03 payment info, A07 vs. ledger reconciliation, and annual Sammenstillingsoppgave PDFs. Open: hourly/variable shifts, travel/expense payouts (#34), and NAV sykepenger/foreldrepenger refunds |
| 15 | **Automatic reminders and debt collection** | Purring plans (dates, fees, interest at the statutory rate), manual reminder and rentenota, hand-off to Kravia/Kredinor/Intrum | All of them | Getting paid is the reason small businesses invoice from a program. **Statutory reminders, inkassovarsel and forsinkelsesrente built 2026-11-28** (`domain/faktura/reminders.py`, `reminders_pdf.py`, `/faktura/`): `betalingspaminnelse`, formal `purring` (14-day rule, 1/20 inkassosats fee cap, max 2 fee-bearing notices), `inkassovarsel` (inkassoloven § 9 mandatory text and >= 14-day deadline), date-effective half-yearly statutory default interest (`forsinkelsesrente`), archived pure-Python PDFs, and automatic VAT-exempt voucher booking (`1500` / `3900` / `8050`). Open: scheduled automatic sending and direct API hand-off to debt collection agencies (Kravia/Kredinor/Intrum) |
| 16 | **KID on invoices and OCR matching** | KID per invoice, an OCR/Nets agreement, incoming payments booked on the invoice automatically | Fiken 69 kr/mo, Tripletex 4 kr/payment, Conta Smart, eAccounting Smart | **KID generation and camt.053 KID matching built** (`domain/faktura/kid.py`, `domain/faktura/payments.py`, `domain/bank/matching.py`). Open: Nets OCR agreement file import and automatic booking without camt.053 |
| 17 | **Import from the old program** | SAF-T import (vouchers, opening balance, open items, accounts), customer/supplier/product import, invoice-number continuation; switching guides per competitor | Fiken, Tripletex (SAF-T 1.2–1.4, reversible), Conta and DNB (free switching help) | SAF-T files, one per year, earlier years and the running one alike, are read and posted on the server: opening balance, accounts, customers and suppliers, avdelinger and every voucher, with a comparison against a fresh file for a parallel run (2026-10-13, integrations/saf-t.md); the documents behind them from Tripletex's PDF printout of the vouchers with attachments, each put on the voucher with its number (2026-10-22). Not yet: the documents from other programs, product and invoice-number continuation. Switching cost is the main barrier |
| 18 | **Mobile receipt capture** | An app or installable web app: photo of a receipt to the inbox, crop, several pages, offline queue | Every competitor, free | The web camera button exists; people expect an app icon |
| 19 | **Two-factor authentication** | TOTP or passkey on password accounts; mandatory for accountants | Fiken (SMS/app), Tripletex (mandatory for accountants from 2026-09-15) | **TOTP 2FA built 2026-11-28** (`auth/totp.py`, `domain/identity/totp_service.py`, `/konto/`, `/logg-inn/`, migration `f1d8c3a64b92`): RFC 6238 authenticator app setup with QR code, Fernet-encrypted secret (`TOTP_ENCRYPTION_KEY`), and 8 single-use recovery codes. BankID login is built (2026-10-10, awaiting Idura setup). Open: passkeys and mandatory 2FA enforcement for accountants |
| 20 | **Accruals (periodisering)** | Spread an income or cost over months from the invoice or purchase | Fiken, Tripletex, eAccounting Smart, PowerOffice | Prepaid rent and annual subscriptions are common even in micro companies. **Built 2026-11-29** (`/periodisering/`, `domain/periodisering/`, `api/v1/periodisering.py`): prepaid costs (`forskuddsbetalt_kostnad`, auto-created `1700`) and deferred revenue (`forskuddsfakturert_inntekt`, auto-created `2970`/`2900`) over 2 to 60 months with exact `Decimal` øre splitting, optional upfront reclassification voucher, optional source voucher/party/dimension links, balanced VAT-free vouchers in journal `PERIOD` (VAT stays on original voucher), due/individual posting, cancellation of remaining unposted months, and full/partial reversal via `posting.build_reversal` with written reason |
| 21 | **Period locking and an event log** | Lock months after MVA filing or reconciliation; unlock with history; who did what and when, exportable | Fiken, Tripletex | **Built 2026-11-29** (`/perioder/`, `domain/ledger/period_locks.py`, `domain/audit/`, `api/v1/perioder.py`, migration `b4e7d2c19a53`, skill `myntos-perioder`): per-month locking and lock-up-to-month enforced centrally across every posting and reversal path (HTTP 409 `period_locked`), unlock with mandatory written reason logged permanently, and filterable chronological event log (`bilag`, `periodelas`, `arsavslutning`, `innsending`, `tilgang`) with Norwegian Excel CSV export |
| 22 | **Deadline reminders** | MVA, a-melding, skattemelding, årsregnskap, aksjonærregister, forskuddsskatt: on the front page, by e-mail, as a calendar feed | Fiken (calendar URL), Tripletex (client deadline list) | Missed deadlines cost tilleggsskatt and gebyr; this is what "ro i regnskapet" means. **Built 2026-11-06 + 2026-11-29:** `/frister/` and «Neste frister» on the front page (`GET …/frister`, `domain/frister/`) worked out from the law for AS, ASA and ENK with official Norwegian fixed and movable public holidays (`core/holidays.py` wired into both MVA and frister deadlines), opt-in official deadline sync from Skatteetaten's Frister API (`?fra_skatteetaten=true`, `integrations/skatteetaten/frister.py`, Skatteetaten's date overrides computed dates with `kilde: "skatteetaten"` vs `"beregnet"`), monthly A-melding (5th of following month, marked done on A03 approval) and annual Sammenstillingsoppgave (1 Feb) emitted automatically for companies with active employees or posted payroll runs, and a revocable per-company iCal (`.ics`) calendar subscription feed with 7-day and 1-day `VALARM` reminders (`domain/frister/calendar_feed.py`, migration `b4e7d2c19a53`). Not built: e-mail reminders and other forms' yearly deadlines |
| 23b | **Two VAT returns in one company (næringer)** | A næring per line or per account, and a return per næring: primærnæring yearly beside alminnelig every two months, each settled on its own account | Fiken (by e-mail to support), Tripletex, Duett, DNB Regnskap | A farm (or a fisherman) with more than 30 000 kr of other business must file both (mval § 15-1 (1)). **Built 2026-10-15** by account, each settled in its own voucher onto 2740 (no law asks for separate accounts; each filing has its own KID). Open: how input VAT on costs shared by both is divided, which Myntos leaves to the person (integrations/mva.md «Two returns») |
| 23 | **Accountant and auditor access** | A read-only revisor role; a regnskapsfører seeing all clients at once with status, deadlines and outstanding bilag; client list from Altinn (`altinn:clientdelegations/myclients.read`) | Fiken (partners), Tripletex (Byrå account), PowerOffice, Conta (free) | **Built 2026-11-29** (`OrganizationRole.REVISOR`, `/klienter/`, `GET /api/v1/klienter`, `GET /api/v1/skatt/altinn/klienter`, `integrations/altinn/client_delegations.py`): dedicated read-only `revisor` role (reads vouchers, bilag, reports, statutory specs, SAF-T, repatriation export, period locks, hendelseslogg without private invites, filings and deadlines; cannot write, post, approve, manage company/members or mint agent keys via `Permission.AGENT_KEY_CREATE`), batched multi-client portfolio overview (`/klienter/`) with summary tiles, filters, sorting, and one-click company switching, plus Altinn 3 client delegations (`altinn:clientdelegations/myclients.read`) with one-click «Opprett i Myntos» pre-fill |

## Tier 3 — Daily convenience

| # | Feature | What it means | Who has it |
|---|---|---|---|
| 24 | **Products register** | Products with number, price, VAT, cost price, unit; used on invoices and quotes | All. **Built 2026-11-29** (`domain/produkter/`, `api/v1/produkter.py`, `/produkter/`, migration `d8a3f5c21e70`, skill `myntos-produkter`): reusable products/services with auto/custom product numbers, units, net price, optional cost price with margin display, SAF-T VAT code, sales account, active/inactive toggle, and quick-picker on `/faktura/` and `/tilbud/` |
| 25 | **Recurring and mass invoicing, customer groups** | Subscriptions sent automatically; one invoice to many customers; groups | All (ROADMAP Phase 1d). **Recurring invoice templates built 2026-11-29** (`domain/faktura/recurring.py`, `/faste-fakturaer`, «Faste fakturaer» tab on `/faktura/`, migration `d8a3f5c21e70`): monthly, quarterly, half-yearly and yearly templates generating normal invoice drafts individually or for all due templates (never silently sending over Peppol). Open: mass invoicing and customer groups |
| 26 | **Quotes and order confirmations** | Tilbud with reply deadline and acceptance, ordrebekreftelse, pakkseddel, convert to invoice | All (eAccounting as add-on). **Built 2026-11-29** (`domain/tilbud/`, `api/v1/tilbud.py`, `/tilbud/`, migration `e3c9a4b72f18`, skill `myntos-tilbud`): sequential per-company `tilbud` and `ordrebekreftelse` with customer and product pickers, line and document discounts, exact Decimal VAT-bucket totals, Norwegian/English pure-Python PDF with company logo, lifecycle tracking (`utkast`, `sendt`, `akseptert`, `avslatt`, `utlopt`, `fakturert`), promotion from `tilbud` to `ordrebekreftelse`, and 1-click conversion into a draft invoice on `/faktura/` (zero double-conversion, zero ledger impact until issued). Open: pakkseddel |
| 27 | **Partial kreditnota, discounts, invoice in English, logo** | Credit part of an invoice; line and document discounts; English language per customer; company logo | All (ROADMAP Phase 1d). **Built 2026-11-29** (`domain/faktura/`, migration `d8a3f5c21e70`): partial kreditnota with cumulative cap and automatic receivable reduction; line discounts (0 to 100 %) and document-level discounts (% or fixed NOK ex VAT) passing UBL 2.1 XSD + CEN EN 16931 + Peppol BIS Billing 3.0 Schematron; English invoice and credit-note PDFs (`language: "en"` + `Party.invoice_language` default) retaining Norwegian § 5-1 legal disclosures; and company logo upload embedded as a pure-Python PDF Image XObject (`/DCTDecode`) |
| 28 | **Foreign-currency invoicing** | Invoice in EUR/USD/…, rate fetched, agio/disagio at payment, IBAN/SWIFT shown | Fiken (30+ currencies), Tripletex, eAccounting (ROADMAP Phase 1d). **Built 2026-11-29** (`domain/faktura/`, `domain/ledger/bankkonto.py`, `/faktura/`, migration `e4b7c9d2f1a8`): ISO 4217 billing currencies (`EUR`, `USD`, `GBP`, `SEK`, `DKK`, `CHF`, `CAD`, `AUD`, `JPY`, `PLN`, `ISK`, etc.) with `GET .../faktura/valutakurs` Norges Bank midkurs lookup and auto-fetch at issue, bokføringsforskriften § 5-1-1 nr. 6 NOK VAT restatement on PDF (`nb`/`en`) and balanced GL posting with SAF-T currency metadata, Peppol BIS Billing 3.0 `TaxCurrencyCode=NOK` + dual `TaxTotal` validated against UBL 2.1 XSD and CEN/Peppol Schematron, IBAN/BIC validation and snapshotting, and realized agio (`8060`) / disagio (`8160`) settlement with exact `1500` zeroing |
| 29 | **eFaktura, AvtaleGiro, SMS and letter delivery** | Invoices to consumers' nettbank or Vipps; SMS notice; printed letter | Fiken (5/3/25 kr), Tripletex (4/4/30 kr), PowerOffice |
| 30 | **Customer invoice page** | A web page behind the e-mail link with amount, account, KID, PDF, paid status; read receipt for the seller | Fiken |
| 31 | **Bank rules and posting suggestions** | Rules that propose category, VAT code, party and dimensions for bank fees, interest and recurring movements; "book and match" and direct composite split for unmatched lines | Fiken (Superføring), Tripletex, PowerOffice (rule engine with auto-run). **Built 2026-11-29** (`domain/bank/rules.py`, `bank_rule`, migration `e4b9a2f71c38`, `/bank/`): per-company regex-free bank rules with priority, direction, text/counterparty and min/max amount filters, 1-click starter templates (Bankgebyr, Kontohold, Renteinntekt, Rentekostnad), posting suggestions yielding to existing voucher/KID/supplier matches, explicit one-click and atomic batch confirmation (never silently auto-posting on import), plus direct bank-line-to-composite splitting (`POST .../bank/linjer/{line_id}/sammensatt`, «Del opp i sammensatt bilag») |
| 32 | **Payment-service settlements** | Import Vipps, Klarna, Stripe, Zettle, SumUp, Shopify Payments settlements with fees split out | Fiken (daily for Vipps/Klarna/Stripe), Tripletex (Vipps/Klarna) |
| 33 | **Daily cash settlement (Z-report)** | Enter the till's day by VAT rate and payment method, check it balances | Fiken, Tripletex |
| 34 | **Travel, expenses and kjørebok** | Reiseregning with diett at state rates, kilometre allowance with supplements and tolls, employee outlays, approval, payout with salary; kjørebok for ENK. **Built 2026-11-29** (`domain/reise/`, `api/v1/reise.py`, `/reise/`, migration `e4b7c1a92f63`, skill `myntos-reise`): year-versioned 2026 Norwegian statutory rates (Skatteetaten tax-free `3.50 kr/km` vs. Statens `5.30 kr/km` with `1.80 kr/km` taxable/AGA excess, `+1.00 kr/km` supplements, all 6 diett tiers + `-20 % / -30 % / -50 %` meal deductions, `452 kr` ulegitimert nattillegg), employee outlays (`utlegg`) with input VAT split for VAT-registered companies, ENK `kjorebok` with `< 6 000 km/yr` per-vehicle cap and ENK flat-rate diett refusal (skatteloven § 6-1), approval, balanced double-entry booking in journal `REISE` (`7100`/`7150`/`7140`/`7160`/`2710` -> `2910`, payout `2910` -> `1920`, ENK `7080` -> `2060`), receipt attachments, reversal with written reason, and pure-Python printable PDF. Open: automatic payroll a-melding integration (waits for #14) | Fiken (69 kr/user), Tripletex (65 kr/user), PowerOffice, Finago |
| 35 | **Budget and budget vs. actual** | Per year by account or group, monthly spread, from last year ±%; shown against the result | Fiken (base), Tripletex (Smart), eAccounting (add-on). **Built 2026-11-29** (`domain/budsjett/`, `api/v1/budsjett.py`, `/budsjett/`, skill `myntos-budsjett`, migration `d8f3a1c57e24`): annual and monthly budgets per P&L account (`3000`-`8299`) or NS 4102 group with exact Decimal 12-month split, seeding from prior year actuals (+/- %), live YTD/full-year/monthly variance with charts (`lib/charts.ts`), and pure-Python PDF + Norwegian Excel CSV exports |
| 36 | **Approval flow (attestering)** | Send a purchase or payment to an approver; rules by amount, department, supplier; double approval of payments | Tripletex (Smart), eAccounting Smart, PowerOffice, Duett; Fiken in beta |
| 38 | **Time tracking, projects and re-invoicing** | Hours per project and activity, project accounting and reports, mark costs and hours for re-invoicing with a markup | Fiken (69 kr each), Tripletex (Komplett), PowerOffice. **Built 2026-11-29** (`domain/timer/`, `api/v1/timer.py`, `/timer/`, skill `myntos-timer`, migration `e4b9c1a73f20`): projects linked to customer and optional dimension value with hour budgets, decimal timesheet entries, rebill outlays with markup (optionally linked to posted vouchers), live unbilled summaries, and 1-click atomic billing into a draft `/faktura/` (grouping by activity+rate or per line, preventing double-billing) |
| 39 | **Credit check and register warnings** | Credit score on a customer; warning when a customer is under bankruptcy; warning when a supplier charging VAT is not VAT-registered | Fiken (15–19 kr per check; warnings free), Tripletex (29 kr) |
| 40 | **Customs declarations from Altinn** | Fetch the tolldeklarasjon and book import VAT with codes 81–85 | Fiken, Tripletex |
| 41 | **Forskuddsskatt and skatteoppgjør** | Record advance tax; fetch the skatteoppgjør, book restskatt or refund, correct the tax provision. **Foundation built 2026-11-29** (`/meldinger/`, `domain/altinn/dialoger.py`, `domain/skatt/krav.py`): view Skatteetaten letters/skatteoppgjør via Altinn Dialogporten and live tax claims/payments/refunds via Krav og betalinger. Open: guided booking of forskuddsskatt, restskatt and tax provision adjustments | Fiken, Tripletex |
| 42 | **Loans, owner accounts, shares and dividends** | Loan register with interest and instalments; ENK private withdrawals; securities; dividend provision and payout | Fiken |
| 43 | **Reconciliation module** | Payroll vs. A07, holiday pay vs. list, VAT vs. last return, receivables vs. ledger, Skatteetaten's "Krav og betalinger" vs. the books; documentation ZIP. **Foundation + A07 built 2026-11-29** (`/meldinger/`, `/amelding/`, `domain/skatt/krav.py`, `amelding/reconcile.py`): live Skatteetaten «Krav og betalinger» totals/KID/payments AND A07 avstemmingsrapport reconciliation against `LONN` ledger accounts `5000`, `2600`, `2770` down to 1 øre. Open: holiday pay / receivables checklist UI and reconciliation ZIP | Fiken (base), Tripletex (accounting firms) |
| 44 | **Full export** | ZIP of every bilag, generated document, payslip and per-year Excel, for leaving or for the five-year retention | Fiken, Tripletex (and § 7-5 access after termination; ROADMAP Phase 3). **Built 2026-11-28 + 2026-11-29** (`saft/repatriation.py`, `/saft/`, `GET .../eksport/komplett` + `.../paragraf-7-5`): complete ZIP archive of SAF-T XMLs, archived bilag, issued invoices (PDF + EHF), reminder PDFs, bank statements, statutory filings/receipts (incl. A-melding A02/A03), archived employee payslip PDFs (`lonn/`), Mottatt items, imported documents, SHA-256 manifest, plus § 7-5 EEA storage notification letter. Open: single-workbook `.xlsx` |
| 45 | **Dashboard and cash forecast** | Front page with tasks, deadlines and amounts owed; balance forecast from invoices, VAT, salary and tax. **Foundation built 2026-11-29:** `/frister/` (with Skatteetaten Frister API dates) and `/meldinger/` (live Skatteetaten claims and payments). Open: automated multi-month cashflow forecast | Tripletex (bank dashboard, 3 months), Fiken (front page) |

## Tier 4 — Where Myntos could be better

Each of these is something competitors charge for, do partially, or do in a
way Myntos's own rules would not allow.

| # | Feature | What it means | Competitor state | The Myntos angle |
|---|---|---|---|---|
| 46 | **Automatic posting of incoming invoices** | Per-supplier rules, then model suggestions, then automatic checks; auto-post only when everything passes; line-level coding of EHF; a confidence threshold; an explanation when it did not auto-post; AI-coded postings marked and filterable | Tripletex add-on 50–2 650 kr/mo ("95%"), PowerOffice (dimensions only, off by default), Duett (rules→AI→checks), Uni | Myntos already reads bilag with Løynd, on hardware in Norway. Competitors send data to US model providers (Tripletex names Claude, Gemini, GPT). Must stay off by default per company (ARCHITECTURE § KI) |
| 47 | **Anomaly detection** | Wrong VAT code for the counterparty's VAT status, likely duplicate, unusual amount or supplier, new activity on an account, missing project; a prioritised list at period close | Tripletex, 49 kr per client per month | **KI-revisor (Phase A WP7) built 2026-11-29** (`domain/analyse/revisor/`, `/analyse/`): 10 deterministic checks (missing documentation, likely duplicates, asset capitalisation threshold, representation with VAT deduction, foreign services missing reverse-charge VAT, tag/account mismatch, possible private spend, 90+ day overdue receivables, negative bank balance, large YoY changes) plus Løynd explanation, minimum-severity floor, voucher grounding, and dismissal memory |
| 48 | **MVA reconciliation with deviation detection** | Before filing, compare the melding with the ledger and last period's patterns, and explain each deviation | PowerOffice (since 2026-09-23) | **Built 2026-11-29** (`domain/mva/reconciliation.py`, `GET …/mva/avstemming`, `/mva/` «Avstemming og avvikskontroll» card right above the review-and-confirm step): deterministic (zero LLM dependency, works with KI off) checks for ledger (`2700`/`2710`/`2711`) vs. melding balance and uncoded direct VAT postings, unsettled earlier terms and open `2740` balances, prior 1-3 term swings (> 50 % and > 10 000 kr), payable-to-refund flips, dropped SAF-T MVA codes, exempt sales (`5`/`6`), and unbooked «Mottatt» supplier bills |
| 49 | **Year-end and tax return included, not an add-on** | AS skattemelding + årsregnskap + aksjonærregister in the subscription | Fiken 1 590 kr/yr, Tripletex 990 kr/yr, Conta 1 499 kr, PowerOffice AS only from January 2027 | A pricing decision, but the cheapest moat available while PowerOffice cannot file for an AS |
| 50 | **Standalone AS year-end** | Year-end and filings for a company whose books are kept elsewhere (from an imported SAF-T) | Conta (1 499 kr) | SAF-T export and import, opening balance and year-end already exist; this is mostly packaging |
| 51 | **Assistant inside the program** | Ask about the books and have it prepare invoices, entries and reports, nothing posted until confirmed, every action logged | Tripletex (on external US models, plus an MCP server) | **KI chat built 2026-11-27/28** (`domain/ki/chat.py`, `chat_charts.py`, `/ki/`): multi-thread Q&A over live company books with inline deterministic charts, exclusively via Løynd in the EEA. Invoice drafting exists separately on `/faktura/`. Open: preparing draft entries/invoices directly from chat |
| 52 | **Start a company** | Guided AS or ENK formation: founding documents signed with BankID, share capital, Brønnøysund registration, then books opened with the right opening balance and aksjeeierbok | Fiken (free), Tripletex (via Stiftemaskinen) | The cheapest customer acquisition there is: the books start in the program that founded the company |
| 53 | **Wind up an AS** | Guided avvikling: resolution, final filings, forhåndsfastsatt skattemelding, deletion | Fiken (1 590 kr) | Closes the lifecycle 52 opens. **Partly built 2026-10-22 + 2026-11-27:** the books end on the last day (`/arsavslutning/`, «Oppløsning»), the last year's skattemelding is filed as a forhåndsfastsetting (`/skattemelding/`, proven in TT02), and RF-1086 supports `likvidasjon` events (`/aksjonaer/`). Not built: the resolution templates, Brønnøysundregistrene liquidation notices, and the final MVA-melding as a guided step |
| 54 | **Public API, agent keys and webhooks** ([agents-and-api.md](agents-and-api.md), ROADMAP Phase 7) | REST API with OAuth, webhooks on invoice and voucher events, a test environment | Fiken (99 kr/mo, no webhooks), Tripletex (552 paths, webhooks, MCP server) | **Public OpenAPI, per-user agent keys with `/godkjenning/` approvals, 32+ agent skills, server integration keys (`FAKTURA_INTEGRATION`), and outbound webhooks built** (ROADMAP Phase 7; webhooks added 2026-11-29 in `domain/webhooks/`, `api/v1/webhooks.py`, `/webhooks/`, migration `e4b9c1a73f20`: SSRF-safe HTTPS URLs, Fernet-encrypted `whsec_...` secrets, HMAC-SHA256 signatures, non-PII payloads, test-ping and delivery log). Open: OAuth 2.1 + PKCE, remote MCP server, sandbox companies, and developer portal |
| 55 | **Help in the product** | Plain-language explanations of accounts and terms, "which account?" helper, context help per page | Fiken (Kontohjelp, Ordbok, webinars), Tripletex (Kontohjelp, Sticos) | **225+ help articles (`/llms/help/...`) and competitor switching guides (`/kom-i-gang/`) built** for AI assistants and readers. Open: interactive in-app Kontohjelp / contextual help drawer inside working pages |

## Tier 5 — Niche and industry modules

| # | Feature | Who has it | Segment |
|---|---|---|---|
| 56 | Stock and logistics (warehouses, purchase orders, goods receipt, stock counts, barcode) | Tripletex (from 248 kr/mo; Rackbeat), eAccounting (149 kr), Fiken (count only) | Retail, wholesale |
| 57 | Webshop and POS integrations (Shopify, WooCommerce, Zettle, PCKasse, …) | Fiken and Tripletex via partners | Retail (needs 54) |
| 58 | Primary industry: started as the landbruk add-on (ROADMAP Phase L); what is left for farms is in the section below. Fishing (råfisklag settlements, 11,11 %) has nothing yet | Fiken, Tripletex, Duett | Farming, fishing |
| 59 | Associations (kontingent, momskompensasjon) | Fiken | Lag og foreninger |
| 60 | Group companies (intercompany ledgers, consolidation, group view) | Tripletex (consolidation planned) | Konsern |
| 61 | DA/ANS deltakerfastsetting, NUF, SA and other company forms in year-end | Fiken, Tripletex | The year-end refuses them today by name |
| 62 | SkatteFUNN, konsernbidrag, rentebegrensning in the tax return | Fiken (SkatteFUNN), Tripletex | Specific AS cases |
| 63 | OTP provider integration (Duvi and others) | Fiken | Payroll customers (needs 14) |
| 64 | Factoring, overdraft (Aprila), business account (Folio) | Tripletex, Fiken, eAccounting, Conta | Embedded finance; partner revenue |
| 65 | Electrical and plumbing package (wholesaler files, Nelfo forms, Boligmappa) | Tripletex (from 699 kr/mo) | Trades |
| 66 | Control forms and checklists | Tripletex (Komplett) | Trades, construction |
| 67 | Capacity and resource planning | Tripletex (Komplett) | Consultancies |
| 68 | Climate accounting (spend-based emissions) | Tripletex via partners, PowerOffice (1 195 kr/yr), Finago | Reporting duty for larger firms |

## Landbruk: what is left for a farm

The add-on is built ([landbruk.md](landbruk.md), ROADMAP Phase L); this is
the rest, from the pilot with Reime Gard (an ENK) and the competitors' landbruk
modules, in the order the pilot needs it. **Law** means a farm cannot do
without it. Several rest on general items above, which come first.

| Feature | Law or wish | Who has it | Rests on |
| --- | --- | --- | --- |
| ~~Two VAT returns (primærnæring + alminnelig)~~ **Built 2026-10-15** (`domain/mva/naering.py`, `/mva/`) | Law above 30 000 kr of other business | Fiken, Tripletex, Duett, DNB | 23b (Built) |
| ~~Year-end count of livestock and feed at Skattedirektoratet's yearly rates (takseringsregler), the change booked on 4690/1450~~ **Built 2026-10-15** (`/buskap/`); wired into ENK næringsspesifikasjon `spesifikasjonAvSkattemessigVarelager` (2026-11-28) | Law | Duett (values), Tripletex (autofiks), Fiken (by hand) | Built |
| ~~Fixed assets with saldogruppe h at 6 % for husdyrbygg, and investeringstilskudd reducing cost (§ 14-42)~~ **Built 2026-10-15** (`/anlegg/`), with the tax-free Innovasjon Norge grant that does not reduce cost | Law | Duett, Tripletex | 7 |
| ~~Farm ENK special cards in næringsspesifikasjon: `jordbrukskonto` (§ 14-82: 85 % back in 2025, 80 % from 2026) and `skogOgToemmerkonto` (§ 14-81)~~ **Built 2026-11-29** (`domain/arsoppgjor/skattekort.py`, `…/landbruk/skattekort`, `/buskap/#skattekort`, `/skattemelding/`, XSD-validated for 2025/2026) | Law | Tripletex, Fiken ("ikke alltid helt riktig"), Duett | Built |
| ~~Jordbruksfradrag basis and estimate (2025: 95 800 + 38 %, max 200 850; 2026: 99 600 + 38 %, max 208 900), and the spouse split~~ **Built 2026-11-29** (`domain/arsoppgjor/skattekort.py`, `<naering><jordbruksfradrag>` in personal skattemelding XML, spouse split defaulting ENK owner share) | Law (Skatteetaten computes it from the basis) | Duett, Tripletex (estimate) | Built |
| ~~Private uttak at takseringsregler rates, with the list bokføringsforskriften § 3-1 nr. 5 asks for~~ **Built 2026-10-15** (`/private-uttak/`); kår via a-melding is not | Law | Tripletex, Duett | 14 for kår |
| Quantities (litres, kg, head) per line, beside the driftsgren (the driftsgrenregnskap itself is built: dimensions with NIBIO's codes, 2026-10-15) | Wish | Duett, Tripletex, PowerOffice, DNB | Dimensions are built |
| Settlements and tilskudd from Landbrukets Dataflyt, coded | Wish, ~325 000–505 000 kr a year to join ([integrations/landbrukets-dataflyt.md](integrations/landbrukets-dataflyt.md)) | Duett, Tripletex, PowerOffice, DNB, Eika | The owner's decision |
| EHF from Felleskjøpet and Tine with posting proposals | Wish (EHF itself is law from 2030) | Duett, Tripletex | 13 |
| Accounts report and bank report to Dataflyt, NIBIO and the bank | Wish | Tripletex, Duett, PowerOffice | Dataflyt |
| Backup of the bilag archive, EHF originals and SAF-T to the farm's own OneDrive or SharePoint | Wish | – | 44 |

---

## Things competitors do that Myntos will not copy

- **Deleting a posted voucher.** Tripletex lets the last voucher in a series be
  deleted, permanently. Myntos corrects by reversal only (CLAUDE.md rule 3).
- **Sending books to non-EEA model providers.** Tripletex's Assistant runs on
  Claude, Gemini and GPT. Myntos uses Løynd or nothing (ARCHITECTURE § KI).
- **ID-porten as the product login.** Digdir's terms for private customers do
  not allow it; BankID comes through a broker instead.
- **A payslip PDF whose password is the employee's fødselsnummer.** Fiken's
  default. Anyone who has the number has the payslip; payroll (item 14) should
  not repeat it.

## Price points, for planning

| | Fiken | Tripletex | PowerOffice Go | Conta | eAccounting |
|---|---|---|---|---|---|
| Base | 219 kr/mo, one plan | 199 / 299 / 479 / 649 kr/mo (Basis/Smart/Pro/Komplett), 500 vouchers/yr | 425 kr/mo + per voucher; micro 1 195–2 495 kr/yr | 209 / 339 kr/mo | 159 / 279 kr/mo (Faktura free 12 months) |
| Bank | 69 kr/mo | 49 kr/mo + 4 kr/payment | included | included | Smart only |
| Payroll | 69 kr/user/mo | 65 kr/user/mo | 195 kr + 35 kr/employee | 49 kr/employee | — |
| Year-end, AS | 1 590 kr/yr | 990 kr/yr | January 2027 | 1 499 kr | 109 kr/mo |
| EHF out | free | 4 kr | included | from 3.38 kr | 4 kr |
| Users | unlimited, free | per user | unlimited | — | 89 kr/extra user |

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
  [help centre](https://hjelpesenter.poweroffice.no/).
- Conta: [priser](https://conta.no/priser),
  [årsoppgjør](https://www.conta.no/regnskap/arsoppgjor).
- Visma eAccounting: [priser](https://www.eaccounting.no/priser/),
  [årsoppgjør](https://www.eaccounting.no/funksjoner/arsoppgjor/).
- Finago: [priser](https://finago.no/priser). Uni Economy:
  [byråpriser](https://unimicro.no/byrapriser). Duett:
  [regnskapsprogram](https://www.duett.no/regnskapsprogram).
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
