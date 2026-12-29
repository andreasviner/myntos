---
title: Lock and unlock a month (periodelås)
description: How a regnskapsfører, administrator or owner in Myntos locks individual accounting months or every month up to a cutoff month («Periodelås og hendelseslogg»), and unlocks a locked month with a mandatory written reason. Use when someone wants to freeze closed months after MVA filing or bank reconciliation, or gets an error that a period is locked.
pages: /perioder/
skill: myntos-perioder
---

# Lock and unlock a month (periodelås)

Monthly period locking stops anyone from accidentally posting or reversing a
voucher dated inside a month you have already reconciled or reported for VAT.
Every lock and unlock is recorded permanently in the company's history and
event log.

## They might ask

- «Hvordan låser jeg en måned etter mva-terminen?»
- «Hvordan låser jeg alle måneder til og med februar?»
- «Hvordan låser jeg opp en låst periode?»
- «Hvorfor får jeg beskjed om at perioden er låst?»
- "How do I lock or unlock an accounting month in Myntos?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can read which months are locked
  and view the lock history.
- Only a «Regnskapsfører», «Administrator» or «Eier» can lock or unlock months.
- If the whole financial year is already closed under «Årsavslutning», monthly
  locks cannot be changed until the year is reopened.

## Steps

### Open Periodelås

1. Open «Mer» in the top menu → «Periodelås og hendelseslogg»
   (`https://myntos.no/perioder/`).
2. If the company has more than one financial year, pick the year in
   «Regnskapsår».

### Lock a single month

1. Find the month card under «Periodelås per måned».
2. Click «Lås måned».
3. The badge changes from «Åpen» to «Låst», and new vouchers or reversals dated
   in that month are blocked immediately.

### Lock all months up to a chosen month

1. In the card «Lås til og med måned», choose the cutoff month in «Til og med
   måned» (for example «Februar (02)» after filing 1. mva-termin).
2. Optionally write a short note in «Notat (valgfritt)».
3. Click «Lås til og med valgt måned». Every open month from January up to and
   including the chosen month is locked at once; months already locked are left
   untouched.

### Unlock a locked month

1. Find the locked month card and click «Lås opp».
2. Write why the period needs to be opened in «Begrunnelse for opplåsing
   (påkrevd)». A written reason is mandatory.
3. Click «Bekreft opplåsing». The month returns to «Åpen», and the reason is
   saved permanently under «Låse- og opplåsingshistorikk» and in
   «Hendelseslogg».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang her. Bare eier, administrator eller regnskapsfører kan låse eller låse opp måneder.» | Their role is «Medlem», «Leser» or «Revisor» | Ask a «Regnskapsfører», «Administrator» or «Eier» to lock or unlock the period |
| «Dette regnskapsåret er avsluttet under Årsavslutning.» | The whole financial year is closed | Reopen the year under «Årsavslutning» if an adjustment really belongs in that year |
| «perioden YYYY-MM er låst» when posting or reversing a voucher | That calendar month is currently locked | Unlock the month with a reason on `/perioder/`, post the entry or reversal, then lock the month again |
| «Skriv en begrunnelse før du låser opp perioden.» | The reason box was left blank | Write a real explanation for the audit log and click «Bekreft opplåsing» |

## Related

- [View and export the event log](https://myntos.no/llms/help/opening-balance-and-year-end/view-the-event-log.md)
- [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md)
- An agent with a key can manage period locks through the API:
  [myntos-perioder](https://myntos.no/llms/skills/myntos-perioder.md)
