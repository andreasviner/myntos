---
title: Export the trial balance and general ledger
description: How a person views and downloads the trial balance (saldobalanse) and general ledger (hovedbok / kontospesifikasjon) for any date range as PDF or CSV on the Regnskap page in Myntos. Use when someone asks for saldobalanse, råbalanse, hovedbok, or kontospesifikasjon.
pages: /regnskap/
skill: myntos-regnskap
---

# Export the trial balance and general ledger

Norwegian bookkeeping law (bokføringsloven § 5) requires every company to be
able to produce its trial balance («Saldobalanse») and general ledger
(«Hovedbok»). Both live as tabs on «Regnskap» (`https://myntos.no/regnskap/`),
work for any date range, and export cleanly to PDF and Norwegian Excel CSV.

## They might ask

- «Hvor finner jeg saldobalansen i Myntos?»
- «Hvordan eksporterer jeg hovedboken som PDF eller Excel?»
- «Kan jeg hente hovedbok bare for konto 1920?»
- "Where do I download a trial balance or general ledger in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can view and download both reports.

## Steps

### Saldobalanse

1. Open «Regnskap» (`https://myntos.no/regnskap/`) and select the
   «Saldobalanse» tab.
2. Choose «Fra dato» and «Til dato» (defaults to the latest active financial
   year). Tick «Vis kontoer uten bevegelse» if you also want accounts with zero
   balance and no movements.
3. Press «Vis». Each account shows «IB», «Debet», «Kredit», «Endring», and
   «UB», with a balance check («Debet og kredit stemmer») at the top.
4. Click any account number to jump straight into «Hovedbok» for that account
   and period.
5. Press «Last ned PDF» or «Last ned CSV» to download the report.

### Hovedbok

1. On «Regnskap» (`https://myntos.no/regnskap/`), select the «Hovedbok» tab.
2. Choose «Fra dato» and «Til dato». Optionally type an account number in
   «Konto» (for example `1920`) to view a single account, or leave it blank for
   every account with a balance or posting.
3. Press «Vis» (or «Nullstill» to clear the account filter). Each account lists
   its «Inngående saldo», every posted voucher line chronologically with
   running balance («Saldo»), and «Utgående saldo og periodesum».
4. Press «Last ned PDF» or «Last ned CSV» to download the general ledger.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «kontoplanen har ingen konto …» | The number typed in «Konto» is not in the company's chart of accounts | Check the account number under «Kontoplan» or press «Nullstill» to see all accounts |
| «fra-dato kan ikke være etter til-dato» | «Fra dato» is later than «Til dato» | Pick a valid date range and press «Vis» |
| «Udisponert resultat tidligere år» at the bottom of «Saldobalanse» | An earlier financial year has not been closed yet | Close the earlier year under «Årsavslutning»: [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md) |

## Good to know

- Opening balance vouchers in the `IB` journal dated on «Fra dato» appear as
  «IB» rather than period debit/credit, matching SAF-T.
- Profit-and-loss accounts open every calendar year at zero.
- CSV files use UTF-8 with BOM, semicolon separators, and comma decimals so
  Norwegian Excel opens æ, ø, å and numbers directly without import wizards.

## Related

- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can fetch the same data and exports:
  [myntos-regnskap](https://myntos.no/llms/skills/myntos-regnskap.md)
