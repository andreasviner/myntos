---
title: Approve or reject a supplier invoice or travel claim (attestering)
description: How a person sends a supplier invoice or travel claim for approval, filters the Attesteringskø, approves (Godkjenn) or rejects (Avvis) with comments, and handles two-step approval on /attestering/. Use when someone asks how to approve or reject a purchase in Attestering in Myntos.
pages: /attestering/ /leverandorfaktura/ /reise/
skill: myntos-attestering
---

# Approve or reject a supplier invoice or travel claim (attestering)

«Attestering for selskapet» (`/attestering/`) gives your team a single queue
(«Attesteringskø») to review, approve, or reject supplier invoices and employee
travel/expense claims before payment, including optional two-step approval
(«To-trinns») and payment blocking («Blokkerer betaling»).

## They might ask

- «Hvordan godkjenner eller avviser jeg en leverandørfaktura til attestering?»
- «Hvordan sender jeg en faktura eller reiseregning til attestering?»
- «Hva betyr Delvis godkjent og To-trinns på /attestering/?»
- «Hvorfor får jeg ikke betalt en leverandørfaktura før den er godkjent?»
- "How do I approve or reject an item in the approval queue in Myntos?"

## Before they start

- Anyone with access to the company can view «Attesteringskø» and approval
  history; «Leser» and «Revisor» cannot send, approve, or reject.
- Who can press «Godkjenn» or «Avvis» depends on the matching rule's «Påkrevd
  rolle» or «Bestemt godkjenner (valgfritt)» under «Attesteringsregler».

## Steps

### Send a document for approval

1. Open `https://myntos.no/attestering/` and click «Send til attestering».
2. Choose «Dokumenttype» («Leverandørfaktura» or «Reiseregning / utlegg»),
   select «Dokument», add an optional «Merknad til godkjenner (valgfritt)», and
   press «Send til attestering».

### Approve or reject in the queue

1. Stay on the «Attesteringskø» tab on `https://myntos.no/attestering/`.
2. Filter the queue using «Venter», «Delvis godkjent», «Godkjent», «Avvist», or
   «Alle», and optionally tick «Kun mine» to show only items assigned to you.
3. Open the item and review the supplier/employee, amount, note, and whether
   «Blokkerer betaling» or «To-trinns» applies:
   - **To approve:** Press «Godkjenn», optionally enter «Kommentar (valgfritt)»,
     and press «Bekreft godkjenning».
   - **To reject:** Press «Avvis», write a mandatory reason explaining why it is
     rejected, and press «Bekreft avvisning».
4. If the rule requires «To-trinns» approval, the first approval moves the item
   to «Delvis godkjent». A **second distinct person** with the required role
   must then press «Godkjenn» before status becomes «Godkjent» and payment is
   unblocked.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du må skrive en begrunnelse når du avviser en attestering.» | Rejection always requires a written reason for the audit trail | Type a brief explanation of what needs to be fixed, then press «Bekreft avvisning» |
| Cannot approve step 2 of a «To-trinns» item | The same person cannot perform both steps of a two-step approval | Ask another eligible colleague (with the required role) to perform the second approval |
| «Blokkerer betaling» prevents paying a supplier invoice on `/leverandorfaktura/` | An active rule requires approval before payment | Complete approval in «Attesteringskø» first; once «Godkjent», payment unlocks immediately |

## Good to know

- «Attestering» (`/attestering/`) is for internal purchase approvals (supplier
  invoices and travel claims). Do not confuse it with «Godkjenning»
  (`/godkjenning/`), which is where you approve actions proposed by an AI agent
  or API key.
- Every approval step and rejection reason is permanently logged for internal
  control and audit documentation.

## Related

- [Set up approval flow](https://myntos.no/llms/help/invoices/set-up-approval-flow.md)
- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Approve and pay a travel claim](https://myntos.no/llms/help/travel/approve-and-pay-a-travel-claim.md)
- An agent with a key can inspect or create approval requests through the API:
  [myntos-attestering](https://myntos.no/llms/skills/myntos-attestering.md)
