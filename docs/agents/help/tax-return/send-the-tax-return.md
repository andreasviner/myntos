---
title: Send the tax return
description: How a person sends (files) an aksjeselskap's (AS) or enkeltpersonforetak's (ENK) tax return (skattemelding) with the næringsspesifikasjon to Skatteetaten from the Skattemelding page in Myntos, after the check, how an ENK owner finishes personal items on skatteetaten.no, and what happens with a revisor. Use when someone asks how to send, file or deliver the skattemelding from Myntos, or when their AI has asked them to file it.
pages: /skattemelding/ /godkjenning/
skill: myntos-skattemelding
---

# Send the tax return

Sending files the tax return with Skatteetaten through Altinn, exactly as it
was checked. **A sent skattemelding cannot be withdrawn.** It can be replaced
by sending a new one for the same year. Both AS and ENK file by 31 May the
year after.

## They might ask

- «Hvordan sender jeg skattemeldingen fra Myntos?»
- «Hvordan leverer jeg skattemeldingen for enkeltpersonforetaket mitt?»
- «KI-en min ba meg sende skattemeldingen. Hva gjør jeg?»
- «Hvordan leverer jeg næringsspesifikasjonen?»
- «Kan Myntos sende inn skattemeldingen automatisk?»
- "How do I file my AS or ENK tax return from Myntos?"

## Before they start

- A check Skatteetaten accepted:
  [Check the tax return with Skatteetaten](https://myntos.no/llms/help/tax-return/check-the-tax-return-with-skatteetaten.md).
- Nothing entered in the year since that check.

## Steps

1. On `https://myntos.no/skattemelding/`, in the box «Send inn», read
   Skatteetaten's answer and the tax it computed. If an AI asked them to file,
   the request under «Godkjenning» has a button «Gå til skattemeldingen» that
   leads here.
2. Tick «Jeg har gått gjennom skattemeldingen og vil sende den inn for …» (or
   for an ENK hand-off, «Jeg har gått gjennom næringsspesifikasjonen og vil
   overføre den til min personlige skattemelding for …»), which names the
   company, its organisation number, the income year and the skattemessig
   resultat. Check all four.
3. Press «Send inn skattemeldingen». This is the step that cannot be undone.
   Final submission always requires personal ID-porten (even when validation
   ran via Altinn systembruker): if not logged in with ID-porten yet, pressing
   the button goes through ID-porten first and completes submission
   automatically when they return.
4. The page says one of:
   - «Skattemeldingen er sendt, og svaret fra Skatteetaten er lagret.»
   - «Skattemeldingen er sendt. Svaret fra Skatteetaten hentes automatisk.»
     (Myntos automatically polls Skatteetaten for the response.)
   - «Skattemeldingen er sendt. Nå må revisoren bekrefte den i Skatteetatens
     løsning.»
5. **For an ENK sent as «Send inn næringsdelen og fullfør på skatteetaten.no
   (anbefalt)»:** the box «Fullfør på skatteetaten.no» appears below with the
   button «Åpne skattemeldingen på skatteetaten.no». Open it, check the
   personal items (salary, bank accounts, loans, deductions) and press «Lever»
   on skatteetaten.no before 31 May so the personal tax return is formally
   delivered.
6. Under «Skattemeldinger for året», the year reads «Sendt og mottatt»,
   «Sendt, venter på svar» or «Sendt, venter på revisor»:
   [Get Skatteetaten's answer](https://myntos.no/llms/help/tax-return/get-skatteetatens-answer.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No box «Send inn», and «Regnskapet for året er endret etter kontrollen. …» | Something was entered in the year after the check | Check again, read the new figures, then send |
| «bekreft det skattemessige resultatet i skattemeldingen du kontrollerte før den sendes» | The confirmation did not match the checked figure | Reload, check again, tick and send |
| «Innsendingen stoppet underveis. Ingenting er bekreftet sendt. …» | Altinn stopped partway | Look in Altinn's inbox before trying again; then check again and send |
| «Du er logget inn, men skattemeldingen ble ikke sendt: den står ikke lenger klar. Kontroller året på nytt.» | While they were at ID-porten, the books changed or the return was already filed | Validate the year again and confirm the new figures |
| «logg inn med ID-porten for å kontrollere og sende skattemeldingen» | The ID-porten login did not take or expired | Reload and press «Send inn skattemeldingen» again |

## Good to know

- **An ENK hand-off:** the link «Åpne skattemeldingen på skatteetaten.no» also
  stays on the filing under «Skattemeldinger for året», so the owner can open
  it later.
- **A company with a revisor:** the box says «Revisoren må bekrefte
  næringsspesifikasjonen i Skatteetatens løsning etter at du har sendt.» The
  revisor confirms in Skatteetaten's own viewer («Åpne hos Skatteetaten» on
  the filing), and Skatteetaten processes the return only after that.
- Real estate and shares are not included at book value; register their tax
  formue values under «Verdipapirer og formue» before sending (for an AS,
  changes cannot be submitted on skatteetaten.no):
  [What the tax return from Myntos leaves out](https://myntos.no/llms/help/tax-return/what-the-tax-return-leaves-out.md).
- If the previous year was filed outside Myntos, open «Fjorårets verdier,
  underskudd og midlertidige forskjeller» on `/skattemelding/` to import last
  year's næringsspesifikasjon / skattemelding XML or ZIP («Importer fjorårets
  XML/ZIP»), fetch last year's return from Skatteetaten («Hent fjoråret fra
  Skatteetaten»), or enter fremførbart underskudd, inngående egenkapital, and
  midlertidige forskjeller directly before checking.
- Paying the tax is separate, after Skatteetaten's tax settlement.
- **Direct Altinn filing vs. automatic unattended filing:** Myntos builds,
  validates, and submits the tax return and næringsspesifikasjon directly to
  Skatteetaten through Altinn from `/skattemelding/` (you do not need to copy
  figures manually into Altinn). However, Skatteetaten's rules require personal
  ID-porten confirmation for final tax-return submission, so Myntos cannot file
  automatically in the background without your approval.

## Related

- [File what an AI asks you to file](https://myntos.no/llms/help/ai/file-what-an-ai-asks-you-to-file.md)
- An agent with a key can review the return and ask the person to send it:
  [myntos-skattemelding](https://myntos.no/llms/skills/myntos-skattemelding.md)
