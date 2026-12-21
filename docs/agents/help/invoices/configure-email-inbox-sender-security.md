---
title: Configure email invoice inbox security and approved senders
description: How a person enables or disables the company's @myntos.no invoice inbox, switches between Alle, med avsendervarsel and Kun godkjente avsendere, and approves individual senders or whole domains on /innkommende/. Use when someone asks how to secure their invoice inbox or whitelist email senders in Myntos.
pages: /innkommende/
skill: myntos-innkommende-efaktura
---

# Configure email invoice inbox security and approved senders

Every Myntos company gets a dedicated `@myntos.no` address on «Innboks»
(`/innkommende/`) where suppliers and staff can email PDF invoices and receipts.
Because email addresses can be spoofed or targeted by fake invoices, you can
control who is allowed to send to the inbox and approve trusted senders or whole
domains.

## They might ask

- «Hvordan sikrer jeg e-postinnboksen for fakturaer mot falske fakturaer?»
- «Hvordan legger jeg til godkjente avsendere eller domener på /innkommende/?»
- «Hva er forskjellen på Alle, med avsendervarsel og Kun godkjente avsendere?»
- «Hvordan slår jeg av eller på mottak av fakturaer på e-post?»
- «Hvordan slår jeg midlertidig av timegrensen på e-postmottak ved masseimport?»
- "How do I configure email invoice inbox security and approved senders in Myntos?"

## Before they start

- Changing inbox security settings requires «Administrator» or «Eier».
- Open «Innboks» from the top navigation (`https://myntos.no/innkommende/`).

## Steps

1. Open `https://myntos.no/innkommende/` and press «Sikkerhet og godkjente
   avsendere» next to your company's inbox address (use «Kopier» to copy the
   address when sharing it with suppliers).
2. Tick or untick «Ta imot fakturaer og kvitteringer på denne e-postadressen» to
   turn email reception on or off.
3. Under «Hvem får sende til innboksen?», choose your security mode:
   - «Alle, med avsendervarsel»: anyone can send; unknown or suspicious senders
     are flagged under «Avsender» (SMTP, Reply-To, and SPF/DKIM/DMARC sit under
     «Vis tekniske detaljer»).
   - «Kun godkjente avsendere»: rejects PDF/image attachments from unknown
     senders; emails without attachments go to «Søppelpost» for 30 days.
4. Add a trusted address (`faktura@leverandor.no`) or domain (`@leverandor.no`)
   and press «Legg til».
5. Under **Automatisk KI-lesing av mottatte bilag**, choose whether Innboks
   items are pre-filled automatically with KI (default: **Lite (0 kr)**, never
   **Søppelpost**), then press «Lagre innstillinger».
6. For more than 500 emails/hour, press «Slå på 24 t masseimport (uten
   timegrense)» under **Kapasitet og midlertidig masseimport** (or use «Last opp
   bilag» / `POST …/mottak/last-opp`, which has no email cap).
7. You can also approve any sender directly from an opened email in «Innboks» or
   «Søppelpost» via **Bekreft avsender for fremtiden** or
   **Godkjenn avsender og flytt til Innboks** (and via the top banner when an
   unknown sender has 3+ emails in «Søppelpost»). Approving moves matching emails
   out of «Søppelpost» into «Innboks».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| A supplier's emailed invoice never arrives in «Innboks» | PDF/image attachments from unknown senders are rejected in «Kun godkjente avsendere» mode; attachment-less emails go to «Søppelpost» for 30 days | Check «Søppelpost» and press **Godkjenn avsender og flytt til Innboks**, or add the sender under «Sikkerhet og godkjente avsendere» |
| Warning badge under «Avsender» on a received email | The sender is unknown or failed email authentication checks (SPF/DKIM) | Verify the bank account number and invoice details directly with the supplier before pressing «Bokfør bilag» or «Avvis» |

## Good to know

- Company members (registered Myntos users on the company) are always allowed to
  forward receipts to the inbox, even in «Kun godkjente avsendere» mode, and
  their attachment-less receipt emails convert to PDF straight into «Innboks».
- An AI agent with an API key can also request adding an approved sender for
  «Innboks» (`POST …/mottak/godkjente-avsendere`) or temporarily disabling the
  hourly email limit for 1–72 hours (`POST …/mottak/masseimport`). Both always
  wait for an administrator or owner to approve under «Godkjenning»
  (`/godkjenning/`) and never grant login access to the company.
- Anti-spam protection is tiered by trust: spam arriving in «Søppelpost» (capped
  at 300 active items FIFO, 30-day TTL, exact repeats collapsed) never consumes
  your 500/hour budget for confirmed senders, while spoofed unknown senders
  (`spf=fail`/`dmarc=fail`) are capped at 10/hour and unknown binary attachments
  at 100 MB/hour.
- **AI access to Innboks & Søppelpost:** Built-in website KI (`/ki/` and the
  front page) reads both inbox counts and received e-mails/Søppelpost directly
  for signed-in users without approval. External AI agents with an API key can
  always check live counts (`GET …/mottak/antall`, including how many items are
  in «Innboks» vs. «Søppelpost») with zero approval, while reading individual
  e-mails or files (`GET …/mottak/epost*`) waits on «Godkjenning» first (where
  you can approve once or press «Godkjenn og tillat fremover», revocable
  anytime under «Innstillinger → Tilgang» with «Slå av e-postlesing»).
- EHF e-invoices («Kun e-faktura (EHF)») arrive via the Peppol network rather
  than email, so turning off email reception does not stop EHF delivery.

## Related

- [Receive invoices by email](https://myntos.no/llms/help/invoices/receive-invoices-by-email.md)
- [Receive and book an e-invoice (EHF)](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md)
- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- An agent with a key can manage incoming invoices through the API:
  [myntos-innkommende-efaktura](https://myntos.no/llms/skills/myntos-innkommende-efaktura.md)
