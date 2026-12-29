---
title: Set up and use approval flows (attestering)
description: How a person configures purchase and expense approval rules (attesteringsregler), sends supplier invoices and travel claims for approval, performs single or two-person (double) approval, rejects with a comment, and handles payment-blocking rules on the Attestering and Leverandørfakturaer pages in Myntos. Use when someone asks how to set up attestering, require double approval (to-trinns godkjenning), approve or reject an invoice or travel claim, or unblock a supplier payment waiting for approval.
pages: /attestering/ /leverandorfaktura/
skill: myntos-attestering
---

# Set up and use approval flows (attestering)

Attestering lets a company require human approval before paying supplier
invoices («Leverandørfaktura») or booking travel and expense claims
(«Reiseregning / utlegg»). Administrators and owners can define rules by
document kind, amount, supplier, and department/project, including two-person
double approval («Krev to-trinns godkjenning (to ulike personer)») and payment
blocking («Blokker betaling før godkjenning»). By default a company has no
rules, so supplier invoices remain unblocked until a rule is created.

## They might ask

- «Hvordan setter jeg opp attestering i Myntos?»
- «Hvordan krever jeg to-trinns godkjenning på store leverandørfakturaer?»
- «Hvordan sender jeg en leverandørfaktura eller reiseregning til attestering?»
- «Hvordan godkjenner eller avviser jeg en faktura i attesteringskøen?»
- «Hvorfor får jeg beskjed om at leverandørfakturaen krever godkjent attestering før betaling?»
- "How do I set up purchase approval rules or double approval in Myntos?"

## Before they start

- **Viewing the queue:** any role («Leser», «Revisor», «Medlem», «Regnskapsfører»,
  «Administrator», or «Eier») can open «Attestering» and view the queue and
  step history.
- **Sending a document for approval:** «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- **Approving or rejecting:** a signed-in human user meeting the rule's
  «Påkrevd rolle» or «Bestemt godkjenner» (never «Leser», «Revisor», or an API
  key). For two-person approval, step 1 and step 2 must be completed by two
  different people.
- **Setting up rules:** «Administrator» or «Eier» (`organization:manage`).
- Supplier invoices are registered under «Leverandørfakturaer»
  (`https://myntos.no/leverandorfaktura/`): see
  [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md).
  Travel claims are registered under «Reise og kjørebok»
  (`https://myntos.no/reise/`): see
  [Record travel claims and expenses](https://myntos.no/llms/help/travel/record-travel-and-expenses.md).

## Steps

### Configure approval rules (Administrator or Eier)

1. Open the company menu in the top right and select «Attestering»
   (`https://myntos.no/attestering/`).
2. Select the «Attesteringsregler» tab.
3. Fill in «Regelnavn» and «Prioritet (lavest først)» (lower numbers are checked
   first; the first active matching rule wins).
4. Choose «Dokumenttype» («Alle dokumenter», «Leverandørfaktura», or
   «Reiseregning / utlegg»), and optionally narrow by «Minstebeløp i NOK
   (valgfritt)», «Maksbeløp i NOK (valgfritt)», «Leverandør (valgfritt)», or
   «Avdeling / prosjekt (valgfritt)».
5. Choose «Påkrevd rolle» («Administrator eller eier», «Eier»,
   «Regnskapsfører / medlem», or «Medlem eller høyere») and optionally pick a
   «Bestemt godkjenner (valgfritt)».
6. Tick «Krev to-trinns godkjenning (to ulike personer)» to require two distinct
   approvers, and tick «Blokker betaling før godkjenning» to prevent supplier
   invoice payments from being booked until the approval request is «Godkjent».
7. Make sure «Regelen er aktiv» is ticked and press «Lagre regel». Existing
   rules below can be changed with «Rediger», paused with «Deaktiver» /
   «Aktiver», or removed with «Slett».

### Send a document for approval

From «Attestering» (`https://myntos.no/attestering/`):

1. Press «Send til attestering» at the top right.
2. Pick «Dokumenttype» («Leverandørfaktura» or «Reiseregning / utlegg») and
   choose the item in «Dokument».
3. Optionally add a «Merknad til godkjenner (valgfritt)» and press «Send til
   attestering».

Or directly from «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`):

1. Find the unpaid invoice in the list and press «Send til attestering» on the
   invoice card. Its approval badge updates immediately.

### Approve, reject, or withdraw a request

1. On «Attestering» (`https://myntos.no/attestering/`), stay on the
   «Attesteringskø» tab.
2. Filter by «Venter», «Delvis godkjent», «Godkjent», «Avvist», or «Alle», and
   optionally tick «Kun mine».
3. To approve: press «Godkjenn», optionally enter a «Kommentar (valgfritt)»,
   and press «Bekreft godkjenning».
   - For a 1-step rule, the status becomes «Godkjent».
   - For a 2-step rule, the first person moves the status to «Delvis godkjent»
     («1 av 2 godkjenninger»), and a second distinct approver completes step 2 to
     «Godkjent».
   - When a travel claim reaches final approval while still a draft («utkast»),
     Myntos automatically marks the travel claim as approved too.
4. To reject: press «Avvis», write a mandatory reason in «Begrunnelse
   (påkrevd)», and press «Bekreft avvisning».
5. To withdraw an open request: the requester or an administrator/owner can
   press «Trekk tilbake» and confirm.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «leverandørfaktura … krever godkjent attestering før betaling (regel …)» | An active rule with «Blokker betaling før godkjenning» matches the bill and it is not «Godkjent» yet | Send the invoice via «Send til attestering» and wait until all required approval steps are «Godkjent», then register payment |
| «du har allerede godkjent trinn 1. Ved to-trinns attestering må en annen godkjenner utføre trinn 2» | Segregation of duties: the same person cannot approve both steps of a two-person rule | Ask another eligible colleague in the company to approve step 2 on «Attestering» |
| «du må skrive en begrunnelse når du avviser en attestering» | «Begrunnelse (påkrevd)» was left empty | Enter a short explanation before pressing «Bekreft avvisning» |
| No «Attesteringsregler» tab | Their role is «Medlem», «Leser», or «Revisor» | Ask an «Administrator» or «Eier» to configure approval rules |
| «valgt godkjenner har ikke lenger tilgang til selskapet» | The designated approver left the company | An «Administrator» or «Eier» can approve as fallback and update the rule under «Attesteringsregler» |

## Good to know

- Approval history (who requested, approved, or rejected each step, with
  timestamps and comments) is kept as part of the company's internal control
  audit trail, even if a rule is later edited or deleted.
- AI agents with an API key can submit bills for approval and read the queue,
  but can never approve or reject requests or edit approval rules.

## Related

- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Record travel claims and expenses](https://myntos.no/llms/help/travel/record-travel-and-expenses.md)
- An agent with a key can submit documents and read the approval queue via the
  API: [myntos-attestering](https://myntos.no/llms/skills/myntos-attestering.md)
