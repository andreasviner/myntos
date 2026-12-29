---
title: Manage HR contracts, onboarding, certificates, and equipment
description: How a person maintains employee personnel files (personalmapper), generates post-July-2024 arbeidsmiljøloven § 14-6 employment contract PDFs, runs onboarding and offboarding checklists, tracks expiring certificates, and records handed-out equipment on the HR og personal page in Myntos. Use when someone asks about personalmappe, arbeidsavtale, onboarding, offboarding, sertifikater, or utstyrsregister in Myntos.
pages: /hr/
skill: myntos-hr
---

# Manage HR contracts, onboarding, certificates, and equipment

The «HR og personal» page (`/hr/`) gathers employee personnel files, generates
Norwegian employment contracts complying with the post-July-2024 requirements
of arbeidsmiljøloven § 14-6 as signature-ready PDFs, provides 1-click Norwegian
onboarding and offboarding checklists, tracks expiring certificates, and logs
company equipment handed out to staff.

## They might ask

- «Hvordan lager jeg en arbeidsavtale etter arbeidsmiljøloven § 14-6 som PDF?»
- «Hvor legger jeg inn pårørende, avdeling og oppsigelsestid på en ansatt?»
- «Hvordan bruker jeg standard onboarding- eller offboarding-sjekkliste i Myntos?»
- «Hvor får jeg varsel om utløpende HMS-kurs, truckførerbevis eller førerkort?»
- «Hvordan registrerer jeg utlevert PC og mobiltelefon, og markerer det som innlevert?»
- "How do I manage HR files and Norwegian employment contracts in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to create or update HR
  records. «Leser» and «Revisor» can view HR data and download contract PDFs.
- Employees must first be created under «Lønn» (`https://myntos.no/lonn/`).

## Steps

### Update an employee's personnel file

1. Open «HR og personal» (`https://myntos.no/hr/`).
2. Under «Personalmapper», click «Endre personalmappe» on the employee's row.
3. Fill in «Stillingstittel», «Avdeling», «Nærmeste leder», «Pårørende (navn)»,
   «Pårørende (telefon)», «Relasjon», optional «Prøvetid utløper (valgfritt)»,
   «Oppsigelsestid (måneder)», and «Notater (valgfritt)».
4. Click «Lagre personalmappe».

### Create a Norwegian employment contract (§ 14-6) and download PDF

1. Scroll to «Arbeidsavtaler (arbeidsmiljøloven § 14-6)» and click «Ny arbeidsavtale».
2. Choose «Ansatt» and «Avtaletype» (`Fast ansettelse`, `Midlertidig ansettelse`,
   `Ekstrahjelp / deltid`, `Tilkallingsvikar`, or `Styreverv`), and fill in
   «Stillingstittel», «Tiltredelsesdato», «Sluttdato (påkrevd ved midlertidig)»,
   «Arbeidssted», «Ukentlig arbeidstid (timer)», «Månedslønn (kr, valgfritt)» or
   «Timelønn (kr, valgfritt)», «Prøvetid (måneder, maks 6)», «Oppsigelsestid
   (måneder)», and optional «Tariffavtale (valgfritt)».
3. Click «Opprett arbeidsavtale».
4. On the contract row, click «Last ned PDF» to download the A4 employment
   contract with all mandatory arbeidsmiljøloven § 14-6 clauses.
5. Track signing status using «Send til signering», «Marker signert», and
   «Avslutt». Unsigned drafts («Utkast») can be removed with «Slett».

### Run onboarding or offboarding checklists

1. Scroll to «Onboarding og offboarding».
2. Pick «Ansatt», «Fase» (`Onboarding (nyansatt)` or `Offboarding (avslutning)`),
   and «Referansedato (tiltredelse / siste dag)».
3. Click «Bruk norsk standardmal» to insert the standard Norwegian checklist
   items automatically with calculated due dates, or add custom tasks under
   «Legg til sjekklistepunkt» with «Oppgave», «Frist (valgfritt)», and «Legg til
   oppgave».
4. Tick the checkbox in the «Fullført» column as each task is completed.

### Track expiring certificates and equipment

1. Under «Kurs og sertifikater», click «Registrer sertifikat», fill in
   «Ansatt», «Kurs / sertifikat», optional «Utsteder (valgfritt)», «Utstedt dato
   (valgfritt)», «Utløpsdato (valgfritt)», and «Sertifikatnummer (valgfritt)»,
   then click «Lagre sertifikat». Tick «Vis kun utløpte og utløpende innen 60
   dager» to focus on renewals.
2. Under «Utstyrsregister», click «Registrer utstyr», fill in «Ansatt»,
   «Utstyr», «Serienummer (valgfritt)», «Utlevert dato», and «Verdi (kr,
   valgfritt)», then click «Lagre utstyr». When an employee hands equipment
   back, click «Registrer innlevert» on the row and confirm the return date.
   Tick «Vis kun ikke-innlevert utstyr» to review open handovers.

## Good to know

- Under arbeidsmiljøloven § 15-6 (effective July 2024), probation on a
  fixed-term contract («Midlertidig ansettelse») cannot exceed 6 months or half
  the duration of the contract; Myntos validates this automatically.
- Employee fødselsnummer is never printed on generated employment contract PDFs.
- Signed contracts («Signert») cannot be deleted so employment documentation
  stays intact; use «Avslutt» when the contract ends.

## Related

- [Set up payroll, employees, tax cards and employments](https://myntos.no/llms/help/payroll/set-up-payroll-and-employees.md)
- [Manage vacation balances, absences, and sick-leave follow-ups](https://myntos.no/llms/help/payroll/manage-vacation-and-absence.md)
- An agent with a key can manage HR records via the API:
  [myntos-hr](https://myntos.no/llms/skills/myntos-hr.md)
