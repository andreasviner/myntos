---
title: Let KI fill in the invoice from the customer's e-mail
description: How a person pastes the customer's e-mail with invoice details, or a sentence about the sale, into the box at the top of the Faktura page in Myntos and gets the buyer, the dates, the reference and the lines filled in by KI. Use when someone asks whether Myntos can fill in an invoice from an e-mail or a screenshot of one, read the customer's invoice address for them, find the customer's organisation number and address from the company name, or where the KI box on the invoice is.
pages: /faktura/
skill: myntos-faktura
---

# Let KI fill in the invoice from the customer's e-mail

At the top of the invoice form there is a box for whatever text the person
has: usually the e-mail in which the customer sent their invoice details
(name, invoice address, organisation number, what to mark the invoice with),
or a sentence about the sale, or both. Myntos's KI reads it and fills in
the form: the buyer, «Deres referanse / kontaktperson», «Leveringsdato»,
«Leveringssted», «Forfallsdato», «Fritekst på fakturaen» (when requested) and, if the text says what was sold, the lines. It only fills in
the form. Nothing is saved or issued until the person has checked it and
issued the invoice themselves.

It fills in only what the text says. A name, an address or a reference is
kept only if the same words are in the text, and a date only if the text
names that day. A purchase order number the customer calls one
(«bestillingsnummer», «PO») goes into «Bestillingsnummer (PO)» under «Avansert». The organisation number is read from the text by its check
digit. If the buyer is already a registered customer, Myntos chooses them in
«Kunde» itself, from the company's own customer list.

If the text names the buyer as a company, with its company form («Hapro AS»,
«Coop Norge SA»), but gives no organisation number, Myntos looks the name up
in Enhetsregisteret. When exactly one company there has that name, its
organisation number goes into «Organisasjonsnummer», and «Adresse»,
«Postnummer» and «Poststed» are filled in from the register. If the text names
a buyer without a company form («Lindeman Technologies», «Hapro») and no
registered customer matches, Myntos never fills in an organisation number
silently; instead it checks whether Enhetsregisteret has exactly one active
company with «AS» at the end and asks «Mente du «… AS» (org.nr. …)?» with
**«Ja, fortsett»** and **«Nei»** so the person decides before the form is
filled in.

## They might ask

