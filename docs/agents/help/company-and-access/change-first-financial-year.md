---
title: Change the first financial year
description: How an administrator changes «Første regnskapsår i Myntos» on the company page, when moving the start year earlier or later is allowed under Norwegian bookkeeping rules, how SAF-T import extends earlier years automatically, and what happens if they choose to delete the company and start over instead. Use when someone picked the wrong start year during setup or asks how to change the first financial year.
pages: /organisasjon/
skill: myntos-selskap
---

# Change the first financial year

«Første regnskapsår i Myntos» is the first calendar year the company keeps
books in Myntos, not the year the company was founded. It decides how far back
vouchers may be dated and which year «Inngående balanse» applies to.

An administrator can change it on the company page without deleting the
company, so Altinn confirmation, EHF/Peppol registration, bank accounts, logo
and invited colleagues stay in place.

## They might ask

- «Hvordan endrer jeg første regnskapsår i Myntos?»
- «Jeg valgte feil oppstartsår da jeg satte opp selskapet»
- «Jeg skrev stiftelsesåret i stedet for første regnskapsår»
- «Jeg skal føre fjorårets regnskap, men selskapet starter i år»
- "How do I change the first financial year in Myntos?"

## Before they start

- The role «Administrator» or «Eier» in this company. Everyone else sees the
  year without a pencil:
  [Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md).
- Know which rule applies to the company's current books:
  - **Empty books** (no vouchers, opening balances, closed years, fixed asset
    openings, locks or filings): the start year can be moved either earlier or
    later freely.
  - **Books with entries, moving earlier**: allowed once every year is open
    (reopen any closed year under «Årsavslutning» first) and any standing
    opening balance has been withdrawn («Trekk den tilbake» on «Inngående
    balanse») and no fixed asset openings sit on the old start year.
  - **Books with entries, moving later**: allowed only past completely empty,
    open leading years. Moving past any year that holds vouchers (including
    reversed ones), opening balances, period locks, fixed assets, budgets or
    filings is refused, because Norwegian bookkeeping law (bokføringsloven)
    forbids hiding or deleting years with entries.

## Steps

1. Open the company page: click the company's name at the top right and choose
   «Innstillinger for selskapet» (`https://myntos.no/organisasjon/`).
2. In «Selskapet», press the pencil at the end of «Første regnskapsår i Myntos»
   («Endre første regnskapsår i myntos»).
3. Type the four-digit year (`2000`–`2100`).
4. Press «Lagre». («Avbryt» closes the line without changing anything.) The
   card says «Lagret.» when the start year has moved.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «kan ikke flytte første regnskapsår til … mens regnskapsår er avsluttet (…). Gjenåpne avsluttede år under Årsavslutning først.» | One or more financial years are closed | Reopen the closed year(s) under «Årsavslutning», then try again: [Reopen a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/reopen-a-financial-year.md) |
| «kan ikke flytte første regnskapsår til … så lenge det finnes en inngående balanse i …. Trekk den tilbake på Inngående balanse først, og endre deretter oppstartsåret.» | A standing opening balance is posted on the old start year | Open «Inngående balanse», press «Trekk den tilbake» to reverse it, change the start year, and enter the opening balance for the new first year: [Reverse an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/reverse-an-opening-balance.md) |
| «kan ikke flytte første regnskapsår til … fordi anleggsregisteret har inngående saldoverdier eller eiendeler knyttet til …» | Fixed asset opening values or assets are tied to the old start year or years in between | Clear or adjust the opening values under «Anlegg» first: [Enter the opening saldi](https://myntos.no/llms/help/opening-balance-and-year-end/enter-the-opening-saldi.md) |
| «kan ikke flytte første regnskapsår til … fordi det allerede finnes … før …» | An earlier year already has entries, filings, locks or other year-bound records | Years with entries cannot be trimmed away under bokføringsloven. Keep the earlier start year, or delete the company and start fresh if the entries were only a test |
| «selskapet er oppløst …, så første regnskapsår kan ikke settes etter …» | The company has been dissolved and closed on an earlier date | The first financial year cannot be later than the year the company wound up |
| «det pågår en SAF-T-innlesing for selskapet; vent til den er ferdig før du endrer første regnskapsår» | A SAF-T import is currently running | Wait until the import finishes, then try again |
| «Første regnskapsår må være et årstall mellom 2000 og 2100.» | Outside the allowed year range or not four digits | Enter a valid four-digit year from `2000` to `2100` |
| No pencil at the end of «Første regnskapsår i Myntos» | Their role is «Leser» or «Medlem» | Ask an «Administrator» or «Eier» of these books |

## Good to know

- **Moving books from another program via SAF-T:** you do not need to change
  the start year first when importing older years on
  `https://myntos.no/tidligere-program/`. Uploading SAF-T files automatically
  extends earlier financial years backwards for the years the files cover:
  [Bring your books over from the previous program's SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md).
  If your SAF-T files start *later* than «Første regnskapsår i Myntos», move
  the start year forward here first while the books are empty.
- **Standard VAT rates apply from 2022:** Norway's current VAT rates (25 %,
  15 %, 12 %, 11.11 %) have applied unchanged since 1 October 2021 (before that
  the low rate was temporarily 6 % and 8 %). If you set «Første regnskapsår i
  Myntos» earlier than 2022, 0 % VAT codes cover the earlier years while
  standard positive VAT rates start on 1 January 2022 so Myntos never silently
  calculates wrong historical VAT.
- **If you still want to delete the company and start over:** an owner can
  delete the company on `https://myntos.no/slett-selskap/`. If nothing has been
  entered yet, it is deleted immediately; if anything has been entered, the
  books are kept locked for five years under bokføringsloven § 13 (an owner can
  reopen them under «Slettede selskaper» until then). Either way, the same
  organisasjonsnummer can be set up again straight away with fresh books. Note
  that Altinn confirmation, EHF/Peppol setup, bank accounts, logo and members
  then have to be set up again:
  [Delete a company](https://myntos.no/llms/help/company-and-access/delete-a-company.md).
- An AI agent with a key can read `first_financial_year` on the company, but
  cannot change it. The person changes it themselves on «Innstillinger for
  selskapet».

## Related

- [Set up the books for your company](https://myntos.no/llms/help/getting-started/set-up-the-books-for-your-company.md)
- [Edit the company's details](https://myntos.no/llms/help/company-and-access/edit-company-details.md)
- [Reverse an opening balance](https://myntos.no/llms/help/opening-balance-and-year-end/reverse-an-opening-balance.md)
- [Reopen a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/reopen-a-financial-year.md)
- [Delete a company](https://myntos.no/llms/help/company-and-access/delete-a-company.md)
- An agent with a key can read the start year through the API, but not change
  it: [myntos-selskap](https://myntos.no/llms/skills/myntos-selskap.md)
