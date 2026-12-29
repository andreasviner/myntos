---
title: Receive invoices by e-mail
description: How to find your company's @myntos.no inbox address, filter between e-invoices (EHF) and e-mail invoices on the Innboks page, verify who sent an e-mail invoice, manage approved senders, and book or dismiss attachments. Use when someone asks for their Myntos bilag e-mail address, how to email receipts into Myntos, or how to restrict who can send e-mail invoices.
pages: /innkommende/
skill: myntos-innkommende-efaktura
---

# Receive invoices by e-mail

Every company in Myntos automatically gets its own `@myntos.no` address (for
example, «Test AS» gets `test@myntos.no`, or `testas@myntos.no` if `test` is
already taken). You or your suppliers can send PDF invoices, receipt photos, or
payment receipt e-mails without a PDF attachment to that address, and they show
up under **Innboks** alongside EHF e-invoices.

When an e-mail has **no PDF or image attachment** (for example an HTML or
plain-text receipt), Myntos converts it safely to an A4 PDF (preserving tables
and safe inline QR codes/images, with zero external fetches) stamped with `Fra`,
`Til`, `Sendt`, `Mottatt`, `Emne`, SPF/DKIM/DMARC, and the full 64-char SHA-256,
plus archives the raw `.eml` (**Last ned original (.eml)**):

- From a **confirmed sender** (your own company users or an approved sender
  with passing SPF/DKIM/DMARC), the rendered PDF lands straight in **Innboks**
  (**Nye**).
- From an **unknown or unverified sender**, the rendered PDF lands in the
  **Søppelpost** tab, where it is kept for **30 days** and then automatically
  deleted unless you open it and press **Godkjenn avsender og flytt til Innboks**
  (or **Flytt til Innboks**).

Because ordinary e-mail is easier to spoof than Peppol EHF, Myntos shows **who
sent every e-mail invoice**, checks SPF, DKIM and DMARC, flags mismatches
between `From`, SMTP envelope sender and `Reply-To`, and lets an administrator
confirm unknown senders in one click or restrict attachments to approved senders
only.

## They might ask

- «Hva er e-postadressen jeg sender bilag og fakturaer til i Myntos?»
- «Hvordan ser jeg bare e-postfakturaer eller bare EHF i Innboks?»
- «Hvordan sjekker jeg hvem som sendte en e-postfaktura?»
- «Hvordan godkjenner jeg en avsender eller sperrer ukjente avsendere?»
- «Hvor ble det av en e-postkvittering uten PDF-vedlegg?» / «Har Myntos søppelpost for e-postbilag?»
- «Hva skjer hvis jeg videresender samme e-post to ganger?» / «Hvorfor står det Mulig duplikat?»
- «Jeg må sende inn mange kvitteringer før fristen – finnes det en grense på e-postmottak?»
- «Kan jeg opprette en ny leverandør eller velge kontonummer direkte når jeg bokfører i Innboks?»
- "Can I forward PDF invoices or HTML receipt e-mails to an e-mail address in Myntos?"

## Before they start

- Anyone with access to the company can view the `@myntos.no` address and open
  received attachments.
- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» is needed to book, dismiss or
  reopen an e-mail invoice.
- Only an «Administrator» or «Eier» can turn e-mail intake on/off, switch
  between «Alle, med avsendervarsel» and «Kun godkjente avsendere», or manage
  the list of approved senders.

## Steps

1. Open **Innboks** from the top menu (`https://myntos.no/innkommende/`). A red
   count badge appears beside **Innboks** whenever unhandled (**Nye**) e-mail
   or EHF invoices are waiting to be booked or dismissed.
2. In the compact **E-postfaktura** bar at the top, copy your company's `@myntos.no`
   address with **Kopier**.
3. Send or forward an e-mail with a PDF or image attachment (PDF, PNG, JPEG,
   WebP, GIF or HEIC, up to 25 MB), or an HTML/plain-text payment receipt
   e-mail without attachments, to that address, or drag and drop up to 10
   receipt photos or PDFs straight into the **Last opp bilag** bar with **Last
   opp kvitteringer eller fakturaer**. Uploaded files are marked **Egen
   opplasting** (green) and are immediately available to match on
   **Bankavstemming** (`/bank/`) or book here.
4. Use the source toggle above the table to switch between **Alle**, **Kun
   e-faktura (EHF)**, and **E-post og opplastet**, and the status buttons
   (**Nye**, **Bokført**, **Avvist**, **Alle**, **Søppelpost**) to narrow the
   list.
