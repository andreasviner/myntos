---
title: Record and pay out AS dividends (8920, 2800, 1920)
description: How an AS records a dividend resolution, books the provision (8920/2800), books full or partial dividend payouts (2800/1920), and reverses a payout or provision on /laan/#utbytte. Use when someone asks how to book utbytte in an AS in Myntos.
pages: /laan/ /aksjonaer/
skill: myntos-laan
---

# Record and pay out AS dividends (8920, 2800, 1920)

In a Norwegian AS, dividends (`utbytte`) are booked in two steps: first the
equity provision (`Debet 8920 Avsatt utbytte / Kredit 2800 Avsatt utbytte`),
then the bank payout (`Debet 2800 / Kredit 1920`). Both steps are handled under
the «Utbytte (AS)» tab on `/laan/` without VAT.

## They might ask

- «Hvordan bokfører jeg avsatt utbytte og utbetaling av utbytte i et AS?»
- «Skal ordinært utbytte bokføres per 31.12 eller på vedtaksdatoen?»
- «Kan jeg utbetale utbytte i flere omganger (delutbetaling)?»
- «Hvordan reverserer jeg en utbytteavsetning eller utbetaling?»
- "How do I book AS dividends in Myntos?"

## Before they start

- Only an **AS** can pay dividends. An **ENK** uses private withdrawals on
  `2060 Privatkonto` instead (see
  [Book an owner outlay or private withdrawal](https://myntos.no/llms/help/payments/book-an-owner-outlay-or-private-withdrawal.md)).
- Booking or reversing dividends requires «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- Ensure the company has sufficient free equity (`fri egenkapital`) under
  aksjeloven § 8-1 and a signed board proposal / general meeting resolution.

## Steps

1. Open `https://myntos.no/laan/#utbytte` (the «Utbytte (AS)» tab).
2. Under «Nytt utbyttevedtak (AS)», fill in:
   - «Regnskapsår» (the financial year the profit comes from)
   - «Vedtaksdato» (the date the general meeting adopted the dividend)
   - «Type utbytte» («Ordinært utbytte», «Tilleggsutbytte», or «Ekstraordinært
     utbytte»)
   - «Samlet utbyttebeløp (kr)»
   - Optional «Notat / generalforsamlingsprotokoll (valgfritt)»
3. Press «Registrer utbyttevedtak». No voucher is posted yet; an unposted draft
   can be removed with «Slett utkast».
4. On the dividend card under «Utbyttevedtak og utbetalinger», press «Bokfør
   avsetning (8920/2800)», verify «Bokføringsdato» (defaults to `31.12` of the
   financial year for «Ordinært utbytte», or the resolution date for
   «Tilleggsutbytte» / «Ekstraordinært utbytte»), and press «Bekreft avsetning».
5. When money is transferred from the company bank account to shareholders,
   press «Bokfør utbetaling (2800/1920)», confirm «Utbetalingsdato», «Beløp
   (kr)» (edit for a partial payout), and «Betalingskonto» (`1920`), then press
   «Bekreft utbetaling».
6. Once the dividend is paid out (or resolved), also register the «Utbytte»
   event per shareholder on «Aksjeeierbok» (`/aksjonaer/`) for the resolution
   year so RF-1086 matches.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Utbytte gjelder aksjeselskap (AS)» | The company is registered as an ENK | Use «Bokfør» (`/kontantstrom/`) to record private withdrawals against `2060` |
| Cannot press «Reverser avsetning» | One or more bank payouts are still active on the dividend | Open «Utbetalingshistorikk», press «Reverser utbetaling» on each payout first (with at least 10 characters reason), then press «Reverser avsetning» |
| Year `31.12` is already closed when booking «Ordinært utbytte» | The financial year was closed on `/arsavslutning/` before the dividend provision was booked | Reopen the year on `/arsavslutning/` (if årsregnskapet is not adopted yet), book `8920`/`2800`, and close again |

## Good to know

- Partial payouts set status to «Delvis utbetalt» and track «Gjenstående
  ubetalt» until the full amount reaches 0,00 kr («Utbetalt»).
- When you run «Årsavslutning» after booking `8920`/`2800`, Myntos automatically
  keeps `8920` as equity disposition and transfers only the remaining profit to
  retained earnings (`8960`/`2050`).

## Related

- [Report AS dividends in Aksjonærregisteroppgaven (RF-1086)](https://myntos.no/llms/help/shareholders/report-dividends-in-rf-1086.md)
- [Manage loans, amortization schedules and AS dividends](https://myntos.no/llms/help/opening-balance-and-year-end/manage-loans-and-dividends.md)
- [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md)
- An agent with a key can register and book dividends through the API:
  [myntos-laan](https://myntos.no/llms/skills/myntos-laan.md)
