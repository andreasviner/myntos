---
title: Post, cancel or reverse an accrual schedule
description: How a person posts due monthly accrual installments, cancels remaining unposted months, or reverses posted accrual vouchers on the Periodisering page in Myntos. Use when someone asks how to book due periodisering entries, stop remaining months after cancelling a contract, or undo a periodisering posted by mistake.
pages: /periodisering/
skill: myntos-periodisering
---

# Post, cancel or reverse an accrual schedule

After an accrual schedule (periodiseringsplan) is created, you post monthly installments as they become due, stop future unposted months if an agreement ends early, or reverse already-posted vouchers with a written reason if something was entered by mistake. Posted vouchers are never edited or deleted (bokføringsloven).

## They might ask

- «Hvordan bokfører jeg forfalte periodiseringer i Myntos?»
- «Hvordan avbryter jeg en periodiseringsplan når vi sier opp avtalen?»
- «Hvordan reverserer eller tilbakefører jeg en periodisering som ble feil?»
- "How do I post or undo an accrual in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to post, cancel or reverse. A «Leser» can inspect schedules and follow links to posted vouchers.
- The financial year of any installment being posted or reversed must be open.

## Steps

### Post due or individual installments

1. Open «Periodisering» (`https://myntos.no/periodisering/`) and scroll to «Periodiseringsplaner». Filter by «Alle», «Aktive», «Fullførte», «Avbrutte» or «Reverserte» if needed.
2. To post every due month on a schedule at once, click «Bokfør forfalte (N)» on that schedule.
3. To post one specific month (for example an upcoming month or a single month after reopening a year), expand «Vis terminer (N)» and click «Bokfør» on that row.
4. Click any voucher number in the «Bilag» column or under «Omklassifiseringsbilag» to open the voucher in «Bilag».

### Cancel remaining unposted months

1. On an active schedule under «Periodiseringsplaner», click «Avbryt gjenværende».
2. Optionally type a reason under «Årsak til at gjenværende terminer avbrytes (valgfri)».
3. Click «Bekreft avbrytelse». Future unposted installments change to «Avbrutt»; already-posted vouchers remain untouched in the ledger.

### Reverse already-posted vouchers

1. To undo the entire schedule (every posted installment plus the initial reclassification voucher, and cancel remaining unposted months), click «Tilbakefør» on the schedule card. To undo a single posted month only, expand «Vis terminer (N)» and click «Tilbakefør termin» on that row.
2. Write a reason of at least 10 characters under «Begrunnelse for tilbakeføring (minst 10 tegn, bokføringsforskriften § 5-12)».
3. Click «Bekreft tilbakeføring». Myntos posts linked mirror reversal vouchers in each original voucher's period and year.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Regnskapsåret … er avsluttet» | One of the target installments or vouchers belongs to a closed year | Reopen the year under «Årsavslutning» if årsregnskapet is not adopted, or post/adjust only the open year's months |
| «Begrunnelsen må være minst 10 tegn.» | Bokføringsforskriften § 5-12 requires a documented reason for reversals | Write a short sentence explaining why the accrual is being reversed |
| «Ingen periodiseringsplaner funnet.» | No schedules match the selected filter | Click «Alle» to show schedules in every status, or create one under «Ny periodiseringsplan» |

## Good to know

- Accrual vouchers live in the `PERIOD` journal and cannot be reversed from «Bokfør»; always reverse them from «Periodisering» so the schedule status stays in sync with the general ledger.
- When reversing a whole schedule, all posted installments and the initial reclassification voucher are reversed together, returning both the balance account (1700/2970/2900) and the result account to a net impact of 0,00 kr.

## Related

- [Spread a cost or income over months (periodisering)](https://myntos.no/llms/help/opening-balance-and-year-end/spread-a-cost-or-income-over-months.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- [Reopen a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/reopen-a-financial-year.md)
- An agent with a key can do this through the API: [myntos-periodisering](https://myntos.no/llms/skills/myntos-periodisering.md)
