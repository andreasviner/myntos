---
name: myntos-byraa
description: Manage Norwegian accounting bureau workflows (byråfunksjonalitet) for a company in Myntos: AML/KYC customer due diligence (hvitvaskingsloven), GRFS engagement letters (oppdragsavtale) with A4 PDF download, period and year-end quality-control checklists with starter templates, voucher review comments, and reading the company's mandatory 2FA policy. Use when an accountant, auditor, or client asks about hvitvaskingskontroll, oppdragsavtale, kvalitetskontroll-sjekklister, bilagskommentarer, or 2FA compliance status.
---

# Accounting Bureau Workspace (Byrå, hvitvasking og kvalitetskontroll)

Myntos provides built-in Norwegian bureau compliance tools aligned with
**hvitvaskingsloven §§ 9–18**, **regnskapsførerloven**, and **God
regnskapsføringsskikk (GRFS)**. Every endpoint below is strictly pinned to the
token's single `company_id` on `https://api.myntos.no`.

## When the person says

- «Registrer hvitvaskingskontroll / AML-sjekk for dette selskapet»
- «Lag en GRFS-oppdragsavtale og last ned PDF»
- «Start en kvalitetskontroll-sjekkliste for mva-termin, lønn, måned eller årsoppgjør»
- «Legg inn en kommentar på bilag … og avklar den når kvitteringen er mottatt»
- «Sjekk om selskapet har pålagt tofaktorautentisering (2FA-policy)»

## Scopes & permissions

- Most `GET` routes need key scope `read` and user permission `ledger:read`.
- Most `POST`, `PATCH`, and `DELETE` routes under `/byraa/` need key scope
  `write` (or `approval_scopes` containing `write`, which answers `202
  approval_pending` and waits on `/godkjenning/`) and user permission
  `ledger:write`.
- All AML/KYC routes under `/byraa/aml` require user permission
  `organization:manage` (owners and administrators only; regular members and
  viewers receive `403`).
- Changing the company's mandatory 2FA policy (`PUT` on `2fa-policy`) is
  **human-only** (rule 5: access & security management cannot be changed by any
  API key). Tell the person to update it on `https://myntos.no/byraa/#sikkerhet-2fa`.

## 1. AML / KYC (Hvitvaskingskontroll)

Norwegian accounting firms must document identity verification, beneficial
owners (*reelle rettighetshavere*), PEP/sanctions screening, purpose of the
business relationship, risk level (`lav`, `middels`, `hoy`), and next review
due date.

- Read current compliance status (`mangler`, `ufullstendig`, `utlopt`,
  `forhoyet`, or `godkjent`) and assessment history:
  `GET /api/v1/companies/{company_id}/byraa/aml`
- Record a new AML/KYC check (omitting `next_review_due` assigns 3 years for
  `lav`, 2 years for `middels`, 1 year for `hoy`; `pep_flagged: true` requires
  `pep_screened: true`):
  `POST /api/v1/companies/{company_id}/byraa/aml`
- Update an existing AML/KYC record:
  `PATCH /api/v1/companies/{company_id}/byraa/aml/{check_id}`
- Delete an incomplete AML/KYC draft (completed assessments must be retained for
  5 years under *hvitvaskingsloven* § 30 and return `422 invalid_byraa_data` if
  deletion is attempted before retention expires):
  `DELETE /api/v1/companies/{company_id}/byraa/aml/{check_id}`

## 2. GRFS Engagement Letters (Oppdragsavtaler)

Validates the accounting firm's 9-digit Norwegian organization number (Mod-11),
requires at least one service scope (`scope_bookkeeping`, `scope_vat`,
`scope_payroll`, `scope_year_end`, `scope_advisory`), and stores NOK fees with
exact øre precision (`"4500.00"`).

- List engagement letters:
  `GET /api/v1/companies/{company_id}/byraa/oppdragsavtaler`
- Create an engagement letter:
  `POST /api/v1/companies/{company_id}/byraa/oppdragsavtaler`
- Update scope, pricing, or signing status (`utkast`, `sendt`, `signert`,
  `avsluttet`; transitioning to `signert` stamps `signed_at`):
  `PATCH /api/v1/companies/{company_id}/byraa/oppdragsavtaler/{letter_id}`
- Delete an engagement letter:
  `DELETE /api/v1/companies/{company_id}/byraa/oppdragsavtaler/{letter_id}`
- Download the print-ready A4 Norwegian GRFS Oppdragsavtale PDF:
  `GET /api/v1/companies/{company_id}/byraa/oppdragsavtaler/{letter_id}/pdf`

## 3. Quality-Control Checklists (Kvalitetskontroll og sjekklister)

Includes 1-click Norwegian starter templates for `mva`, `lonn`, `maaned`, and
`arsoppgjor` (plus `egendefinert`). When every item in a checklist is completed,
its status automatically transitions to `ferdig`.

- List checklists (optional query filters `kind` and `period_label`) and starter
  template catalog:
  `GET /api/v1/companies/{company_id}/byraa/sjekklister`
- Create a checklist (set `use_template: true` for starter steps, or pass custom
  `items`):
  `POST /api/v1/companies/{company_id}/byraa/sjekklister`
- Update checklist metadata or status (`apen` / `ferdig`):
  `PATCH /api/v1/companies/{company_id}/byraa/sjekklister/{checklist_id}`
- Delete a checklist and all its items:
  `DELETE /api/v1/companies/{company_id}/byraa/sjekklister/{checklist_id}`
- Add a control item to an existing checklist:
  `POST /api/v1/companies/{company_id}/byraa/sjekklister/{checklist_id}/punkter`
- Toggle completion (`completed: true/false`) or edit item title/note:
  `PATCH /api/v1/companies/{company_id}/byraa/sjekklister/{checklist_id}/punkter/{item_id}`
- Delete a checklist item:
  `DELETE /api/v1/companies/{company_id}/byraa/sjekklister/{checklist_id}/punkter/{item_id}`

## 4. Voucher Review Comments (Bilagskommentarer)

Posted ledger vouchers are immutable under bokføringsloven. Bureau review notes
and client questions are stored alongside vouchers and can be marked resolved
when documentation arrives.

- List voucher comments (optional query params `transaction_pk` and
  `unresolved_only=true`):
  `GET /api/v1/companies/{company_id}/byraa/bilagskommentarer`
- Create a comment on a posted voucher belonging to `company_id`:
  `POST /api/v1/companies/{company_id}/byraa/bilagskommentarer`
- Edit comment body or resolve/reopen (`resolved: true/false`):
  `PATCH /api/v1/companies/{company_id}/byraa/bilagskommentarer/{comment_id}`
- Delete a voucher comment:
  `DELETE /api/v1/companies/{company_id}/byraa/bilagskommentarer/{comment_id}`

## 5. Mandatory 2FA Policy Compliance (Read-Only for Keys)

- Inspect the company's 2FA policy (`require_2fa_all`,
  `require_2fa_accountants`), the caller's compliance (`has_totp`,
  `has_passkey`, `is_bankid`), and aggregate member compliance counts:
  `GET /api/v1/companies/{company_id}/sikkerhet/2fa-policy`
- Updating the 2FA policy is closed to API keys. Direct an Administrator or
  Owner to `https://myntos.no/byraa/#sikkerhet-2fa`.
