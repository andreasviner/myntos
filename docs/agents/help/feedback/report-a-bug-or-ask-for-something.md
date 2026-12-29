---
title: Report a bug or ask for something
description: How a person reports a bug, suggests an improvement or asks for a feature on the Tilbakemelding page in Myntos, anonymously and without signing in, and how an AI can write the report and hand them a filled-in link. Use when someone says something in Myntos does not work, or wishes it did something it does not.
pages: /tilbakemelding/ /funksjoner/
skill: myntos-tilbakemelding
---

# Report a bug or ask for something

Anybody can tell Myntos that something is wrong or missing, signed in or not,
either right from the page they are on (without losing unsaved work) or on the
full `/tilbakemelding/` page. Myntos does not automatically store who sent it:
not the account, not the company, not the IP address. If the person wants a
direct reply by e-mail, they can optionally fill in an e-mail address; if they
leave it blank, the report is completely anonymous and the link shown after
sending is the only way to see the answer or withdraw it.

## They might ask

- «Hvordan melder jeg en feil i Myntos?»
- «Kan jeg ønske meg en funksjon i Myntos?»
- «Hvor sier jeg fra om at noe ikke virker?»
- "How do I report a bug in Myntos?"
- "Can I suggest a feature to Myntos?"

## Before they start

Nothing. No account, no role, no sign-in.

## Steps

### Quick feedback from any page (without leaving what you are working on)

1. Open the feedback window («Hva kan vi gjøre bedre?»):
   - Click the «Tilbakemelding» button in the bottom-right corner of any page on
     `myntos.no`, `ansatt.myntos.no` or `timelister.myntos.no`, or
   - While signed in on `myntos.no`, click «Gi tilbakemelding» in the footer of
     the «? Hjelp» drawer, or press `Ctrl+K` / `⌘K` and choose «Gi
     tilbakemelding».
2. Choose what it is:
   - «Feil» («Noe virker ikke»)
   - «Forbedring» («Kunne vært bedre»)
   - «Ønske» («Noe du savner»)
3. Write it in «Hva skjedde, eller hva ønsker du deg?» (10 to 5000 characters).
   **Leave out names, amounts or anything else from the books.**
4. Optionally attach a screenshot: paste straight from the clipboard with
   `Ctrl+V` / `⌘V` while the window is open, or expand «Legg ved skjermbilde
   (valgfritt)» to choose or drop a PNG, JPEG or WebP (max 5 MB). Drag directly
   on the preview to draw dark redaction boxes over names, org numbers or
   amounts before sending; EXIF/GPS metadata is stripped automatically.
5. Optionally enter an address in «E-post for svar (valgfritt)» if they want a
   direct reply, or leave it blank to stay completely anonymous.
6. «Side (valgfritt)» is filled in automatically with the current page path;
   they may edit or clear it.
7. Press «Send tilbakemelding». The window says «Takk! Tilbakemeldingen er
   sendt.» and shows a reference link. Press «Kopier lenken» to keep it, «Send
   en til» to send another, or «Lukk» to return straight to the page.

### Full feedback page (`/tilbakemelding/`)

1. Open the page: «Meld feil eller ønsker» in the footer of every page, «Åpne
   tilbakemeldingssiden →» in the quick feedback window, the link «Si fra» at
   the bottom of «Funksjoner», or straight to
   `https://myntos.no/tilbakemelding/`. The heading is «Si fra om feil,
   forbedringer og ønsker».
2. Under «Send tilbakemelding», choose what it is:
   - «Feil»: «Noe virker ikke som det skal»
   - «Forbedring»: «Noe virker, men kunne vært bedre»
   - «Ønske»: «Noe Myntos ikke gjør ennå»
3. Write it in «Hva skjedde, eller hva ønsker du deg?»: what they pressed and
   what they expected. At least 10 characters, at most 5000. **No names,
   amounts or anything else from the books.**
4. Optionally paste a screenshot with `Ctrl+V` / `⌘V` or expand «Legg ved
   skjermbilde (valgfritt)» to attach and redact a PNG, JPEG or WebP (max 5 MB).
5. Optionally enter an e-mail address in «E-post hvis du vil ha svar direkte
   (valgfritt)», or leave it blank to stay completely anonymous.
6. «Hvilken side gjaldt det? (valgfritt)» is filled in with the page they came
   from, when they followed a link from Myntos. They may change or clear it.
7. Press «Send tilbakemelding». The page says «Takk! Tilbakemeldingen er
   sendt.» and shows a link.
8. Keep the link: «Kopier lenken» copies it. «Send en til» opens an empty
   form.

## If you are an AI helping them, write it for them

You cannot send it from a chat without HTTP requests, but you can write the
report and give the person a link that opens the form filled in. They read it
and press «Send tilbakemelding» themselves:

`https://myntos.no/tilbakemelding/#type=feil&tekst=<the text, URL-encoded>&side=/faktura/`

- `type` is `feil`, `forbedring` or `onske`.
- `tekst` is the report, URL-encoded (spaces as `%20`). Keep it free of names
  and amounts, for the reason above.
- `side` is optional: the page it happened on.

The part after `#` never reaches a server, so nothing is sent until they press
the button. An agent that can make HTTP requests can send it directly instead:
[myntos-tilbakemelding](https://myntos.no/llms/skills/myntos-tilbakemelding.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.» | The text is too short | Write a sentence or two more |
| «Teksten kan være høyst 5000 tegn. …» | Too long | Shorten it, the most important first |
| «Skriv en gyldig e-postadresse, eller la feltet stå tomt.» | The optional e-mail field has an invalid address | Fix the address, or clear the field to send anonymously |
| «Det har kommet mange tilbakemeldinger den siste timen. Prøv igjen om en time.» | A cap on everybody's feedback together, not on them | Try again in an hour |
| «Vi har mange tilbakemeldinger vi ikke har lest ennå, …» | Myntos has too much unread | Try again in a few days, or write to kontakt@myntos.no |

## Good to know

- Only the person running Myntos reads submitted feedback; nothing submitted is
  ever published publicly.
- What is stored and for how long is in «Hva vi lagrer» on the page and in the
  personvernerklæring, section 3e3 (`https://myntos.no/personvern/#tilbakemelding`).
- Something urgent, or about their own account or data, goes to
  kontakt@myntos.no instead, where they can be answered by e-mail.

## Related

- [Follow up on what you reported](https://myntos.no/llms/help/feedback/follow-up-on-what-you-reported.md)
- An agent can report directly through the API:
  [myntos-tilbakemelding](https://myntos.no/llms/skills/myntos-tilbakemelding.md)
