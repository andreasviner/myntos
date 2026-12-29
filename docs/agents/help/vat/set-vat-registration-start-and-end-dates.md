---
title: Set VAT registration start and end dates (mva-registrert fra / til og med)
description: How a person sets Mva-registrert fra and Mva-registrert til og med dates on /mva/ (or checks live status via Sjekk MVA-registerstatus) when registering for VAT mid-year or deregistering from Merverdiavgiftsregisteret. Use when someone asks how to handle mid-year VAT registration or deregistration in Myntos.
pages: /mva/ /organisasjon/
skill: myntos-mva
---

# Set VAT registration start and end dates (mva-registrert fra / til og med)

When a company crosses the 50 000 kr turnover threshold and registers in
Merverdiavgiftsregisteret mid-year, or deregisters (`utmelding`) later,
setting «Mva-registrert fra» and «Mva-registrert til og med» on `/mva/` ensures
Myntos skips termins before registration and preserves historical VAT codes on
corrections made for dates while the company was registered.

## They might ask

- «Hvordan setter jeg startdato eller utmeldingsdato for mva-registrering?»
- «Hvorfor viser mva-siden terminer fra før selskapet ble mva-registrert?»
- «Hvordan sjekker jeg om selskapet er registrert i mva-registeret hos Skatteetaten?»
- «Hva skjer med mva-koder på gamle bilag hvis vi melder oss ut av mva-registeret?»
- "How do I set VAT registration start and end dates in Myntos?"

## Before they start

- Updating VAT settings requires «Administrator» or «Eier» (`organization:manage`).
- Make sure the company's overall VAT registration toggle is accurate under
  «Innstillinger for selskapet» (`/organisasjon/#selskap`). If it is turned
  off, `/mva/` shows a red notice at the top.

## Steps

1. Open `https://myntos.no/mva/` from the «Mer» menu.
2. In the settings card at the top, check «Terminlengde» and «Meldingstype».
3. **To exclude termins before you became VAT-registered:** Set
   «Mva-registrert fra» to the effective registration date from Skatteetaten /
   Enhetsregisteret (Myntos fetches this automatically from Enhetsregisteret
   when available). Press «Fjern dato» if you need to clear it.
4. **If the company has deregistered from VAT (`utmelding`):** Set
   «Mva-registrert til og med» to the final date the company was registered.
   Termins after that date will not expect VAT returns, while corrections dated
   on or before that date keep their VAT codes intact.
5. **To verify live status with Skatteetaten:** Under «Oppslag mot
   Skatteetaten», press «Sjekk MVA-registerstatus» to look up your company's
   official registration status via Maskinporten, or «Hent innsendingsstatus» to
   see which termins Skatteetaten has already received for the year.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Red notice «Selskapet er ikke registrert i Merverdiavgiftsregisteret. …» | VAT registration is currently off on company settings | Follow «Mva-registrering» (`/mva-registrering/`) or open «Selskapet» (`/organisasjon/#selskap`) to turn on VAT registration, or choose «Omvendt avgiftsplikt» on `/mva/` if you only file quarterly reverse-charge VAT |
| First VAT termin starts in the middle of the year, but earlier months still appear | «Mva-registrert fra» is empty | Set «Mva-registrert fra» to the official registration date; earlier termins disappear automatically |
| Need to book a credit note or correction for a date before deregistration | Without «Mva-registrert til og med», turning off VAT globally would hide VAT codes on historical dates | Keep «Mva-registrert til og med» set to the final registered date instead of wiping VAT history |

## Good to know

- When a company registers for VAT after passing 50 000 kr, remember that the
  invoice which crosses the threshold must be corrected/reissued with VAT once
  registration is approved (retroactive VAT invoicing / `etterfakturering av
  mva`), and you may be eligible for retroactive input VAT deduction
  (`tilbakegående avgiftsoppgjør`) on qualifying pre-registration purchases.
- For sales dated before «Mva-registrert fra» inside the **first registered
  termin**, Myntos allows **MVA-kode 6** directly on new entries. If those
  invoices were already booked on `3100` without a VAT code, or if you need to
  move retroactively invoiced VAT between termins, use `/mva-justeringer/`
  (see [Move VAT between termins and report pre-registration turnover on code 6](https://myntos.no/llms/help/vat/move-vat-between-termins-and-report-code-6.md)).

## Related

- [Change the VAT period or category](https://myntos.no/llms/help/vat/change-the-vat-period-or-category.md)
- [Move VAT between termins and report pre-registration turnover on code 6](https://myntos.no/llms/help/vat/move-vat-between-termins-and-report-code-6.md)
- [Find the VAT deadline](https://myntos.no/llms/help/vat/find-the-vat-deadline.md)
- [Send the VAT return](https://myntos.no/llms/help/vat/send-the-vat-return.md)
- An agent with a key can inspect VAT settings and returns through the API:
  [myntos-mva](https://myntos.no/llms/skills/myntos-mva.md)
