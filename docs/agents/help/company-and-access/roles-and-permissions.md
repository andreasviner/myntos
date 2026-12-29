---
title: Roles and what each may do
description: The roles a person can hold in a company in Myntos (Ansatt, Tilbud og ordre, Salg og faktura, Revisor, Leser, Medlem, Regnskapsfører, Administrator, Eier), what each may do, and the rules about owners. Use when someone asks which role to give a colleague, salesperson, accountant or auditor, why they cannot see a button, or what their own role allows.
pages: /organisasjon/
skill: myntos-selskap
---

# Roles and what each may do

Every person with access to a company holds a role in that company. The role
decides what they see and can do: a button the role does not allow is simply
not shown, so a missing button is usually a role, not a fault. A role belongs
to one company: the same person can be «Eier» of their own books and «Revisor»,
«Tilbud og ordre», or «Leser» in another company.

## They might ask

- «Hvilken rolle bør regnskapsføreren min ha?»
- «Hvilken rolle bør revisor ha?»
- «Kan jeg legge til noen som bare kan lage tilbud og ordrebekreftelse?»
- «Hva er forskjellen på Medlem og Administrator i Myntos?»
- «Hvorfor ser jeg ikke knappen?»
- "What can a Revisor, Leser, or Quotes & orders user do in Myntos?"

## The roles

| Role | As the invitation form describes it | May do |
| --- | --- | --- |
| «Ansatt» | «Ansatt: kun timelister og ansattportal (intet innsyn i regnskap eller regnskaps-KI)» | Self-scoped employee role for `timelister.myntos.no` and `ansatt.myntos.no` (own hours, payslips, shifts, leave, and expenses). Zero access to company books or colleagues |
| «Tilbud og ordre» | «Tilbud og ordre: kun lage og sende tilbud og ordrebekreftelser, kunder og produkter (intet innsyn i regnskap eller faktura)» | Pre-sales role restricted to `/tilbud/`, customers (never suppliers), and read-only products (without cost prices). Can draft, edit, send, download PDFs, and share quotes and order confirmations, but cannot convert them to invoices or access accounting, invoices, bank, payroll, or company settings |
| «Salg og faktura» | «Salg og faktura: lage og sende fakturaer, kreditnotaer, purringer, faste fakturaer, tilbud, kunder og produkter (intet innsyn i regnskapet)» | Zero-books sales and invoicing role restricted to `/faktura/`, `/massefakturering/`, `/tilbud/`, customers (never suppliers), and products (without cost prices). Can convert quotes to draft invoices, issue invoices, send EHF/PDF/email/share links, issue credit notes and reminders, and manage recurring invoices, but cannot register bank payments, write off bad debt, or access vouchers, bank, suppliers, payroll, filings, or company settings |
| «Revisor» | «Revisor: kan lese regnskapet (inkl. lønn og sykefravær), eksportere SAF-T og se hendelsesloggen» | Dedicated read-only auditor role. Read everything in the books, including payroll and sick leave: vouchers, bilag, reports, statutory specifications, SAF-T export, complete archive export, period locks, filings, deadlines, member list and the event log («Hendelseslogg»). Cannot post, edit, approve, manage company or members, view pending invitations or create AI agent keys |
| «Leser» | «Leser: ser regnskapet, inkludert lønn og sykefravær, kan ikke føre» | Read everything: the books, payroll and sick leave, the invoices, the company page and its member list. Cannot register or change anything, but may create a read-only AI agent key when keys are enabled on the company. Suits a board member or stakeholder who only wants to look |
| «Medlem» | «Medlem: kan føre bilag» | Everything a Leser may, and keep the books: register payments and bilag, make and issue invoices, add customers and suppliers, work with bank statements, prepare the VAT return. Suits a bookkeeper |
| «Regnskapsfører» | «Regnskapsfører: full regnskapstilgang inkl. kontoplan og årsavslutning (kan ikke styre selskap eller medlemmer)» | Everything a Medlem may, plus the chart of accounts (kontoplan), dimensions, and closing or reopening financial years and periods. Suits an external accountant or firm who should handle bookkeeping, payroll, and year-end closing without changing company settings, integrations, billing, or member access |
| «Administrator» | «Administrator: kan også styre selskaper og medlemmer» | Everything a Regnskapsfører may, and decide about the company: its details, bank accounts and VAT registration, confirming it with ID-porten, fetching it from Enhetsregisteret, the VAT period settings, third-party connections, outbound webhooks, the company's KI switch, and what the company shares with Myntos; and decide about access: invite, change roles, remove members, handle pending invitations |
| «Eier» | «Eier: kan alt, inkludert abonnement» | Everything an Administrator may, plus owner-only actions: managing the subscription (`billing:manage`), deleting a company (`organization:delete`), managing server integration keys (`integration:manage`), and appointing, changing, or removing another «Eier» |

The person's own role is on the company page under «Selskapet», as «Din
rolle».

## Rules worth knowing

- **There is always at least one «Eier».** The last one cannot be demoted or
  removed, and cannot give up their own access, until someone else is made
  «Eier».
- **An «Administrator» cannot touch an «Eier».** They cannot invite one,
  promote anyone to one, or change or remove one.
- **Anyone can give up their own access**, whatever their role:
  [Give up your access](https://myntos.no/llms/help/company-and-access/give-up-your-access.md).
- **Sending to Skatteetaten** also needs the person's own ID-porten login and
  rights in Altinn, whatever their role in Myntos.
- **An AI agent never does more than its person.** A key someone makes for
  their AI acts with that person's role, and loses whatever the role loses:
  [Invite an AI](https://myntos.no/llms/help/ai/invite-an-ai.md).

## Related

- [Change someone's role](https://myntos.no/llms/help/company-and-access/change-someones-role.md)
- [Invite a colleague](https://myntos.no/llms/help/company-and-access/invite-a-colleague.md)
- [Remove a member](https://myntos.no/llms/help/company-and-access/remove-a-member.md)
- An agent with a key reads its person's role and permissions through the
  API: [myntos-selskap](https://myntos.no/llms/skills/myntos-selskap.md)
