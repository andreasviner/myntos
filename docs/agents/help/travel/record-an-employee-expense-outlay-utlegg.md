---
title: Record an employee expense outlay (utlegg) with receipt
description: How a person creates an Utleggsrapport for documented employee out-of-pocket expenses (utlegg), chooses the right expense account and VAT code, attaches the receipt photo or PDF, and books reimbursement on the Reise og kjørebok page in Myntos. Use when someone asks how to register ansattutlegg or reimburse an employee receipt.
pages: /reise/
skill: myntos-reise
---

# Record an employee expense outlay (utlegg) with receipt

When an employee pays a company expense with their personal card, such as a train ticket, hotel stay, office supplies, or client lunch, record it as an **utleggsrapport** on «Reise og kjørebok». Booking it posts the expense and eligible input VAT immediately and records the liability on `2910 Gjeld til ansatte` until paid back.

## They might ask

- «Hvordan registrerer jeg et utlegg som en ansatt har lagt ut privat?»
- «Hvilken mva-kode bruker jeg på hotell, fly og mat på utlegg?»
- «Hvor laster jeg opp kvitteringen til et utlegg?»
- "How do I reimburse an employee for an out-of-pocket receipt in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- Keep the original receipt (PDF or photo). Under bokføringsforskriften § 5-1, an expense outlay without a receipt cannot carry VAT deduction.

## Steps

1. Open «Mer» → «Reise og kjørebok» (`https://myntos.no/reise/`) on the «Reiseregning og utlegg» tab.
2. Under «Ny reiseregning eller utleggsrapport», select «Utleggsrapport (kvitteringsutlegg)».
3. Enter the employee's name, link «Koblet til ansatt i lønn (valgfritt)» if you want it reimbursed through payroll, and give the report a clear title and purpose.
4. Under «Linjer», add each receipt line («+ Legg til linje»):
   - «Beskrivelse» and «Bruttobeløp (kr)» (the total paid including VAT).
   - «Konto» (`7140` non-reportable travel, `7160` meals/lodging, `7130` travel costs, etc.).
   - «Mva-kode»: `1` (25 % general purchases), `13` (12 % hotel/passenger transport), or `0` (food/beverages/tolls, which give no VAT deduction, or if the company is not VAT-registered).
5. Click «Lagre utkast».
6. In «Reiseregninger og utlegg» below, click «Godkjenn», then «Bokfør», pick «Bokføringsdato», and click «Bekreft bokføring».
7. Click «Last opp kvittering» on the booked row to archive the PDF or photo directly on the voucher.

## Good to know

- Restaurant and catering meals (**servering**) never give input VAT deduction in Norway (mval § 8-3), even for VAT-registered companies. Always use VAT code `0` on food/restaurant receipts.
- Hotel rooms and public passenger transport (train, bus, domestic flights) carry **12 % VAT** (code `13`), which is deductible for VAT-registered companies when documented on the receipt.

## Related

- [Record travel claims and expenses](https://myntos.no/llms/help/travel/record-travel-and-expenses.md)
- [Approve and pay a travel claim](https://myntos.no/llms/help/travel/approve-and-pay-a-travel-claim.md)
- [Book overtime meals and representation](https://myntos.no/llms/help/payments/book-overtime-meals-and-representation.md)
