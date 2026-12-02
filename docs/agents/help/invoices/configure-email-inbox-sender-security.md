---
title: Configure email invoice inbox security and approved senders
description: How a person enables or disables the company's @myntos.no invoice inbox, switches between Alle, med avsendervarsel and Kun godkjente avsendere, and approves individual senders or whole domains on /innkommende/. Use when someone asks how to secure their invoice inbox or whitelist email senders in Myntos.
pages: /innkommende/
skill: myntos-innkommende-efaktura
---

# Configure email invoice inbox security and approved senders

Every Myntos company gets a dedicated `@myntos.no` address on «Mottatt»
(`/innkommende/`) where suppliers and staff can email PDF invoices and receipts.
Because email addresses can be spoofed or targeted by fake invoices, you can
control who is allowed to send to the inbox and approve trusted senders or whole
domains.

## They might ask

- «Hvordan sikrer jeg e-postinnboksen for fakturaer mot falske fakturaer?»
- «Hvordan legger jeg til godkjente avsendere eller domener på /innkommende/?»
- «Hva er forskjellen på Alle, med avsendervarsel og Kun godkjente avsendere?»
- «Hvordan slår jeg av eller på mottak av fakturaer på e-post?»
- "How do I configure email invoice inbox security and approved senders in Myntos?"

## Before they start

- Changing inbox security settings requires «Medlem», «Administrator», or «Eier».
- Open «Mottatt» from the top navigation (`https://myntos.no/innkommende/`).

## Steps

1. Open `https://myntos.no/innkommende/` and press «Sikkerhet og godkjente
   avsendere» next to your company's inbox address (use «Kopier» to copy the
   address when sharing it with suppliers).
2. Tick or untick «Ta imot fakturaer og kvitteringer på denne e-postadressen» to
   turn email reception on or off.
3. Under «Hvem får sende til innboksen?», choose your security mode:
   - «Alle, med avsendervarsel» — anyone can send invoices, and Myntos flags
     unknown or suspicious senders clearly under «Avsender og sikkerhet» before
     you book them.
   - «Kun godkjente avsendere» — automatically rejects emails from everyone
     except your company's own Myntos users and the approved senders/domains in
     your list.
4. To add a trusted email address (for example `faktura@leverandor.no`) or a
   whole domain (for example `leverandor.no`), enter it in the approved-sender
   field and press «Legg til».
5. Press «Lagre innstillinger».
6. You can also approve a legitimate sender right from an incoming email: open
   the item in the list, inspect «Avsender og sikkerhet», and click «Godkjenn
   avsender» (for that exact address) or «Godkjenn hele domenet» (for every
   address on that domain).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| A supplier's emailed invoice never arrives in «Mottatt» | The inbox is set to «Kun godkjente avsendere» and the supplier's address/domain is not listed, or email reception is turned off | Open «Sikkerhet og godkjente avsendere», verify the checkbox is ticked, and add the supplier's address or domain (or switch to «Alle, med avsendervarsel») |
| Warning badge under «Avsender og sikkerhet» on a received email | The sender is unknown or failed email authentication checks (SPF/DKIM) | Verify the bank account number and invoice details directly with the supplier before pressing «Bokfør bilag» or «Avvis» |

## Good to know

- Company members (registered Myntos users on the company) are always allowed to
  forward receipts to the inbox, even in «Kun godkjente avsendere» mode.
- EHF e-invoices («Kun e-faktura (EHF)») arrive via the Peppol network rather
  than email, so turning off email reception does not stop EHF delivery.

## Related

- [Receive invoices by email](https://myntos.no/llms/help/invoices/receive-invoices-by-email.md)
- [Receive and book an e-invoice (EHF)](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md)
- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- An agent with a key can manage incoming invoices through the API:
  [myntos-innkommende-efaktura](https://myntos.no/llms/skills/myntos-innkommende-efaktura.md)
