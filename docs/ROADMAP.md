# Roadmap

Phases are ordered by dependency, not calendar. Anything touching Skatteetaten
has a **manual onboarding lead time** (scopes are ordered via Skatteetaten's
contact form, ID-porten/Maskinporten integrations are configured in Digdir's
Samarbeidsportalen). Start phase 0b early: it gates everything after it.

The full gap against Fiken, Tripletex, PowerOffice Go, 24SevenOffice and the
other Norwegian programs, ranked, is in [FEATURES.md](FEATURES.md). Queued
upcoming waves are tracked in
[Pipeline (Wave 5+: Competitor parity)](#pipeline-wave-5-competitor-parity)
below.

## Phase 0: Foundation ✅ (this scaffold)

- [x] Monorepo layout, uv + pnpm, lockfiles, CI (ruff/mypy/pytest, astro
  check/build, gitleaks), Dependabot, pre-commit, SHA-pinned actions
- [x] FastAPI app factory, settings, security headers, health endpoint, tests
- [x] Astro 7 + Cloudflare adapter v14, Workers deploy config
- [x] Disclaimer (DISCLAIMER.md, README banner, site footer + /ansvar page)
- [x] Architecture + integration research (verified against official sources)

## Phase 0b: Government onboarding (parallel to everything, slow, manual)

The code this onboarding feeds is in place: Maskinporten's JWT grant,
ID-porten's authorization-code flow, the Altinn token exchange and the instance
lifecycle all exist and are verified live (below; see
docs/integrations/maskinporten.md for the module map). The items below are
registration and access, which cannot be done from a repository.

- [x] Samarbeidsportalen access (test: self-signup with org-domain email).
      Clients are registered in both environments, and their scope lists were
      read off the portal (maskinporten.md, Which scope is where)
- [x] Register Maskinporten client (test), register the per-installation public
      JWK: `uv run python -m myntos.auth.digdir_key show maskinporten` prints
      it and the `kid` to put in `MASKINPORTEN_KID`. Test client `f8293b48`,
      key registered and issuing tokens by 2026-08-23 (maskinporten.md)
- [x] Skatteetaten API access for **test**, via their ekstern-Jira form plus
      the bruksvilkår. Verified 2026-08-23 by requesting each scope against
      test.maskinporten.no: `skatteetaten:formueinntekt/skattemelding` and
      `…/eiendom` both issue tokens on the test Maskinporten client, so the
      skattemelding read and validate paths are unblocked in test
- [x] The same access for **production**, which is a separate grant, and
      `skatteetaten:mvameldingvalidering` on the production ID-porten client.
      Verified 2026-10-06: production Maskinporten issues tokens to
      `0192:938193045` for `skatteetaten:mvameldingvalidering`,
      `skatteetaten:formueinntekt/skattemelding` (+`/eiendom`) and
      `altinn:instances.write`, and the production ID-porten client accepts
      `mvameldingvalidering` plus `altinn:instances.read`/`.write` in an
      authorize request. That is the only MVA scope:
      `skatteetaten:mvameldinginnsending` is retired in favour of
      `altinn:instances.read`/`.write` (docs/integrations/mva.md, scope audit).
      `digdir:skattemelding` is on the test clients only, and production does
      not need it (below)
- [x] ID-porten integration (test.idporten.no): client registered with
      `private_key_jwt` and its own key. Verified 2026-08-23:
      `python -m myntos.auth.digdir_check` starts an authorization request and
      ID-porten accepts the client id and redirect URI. Note the redirect URI
      is the loopback **literal**
      (`http://127.0.0.1:<port>/api/v1/skatt/idporten/callback`): ID-porten
      follows RFC 8252 and rejects the name `localhost`
- [x] Tenor synthetic test users, in `test_data/` with a README recording which
      have tax data. TestID headless login verified end to end 2026-08-24:
      `python -m myntos.auth.digdir_check --person 12869599229` completes a real
      ID-porten login (`acr=idporten-loa-high`), which is what finally exercises
      the ID-porten `kid`
- [x] Scopes on the **ID-porten** client (`5aa404aa`), which had only `openid`.
      `altinn:enduser` fixed the Altinn token exchange (any `altinn:*` scope
      does - see maskinporten.md; production holds none of it) and
      `skatteetaten:formueinntekt/skattemelding` the person's own fetch, both
      verified 2026-08-24: the whole auth chain now completes for a machine and
      for a person, and the skattemelding API answers in Norwegian prose rather
      than an empty 403. Registering a scope is per client, which was the trap -
      the organisation-level grant had been there all along
- [x] A company's skattemelding read by a person, **verified 2026-08-24**:
      a real skattemelding fetched for AS `314067630` (2025) as its daglig leder
      `08866995401`, via `digdir_check --person 08866995401 --org 314067630
      --year 2025`. Response saved as
      test_data/skattemelding-314067630-2025.xml. The auth work is done: every
      remaining 403 is a data or representation answer, not a credential one.
      That token also held `digdir:skattemelding`, which was credited for it;
      re-run without it on 2026-10-09 and the same melding came back, so it is
      not required (maskinporten.md, Representing a taxpayer)
- [x] Retrieval **without a person present**, via Altinn 3 systembruker.
      **Verified end to end 2026-08-28**: a client company's skattemelding
      fetched 200 on the machine plane, where the same call without a system
      user answers 400 `SME-EKSTERN-005`. The exchange accepts a systembruker
      token too, so the instance APIs are reachable this way as well.
      - System registered as `938193045_myntos`
        (`integrations/altinn/systemregister`), visible in Altinn's catalogue
      - System-user request and approval polling
        (`integrations/altinn/systemuser`)
      - RFC 9396 `authorization_details` in the JWT grant, customer in the cache
        key (`auth/maskinporten/client`)
      - `externalRef` is part of the system user's identity, not a label: omit it
        at token time and Maskinporten answers 404
        `invalid_altinn_customer_configuration`. Required by the module for that
        reason
      - This also outlives the 2026-12-01 change, since it does not rest on
        Altinn roles
- [x] Use it: scheduled AS pre-fetch and validation via Altinn 3 systembruker
      (**built 2026-12-23**, `skattemelding/scheduled.py`, hooked into
      `main._purge_daily()` during Feb–May Oslo tax season so Neon
      scale-to-zero stays intact). Stores validated `SkattemeldingFiling` rows
      (`created_by_user_id=None`) for closed AS companies with approved
      `app_skd_formueinntekt-skattemelding-v2` systembruker; submission still
      requires a person via ID-porten by Skatteetaten policy
- [ ] **2026-12-01: Altinn roles stop counting in access checks** (tilgangspakker
      replace them). The proven fetch works because daglig leder is a role, so
      re-verify the whole org path before that date
- [ ] **Use the second grant round (all granted by 2026-11-25).** Production
      Maskinporten `a7693ab9` issues tokens for the aksjonærregisteroppgave,
      skattekort, RF-1321, A-melding, Frister, Krav og betalinger and
      Dialogporten (skatteetaten.md «Where it stands»). There is nothing left
      to apply for. The rest is ours to do, and the first two items gate
      everything after them:
      - [x] Register `938193045_myntos` in **production**, done 2026-11-25:
            every item below reaches a customer through that customer's
            systembruker. It declares the skattemelding app and the seven
            Skatteetaten resources, and MVA as the `merverdiavgift` access
            package. Production refused the MVA app as a resource
            (maskinporten.md, Systembruker)
      - [x] Our own company's systembruker. **UI + API built 2026-11-27**
            (`domain/altinn/`, `api/v1/systembruker.py`, `/organisasjon/#altinn`):
            approved live in production for Lindeman Technologies AS (initially
            covering RF-1086 and RR-0002; expandable to all recommended services
            any time via «Avansert: endre tilganger for systembruker»).
      - [x] A new key on the **test** Maskinporten client `f8293b48`, done
            2026-11-25: its private key had been lost in the 2026-09-06
            rebuild. It issues tokens for all seven scopes, so TT02 can be used
            again through Maskinporten
      - [x] The TT02 system registration brought to production's list,
            2026-11-25. It had August's two apps, with MVA as a resource,
            which TT02 no longer allows either
      - [ ] `altinn:clientdelegations/myclients.read` on the test ID-porten
            client `5aa404aa`, once the client list below is built
      - [x] **Aksjonærregisteroppgaven (RF-1086)**, FEATURES.md 3 (**built
            2026-11-27**, `docs/integrations/aksjonaer.md`, `/aksjonaer/`):
            aksjeeierbok (share classes, shareholders, events), ledger account
            `2000` cross-check, XSD-validated Hovedskjema + Underskjema XML,
            Skatteetaten prefill import, direct RF-1086 API v1.3.0 submission
            (`1086H` -> `1086U` -> `bekreft`) via Altinn 3 systembruker,
            document archiving, `/frister/` completion tracking, agent skill
            and help articles. Ready for TT02 smoke test after migration
            `b8e4c2a19d07` is applied.
      - [x] **Skatteetaten's own dates in `/frister/`** through the Frister
            API, FEATURES.md 22 (**built 2026-11-29**,
            `integrations/skatteetaten/frister.py`, `domain/frister/service.py`,
            `GET …/frister?fra_skatteetaten=true`, `/frister/`). Opt-in live
            lookup via the company's Altinn 3 systembruker (`skatteetaten:frister`):
            Skatteetaten's date wins over the computed one (`kilde: "skatteetaten"`
            vs `"beregnet"`, recording `opprinnelig_frist` if moved), with
            graceful fallback when no systembruker exists or access is missing
            (skatteetaten.md). Client rewritten to the published spec 2026-12-24;
            not yet tried against Skatteetaten
      - [x] **Krav og betalinger** (**built 2026-11-29**,
            `integrations/skatteetaten/krav.py`, `domain/skatt/krav.py`,
            `GET …/skatt/krav-og-betalinger`, `/meldinger/`): what the company
            owes Skatteetaten, has paid and has been repaid with exact `Decimal`
            totals, KID, account numbers and due dates, for FEATURES.md 41, 43
            and 45. Shown strictly to that company via its Altinn 3
            systembruker (`skatteetaten:kravogbetalinger`), with an honest
            pilot notice and structured status while Skatteetaten's production
            pilot restricts lookups to Lindeman Technologies AS. Client
            rewritten to the published spec 2026-12-24, with an incomplete
            answer shown as incomplete; not yet tried against Skatteetaten
      - [x] **Payroll and a-melding**, FEATURES.md 14 (**built 2026-11-29**,
            `domain/lonn/`, `amelding/`, `integrations/skatteetaten/skattekort.py`
            & `integrations/skatteetaten/amelding/`, `/lonn/`, `/amelding/`, migration `e9b4c7a12f80`):
            complete fixed-salary AS MVP implementing the 2026 forskuddstrekk
            reform (no `1950` skattetrekkskonto; direct payment to Skatteetaten
            `7694 05 24802` next Norwegian business day after payday), 2026 AGA
            zones (incl. zone 1a 850k fribeløp), 2026 tabelltrekk / prosentkort
            / frikort / kildeskatt / 50 % fallback, feriepenger (incl. 60+ 6G
            cap and June settlement), OTP, Fernet-encrypted employee `fnr`,
            immutable `LONN` vouchers with period-lock enforcement & reversals,
            payslip & Sammenstillingsoppgave PDFs (zero `fnr`), electronic
            Skattekort fetch, A02/A03/A07 Skatteetaten integration with øre-exact
            ledger reconciliation, and `/frister/` deadlines for companies with
            employees/payroll
      - [x] **Skatteetaten's letters and the skatteoppgjør through
            Dialogporten**, FEATURES.md 41 (**built 2026-11-29**,
            `integrations/altinn/dialogporten.py`, `domain/altinn/dialoger.py`,
            `GET …/altinn/dialoger` and `…/dialoger/{dialog_id}`, `/meldinger/`).
            Lists company dialogs via `digdir:dialogporten` systembruker token
            with strict UUID validation, `party` ownership checks, detail view
            for transmissions/attachments, and deep-links to Altinn Arbeidsflate.
            The same work as the Dialogporten item under «Continuous»
      - [x] **The regnskapsfører's client list from Altinn** (**built 2026-11-29**,
            `integrations/altinn/client_delegations.py`,
            `GET /api/v1/skatt/altinn/klienter`, `/klienter/`):
            `altinn:clientdelegations/myclients.read` (on production ID-porten
            `7af0f9b3` since 2026-11-21), paired with the read-only `revisor`
            role (`domain/identity/access.py`) and multi-client overview
            (`GET /api/v1/klienter`, `domain/klienter/service.py`), FEATURES.md 23
      - [x] **RF-1321**, payments to sole traders (**built 2026-11-30**,
            Wave 9 `domain/konsern/`, `/konsern/`, `FEATURES.md #62`):
            RF-1321 summary and XML generation alongside group consolidation
            and advanced AS tax schedules
