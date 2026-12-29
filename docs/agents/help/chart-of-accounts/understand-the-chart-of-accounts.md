---
title: Understand the chart of accounts
description: What the Kontoplan page in Myntos shows - every account with its NS 4102 number, name, næringsspesifikasjon post and status (Aktiv, Aktiv, bankkonto, Deaktivert, Brukes av Myntos) - how to find the page and how to look at another year. Use when someone asks what the kontoplan is, where to find it, or what a column or status on it means.
pages: /kontoplan/
skill: myntos-kontoplan
---

# Understand the chart of accounts

The chart of accounts (kontoplan) is the list of accounts the company's
entries are booked to. Each account has a four-digit number from the
Norwegian standard NS 4102, where the first digit is the class: 1 assets
(eiendeler), 2 equity and liabilities (egenkapital og gjeld), 3 income
(inntekter), 4 to 7 costs (kostnader), 8 financial items. Myntos sets up a
starter kontoplan for every company. Each account is also placed, per year,
in a post of the næringsspesifikasjon, the itemised statement of the
business's figures that goes with the tax return (skattemelding); the same
post is written into the SAF-T file.

## They might ask

- «Hvor finner jeg kontoplanen i Myntos?»
- «Hvordan laster jeg ned kontoplanen?»
- «Kan jeg eksportere bare kontoplanen uten bilag?»
- «Hva betyr «Brukes av Myntos» i kontoplanen?»
- «Hvilken post i næringsspesifikasjonen havner konto 6810 i?»
- «Hvorfor er det bare to mva-kontoer (2700 og 2710) i kontoplanen?»
- "Where is the chart of accounts in Myntos?"

## Before they start

- Any role with access to the books can look. Only «Regnskapsfører», «Administrator», and «Eier» (`ledger:chart`) can change it:
  [Who can change the chart of accounts](https://myntos.no/llms/help/chart-of-accounts/who-can-change-the-chart-of-accounts.md).

## Steps

1. Click the company's name at the top right and choose «Innstillinger for
   selskapet». In the «Selskapet» section, follow the link «kontoplanen»
   (`https://myntos.no/kontoplan/`).
2. The page heading is the company's name; the year shown is at the top
   right, with «‹» for the year before, «›» for the year after, **«Last ned
   CSV»** to download only the chart of accounts (without vouchers) as a
   Norwegian Excel-compatible CSV file, and **«Skriv ut»** to print the chart
   of accounts or save it as a clean black-on-white PDF (with navigation
   chrome, buttons, and forms hidden automatically).
3. The table lists every account by number:
   - «Konto»: the number. It never changes.
   - «Navn»: the account's name.
   - «Post i næringsspesifikasjonen»: the post's code and name for the year
     shown. «Valgt for hånd» under it means a person chose it rather than
     Myntos. «Ingen post for året» means the account was added after that
     year was closed.
   - «Status»: «Aktiv»; «Aktiv, bankkonto» (the company's money sits there,
     and the overview counts it as the bank:
     [Mark an account as a bank account](https://myntos.no/llms/help/chart-of-accounts/mark-an-account-as-a-bank-account.md));
     «Deaktivert» (hidden from new entries, kept for the years that used it);
     or «Brukes av Myntos» (Myntos posts to it itself, such as the bank
     account 1920 and the VAT accounts, so it can never be switched off or
     deleted).
4. A «Regnskapsfører», «Administrator», or «Eier» also sees the box «Legg til konto» and, on
   each row, the buttons «Endre navn», «Endre post», «Deaktiver» or «Aktiver»,
   «Merk som bankkonto» or «Ikke bankkonto» (accounts in class 1 and 2), and
   «Slett».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «selskapet har ikke noe regnskapsår 2027 i Myntos» | That year has not started in the books yet | Press «‹» to go back to a year the company has |
| «Regnskapsåret er avsluttet. Næringsspesifikasjonen for det er levert med disse postene, så de endres ikke her. …» | The year is closed | Its posts are frozen: [Change an account's post](https://myntos.no/llms/help/chart-of-accounts/change-an-accounts-post.md) |
| «Skatteetaten har ikke publisert postene for … ennå. Valgene under er fra listen for …» | The tax authority has not published that year's list of posts yet | Nothing to do; Myntos uses the latest published list |
| No buttons, no «Legg til konto» | Their role is «Medlem», «Leser», or «Revisor» | Ask a «Regnskapsfører», «Administrator», or «Eier» |

## Good to know

- A kontoplan belongs to one company. An account added here does not exist
  in the person's other companies.
- To export only the chart of accounts without vouchers, use **«Last ned
  CSV»** or **«Skriv ut»** on «Kontoplan» (`https://myntos.no/kontoplan/`).
  Every role with read access sees the exact same export buttons (an
  accountant has no separate hidden export button). For a full transfer
  including vouchers (for example to Kronel or another program), open
  «SAF-T» (`https://myntos.no/saft/`) and download a SAF-T file or
  «Regnskapsdump (ZIP)» (which also includes `rapporter/kontoplan.csv`).
- Every account, deactivated ones too, stays in the list for good once
  anything has been posted to it.
- Myntos intentionally uses two running NS 4102 VAT accounts: **2700 Utgående
  merverdiavgift** (output VAT on sales) and **2710 Inngående merverdiavgift**
  (input VAT on purchases), plus **2740 Oppgjørskonto merverdiavgift** (and
  on-demand **2711** for customs import VAT on `/toll-og-mva/`), instead of
  separate sub-accounts per VAT rate (`2701`, `2702`, `2713`, `2714`). Every
  voucher line stores its exact Skatteetaten SAF-T MVA code (`tax_code`), so
  the MVA-melding and SAF-T group each rate accurately without extra VAT
  accounts. Do not create extra VAT-rate sub-accounts or post manually to 2700,
  2710, or 2740 (and note that 2500 is corporate tax, not VAT).
- A farm or forest owner can add the farm sector's accounts (NIBIO's chart)
  with the card «Landbruk» at the bottom of the page:
  [Turn on farming](https://myntos.no/llms/help/farming/turn-on-farming.md).

## Related

- [Add an account](https://myntos.no/llms/help/chart-of-accounts/add-an-account.md)
- [Change an account's post](https://myntos.no/llms/help/chart-of-accounts/change-an-accounts-post.md)
- [Who can change the chart of accounts](https://myntos.no/llms/help/chart-of-accounts/who-can-change-the-chart-of-accounts.md)
- An agent with a key can read the kontoplan through the API:
  [myntos-kontoplan](https://myntos.no/llms/skills/myntos-kontoplan.md)
