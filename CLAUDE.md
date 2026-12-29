# Working on Myntos

Myntos is a Norwegian accounting program: FastAPI + SQLAlchemy (async) behind a
prerendered Astro site, filing to Skatteetaten through Altinn. Norwegian
bokkeeping law is a hard constraint, not a feature area.

**Mandatory before you start coding:** Always read this file and every relevant `.md` doc in the table below (plus `PRODUCT.md` and `DESIGN.md` for UI changes) *before* editing any code, and update the affected docs in the same change. The docs are small and split by subject on purpose: a rule that has moved out of the file that states it is worse than no file. Every one of them exists because something went wrong once, and the paragraph explaining why is the part worth keeping.

## Where the rules live

| Doc | Read it before |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Anything structural. Tenancy model, the two auth planes, deployment, the data-model constraints that are legal rather than technical |
| [docs/company-isolation.md](docs/company-isolation.md) | **Any code that touches a company id, on either side.** One account holds many companies; the walls that keep them apart are built twice, differently, and the second one is easy to breach by accident |
| [docs/register-access.md](docs/register-access.md) | Anything that joins Enhetsregisteret's board list to the member list, or that touches the ID-porten identity link. The join has no key: it is a name match, and the mark has to say how much the match is worth |
| [docs/agents-and-api.md](docs/agents-and-api.md) | **Any new route, page or feature.** Every feature is a public API feature and ships with a skill for agents and help articles for an AI helping a person; keys, what a key may never do, what waits for the person's approval, and why a pasted key must die on first use |
| [docs/agents/README.md](docs/agents/README.md) | **Writing or changing a skill or a help article**, which every route and every page change needs. The two halves of what agents read, the areas and their order, the exact shape of each file |
| [docs/landbruk.md](docs/landbruk.md) | Anything with `segment="landbruk"`, `company.landbruk` or a farm account or category, and any other industry add-on. Myntos is for everyone: an industry gets an add-on, never a different product. The farm VAT rates, why a settlement from Tine is a sale, and the farm's list of what is built and what the law still requires |
| [docs/anlegg.md](docs/anlegg.md) | Anything about driftsmidler, the anleggsregister, saldoavskrivning or the `AVSKR` journal. The rates are a year's, the saldo is derived and never stored, and the books follow the tax figures |
| `myntos-ki` (private sibling repo, if present) | Anything about built-in KI chat/skills/actions, `/analyse/`, «Dyp analyse», «KI-revisor», `ki_mail`, `ki_questions`, document/invoice AI extraction, Løynd/Vertex/Mollie, `/drift/` operator stats, or the `myntos.plugins` hook implementation (`myntos-ki/docs/analyse.md`, `myntos-ki/docs/ki-testing.md`). Core hooks live in `backend/src/myntos/ext.py` |
| [docs/gdpr.md](docs/gdpr.md) | Account deletion, deleting a company, the session list, or any column that points at `app_user`. What is the person's to erase and what is the books' to keep, why a deleted bookkeeper leaves a tombstone with their name, and why a deleted company's books stay locked for five years before the purge |
| [docs/data-sharing.md](docs/data-sharing.md) | `Company.data_sharing`, the «Del data for å forbedre Myntos» choice, `/datadeling/`, and **anything that collects data from companies to improve Myntos**. Nothing by default; what a level covers may only narrow without asking again; the top level is the bilag as they are, in red |
| [docs/feedback.md](docs/feedback.md) | The feedback box (`/tilbakemelding/`, `/api/v1/tilbakemeldinger`) and anything that might log, store or mail who sent it. Anonymous by construction: four things keep it so, and the access log is one of them |
| [docs/operator.md](docs/operator.md) | The operator's page (`/drift/`, `/api/v1/drift`), its key, and **any log call at ERROR**: what fails is kept without its data, which only works while every log line is a template with its values as arguments |
| [docs/frontend-conventions.md](docs/frontend-conventions.md) | Adding or changing a page. `hidden`, session and chrome, forms, mascot and loader, the text rules |
| [docs/integrations/](docs/integrations/) | Maskinporten, ID-porten, Altinn (including systembruker), MVA, Aksjonærregisteroppgaven (RF-1086), SAF-T, EHF, sending and receiving EHF over Peppol (Ademico), bank statements, BankID login (Idura), Landbrukets Dataflyt, paying for KI plans (Mollie). One file per counterparty |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Deciding what to build next: what is being built, phase by phase |
| [docs/FEATURES.md](docs/FEATURES.md) | Choosing what to build after that: everything Fiken, Tripletex and the rest have that Myntos lacks, ranked, with sources |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Commits, style, running the checks |
| `CLAUDE.local.md` (gitignored, if present) | Anything about *this machine*: what runs where, deployment, live integration state |