- [x] Altinn test platform: the Maskinporten-to-Altinn token exchange against
      `platform.tt02.altinn.no` works (verified 2026-08-23)
- [x] A first real instance on both TT02 apps, **verified 2026-08-24**:
      `skd/formueinntekt-skattemelding-v2` as daglig leder `08866995401` for AS
      `314067630`, and `skd/mva-melding-innsending-v1` as `05849898878` for
      `311124226`. Created and read back only - `process/next` was deliberately
      not called, since the second call submits. It found three things unit tests
      against stubs could not:
      - `ALTINN_MVA_APP_URL` pointed at `mva-melding-innsending-etm2`, which
        **does not exist** on tt02 (418). The test app carries the same `-v1`
        name as production; environments differ by host, not by app name
      - `METADATA_DATA_TYPE` was `mvaMeldingInnsending`; the app declares
        `no.skatteetaten.fastsetting.avgift.mva.mvameldinginnsending.v1.0`
      - `ATTACHMENT_DATA_TYPE` was `mvamelding-vedlegg`; the app declares
        `binaerVedlegg`
      Each would have been a 400 at upload time. Every data-type constant in
      both clients is now read off `GET {app}/api/v1/applicationmetadata`
- [x] Upload a data element and advance the process, **verified live 2026-08-24**
      on `skd/formueinntekt-skattemelding-v2`: create -> upload
      `skattemeldingOgNaeringsspesifikasjon` -> `process/next` all succeed. It
      found a bug no stub could: Altinn requires **Content-Disposition on every
      upload**, and we only sent it when a caller passed a filename - so the
      envelope and the MVA metadata, both uploaded unnamed, would always have
      failed with 400 "The request must include a Content-Disposition header"
- [x] The **second** `process/next`, which submits, **verified 2026-10-22**:
      `digdir_check --person 08866995401 --skattemelding 314067630 --year 2025
      --submit` from the TT02 copy filed the envelope Myntos built (validated
      `validertOK` the day before) and fetched Skatteetaten's answer,
      «Mottatt: Din skattemelding er mottatt». See skatteetaten.md (Filing from
      Myntos)
- [x] The MVA validation call, live, **answered 2026-10-10** by
      `digdir_check --person 05849898878 --mva 311124226 --save <dir>` from the
      TT02 copy: the melding Myntos built passes, and the one finding is about
      test data, not the melding. The run, the finding and the hosts are in
      mva.md (Running the validation live); what is left is the Phase 4 item
      **Live in TT02** below
- [x] SAF-T-aligned schema: kontoplan with **per-financial-year
      GroupingCategory/GroupingCode mapping**, customers/suppliers with
      balance accounts, **date-effective VAT-code + rate tables** (mapped to
      StandardTaxCode), analysis dimensions, journal/ledger with immutable
      posted entries and debit/credit amount pairs (Alembic migrations):
      `myntos.domain.ledger.models`, migration `9f2a1c4b7e30`
- [x] Double-entry posting engine (exact decimals, balanced-entry invariant):
      `myntos.domain.ledger.posting`; corrections go through
      `build_reversal`, never through edits. Closing balances are derived,
      not stored, so they cannot drift from the postings
- [x] Tests against Skatteetaten's SAF-T schemas and example files
      (`tests/fixtures/saft/`): the examples validate as a control, and the
      exporter's output validates against both v1.30 and v1.40, from a
      hand-built snapshot and from real postings through the API. Not a byte
      comparison with the examples, which are generated data with fields
      Myntos does not hold

## Phase 1b: Accounts, organizations and access control

- [x] Company-as-tenant model: a `CompanyMembership` row per person per
      company is what grants access, and `plan` is on the company, so a
      subscription attaches to a set of books rather than to a user or an
      account. `Organization` only groups the companies set up together and
      says who may add another. Since 2026-09-03, migration `d1a7f2c6b483`;
      before that the organization was the tenant (`3d7c15ba90e4`).
      `company.orgnr` is unique per organization, not globally: two firms may
      keep books for the same client
- [x] Login with email/password (Argon2id, per-account lockout) or a federated
      provider: **Google and Microsoft (Entra ID)** over one OIDC
      implementation, listed by `/auth/providers` only when configured. One
      account can hold several, and a federated identity is linked to an
      *existing* account only on a provider-**verified** email (takeover
      defence; Microsoft needs the `xms_edov` optional claim for that). Vipps
      Login was built and removed on 2026-10-10 without ever being configured:
      it costs from 300 kr a month, and Vipps stops giving out the
      fødselsnummer in Norway from 2027-01-01
- [x] **BankID** sign-in through an OIDC broker (Idura by default; any broker is
      configuration), `private_key_jwt` client authentication, keyed on the
      broker's `sub`, no fødselsnummer asked for. BankID has no address, so it
      reaches an existing account only by linking from `/konto/`, and a BankID
      signup asks for an address and refuses one that already has an account.
      Migration `7a3e5c1d9b24`; see
      [docs/integrations/bankid.md](integrations/bankid.md)
- [x] **A BankID account signs in with BankID only** (2026-10-10). BankID's
      terms forbid ID-veksling without a paid permission, so no password, Google
      or Microsoft beside it: linking BankID is a switch that removes them
      (password required first), and leaving BankID goes through a mailed link
      that sets the password. No migration
- [ ] Ask Stø, through Idura, to confirm the switch from BankID to e-mail, and
      the other two open questions in
      [docs/integrations/bankid.md](integrations/bankid.md), when the agreement
      is ordered
- [x] Release an address squatted by a BankID signup:
      `EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL` (`release_unconfirmed_email`,
      zero migration), `POST /auth/email/release` (confirmed by explicit click on
      `/frigjor-epost/`, replacing the unconfirmed email with a non-routable
      `released-<id>-<hex>@released.invalid` placeholder without touching BankID
      identity or books), and `PUT /account/email` on `/konto/` so the BankID
      user can enter their real address; see
      [docs/integrations/bankid.md](integrations/bankid.md)
- [ ] Turn BankID on: an Idura sandbox tenant and application, then production
      (Norwegian BankID ordered from Stø through Idura's dashboard, 10–13
      working days). Steps in [docs/integrations/bankid.md](integrations/bankid.md)
- [x] Prune `oauth_login_attempt` (plus expired `government_login_attempt`,
      `pending_provider_signup` and `totp_login_challenge`): built in
      `domain/identity/pruning.py` and run daily from `main.py` (`beta 1.4.2`)
