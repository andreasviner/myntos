---
title: Send the MVA-melding
description: How a person sends (files) the VAT return, the mva-melding, to Skatteetaten from the Mva-melding page in Myntos, from ID-porten login through the check to the confirmation, and what happens afterwards. Use when someone asks how to send, file or deliver the mva-melding in Myntos, or when their AI has asked them to file it.
pages: /mva/
skill: myntos-mva
---

# Send the MVA-melding

Sending the MVA-melding files it with Skatteetaten through Altinn. On the
Mva-melding page, the default path validates and submits in a single confirmed
step: Myntos sends the return to Skatteetaten's validation first, submits it
immediately if Skatteetaten reports zero discrepancies («ingen avvik»), and
pauses before Altinn if Skatteetaten returns any warnings or blocking errors.
ID-porten login happens automatically on the way if needed. **A sent melding
cannot be withdrawn.** It can only be replaced by sending a new melding for the
same termin.

## They might ask

- «Hvordan sender jeg mva-meldingen i Myntos?»
- «Hvordan leverer jeg mva for 5. termin?»
- «KI-en min ba meg sende mva-meldingen. Hva gjør jeg?»
- "How do I file the VAT return from Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier», and the right to report VAT
  for the company in Altinn.
- BankID, Buypass or Commfides for ID-porten.
- The termin has ended, and the figures are right:
  [See what is owed for a VAT period](https://myntos.no/llms/help/vat/see-what-is-owed-for-a-termin.md).

## Steps

1. Open `https://myntos.no/mva/` (from «Oversikt», the card «Merverdiavgift»,
   «Mva-meldingen →») and click «Se meldingen» on the termin. If an AI asked
   them to file, the request under «Godkjenning» leads to the same place.
2. Read the lines, the total («Å betale» or «Til gode»), and «Avstemming og
   avvikskontroll». Optionally enter a note under «Merknad til Skatteetaten
   (valgfritt)».
3. Tick the box «Jeg har gått gjennom tallene og vil kontrollere og sende
   mva-meldingen for …», which names the company, its organisation number, the
   termin and the amount. Check all four.
4. Press «Kontroller og send mva-meldingen (…)». This is the step that submits
   immediately if validation passes cleanly without findings. If they are not
   logged in with ID-porten yet, the press goes through ID-porten first and
   continues automatically when they return:
   [Log in with ID-porten to file the VAT return](https://myntos.no/llms/help/vat/log-in-with-id-porten-for-the-vat-return.md).
   (To run a dry-run check without sending, press «Kun kontroller hos
   Skatteetaten» instead:
   [Check the VAT return with Skatteetaten](https://myntos.no/llms/help/vat/check-the-vat-return-with-skatteetaten.md).)
5. What happens next depends on Skatteetaten's validation answer:
   - **Clean validation («ingen avvik»):** the return is submitted immediately.
     The page says «Meldingen er kontrollert uten avvik, sendt inn, og
     kvitteringen er lagret.» or «Meldingen er sendt. Kvitteringen hentes
     automatisk.» When the receipt is not immediately ready, Myntos polls
     Skatteetaten automatically («Henter kvittering og betalingsinformasjon fra
     Skatteetaten …»).
   - **Warnings or remarks («avvikende skattemelding»):** submission pauses and
     nothing is sent yet. The page scrolls to the box «Send inn», lists the
     findings, and lets them either add a merknad and re-check or tick «Jeg har
     gått gjennom meldingen og vil sende den inn for …» and press «Send inn
     mva-meldingen (…)» to submit anyway.
   - **Blocking errors:** submission stops and nothing is sent. The box «Send
     inn» explains what Skatteetaten would reject:
     [Fix a VAT return Skatteetaten would reject](https://myntos.no/llms/help/vat/fix-a-vat-return-skatteetaten-would-reject.md).
6. Under «Meldinger for terminen», the termin's status becomes «Sendt og
   mottatt» or «Sendt, venter på kvittering».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Kryss av for bekreftelsen over før du kontrollerer og sender mva-meldingen.» | The confirmation checkbox was not ticked | Check the company, termin and amount, tick the box, and press «Kontroller og send mva-meldingen (…)» again |
| Box «Send inn» appears saying «Innsendingen ble satt på pause fordi Skatteetaten ga merknader …» | Skatteetaten returned non-blocking remarks, so Myntos paused before sending | Review the findings, optionally add a merknad and check again, or tick the box in «Send inn» and press «Send inn mva-meldingen (…)» |
| «regnskapet for terminen er endret siden beløpet ble vist; …» or «regnskapet for terminen er endret etter kontrollen; kontroller meldingen på nytt» | The books changed between preview/check and sending | Reload or re-check, review the new figures, then send |
| «Innsendingen stoppet underveis. …» | Altinn stopped partway | [Handle a submission that stopped partway](https://myntos.no/llms/help/vat/handle-a-submission-that-stopped-partway.md) |
| «Meldingen for terminen er sendt. …» where the button was | The termin is already sent, and the books still say the same | Nothing to send. A new melding is only for a change: [Correct a VAT return already sent](https://myntos.no/llms/help/vat/correct-a-vat-return-already-sent.md) |
| «Du er logget inn, men meldingen ble ikke sendt: tallene eller statusen for terminen har endret seg. Se over terminen.» | The press went through ID-porten, and meanwhile the books changed or the melding was sent from another tab | Review the termin again before trying again |
| «logg inn med ID-porten for å kontrollere og sende mva-meldingen» | The login did not take, even after the trip through ID-porten | Reload and press again |

## Good to know

- What is sent is exactly the melding that was checked, never a newer one.
- When it is sent, Myntos moves the termin's VAT onto account 2740 in a
  voucher of its own:
  [Understand the VAT settlement voucher](https://myntos.no/llms/help/vat/understand-the-vat-settlement-voucher.md).
- Paying is separate, from the bank: [Get the receipt and payment details](https://myntos.no/llms/help/vat/get-the-receipt-and-payment-details.md).
  Recording it in the books is one button, «Før betalingen»:
  [Record the VAT payment or refund](https://myntos.no/llms/help/vat/record-the-vat-payment-or-refund.md).
- An AI can prepare the melding and ask, but never send it:
  [Let an AI prepare the VAT return](https://myntos.no/llms/help/vat/let-an-ai-prepare-the-vat-return.md).

## Related

- [Correct a VAT return already sent](https://myntos.no/llms/help/vat/correct-a-vat-return-already-sent.md)
- [Approve what an AI asks](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md)
- An agent with a key can review the melding and ask the person to send it:
  [myntos-mva](https://myntos.no/llms/skills/myntos-mva.md)
