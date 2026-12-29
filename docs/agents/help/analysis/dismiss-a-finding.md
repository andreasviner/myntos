---
title: Dismiss a finding
description: How a person marks something the checks found on the «Analyse» page in Myntos as «Dette er riktig», under «Verdt en titt» or in a «KI-revisor» report, sees what has been dismissed under «Dere har sagt at dette er riktig (…)», and brings it back with «Angre». Use when someone asks how to remove a finding that is actually right, leave a note on why, or undo it.
pages: /analyse/
skill: myntos-analyse
---

# Dismiss a finding

The checks may point at something that is right, for example a small cash
purchase whose receipt is in a binder. Anyone who may write in the books can
say so with «Dette er riktig». It is then left out of «Verdt en titt» and of
later KI-revisor reviews. Nothing in the books is changed.

## They might ask

- «Hvordan fjerner jeg et funn som egentlig er riktig?»
- «Hva gjør knappen «Dette er riktig»?»
- «Hvor finner jeg funnene vi har avvist?»
- «Kan jeg angre?»

## Before they start

A role that may write in the books («Eier», «Administrator», «Regnskapsfører»
or «Medlem»). «Leser» and «Revisor» see the findings but not the buttons. They
should be sure it is right: a dismissed finding does not come back by itself.

## Steps

### Under «Verdt en titt»

1. Open «Analyse» (`https://myntos.no/analyse/`) and choose the period.
2. Press «Dette er riktig» on the item. It says «Markert som riktig.», with
   «Angre» beside it. There is no note here.

A document KI is not sure of has other buttons
([Correct what KI read from a document](https://myntos.no/llms/help/analysis/correct-what-ki-read-from-a-document.md)).

### In a KI-revisor report

1. Open the report under «Ferdige rapporter» on «Analyse».
2. Press «Dette er riktig» on the finding.
3. Write why if they like, for example «kvittering i perm», up to 400
   characters. Press «Lagre», or «Avbryt» to leave it open.
4. The finding moves to «Dere har sagt at dette er riktig (…)» at the bottom
   of the findings.

### Bring it back

Open a KI-revisor report, unfold «Dere har sagt at dette er riktig (…)» and
press «Angre». The finding returns to its place, and the checks look for it
again.

## Good to know

- The two lists share it: what is dismissed one place is dismissed in the
  other.
- Colleagues with access to the company see what was dismissed, and the note.
- A new review after a dismissal is a new review, not the stored one, since
  the findings it starts from have changed.
- «Slett KI-analysene» also deletes what has been marked as right, so those
  findings can come back.

## Related

- [Run the KI-revisor review of a period](https://myntos.no/llms/help/analysis/run-the-ki-revisor.md)
- [See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- An agent with a key can dismiss and undo through the API:
  [myntos-analyse](https://myntos.no/llms/skills/myntos-analyse.md)
