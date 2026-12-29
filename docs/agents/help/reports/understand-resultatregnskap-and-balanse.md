---
title: Understand Resultatregnskap and Balanse on the Regnskap page
description: How a person reads Resultatregnskap (income statement) and Balanse (balance sheet) on /regnskap/, switches between År for år and Valgt periode, drills down to accounts and vouchers, and downloads PDF or CSV. Use when someone asks how to read resultatregnskap, balanse, or period reports in Myntos.
pages: /regnskap/
skill: myntos-regnskap
---

# Understand Resultatregnskap and Balanse on the Regnskap page

The «Resultat og balanse» tab on `/regnskap/` shows the company's income
statement («Resultatregnskap») and balance sheet («Balanse») straight from your
posted ledger, either side by side across financial years («År for år») or for
any custom date range («Valgt periode»).

## They might ask

- «Hvordan leser jeg resultatregnskap og balanse i Myntos?»
- «Hvordan ser jeg resultat og balanse for bare ett kvartal eller en måned?»
- «Hvordan finner jeg bilagene bak et tall i resultatregnskapet?»
- «Kan jeg laste ned resultatregnskap og balanse som PDF eller Excel?»
- "How do I read the income statement and balance sheet in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can view and download reports on
  `/regnskap/`.
- Open «Regnskap» from the «Mer» menu (or go to `https://myntos.no/regnskap/`).

## Steps

1. Open `https://myntos.no/regnskap/` and make sure the «Resultat og balanse»
   tab is selected.
2. Choose how to view the figures:
   - Press «År for år» to compare full financial years side by side in columns.
   - Press «Valgt periode», enter «Fra dato» and «Til dato», and press «Vis» to
     view a custom range (such as a month, quarter, or year-to-date).
3. Read «Resultatregnskap» first:
   - Shows operating income (account class `3xxx`), cost of goods (`4xxx`),
     payroll (`5xxx`), operating expenses (`6xxx`–`7xxx`), financial items
     (`80xx`–`81xx`), and profit before/after tax.
4. Scroll down to «Balanse»:
   - Shows assets («Eiendeler», `1xxx`: fixed assets, receivables `1500`, bank
     `1920`) on one side and equity plus liabilities («Egenkapital og gjeld»,
     `2xxx`: share capital `2000`, payables `2400`, tax/VAT/payroll liabilities)
     on the other. Total assets always equal total equity and liabilities.
5. Click any summary row to expand the individual NS 4102 accounts inside that
   line, and click an account amount to see the underlying vouchers in the
   ledger.
6. Press «Last ned PDF» for a clean report to share with a bank, board, or
   accountant, or «Last ned CSV» to open the numbers in Excel.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Resultatregnskap» shows 0 kr for the selected dates | No vouchers have been posted in that period | Check «Fra dato» and «Til dato», or switch to «År for år» to see which years have postings |
| Balance sheet shows an unexpected bank or equity balance in the first year | Opening balances (`IB`) from a previous program were not entered yet | Enter the opening balances on «Inngående balanse» (`/inngaende-balanse/`) |
| Net profit appears on a separate interim line in «Balanse» | The financial year has not been closed yet, so the year's profit has not been moved to `2050` | Normal during an open year; the transfer happens when you run «Årsavslutning» (`/arsavslutning/`) |

## Good to know

- «Resultatregnskap» measures performance **during** a period (from date to
  date), while «Balanse» is a snapshot **as of** the end date («Til dato»).
- Use «Saldobalanse» (the second tab on `/regnskap/`) when you need opening
  balance («IB»), «Debet», «Kredit», «Endring», and closing balance («UB») for
  every single account.

## Related

- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- [Find what is behind a figure](https://myntos.no/llms/help/reports/find-what-is-behind-a-figure.md)
- [Export trial balance and general ledger](https://myntos.no/llms/help/reports/export-trial-balance-and-general-ledger.md)
- An agent with a key can fetch income statements and balance sheets through the
  API: [myntos-regnskap](https://myntos.no/llms/skills/myntos-regnskap.md)
