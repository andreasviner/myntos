# NAV LPS Inntektsmelding & Sykmelding APIs

Machine-to-machine integration with NAV's three LPS (Lønns- og personalsystem)
APIs for receiving digital sick notes (`sykmeldinger`), syncing Inntektsmelding
requests (`forespørsler`), comparing 3-month A-inntekt figures, and submitting
Inntektsmelding directly from Myntos.

## Endpoints & environments

Base URLs are resolved automatically from `MASKINPORTEN_WELL_KNOWN_URL`
(production when pointing at `maskinporten.no`, test when pointing at
`test.maskinporten.no`) and can be explicitly overridden via env vars in
`myntos.core.config.Settings`:

| API family | Env override | Production base URL | Test base URL |
| --- | --- | --- | --- |
| Sykepenger & Sykmeldinger | `NAV_SYKEPENGER_API_BASE_URL` | `https://sykepenger-api.nav.no` | `https://sykepenger-api.ekstern.dev.nav.no` |
| Foreldrepenger & Svangerskapspenger | `NAV_FORELDREPENGER_API_BASE_URL` | `https://foreldrepenger-inntektsmelding-api.nav.no` | `https://foreldrepenger-inntektsmelding-api.ekstern.dev.nav.no` |
| Sykdom i familien (K9) | `NAV_SIF_API_BASE_URL` | `https://k9-inntektsmelding-api.nav.no` | `https://k9-inntektsmelding-api.ekstern.dev.nav.no` |

## Authentication: raw Maskinporten systembruker JWT (no Altinn exchange)

Unlike Skatteetaten Altinn 3 app instances, **NAV introspects the Maskinporten
systembruker JWT directly**. Do **not** run the token through Altinn's
`/authentication/api/v1/exchange/maskinporten` endpoint.

Every request sends:

- `Authorization: Bearer <maskinporten_systembruker_jwt>`
- `Accept: application/json` (or `application/pdf` for sykmelding PDFs)
- `Content-Type: application/json` (for POST requests, UTF-8 encoded)
- `X-Correlation-Id: <uuid4>`

### Maskinporten scopes & Altinn 3 systembruker resources

All four NAV resources are verified `delegable: true` in both production and
TT02 Altinn resource registries and are declared in
`myntos.integrations.altinn.systemregister.SYSTEM_RESOURCES`:

| Workflow | Maskinporten scope | Altinn 3 resource id |
| --- | --- | --- |
| Sykepenger forespørsler, A-inntekt, inntektsmelding | `nav:helseytelser/sykepenger` | `nav_sykepenger_inntektsmelding` |
| Digital sykmeldinger & official PDF | `nav:helseytelser/sykepenger` | `nav_sykepenger_sykmelding` |
| Foreldrepenger & svangerskapspenger | `nav:inntektsmelding/foreldrepenger` | `nav_foreldrepenger_inntektsmelding` |
| Pleiepenger, opplæringspenger, omsorgspenger (K9) | `nav:inntektsmelding/sif` | `nav_sykdom-i-familien_inntektsmelding` |

### Hovedenhet vs. underenhet (critical trap)

- **Maskinporten JWT (`systemuser_org`):** always uses the company's legal
  entity **hovedenhet** (`company.orgnr`) plus `sysuser.external_ref`, because
  Altinn systembruker approvals are tied to the hovedenhet.
- **NAV API filter & submission payloads (`orgnr`):** always pass the company's
  **underenhet** (`PayrollSettings.underenhet_orgnr or company.orgnr`), because
  A-melding employments and NAV forespørsler/sykmeldinger are registered against
  the virksomhetsnummer (underenhet). Passing hovedenhet when the company has a
  separate underenhet silently returns empty lists from NAV.

## API-specific schema quirks

The three NAV APIs are maintained by separate NAV product teams and diverge in
several subtle ways that `myntos.integrations.nav.*` normalises:

### 1. Sykepenger (`integrations/nav/sykepenger.py`)
- `POST /v1/sykmeldinger` and `POST /v1/forespoersler` support incremental
  `fraLoepenr` polling. Myntos stores `nav_loepenr` per company and requests
  `max(nav_loepenr) + 1` whenever no explicit `fom`/`tom` range is supplied.
- `GET /v1/sykmelding/{uuid}/pdf` strictly validates UUID format and enforces a
  10 MB stream cap. Closed to agent keys because NAV's official PDF contains
  the employee's unmasked 11-digit fødselsnummer.
