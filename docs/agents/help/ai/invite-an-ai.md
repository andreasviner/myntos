---
title: Invite an AI to work in the books
description: How a person gives their own AI assistant (ChatGPT, Claude, a local model) a key to a company's books in Myntos with «Inviter en KI», including switching keys on the first time. Use when someone asks how to connect ChatGPT or Claude to Myntos, or how to let an AI do their bookkeeping.
pages: /organisasjon/ /ki/
skill: myntos-connect
---

# Invite an AI to work in the books

A person can let their own AI assistant read and keep the books for one
company: ChatGPT, Claude, Gemini, or a model they run themselves. They make a
**key** in Myntos and paste it into the conversation with the assistant. The
assistant does the rest. The key works for one company only, and the person
decides what it may do on its own and what it has to ask about first.

You are probably that assistant, or an AI explaining this to the person. Do
not ask the person for their password, and do not ask them for a key unless
they want you to work in their books: then this article is how they make one.

## They might ask

- «Hvordan kobler jeg ChatGPT til Myntos?»
- «Kan Claude føre regnskapet mitt i Myntos?»
- «Hvordan gir jeg KI-en tilgang til regnskapet?»
- "How do I let my AI assistant do the bookkeeping in Myntos?"

## Before they start

- Keys must be switched on for the company. The first time, an owner or
  administrator («Eier» or «Administrator») does that, in the same window
  (step 3). Anybody else sees a note saying only an owner or administrator can.
- An account that signs in with BankID cannot make keys yet.
- Whoever makes the key decides what it may do, but never more than their own
  role allows: a «Leser» can only make a key that reads.

## Steps

1. Go straight to «Tilgang» in company settings using any of these routes:
   - Press «Inviter en KI» in the bottom-left sidebar of «KI-chat» (`https://myntos.no/ki/`),
   - Press «Inviter en KI →» inside «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`), or
   - Open company settings via the gear icon at the top right (or the company name at the top → «Innstillinger for selskapet» → «Tilgang», `https://myntos.no/organisasjon/?focus=ki-invite#tilgang`).
2. Under «Tilgang», on the card «Medlemmer i …», press «Inviter en KI» (highlighted in green when opened via `?focus=ki-invite`, next to «Inviter en kollega»). A window opens.
3. **The first time**, the window explains what switching on keys means:
   - the agent can read the whole books, including information about
     customers, suppliers and employees;
   - the model behind the agent decides where that information goes. ChatGPT
     and Claude send it to OpenAI and Anthropic, possibly outside the EEA; a
     model you run yourself keeps it with you. Myntos does not check which
     model is used, so the choice and the responsibility are the company's;
   - you choose for each key what it may do on its own and what it must ask
     you about first;
   - everything a key wants to send out of Myntos, such as the mva-melding
     and the skattemelding to Skatteetaten, waits for your approval every
     time and goes with your own ID-porten login; no key can move money,
     change a bank account number or decide who has access.

   Under the list, «Les mer om KI i Myntos» leads to the KI page, about
   Myntos's own KI, which is a different thing from the key.
   Tick «Jeg har lest dette og vil slå på nøkler for …» and press «Slå på
   nøkler».
4. Read the external-AI privacy notice («Viktig om personvern for eksterne
   KI-modeller»), which explains that most AI companies save and train on data
   shared with them (potentially making it public knowledge), while Myntos's own
   built-in AI models never save or train on your data. Choose «Greit, avbryt»
   to cancel, «Fortsett» to continue, or «Fortsett og ikke vis igjen» to
   continue and skip this invite notice in the future. (Skipping this notice
   does **not** skip the separate privacy warning when approving PSD2 bank data
   on «Godkjenning».)
5. Under «Navn på nøkkelen», give it a name they will recognise, such as
   «Claude på jobb-PC». The name is shown next to every entry the key posts.
6. Under «Hva skal den få gjøre?», choose for «Forberede» and «Bokføre»:
   «Selv», «Spør meg først» or «Nei». Both start on «Spør meg først», which is
   the safe choice: nothing is done until the person approves it. Requests for
   PSD2 bank details («Bankdata fra PSD2») and for reading received e-mails or
   «Søppelpost» in «Innboks» always go to «Godkjenning» first by default (you
   can approve once or press «Godkjenn og tillat fremover»; total inbox counts
   always work without approval). See
   https://myntos.no/llms/help/ai/choose-what-an-ai-may-do.md.
7. Press «Lag nøkkelen».
8. The window shows a short text with the key in it. Press «Kopier» and paste
   it into the conversation with the assistant. The text tells the assistant
   where its instructions are (`https://myntos.no/llms.txt`).
9. Press «Ferdig». The key is not shown again.

The assistant exchanges the key at once, and from then on the copy in the
conversation is worthless. The key must be used within a day.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Inviter en KI» button | They are not signed in to this company, or the page is still loading | Sign in, open the right company |
| «Bare en eier eller administrator kan slå dem på» | Keys are off and their role cannot switch them on | Ask an owner or administrator |
| «en konto som logger inn med BankID kan ikke lage nøkler ennå» | BankID accounts make no keys until BankID's terms are clarified | Use an account that signs in with e-mail |
| «Gi nøkkelen et navn …» | The name was empty | Type a name |
| No choices under «Hva skal den få gjøre?», only «Rollen din lar deg bare lese …» | Their role is «Leser» | The key can only read; ask an administrator for a higher role if more is needed |

## Good to know

- The same key works for a program or script someone wrote: see
  https://myntos.no/llms/help/ai/connect-your-own-program.md.
- The key belongs to the person who made it and works with their permissions
  as they are on each request. If they lose access to the company, the key
  stops.
- Keys stop by themselves after a year, after 30 days unused, and when the
  person's password is reset.
- Everything the key posts is recorded as «<name> via «<key name>»».

## Related

- [Choose what an AI may do](https://myntos.no/llms/help/ai/choose-what-an-ai-may-do.md)
- [Approve what an AI asks](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md)
- [See and stop keys](https://myntos.no/llms/help/ai/see-and-stop-keys.md)
- For the assistant itself: [myntos-connect](https://myntos.no/llms/skills/myntos-connect.md)
