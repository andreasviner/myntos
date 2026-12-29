---
title: Schedule shifts and plan consultancy capacity
description: How a person plans weekly Mon-Sun employee shifts with staffing cost totals, publishes draft rosters, approves shift swaps (vaktbytte), and plans consultancy project capacity with overbooking warnings on the Vaktplan og kapasitet page in Myntos.
pages: /vaktplan/
skill: myntos-vaktplan
---

# Schedule shifts and plan consultancy capacity

«Vaktplan og kapasitet» helps shift-based teams plan weekly Monday–Sunday
rosters with open shifts, staffing cost totals, and shift swap approvals, and
helps consultancy firms allocate employee hours across projects with automatic
overbooking warnings (> 100 % of normal weekly hours).

## They might ask

- «Hvordan lager jeg en vaktplan for uken og ser estimert bemanningskostnad?»
- «Hvordan legger jeg inn ledige vakter og publiserer vaktplanen?»
- «Hvordan behandler jeg forespørsler om vaktbytte?»
- «Hvordan ser jeg kapasitet og overbooking per konsulent og prosjekt?»

## Before they start

- Role «Medlem», «Regnskapsfører», «Administrator», or «Eier» to build and
  publish shifts, request swaps, and plan capacity. Approving or rejecting a
  shift swap request («Godkjenn bytte» / «Avslå») requires `ledger:close`
  («Regnskapsfører», «Administrator», or «Eier»). A «Leser» sees «Du har
  lesetilgang» and can view rosters, swaps, and capacity read-only.
- Register employees under «Lønn» (`/lonn/`) and projects under
  «Timer og prosjekter» (`/timer/`).

## Steps: build and publish a weekly shift roster

1. Open «Vaktplan og kapasitet» (`https://myntos.no/vaktplan/`).
2. Navigate weeks with «Forrige uke», «Denne uken», and «Neste uke». The top
   cards show «Planlagte timer (uke)», «Estimert bemanningskostnad», «Ledige
   vakter», and «Overbookede konsulentuker».
3. Under «Ny vakt», choose «Dato», «Ansatt (tom = ledig vakt)», «Rolle / vakt»,
   «Starttid», «Sluttid», «Pause (min)», optional «Estimert timekostnad (kr)»
   and «Avdeling / dimensjon», verify «Beregnet arbeidstid», and press
   «Legg til vakt».
4. When ready, press «Publiser utkast for uken» to move all draft shifts in the
   week to «Publisert».

## Steps: handle shift swap requests (vaktbytte)

1. Under «Forespørsler om vaktbytte», use «Registrer vaktbytte» to pick an
   assigned «Vakt», optional «Overtakende ansatt (valgfritt)», and
   «Begrunnelse (valgfritt)», then press «Send bytteforespørsel».
2. For any pending request («Venter»), a «Regnskapsfører», «Administrator», or
   «Eier» (`ledger:close`) presses «Godkjenn bytte» to atomically reassign the
   shift to the replacement employee and restore status to «Publisert», or
   presses «Avslå» to keep the original assignment.

## Steps: plan consultancy project capacity

1. Under «Kapasitetsplanlegging (konsulenter)», inspect the 4-week utilization
   grid comparing allocated hours against each employee's normal weekly
   capacity. Weeks above 100 % display an «Overbooket» badge.
2. Fill in «Alloker konsulenttimer til prosjekt» («Ansatt», «Prosjekt»,
   «Uke (mandag)», «Allokerte timer», optional «Merknad (valgfritt)») and press
   «Lagre allokering». Press «×» on any project chip to remove an allocation.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» | Their role is «Leser» | Ask an «Administrator» or «Eier» for «Medlem» or higher |
| «Godkjenn bytte» / «Avslå» buttons are not shown on pending swaps | Approving or rejecting shift swaps requires `ledger:close` | Ask a «Regnskapsfører», «Administrator», or «Eier» to handle the swap request |
| «Ingen aktive ansatte registrert ennå» | No employees exist in payroll yet | Create employees under «Lønn» (`/lonn/`) first |

## Related

- An agent with a key can manage shifts and capacity via
  [myntos-vaktplan](https://myntos.no/llms/skills/myntos-vaktplan.md)