## The rules that survive every refactor

1. **One company at a time, and never the wrong name.** Access is a row per
   person per company (`CompanyMembership`), so an invitation, a role and a
   subscription all belong to one set of books. Company-scoped routes go through
   `CurrentCompany`; every sub-resource is looked up with its `company_id`; the
   frontend keeps the active company as one record and refuses requests that
   disagree with it. The account owns companies and is never shown, and nothing
   may copy a company's name onto it. See
   [docs/company-isolation.md](docs/company-isolation.md).
2. **Permissions come from the backend.** `domain/identity/access.py` owns the
   role to permission table. The frontend calls `canInCompany(company, perm)`
   for anything about a set of books, and never branches on a role name.
3. **A posted voucher is history.** No edits, no deletes: corrections are
   reversals plus a replacement, linked. The bilag archive is append-only,
   because bokføringsloven requires five years of primary documentation.
4. **Money is `Decimal` end to end.** No floats anywhere near an amount.
5. **Nothing leaves the EEA**, and nothing reaches a model unless the company
   switched it on. See ARCHITECTURE.md § KI. Three exceptions, all written down:
   account mail (address confirmation, reset, invitations), which Cloudflare
   sends without an EEA promise and which therefore never carries accounting
   data (ARCHITECTURE.md § What the mail provider sees); a company's own
   agent reading its books with a key the company chose to issue
   (docs/agents-and-api.md rule 8); and an optional per-company custom AI
   backend explicitly enabled by an owner or administrator under `/utvikler/`
   after accepting privacy/EEA responsibility (ARCHITECTURE.md § KI).
