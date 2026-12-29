---
title: Invite an auditor (revisor)
description: How an owner or administrator gives an external auditor read-only Revisor access to one company's books in Myntos, and what the Revisor role can and cannot do. Use when someone asks how to give their auditor access, whether a revisor can export SAF-T or view the event log, or how Revisor differs from Leser.
pages: /nytt-selskap/ /invitasjon/
skill: myntos-selskap
---

# Invite an auditor (revisor)

The «Revisor» role gives an external auditor dedicated read-only access to one
company's books: vouchers, bilag, statutory reports, SAF-T exports, complete
repatriation archives, period locks, filings, deadlines, member list and the
chronological event log («Hendelseslogg»). A «Revisor» cannot post, edit,
approve, change company settings, view pending invitations or create AI agent
keys.

## They might ask

- «Hvordan gir jeg revisor tilgang til regnskapet i Myntos?»
- «Hva er forskjellen på Revisor og Leser?»
- «Kan revisor eksportere SAF-T og lese hendelsesloggen?»
- "How do I invite an external auditor with read-only access?"

## Before they start

- Only an «Eier» or «Administrator» can invite a «Revisor» or change an
  existing member's role to «Revisor».
- Access is always per company: inviting an auditor to one company never lets
  them see other companies on the same account.

## Steps

1. When setting up a new company on `/nytt-selskap/` (step 3, «Inviter
   kollegene dine»), enter the auditor's e-mail address under «E-postadresse»,
   select «Revisor» under «Rolle» and press «Send invitasjon».
2. For an existing company, an «Eier» or «Administrator» invites the auditor or
   changes an existing member's role to `revisor` under company access
   management (`https://myntos.no/organisasjon/`).
3. The auditor receives an e-mail with a personal acceptance link to
   `/invitasjon/` showing the company name and their «Revisor» role. They sign
   in or create an account with that exact e-mail address to accept.
4. Once accepted, the company appears in the auditor's «Klientoversikt»
   (`https://myntos.no/klienter/`) with the «Revisor» badge and can be filtered
   using «Revisor-tilgang».

## Good to know

- **Difference from «Leser».** Both «Leser» and «Revisor» are read-only and
  cannot change the books. «Revisor» additionally cannot create or use AI agent
  keys, ensuring an external auditor inspects the books directly without
  minting automated credentials.
- **Audit trail visibility without private tokens.** A «Revisor» can read and
  export «Hendelseslogg» (JSON and CSV on `/perioder/`) including membership
  records, while pending invitations and private invitation tokens stay hidden
  for everyone without «Administrator» or «Eier» access.
- **No unmasked national IDs in raw XML.** Downloading raw RF-1086 XML with
  unmasked fødselsnummer requires write access to the books («Medlem»,
  «Regnskapsfører», «Administrator», or «Eier») as a signed-in person, and is
  unavailable to read-only roles («Leser», «Revisor») or API keys.

## Related

- [Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md)
- [See all clients in one view](https://myntos.no/llms/help/company-and-access/see-all-clients-in-one-view.md)
- [Invite a colleague](https://myntos.no/llms/help/company-and-access/invite-a-colleague.md)
- [View and export the event log (hendelseslogg)](https://myntos.no/llms/help/opening-balance-and-year-end/view-the-event-log.md)
