---
title: Set up linear accounting depreciation vs. tax saldo depreciation
description: How a person chooses between Skattemessig saldo and Lineær månedlig avskrivning on /anlegg/, posts monthly linear depreciation, books permanent write-downs (nedskrivning), and reviews Regnskapsmessige og skattemessige forskjeller. Use when someone asks about linear depreciation vs. saldogruppe or midlertidige forskjeller in Myntos.
pages: /anlegg/
skill: myntos-anlegg
---

# Set up linear accounting depreciation vs. tax saldo depreciation

Norwegian tax rules require fixed assets to be depreciated by declining-balance
tax groups (`saldogruppe` a–j), whereas regnskapsloven § 5-3 requires systematic
accounting depreciation over useful economic life (typically straight-line /
linear). On «Anlegg og avskrivning» (`/anlegg/`), you can use either tax saldo
as your accounting method or choose «Lineær månedlig avskrivning» per asset and
let Myntos track the temporary difference automatically.

## They might ask

- «Hvordan setter jeg opp lineær månedlig avskrivning på et driftsmiddel?»
- «Hva er forskjellen på regnskapsmessig og skattemessig avskrivning i Myntos?»
- «Hvordan bokfører jeg nedskrivning ved varig verdifall på et anleggsmiddel?»
- «Hvor ser jeg midlertidige forskjeller mellom bokført og skattemessig verdi?»
- "How do I use linear accounting depreciation vs. tax saldo in Myntos?"

## Before they start

- Creating assets and posting monthly depreciation or write-downs requires
  «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- Remember the Norwegian capitalization threshold: durable business assets
  costing **30 000 kr or more ex. VAT** with a useful life of at least 3 years
  belong under «Anlegg og avskrivning» (`/anlegg/`); assets below 30 000 kr can
  normally be expensed directly.

## Steps

### Choose linear accounting depreciation when registering an asset

1. Open `https://myntos.no/anlegg/` and press «Registrer driftsmiddel».
2. Fill in «Beskrivelse», «Saldogruppe» (still needed for the tax return /
   skattemelding), «Konto» (`1000`–`1299`), «Levert», «Kostpris», and any
   «Offentlig tilskudd».
3. Under «Regnskapsmessig avskrivningsmetode», choose:
   - «Skattemessig saldo (standard)»: accounting depreciation matches the
     annual tax saldo rate (common in ENK and small companies when appropriate).
   - «Lineær månedlig avskrivning»: evenly spreads (`Kostpris −
     Utrangeringsverdi`) across the asset's useful life in months.
4. When «Lineær månedlig avskrivning» is selected, fill in «Levetid i måneder»
   (for example `36` for 3 years or `60` for 5 years), «Utrangeringsverdi
   (restverdi)» (default `0,00`), and optional «Startdato for regnskapsmessig
   avskrivning (valgfritt)» (leave blank to start from «Levert»).
5. Press «Lagre».

### Post monthly linear depreciation

1. Scroll to «Månedlig regnskapsmessig avskrivning» on `/anlegg/`.
2. Select «Måned» and press «Før månedlig avskrivning». Myntos posts the
   monthly depreciation voucher for all linear assets active in that month.

### Book a permanent write-down («Nedskrivning»)

1. If an asset suffers a permanent drop in value (regnskapsloven § 5-3), press
   «Nedskriv» on the asset row to open the «Nedskrivning» form.
2. Enter «Dato for nedskrivning», «Nedskrivningsbeløp», and «Årsak til
   verdifallet (påkrevd)», then press «Før nedskrivning». Myntos books Debit
   `6050` / Credit the asset account while leaving the tax saldo unchanged.

### Review temporary differences

- Scroll to «Regnskapsmessige og skattemessige forskjeller» to inspect book value
  vs. tax value per asset and the resulting temporary difference (`midlertidig
  forskjell`) that feeds into your annual tax calculation (`skattemelding` /
  `utsatt skatt`).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Nedskrivningsbeløp» rejected | Amount must be greater than 0 and cannot exceed current book value | Check the asset's remaining book value in «Driftsmidler» and enter an amount up to that balance |
| Annual year-end depreciation still shows saldo lines at 31.12 | Assets set to «Skattemessig saldo (standard)» are posted at 31.12 under «Dette blir ført per 31. desember», while linear assets are posted via «Månedlig regnskapsmessig avskrivning» | Post all 12 months of linear depreciation before running year-end closing on `/arsavslutning/` |

## Good to know

- Every linear asset still carries a tax «Saldogruppe» so Skatteetaten's
  skattemelding («Skjema for avskrivninger») gets the exact tax saldo deduction
  automatically.
- Write-downs booked under «Førte nedskrivninger i året» affect the accounting
  result (`6050`) immediately without reducing tax saldo.

## Related

- [Register a fixed asset](https://myntos.no/llms/help/opening-balance-and-year-end/register-a-fixed-asset.md)
- [Post the year's depreciation](https://myntos.no/llms/help/opening-balance-and-year-end/post-the-years-depreciation.md)
- [Book equipment under and over 30 000 kr](https://myntos.no/llms/help/payments/book-equipment-under-and-over-30000-kr.md)
- An agent with a key can manage assets and monthly depreciation through the
  API: [myntos-anlegg](https://myntos.no/llms/skills/myntos-anlegg.md)