5. Click a row (or **Behandle ubehandlede**) to open the invoice across the
   full page width below the top menu, with **Tilbake** and **Neste
   ubehandlede** in the top right. Check the compact sender bar above the
   preview on the left (expand **Tekniske detaljer** to inspect SMTP envelope,
   Reply-To, SPF/DKIM/DMARC, or the full `.eml` SHA-256; use **Åpne**, **Last
   ned**, or **.eml** on the right side of the bar):
   - **Egen opplasting** (green): uploaded directly by a company member.
   - **Egen bruker** (green): sent from a verified member of your company.
   - **Godkjent avsender** (green): matches your company's approved-sender list.
   - **Ukjent avsender** (amber): sender is not recognised yet; verify the
     invoice and bank account number before paying. Administrators and owners
     see a **Bekreft avsender for fremtiden** strip directly below the sender bar
     to approve that address (or domain) in one click.
   - **Sikkerhetsvarsel** (red): SPF, DKIM or DMARC failed, or the technical
     sender / Reply-To domain disagrees with `From`.
   - If the e-mail had no PDF/image attachment, a compact **PDF generert fra
     e-post** strip reminds you to verify seller, purchased goods/services, and
     any VAT before booking, and **.eml** lets you download the raw e-mail for
     audit verification.
   - If the same PDF, receipt image, e-mail body, invoice number, or vendor +
     amount + date already exists in **Innboks** or on a booked voucher, Myntos
     still saves the item and flags it as **Mulig duplikat** (with a direct link
     to open the matching document or booked voucher, plus a one-click **Avvis
     duplikat** button). Legitimate forwards are never silently dropped.
   - If an unapproved sender sends 3 or more attachment-less e-mails to
     **Søppelpost**, an amber banner appears right at the top of **Innboks** so
     an administrator can press **Godkjenn avsender og flytt alle til Innboks**
     in one click.
   - If the e-mail is in **Søppelpost**, choose **Godkjenn avsender og flytt til
     Innboks** (for administrators/owners) to whitelist the sender for the
     future and move all matching items into **Innboks**, or **Flytt til
     Innboks** to rescue just this e-mail so you can book it.