- «Kan Myntos fylle ut fakturaen fra e-posten fra kunden?»
- «Kunden sendte fakturaadressen på e-post, må jeg skrive den inn selv?»
- «Hvor er KI-feltet på fakturaen?»
- «KI fant navnet på kunden, hvorfor kom ikke adressen med?»
- "Can Myntos fill in an invoice from the customer's e-mail?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- KI switched on for the company. It is on unless someone unticked «Bruk KI i
  Myntos for …» under «Innstillinger for selskapet» → «Tilpasning» → «KI i
  Myntos» (`https://myntos.no/organisasjon/#ki`).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`). The
   **«Fyll ut med KI»** box is open by default at the top of «Ny faktura», with
   the invoice fields hidden underneath until KI finishes (or until the person
   clicks **«Fyll inn detaljer manuelt»**).
2. Paste the customer's e-mail, greeting and signature included, or write
   what was sold, for example «Faktura til Bygg AS for 10 timer rådgivning
   levert 14. oktober, 1 500 kroner timen. Deres ref: Ola Nordmann».
   If they have the e-mail or order as a screenshot, photo, PDF, or text file,
   paste it straight into the box (Ctrl+V / Cmd+V), drag and drop it, or press
   «Legg ved fil» under the box: it appears as an attachment chip above the
   text field without dumping text into the box, and they can optionally write
   extra instructions alongside it.
3. Optional: at «KI-nivå» under the box, choose «Medium», «Smart» or «Ultra» if
   the company has a KI plan covering that level and the e-mail is long or
   muddled. «Lite» is chosen otherwise
   ([Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md)).
4. Press **«Fyll ut fakturaen»** (or Ctrl+Enter / Cmd+Enter). The page says
   «Fyller ut fakturaen …». If the text named an unregistered buyer without
   «AS» at the end and Enhetsregisteret has exactly one active company with
   «AS» at the end, Myntos pauses and asks «Mente du «… AS» (org.nr. …)?»:
   press **«Ja, fortsett»** to fill in that company's name, organisation number
   and address, or **«Nei, bruk «…»»** to keep the bare name. When KI has both
   the buyer and at least one complete line ready, Myntos saves the draft and
   opens the compact confirmation card directly (tagged «Fylt ut med KI», with
   **«Rediger»** to open all fields, **«Forhåndsvis»** to inspect the draft PDF,
   and **«Utsted og send som EHF»** / **«Utsted fakturaen»**). If something is
   still missing, all invoice fields appear underneath for manual completion.
5. Every field it filled in is tinted and marked «KI» after its label, and a
   message under the box says what it filled in, such as «Fylte inn kjøperen
   og referansen.». If the text asked for free text on the invoice,
   «Fritekst på fakturaen» opens automatically and is marked «KI» too. The mark
   goes away from a field or line when they change it.
   Lines it added are marked «KI» the same way. Pressing «Fyll ut fakturaen»
   again updates untouched «KI» lines instead of adding duplicates, while any
   lines the person typed or edited stay intact. When there is an
   organisation number, the line under «Organisasjonsnummer» shows the
   registered name and company form, and the address fields fill in from
   Enhetsregisteret a moment later. Check that it is the right company.
6. If the text had no lines in it, as a customer's e-mail usually does, enter
   the lines under «Linjer» (or type what was sold in «Fyll ut med KI» and
   press «Fyll ut fakturaen» again).
7. Check everything marked «KI», then carry on:
   [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No box at the top | KI is switched off for the company, Myntos has no model available, or their role is «Leser» | Fill in the form by hand, or have KI switched on again under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) |
| «Kjøperen sto allerede i skjemaet, så den er ikke endret.» | A customer was chosen, or part of a buyer was typed, before they pressed the button. The KI never changes a buyer someone wrote | Set «Kunde» back to «Skriv inn kjøperen selv» and clear the buyer fields, then press «Fyll ut fakturaen» again |
| «Kunden er satt til «…», fordi det er den eneste kunden som passer til «…». Kontroller at det er riktig kunde.» | The text named the customer by part of their name | Check «Kunde», and choose another if it is wrong |
| «Flere kunder passer til «…»: …» | More than one registered customer fits the name | Choose the right one in «Kunde» |
| «Organisasjonsnummeret er hentet fra Enhetsregisteret, der … (…) er den eneste enheten med dette navnet. Kontroller at det er riktig kjøper.» | The text gave the company's name but no number, and Myntos found the number in Enhetsregisteret by the name | Check the name under «Organisasjonsnummer». If it is the wrong company, type the right number over it |
| «Flere enheter i Enhetsregisteret heter «…»: …. Skriv inn organisasjonsnummeret til den riktige.» | More than one company in Enhetsregisteret has exactly that name, so Myntos chose none | Ask the customer for their organisation number, or look it up, and type it in «Organisasjonsnummer» |
| «Fant ingen enhet i Enhetsregisteret som heter «…». …» | No company in Enhetsregisteret has exactly the name the text gives. Often the e-mail spells it differently from the register | Type the organisation number in «Organisasjonsnummer» |
| ««…» er slettet fra Enhetsregisteret (…). …» | The only company with that name has been deleted from the register | Check who the invoice is really to before going on |
| «Vi fikk ikke slått opp «…» i Enhetsregisteret nå. …» | Enhetsregisteret did not answer | Type the organisation number, or press «Fyll ut fakturaen» again in a moment |
| «Teksten har en annen fakturaadresse enn kunden har i registeret: …» | The customer is registered with another address than the e-mail gives. The invoice uses the registered one | Correct the customer: [Correct a customer's or supplier's orgnr or address](https://myntos.no/llms/help/customers-and-suppliers/correct-an-orgnr-or-address.md) |
| «Teksten sier at fakturaen skal sendes til …» | The e-mail gives an address for the invoice; KI never sends e-mails automatically | After issuing, send it as EHF if the customer is a business on Peppol, send it by EEA e-mail or shareable link from Myntos, or download the PDF and send it there: [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md) |
| «Teksten sier ikke hva som er solgt, så fakturaen har ingen linjer ennå.» | Normal for a customer's e-mail | Describe the sale under «Linjer», or type the lines |
| «Vi fant verken kjøper eller fakturalinjer i teksten. …» | Nothing in the text could be used | Paste the part with the invoice details, or fill in the form by hand |
| «Vi fikk ikke svar fra Løynd nå. Fyll ut selv, eller prøv igjen.» | The model did not answer | Try again in a moment, or fill in the form |
| «Vi fant ingen lesbar tekst i det vedlagte bildet. …» | The screenshot or photo attached with Ctrl+V or «Legg ved fil» had no text Myntos could read | Try a clearer image, or paste or type the details |
| «… svaret kommer fra «Lite». …» | «Medium», «Smart» or «Ultra» was chosen, but the company's plan does not cover it, has ended, or its weekly quota is spent, or the larger model did not answer. «Lite» filled in the form | Check the form as usual. See [Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md) |

## Good to know

- The text goes to Myntos's built-in KI inside the EEA (Løynd in Norway/France
  for «Lite», «Medium» and «Smart», or Google Cloud Vertex AI in the EU for
  «Ultra» on KI Pro/Ekspert), or to the company's opt-in custom backend under
  `/utvikler/`. What it sees is explained on the KI about page
  (`https://myntos.no/ki/about/`). The company's customer list is not sent to
  it.
- A photo, screenshot, or file added with Ctrl+V or «Legg ved fil» is shown as
  an attachment chip above the text field and read by the chosen KI level inside
  the EEA when they press «Fyll ut fakturaen». Images are not stored in the
  database.
- A date or a place the form filled in by itself (today, 14 days ahead, the
  company's town) is replaced if the text names another. Anything they typed
  is never replaced.
- With an organisation number, from the text or found by the name, Myntos
  looks the buyer up in Enhetsregisteret as if it were typed, and says under
  the number if the company is deleted or bankrupt. An address the e-mail
  gives is kept; the register only fills in the fields that are empty.
- A name written without its company form is never auto-filled from
  Enhetsregisteret, because it may be a private person's: if an exact active
  «AS» company exists, Myntos always asks the user to confirm first.
- The person issuing the invoice is responsible for what it says, whoever
  filled it in.

## Related

- [Choose who the invoice is to](https://myntos.no/llms/help/invoices/choose-who-the-invoice-is-to.md)
- [Let KI write the lines](https://myntos.no/llms/help/invoices/add-lines-with-ki.md)
- An agent with a key can ask for the same proposal through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
