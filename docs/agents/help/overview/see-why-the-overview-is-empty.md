---
title: See why the overview is empty
description: What it means when the Myntos front page shows «Ingen regnskap ennå», «Ingen betalinger registrert i Myntos ennå», «Ingen tall å vise for i år» or «Ingenting er ført i … ennå», and what the person does next, including when they are not allowed to add a company. Use when someone asks why their Myntos overview is empty, shows no figures or zeros after importing last year, or asks them to add a company.
pages: /
skill: myntos-selskap
---

# See why the overview is empty

The overview shows one company's year. It is empty in two different
situations: the account has no company's books yet, or the company has books
but nothing has been registered in them this year. The page says which.

## They might ask

- «Hvorfor er oversikten min tom?»
- «Det står «Ingen regnskap ennå», hva gjør jeg?»
- «Hvorfor vises ingen tall på forsiden?»
- "Why is my Myntos dashboard empty?"

## Before they start

They need to be signed in.

## Steps

1. Open `https://myntos.no/` («Oversikt» in the top menu) and read what it
   says.
2. **«Ingen regnskap ennå»**: the account has no company yet. Click «Sett opp
   selskap», «Fakturer som privatperson (uten org.nr.)», or «Prøv med et
   testforetak» to set up the books: Myntos sets up the chart of accounts, VAT
   codes and the financial year by itself, and fetches the company from Altinn
   if the person has rights there.
3. **«Du har ikke tilgang til å opprette selskaper på denne kontoen. Be en
   administrator om å gjøre det.»** under that card: they may not add
   companies. An administrator adds the company, or invites them to one that
   exists.
4. **«Kom i gang med regnskapet» (when the books have no vouchers yet):** for a
   new company with zero entries, the overview shows a compact start card with
   direct shortcuts («Hent fra tidligere program», «Lag første faktura»,
   «Registrer første bilag») and live setup progress linking to
   «Fullfør oppsett →» (`/organisasjon/#oppsett`), while keeping empty tables
   and zeroed forecasts out of the way. Click «Vis tom oversikt» to inspect the
   empty tables right away. Once dismissed (or when payments are empty after
   older entries exist), «Ingen betalinger registrert i Myntos ennå.» under
   «Siste bevegelser» and «Ingen tall å vise for i år.» under «Største poster i
   år» explain that no payment has been registered in Myntos this year. Click
   «Registrer inntekt» or «Registrer utgift» to register the first one.
   Vouchers brought over from another program, the opening balance and manual
   vouchers are listed under «Bilag» («Se alle bilag →»):
   [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md).
   While an import from another program is running, ready for review, or failed,
   the overview displays its status card («Myntos leser SAF-T-filene»,
   «SAF-T-filene er lest», «SAF-T-filene kunne ikke leses»).
5. **«Ingenting er ført i … ennå»** (or **«Regnskapet er ført til …»**) above
   the cards: nothing has been posted since a VAT deadline passed, typically
   because only last year was brought over from the old program. It never
   shows just because a new year began. «Se regnskapet år for år» shows the
   years that are there; «Hent fra det gamle programmet» (for «Medlem» and up)
   brings the rest in. Meanwhile the VAT card shows «–», because the payment or
   refund since is not in the books:
   [Read the overview](https://myntos.no/llms/help/overview/read-the-overview.md).
6. **«Vi fikk ikke hentet oversikten.»**, or another message at the top:
   loading failed. Reload the page.

## Good to know

- Someone invited to a company's books sees that company here once they have
  accepted the invitation.
- The figures are for the current calendar year. A company whose payments are
  all from earlier years shows nothing under «Største poster i år», but its
  older payments are still under «Bokfør», and every year's result and
  balance sheet is under «Regnskapet år for år»:
  [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md).

## Related

- [Read the overview](https://myntos.no/llms/help/overview/read-the-overview.md)
- [Accept an invitation](https://myntos.no/llms/help/getting-started/accept-an-invitation.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