6. When an unhandled attachment already has an AI suggestion or complete amount
   and category, Myntos shows a compact confirmation card first (placed at the
   top on phones, while keeping duplicate and sender warnings directly visible)
   with **«Bekreft og bokfør»**, **«Rediger»**, and **«Avvis»**. Press
   **«Rediger»** (or open directly when no AI proposal exists yet) to adjust
   any field under **Bokfør som bilag** (use **«Tilbake til kompakt visning»**
   to return to the compact card). Under **Bokfør som bilag**, choose
   **Hvordan skal den bokføres?**:
   - **Allerede betalt (bank, kort eller kontant)** to post straight against
     bank (1920), credit card (2385), or cash (1900),
   - **Betalt privat (eier eller ansatt)** when the owner or an employee paid
     the receipt out of pocket (choose **Eier** or **Ansatt** under **Betalt
     privat av** and optional **Navn (valgfritt)**; Myntos posts a balanced
     voucher crediting `2060 Privatkonto` on ENK or `2910` / `2915` on an AS
     instead of touching the company's bank account, then press **Bokfør som
     privat utlegg**), or
   - **Ubetalt leverandørfaktura (konto 2400)** to register it in
     «Leverandørfakturaer» (requires choosing a **Leverandør** and entering
     **Fakturanummer**, plus optional **Forfallsdato**, **KID /
     betalingsreferanse (valgfritt)** and **Leverandørens kontonummer
     (valgfritt)**). If the supplier is not registered yet, press **+ Ny
     leverandør** directly beside the **Leverandør** selector to open **Opprett
     leverandør**, optionally search Brønnøysundregistrene with **Hent fra
     Brreg**, and press **Lagre leverandør** so the new supplier is selected
     immediately without leaving Innboks.
   - Under **Hva gjelder dokumentet?**, you can either pick from the simplified
     category list or press **Velg konto direkte** to search and select any
     active or standard NS 4102 **Kontonummer** from the chart of accounts
     (press **Bruk kategori** to switch back). Your choice is saved on your
     account and can also be toggled under **Din konto** (`/konto/`) →
     **Bokføring i Innboks** → **Velg kontonummer direkte når jeg bokfører i
     Innboks**.
   - When the company has active projects on `/timer/`, an optional
     **Prosjekt (valgfritt)** field appears so the booked voucher flows straight
     into the project ledger (hidden when you have no projects).
   - **Multiple documents for one voucher:** If an e-mail arrived with several
     attachments (for example an invoice plus a customs or delivery sheet),
     Myntos automatically surfaces sibling attachments so you can tick them and
     archive them together on the same voucher. You can also expand **Legg ved
     flere dokumenter fra Innboks** to bundle other unhandled inbox items onto
     the same voucher, or open **Koble til eksisterende bilag** below the form
     to attach one or more unhandled inbox files onto a voucher you already
     posted.
   When KI is enabled for the company, newly received **Innboks** items (never
   **Søppelpost**) are analysed automatically in the background with **Løynd
   Lite (0 kr)** by default (adjustable under **Sikkerhet og godkjente
   avsendere** → **Automatisk KI-lesing av mottatte bilag**, where you can turn
   automatic reading off or pick another KI level) so category, date, amount,
   VAT code, and description are already pre-filled when you open the document.
   You can still choose «Lite», «Medium», «Smart» or «Ultra» at **KI-nivå**
   inside the **KI-analyse** panel and press **Les vedlegg med KI** (or **Les på
   nytt med KI** after a first pass) to re-analyse at a different level. When
   the company has synced bank lines (PSD2 or imported statements),
   foreign-currency amounts are automatically matched against the exact NOK
   charge in the bank; VOEC or import-VAT notices link straight to
   `/voec-og-importmva/`, and incomplete payment-only e-mails missing item
   details (`§ 5-1-1`) are flagged in red. Check every field, and press
   **Bokfør bilag** (or **Bokfør som ubetalt leverandørfaktura**). When booking
   onto account 2400 with full PSD2 payment initiation (PIS) enabled, owners and
   administrators also see **Godkjenn og betal nå**, which checks the PSD2 fee
   agreement (linking to `/organisasjon/#bankgebyr` if not yet accepted), asks
   to confirm the amount plus transaction fee (with an **Ikke vis denne igjen**
   option), books the bill, and opens the BankID payment dialog. If the same
   supplier and invoice number are already registered as an active supplier
   invoice, a dialog (**Fakturanummeret er allerede registrert**) asks you to
   verify that it is not a duplicate before choosing **Avbryt** or **Bokfør
   likevel**. The voucher
   is posted (irreversible) and the PDF/image is filed in the bilag archive.

To clear spam, duplicates or non-invoices without deleting the audit record,
press **Avvis**. You can bring it back later under **Avvist** → **Åpne på nytt**.

## Tighten sender security

Administrators and owners can open **Sikkerhet og godkjente avsendere** on the
right side of the **E-postfaktura** bar (or use the one-click **Godkjenn …**
buttons on any received e-mail):

- Choose **Alle, med avsendervarsel** (default) to accept mail from anyone with
  clear warnings on unknown or suspicious senders.
- Choose **Kun godkjente avsendere** to automatically reject e-mails with
  attachments from anyone other than verified company members and
  addresses/domains in your approved list (`faktura@leverandor.no` or
  `@leverandor.no`). Attachment-less HTML/text e-mails from unknown senders
  still land in **Søppelpost** for 30 days so you can inspect and approve
  legitimate receipt senders.
- Untick **Ta imot fakturaer og kvitteringer på denne e-postadressen** to turn
  e-mail intake off completely while keeping EHF receiving active.
- Under **Kapasitet og midlertidig masseimport**, administrators can press
  **Slå på 24 t masseimport (uten timegrense)** before a deadline if they need
  to bulk-forward more than 500 e-mails in one hour (auto-expires after 24 hours;
  up to 72 hours via the API).

## Bulk uploading many receipts (recommended alternatives)

The `@myntos.no` inbox allows up to **500 non-spam e-mails per hour** per
company (isolated from **Søppelpost**, which keeps up to **300 active items**
FIFO for 30 days). If you need to bring in hundreds of receipts before a VAT or
year-end deadline, prefer one of these faster options instead of bulk-emailing:

1. **Drag and drop in «Last opp bilag»** at the top of **Innboks** (`/innkommende/`,
   up to 10 files at a time, with no hourly e-mail cap and zero SPF/DKIM delays).
2. **Direct API upload (`POST /api/v1/companies/{company_id}/mottak/last-opp`)**
   when working with an AI agent or script (1–10 files per call, straight into
   **Innboks**).
