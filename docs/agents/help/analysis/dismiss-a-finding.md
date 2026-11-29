---
title: Dismiss a finding from KI-revisor
description: How a person marks a finding from «KI-revisor» on the «Analyse» page as «Dette er riktig» (with an optional note), sees dismissed findings under «Avvist (…)», and brings one back with «Angre». Use when someone asks how to silence a false positive from KI-revisor, add an explanation note to a finding, or undo a dismissal.
pages: /analyse/
skill: myntos-analyse
---

# Dismiss a finding from KI-revisor

When **«KI-revisor»** flags something that is actually right in the books (for
example a small cash purchase whose paper receipt is filed in a binder, or a
legitimate business purchase that looks private), anyone with write access can
mark it as **«Dette er riktig»**. Dismissing a finding moves it to the
collapsed **«Avvist (…)»** list and excludes it from future KI-revisor runs so
it is not raised or paid for again. Nothing in the books is changed.

## They might ask

- «Hvordan fjerner jeg et funn fra KI-revisor som egentlig er riktig?»
- «Hva gjør knappen «Dette er riktig» på KI-revisor?»
- «Hvor finner jeg avviste funn?»
- «Kan jeg angre at jeg avviste et funn?»

## Before they start

- A finished **«KI-revisor»** report is open under «Tidligere analyser» on
  «Analyse» (`https://myntos.no/analyse/`).
- To dismiss or undo a dismissal: a role that may write in the books («Eier»,
  «Administrator» or «Medlem»). A person with «Leser» can view «Avvist (…)»
  but does not see the «Dette er riktig» or «Angre» buttons.

## Steps

### Mark a finding as right

1. Open the «KI-revisor» report under **«Tidligere analyser»** on «Analyse»
   (`https://myntos.no/analyse/`).
2. Find the item under «Viktig», «Se på» or «Trolig i orden (…)».
3. Press **«Dette er riktig»** on that finding.
4. Optionally type a short note in the text field (for example «Kvittering i
   perm»), up to 400 characters.
5. Press **«Bekreft»** (or **«Avbryt»** to leave the finding open).
6. The finding moves immediately into the collapsed **«Avvist (…)»** section at
   the bottom of the report.

### See or undo a dismissal

1. At the bottom of any open «KI-revisor» report, expand **«Avvist (…)»**.
2. Each dismissed item shows its title, any note saved with it («Merknad: …»)
   and clickable voucher links under «Bilag:».
3. To bring the finding back, press **«Angre»** beside it.
   - On the report that originally found it, the item immediately returns to
     its severity group.
   - The next time «KI-revisor» runs for that period, the check includes the
     item again.

## Good to know

- Dismissing a finding stores only the finding key, your optional note, who
  dismissed it and when, per company in Myntos's EEA database. It never edits,
  reverses or deletes any voucher.
- Future «KI-revisor» runs skip dismissed findings before calling the model, so
  dismissing a finding also changes the review input and lets a new run
  reflect your decision (without spending model tokens on the dismissed item).
- If a colleague looks at the same report, they see the dismissal and the note
  under «Avvist (…)» as well.

## Related

- [Run the KI-revisor review of a period](https://myntos.no/llms/help/analysis/run-the-ki-revisor.md)
- [Run a deep KI analysis of a period](https://myntos.no/llms/help/analysis/run-a-deep-ki-analysis.md)
- [See how the business is going, month by month](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- An agent with a key can dismiss and undo findings through the API:
  [myntos-analyse](https://myntos.no/llms/skills/myntos-analyse.md)
