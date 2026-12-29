---
title: Set AGA zone and employer contributions (arbeidsgiveravgift)
description: How to configure the company's arbeidsgiveravgift (AGA) zone (sone 1 to 5), calculation rule, and OTP rate under Lønnsinnstillinger on the Lønn page in Myntos. Use when someone asks where to set AGA zone, employer social security rates, or OTP percentage.
pages: /lonn/
skill: myntos-lonn
---

# Set AGA zone and employer contributions (arbeidsgiveravgift)

Norwegian employers pay **arbeidsgiveravgift (AGA)** based on the municipality zone (**sone 1, 1a, 2, 3, 4, 4a, or 5**) where the business is registered, ranging from **14,1 %** in zone 1 down to **0 %** in zone 5 (Finnmark and Nord-Troms). Setting the right zone under «Lønnsinnstillinger» ensures every payroll run and A-melding calculates AGA accurately.

## They might ask

- «Hvor velger jeg AGA-sone for selskapet?»
- «Hvilken sats for arbeidsgiveravgift gjelder for kommunen min?»
- «Hvor legger jeg inn OTP-satsen (pensjon) i lønn?»
- "Where do I configure arbeidsgiveravgift (AGA) zone and OTP in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» (`ledger:write`) to save «Lønnsinnstillinger».
- Check the company's registered municipality in Enhetsregisteret; zone rules follow the municipality where the enterprise (virksomhet) operates.

## Steps

1. Open «Mer» → «Lønn» (`https://myntos.no/lonn/`).
2. Open the «Lønnsinnstillinger» tab and choose the company's «AGA-sone» (for example `1 – 14,1 %`, `2 – 10,6 %`, `3 – 6,4 %`, `4 – 5,1 %`, `4a – 7,9 %`, or `5 – 0 %`).
3. Tick or untick «Selskapet er omfattet av OTP (obligatorisk tjenestepensjon)». One-person AS companies (owner as sole employee) are normally exempt and can untick it; otherwise enter «OTP-sats (%, f.eks. 2,0 for 2 %)» (minimum **2 %** when OTP applies).
4. Click «Lagre lønnsinnstillinger».
5. Preview your next payroll run with «Forhåndsvis lønnskjøring» to verify the AGA amount on account `5400` / `2770`.

## Good to know

- AGA is reported monthly in «A-melding» and paid every two months (termin 1–6) on the **15th of the month after the termin** (15 March, 15 May, 15 July, 15 September, 15 November, and 15 January).
- Companies in zone `1a` have a reduced rate up to the annual fribeløp threshold, after which zone 1 (`14,1 %`) applies.

## Related

- [Set up payroll, employees, tax cards and employments](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
- [Pay tax withholding and AGA from A03](https://myntos.no/llms/help/payroll/pay-tax-withholding-and-aga-from-a03.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