- `GET /v1/inntekt?navReferanseId={uuid}&inntektsdato={YYYY-MM-DD}` returns
  `inntektPerMaaned` and `gjennomsnittAvMaaneder` (parsed with exact `Decimal`,
  never `float`).
- `POST /v1/inntektsmelding` returns `201 Created {"innsendingId": "<uuid>"}`
  (`409` duplicate, `400` validation error). **Every required top-level field
  must be present even when `null`**: `navReferanseId`, `sykmeldtFnr`,
  `aarsakInnsending` (`"Ny"|"Endring"`), `arbeidsgiverTlf`,
  `kontaktinformasjon` (string, not object), `avsender`, `agp`, `inntekt`,
  `refusjon`, and `naturalytelser` (uses **`UPPER_SNAKE`** enum values such as
  `ELEKTRONISK_KOMMUNIKASJON`, `verdiBeloep`, and `sluttdato`).
- `GET /v1/inntektsmelding/{innsendingId}` returns `status`
  (`MOTTATT` | `GODKJENT` | `FEILET`) and optional `valideringsfeil`
  (`feilkode`, `feilmelding`).

### 2. Foreldrepenger (`integrations/nav/foreldrepenger.py`)
- `POST /v1/forespoersel/forespoersler`, `GET /v1/inntekt/{forespoerselId}`,
  `POST /v1/inntektsmelding/send-inn`, and
  `GET /v1/inntektsmelding/hent/{inntektsmeldingId}`.
- `POST /v1/inntektsmelding/send-inn` returns `200 OK` with
  `{"inntektsmeldingId": "<uuid>", "status": "GODKJENT"|"MOTTATT"|"AVVIST"}`.
- Uses `soekerFnr` (not `sykmeldtFnr`), `forespoerselId` (not
  `navReferanseId`), nested `kontaktinformasjon: {"arbeidsgiverNavn", "arbeidsgiverTlf"}`,
  and **`PascalCase`** `naturalytelser` (`ElektroniskKommunikasjon`,
  `beloepPerMaaned`, `bortfallerFra`, `bortfallerTil`).

### 3. Sykdom i familien / K9 (`integrations/nav/sif.py`)
- Same paths and payload shape as Foreldrepenger for forespørsel-linked
  submissions, with two critical differences:
  1. **Literal Norwegian letters in enums & JSON keys:**
     - `ytelse` uses literal `Æ` in `OPPLÆRINGSPENGER` (alongside
       `PLEIEPENGER_SYKT_BARN`, `PLEIEPENGER_I_LIVETS_SLUTTFASE`,
       `OMSORGSPENGER`).
     - Self-initiated omsorgspenger refund claims
       (`POST /v1/inntektsmelding/refusjonskrav-omsorgspenger/send`, requiring
       **no prior forespørsel**) use literal `æ` in
       `omsorgspengerInfo.fraværHeleDagenPerioder` and
       `omsorgspengerInfo.fraværDelerAvDager`.
     - Myntos encodes request bodies with `ensure_ascii=False` in UTF-8 so
       literal Norwegian characters are preserved on the wire.
  2. **Bare JSON UUID string response:** K9 `send-inn` (and omsorgspenger send)
     can answer `200 OK` with a bare JSON UUID string `"<uuid>"` instead of an
     object. The client accepts both a bare string and an object
     `{"inntektsmeldingId": "..."}` defensively.

## Privacy, GDPR & zero-PII logging

- **Zero plaintext `fnr` in NAV tables:** `nav_forespoersel` and
  `nav_sykmelding` store only keyed per-company `fnr_hmac` (matched against
  `Employee.fnr_hmac`) and `fnr_masked` (`DDMMYY *****`).
- **Encrypted sensitive fields:** `nav_sykmelding.employee_name`,
  `periods_json`, `egenmeldinger_json`, `followup_note`, and
  `inntektsmelding_draft.nav_error_message` / `endring_aarsaker_json` /
  `naturalytelser_json` / `refusjon_endringer_json` use `EncryptedText`
  (AES-256-GCM at rest).
- **Zero PII in server logs (`/drift/`):** HTTP clients log only static
  templates, HTTP status codes, machine `feilkode`, and `correlation_id`
  (never request bodies, response bodies, `fnr`, or employee names). Any
  11-digit number sequences in upstream error messages are scrubbed before
  returning to callers or persisting on the draft.
- **Human-only sykmelding PDF & agent approvals:** Every external NAV call is
  declared `key_send(...)` so agent keys always wait for human approval on
  `/godkjenning/`. `GET .../nav/sykmeldinger/{sykmelding_id}/pdf` is closed to
  agent keys entirely.
