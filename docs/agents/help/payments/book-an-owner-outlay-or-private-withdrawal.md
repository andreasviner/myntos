---
title: Book an owner outlay, private withdrawal, or private deposit (AS vs. ENK)
description: How to book business expenses paid privately by the owner (2910/2915 in AS, 2060/2050 in ENK), private withdrawals (2060 in ENK), and private capital deposits in Myntos, and why AS owners cannot take informal private withdrawals. Use when someone asks how to book privat utlegg, privatuttak, or privat innskudd.
pages: /kontantstrom/ /manuelt-bilag/ /mva-justeringer/
skill: myntos-kontantstrom
---

# Book an owner outlay, private withdrawal, or private deposit (AS vs. ENK)

Owners often pay a business receipt with their personal bank card or move money
between personal and business accounts. How you book it in Myntos depends
fundamentally on whether the company is an **ENK** (owner and business share
the same equity) or an **AS** (separate legal entity with strict shareholder
loan rules under aksjeloven § 8-7).

## They might ask

- «Hvordan bokfører jeg at jeg la ut privat for bedriften?»
- «Hvordan fører jeg privatuttak eller privat innskudd i et ENK?»
- «Hva gjør jeg hvis jeg betalte noe privat med bedriftskortet i et AS?»
- «Hvilken konto bruker jeg for gjeld til eier / ansatt ved privat utlegg?»
- "How do I book an owner outlay or private withdrawal in Myntos?"

## Before they start

- **ENK:** Transfers between your personal bank account and business bank
  account are never income or expenses; they go directly against equity
  (`2060 Privatkonto` / `2050 Annen egenkapital`, or `2055` if migrated from
  another chart of accounts and active on `/kontoplan/`).
- **AS:** You cannot withdraw money freely as «privatuttak» (Myntos hides and
  refuses «Uttak til eier» for AS and other separate legal entities). Payouts
  to an AS owner must be **salary** (`/lonn/`), **dividend** (`/laan/#utbytte`),
  or **reimbursement of documented outlays** (`2910` Gjeld til ansatte / `2915`
  Kortsiktig gjeld til eiere og styremedlemmer; note `2930` is `Skyldig lønn`
  for payroll, not outlays). Informal withdrawals from an AS are treated as
  taxable shareholder loans (skatteloven § 10-11).

## Steps

### 1. Owner paid a business expense privately (AS or ENK)

- **From Innboks (`/innkommende/`):** Open the forwarded e-mail receipt or
  uploaded PDF, choose **Betalt privat (eier eller ansatt)** under **Hvordan
  skal den bokføres?**, pick **Eier** or **Ansatt** under **Betalt privat av**
  (plus optional **Navn (valgfritt)**), and press **Bokfør som privat utlegg**.
  Myntos automatically credits `2060 Privatkonto` on ENK (or `2910` for an
  employee) and `2915 Kortsiktig gjeld til aksjonær` / `2910 Gjeld til ansatte`
  on an AS, and archives the receipt on the posted voucher in `MANUELT`.
- **In an AS (with reimbursement):**
  1. Either submit the receipt on «Reise og kjørebok» (`/reise/`) if you are on
     payroll, OR book it via «Bokfør» (`/kontantstrom/`) / «Manuelt bilag»
     (`/manuelt-bilag/`): Debit the expense account (plus any deductible input
     VAT) / Credit **`2915` Kortsiktig gjeld til eiere og styremedlemmer** (or
     `2910` Gjeld til ansatte / `2255` Gjeld til eiere).
  2. When the AS transfers the exact amount from bank (`1920`) back to your
     personal account, book Debit `2915` (or `2910`) / Credit `1920` (no VAT).
- **In an ENK:**
  1. Book the receipt on «Bokfør» (`/kontantstrom/`) or «Manuelt bilag»
     (`/manuelt-bilag/`): Debit the expense account (plus deductible VAT if
     VAT-registered) / Credit **`2060` Privatkonto** (or **`2050` Annen
     egenkapital**; companies that added `2055` on `/kontoplan/` may use `2055`).
  2. Attach the original receipt so the business deduction and VAT are
     documented.

### 2. Private withdrawal or deposit in an ENK

1. Open «Bokfør» (`https://myntos.no/kontantstrom/`).
2. For money transferred **from** the ENK bank account to your personal account:
   choose «Uttak til eier», which books Debit **`2060` Privatkonto** / Credit
   `1920 Bankinnskudd` (0 % VAT).
3. For personal money deposited **into** the ENK bank account: choose «Innskudd
   fra eier», which books Debit `1920 Bankinnskudd` / Credit **`2050` Annen
   egenkapital** (or `2060 Privatkonto`, 0 % VAT).
4. If you take **goods or services** out of the business for private use (for
   example inventory or private use of a company asset where VAT was deducted),
   calculate withdrawal VAT under «Mva-justeringer» (`/mva-justeringer/`, or
   «Private uttak» on `/private-uttak/` for farms with landbruk enabled).

### 3. Accidental private purchase on an AS company card

1. Do **not** expense the private purchase on a `6xxx`/`7xxx` account and do
   **not** claim VAT.
2. Book the card transaction as Debit **`1570` Andre kortsiktige fordringer** (or
   **`2915` Kortsiktig gjeld til eiere og styremedlemmer** if offsetting an
   existing credit balance; do not use `1579`, which is `Krav på refusjon fra
   NAV`) / Credit `1920` (0 % VAT).
3. Pay the exact amount back immediately from your personal bank account to the
   AS bank account and book Debit `1920` / Credit the same clearing account so
   the balance returns to `0,00 kr`.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Account `2060` shows a large debit balance at year-end in an ENK | Normal: `2060` accumulates all private withdrawals during the year | `2060` is closed automatically against `2050 Annen egenkapital` when you run «Årsavslutning» (`/arsavslutning/`) |
| Owner left a positive receivable (company owed by owner) on `1570`/`2915` in an AS | An unpaid debt from a personal shareholder to an AS triggers dividend taxation as a shareholder loan | Repay the exact amount back to the AS bank account promptly (or settle it against an approved salary/expense reimbursement) |

## Good to know

- Private withdrawals in an ENK (`2060`) never reduce your taxable profit; you
  are taxed on the ENK's net profit regardless of how much cash you move to your
  personal account.
- Keep separate personal and business bank accounts even in an ENK so bank
  reconciliation on `/bank/` stays fast and clean.

## Related

- [Record private use (uttak)](https://myntos.no/llms/help/vat/record-private-use-uttak.md)
- [Record an employee expense outlay (utlegg)](https://myntos.no/llms/help/travel/record-an-employee-expense-outlay-utlegg.md)
- [Record and pay out AS dividends](https://myntos.no/llms/help/opening-balance-and-year-end/record-and-pay-as-dividends.md)
- An agent with a key can book payments through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
