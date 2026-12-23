---
title: Keep a kjørebok for an ENK
description: How a sole proprietor (ENK) logs private car business trips in the Kjørebok (ENK) tab on the Reise og kjørebok page in Myntos, tracks the statutory 6 000 km annual limit per vehicle, books 3,50 kr/km onto account 7080 against 2060 Privatkonto, and downloads a printable kjørebok PDF. Use when an ENK asks how to claim private car mileage or kjørebok in Myntos.
pages: /reise/
skill: myntos-reise
---

# Keep a kjørebok for an ENK

In an enkeltpersonforetak (ENK), you can deduct business driving with a private car at **3,50 kr/km** (2026–2027 Skatteetaten rate, plus `+1,00 kr/km` each for passenger, trailer/equipment, or forest/construction road) as long as total business driving for that car stays **strictly below 6 000 km per calendar year**. If business driving reaches 6 000 km or more, the car becomes a *yrkesbil* and must be deducted using actual operating costs instead. Myntos tracks year-to-date mileage per registration number and books VAT-free Debit `7080 Bruk av privat bil i næring (ENK)` / Credit `2060 Privatkonto` in the `REISE` journal.

## They might ask

- «Hvordan fører jeg kjørebok i ENK i Myntos?»
- «Hvordan får jeg fradrag på 3,50 kr/km for privat bil i enkeltpersonforetak?»
- «Hvor mange kilometer har jeg kjørt opp mot 6 000 km-grensen?»
- "How do I log private car mileage for my ENK in Myntos?"

## Before they start

- The active company must be registered as an **ENK** (for an AS, log mileage as a `Kjøring` line on a «Reiseregning» instead).
- They need the role «Medlem», «Administrator», or «Eier» to create or book entries.
- Each trip requires date, business purpose («Formål»), start address («Fra-adresse»), destination address («Til-adresse»), and kilometres («Kilometer»).

## Steps

1. Click the company's name at the top right and open «Reise og kjørebok» (`https://myntos.no/reise/`).
2. Click the tab «Kjørebok (ENK)» (it opens automatically for ENK companies).
3. Review the «Kjørebokstatus» card at the top, which shows year-to-date «Bokført i år», «I utkast / godkjent», «Bokført fradrag (7080)», and a progress bar up to `6 000 km` for each vehicle.
4. In «Ny kjørebokføring (ENK)», fill in «Sjåfør / innehaver», «Tittel», «Registreringsnummer (valgfritt)» (use the same registration number consistently for each car), and optionally «Overordnet formål (valgfri standardtekst for turene)».
5. Under «Kjøreturer», enter «Dato», «Fra-adresse», «Til-adresse», «Formål», «Kilometer», «Passasjerer», and tick «Tilhenger / utstyr (+1,00 kr/km)» or «Skogs- / anleggsvei (+1,00 kr/km)» if applicable. Click «+ Legg til tur» to log multiple trips in one entry.
6. Check «Sum kilometer» and «Beregnet fradrag (7080 / 2060)», then click «Lagre kjørebok som utkast».
7. In «Kjørebokføringer (ENK)» below, click «Bokfør», pick «Bokføringsdato», and click «Bekreft bokføring». **This posts an irreversible voucher (Debit `7080` / Credit `2060`).** There is no separate payout step because ENK mileage settles against `2060 Privatkonto`.
8. Click «Last ned PDF» to save a printable kjørebok report for your records.
9. If a booked kjørebok entry was wrong, click «Reverser», enter a written reason (at least 10 characters), and click «Bekreft reversering». Reversing restores the kilometres to your remaining 6 000 km allowance.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Kjørebok for privat bil i næring (kun ENK)» info card without the form | The active company is an AS or other non-ENK form | Switch to «Reiseregning og utlegg» and add a `Kjøring` line there |
| Red warning banner or error about 6 000 km / yrkesbil | Adding these trips would bring the car to `6 000 km` or more in the calendar year | Do not book flat-rate mileage for a yrkesbil; book actual car costs or verify whether an earlier entry needs reversal |
| «fra-adresse må fylles ut» or «formål for kjøreturen må fylles ut» | Required kjørebok documentation fields are blank | Fill in «Fra-adresse», «Til-adresse», and «Formål» on every trip |

## Good to know

- ENK kjørebok always uses Skatteetaten's `3,50 kr/km` rate (never Statens reiseregulativ `5,30 kr/km` in 2026 or `5,71 kr/km` from 1 January 2027) and is always VAT-free.
- Account `7080` is mapped to Skatteetaten næringsspesifikasjon post `7080` (and created automatically in the chart of accounts if missing).
- Sole proprietors cannot claim flat-rate diett; book actual hotel and meal receipts on business trips as «Utlegg» on account `7140` or `7160` in the «Reiseregning og utlegg» tab.

## Related

- [Record travel claims and expenses](https://myntos.no/llms/help/travel/record-travel-and-expenses.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can do this through the API: [myntos-reise](https://myntos.no/llms/skills/myntos-reise.md)
