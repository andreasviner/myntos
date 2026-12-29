---
title: View and export the event log (hendelseslogg)
description: How a person in Myntos inspects the company's chronological event and audit log («Hendelseslogg» on /perioder/), filters by date range and category, and exports it as Norwegian Excel CSV. Use when someone asks who posted a voucher, who unlocked a period, or how to export an audit trail for an accountant or auditor.
pages: /perioder/
skill: myntos-perioder
---

# View and export the event log (hendelseslogg)

«Hendelseslogg» shows a single chronological timeline of what happened in the
company's books, who did it, and when: posted vouchers and reversals («Bilag»),
period locks and unlocks with their reasons («Periodelås»), financial year
closures and reopenings («Årsavslutning»), statutory filings («Innsending»),
and access changes («Tilgang»).

## They might ask

- «Hvor ser jeg hendelsesloggen for selskapet?»
- «Hvem førte bilaget eller låste opp måneden?»
- «Hvordan eksporterer jeg hendelsesloggen til revisor?»
- "Where do I find the audit log in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can read and export the event log.
Only an «Eier» or «Administrator» sees invitation entries under «Tilgang»
(members and viewers see company memberships and all accounting events).

## Steps

1. Open «Mer» in the top menu → «Periodelås og hendelseslogg» (or go straight
   to `https://myntos.no/perioder/#hendelseslogg`).
2. Scroll to «Hendelseslogg» (or click «Hendelseslogg» at the top right of the
   page).
3. To narrow the list, fill in «Fra dato», «Til dato», or choose a «Kategori»
   («Alle kategorier», «Bilag», «Periodelås», «Årsavslutning», «Innsending»,
   or «Tilgang»), then click «Filtrer». Click «Nullstill» to clear the filter.
4. Click «Last ned CSV» to download the filtered log as a semicolon-separated
   UTF-8 CSV file ready for Norwegian Excel.
5. If there are more than 50 events, move between pages with «Forrige» and
   «Neste» at the bottom of the card.

## Good to know

- Timestamps are shown in Norwegian local time (`Europe/Oslo`).
- If a voucher was posted through an AI agent or integration key, the «Utført
  av» column shows both the person and `via «nøkkelnavn»`.
- If a colleague later deletes their Myntos account, their name remains on the
  bookkeeping and period-lock events they performed so the company's audit
  trail stays intact.

## Related

- [Lock and unlock a month](https://myntos.no/llms/help/opening-balance-and-year-end/lock-and-unlock-a-month.md)
- [See who recorded a payment](https://myntos.no/llms/help/payments/see-who-recorded-a-payment.md)
- An agent with a key can read and export accounting events through the API:
  [myntos-perioder](https://myntos.no/llms/skills/myntos-perioder.md)
