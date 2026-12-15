---
title: Describe what a payment was for
description: How a person uses the «Beskrivelse» box on the Betaling page in Myntos to say what a payment was for, and have the form filled in again with that sentence. Use when someone asks what to write in the description, or how to explain a payment the receipt does not explain.
pages: /kontantstrom/
skill: myntos-kontantstrom
---

# Describe what a payment was for

Under the upload box on the «Betaling» page is one box, «Beskrivelse
(valgfritt)», with the hint «Hva gjaldt betalingen?» (or «Hva gjaldt inntekten?»
when «Penger inn» is chosen). It does two jobs. It is
the text the payment is filed under in the books, and it is what Myntos's AI
reads the bilag with. Some bilag cannot be understood from the paper alone:
3 000 kroner from a private account looks the same whether it is the owner
putting money in, a loan being repaid or a sale. One sentence from the person
who knows settles it.

## They might ask

- «Hva skal jeg skrive i beskrivelsen?»
- «Kvitteringen sier ikke hva det var til, hvordan forklarer jeg det?»
- "What is the description box for in Myntos?"

## Before they start

They need the role «Medlem» or more, and the form open on
`https://myntos.no/kontantstrom/`.

## Steps

1. After uploading (or without uploading a file): write in «Beskrivelse» what
   the payment or income was for, in their own words, for example «Kjøpte
   strømforsyning til kontoret, la ut 3 000 privat». Uploading files does not
   start AI automatically, so they can attach files first and write here before
   pressing «Fyll ut med KI».
2. Left empty, Myntos writes a description itself when they press «Fyll ut med
   KI». The box is locked with three dots while that happens, and the tag next
   to the label says «Skriver …».
3. If a question appears in a framed box under «Beskrivelse» (above «Penger
   inn» / «Penger ut»), it is something Myntos could not settle from the bilag.
   It is answered in that box, under the question, not in «Beskrivelse»: see
   [Answer the questions about a receipt](https://myntos.no/llms/help/payments/answer-questions-about-a-receipt.md).
4. Press «Fyll ut med KI» (or «Oppdater» once the form is already filled, or
   Ctrl+Enter / Cmd+Enter) to fill or update the fields from what they wrote.
   When a reading already exists on the server, Myntos sends a fast follow-up
   without reading the bilag again. The tag says «Din tekst», and their
   sentence is kept as it is; the other fields may change to fit the answer.
5. Check the fields and press «Registrer betaling» (or «Registrer inntekt» for
   money in). The sentence in the box is what the payment is filed under.

## Good to know

- A field they changed by hand is not overwritten when the bilag is read
  again; only the fields they left alone are filled in anew.
- If the box is empty when they register, the payment is filed under the name
  of the type they chose, such as «Varekjøp».
- At most 255 characters.
- The sentence is shown to Myntos's built-in KI inside the EEA (Løynd in
  Norway/France, or Google Cloud Vertex AI in the EU when «Ultra» is chosen on
  KI Pro/Ekspert; or a company's opt-in custom backend under `/utvikler/`) and
  stored as the payment's text. Write it as you would want an
  auditor to read it.
- After the payment is registered, the description can only be changed with
  «Rediger», which keeps the original in the books:
  [Correct a payment](https://myntos.no/llms/help/payments/correct-a-payment.md).

## Related

- [Answer the questions about a receipt](https://myntos.no/llms/help/payments/answer-questions-about-a-receipt.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
- [Choose what a payment was for](https://myntos.no/llms/help/payments/choose-what-a-payment-was-for.md)
- An agent with a key can send the same sentence through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
