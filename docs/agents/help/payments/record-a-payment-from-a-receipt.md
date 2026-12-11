---
title: Record a payment from a receipt
description: How a person registers a payment in or out on the Betaling page in Myntos by uploading the receipt, invoice, photo or screenshots, letting the form fill itself in, checking it and pressing «Registrer betaling» (or «Registrer inntekt» for money in). Use when someone asks how to bokføre a receipt, record an expense or income, or "føre" a payment in Myntos.
pages: /kontantstrom/
skill: myntos-kontantstrom
---

# Record a payment from a receipt

Every payment that goes in or out of the company's bank account or cash box is
registered on the «Betaling» page, with the bilag (the receipt, invoice or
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

- They need the role «Medlem», «Administrator» or «Eier» in the company. A
  «Leser» sees the card «Du har lesetilgang» instead of the form.
- The company named at the top right of the screen is the one the payment is
  booked in. If it is the wrong one, switch first:
  [Switch to another company](https://myntos.no/llms/help/overview/switch-company.md).
- The bilag as a PDF or picture (PNG, JPEG, WebP, GIF or HEIC from an iPhone),
  at most 25 MB per file. No receipt at all:
  [Record a payment without a receipt](https://myntos.no/llms/help/payments/record-a-payment-without-a-receipt.md).

## Steps

1. Open «Betaling» in the top menu (`https://myntos.no/kontantstrom/`). The
   page is headed «Inn og ut», and the form on the left «Registrer en
   betaling». From the overview, «Registrer inntekt» opens the same form with
   «Penger inn» chosen (and reads the bilag as money in), and «Registrer
   betaling» opens it with «Penger ut» chosen (and reads the bilag as money
   out).
2. Optional, and often worth it: type one sentence in the «Beskrivelse» box
   about what the payment was for, such as «Skjerm til kontoret». Myntos reads
   the bilag with that sentence in mind. See
   [Describe what a payment was for](https://myntos.no/llms/help/payments/describe-a-payment.md).
   Under the box, «KI-nivå» chooses the model that reads it: «Lite», or
   «Medium» or «Smart» if the company has a KI plan. Choose before picking
   the files; a change afterwards is used the next time the bilag is read or
   a question answered
   ([Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md)).
3. Click «Last opp faktura, kvittering eller skjermbilder», drag the files onto
   that box, or paste an image straight into «Beskrivelse» (Ctrl+V / Cmd+V).
   Choose every file that belongs to the payment: an order, the chat where the
   price was agreed and the bank line can all be one bilag. On a phone, «Ta
   bilde av kvitteringen» opens the camera. «Legg ved bilag» under «Beskrivelse»
   opens the same file picker.
4. Wait while it says «Leser bilaget …» (or «Leser 3 dokumenter … bilder tar
   litt tid.»). Pictures take longer than PDFs. The description is written
   into the box as it is read.
5. Check every field. A small tag next to a field says where its value came
   from: «Fra bilaget» (printed on the bilag), «Foreslått av KI» (Myntos's AI
   chose it; check it carefully) or «Regnet om» (converted from another
   currency). The fields:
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
   - «Betalt via»: «Bankkonto» or «Kontant».
6. If a question appears in a framed box at the top of the form, answer it
   right under the question: with one of its buttons, or by writing the
   answer and pressing «Neste» («Send svar» on the last). After the last,
   the form is filled in again with the answers, by itself:
   [Answer the questions about a receipt](https://myntos.no/llms/help/payments/answer-questions-about-a-receipt.md).
7. Press the final button: it says «Registrer betaling» when «Penger ut» is
   selected, and «Registrer inntekt» when «Penger inn» is selected. The payment
   is posted, then the files are attached («Laster opp dokumentene … 2 av 3»).
8. The form resets ready for the next bilag and shows a green confirmation card
   at the top: «Betaling registrert · Bilag 2026-0014» (or «Inntekt registrert ·
   Bilag 2026-0014») with the amount, direction, category, description, file
   count, and buttons for «Vis i registeret» and «Rediger». The new payment
   appears highlighted at the top of the register below, with its files under
   «Bilagsfil».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The card «Du har lesetilgang» instead of the form | Their role is «Leser» | Ask an administrator for the role «Medlem» |
| «ikke lest» after a file | Nothing could be read from that file, or it was not read at all just then (see the next two rows) | Go by the warning above the form, or check the fields by hand |
| «Vi fikk ikke lest bildene denne gangen. Prøv igjen om litt, eller fyll inn feltene selv.» | The pictures were never read: Myntos's AI did not answer just then. Nothing is known to be wrong with them | Do not retake them. Wait a minute, then write something in «Beskrivelse» or pick a file again with «Legg til flere filer»; either reads the bilag again. Or fill in the fields |
| «Vi fikk ikke lest tekst ut av bildene. Prøv et skarpere bilde, eller fyll inn feltene selv.» | The pictures were read and no text came out of them | Take a sharper photo, or fill in the fields |
| «KI er ikke brukt på dette bilaget, …» | The company has switched off Myntos's AI, or it was unavailable, so only the PDF's own text was read | Fill in what is missing. An administrator can switch AI back on under «Innstillinger» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) |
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
- Files attached cannot be removed either. The law requires the bilag to be
  kept for five years, so attach only what documents this payment.
- The uploaded files are not stored until «Registrer betaling» (or «Registrer
  inntekt») is pressed.
  Removing a file with «Fjern», or leaving the page, leaves nothing behind.
- When Myntos's built-in AI reads the bilag, pictures are always transcribed on
  Løynd's own machines in Norway, and text classification runs inside the EEA
  with zero model training and no disk retention (Løynd in Norway/France for
  «Lite», «Medium» and «Smart», or Google Cloud Vertex AI in the EU with
  ephemeral RAM-only caching when «Ultra» is chosen on KI Pro/Ekspert), unless
  an owner or administrator explicitly configures a custom AI backend under
  `/utvikler/`.
- Picking a different «Penger inn» / «Penger ut» reads the bilag again, and
  editing the description or answering a question fills the form in again
  with it. Fields the person changed by hand are left alone.

## Related

- [Take a photo of a receipt](https://myntos.no/llms/help/payments/photograph-a-receipt.md)
- [Record a payment in a foreign currency](https://myntos.no/llms/help/payments/record-a-payment-in-a-foreign-currency.md)
- [Correct a payment](https://myntos.no/llms/help/payments/correct-a-payment.md)
- An agent with a key can do this through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md).
  To let one, see [Invite an AI](https://myntos.no/llms/help/ai/invite-an-ai.md).
