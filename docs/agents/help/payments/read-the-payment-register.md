---
title: Read the payment register
description: What the register on the Bokfør page in Myntos shows: the columns «Dato», «Bilag», «Beskrivelse», «Beløp», «Bilagsfil», the details behind «Vis info», greyed-out reversed payments, folded corrections with «Rettet» and «Motpostert», and how many entries it lists. Use when someone asks how to see what has been booked, what a line in the register means, or how to find a payment.
pages: /kontantstrom/
skill: myntos-kontantstrom
---

# Read the payment register

Below the form on the «Bokfør» page is the register: every payment in and
out of the company's bank account and cash box, newest first. Nothing ever
disappears from it, because a posted entry stays in the books by law. A
corrected or reversed payment therefore leaves several entries behind, and the
register folds them into one line so one payment does not look like three.

## They might ask

- «Hvor ser jeg alt jeg har ført?»
- «Hva betyr «Rettet. 2 eldre bilag.»?»
- «Hvorfor er en betaling gjennomstreket?»
- «Hvilken mva-kode ble brukt på denne betalingen?»
- "Where do I see all my transactions in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can read the register. It is the
register of the company named at the top right of the screen.

## Steps

1. Open «Bokfør» in the top menu (`https://myntos.no/kontantstrom/`) and
   scroll below the form. The overview's «Se hele kontantstrømmen →» leads
   here too.
2. Each line is one payment:
   - «Dato»: the day the money moved.
   - «Bilag»: the bilag number, such as «2026-0014», counted from 0001 each
     year.
   - «Beskrivelse»: what it was for.
   - «Beløp»: the amount, VAT included, coloured for money in and money out.
   - «Bilagsfil»: the attached files, or «Legg ved bilag» when there are none.
3. Click «Vis info» at the end of a line for the rest: «Motpart», «Type»,
   «Konto», «Netto», «Mva», «Mva-kode», «Betalt via» («Bankkonto»,
   «Kredittkort» or «Kontant»), «Ført av», and the list of files. «Skjul info»
   closes it.
   A payment split into lines (a settlement, a payout less fees) says «Type:
   Sammensatt bilag, 4 linjer», and under «Linjer» lists each line with its
   account, VAT code and amount, + for money in and − for money out:
   [Split a payment into several lines](https://myntos.no/llms/help/payments/split-a-payment-into-lines.md).
4. A line with a small triangle in front of the date stands for several
   entries. The sentence under its description says which kind:
   - «Rettet. 2 eldre bilag.»: the payment was corrected. The line shows the
     corrected payment; the triangle shows the original and its reversal.
   - «Motpostert av bilag 2026-0022. Går i null.»: the payment was reversed.
     The line is greyed out and struck through, and with its reversal it comes
     to zero.

## Good to know

- Above the table you can filter by year («År»), VAT period («Termin / periode»,
  1. to 6. termin or custom dates), direction («Retning»), supplier or customer
  («Motpart»), and free-text search («Søk»). The register loads 200 entries per
  page; click «Vis flere» at the bottom to load older entries.
- A greyed-out, struck-through line is still part of the books. It is shown,
  not hidden, because the law wants the record to show what was undone.
- The payments here are the ones that moved money through the bank account,
  credit card (`2385`), or cash box. An invoice issued under «Faktura» is not
  listed: it is booked when it is issued and moves no money by itself.
- «Rediger», «Endre mva-kode på flere», and «Reverser» appear only for «Medlem»
  and above, and only on payments that still stand.

## Related

- [Understand the figures beside the register](https://myntos.no/llms/help/payments/understand-the-payment-figures.md)
- [See who recorded a payment](https://myntos.no/llms/help/payments/see-who-recorded-a-payment.md)
- [See the documents for a payment](https://myntos.no/llms/help/payments/see-the-documents-for-a-payment.md)
- An agent with a key can read the register through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
