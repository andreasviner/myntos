---
title: Create invoice drafts, quotes, and vouchers from KI chat
description: How a person asks Myntos KI inside /ki/ chat to prepare a draft sales invoice, draft quote, balanced manual voucher, cash-flow entry, or reversal of a posted voucher, reviews the confirm-before-creating action card, presses «Bekreft og opprett utkast», «Bekreft og bokfør», or «Bekreft og reverser», and opens the resulting draft or voucher.
pages: /ki/
skill: myntos-ki
---

# Create invoice drafts, quotes, and vouchers from KI chat

Inside **KI** chat (`https://myntos.no/ki/`), Myntos KI can prepare structured
action proposals directly below its reply when you ask it to draft a sales
invoice, draft a quote, prepare a balanced manual voucher, book a cash-flow
entry, or reverse a posted payment or manual voucher. **Nothing is created,
booked, or reversed automatically:** every proposal appears as a
confirm-before-creating card showing exact lines, accounts, and NOK amounts
that you must explicitly approve first.

## They might ask

- «Kan KI-chatten lage et fakturautkast for meg?»
- «Kan jeg be Myntos KI opprette et tilbud direkte i chatten?»
- «Kan KI foreslå et manuelt bilag som jeg bekrefter før det bokføres?»
- «Kan KI reversere et feilført bilag for meg?»
- «Utsteder KI-chatten fakturaer automatisk uten at jeg godkjenner?»
- "How do I create drafts or book vouchers from KI chat in Myntos?"

## Before they start

- Signed in with the right company chosen at the top right.
- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» (`ledger:write`). A «Leser» can
  view saved conversations and proposals, but cannot confirm and execute them.
- KI switched on for the company under «Innstillinger for selskapet» →
  «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`).

## Steps

1. Open **KI** in the top menu (`https://myntos.no/ki/`).
2. Ask the assistant in plain Norwegian to prepare what you need, for example:
   - «Lag et fakturautkast til Nordlys AS på 10 timer rådgivning à 1 200 kr eks.
     mva med 14 dagers forfall.»
   - «Lag et tilbudsutkast til Fjordbygg AS på montering for 25 000 kr eks. mva,
     gyldig i 30 dager.»
   - «Foreslå et manuelt bilag som flytter 2 500 kr fra konto 6800 til konto
     6810 i dag.»
   - «Foreslå en utbetaling i kontantstrøm for programvareabonnement på 990 kr
     inkl. mva i dag.»
   - «Kan du reversere bilag 2026-0033 for meg?»
3. Review the **Forslag – krever bekreftelse** card rendered below the
   assistant's reply:
   - Check the type badge (**Fakturautkast**, **Tilbudsutkast**, **Manuelt
     bilag**, **Kontantstrøm-bilag**, or **Reversering av bilag**), customer or
     accounts, exact line amounts, VAT codes, and any warnings.
4. Press **Bekreft og opprett utkast** (for draft invoices and quotes),
   **Bekreft og bokfør** (for manual vouchers and cash-flow entries), or
   **Bekreft og reverser** (for voucher reversals).
5. Once the card switches to **Opprettet** (or **Reversert**), click the direct
   link (**Åpne fakturautkast →**, **Åpne tilbudsutkast →**, **Åpne manuelt
   bilag →**, **Åpne bilag i kontantstrøm →**, or **Åpne reverseringsbilag →**)
   to inspect or finish the document.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Perioden YYYY-MM er låst …» on confirmation | The voucher date falls inside a locked month | Change the date to an open period or unlock the month under Periodelås (`/perioder/`) |
| No «Bekreft og opprett utkast» button on the card | Their role is «Leser», or the proposal is already «Opprettet» | Ask a «Medlem», «Regnskapsfører», «Administrator» or «Eier» to confirm, or open the link if already created |
| Reply shows text without an action card | The model's proposal did not pass server-side accounting validation (for example an unbalanced manual voucher or unknown account) | Ask the assistant again with exact customer, account, date, and amount |

## Good to know

- Sales invoices and quotes created from KI chat are **always saved as drafts**
  (`utkast`). KI chat never issues or sends an invoice or EHF automatically.
- Manual voucher proposals are preview-checked against the company's actual
  chart of accounts, balance rule (`debet == kredit`), VAT code rules (VAT is
  computed from `tax_code` on the basis line rather than posted directly to
  `2700`/`2710`), and period locks before being shown, and verified again before
  posting.
- Voucher reversal proposals (`Reversering av bilag`) support posted payment
  (`KONTANT`) and manual (`MANUELT`) vouchers: confirming posts a linked
  reversal (`motpostering`) in the original voucher's period so VAT and audit
  history stay intact. Issued sales invoices must still be reversed with a
  credit note on `/faktura/`.
- Every confirmed proposal is logged per company and chat thread and cannot be
  accidentally executed twice.

## Related

- [Ask Myntos KI anything about your books](https://myntos.no/llms/help/ai/ask-ki-about-your-books.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Create and send a quote](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)
- An agent with a key can chat and confirm proposals through the API:
  [myntos-ki](https://myntos.no/llms/skills/myntos-ki.md)
