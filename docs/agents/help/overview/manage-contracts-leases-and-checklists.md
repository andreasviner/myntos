---
title: Manage contracts, leases and HMS checklists
description: How to store company contracts with notice-period alerts, register property leases with KPI (CPI) rent indexation and 1-click monthly rent draft invoicing, and complete HMS/control checklists with sign-off on /avtaler/ in Myntos.
pages: /avtaler/
skill: myntos-avtaler
---

# Manage contracts, leases and HMS checklists

The «Avtaler, utleie og kontrollskjemaer» page (`https://myntos.no/avtaler/`)
gathers the company contract vault, landlord lease register, and HMS/quality
control checklists in three tabs.

## They might ask

- «Hvor lagrer jeg leverandøravtaler og oppsigelsesfrister?»
- «Hvordan KPI-justerer jeg husleie og fakturerer leietakere hver måned?»
- «Har Myntos en mal for HMS-vernerunde og kontrollskjemaer?»

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can read contracts, leases,
  alerts, and checklists.
- Creating or editing items, applying KPI indexation, generating rent draft
  invoices, and signing checklists require «Medlem» or higher (`ledger:write`).
- Tenants must first exist as customers under «Kunder og leverandører»
  (`/parter/`).

## Steps

1. Open «Avtaler, utleie og kontrollskjemaer» (`https://myntos.no/avtaler/`).
2. Under the «Avtalearkiv» tab:
   - Check any renewal alert banner at the top showing contracts approaching
     their notice deadline within 90 days.
   - Press «Ny avtale», enter «Avtaletittel», «Motpart», «Avtaletype»,
     «Startdato», optional «Sluttdato / fornyelsesdato (valgfritt)», and
     «Oppsigelsesfrist (dager)», then press «Lagre avtale».
   - Press «Dokumenter» (or «Dokumenter (n)») on a contract row to view or
     attach signed PDFs and other files filed under that contract via
     «Dokumentarkiv» (`/dokumentarkiv/`).
3. Under the «Utleieregister (husleie)» tab:
   - Press «Nytt leieforhold», pick «Leietaker (kunde)», fill in «Eiendom /
     adresse», «Lokale / enhet», «Månedlig husleie eks. mva. (NOK)»,
     «Felleskostnader per måned (NOK)», and «KPI-basisindeks (SSB)». Tick
     «Frivillig registrert utleie av næringseiendom (25 % mva., mval. § 2-3)»
     when charging VAT. Press «Lagre leieforhold».
   - Press «KPI-juster» on any lease, enter «Ny KPI-indeks (SSB)», preview with
     «Beregn ny leie», and save with «Bruk ny husleie».
   - Choose «Faktureringsår» and «Faktureringsmåned» and press «Opprett
     husleiefakturaer» to generate draft invoices ready under «Faktura»
     (`/faktura/`).
4. Under the «HMS og kontrollskjemaer» tab:
   - Press «Opprett HMS-vernerunde (mal)» for an 8-point Norwegian HMS starter
     checklist, or press «Nytt kontrollskjema» to build your own.
   - Evaluate every checkpoint (`OK`, `Avvik`, or `Ikke relevant`), type the
     signer's name, and press «Signer kontrollskjema».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Signer kontrollskjema» is disabled | One or more checkpoints are still set to `Venter` | Evaluate every item to `OK`, `Avvik`, or `Ikke relevant` first |
| Refusal when creating VAT rent invoices | Lease is marked 25 % VAT while the company is not VAT-registered | Confirm VAT registration under `/organisasjon/#selskap` or untick voluntary VAT on the lease |

## Related

- [Keep agreements and other documents in the document archive](https://myntos.no/llms/help/overview/keep-documents-in-the-archive.md)
- API skill: [myntos-avtaler](https://myntos.no/llms/skills/myntos-avtaler.md)
