---
title: Check claims and payments with Skatteetaten
description: How a person in Myntos checks open tax and VAT claims (krav), KID and bank account numbers, refunds (tilgodebeløp), and recent payments with Skatteetaten on the Meldinger og krav page. Use when someone asks what they owe Skatteetaten, where to find KID/kontonummer for MVA or forskuddsskatt, or why Krav og betalinger shows a pilot notice.
pages: /meldinger/
skill: myntos-meldinger
---

# Check claims and payments with Skatteetaten

«Krav og betalinger (Skatteetaten)» on the «Meldinger og krav» page shows the
company's live open claims, KID numbers, recipient account numbers, accrued
interest, refunds due back («Tilgodebeløp»), and payments registered by
Skatteetaten over the last 12 months.

## They might ask

- «Hvor ser jeg hva selskapet skylder Skatteetaten?»
- «Hvor finner jeg KID og kontonummer for mva eller forskuddsskatt?»
- «Kan jeg se om Skatteetaten har mottatt betalingen min?»
- «Hvorfor står det en merknad om pilotperiode under Krav og betalinger?»
- «Hvorfor står det at oversikten over krav ikke er fullstendig?»
- "Where do I check open tax claims and payments with Skatteetaten in Myntos?"

## Before they start

- Every accounting role in the company («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator», «Eier») can view this section.
- The company must have an approved Altinn 3 system user (systembruker) that
  includes «Krav og betalinger hos Skatteetaten», and must have filed at least
  once through Myntos:
  [Set up an Altinn system user (systembruker)](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md).

## Steps

1. Open «Mer» in the top menu → «Meldinger og krav» (or open
   `https://myntos.no/meldinger/`, or click «Meldinger og krav →» from
   «Frister»).
2. Scroll to «Krav og betalinger (Skatteetaten)».
3. Read the four summary cards at the top:
   - «Utestående»: total open claims (including any interest or fees), with a
     line below if part of it is overdue («Herav … forfalt»).
   - «Til gode»: refunds or credits Skatteetaten owes the company.
   - «Innbetalt i perioden»: total incoming payments Skatteetaten registered in
     the period.
   - «Netto saldo»: open claims minus credits, with the 12-month date range
     shown below.

   When Skatteetaten's answer is not complete, a notice above the cards says
   what is missing, a sum reads «Minst …», and a sum nobody can know reads
   «Ukjent».
4. Under «Åpne krav», check each row's due date («Forfall»), description
   («Hva»), «KID og konto», «Beløp», and «Status» («Åpent», «Forfalt»,
   «Delvis betalt», or «Betalt»). A claim with several due dates has one row for
   each. In an enkeltpersonforetak a row can say «Står på innehaveren eller en
   annen enn selskapet»: that claim is the owner's own.
5. Check «Tilgodebeløp» (shown when any refund exists) and «Betalinger» for
   recent incoming and outgoing payments.
6. Press «Oppdater krav og betalinger» to fetch fresh figures directly from
   Skatteetaten.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Selskapet har ikke en godkjent Altinn-systembruker med tilgang til «Krav og betalinger hos Skatteetaten» ennå.» | The company has no systembruker yet, or its older systembruker did not include this resource | Click «Sett opp Altinn-systembruker →» as an «Administrator» or «Eier» and approve a systembruker in Altinn |
| «Skatteetaten ga ikke tilgang til krav og betalinger for dette selskapet nå.» | During Skatteetaten's production pilot, lookups are restricted by Skatteetaten and require prior filing through Myntos | Check balances directly on skatteetaten.no until Skatteetaten opens the pilot to all companies |
| «Ingen åpne krav registrert hos Skatteetaten.» | Skatteetaten returned no open claims for this company | Nothing to pay right now; press «Oppdater krav og betalinger» later if a new return was just filed |
| «Skatteetaten har skjermet noen av kravene for dette selskapet, så oversikten er ikke fullstendig.» | Skatteetaten holds back one or more claims from accounting programs | Log in at skatteetaten.no to see every claim. The rows in Myntos are real, but there are more |
| «Skatteetaten svarte at deler av oversikten mangler akkurat nå.» or «Oversikten er ikke fullstendig, så vi vet ikke om selskapet har åpne krav.» | One of Skatteetaten's systems was down when Myntos asked | Press «Oppdater krav og betalinger» later. Until then, do not read it as nothing owed |
| «Klarte ikke å hente krav og betalinger fra Skatteetaten akkurat nå.» | Skatteetaten did not answer, or did not recognise the request | Try again later, or check on skatteetaten.no. It does not mean that nothing is owed |
| «Listen over betalinger er ikke fullstendig.» | The open claims were fetched, but not all the payments | Press «Oppdater krav og betalinger» later |

## Good to know

- Myntos never pays claims automatically and does not store a second copy of
  Skatteetaten's balance; figures are always fetched live for this company
  alone.
- With KI switched on, they can ask «Hvor mye skylder vi Skatteetaten?» or «Hva
  er KID-en for mva?» in the chat, which then fetches the same figures. The
  answer is saved in the conversation. The KI cannot fetch them for a company
  that uses its own KI model, or when the access in Altinn is missing.
- After paying from the bank, remember to record the payment in Myntos under
  «Bokfør» or match it under «Bankavstemming».

## Related

- [Read messages and receipts from Altinn](https://myntos.no/llms/help/overview/read-altinn-messages.md)
- [See your deadlines](https://myntos.no/llms/help/overview/see-your-deadlines.md)
- [Record the VAT payment or refund](https://myntos.no/llms/help/vat/record-the-vat-payment-or-refund.md)
- An agent with a key can read the same figures through the API:
  [myntos-meldinger](https://myntos.no/llms/skills/myntos-meldinger.md)
