---
title: How invoice numbers work
description: How Myntos numbers invoices and credit notes (yearly reset with leading year and configurable digit count/separator by default for new companies, or continuous sequential numbers with optional zero-padding, plus optional custom prefix like INV- or FAK- locked after the first issued invoice), when the number is given, why a draft has none, why the series cannot have gaps, and how to change format or continue an existing invoice number series from another program. Use when someone asks why their invoice has no number, how to add a prefix like INV- or FAK- to invoice numbers, how to choose how many digits an invoice number has, how to set up YYYY-XXXX or YYYYXXXX numbering that resets each year, or how to continue a series from another program.
pages: /faktura/ /organisasjon/ /avvikling/
skill: myntos-faktura
---

# How invoice numbers work

An invoice gets its number at the moment it is issued, not before. Invoices and
credit notes share one unbroken series per company under bokføringsforskriften
§ 5-1-3. New companies default to yearly numbering (`YYYY-XXXX`, for example
`2026-0001`, `2026-0002`, resetting to `2027-0001` at the start of the next
calendar year). Companies can also choose continuous numbering (`1, 2, 3 …` or
a higher starting number continued from a previous accounting program). The
series must have no gaps, because a missing number is what an auditor reads as
a deleted invoice. That is why a draft has no number, and why deleting a draft
leaves no gap.

## They might ask

- «Hvorfor har ikke fakturaen noe nummer?»
- «Hvordan velger jeg fakturanummer?»
- «Kan jeg bruke ÅÅÅÅ-XXXX (for eksempel 2026-0001) som nullstilles hvert år?»
- «Kan jeg velge antall sifre i fakturanummeret?»
- «Kan jeg fortsette nummerserien fra det gamle programmet?»
- «Kan jeg legge til prefiks som INV- eller FAK- foran fakturanummeret?»
- «Hvorfor fikk kreditnotaen et fakturanummer?»
- "How are invoice numbers and custom prefixes configured in Myntos?"
- "Can I set up YYYY-XXXX invoice numbers that reset each year?"

## Before they start

- Anyone with access to «Faktura» can view the current invoice numbering
  settings.
- Changing the numbering format or advancing the starting number requires the
  role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» or «Revisor» can preview
  the settings but cannot change them.

## Steps: see what the next number will be

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`). On the
   «Fakturaer» tab, drafts show «utkast» under «Nr.»; issued invoices and
   credit notes show their number.
2. In the invoice form, the grey «KID» field previews the payment reference for
   the coming number (and the review shows «settes ved utstedelse, trolig …»).
3. The number is fixed when «Utsted fakturaen» (or «Utsted og send som EHF») is
   pressed, and shown on the card «Faktura … er utstedt».

## Steps: change invoice number format or starting number

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. Click the tab «Innstillinger» at the top of the page.
3. Under «Vanlige fakturaer», expand «Fakturanummerering» (`/faktura/#nummerserie`) and choose «Nummerformat»:
   - **«Årstall og løpenummer»** (default `2026-0001`): resets each calendar
     year with the four-digit year first while keeping every number globally
     unique across years.
   - **«Fortløpende nummer»** (`1, 2, 3 …`): continues sequentially without
     resetting at year end.
4. Optionally set **«Prefiks (valgfritt)»** (for example `INV-` for
   `INV-2026-0001` or `FAK-` for `FAK-1001`; 1–8 uppercase letters/digits
   starting with a letter and optional trailing `-`; `TEST-` is reserved for
   test companies). Under bokføringsforskriften § 5-1-3, «Prefiks (valgfritt)»
   can only be set or changed **before the company has issued its first invoice
   or credit note**; once any document is issued, the prefix locks permanently
   so the series stays unbroken. Even with an alphabetic prefix, the Norwegian
   KID on the invoice stays strictly numeric.
5. Choose **«Antall sifre»**:
   - In «Årstall og løpenummer» mode, pick 2 to 6 digits (for example
     `2026-01`, `2026-001`, `2026-0001`, `2026-00001`, or `2026-000001`), and
     choose **«Skilletegn»**: **«Bindestrek»** (`2026-0001`) or
     **«Ingen skilletegn»** (`20260001`).
   - In «Fortløpende nummer» mode, choose **«Ingen nullutfylling (1, 2, 3 …)»**
     or zero-pad to 2–6 digits (`0001`, `00001`, etc.).
6. Optionally raise «Neste løpenummer i …» (or «Neste fakturanummer») to a
   higher integer (for example to continue a series from a previous program or
   to start at `2026-0029` after 28 earlier invoices). The preview box above the
   form updates immediately to show «Neste fakturanummer».
7. Press «Lagre fakturanummerering».

The same format and starting number controls are also available under
«Innstillinger for selskapet» → «Tilpasning» → «Fakturanummerering»
(`/organisasjon/#nummerserie`) and on `/avvikling/` (under «Mer» → «Avvikling
og migrering» → «Migrering og bytte» → «Startnummer for fakturaserien»).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The number is one higher than expected | Someone else issued an invoice or credit note first | Nothing; the preview is not a reservation |
| «Prefiks (valgfritt)» is locked | The company has already issued at least one invoice or credit note | Under bokføringsforskriften § 5-1-3 the prefix cannot be changed after the first issued document |
| «Fakturaserien kan ikke gå bakover …» | Requested next number is lower than the current counter or an already-issued document in that format and year | Enter an integer at or above the minimum shown below the input field |
| No «Lagre fakturanummerering» button under «Innstillinger» | Their role is «Leser» or «Revisor» | Ask an «Administrator» or «Eier» for «Medlem» or higher |

## Good to know

- Switching format never changes already-issued invoices or credit notes.
- A credit note takes the next number in the same series as the invoices.
- Numbers are never reused and never skipped. In «Årstall og løpenummer» mode,
  each year has its own counter, so issuing a late December invoice after the
  first January invoice still continues the prior year's unbroken sequence.

## Related

- [Use a KID on an invoice](https://myntos.no/llms/help/invoices/use-a-kid-on-an-invoice.md)
- [Delete a draft invoice](https://myntos.no/llms/help/invoices/delete-a-draft-invoice.md)
- An agent with a key can preview or update the series through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
