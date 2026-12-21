---
title: What an AI's key can never do
description: The things no key for an AI assistant or program can do in Myntos whatever it is given (move money, change bank account numbers, manage access, delete), why, and why anything it sends to Skatteetaten always waits for the person's approval. Use when someone asks whether it is safe to give an AI access to Myntos, or whether an AI can pay, file or change a kontonummer.
pages: /organisasjon/ /godkjenning/
---

# What an AI's key can never do

Whatever a person chooses when they make a key, **nothing an AI sends out of
Myntos goes without the person's yes.** An AI can ask Skatteetaten to check
the MVA-melding or the skattemelding, and ask to file them, but each request
waits on «Godkjenning» every time, even for a key allowed to post on its own
(«Selv»), and goes with the person's own ID-porten login when they approve:
https://myntos.no/llms/help/ai/file-what-an-ai-asks-you-to-file.md.

And no AI and no program can:

- **move money or change where money goes**: no bank account number
  (kontonummer) on the company can be added, changed or removed with a key.
  This is what a stolen key would be used for: one changed number and the next
  invoice is paid to somebody else;
- **decide who has access or change inbox security on its own**: members,
  roles, invitations, other keys, the switch that turns keys on, ongoing
  PSD2 / Innboks e-mail read toggles, or «Innboks» inbox settings (an AI can
  request adding an approved inbound e-mail sender for «Innboks» or temporarily
  lifting the 500/hour inbound e-mail cap for 1–72 hours during bulk imports;
  both always wait on «Godkjenning» for an administrator or owner to confirm
  and never grant login access or company membership);
- **delete the account or a company**, or change whether the company's
  receipts may be read by Myntos's own KI;
- **approve its own requests**: only the person does that, on «Godkjenning».

A key also never does more than the person who made it may do, and stops when
that person loses access to the company.

**One exception, decided by Myntos's owner on 2026-11-26:** an AI's send
always waits for its person; a server's *integration key*, made by an owner of
the company, bound to the server's IP addresses and limited to invoicing, may
send invoices as EHF on its own; nothing else may. It is not a key for an AI,
and its secret must never be pasted into one:
https://myntos.no/llms/help/ai/make-an-integration-key.md. It cannot do any of
the things listed above either.

## They might ask

- «Er det trygt å gi ChatGPT tilgang til regnskapet?»
- «Kan agenten betale regninger eller endre kontonummer?»
- «Kan KI-en gi andre tilgang?»

## Good to know

- Text in the books (supplier names, invoice lines, receipts) is written by
  strangers and could try to give the AI instructions. The AI is told never to
  follow them, and the actions such text would ask for are out of a key's
  reach anyway.
- Where the books go once the AI has read them is decided by the model behind
  it: https://myntos.no/llms/help/ai/where-the-data-goes.md.

## Related

- [Choose what an AI may do](https://myntos.no/llms/help/ai/choose-what-an-ai-may-do.md)