- [x] Two-factor authentication (TOTP + recovery codes, FEATURES.md #19):
      RFC 6238 TOTP with Fernet-encrypted secrets (`TOTP_ENCRYPTION_KEY`),
      8 single-use recovery codes, step-2 login and `/konto/` QR setup
      (`auth/totp.py`, `domain/identity/totp_service.py`, migration
      `f1d8c3a64b92`, `beta 1.4.2`)
- [x] Revocable server-side sessions (opaque token, stored hashed, httpOnly
      cookie or bearer), idle + absolute expiry, origin-checked writes
- [x] Roles (owner/admin/member/viewer) in one permission table; only an owner
      may create or remove owners, and the last owner cannot leave
- [x] Invitations: single-use hashed token, addressed to an email and naming
      one company, which is all it grants (`myntos.domain.identity`)
- [x] Frontend: login/signup/invitation pages; every company- and ledger-scoped
      endpoint resolves the caller's membership before answering, and any
      company the caller has no `CompanyMembership` on is a 404 rather than a
      403 (`api/deps.py`)
- [x] Email delivery (Cloudflare Email Service): address confirmation,
      invitation mails, password reset, each link single-use and hashed. Reset
      never reveals whether an address has an account. Unconfirmed accounts
      keep every right they had; only their address is left out of the
      invitations they send (`domain/identity/account_mail.py`, migration
      `c5e8a17d3f42`)
- [x] Pre-hijack defence (built & tested in `domain/identity/service/providers.py`,
      `api/v1/auth/oidc_callback.py`, `api/v1/auth/mobile.py`,
      `tests/test_auth_oidc.py`): a provider-verified Google, Microsoft or Apple
      login landing on an unconfirmed password account clears the password and
      non-federated credentials, ends all sessions/devices/agent keys, and marks
      the address verified
- [x] Member-management UI (`/organisasjon/`): invite with a role, change roles,
      remove or leave. The invite link is shown once, to copy and pass on
- [x] Self-service session list ("sign out this device") and account deletion
      (GDPR erasure) at `/konto/`. The person is erased; what the books must keep
      names them through a tombstone row (id and name only). See docs/gdpr.md
      (migration `c3e8a5d1f720`)
- [x] Keep a restore from Neon point-in-time backups from bringing an erased
      account back (**built 2026-12-23**, `domain/identity/pitr_ledger.py` &
      `pitr_scrub.py`, `docs/gdpr.md`): zero-PII external erasure/purge ledger
      written outside PostgreSQL (EU R2 `_erasure_ledger/` prefix or
      `ERASURE_LEDGER_DIR`, daily 35-day expiry) plus idempotent restore-scrub
      CLI (`python -m myntos.domain.identity.pitr_scrub --dry-run|--apply`)
      alongside automatic tombstone expiry in `domain/identity/pruning.py`

## Phase 1c: Kontantstrøm (the first thing a user can do)

- [x] Company setup that seeds a starter kontoplan, VAT codes with
      date-effective rates, the first financial year and its per-year account
      groupings, so a new user's first action can be a payment rather than
      building a chart of accounts. Orgnr is mod-11 checked
- [x] Cash-flow type catalogue mapping each category to an account (and through
      it a næringsspesifikasjon post) and a default VAT code, with the
      assumption stated on every type and overridable per entry
      (`myntos.domain.ledger.cashflow`)
- [x] Recording in/out from the **gross** amount, split into net and VAT so the
      voucher balances exactly (`posting.split_gross`); posted immediately, and
      corrected by reversal with `reverses_transaction_pk` recording which entry
      was undone. Migration `5c81ea2d4f16`
- [x] Frontend: two-state front page (marketing when signed out, overview with
      totals when signed in) and the `/kontantstrom/` register
- [x] The starter chart's `GroupingCategory`/`GroupingCode` pairs checked
      against Skatteetaten's 2025-2026 list. Half did not exist (`lonnskostnad`,
      a post 4000, `NA` on every balance account); corrected in the chart and
      for existing companies by migration `b7d40e2c9a15`, and a test now checks
      every seeded pair against the vendored list
- [ ] Check the chart against the 2027 grouping list when Skatteetaten
      publishes it (procedure at the end of docs/integrations/saf-t.md)
- [x] Editing the kontoplan (`/kontoplan/`): add, rename, deactivate, choose a
      næringsspesifikasjon post from the published list, refused in a closed
      year. VAT registration with an effective date, read on each entry's own
      date; an unregistered company books gross to cost (migration
      `c5a2e7d94b13`)
- [x] `vat_registered_until`, so a company that deregisters keeps its deduction
      codes for corrections dated while it was registered (built 2026-11-29,
      migration `a410f3c8b201`, `domain/ledger/vatstatus.py`, `PATCH /companies/{id}`,
      and «Mva-registrert til og med» on `/mva/`)
- [x] Customers and suppliers (SAF-T `Party`) with balance accounts derived from
      the type, optional on an entry, carried on the basis line and preserved
      through a reversal (`myntos.domain.ledger.parties`, `/parter/`)
- [x] Bank import from camt.053 (`/bank/`): statements verified against their
      own arithmetic, archived, deduplicated on the bank's reference;
      suggested matches the user confirms, or a new voucher from a line through
      the register's own path. See docs/integrations/bank.md (migration
      `c3e8a5f1d207`)
- [x] A customer's payment of an invoice, registered on `/faktura/` by hand
      (in full or in part) or from the bank line its KID names, crediting
      1500 with the invoice named on the line; never on the due date. See
      `domain/faktura/payments/` (migration `6ad191291425`)
- [x] Bank rules (`bank_rule`, `domain/bank/rules.py`, starter templates,
      explicit one-click and atomic batch confirmation) and 1-to-many invoice
      settlement (`POST …/bank/linjer/{line_id}/flere-fakturaer`, settling
      multiple open customer `1500` or supplier `2400` invoices in one balanced
      voucher; 2026-11-29). Migration `e4b9a2f71c38`
- [x] Payment-service settlements (Vipps MobilePay, Stripe, Klarna CSV) and
      daily cash Z-reports (`dagsoppgjør`, FEATURES.md #32 and #33;
      2026-11-29): `domain/oppgjor/`, `api/v1/oppgjor.py`, `/oppgjor/`, skill
      `myntos-oppgjor`, zero DB migrations. Deterministic CSV parsing with
      auto-detection, VAT-free fee splitting on `7770`, multi-VAT Z-reports
      with `kassedifferanse` (`7790`/`3900`), on-demand `1580`/`2900` accounts
      with Skatteetaten SAF-T groupings, period-lock enforcement, MVA-melding
      integration, and immutable `BILAG` vouchers reversible through normal
      voucher reversal
- [x] Matching one bank line to several pre-existing vouchers
      (`POST …/bank/linjer/{line_id}/flere-bilag`, `GET …/bank/uavstemte-bilag`,
      migration `a410f3c8b201`, «Koble til flere bilag» on `/bank/`, 2026-11-29)
- [x] PSD2 feed (ZTL Payment V2, 90 Norwegian banks, scheduled AIS sync, live balances, direct BankID domestic/FX/payroll/tax payments, `EndToEndId` 1-click booking; [integrations/ztl.md](integrations/ztl.md)) and foreign-currency bank statements/accounts

## Phase 1d: Fakturering og e-faktura (legal deadline: 2027-01-01)

Lov 19. juni 2026 nr. 39 (pliktig digital bokføring og e-fakturering) makes
documentation of sales to another bokføringspliktig issuable only in an
electronic invoice format. **Sending is mandatory from 2027-01-01**, receiving
and full digital bokføring from 2030-01-01. See docs/integrations/efaktura.md.

- [x] Salgsdokument per bokføringsforskriften § 5-1, checked at issue and not
      before, with each finding naming the paragraph it comes from: a draft is
      allowed to be half-written, § 5-1 describes what a document must contain
      when it is *issued* (`myntos.domain.faktura.compliance`)
- [x] Gapless machine-assigned numbering (§ 5-1-3): a draft has **no number at
      all**, so discarding one leaves no hole. Counter row plus a unique
      constraint, not `MAX(...) + 1`. Migration `7b4e0d92a1c8`
- [x] Issue posts the double entry (kundefordringer / salgsinntekt / utgående
      mva) into its own `SALG` journal, with tax information on the basis lines;
      the ledger's VAT agrees with the document's by construction, because both
      group by the same VAT code
- [x] Kreditnota (§ 5-2-7) as the only correction, reversing through the
      ledger's own `posting.build_reversal` so it stays legible as a reversal.
      One per faktura, enforced by a unique index
- [x] EHF / Peppol BIS Billing 3.0 (UBL 2.1, EN 16931) written directly, frozen
      at issue and stored: from 2027 the XML *is* the sales document for a
      business customer (`myntos.domain.faktura.ehf`)
- [x] PDF written without a PDF library (base-14 Helvetica, WinAnsi), filed into
      the append-only bilag archive at issue so the document stays readable for
      the retention period (`myntos.domain.faktura.pdf`)
- [x] Company gains `vat_registered`, `in_foretaksregisteret`,
      `organisation_form` and a bank account: what § 5-1-2 requires a
      salgsdokument to be able to state about the seller
- [x] Frontend `/faktura/`: line editor, a review step that names the paragraph
      for every finding before anything is issued, PDF and EHF linked from the
      result rather than only from the list
- [x] Frontend `/organisasjon/#selskap`: the company's own details: kontonumre,
      mva-registrering, Foretaksregisteret, address. Until it existed the fields
      § 5-1-2 requires could only be set at company creation, and were not set
      there either
- [x] An invoice cannot be issued without a kontonummer, and the number is
      mod-11 checked when it is entered (`domain/ledger/bankkonto.py`). Not a
      § 5-1 requirement; it blocks because the alternative is a numbered,
      posted, archived invoice with nowhere to pay it
- [x] **Several kontonummer per company** (`CompanyBankAccount`), one of them
      the primary, and a per-invoice choice between them
      (`SalesDocument.bank_account_id`). The column it replaced could hold one
      account, so a business keeping its skattetrekk apart (skattebetalingsloven
      § 5-12) had nowhere to put the second one
- [x] **Peppol access point: Ademico Software** (Belgium, EEA), replacing
      Recommand on 2026-11-25. Supports both sending (default on `/faktura/`,
      with public SML/SMP recipient lookup) and opt-in receiving of supplier
      EHF invoices into `/innkommende/` via Ademico's webhook (a wall-clock
      aligned sweep every 30 minutes behind it, in place of the first
      per-minute poller), with direct booking and PDF bilag archiving
      (docs/integrations/peppol.md). Migrations `8d7b599c0754` and
      `c7e3b91a4f20`
- [x] **External customer readiness for Ademico PROD:** Peppol Service Agreement
      including Annex 2 Data Processing Agreement (EU hosting in AWS Ireland)
      countersigned 2026-11-25, first real send and webhook receive in PROD
      verified 2026-11-28 (`README.md`), OAuth2 credentials live 2026-12-01, and
      Ademico Software listed in `/personvern/` and `/databehandleravtale/`
      (`underdatabehandlere.ts`; see `docs/integrations/peppol.md`)