6. **Norwegian Bokmål default with full English opt-in; English for the code.**
   `.astro` templates and comments are written in bokmål (the prerendered HTML
   stays Norwegian for SEO and crawlers); full English (`en`) is layered at
   runtime via code-split bundles (`frontend/src/lib/i18n.ts`,
   `ansatt/src/lib/i18n.ts`, `timelister/src/lib/i18n.ts`) and backend
   localization (`backend/src/myntos/core/i18n.py`,
   `backend/src/myntos/core/error_messages_en.py`, `app_user.preferred_language`,
   `Accept-Language: en`). **Every UI or API change that adds or renames
   user-facing Norwegian text must ship its English translation in the same
   change**:
   - Put shared strings reused across 2+ route bundles or shared `src/lib/*.ts`
     UI helpers / layouts / components (e.g. `Innstillinger`, `Ansatte`,
     `helpdrawer.ts`, `kiinput.ts`, `mottak.ts`, `bank_payments.ts`) in
     `frontend/src/lib/i18n/en/common.ts`, never only inside one page bundle.
   - Put route-specific static markup, attributes (`placeholder`, `aria-label`,
     `title`, `alt`), and dynamic `<script>` DOM strings/patterns in the
     matching bundle under `frontend/src/lib/i18n/en/pages/*.ts` (or wrap them
     directly in `t(nb, en)`), never mutate already-translated DOM text via
     async `textContent +=`, and register any new route in both
     `frontend/src/lib/i18n/en/routes.ts` and `frontend/scripts/check-i18n-routes.mjs`.
   - Update `ansatt/src/lib/i18n_en.ts` and `timelister/src/lib/i18n_en.ts`
     (plus `portal-shared/i18n_en.ts` for shared portal chrome) for any change
     in those portals, and run `pnpm build && pnpm check:i18n --strict`
     (`frontend/`) plus `pnpm check:shared && pnpm build && pnpm check:i18n`
     (`ansatt/`, `timelister/`); all three scripts scan both built HTML and
     `<script>` / `src/lib/*.ts` DOM sinks via TypeScript AST, and 100%
     coverage is required before finishing.
   - Update `backend/src/myntos/core/error_messages_en.py` for new/edited
     Norwegian API error details and honor `current_language()` in emails,
     PDFs, OIDC flows, and every LLM prompt (including future prompts: render
     full English system, user, context, and follow-up prompts whenever
     `current_language() == "en"`).
   `lib/*.ts` and the whole backend are English. Never "åpen kildekode" or
   "open source": Myntos is source-available ("offentlig kildekode" / "public
   source code").
7. **Comments say why.** This codebase explains the decision and the failure it
   came from, not what the next line does. Match that; a change that removes a
   reason is a regression even when the code is identical.
8. **Every feature is an API feature, and every feature teaches agents, both
   ways.** It is an endpoint under `/api/v1` before it is a page, with an
   OpenAPI description written for someone who does not know Norwegian
   accounting, and in the same change it ships:
   - a **skill** (`docs/agents/skills/<feature>/SKILL.md`) for an agent
     working in the books through the API, and
   - **help articles** (`docs/agents/help/<area>/<topic>.md`, one per task)
     for an AI helping a person use the page, with the page's exact labels,

   both listed in `llms.txt` in the order docs/agents/README.md gives. Renaming
   a button or adding a step updates the help articles whose `pages:` name
   that page. `tests/test_agent_surface.py` fails a route without its skill, a
   page without a help article, a file `llms.txt` does not list and a dead link
   between them; the lists of older routes in it only shrink. Every route says
   what it is to a key: `openapi_extra=KEY_READ`, `key_write("…")` (undoable),
   `key_post("…")` (final), `key_send("…")` (leaves Myntos), `KEY_PREVIEW`
   (stores nothing), or a reason in `_NOT_FOR_AGENTS`; undeclared is closed.
   The string is the bokmål a person reads when a key's request waits for
   their approval on `/godkjenning/` («Claude vil føre en betaling»). An agent
   may do everything, but **nothing leaves Myntos without a person's yes**:
   whatever a route sends out (a check or a filing with Skatteetaten now, EHF
   or a payment later) is `key_send` and waits for the key's person every
   time, whatever its scopes, going with their own ID-porten login where the
   state requires it. One exception, the owner's decision of 2026-11-26: **an
   AI agent's send always waits for its person; a server integration key, made
   by an owner, bound to IP addresses and limited to invoicing, may send
   invoices on its own; nothing else may.** A route opens to such a key only
   with `| FAKTURA_INTEGRATION` on its `openapi_extra`, never one that goes
   with ID-porten (docs/agents-and-api.md rule 15). A key never moves money,
   changes a kontonummer, manages access or approves requests. See
   [docs/agents-and-api.md](docs/agents-and-api.md) and, for writing either
   kind of file, [docs/agents/README.md](docs/agents/README.md).
9. **Only four `@myntos.no` addresses reach a person.** The domain's
   Cloudflare Email Routing catch-all points to the `myntos-inbound-email`
   Worker for per-company invoice intake (`Mottatt`) and silently drops any
   message whose recipient is not a company inbox. Only **`kontakt@myntos.no`**,
   **`conduct@myntos.no`**, **`no-reply@myntos.no`**, and **`andreas@myntos.no`**
   have explicit routing rules forwarding to the owner's mail. Never add or link
   to any other `@myntos.no` address (`support@`, `personvern@`, `security@`,
   `post@`, `faktura@`, `drift@`, etc.) on the website, in emails, in error
   messages, or in docs. Use `kontakt@myntos.no` (or `conduct@myntos.no` for
   Code of Conduct reports) unless the owner first creates a Cloudflare Email
   Routing rule and reserves the local-part in `RESERVED_LOCAL_PARTS`
   (`backend/src/myntos/domain/mottak/address.py`).

10. **Use Impeccable (`/impeccable`) for UI and frontend design work.** When the
    `impeccable` skill is available in your agent harness, invoke it (and read
    its `reference/craft-floor.md` before editing UI) for designing,
    redesigning, critiquing, auditing, polishing, or adapting pages and
    components across `frontend/`, `ansatt/`, and `timelister/`. Always honor
    [docs/frontend-conventions.md](docs/frontend-conventions.md) (`hidden`,
    Astro scoped CSS, Norwegian Bokmål copy without em dashes or stress accents
    on «en»/«ett», and `docs/agents/help/` label sync).

11. **Keep files modular; follow soft ("almost hard") limits + split-on-edit.**
    Target **200–500 lines** per source file and treat per-file-type caps as
    **soft ("almost hard") limits** with a **~15% cohesion grace band**:
    **1,000** (almost-hard `1,150`) for Python domain services and integrations
    (convert to a package with public symbols re-exported in `__init__.py`),
    **800** (`920`) for FastAPI routers (keep Pydantic schemas in `schemas.py`
    and business logic in `domain/`), **800** (`920`) for `.astro` pages and
    `src/lib/*.ts` modules (extract page `<script>` logic into
    `src/lib/<feature>/`, shared CSS into `src/styles/`, and domain API
    functions into sub-modules re-exported by a thin barrel), **1,200**
    (`1,380`) for CSS, and **1,500** (`1,725`) for test files. Always read the
    file first to judge real domain seams rather than splitting blindly; if
    splitting would genuinely hurt cohesion, document why with an inline
    `file-size-ok: <reason>` comment in the first 30 lines. Never edit or split
    applied Alembic migrations, and leave pure data/i18n lookup tables alone
    unless they hurt maintainability. **Split-on-edit (boy-scout) rule:** when
    working on an existing large file already past its soft limit, split out
    the new work and at least one cohesive neighboring slice into focused
    modules as part of your edit so oversized files shrink naturally over time.

12. **Never silently force values: prefer safe statutory defaults + 1-tap
    clarification prompts over passive warnings.** When user input or a
    scanned document conflicts with company settings or has a Norwegian
    accounting ambiguity (for example: 0 % VAT on a VAT-registered company,
    import VAT or invoices > 1 000 kr addressed to a private person without
    org.nr., car costs where receipts omit white vs green plates, restaurant
    entertainment with the 592 kr/person cliff, customer vs employee gifts,
    private outlays vs company bank, unpaid credit invoices vs paid cash flow,
    or missing legal forms like «AS» on buyer names), never silently rewrite
    the field into the riskier or opposite value, and do not leave beginners
    to decode a passive warning banner. Pre-fill the legally safe default (or
    leave conflicting VAT unselected) and offer a structured 1-tap option
    prompt (`SuggestionOption` with `action`, `type_code`, `tax_code`,
    `account_number`, `collapse_composite`, `navigate_href`, or invoice
    `clarifications`) so the user can pick the lawful option in one click.

13. **Integrations are capabilities, not names.** Code outside a provider's own
    adapter never tests for, imports, or lists one provider. It asks the
    registry (`list_adapters()`), the category (`ConnectorCategory.BANK`), a
    flag on the manifest, or one shared function for the question at hand
    («which bank data does this account have?»). Names, setup links, and lists
    shown to users come from the registry or are worded generally. The test is
    that the next bank or shop takes one adapter and one registration line, and
    then works everywhere the existing ones do. When a feature seems to need
    `if provider == "x"`, the adapter interface is missing a capability: add it
    there. A name belongs in the provider's own adapter, its tests, its help
    article, and search synonyms.

## Checks before you call something done

```
make test                            # both suites
make lint                            # ruff, ruff format --check, mypy, astro check, check:seo, check:i18n
```

or one at a time:

```
cd backend && uv run pytest          # standalone core suite (parallel via xdist; -n 0 for --pdb; reads no .env)
cd ../myntos-ki && uv run pytest     # private KI plugin + combined invariants (when present)
cd frontend && pnpm test             # vitest, src/lib only
cd frontend && pnpm run check        # astro check, must be 0 errors
cd frontend && pnpm build && pnpm check:seo && pnpm check:i18n --strict   # crawler HTML + 100% EN coverage
cd ansatt && pnpm test && pnpm check:shared && pnpm check && pnpm build && pnpm check:i18n
cd timelister && pnpm test && pnpm check:shared && pnpm check && pnpm build && pnpm check:i18n
```

A schema change needs an Alembic migration in the same commit, with a docstring
that says what it infers and what it refuses to guess, and any new `*models.py`
module must be registered in `backend/src/myntos/db/models.py`
(`test_all_core_model_modules_are_registered` enforces this). **Never edit an
already-deployed migration's `upgrade()` logic or reuse its revision ID** (even
if the file is still uncommitted locally): `alembic upgrade head` skips any
revision already recorded in `alembic_version`, silently leaving production
databases without the new columns. Always create a new migration revision
instead; `python -m myntos.db.verify_schema` checks both live DB schema parity
and applied-migration immutability. When testing Alembic locally against a
temporary SQLite database, override `DATABASE_URL="sqlite+aiosqlite:///..."`
(not `MYNTOS_DATABASE_URL`, which `Settings` ignores and would fall through to
live Neon in `myntos/.env`).