3. **Connected company mailbox** (`/organisasjon/#ki-epost`) for searching
   existing receipts in Microsoft 365 / Gmail / IMAP without forwarding them.
4. **Previous program / ZIP import** (`/tidligere-program/`) for historical
   accounting archives and SAF-T exports.
5. **Temporary bulk-import mode** (**Slå på 24 t masseimport (uten
   timegrense)** under **Sikkerhet og godkjente avsendere**, or
   `POST …/mottak/masseimport` approved on `/godkjenning/`) if you specifically
   need to bulk-forward e-mails straight to `@myntos.no`.

## What the receipt or invoice must legally show (bokføringsloven)

Converting an e-mail to PDF (plus archiving the raw `.eml` and SHA-256) meets
Norwegian format and 5-year storage rules (`§ 7-2`, `bfl. § 13`), **provided
the document itself shows the legally required details** (`§ 5-5-1` / `§ 5-1-1`):

- **Seller (avsender / selger):** Legal company name and 9-digit `org.nr.`
  (with **`MVA`** if Norwegian VAT-registered; foreign suppliers show legal
  company name and address).
- **Buyer (mottaker / kjøper):** Your company's name and address or `org.nr.`
  (may be omitted on cash/card receipts up to **1 000 kr inkl. mva**, except
  resale/direct inputs; required over **1 000 kr** and on credit invoices).
- **Date, document number, items, and total sum:** Issue date, invoice/receipt
  number, clear description of goods/services and delivery date, plus total sum
  and currency.
- **VAT (mva) and imports:** Norwegian VAT deduction (`mval. § 15-10`) requires
  VAT rate/amount specified per rate (in NOK) and seller `org.nr. + MVA`.
  Foreign marketplace 25 % «Sales tax» (VOEC) is non-deductible (`mva-kode 0`);
  non-VOEC physical imports also require the customs declaration (`§ 5-5-2`,
  `mva-kode 81`).

If an e-mail lacks seller entity, buyer (> 1 000 kr), item details, or VAT
breakdown, download the supplier's actual Commercial Invoice PDF. Full
checklist:
[What a receipt or invoice (bilag) must legally show](https://myntos.no/llms/help/payments/what-a-legal-receipt-must-show.md).

## Good to know

- Ordinary internet e-mail (SMTP) and Cloudflare Email Routing do not guarantee
  EEA-only transit. Once received by Myntos, attachments and metadata are stored
  solely in the EEA. If you need EEA-only transit end to end, use **e-faktura
  (EHF over Peppol)** or upload receipts directly under **Innboks** or **Bokfør**.
- Unsupported binary attachments (such as `.zip`, `.html`, `.svg` or
  executables) are automatically ignored. When an e-mail has no PDF or image
  attachment, Myntos strips scripts, styles and external links and converts the
  e-mail text into a local A4 PDF without loading remote images or links.
- E-mails in **Søppelpost** are not part of the company's accounts, are capped
  at 300 active items (oldest unrescued items evict first), and are permanently
  deleted after **30 days** unless you move them to **Innboks**. Identical
  repeated spam messages inside **Søppelpost** are collapsed automatically,
  while double-forwarded receipts to **Innboks** are kept and flagged as
  **Mulig duplikat**.
- **AI access to Innboks and Søppelpost:** Myntos's built-in KI on the site
  (`/ki/`, the front-page box, and the help drawer) can read your company's
  **Innboks** e-mails and **Søppelpost** directly without a separate approval
  step. External AI agents connected via an API key can always check total
  counts (`GET …/mottak/antall`: how many e-mails are in Innboks vs.
  Søppelpost) without approval, while reading the actual e-mails or
  attachments waits on **Godkjenning** (`/godkjenning/`) on first use, where
  you can approve once or press **Godkjenn og tillat fremover** (turn it off
  anytime under **Innstillinger → Tilgang** with **Slå av e-postlesing**).

## Related

- [What a receipt or invoice (bilag) must legally show](https://myntos.no/llms/help/payments/what-a-legal-receipt-must-show.md)
- [Receive and book an e-invoice (EHF)](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md)
- [Pay bills, payroll, VAT and taxes via PSD2](https://myntos.no/llms/help/bank/pay-bills-payroll-and-vat-via-psd2.md)
- [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md)
- An agent with a key can inspect sender security and book received e-mail
  invoices through the API:
  [myntos-innkommende-efaktura](https://myntos.no/llms/skills/myntos-innkommende-efaktura.md)