- [x] **Foreign-currency invoicing, overpayment handling, and credit-note refunds (2026-11-29, migration `e4b7c9d2f1a8`):**
      - Foreign-currency invoicing (`NOK`, `EUR`, `USD`, `GBP`, `SEK`, `DKK`, `CHF`, `CAD`, `AUD`, `JPY`, `PLN`, `ISK`, etc.) with `GET .../faktura/valutakurs` Norges Bank midkurs lookup + auto-fetch at issue, deterministic § 5-1-1 nr. 6 NOK VAT restatement (`totals.nok_restatement()`), SAF-T foreign-currency ledger lines on `1500` and `3xxx`, EHF/Peppol BIS Billing 3.0 `<cbc:TaxCurrencyCode>NOK</cbc:TaxCurrencyCode>` + dual `<cac:TaxTotal>` validated against OASIS UBL 2.1 XSD + CEN EN 16931 + Peppol BIS 3.0 Schematron, PDF «Mva i NOK» block (`nb`/`en`), and ISO 13616 IBAN / ISO 9362 BIC on `CompanyBankAccount` and `SalesDocument` (FEATURES.md #28)
      - Realized FX settlement (`8060 Valutagevinst` / `8160 Valutatap`, VAT-free, exact `1500` zeroing on final settlement), explicit customer overpayment booking (`allow_overpayment=true` -> excess to `2900 Forskudd fra kunder`), and credit-note refund booking (`POST .../faktura/{credit_note_id}/refusjon`, `Dr 1500` / `Cr 1920` capped at credit note total) (FEATURES.md #6, #28)
- [x] **Invoicing Suite v2 (2026-11-29, migration `d8a3f5c21e70`):**
      - Products register (`domain/produkter/`, `api/v1/produkter.py`, `/produkter/`) with product numbers, units, net/cost prices, SAF-T VAT codes, custom sales accounts, and invoice line quick-picker (FEATURES.md #24)
      - Line discounts (0..100 %) and document-level discounts (percentage or fixed NOK ex VAT allocated proportionally per VAT bucket), emitting UBL 2.1 `cac:AllowanceCharge` + `AllowanceTotalAmount` validated against XSD, CEN EN 16931 and Peppol BIS Billing 3.0 Schematron, matching voucher and PDF totals to the exact øre (FEATURES.md #27)
      - Partial kreditnota (`delkreditnota`): multiple credit notes per invoice up to cumulative remaining creditable gross total, reducing open receivables in `payments.settlements()` and carrying EHF `BillingReference` (FEATURES.md #27)
      - English invoice and credit-note PDFs (`language: "nb" | "en"`, optional customer default `Party.invoice_language`) keeping mandatory Norwegian § 5-1 legal disclosures, plus optional company logo (`PUT`/`DELETE .../faktura/logo`, sandboxed Pillow RGB JPEG normalisation, pure-Python PDF `/DCTDecode` Image XObject) (FEATURES.md #27)
      - Recurring invoice templates (`RecurringInvoice`, `/faste-fakturaer`, `maanedlig`/`kvartalsvis`/`halvaarlig`/`aarlig`) supporting manual draft generation (`generer` / `generer-forfalte`) as well as opt-in scheduled automation (`auto_utkast` / `auto_send` via EEA email or Peppol EHF, added 2026-12-16) with live PDF/email previews and human approval guards for AI agent keys (FEATURES.md #25)
- [x] **Purchase and expense approval flow (`attestering`, 2026-11-29, migration `f1a8b3d24e91`):**
      - Configurable per-company approval rules (`attestering_rule`), requests (`attestering_request`), and step audit log (`attestering_step`) in `domain/attestering/`, `api/v1/attestering.py`, `/attestering/`, and `/leverandorfaktura/` (FEATURES.md #36)
      - Deterministic priority matching by document kind (`leverandorfaktura`, `reise`, `alle`), Decimal amount bounds, supplier, and dimension value; single-step and two-person double approval (`to-trinns attestering`) enforcing distinct human approvers; optional payment blocking before approval (non-blocking default); `TravelClaim` approval sync; human-only enforcement on rule management and approve/reject while letting API keys submit documents for review
- [x] Validate generated EHF against the UBL 2.1 XSD, CEN EN 16931 1.3.16 and
      Peppol BIS Billing 3.0.21 Schematron in the test suite, with the official
      examples as a control. Every document Myntos produced failed at least one
      fatal rule before this; all fixed (docs/integrations/efaktura.md)
- [x] Fill `vat_registered` / `in_foretaksregisteret` / `organisation_form`
      from Enhetsregisteret during company setup instead of defaulting them to
      "not registered": `registrertIForetaksregisteret` is in the register's
      answer, so none of it is a guess
- [x] Exemption rules from Lov 19. juni 2026 nr. 39 verified against the
      adopted 29 September 2026 amendment to `bokføringsforskriften § 1-2`
      (documented in [integrations/efaktura.md](integrations/efaktura.md)): the
      `< 50 000 kr` exemption for non-VAT, non-accounting-obligated entities
      applies only when their invoicing system lacks built-in e-invoicing, so
      Myntos users still send EHF on domestic B2B sales (while B2C, foreign
      buyers, private sellers and non-ELMA buyers during 2027–2029 remain
      outside the mandate)

## Phase 2: Bilagsføring

- [x] PDF upload attached to a posted voucher, append-only archive
      (oppbevaringsplikt): magic-number validation, 25 MB cap, generated storage
      keys, SHA-256 stored, and no delete path anywhere in the application
      but the purge of a deleted company past its five years (docs/gdpr.md)
- [x] R2 storage backend with `jurisdiction=eu` in the endpoint, SigV4 signed
      over httpx (no boto3), verified against AWS's published test vector;
      blank or missing credentials fail at startup, not at the first upload
- [x] Accept images as well as PDF, including HEIC, and generate thumbnails.
      Originals byte for byte; derived copies stripped of EXIF/GPS and decoded
      in a sandboxed child process. No PDF thumbnails: that needs a native
      renderer, which was decided against
- [x] **Unified «Mottatt» inbox (EHF + email bilagsmottak)**
      (2026-11-25, FEATURES.md #12, [integrations/mottak.md](integrations/mottak.md),
      migration `d9f1a4c82b31`): top-level **Mottatt** tab (`/innkommende/`)
      combining received Peppol EHF invoices and per-company `@myntos.no` email
      invoice intake (`test@myntos.no`, falling back to `testas@myntos.no` when
      taken or reserved), a clear source toggle (Alle / Kun e-faktura / Kun
      e-postfaktura), sender identity & SPF/DKIM/DMARC authentication badges,
      optional strict allowlist mode, Cloudflare Email Worker
      (`infra/cloudflare/email-worker/`), and direct booking into the ledger +
      bilag archive (live in production)
- [x] Unique filenames per melding and Altinn 3 attachment validation rules
      (`integrations/altinn/attachments.py`, wired into MVA, skattemelding and
      årsregnskap uploads, 2026-11-29)

## Phase 3: SAF-T Financial export (legal requirement)

- [x] Version-parameterized SAF-T export: **v1.30** (usable until
      2026-12-31) and **v1.40** (mandatory for periods from 2027-01-01),
      selected by financial year; vendored XSDs + official examples as
      fixtures (github.com/Skatteetaten/saf-t, which carries no licence file);
      own cross-reference validation that blocks the download (Altinn only
      checks the XSD): `myntos.saft`, `/saft/`, docs/integrations/saf-t.md
- [x] Opening-balance import (`/inngaende-balanse/`, typed or saldobalanse
      CSV) and årsavslutning (`/arsavslutning/`) for AS and ENK, with a year
      lock and a logged reopening. SAF-T takes opening balances from them
      (migration `c3f9a2d71e58`)
- [x] **AS dividends (`8920`/`2800` provision and `2800`/`1920` payout) and loan register (`/laan/`), built 2026-11-29** (`domain/laan/`, `api/v1/laan.py`, migration `f2a8c4e71b90`, skill `myntos-laan`, FEATURES.md #42): `ordinaert`, `tilleggsutbytte` and `ekstraordinaert` dividend resolutions with immutable `LAAN` vouchers, partial/full payouts, reversals, ENK refusal (`2060` pointer), and `plan_closing` handling for `8920`, alongside bank/shareholder loan amortization schedules (`annuitet`/`serie`/`avdragsfritt`), drawdowns and instalments
- [x] Deferred tax (`utsatt skatt` `1070`/`2120`/`8320`, 22 % temporary-difference
      closing lines in `arsavslutning`, migration `c430d6e1a403`) and archiving
      the old system's saldobalanse as an append-only PDF bilag on the `IB`
      voucher (`domain/arsoppgjor/saldobalanse_pdf.py`, 2026-11-29)
- [ ] An accountant's review of the disposition rules, and of leaving the
      opening voucher out of SAF-T's entries
- [x] `Owners` in MasterFiles sourced from `aksjeeierbok` (zero natural-person
      fødselsnummer, validated against SAF-T v1.30 and v1.40 XSDs, 2026-11-29)
- [x] Deleting a company (`/slett-selskap/`): SAF-T for every year first,
      empty books deleted at once, books with entries locked until 31 December
      five years after their last year (bokføringsloven § 13) and purged the
      day after, files included; an owner can open them again until then.
      Migrations `e8b1c5d07a42` and `f4a9d2c63b18`, the second so deleted
      books never stop the same orgnr being set up again (docs/gdpr.md
      § Deleting a company)
- [x] § 7-5 compliance features: bokføringsforskriften § 7-5 EEA storage
      notification-letter generator (TXT/PDF) and full-data repatriation ZIP
      export with SHA-256 manifest (`saft/repatriation.py`, `/saft/`,
      `beta 1.4.2`)
- [x] **Reconciliation center, auditor documentation ZIP, guided tax bookings,
      and free Brreg/VAT counterparty warnings** (2026-11-29, FEATURES.md #39,
      #41, #43, zero migrations):
      - `domain/parter/warnings.py`, `GET`/`POST .../parter/registerkontroll`,
        `/parter/`: non-blocking Enhetsregisteret compliance warnings for
        `konkurs`, `slettet`, `under_tvangsavvikling`, `under_avvikling`, and
        non-VAT-registered suppliers (`ikke_mva_registrert`, mval. § 8-1),
        single and batch (up to 50 parties), with graceful outage fallback
      - `domain/avstemming/skatt_booking.py`, `POST .../avstemming/forskuddsskatt`,
        `POST .../avstemming/skatteoppgjor/forhandsvis`,
        `POST .../avstemming/skatteoppgjor`: guided preview and immutable
        VAT-free `BILAG` booking for AS (`2540` / `2500` / `8300` / `8050` /
        `8150` / `1920`) and ENK (`2060` / `1920`), period-lock enforced
      - `domain/avstemming/service/`, `export.py`, `GET .../avstemming`,
        `GET .../avstemming/dokumentasjon.zip`, `/avstemming/`, skill
        `myntos-avstemming`: 6 deterministic checks (bank `1920`, customer
        `1500`, supplier `2400`, VAT `2700`-`2740`, payroll/A07/feriepenger
        `5000`/`2600`/`2770`/`2940`, corporate tax `2500`/`2540` + opt-in
        Skatteetaten Krav og betalinger) and auditor ZIP (A4 PDF + 5 Norwegian
        Excel CSVs + SHA-256 `manifest.json`), read-only accessible to `revisor`

## Phase 4: MVA (VAT)

- [x] MVA calculation per SAF-T code; aggregation to MvaSpesifikasjonslinje
      (`domain/mva/melding`), with the exclusion list, each code reported the
      way Skatteetaten's examples report it (sales with basis and rate,
      deductions negative and bare, reverse charge on both sides), and the XML
      validated against the published XSD in the test suite
- [x] The official code list, checked against `mvaKodeSAFT.xml`: 33 is 12 %
      and 32 is fish, which the seed had backwards (migration `e1cb264f0c44`
      renames in place). Added 12, 14, 15, 32, 51, 84, 85, 88, 89, 91, 92, and a
      payment category for border VAT on a tollpass (`mva_innforsel`, code 14)
- [x] Periods and deadlines (`domain/mva/periods`): two-monthly, monthly,
      yearly; alminnelig and primærnæring; a setting per company
- [x] ID-porten OIDC flow (`auth/idporten`) + Altinn token exchange
      (`integrations/altinn/tokens`): PKCE, `private_key_jwt` client
      authentication, and the `acr` claim checked rather than merely requested
- [x] The HTTP routes, and where a government token lives between the callback
      and the submission (`api/v1/skatt`, `auth/idporten/vault`,
      `government_login_attempt`). What was decided, and why:
      - **A row, not process memory.** The token must survive a restart or a
        deploy between the callback and the submission (`./update.sh` restarts
        the unit), the same reasoning `OAuthLoginAttempt` records
      - **A separate table from the sign-in flow.** One table would let a
        government callback complete a sign-in, or the reverse. A Myntos session
        is never evidence of anything to Skatteetaten, so the two never share a
        row
      - **Encrypted with Fernet, and no key means the feature is off** rather
        than the token being stored readable. It authorizes filing in a named
        person's name
      - **Bound to the user who started the flow**, expiring at ID-porten's own
        `exp`, single use. A leaked callback URL cannot attach a government
        identity to another account
      - The `acr` check happens once, at the callback, so nothing downstream has
        to remember to verify what it is trusting
- [x] Validation API → Altinn 3 instance flow → feedback, wired end to end
      (`api/v1/mva`): check, file exactly the checked bytes, refuse when the
      ledger moved, record a failure halfway instead of rolling it back, store
      the three documents and read the KID out of betalingsinformasjon. The
      envelope is now PUT into the element the app creates, which the client
      used to POST beside it
- [x] Settlement: the period's 2700 and 2710 moved onto 2740 on filing; a
      correction settles only the difference
- [x] Review-and-confirm UI (`/mva/`): every line, the backend's blockers,
      Skatteetaten's findings, and a confirmation naming the company, the
      period and the amount
- [x] **Live in production (2026-11-02):** first real MVA-melding validated
      and filed through Altinn in production («Sendt og mottatt»,
      `docs/integrations/mva.md`). In TT02, validation answered 2026-10-10 on
      `idporten-api-test.sits.no` and still lacks a TT02 MVA-registered test
      organisation from Skatteetaten's SBS support
- [x] `spesifikasjon` in the ledger (`/mva-justeringer/`): uttak, tap på krav,
      justering and tilbakeføring, shaped as in Skatteetaten's
      eksempelMedAlleTilfeller.xml and validated against the XSD
- [x] The Maskinporten lookups: `mvaregisteravgiftssubjekt` (`GET …/mva/registerstatus`)
      and `mvameldinginnsendingstatus` (`GET …/mva/innsendingsstatus`),
      `integrations/skatteetaten/mva_lookup/` and `/mva/` (2026-11-29)
- [x] `omvendtAvgiftsplikt` meldingskategori for non-VAT-registered companies
      buying foreign services (mval § 3-30, quarterly terms, reverse-charge
      output VAT validated against Skatteetaten's MVA XSD, 2026-11-29);
      `kompensasjon` if asked
- [x] Public holidays in deadlines (**built 2026-11-29**, `core/holidays.py` with
      fixed and Computus Easter-based Norwegian public holidays under lov om
      helligdager og helligdagsfred, wired via `next_norwegian_business_day`
      into both `domain/mva/periods.py` and `domain/frister/rules.py`; plus
      revocable per-company iCal `.ics` subscription feed on `/frister/`,
      migration `b4e7d2c19a53`)

## Phase 5: Skattemelding + næringsspesifikasjon

- [x] Build næringsspesifikasjon from the ledger (formats per
      github.com/Skatteetaten/skattemeldingen, api-v2), **for an AS, built
      2026-10-22** (`backend/src/myntos/skattemelding/`): the posts from each
      account's post for the year, the saldo groups a–j from the
      anleggsregister, the permanent differences and the equity
      reconciliation, against the year's XSD
- [x] Fetch the current skattemelding, validate + submit, receipts, **built
      2026-10-22** and run end to end in TT02 (validated 2026-10-21, filed and
      answered 2026-10-22). All of it on the person's ID-porten login, on the
      Skattemelding page; an agent asks through «Godkjenning». A company with a
      revisor stops at `Task_2Revisor` for the revisor to confirm in
      Skatteetaten's viewer, which is tested against stubs only: the synthetic
      AS has none. See skatteetaten.md (Filing from Myntos). Production needs
      the three settings named there in `.env` before the page offers filing
- [x] **Enkeltpersonforetak (ENK) skattemelding and næringsspesifikasjon, built
      2026-11-28** (`skattemelding/personlig.py`, `skattemelding/naeringsspesifikasjon/`,
      `api/v1/skattemelding/`, `/skattemelding/`, `/frister/`): vendored
      `skattemelding_v13`/`v14` XSDs and ENK code lists (`naeringstype`,
      `skjermingsgrunnlagstype`, `satserIFormuesOgInntektsskatt`),
      `ingenRegnskapsplikt` (or `fullRegnskapsplikt` > 20M assets) with
      auto-derived post omission and `spesifikasjonAvOmloepsmiddel` (including
      `buskap.year_count`), `beregnetPersoninntekt` and
      `spesifikasjonAvSkjermingsgrunnlag` (skatteloven § 12-10 ff.), private
      withdrawals/injections (`2055`/`2060`) in equity reconciliation, personal
      skattemelding merge on owner's fødselsnummer preserving all personal items
      untouched, and default `ikkeKomplett` hand-off to skatteetaten.no (or
      `komplett`). Pending live TT02 ENK smoke test
- [x] Real estate and shares `formue` values (distinct from book value) +
      securities register (`/verdipapirer/`, `domain/verdipapirer/`, migration
      `c430d6e1a403`), farm special cards (`jordbrukskonto`,
      `skogOgToemmerkonto`), saldo groups beyond a-j (`c2` nullutslipp 30 %,
      linear and non-depreciable assets), PDF attachments (`skattemelding-vedlegg`
      via `integrations/altinn/attachments.py`), and Skatteetaten >10 MB async
      validation job API (`POST …/kontroll` HTTP 202 + `GET …/validering-jobb/{job_id}`,
      2026-11-29)
- [ ] The revisor path once in TT02, with a synthetic AS that has one
- [x] Regnskapsfører/multi-client: Altinn 3 systembruker (phase 0b), read-only
      `revisor` role, `/klienter/` portfolio overview, `/byraa/` bureau
      workspace, and Altinn 3 client delegations (`GET /api/v1/skatt/altinn/klienter`)
      replace retired Altinn 2 delegation (live tilgangspakker re-verification
      tracked in phase 0b above)

## Phase 6: Årsregnskap til Regnskapsregisteret

"Regnskapsmelding" is not a live API (July 2026); the real channel is
Brønnøysundregistrene's **maskinell innrapportering** (see
[integrations/aarsregnskap.md](integrations/aarsregnskap.md) and
docs/integrations/skatteetaten.md). **Built 2026-11-28** (migration
`c9f3a7d21e40`, `/aarsregnskap/`, skill `myntos-aarsregnskap`):

- [x] Resultatregnskap, disponeringer and balanse computed from the closed
      financial year with comparative prior-year figures (automatic from prior
      year in Myntos, plus manual whole-NOK overrides when prior year was kept
      elsewhere), mandatory small-company notes (regnskapsloven § 7-35 ff.)
      plus editable custom notes, board and general-meeting minutes PDFs, and
      RR-0002 + RR-0002-U XML validated against Brønnøysundregistrene's
      official XSDs (both current live and stricter January 2027 schemas)
- [x] Altinn 3 client for Brønnøysundregistrene's `brg/aarsregnskap-vanlig-202406`
      app (`backend/src/myntos/integrations/aarsregnskap.py`), reusing our
      Maskinporten/Altinn plumbing (`altinn:instances.read/write` and system
      resource `app_brg_aarsregnskap-vanlig-202406`)
- [x] Two-step fill-with-systembruker (`POST .../aarsregnskap/klargjor`) +
      **sign with ID-porten** (`POST .../innsendinger/{id}/signer`, which
      auto-submits and legally attaches the board member's fødselsnummer), plus
      direct ID-porten flow, status polling, document archiving, partial-failure
      persistence, `key_send` approval holds, and `/frister/` status integration
- [ ] Live TT02 verification of `brg/aarsregnskap-vanlig-202406` once migration
      `c9f3a7d21e40` is deployed and `ALTINN_AARSREGNSKAP_APP_URL` is set

## Phase 7: Agents and the public API

Rules decided 2026-10-10 in [agents-and-api.md](agents-and-api.md); they apply
to every feature from now on, not only to this phase.

- [x] The rules: one public API, a skill per feature, keys per person per
      company, single-use connection keys exchanged for rotating refresh
      tokens, what a key may never do, two-step irreversible writes
- [x] Keys and the exchange (built 2026-10-11, deployed 2026-10-22; migration
      `9d2b6f4e1a37`): the company's switch, connection keys,
      `POST /api/v1/agent/token`, rotation with reuse detection, revocation,
      the gate that holds every route to a declared key scope, the key recorded
      on vouchers, the Tilgang card, the mails, `llms.txt` and the
      `myntos-connect` skill. Gaps in [agents-and-api.md](agents-and-api.md#gaps)
- [x] The test that holds every new route to the rules
      (`backend/tests/test_agent_surface.py`) and the skill template
      (`docs/agents/README.md`); the routes that predated it stood on two lists
      that only shrank
- [x] The front door (built 2026-10-21, deployed 2026-10-22): both lists empty (a
      description on every older route, and a skill for each route a key may
      call), the feature skills, and the OpenAPI document published at
      `https://api.myntos.no/api/v1/openapi.json`, production included
- [x] Server integration keys for invoicing (`FAKTURA_INTEGRATION`, migration
      `f5c2a8d19e74`, `api/v1/integration_keys.py`, `beta 1.4.1`)
- [x] OAuth 2.1 with PKCE and a remote MCP server, so agents connect without a
      pasted key (**built 2026-11-30**, Wave 8 `/oauth-godkjenn/`,
      `POST /api/v1/mcp`, `FEATURES.md #54`)
- [x] Outbound webhooks (built 2026-11-29; migration `e4b9c1a73f20`,
      `domain/webhooks/`, `api/v1/webhooks.py`, `/webhooks/`): SSRF-safe public
      HTTPS endpoints, Fernet-encrypted `whsec_...` signing secrets shown once
      on create/rotate, HMAC-SHA256 signed non-PII event payloads, live
      post-commit event dispatch across 12 accounting and Open Banking events
      (`faktura.utstedt`, `faktura.betalt`, `faktura.kreditert`, `faktura.sendt`,
      `bilag.bokfort`, `leverandorfaktura.bokfort`, `leverandorfaktura.betalt`,
      `innkommende.mottatt`, `periodelas.endret`, plus PSD2 bank events), test-ping, delivery history
      with manual retry (`send-pa-nytt`), public event catalog
      (`GET /api/v1/webhooks/events`), admin/owner-only (closed to API keys)
- [x] Developer portal & API DX upgrade (built 2026-11-29; migration
      `e651f8a3c615`, `api/openapi.py`, `auth/idempotency.py`,
      `frontend/src/pages/api.astro`, `frontend/src/lib/apiexplorer.ts`):
      OpenAPI 3.1 craftsmanship (short collision-free ASCII `operationId`s,
      `components.securitySchemes`, 7 `x-tagGroups`, shared error/approval
      schemas, 100% rich route docs), public `/api/` developer portal with
      tabbed quickstarts, zero-CDN interactive OpenAPI explorer, live
      `GET /api/v1/meta/errors` catalogue, opt-in `Idempotency-Key` (24 h
      replay + 409 conflict detection), `X-Request-Id` & `X-RateLimit-*`
      headers, CORS `expose_headers`, direct `GET` lookups for
      `bilag/{voucher_id}`, `parties/{party_pk}`, `produkter/{product_id}`,
      rich filtering on `parties`/`faktura`/`cashflow`/`bilag`/`kontoplan`, and
      atomic batch manual voucher posting (`POST .../manuelt-bilag/batch`)
- [x] Interactive Kontohjelp, Regnskapsordbok and in-app contextual help drawer
      (built 2026-11-29, zero DB migrations; `domain/kontohjelp/`,
      `api/v1/kontohjelp.py`, `/kontohjelp/`, `? Hjelp` drawer in
      `BaseLayout.astro`, skill `myntos-kontohjelp`, FEATURES.md #55): public
      and company-aware NS 4102 «Hvilken konto?» search (63 scenarios, 40
      glossary terms, live kontoplan + AS/ENK + MVA enrichment) and per-route
      in-drawer help article reader over `/llms/help/...` with keyboard
      shortcut `?`
- [x] Developers: sandbox companies (**built 2026-11-30**, Wave 8 `/utvikler/`,
      `FEATURES.md #54`)

## Phase A: Analyse

Started 2026-11-26. How the business is going, as figures and charts read off
the books, with KI reading every voucher in the background for the company
that has it on, and two reviews a person starts. The plan, the contract between
the work packages and what each left out live in the private `myntos-ki` plugin (`myntos-ki/docs/analyse.md`).

- [x] WP1: `/ki/` linked from where KI is used, the company menu, the
      «Funksjoner» dropdown and the footer (2026-11-26)
- [x] WP2: the figures (`GET …/analyse`, the datasets, the sentences) and the
      `myntos-analyse` skill (2026-11-26)
- [x] WP3: the chart kit, `lib/charts.ts` (2026-11-26)
- [x] WP4: the `/analyse/` page, «Analyse» in the top bar in place of «KI»,
      its help article (2026-11-27)
- [x] WP5: the KI data layer, summaries and tags on every voucher, with no
      route yet (2026-11-26)
- [x] WP5b: the page with tags: the pies by what a cost was for, the line
      while KI reads (2026-11-27)
- [x] WP6: «Dyp KI-analyse» (2026-11-27)
- [x] WP7: «KI-revisor» (2026-11-29)
- [x] WP8: afterwards («Slett KI-analysene» owner deletion, `rydding` vocabulary
      consolidation, bounded `free`-level staleness top-up, `/drift/` KI-analyse
      aggregate metrics; 2026-11-29)
- [x] Multi-month Cash Flow Forecast (`likviditetsprognose`, FEATURES.md #45,
      2026-11-29): zero-migration live derivation in `domain/likviditet/` and
      `api/v1/likviditet.py` (`GET …/likviditet` and `…/likviditet/csv`, open
      to `KEY_READ` and `revisor`/`viewer`), `/likviditet/` page with
      30/60/90/180-day horizon, toggles for recurring invoices / payroll / MVA,
      overdue items separation, negative-balance warnings, SVG charts via
      `lib/charts.ts`, 90-day dashboard tile on `/`, and skill
      `myntos-likviditet`

## Phase L: Landbruk, an add-on for farms

Started 2026-10-12, after a farmer told the owner that Tripletex handles farms
badly. Myntos stays a program for everyone: a farm gets an add-on on top, and
nothing in it changes what other companies see. The rules are in
[landbruk.md](landbruk.md); the rest of the gap is the Landbruk section of
[FEATURES.md](FEATURES.md). A pilot farm (ENK) has offered to run Myntos beside
its current system, with its accountant checking the books and the year-end.

- [x] Composite entries for everyone (`POST …/cashflow/sammensatt`, the
      «Del opp i flere linjer» editor on `/kontantstrom/`): one payment, one
      line per trade, each with its own category and VAT. Migration
      `cddd50896de9` (`gl_transaction_line.entry_type`)
- [x] The add-on and its switch (`company.landbruk`, on by næringskode 01/02
      unless a person says otherwise; `GET`/`PUT …/landbruk`, the «Landbruk»
      card on `/kontoplan/`)
- [x] 69 accounts from NIBIO's Landbrukets kodesystem 1.3.6, each with its
      næringsspesifikasjon post; farm categories with the farm VAT rates (milk,
      slaughter, live animals and grain at 25 %), the settlement deductions,
      a category per tilskudd, skogfond
- [x] Settlements read as sales: `issued_by_buyer` in the bilag reader, and
      the model told so for farm books
- [x] Skill `myntos-landbruk`, help area `farming`
- [x] The opening balance read from the old program's SAF-T file
      (`POST …/inngaende-balanse/saft`), checked end to end on the farm's own
      Tripletex files (`regnaskaps_tests/saft_pilot.py`); the pilot's bilag as
      fixtures in `regnaskaps_tests/` with their FASIT
- [x] The year's vouchers from the same file (`POST …/saft/bilag`) and the
      parallel run's check (`POST …/saft/sammenligning`), page
      `/tidligere-program/`. On the farm's 2026 file: 596 vouchers, no
      difference in any account, party or VAT term, each filed term's melding
      equal to Tripletex's settlement
- [x] The books from the SAF-T files on the server, earlier years too
      (`POST …/saft/innlesing`, page `/tidligere-program/`), and every voucher
      on `/bilag/`: after the farmer uploaded the files and could not find the
      vouchers (2026-10-13)
- [ ] **The pilot.** The parallel run starts from 1 January 2026, with
      January to the export day brought over from Tripletex's file. In
      production: the farm's company set up and the opening balance posted
      (the accountant's review of the groupings and of the bank on 2390 first),
      the year's vouchers imported, then every new bilag entered in both and a
      fresh Tripletex file compared after each VAT term. Tripletex files every
      VAT return during the run. Also the accountant's review of booking
      omsetningsavgift with the sale's VAT
- [x] Two VAT returns in one company (FEATURES 23b, 2026-10-15): the card
      «Den andre meldingen» on `/mva/`, a line in the melding of its account,
      each settled on its own; terms the previous program filed marked «Sendt
      fra et annet program», proposed from its settlement vouchers. Migration
      `6c1f9e3a7d52`. Proportional input VAT split (`forholdsmessig fradrag`)
      shipped in Wave 8 (`/toll-og-mva/`)
- [x] Manual journal entries for the year-end adjustments (FEATURES 23a,
      `/manuelt-bilag/`, 2026-10-15)
- [x] Dimensions for everyone (FEATURES 37, 2026-10-15): avdelinger,
      prosjekter, one value per dimension on a line, the result per value by
      month (`…/dimensjoner`, page `/avdelinger/`, skill `myntos-avdelinger`);
      for a farm NIBIO's driftsgrener and avdelinger to pick from, and the
      avdeling in Tripletex's account ids brought along. Migration
      `a8d3f61c2b97`. Physical quantities per driftsgren shipped in Wave 9
      (`#58`, `/toll-og-mva/`)
- [x] The year-end count of livestock, own feed and bought stock at the
      takseringsregler (`…/landbruk/telling`, page `/buskap/`), and private
      uttak at the norms with the VAT per melding (`…/landbruk/uttak`, page
      `/private-uttak/`), each a stored list behind one voucher; skill
      `myntos-landbruk-arsoppgjor`. Migration `d2f6a8c41e57` (2026-10-15).
      2025 and 2026 rates (`FOR-2026-12-09-2755` / `FOR-2026-12-16-2869`) are
      in `takseringsregler.py`, and `kår` (a-melding) shipped in Wave 6 (`#72`)
- [x] Fixed assets with the farm rules (FEATURES 7, 2026-10-15): the
      anleggsregister and the year's saldoavskrivning (`…/anlegg`, page
      `/anlegg/`, skill `myntos-anlegg`, [anlegg.md](anlegg.md)), husdyrbygg
      6 %, investeringstilskudd and the tax-free ones. Migration `c7a4e2f91b38`
- [x] The næringsspesifikasjon with the jordbrukskonto (§ 14-82), tømmerkonto
      (§ 14-81) and jordbruksfradrag (§ 8-1 + spouse split) cards (FEATURES 2,
      2026-11-29): `domain/arsoppgjor/skattekort.py`, `…/landbruk/skattekort`,
      `/buskap/#skattekort` + `/skattemelding/`, XSD-validated for 2025/2026.
      Migration `d8f3a1c57e24`
- [ ] The decision on Landbrukets Dataflyt (about 325 000 kr a year;
      [integrations/landbrukets-dataflyt.md](integrations/landbrukets-dataflyt.md))
- [x] Bank import: split a bank line straight into a composite entry
      (`POST …/bank/linjer/{line_id}/sammensatt`, «Del opp i sammensatt bilag»
      on `/bank/`, 2026-11-29), rather than registering the settlement first
      and matching it after

## Pipeline (Wave 5+: Competitor parity)

Added 2026-11-30 from the refreshed competitor gap audit in
[FEATURES.md](FEATURES.md). Ordered by dependency and switcher impact; every
item ships as a public `/api/v1` feature with agent skills, help articles and
`llms.txt` entries per CLAUDE.md rule 8.

### Wave 5: Live bank, bill payments & EEA outbound delivery

- [x] **EEA outbound transactional email delivery** (`FEATURES.md #69`, built
      2026-11-30, `core/doc_mail.py`, `api/v1/dokument_portal/`,
      `/massefakturering/`): dedicated EEA-compliant SMTP/HTTP document mailer
      with audit log (`document_email_log`) for customer invoices, credit notes,
      quotes, reminders and payslips (separate from Cloudflare non-accounting
      account mail; awaits production EEA SMTP/HTTP credentials)
- [x] **Live bank integration / PSD2 feed** (`FEATURES.md #9`, built
      2026-12-12, `integrations/ztl/`, `ztl_service/`, `ztl_sync.py`,
      `api/v1/open_banking_ztl/`, `/organisasjon/#bankintegrasjon`, `/bank/`,
      `/leverandorfaktura/`, `/lonn/`, `/mva/`, `/meldinger/`, `/likviditet/`,
      `/avstemming/`, `/klienter/`): full ZTL Payment V2 integration with 90
      Norwegian banks, live balances, scheduled AIS sync (PSD2 RTS Art. 36(5)
      max 4/day), direct BankID domestic/FX/payroll/supplier/MVA/tax payments,
      `EndToEndId` 1-click booking, signed webhooks, and paid-plan production
      gating (while `camt.053`/OCR/`pain.001` remain `0 kr` forever; see
      [integrations/ztl.md](integrations/ztl.md))
- [x] **Multi-bank-account GL mapping, FX bank accounts & credit lines**
      (`FEATURES.md #73`, built 2026-11-30, `domain/bank/`, `/betalinger/`):
      each `CompanyBankAccount` maps to its own GL account (`1920`, `1921`,
      `2390` driftskreditt) & currency, compares statement closing balances
      against that GL account, imports FX `camt.053` statements with Norges Bank
      rates, and splits one posted voucher across multiple bank lines (many-to-one)
- [x] **In-app payment initiation (`remittering`) & ISO 20022 `pain.001`**
      (`FEATURES.md #11`, `#72`, built 2026-11-30, `domain/bank/pain001.py`,
      `api/v1/bank_payments.py`, `/betalinger/`): payment batches for supplier
      invoices, payroll nettolønn, forskuddstrekk, AGA, MVA & tax with human
      four-eyes approval, ISO 20022 `pain.001.001.03` XML export and `pain.002`
      status feedback import (and direct BankID transmission via PSD2 `#9`)
- [x] **Nets OCR / `camt.054` automated incoming KID matching**
      (`FEATURES.md #16`, built 2026-11-30, `domain/bank/ocr.py`, `/betalinger/`):
      Nets OCR Giro fixed-width & ISO 20022 `camt.054` XML parser with automatic
      KID matching and 1-click booking against open customer invoices (direct
      Nets feed awaits commercial OCR agreement)
- [x] **Foreign-currency supplier invoices (`2400`) & year-end FX revaluation**
      (`FEATURES.md #74`, built 2026-11-30, `domain/leverandor/revaluation.py`,
      `/leverandorfaktura/`): full non-NOK supplier invoices & credit notes on
      `2400`, Norges Bank midkurs, realized agio (`8060`) / disagio (`8160`) on
      settlement, and year-end unrealized FX revaluation (`valutavurdering`)

### Wave 6: Timelister, absence (`ferie og fravær`) & full payroll/HR

- [x] **Employee timesheets (`timelister`), clock-in/out, approval & payroll
      transfer** (`FEATURES.md #70`, built 2026-11-30, `domain/timer/timelister/`,
      `/timelister/`): Mon–Sun weekly timesheet grid per `Employee`, live
      stopwatch (`stempling`), manager approval & period locking, overtime types
      (50 % / 100 % / evening / weekend), flexitime/timebank (`avspasering`),
      and 1-click transfer of approved hours directly into `/lonn/` payroll runs
- [x] **Vacation, sick leave & absence management (`ferie og fravær`)**
      (`FEATURES.md #71`, built 2026-11-30, `domain/fravaer/`, `/fravaer/`):
      live `feriesaldo` with carryover, employee absence requests & approvals
      (`ferie`, `egenmelding`, `sykemelding`, `omsorgsdager`, `permisjon`),
      16-day arbeidsgiverperiode & statutory week 4/7/26/52 follow-up alerts,
      and 1-click NAV refund claim drafts
- [x] **Digital NAV Inntektsmelding & Sykmelding integration**
      (`FEATURES.md #76`, draft/XML/PDF built 2026-11-30; live NAV LPS APIs
      built 2026-12-13, `integrations/nav/`, `domain/fravaer/nav_sync.py`,
      `/fravaer/`): live Maskinporten systembruker sync of digital `sykmelding`
      (1-click import to absence register + human-only official PDF) and
      `forespørsler` across all three NAV LPS APIs (`nav:helseytelser/sykepenger`,
      `nav:inntektsmelding/foreldrepenger`, `nav:inntektsmelding/sif`), NAV
      A-inntekt 3-month comparison, direct submission (including self-initiated
      omsorgspenger refund claims), async status polling, and manual XML/PDF
      fallback (operational rollout: run `systemregister.update_system` for
      `938193045_myntos` so companies can approve the four `nav_*` resources)
- [x] **Complete Norwegian payroll depth (`lønn` extensions)**
      (`FEATURES.md #72`, built 2026-11-30, `domain/lonn/benefits.py`,
      `api/v1/ansattportal/`, `/lonn/`, `/min-lonn/`): taxable benefits in kind
      (`naturalytelser`: EKOM, firmabil, forsikring, fri bolig) wired into tax,
      AGA & A-melding; wage garnishments (`utleggstrekk`, `bidragstrekk`,
      fagforeningskontingent) with balance tracking; custom `lønnsarter`,
      `styrehonorar`, `frilanser` & `kår`; and employee self-service portal
      (`/min-lonn/`)
- [x] **HR & personnel module (`HR / personal`)** (`FEATURES.md #85`, built
      2026-11-30, `domain/hr/`, `/hr/`): employee `personalmappe`, post-July-2024
      aml. § 14-6 employment contract PDF generator, onboarding/offboarding
      checklists, certificate expiry tracking, company equipment register and
      next-of-kin records

### Wave 7: Delivery channels, collections, project accounting & budgeting depth

- [ ] **B2C invoice delivery channels** (`FEATURES.md #29`): eFaktura 2.0 /
      Vipps eFaktura, AvtaleGiro direct debit, SMS payment notices, and printed
      postal letter dispatch (requires commercial agreements with Nets/Mastercard,
      Vipps MobilePay, SMS & print/postal partners)
- [x] **Customer invoice & quote portal (`fakturalenke`)**
      (`FEATURES.md #30`, `#26`, built 2026-11-30, `domain/faktura/portal.py`,
      `/vis-dokument/`, `/massefakturering/`): opaque 256-bit share links for
      invoices and quotes with PDF/attachment download, read receipts, and
      1-click online quote acceptance (optional Vipps/card Pay button awaits `#29`)
- [~] **Scheduled auto-purring & debt collection API hand-off**
      (`FEATURES.md #15`): per-company auto-purring schedules (`auto_purring_plan`)
      and structured inkasso export bundles built 2026-11-30 (`/massefakturering/`);
      live API hand-off to Kravia/Kredinor/Intrum/Svea awaits partner contracts
- [x] **Mass invoicing, customer groups, extra attachments & delivery notes**
      (`FEATURES.md #25`, `#26`, built 2026-11-30, `domain/faktura/mass/`,
      `pakkseddel.py`, `/massefakturering/`): customer groups (`kundegrupper`),
      batch draft mass-invoicing, custom extra invoice PDF attachments, and
      printable A4 `pakkseddel` PDFs
- [x] **Full project accounting & profitability (`prosjektregnskap`)**
      (`FEATURES.md #78`, built 2026-11-30, `domain/timer/prosjekt.py`,
      `/timer/`): fixed-price (`fastpris`) and a-konto milestone invoicing, NOK
      budgets, employee internal cost rates (`kostpris`), real-time gross margin
      (`dekningsbidrag`), WIP valuation and sub-project hierarchy rollups
- [x] **Foreign travel per diem, FX outlays, GPS kjørebok & AutoPASS**
      (`FEATURES.md #79`, backend built 2026-11-30, mobile GPS kjørebok &
      private outlays built in `myntos-mobile`): state foreign travel per diem
      (`utenlandsdietter`), foreign-currency outlays at Norges Bank midkurs,
      AutoPASS CSV import (`domain/reise/`, `/reise/`), and native GPS kjørebok
      in `myntos-mobile`
- [x] **Corporate credit card feeds (`firmakort`)** (`FEATURES.md #77`, built
      2026-11-30, `domain/firmakort/`, `/firmakort/`): Eurocard / DNB / Nordea /
      Pleo / Mynt CSV import, receipt matching, missing-receipt tracker, booking
      on `2385`/`1920`, and monthly settlement
- [x] **Balance sheet, liquidity & dimension budgets + scenarios**
      (`FEATURES.md #80`, built 2026-11-30, `domain/budsjett/`, `/budsjett/`):
      multiple budget scenarios, department/project dimension budgets, and
      `resultat` / `balanse` / `likviditet` budgets with variance & CSV/PDF export
- [ ] **Electronic BankID signing (`e-signering`)** (`FEATURES.md #81`, **parked
      for now**, 2026-12-13): native BankID signing for board/general-meeting
      minutes, employment contracts, engagement letters and customer
      quotes/agreements (moved away from BankID signing for now; printable PDFs
      and online quote acceptance cover the workflow without a broker)

### Wave 8: AI automation, bureau workspace, tax edge cases & ecosystem

- [x] **Opt-in automatic posting of incoming invoices & EHF line coding**
      (`FEATURES.md #46`, built 2026-11-30, `domain/mottak/autopost/`,
      `/autopost/`): strictly off by default per company, per-supplier EHF/line
      coding rules, confidence & amount ceilings, deterministic accounting checks,
      and full audit log
- [x] **Actionable AI assistant inside `/ki/` chat** (`FEATURES.md #51`, built
      2026-11-30, optional `myntos-ki` plugin `chat_actions`, `/ki/`): prepare invoice, quote,
      cashflow and manual-voucher drafts from KI chat with human confirm-before-
      execute cards and logged execution history
- [x] **Accounting firm / bureau workspace (`byråfunksjonalitet`) & passkeys**
      (`FEATURES.md #82`, `#19`, built 2026-11-30, `domain/byraa/`,
      `auth/passkeys.py`, `/byraa/`, `/konto/`): AML/KYC/PEP & beneficial owner
      assessments, GRFS `oppdragsavtale` A4 PDFs, period/year-end checklists,
      voucher-level comments, pure-Python WebAuthn passkeys, and mandatory 2FA
      policy per company (live BankID activation awaits Idura onboarding)
- [x] **Customs declarations (`tolldeklarasjon`)** (`FEATURES.md #40`, register/import/booking
      built 2026-11-30; live Altinn 3 Correspondence pull built 2026-12-13,
      `integrations/altinn/correspondence.py`, `domain/skatt_ekstra/toll/`,
      `/toll-og-mva/`): customs declaration register, XML/CSV/ZIP import with
      automatic export (`utførsel`) filtering and multi-line TVINN summation,
      live monthly Tolletaten `deklarasjonsoversikt-altinn3` pull via Altinn 3
      Correspondence API (`altinn:correspondence.read` + Altinn token exchange),
      and 1-click booking of import VAT codes `81`–`85` (operational rollout:
      tick `altinn:correspondence.read` on prod Maskinporten client `a7693ab9`
      and run `systemregister.update_system` for `938193045_myntos`)
- [x] **MVA compensation, proportional input VAT split, OSS/VOEC & per-næring/
      kommune assets** (`FEATURES.md #23b`, `#83`, built 2026-11-30,
      `domain/skatt_ekstra/mva_ekstra.py`, `/toll-og-mva/`): automated
      `forholdsmessig fradrag`, `momskompensasjon`, EU OSS/VOEC summary, and
      per-næring / per-municipality fixed-asset grouping tags
- [~] **Competitor migration, standalone year-end & AS liquidation wizard**
      (`FEATURES.md #17`, `#50`, `#53`): bulk product/party CSV import, bilag
      ZIP archive import, invoice start-number continuation, standalone AS
      year-end status from SAF-T, and guided AS `avvikling` wizard with board/GM
      protocol PDF built 2026-11-30 (`/toll-og-mva/`, `/avvikling/`). Guided
      company formation (`stiftelse`, `#52`) is parked alongside BankID signing
      and Brreg API onboarding
- [x] **Full `myntos-mobile` module parity** (`FEATURES.md #75`, completed
      2026-12-23 in the separate private `myntos-mobile` Expo repo): weekly
      `timelister` & stopwatch (`/timer`), native GPS kjørebok (`/kjoring`),
      private outlays & full travel claims (`/utlegg`), native push-linked
      `attestering` & AI `godkjenning` approval workflows (`/attestering`,
      `/godkjenning`), mobile invoicing (`/faktura`) & quotes/order
      confirmations (`/tilbud`), and employee self-service (`/min-lonn`,
      `/fravaer`, `/vakter` + employee-scoped home dashboard)
- [~] **Developer & partner ecosystem** (`FEATURES.md #54`, `#32`): OAuth 2.1 +
      PKCE authorization (`/oauth-godkjenn/`), Streamable HTTP Remote MCP server
      (`/api/v1/mcp`), seeded developer sandbox companies (`/utvikler/`), and
      Zettle / SumUp / Shopify Payments CSV parsers (`/oppgjor/`) built
      2026-11-30 (plus 8 live webshop/payment adapters built 2026-12-18 under
      Wave 9 `#57`). Live cloud-drive sync (`#84`), paid credit bureau APIs
      (`#39`), and OTP pension provider APIs (`#63`) await third-party OAuth
      apps & commercial contracts

### Wave 9: ERP, vertical & industry modules

- [x] **Inventory, purchasing & logistics (`lager og innkjøp`)**
      (`FEATURES.md #56`, built 2026-11-30, `domain/lager/`, `/lager/`):
      multi-warehouse stock levels, FIFO & weighted-average movements, stocktake
      (`varetelling`), picking-list PDFs, purchase orders (`innkjøpsordre`) with
      PDF and goods receipt (`varemottak`)
- [x] **Webshop & payment-provider connectors (`koblinger`)**
      (`FEATURES.md #57`, built 2026-12-18, `domain/koblinger/`, `/oppgjor/`):
      8 live adapters (Stripe, Shopify, WooCommerce, Vipps MobilePay, Klarna,
      Zettle, SumUp, custom HMAC webhooks) with encrypted credentials, OAuth 2.0
      hooks, SSRF-pinned sync, and double-entry settlement posting
- [ ] **Certified cash register (`kassasystem`)** (`FEATURES.md #87`):
      certified counter POS with SAF-T Cash Register export (requires statutory
      kassasystemlova certification)
- [x] **CRM & sales pipeline** (`FEATURES.md #86`, built 2026-11-30,
      `domain/crm/`, `/crm/`): multiple contact persons per party, deal stages
      with weighted pipeline forecast, and follow-up activity log
- [x] **Shift scheduling (`vaktplan / turnus`) & capacity/resource planning**
      (`FEATURES.md #67`, built 2026-11-30, `domain/vaktplan/`, `/vaktplan/`):
      weekly shift builder, publishing, shift swap requests, and employee
      project capacity allocations
- [x] **Group consolidation, advanced AS tax & DA/ANS schedules**
      (`FEATURES.md #60`, `#61`, `#62`, built 2026-11-30, `domain/konsern/`,
      `/konsern/`): multi-company group consolidation with intercompany
      eliminations & PDF/CSV export, `mellombalanse` PDF (aksjeloven § 8-2a),
      RF-1321 summary & XML, and SkatteFUNN / `konsernbidrag` /
      `rentebegrensning` / DA-ANS `deltakerfastsetting` schedules
- [x] **Associations & nonprofits (`lag og foreninger`)** (`FEATURES.md #59`,
      built 2026-11-30, `domain/forening/`, `/forening/`): member register,
      batch `kontingent` draft invoicing, skatteloven § 6-50 `gaveinnberetning`
      CSV/XML, and simplified-model `momskompensasjon`
- [x] **Fishing settlements & Farming quantities** (`FEATURES.md #58`, built
      2026-11-30, `domain/skatt_ekstra/fiskeri.py`, `/toll-og-mva/`): 11.11 %
      fishing settlement booking and physical line quantities (litres/kg/head)
      per driftsgren (Landbrukets Dataflyt remains an owner commercial decision)
- [x] **Contracts, property leases, HMS checklists & climate accounting**
      (`FEATURES.md #66`, `#68`, `#88`, built 2026-11-30, `domain/avtaler/`,
      `domain/klima/`, `/avtaler/`, `/klimaregnskap/`): contract vault with
      renewal alerts, property/commercial leases with SSB KPI indexation & batch
      rent invoicing, signed HMS/control checklists, and Scope 1–3 spend +
      activity `klimaregnskap` with EFRAG VSME PDF/CSV export. Trades wholesaler
      files (`#65` EFO/NRF/Boligmappa) and embedded finance (`#64` Aprila/Folio)
      await commercial partner agreements

## Continuous / before first public release

- [ ] Threat model review; independent security review of auth + storage
- [x] CODEOWNERS
- [x] OpenSSF Scorecard action (`.github/workflows/scorecard.yml`, SHA-pinned
      actions, weekly schedule + push to `main` + `branch_protection_rule`,
      SARIF upload to GitHub Code Scanning and published Scorecard API results).
      Supply-chain security checks (`Pinned-Dependencies`, `Token-Permissions`,
      `Security-Policy`, `Vulnerabilities`, etc.) run on this public
      source-available repository (Elastic License 2.0); Scorecard's `License`
      check only credits OSI/FSF licenses, and the `bestpractices.dev` badge is
      **not applicable** because its mandatory `floss_license` criterion
      requires an OSI/FSF FLOSS license rather than a public source-available
      license (Elastic License 2.0)
- [x] Code of Conduct (Contributor Covenant 3.0), reports to conduct@myntos.no
- [x] License: **Elastic License 2.0, decided 2026-10-22**, replacing the
      proprietary license decided 2026-10-10. That one was chosen when Myntos
      was to be a paid hosted service: AGPL forecloses a hosted offering
      without a CLA from every contributor, and FSL/BSL would convert each
      release to Apache-2.0 after the change date. On 2026-10-22 the service
      became free for good, and the website promised that anyone may self-host
      it without an agreement, which the proprietary license did not grant.
      ELv2 grants it (use, copy, modify, distribute) and forbids what the first
      decision protected: offering Myntos to others as a hosted or managed
      service. It never converts, so the FSL/BSL objection does not apply. The
      source is **public and readable**: source-available, not open source
      (ELv2 is not OSI-approved), and the README says so plainly.
      Consequences that stay in force:
      - Code contributions need a signed CLA or copyright assignment
        (CONTRIBUTING.md). Without one the contributor keeps the copyright and
        the license cannot cover their code.
      - No copyleft in what is *distributed*. The dependency tree is MIT, BSD
        and Apache-2.0, plus LGPL-3.0 in libheif/libde265 (bundled by pi-heif
        for HEIC). The repository ships source only, so a self-hoster installs
        pi-heif and its libraries from PyPI under their own licences, and our
        server runs them without distributing them, which LGPL permits.
        Re-check if Myntos is ever shipped as a built package or image.
      - If the Maskinporten client or SAF-T exporter are ever extracted as
        standalone libraries, MIT/Apache-2.0 for those remains sensible: they
        carry no business value and adoption helps other Norwegian projects.
- [x] Dialogporten integration for receipts/correspondence (post-June-2026
      Altinn pattern; **built 2026-11-29**,
      `integrations/altinn/dialogporten.py`, `domain/altinn/dialoger.py`,
      `/meldinger/`)
- [ ] Legal review of DISCLAIMER.md before offering any hosted service
