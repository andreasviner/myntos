---
title: Report AS dividends in Aksjonærregisteroppgaven (RF-1086)
description: How a person records an AS dividend event per shareholder under Hendelser i året on /aksjonaer/ so dividends are included correctly in RF-1086, and how that connects to booking utbytte on /laan/. Use when someone asks how to report utbytte in RF-1086 or why dividends must be entered in aksjeeierboken.
pages: /aksjonaer/ /laan/
skill: myntos-aksjonaer
---

# Report AS dividends in Aksjonærregisteroppgaven (RF-1086)

When an AS resolves and pays dividends (`utbytte`), two separate records are
needed: the bookkeeping provision and payout on «Lån og utbytte» (`/laan/`), and
the shareholder-level «Utbytte» event in «Aksjeeierbok» (`/aksjonaer/`) so that
Skatteetaten pre-fills each shareholder's personal tax return through RF-1086.

## They might ask

- «Hvordan rapporterer jeg utbytte i aksjonærregisteroppgaven (RF-1086)?»
- «Hvilket år skal utbyttet føres i på RF-1086: vedtaksåret eller regnskapsåret?»
- «Må jeg føre utbytte både på Lån og utbytte og på Aksjeeierbok?»
- "How do I report dividends per shareholder in RF-1086 in Myntos?"

## Before they start

- You need «Medlem», «Regnskapsfører», «Administrator», or «Eier» access to add events on
  `/aksjonaer/`.
- Remember Skatteetaten's year rule for RF-1086: dividends are reported in the
  **income year in which the general meeting resolved the dividend** (typically
  the spring of the following year for ordinary dividends from last year's
  profit).
- Make sure every shareholder entitled to the dividend is listed under
  «Aksjeeierbok» for that income year.

## Steps

1. Open `https://myntos.no/aksjonaer/` and select the income year in which the
   dividend was **resolved** (vedtaksåret) using `‹` and `›`.
2. If you already booked the dividend decision on «Lån og utbytte» (`/laan/`),
   click «Forhåndsutfyll utbytte» right above «Aksjeeierbok» (or inside
   «Hendelser i året»). Myntos pre-fills the decision date, total dividend, and
   proportional amount per shareholder automatically.
3. To enter a dividend manually, expand «Hendelser i året» and click «Registrer
   hendelse». Choose «Hendelsestype» = «Utbytte / aksjonærlån» and the matching
   «Undertype» (for example ordinary, additional, or extraordinary dividend).
4. Enter the resolution «Dato» and «Samlet beløp / aksjekapital (kr)» (the total
   dividend resolved for the class). Expand «Valgfrie felter (beskrivelse,
   overkurs, klokkeslett)» if you also want to add a description or per-share
   amount.
5. Under «Fordeling på aksjonærer», add one line per shareholder receiving
   dividends or click «Fordel etter eierandel» to split the total proportionally
   by share count. Tick «Vis kildeskatt» if withholding tax applies to a foreign
   shareholder.
6. Click «Lagre hendelse». The «Utbytte» column appears in «Aksjeeierbok»
   automatically for each shareholder.
7. Verify that no red validation errors appear at the top of `/aksjonaer/` before
   filing RF-1086 under «Kontroll og innsending til Skatteetaten».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Dividend paid in spring 2026 shows up in 2025 accounting (`8920`/`2800`) but not on 2025 RF-1086 | Ordinary dividends proposed for 2025 are resolved by the general meeting in 2026, so Skatteetaten taxes them in 2026 | Record the RF-1086 «Utbytte» event in the resolution year (2026), while keeping the accounting provision (`8920`/`2800`) on 31.12.2025 on `/laan/` |
| Red validation mismatch between total dividend and shareholder lines | Rounding or a missing shareholder caused the sum of lines to differ from the total | Edit or re-enter the «Utbytte» event so the shareholder lines sum exactly to the total dividend |

## Good to know

- Booking a dividend provision (`8920`/`2800`) and payout (`2800`/`1920`) on
  «Lån og utbytte» (`/laan/#utbytte`) handles the company's ledger; entering the
  «Utbytte» event on `/aksjonaer/` handles Skatteetaten's RF-1086 reporting.
- Keep the signed general meeting minutes (`generalforsamlingsprotokoll`) as
  documentation for both the bookkeeping voucher and the RF-1086 filing.

## Related

- [Record and pay out AS dividends](https://myntos.no/llms/help/opening-balance-and-year-end/record-and-pay-as-dividends.md)
- [File the shareholder register statement (RF-1086)](https://myntos.no/llms/help/shareholders/file-the-shareholder-register-statement.md)
- [Keep the shareholder register (aksjeeierbok)](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- An agent with a key can register dividend events through the API:
  [myntos-aksjonaer](https://myntos.no/llms/skills/myntos-aksjonaer.md)
