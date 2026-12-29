---
title: Record a payment from a receipt
description: How a person registers an expense or income on the Bokfør page in Myntos by uploading the receipt, invoice, photo or screenshots, letting the form fill itself in, checking it and pressing «Registrer utgift» (or «Registrer inntekt» for money in). Use when someone asks how to bokføre a receipt, record an expense or income, or "føre" a payment in Myntos.
pages: /kontantstrom/
skill: myntos-kontantstrom
---

# Record a payment from a receipt

Every payment that goes in or out of the company's bank account or cash box is
registered on the «Bokfør» page, with the bilag (the receipt, invoice or
screenshots that document it). The person uploads the bilag first, Myntos
reads it and fills in the form, and the person checks the form and registers.
A registered payment is posted at once and can never be edited or deleted
afterwards, only corrected or reversed (Norwegian bookkeeping law,
bokføringsloven), so the check before pressing the button is the one that
counts.

## They might ask

- «Hvordan fører jeg en kvittering i Myntos?»
- «Hvordan bokfører jeg en faktura jeg har betalt?»
- «Hvor registrerer jeg at vi har fått betalt?»
- "How do I record an expense in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» in the company. A
  «Leser» sees the card «Du har lesetilgang» instead of the form.
- The company named at the top right of the screen is the one the payment is
  booked in. If it is the wrong one, switch first:
  [Switch to another company](https://myntos.no/llms/help/overview/switch-company.md).
- The bilag as a PDF or picture (PNG, JPEG, WebP, GIF or HEIC from an iPhone),
  at most 25 MB per file. No receipt at all:
  [Record a payment without a receipt](https://myntos.no/llms/help/payments/record-a-payment-without-a-receipt.md).

## Steps

1. Open «Bokfør» in the top menu (`https://myntos.no/kontantstrom/`). The
   page is headed «Inn og ut», and the form on the left «Registrer en
   utgift» (or «Registrer en inntekt» when «Inntekt» / «Penger inn» is chosen),
   with a compact «Utgift | Inntekt» toggle in the top-right corner of the card
   so you can switch sides at any time without opening the manual fields. From
   the overview, «Registrer inntekt» opens the same form headed «Registrer en
   inntekt» with «Penger inn» chosen (and checks the bilag against money in),
   and «Registrer utgift» opens it headed «Registrer en utgift» with «Penger
   ut» chosen (and checks the bilag against money out).
2. Click «Last opp faktura, kvittering eller skjermbilder» at the top of the
   form, drag the files onto that box, or paste an image straight into
   «Beskrivelse» below it (Ctrl+V / Cmd+V). Choose every file that belongs to
   the payment: an order, the chat where the price was agreed and the bank line
   can all be one bilag. On a phone, «Ta bilde av kvitteringen» opens the
   camera. «Legg ved bilag» under «Beskrivelse» opens the same file picker.
3. Optional, and often worth it: type one sentence in the «Beskrivelse» box
   below the upload box about what the payment or income was for, such as
   «Skjerm til kontoret». Uploading a file does not start AI automatically, so
   you have time to add more files, write a note, or pick «KI-nivå» («Lite», or
   «Medium», «Smart» or «Ultra» if the company has a KI plan) first
   ([Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md)).
   See [Describe what a payment was for](https://myntos.no/llms/help/payments/describe-a-payment.md).
4. Press «Fyll ut med KI» (or Ctrl+Enter / Cmd+Enter in «Beskrivelse») and wait
   while it says «Leser bilaget …» (or «Leser 3 dokumenter … bilder tar litt
   tid.»). The manual entry fields stay collapsed while AI is thinking. Pictures
   take longer than PDFs. If AI first judges that the document looks like the
   opposite side of what you opened (for example an expense on «Registrer en
   inntekt», or income on «Registrer en utgift»), or is genuinely unsure which
   side it belongs to, it pauses and shows a «Bekreft retning» box with
   «Inntekt (penger inn)» and «Utgift (penger ut)» while keeping the fields
   collapsed; pick the right side and AI finishes filling the form. Once the form is filled, the button changes to «Oppdater»
   so you can re-run KI if you later edit the description, add files, or change
   «KI-nivå». The description is written into the box as it is read unless you
   typed your own.
5. When KI has filled in direction, category, date and amount, Myntos shows a
   compact confirmation card first («Myntos KI leste bilaget» / «Lest fra
   bilaget») with counterparty, date, payment method, amount, «Konto», «MVA»,
   clickable «Bilag» preview, and any active dimensions (such as «Prosjekt»,
   with inline «Legg til») so everything fits on one screen even on a phone.
   - If everything looks right, press **«Bekreft og bokfør»** directly.
   - Press **«Rediger»** (or if anything was left blank, the full form opens
     automatically) to inspect or change any field (press **«Tilbake til
     kompakt visning»** to return to the compact card). In the full form, a
     small tag next to each field says where its value came from: «Fra bilaget»
     (printed on the bilag), «Foreslått av KI» (Myntos's AI chose it; check it
     carefully) or «Regnet om» (converted from another currency). The fields:
   - «Penger inn» or «Penger ut».
   - «Hva gjaldt det?»: what the payment was for. The line under it explains
     what the choice assumes. See
     [Choose what a payment was for](https://myntos.no/llms/help/payments/choose-what-a-payment-was-for.md).
   - «Dato» and «Beløp inkl. mva»: the amount that actually moved, VAT
     included.
   - «Motpart (valgfritt)»: who was paid or who paid. Type a name or choose
     from the list; a new name is saved as a new customer or supplier when the
     payment is registered («Ny motpart. Navnet lagres når du fører.»).
   - «Mva-kode»: proposed from the type. Change it only if the receipt says
     otherwise.
   - «Konto», shown only when the company has other accounts of the same kind.
   - «Betalt via»: «Bankkonto», «Kredittkort» (`2385`), or «Kontant».
6. If a question appears in a framed box under «Beskrivelse» (above «Penger
   inn» / «Penger ut»), answer it right under the question: with one of its
   buttons, or by writing the answer and pressing «Neste» («Send svar» on the
   last). After the last, the form is filled in again with the answers, by
   itself:
   [Answer the questions about a receipt](https://myntos.no/llms/help/payments/answer-questions-about-a-receipt.md).
7. Press the final button: it says «Registrer utgift» when «Penger ut» is
   selected, and «Registrer inntekt» when «Penger inn» is selected. The payment
   is posted, then the files are attached («Laster opp dokumentene … 2 av 3»).
8. The form resets ready for the next bilag and shows a green confirmation card
   at the top: «Utgift registrert · Bilag 2026-0014» (or «Inntekt registrert ·
   Bilag 2026-0014») with the amount, direction, category, description, file
   count, and buttons for «Vis i registeret» and «Rediger». The new payment
   appears highlighted at the top of the register below, with its files under
   «Bilagsfil».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The card «Du har lesetilgang» instead of the form | Their role is «Leser» | Ask an administrator for the role «Medlem» |
| «Bekreft retning» box asking «Inntekt (penger inn)» or «Utgift (penger ut)» | AI's direction check either disagreed with the side opened on the form (for example a supplier bill uploaded on «Registrer en inntekt») or was genuinely unsure whether the document is income or an expense | Press «Inntekt (penger inn)» or «Utgift (penger ut)» to confirm; AI then finishes filling in the form |
| «Denne filen er kanskje allerede lastet opp» (or «Disse filene er kanskje allerede lastet opp») and «Allerede lastet opp» next to the file | The exact same file (matching SHA-256) is already attached to an active voucher in this company's books | Check the existing voucher with «Vis i registeret» or «Åpne bilag …». If it was uploaded by mistake, press «Fjern filen». If the same document genuinely covers a second payment (for example a partial payment or a standing agreement), they can still register the payment as usual |
| «ikke lest» after a file | Nothing could be read from that file, or it was not read at all just then (see the next two rows) | Go by the warning above the form, or check the fields by hand |
| «Vi fikk ikke lest bildene denne gangen. Prøv igjen om litt, eller fyll inn feltene selv.» | The pictures were never read: Myntos's AI did not answer just then. Nothing is known to be wrong with them | Do not retake them. Wait a minute, then press «Fyll ut med KI» (or «Oppdater») to read the bilag again. Or fill in the fields |
| «Vi fikk ikke lest tekst ut av bildene. Prøv et skarpere bilde, eller fyll inn feltene selv.» | The pictures were read and no text came out of them | Take a sharper photo, or fill in the fields |
| «KI er ikke brukt på dette bilaget, …» | The company has switched off Myntos's AI, or it was unavailable, so only the PDF's own text was read | Fill in what is missing. An administrator can switch AI back on under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) |
| «… svaret kommer fra «Lite». …» | «Medium» or «Smart» was chosen, but the company's KI plan has ended or its weekly quota is spent, or the larger model did not answer. «Lite» read the bilag | Check the fields as usual. See [Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md) |
| «PDF-en er passordbeskyttet, så vi fikk ikke lest innholdet.» | The PDF is locked | Upload an unlocked copy, or fill in the fields |
| «Vi fikk ikke lest bilaget: … Fyll ut skjemaet selv.» | The file is not a PDF or picture, is over 25 MB, or reading failed | Use a PDF or picture under 25 MB, or fill in the form |
| «Selskapet er ikke mva-registrert, så mvaen på bilaget kan ikke trekkes fra. …» | The company is not VAT-registered, so the whole amount is the cost | Nothing; this is correct |
| «Føringen er lagret, men disse dokumentene ble ikke lastet opp: …» | The payment is posted but some files failed | Attach them from the register: [Attach a document to a payment](https://myntos.no/llms/help/payments/attach-a-document-to-a-payment.md). Do not register the payment again |
| «Vi fikk ikke lagt … inn som motpart, så betalingen er ikke ført. …» | The new counterparty could not be saved, so nothing was posted | Empty the «Motpart» box and register without one, or try again |
| «regnskapsåret 2025 er avsluttet» | That financial year has been closed (årsavslutning), and nothing more can be posted in it | Check the date. If the payment really belongs to that year, an administrator has to reopen the year under «Årsavslutning» first |
| «selskapets første regnskapsår i Myntos er …» | The date is before the company's books in Myntos begin | Check the date |

## Good to know

- A registered payment cannot be edited or deleted. A wrong detail is fixed
  with «Rediger» and a payment that should not be there with «Reverser»; both
  keep the original in the books.
- Stored bilag files are never hard-deleted (bokføringsloven § 13 requires five
  years of retention). If the wrong file was attached by mistake, open
  «Vis info» (or open the voucher under «Bilag») and press **«Fjern»** next to
  the file to hide it from the voucher while preserving it in the audit trail.
- The uploaded files are not stored until «Registrer utgift» (or «Registrer
  inntekt») is pressed.
  Removing a file with «Fjern», or leaving the page, leaves nothing behind.
- When Myntos's built-in AI reads the bilag, pictures are always transcribed on
  Løynd's own machines in Norway, and text classification runs inside the EEA
  with zero model training and no disk retention (Løynd in Norway/France for
  «Lite», «Medium» and «Smart», or Google Cloud Vertex AI in the EU with
  ephemeral RAM-only caching when «Ultra» is chosen on KI Pro/Ekspert), unless
  an owner or administrator explicitly configures a custom AI backend under
  `/utvikler/`.
- Picking a different «Penger inn» / «Penger ut» after reading reads the bilag
  again, and pressing «Oppdater» after editing the description or changing
  «KI-nivå» (or answering a question) fills the form in again. Fields the
  person changed by hand are left alone.

## Related

- [What a receipt or invoice (bilag) must legally show](https://myntos.no/llms/help/payments/what-a-legal-receipt-must-show.md)
- [Take a photo of a receipt](https://myntos.no/llms/help/payments/photograph-a-receipt.md)
- [Record a payment in a foreign currency](https://myntos.no/llms/help/payments/record-a-payment-in-a-foreign-currency.md)
- [Correct a payment](https://myntos.no/llms/help/payments/correct-a-payment.md)
- An agent with a key can do this through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md).
  To let one, see [Invite an AI](https://myntos.no/llms/help/ai/invite-an-ai.md).
