---
title: Check VAT reconciliation and deviations before filing
description: How a person reviews the automatic «Avstemming og avvikskontroll» card on the «Mva-meldingen» page in Myntos before checking and sending a VAT return, including ledger vs return balance checks, unsettled prior terms, open balance on 2740, unusual swings against earlier terms, exempt sales and unbooked invoices in «Innboks». Use when someone asks how to verify their mva-melding before submitting or what a warning on «Avstemming og avvikskontroll» means.
pages: /mva/
skill: myntos-mva
---

# Check VAT reconciliation and deviations before filing

Whenever a person opens a termin on **«Mva-meldingen»**
(`https://myntos.no/mva/`), Myntos automatically runs a rule-based check and
shows **«Avstemming og avvikskontroll»** right above «Kontroller og send
mva-meldingen (…)» and «Kun kontroller hos Skatteetaten». It uses only the company's
ledger, earlier VAT returns and «Innboks» inbox (no AI is needed, so it works
just the same when KI is switched off).

## They might ask

- «Hvordan avstemmer jeg mva-meldingen før innsending?»
- «Hva betyr advarselen under «Avstemming og avvikskontroll» på mva-siden?»
- «Hvorfor står det uventet åpen saldo på 2740?»
- «Hvorfor varsler mva-meldingen om ubokførte leverandørfakturaer i Innboks?»

## Before they start

- Any role that can read the books («Leser» and up) sees the check.
- To fix an entry or book an unbooked invoice before filing, they need write
  access («Medlem», «Regnskapsfører», «Administrator» or «Eier»).

## Steps

1. Open **«Mva-meldingen»** (`https://myntos.no/mva/`) and click
   **«Se meldingen»** on the termin they want to inspect.
2. Scroll past the VAT code table and totals to **«Avstemming og
   avvikskontroll»**.
3. If everything matches and no deviations are found, the card shows
   **«Ingen avvik funnet»**.
4. Otherwise, each finding appears with a badge (**«Advarsel»** for things to
   investigate before sending, or **«Merknad»** for informational reminders),
   an explanation, and any relevant amount or voucher/code reference:
   - **Account vs. return discrepancy** (`2700` or `2710`/`2711`): something was
     booked directly to a VAT account without a VAT code. Inspect the named
     voucher under «Bilag» and correct it before filing.
   - **Unsettled prior terms** or **open balance on `2740 Oppgjørskonto mva`**:
     an earlier ended termin in the same year has not been filed or marked as
     filed elsewhere, or a balance remains open on account `2740` past its due
     date.
   - **Changes against earlier terms**: sales basis or net VAT shifted by more
     than 50 % and more than 10 000 kr compared with the previous 2 to 3
     terms (once a non-trivial baseline exists), the return flipped from payable
     VAT to a refund compared with the previous 1 to 3 terms, or a previously
     regular SAF-T VAT code dropped to 0.
   - **Exempt or zero-rated sales** (code `5` or `6`): reminder to verify that
     documentation for the VAT exemption or exception is in place.
   - **Unbooked supplier bills in «Innboks»**: supplier invoices received via
     EHF or e-mail dated inside the termin are still unbooked. Click
     **«Åpne Innboks →»** to book them first if they carry deductible input VAT
     for this termin.
5. Once every warning is understood or corrected, tick the confirmation box and
   continue with **«Kontroller og send mva-meldingen (…)»** (or **«Kun
   kontroller hos Skatteetaten»** for a dry run).

## Good to know

- «Avstemming og avvikskontroll» is advisory and does not block downloading XML
  or checking with Skatteetaten, except where hard blockers (such as the termin
  not having ended yet) apply.
- It runs deterministically without KI and never sends data to any AI model.
- For a company that files two returns (primærnæring and alminnelig), the check
  compares prior terms within the selected melding and compares `2700`/`2710`
  against all coded lines for those dates.

## Related

- [See what is owed for a VAT period](https://myntos.no/llms/help/vat/see-what-is-owed-for-a-termin.md)
- [Find out why the VAT return cannot be sent](https://myntos.no/llms/help/vat/find-out-why-the-vat-return-cannot-be-sent.md)
- [Check the VAT return with Skatteetaten](https://myntos.no/llms/help/vat/check-the-vat-return-with-skatteetaten.md)
- [Send the MVA-melding](https://myntos.no/llms/help/vat/send-the-vat-return.md)
- An agent with a key can run the same check through the API:
  [myntos-mva](https://myntos.no/llms/skills/myntos-mva.md)
