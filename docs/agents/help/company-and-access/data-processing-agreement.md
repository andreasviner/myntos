---
title: Read or archive the data processing agreement (GDPR Art. 28)
description: Where to find, read, and print or save as PDF Myntos's Norwegian GDPR Article 28 data processing agreement (Databehandleravtale) with Lindeman Technologies AS, including the EEA sub-processor list, AI guarantees, and deletion rules. Use when someone asks for a DPA, databehandleravtale, GDPR Art. 28 contract, or sub-processor list.
pages: /databehandleravtale/
---

# Read or archive the data processing agreement (GDPR Art. 28)

When a Norwegian company keeps its books in hosted Myntos (`myntos.no`), the
company is the data controller («Behandlingsansvarlig») and Lindeman
Technologies AS (org. no. 938 193 045) is the data processor
(«Databehandler»). The standard GDPR Article 28 data processing agreement
takes effect automatically when the company starts using Myntos, and can be
read, printed, or saved as a PDF without signing in.

## They might ask

- «Har Myntos en databehandleravtale?»
- «Hvor finner jeg databehandleravtalen til Myntos?»
- «Kan jeg laste ned eller signere databehandleravtalen som PDF til revisor?»
- «Hvilke underdatabehandlere bruker Myntos?»
- "Where is Myntos's GDPR Art. 28 data processing agreement (DPA)?"

## Before they start

No login or special role is required. Anyone (owner, accountant, auditor, or
prospective customer) can open the page directly.

## Steps

1. Open «Databehandleravtale» under «Juridisk» in the footer on any page, or
   go directly to `https://myntos.no/databehandleravtale/`.
2. Check «Avtalefakta» at the top right for the legal parties, org. no.
   (`938 193 045`), version date (`2026-12-10`), and contact address
   (`kontakt@myntos.no`).
3. Use «Innholdsfortegnelse» on the left to jump to any of the ten GDPR
   Article 28 clauses, including «5. Underdatabehandlere og EØS» for the
   complete sub-processor list and «9. Opphør, utlevering og sletting» for
   export and retention rules.
4. To keep a copy for internal compliance or an auditor, press
   «Skriv ut / lagre som PDF». The print layout hides menus and navigation and
   formats the contract cleanly for A4 PDF export.
5. If the company wants a physically or PDF-signed copy in its own archive,
   fill in «Arkiv- og signaturfelt (valgfritt)» at the bottom of the printout
   or saved PDF. Manual signing is optional; the agreement is already binding
   electronically.

## Good to know

- The agreement covers hosted Myntos on `myntos.no` only. If a company
  self-hosts Myntos on its own infrastructure under the Elastic License 2.0
  (public source code), Lindeman Technologies AS has no access to its data and
  no DPA applies.
- All accounting data, the PostgreSQL database (Neon in Frankfurt), and the
  document archive (Cloudflare R2 with jurisdiction `eu`) stay in Norway and
  the EEA; the application server runs in Sandefjord, Norway (Gigahost AS).
- For Norwegian bookkeeping compliance when storing records in the EEA, each
  company must send a written notification to Skatteetaten under
  bokføringsforskriften § 7-5; Myntos generates a ready-to-send letter on
  `/saft/`.
- Built-in AI runs strictly in Norway and the EU (Løynd / OVHcloud, plus
  Google Cloud Vertex AI in the EU only when an eligible plan actively chooses
  «Ultra»), with zero model training, and can be switched completely off per
  company.
- Questions about the data processing agreement, objections to sub-processor
  changes, audit requests, or early deletion instructions go to
  `kontakt@myntos.no`.

## Related

- [Notify Skatteetaten about EEA storage (§ 7-5)](https://myntos.no/llms/help/saf-t/notify-skatteetaten-eea-storage.md)
- [Download a complete export (ZIP)](https://myntos.no/llms/help/saf-t/download-complete-export.md)
- [Delete a company](https://myntos.no/llms/help/company-and-access/delete-a-company.md)
- [Share data to improve Myntos](https://myntos.no/llms/help/company-and-access/share-data-to-improve-myntos.md)
- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
