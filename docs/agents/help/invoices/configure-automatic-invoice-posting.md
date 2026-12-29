---
title: Configure automatic invoice posting and EHF line coding
description: How an owner or administrator opts in to automatic posting of incoming EHF and email invoices on /autopost/, sets safety thresholds (confidence, max amount, supplier rule requirement, VAT register check), creates supplier and EHF line-keyword coding rules, previews coding and hold reasons, runs automatic posting, and reads the audit log.
pages: /autopost/
skill: myntos-autopost
---

# Configure automatic invoice posting and EHF line coding

Myntos can automatically code and book incoming supplier invoices from «Innboks»
(`/innkommende/`) onto account 2400 (Leverandørgjeld), including splitting
individual lines on the same EHF invoice across different NS 4102 accounts, VAT
codes, and dimensions. Automatic posting is **strictly opt-in** («Av
(standard)»): nothing is booked automatically until an «Administrator» or
«Eier» turns the switch on.

## They might ask

- «Kan Myntos bokføre mottatte EHF-fakturaer automatisk?»
- «Hvordan lager jeg leverandørregler for faste leverandører?»
- «Kan ulike varelinjer på samme EHF-faktura føres på forskjellige kontoer?»
- «Hvorfor ble en innkommende faktura holdt tilbake fra automatisk bokføring?»
- «Hvor ser jeg loggen over hva som er bokført automatisk?»
- "How do I enable opt-in automatic posting of incoming invoices in Myntos?"

## Before they start

- Signed in with the right company chosen at the top right.
- The role «Administrator» or «Eier» to turn automatic posting on/off or change
  safety limits.
- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to create/edit supplier coding
  rules or press **Kjør nå**. A «Leser» can inspect settings, rules, preview,
  and the audit log.

## Steps

1. Open **Automatisk bokføring** (`https://myntos.no/autopost/`).
2. **Create supplier and EHF line rules first** under **Leverandør- og
   EHF-linjeregler**:
   - Fill in at least one matcher: «Leverandør orgnr (valgfritt)»,
     «Leverandørnavn inneholder (valgfritt)», or «EHF-linje nøkkelord
     (valgfritt)» (for example `frakt` or `lisens`).
   - Pick «Kostnadskonto (NS 4102)», «Mva-kode», optional «Avdeling / prosjekt
     (valgfritt)», optional «Maksbeløp for regelen i NOK (valgfritt)», and
     «Prioritet» (lower number runs first; line-keyword rules always run before
     document-level fallback rules).
   - Press **Legg til regel**.
3. **Test in the live preview** under **Forhåndsvis mottatte fakturaer**:
   - Even while automatic posting is off, the table shows every unbooked EHF and
     email invoice from Innboks, its per-line coding, confidence score, and
     whether it is «Klar til bokføring» or «Holdes tilbake» (with every
     concrete Norwegian hold reason listed).
4. **Opt in when satisfied** under **Automatisk bokføring og
   sikkerhetsgrenser**:
   - Tick **Slå på automatisk bokføring av mottatte fakturaer**.
   - Review «Minste sikkerhetsgrad (%)» (default `92`), «Maksbeløp per faktura
     (NOK, inkl. mva)» (default `25000.00`), «Krev leverandørregel»,
     «Kontroller mva-registrering i Brønnøysundregistrene», and «Bokfør som
     ubetalt leverandørfaktura (konto 2400)».
   - Press **Lagre innstillinger**.
5. **Run automatic posting** by pressing **Kjør nå** under **Forhåndsvis
   mottatte fakturaer**, and review every decision under **Revisjonslogg**
   (filterable by «Beslutning», «Kilde», and search text, with direct links to
   «Åpne leverandørfaktura →» or «Åpne bilag →»).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Kjør nå» is disabled and «Av (standard)» shows | Automatic posting is opt-in and still switched off | Have an «Administrator» or «Eier» tick «Slå på automatisk bokføring av mottatte fakturaer» and press «Lagre innstillinger» |
| «Holdes tilbake» with «Perioden YYYY-MM er låst under Periodelås» | The invoice date falls inside a locked accounting month | Review or unlock the month under Periodelås (`/perioder/`) or book manually |
| «Holdes tilbake» with «Mulig duplikat» | An identical supplier + invoice number or amount + date is already booked | Check «Leverandørfakturaer» and dismiss the duplicate in «Innboks» (`/innkommende/`) if already entered |
| «Holdes tilbake» with «Leverandøren er ikke registrert i Merverdiavgiftsregisteret» | Rule claims input VAT deduction from a supplier not registered in MVA-registeret (merverdiavgiftsloven § 8-1) | Verify the invoice manually; do not deduct VAT charged by an unregistered supplier |
| «KI er slått av for dette selskapet» | Global KI is switched off under `/organisasjon/#ki` | Deterministic supplier and EHF line rules still work; enable KI if you want Løynd fallback for unmatched lines |

## Good to know

- Automatic posting never deletes or hides held invoices: every held document
  stays untouched in «Innboks» (`/innkommende/`) for manual review.
- Every posted voucher is immutable and files the EHF PDF (or email attachment)
  into the append-only bilag archive automatically.
- If KI fallback is enabled («Krev leverandørregel» unticked and company KI
  turned on), Løynd runs inside Norway/EEA and stores nothing.
- No API or agent key can switch automatic posting on or change safety
  thresholds; only a signed-in human Administrator or Owner can.

## Related

- [Receive and book an e-invoice (EHF)](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md)
- [Receive invoices by e-mail](https://myntos.no/llms/help/invoices/receive-invoices-by-email.md)
- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
- An agent with a key can manage rules, preview, run automatic posting (once
  enabled), and read the audit log:
  [myntos-autopost](https://myntos.no/llms/skills/myntos-autopost.md)
