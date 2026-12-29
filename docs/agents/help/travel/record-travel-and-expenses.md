---
title: Record travel claims and expenses
description: How a person creates, calculates, approves, books, pays out, attaches receipts to, downloads a PDF for, or reverses a travel claim (reiseregning) or employee outlay report (utleggsrapport) on the Reise og kjørebok page in Myntos. Use when someone asks how to register reiseregning, diett, kilometergodtgjørelse or utlegg in Myntos.
pages: /reise/
skill: myntos-reise
---

# Record travel claims and expenses

A **reiseregning** combines mileage (`Kjøring`), per-diem (`Diett`), unsubstantiated overnight allowance (`Nattillegg`), and receipt outlays (`Utlegg`) using verified Norwegian 2026 and 2027 rates (including PM-2026-11 state rates from 1 January 2027). An **utleggsrapport** is for documented receipt outlays alone. Once booked, Myntos posts a balanced double-entry voucher in the `REISE` journal (debiting `7100`, `7150`, `7140`/`7160` and `2710` input VAT where eligible, crediting `2910 Gjeld til ansatte`). Booked vouchers cannot be edited or deleted; mistakes are corrected by clicking «Reverser» with a written reason.

## They might ask

- «Hvordan lager jeg en reiseregning i Myntos?»
- «Hvordan fører jeg utlegg for ansatte med kvittering?»
- «Hvordan beregner jeg diett og måltidstrekk eller statens sats mot trekkfri sats?»
- "How do I book a travel claim and record the reimbursement in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator», or «Eier» to create, approve, book, pay out, or reverse claims. A «Leser» or «Revisor» can view claims and download PDFs.
- For an **ENK** (enkeltpersonforetak), flat-rate «Diett» and «Nattillegg» are not permitted under skatteloven § 6-1 and are hidden in the form; record actual hotel and meal receipts as «Utlegg» on account `7140` or `7160` instead, and use the «Kjørebok (ENK)» tab for private car mileage.

## Steps

1. Open «Mer» in the top menu → «Reise og kjørebok» (`https://myntos.no/reise/`).
2. Make sure the tab «Reiseregning og utlegg» is selected.
3. Optional: open «Satser og satskalkulator (trekkfri sats vs. Statens reiseregulativ)» to compare Skatteetaten's tax-free rates (`3,50 kr/km`, diett) against Statens reiseregulativ (`5,30 kr/km` in 2026; `5,71 kr/km` from 1 January 2027, plus diett with taxable/AGA excess).
4. In «Ny reiseregning eller utleggsrapport» (if previous claims are already listed, press «+ Ny reiseregning / utlegg» first to open the form), choose «Type krav» («Reiseregning (kjøring, diett, utlegg)» or «Utleggsrapport (kvitteringsutlegg)»).
5. For a reiseregning, choose «Satsordning»: «Trekkfrie satser (Skatteetaten)» or «Statens reiseregulativ» (`5,30 kr/km` in 2026; `5,71 kr/km` in 2027).
6. Fill in «Navn på den som krever» (and optionally link «Koblet til ansatt i lønn (valgfritt)» on AS companies so the approved claim can be paid out and reported in A-melding via «Lønn»), «Tittel», and optionally «Reisemål (valgfritt)», «Formål med reisen eller utlegget», «Avreise (valgfritt)», and «Hjemkomst (valgfritt)».
7. Fill in the lines under «Linjer» (click «+ Legg til linje» to add more):
   - **Kjøring**: «Dato», «Fra», «Til», «Kilometer», «Passasjerer», «Reg.nr (valgfritt)», and checkboxes «Tilhenger / utstyr (+1,00 kr/km)» and «Skogs- / anleggsvei (+1,00 kr/km)».
   - **Diett**: «Diettype», «Antall døgn/dager», and meal deduction checkboxes «Frokost dekket (-20 %)», «Lunsj dekket (-30 %)», and «Middag dekket (-50 %)».
   - **Nattillegg**: «Antall netter (452 kr/natt)».
   - **Utlegg**: «Beskrivelse», «Bruttobeløp (kr)», «Konto» (`7140`, `7160`, `7130`, `7100`), and «Mva-kode» (`0` for non-deductible food/tolls or non-VAT companies, `13` for 12 % transport/hotel, `1` for 25 % general purchases).
8. Check the live summary («Trekkfritt», «Trekkpliktig (AGA-grunnlag)», «Totalt krav») and click «Lagre utkast».
9. In «Reiseregninger og utlegg» below, first click «Godkjenn» to approve the draft, then click «Bokfør», pick «Bokføringsdato», and click «Bekreft bokføring». **This posts an irreversible voucher in the books.**
10. To attach receipts to the booked voucher, click «Last opp kvittering» and select the PDF or photo.
11. To download a printable claim with signature lines, click «Last ned PDF».
12. Once you have paid the employee from the bank, click «Registrer utbetaling», choose «Utbetalingsdato» and «Betalingskonto» (`1920 Bankinnskudd` or `1900 Kontanter`), and click «Bekreft utbetaling».
13. To undo a booked or paid claim, click «Reverser», type a written reason (at least 10 characters) in «Begrunnelse (bokføringsforskriften § 5-12)», and click «Bekreft reversering».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang til dette regnskapet.» | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for «Medlem» access |
| «selskapet var ikke mva-registrert …, så mva-kode … kan ikke gi fradrag på utlegg» | A deductible VAT code was chosen on an outlay for a non-VAT-registered date | Change «Mva-kode» to `0` |
| «Begrunnelsen må være minst 10 tegn.» | Reversal reason is too short | Write a fuller explanation of why the voucher is being reversed |
| Month or year locked error on booking/reversing | The chosen date is in a locked month or closed financial year | Pick an open date, or unlock the month under «Periodelås og hendelseslogg» |

## Good to know

- Allowances (`Kjøring`, `Diett`, `Nattillegg`) are always VAT-free. Only documented receipt outlays (`Utlegg`) can carry input VAT when the company is VAT-registered.
- If you use «Statens reiseregulativ», Myntos separates the tax-free part from the taxable excess («Trekkpliktig (AGA-grunnlag)»). When an approved or booked AS claim is pulled into a payroll run on «Lønn», Myntos automatically calculates forskuddstrekk and AGA on the taxable excess, reports the allowances in A-melding, and prevents duplicate payout on «Reise og kjørebok».
- Every posted voucher is linked directly to `/bilag/` under the `REISE` journal and included in SAF-T exports.

## Related

- [Keep a kjørebok for an ENK](https://myntos.no/llms/help/travel/keep-a-kjorebok-for-enk.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can do this through the API: [myntos-reise](https://myntos.no/llms/skills/myntos-reise.md)
