---
title: Enter an opening balance
description: How a person types in the company's opening balance (inngående balanse) line by line on the Inngående balanse page in Myntos, or prefills it from a prior-year saldobalanse/årsregnskap PDF («Forhåndsvis fra PDF»), checks it and posts it. Use when someone asks how to enter the balances they brought from another accounting program or accountant (including DNB Regnskap or SpareBank 1 Regnskap), such as the bank balance, receivables, debts and equity at the start of the year.
pages: /inngaende-balanse/
skill: myntos-inngaende-balanse
---

# Enter an opening balance

The opening balance (inngående balanse) is the company's balance sheet on the
first day of its first year in Myntos, taken from the books it kept before.
Myntos posts it as one voucher dated 1 January. **Once posted it cannot be
edited or deleted**, because a posted voucher is permanent under Norwegian
bookkeeping law; a mistake is fixed by correcting it, which reverses the old
one and posts a new one. If the old program can export its SAF-T file,
[importing that](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saf-t-file.md)
is easiest, a
[saldobalanse file](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saldobalanse.md)
is easier than typing, and you can also prefill directly from a digital
prior-year saldobalanse or årsregnskap PDF using **«Forhåndsvis fra PDF»** on
`/inngaende-balanse/`. If you are moving from DNB Regnskap or SpareBank 1
Regnskap (Unimicro), see
[Move from DNB Regnskap or SpareBank 1 Regnskap (Unimicro) to Myntos](https://myntos.no/llms/help/getting-started/move-from-dnb-and-sparebank1.md).

## They might ask

- «Hvordan fører jeg inngående balanse i Myntos?»
- «Hvordan fører jeg startverdier / startbalanse for en forening med brukskonto og sparekonto?»
- «Hvor legger jeg inn saldoen på bankkontoen fra i fjor?»
- «Hvordan registrerer jeg aksjekapitalen og egenkapitalen ved oppstart i Myntos?»
- «Kan jeg laste opp saldobalansen eller årsregnskapet som PDF på Inngående balanse?»
- "How do I enter opening balances in Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier». A «Leser» sees the page but no
  form.
- The balances at the end of the last year kept elsewhere, per account,
  preferably from the saldobalanse the previous accountant made **after** the
  year-end («saldobalansen etter årsoppgjøret»), so the year's result is
  already on equity.
- Every account they will use must exist in the company's chart of accounts
  («Kontoplan»).
- The company's first year in Myntos must still be open.

## Steps

1. Open «Oversikt» in the top menu (`https://myntos.no/`) and, in the note
   under «Største poster i år», click «Inngående balanse»
   (`https://myntos.no/inngaende-balanse/`).
2. In the card «Saldoer per 1. januar …», either upload a digital prior-year
   saldobalanse or årsregnskap PDF via **«Forhåndsvis fra PDF»** (Myntos
   extracts balance-sheet accounts `1000`–`2999`, skips and flags any
   income-statement accounts `3000`–`8999`, and prefills the rows for your
   review without saving anything yet), or fill in one row per account by hand:
   - «Konto»: the four-digit account number, such as `1920`.
   - «Tekst»: optional, for example «Bankinnskudd».
   - «Kunde/leverandør»: leave at «Ingen» unless they are splitting customers
     or suppliers per invoice:
     [Split customers and suppliers in the opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/split-customers-and-suppliers-in-the-opening-balance.md).
   - «Debet» or «Kredit»: the amount, on one side only. Assets (bank,
     receivables) are debit; debt, share capital and equity are credit.
     `152 340,00` is fine.
3. Press «Legg til linje» for more rows, and «Fjern» on a row to drop it.
4. Press «Kontroller». Nothing is posted yet: Myntos checks the lines and
   shows «Gjennomgå før føring».
5. Read the review: every line, the «Sum» of debit and credit (which must be
   equal), and any messages. Red messages must be fixed first; press
   «Tilbake til skjemaet» to do so. See
   [Review an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/review-an-opening-balance.md).
6. When it is right, press «Før inngående balanse». This cannot be undone.
   The page says «Inngående balanse er ført som bilag …» and the balance now
   shows under «Ført inngående balanse».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No form and no buttons, only the text at the top | Their role is «Leser» | Ask someone with «Medlem» or more |
| The card «Ført inngående balanse» instead of the form | A balance is already posted | Correct it: [Correct an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/correct-an-opening-balance.md) |
| «Beløpet på linje … kan ikke leses.» | An amount is not a number | Type digits with a comma for øre |
| «Før inngående balanse» cannot be pressed | The review found errors (in red) | Fix them via «Tilbake til skjemaet», then «Kontroller» again |
| «Regnskapsåret … er avsluttet, og inngående balanse kan bare føres i et åpent år. …» | The first year is closed | An «Administrator» or «Eier» reopens it first |
| «Selskapet har ikke noe regnskapsår i Myntos.» | The company has no books in Myntos yet; a year opens with the first entry | Enter the first payment or invoice, then come back |
| «selskapet har allerede en inngående balanse. …» | One was posted meanwhile | Use «Rett inngående balanse» |

## Good to know

- It is posted as one voucher in its own journal, dated the first day of the
  company's first year in Myntos.
- **Multiple bank accounts (brukskonto and sparekonto):** `1920 Bankinnskudd`
  is seeded for the main operating account. To keep a savings account
  (`sparekonto`) separate, add a balance account (for example `1921`
  «Sparekonto») under «Kontoplan» (`https://myntos.no/kontoplan/` → «Legg til
  konto») and press «Merk som bankkonto». Register both 11-digit bank account
  numbers under «Innstillinger for selskapet» (`https://myntos.no/organisasjon/#selskap`
  → «Selskapet» → «Kontonummer» → «Legg til konto»), and optionally map the
  savings account to `1921` under «Betalinger og remittering»
  (`https://myntos.no/betalinger/` → «Kontoavstemming» → «Bankkonto mot
  hovedbok»). Then debit `1920` and `1921` on `/inngaende-balanse/`.
- **Associations (`forening` / `FLI`) and foundations:** associations have no
  share capital (`2000 Aksjekapital` is for AS). Enter opening equity in credit
  on `2050 Annen egenkapital` (and any liabilities on their `2xxx` debt
  accounts, never on `1500 Kundefordringer` or `8xxx`).
- VAT that was not settled at the turn of the year goes on 2740, not 2700 or
  2710.
- The file or figures they typed from are not stored; keep the previous year's
  approved annual accounts and saldobalanse as the documentation.
- If they would rather have their own AI do it, they can invite it with
  «Inviter en KI» under «Selskapet» → «Tilgang»; never paste a password into a
  chat.

## Related

- [Import a saldobalanse](https://myntos.no/llms/help/opening-balance-and-year-end/import-a-saldobalanse.md)
- [Move from DNB Regnskap or SpareBank 1 Regnskap (Unimicro) to Myntos](https://myntos.no/llms/help/getting-started/move-from-dnb-and-sparebank1.md)
- [Correct an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/correct-an-opening-balance.md)
- [Decide whether you need an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/decide-whether-you-need-an-opening-balance.md)
- An agent with a key can do this through the API:
  [myntos-inngaende-balanse](https://myntos.no/llms/skills/myntos-inngaende-balanse.md)
