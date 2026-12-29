# Skattemelding & næringsspesifikasjon (+ årsregnskap)

Researched and verified against official sources 2026-07-18.

**The docs ARE the GitHub repo:** `github.com/Skatteetaten/skattemeldingen`
(Apache-2.0: XSDs and examples may be vendored here with NOTICE
attribution). `docs/api-v2` is the current API description; also
`docs/api-asynk`, `docs/informasjonsmodell`, `docs/test`, `docs/kontroller`.
There is no github.io site for it. Beware the name collision: the
"Skattemelding API" / "Næringsspesifikasjon API" on
`skatteetaten.github.io/api-dokumentasjon` are **read-only data-sharing
APIs** (require legal basis), *not* the SBS submission APIs.

## Environments

| | Test | Production |
| --- | --- | --- |
| Skatteetaten API (ID-porten) | `idporten-api-test.sits.no` | `idporten.api.skatteetaten.no` |
| Skatteetaten API (Maskinporten) | `api-test.sits.no` | `api.skatteetaten.no` |
| Altinn 3 app | `skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2/` | `skd.apps.altinn.no/skd/formueinntekt-skattemelding-v2/` |
| Altinn token exchange | `platform.tt02.altinn.no/authentication/api/v1/exchange/id-porten` | `platform.altinn.no/…` |

## Two API sets, one lifecycle

**Skatteetatens-API** (REST, XML): `GET /api/skattemelding/v2/<år>/<id>`
(gjeldende), `GET …/v2/{utkast|fastsatt}/<år>/<id>`, `POST
…/v2/valider/<år>/<id>` (returns validation result **and beregnet skatt**),
plus PDF, avregning, eiendom, skatteplikt endpoints. An async job API
(`…/v2/jobb/…`) is mandatory when the base64 næringsspesifikasjon exceeds
10 MB.

**Altinn3-API** (submission): create instance on
`skd/formueinntekt-skattemelding-v2` (instanceOwner + `dataValues.inntektsaar`)
→ upload the XML envelope as `dataType=skattemeldingOgNaeringsspesifikasjon`
with **`Content-Type: text/xml`, not `application/xml`** (Altinn's own docs say
otherwise; Skatteetaten explicitly flags that as wrong) → optional PDF
attachments (`skattemelding-vedlegg`) → `PUT …/process/next` **twice**
(confirm, then submit; **once** for a company whose revisor confirms, see
below) → fetch the answer after a processing delay. Persist this as an
explicit workflow state machine. The validation endpoint wants the opposite
content type: `application/xml`, and 415 for `text/xml`.

## Formats

XML only, per-income-year XSD sets in `src/resources/xsd` (2024:
`skattemelding_v12` + `naeringsspesifikasjon_v5`; v13/v6 and v14/v7 exist for
2025/2026; the README's mapping table lags, verify in the repo). Everything
travels in one base64 envelope (`skattemeldingognaeringsspesifikasjonrequest_v2.xsd`)
with a required `innsendingsformål` (egenfastsetting | klage |
endringsanmodning). Expect a new XSD major **every year** (0.9 model
~30 Nov, freeze ~15 Jan).

## Auth, scopes, and the human-in-the-loop rule

Scopes: `skatteetaten:formueinntekt/skattemelding` (+ `…/eiendom`), plus
`altinn:instances.read` / `altinn:instances.write`. ID-porten tokens: 8 h
access / 90-day refresh. Scope checks are not yet enforced on all tokens but
**will be turned on**; request scopes properly from day one.

**The skattemelding scope belongs on both clients**, and this is easy to get
wrong because the two failures look nothing alike (verified 2026-08-24):

- On the **Maskinporten** client it is what a systembruker fetch authenticates
  with. Ours has it, and it works, but a fetch for a person still fails
  `400 SME-EKSTERN-005` ("ikke mulig å sjekke om pålogget bruker har nødvendige
  rettigheter til å representere skattepliktig"), because a machine with no
  delegation has no authority over that taxpayer.
- On the **ID-porten** client it is what a person's own fetch needs. Without it
  the token carries only `openid`, and Skatteetaten answers **403 with an empty
  body**: no mention of a scope anywhere. Adding it to `IDPORTEN_SCOPES` before
  it is registered on the client is at least honest about the cause: ID-porten
  refuses the authorization with `invalid_scope` and the description `Scope
  skatteetaten:formueinntekt/skattemelding not registered on client`.

Organization-level access is granted once and covers both; registering the scope
on each client is a separate step per client.

**As of June 2026:** a systembruker (Maskinporten, no human) may fetch,
validate, create the instance and upload, but the **final submission
requires an ID-porten-logged-in person** (Altinn resource:
`app_skd_formueinntekt-skattemelding-v2`). The UI's review-and-submit step is
the mandatory human checkpoint, not a nicety.

An agent with a Myntos key may ask for the check and the filing, but each
request waits for its person on `/godkjenning/` and runs only when they
approve it, with their own ID-porten login (`key_send(…, id_porten=True)`,
docs/agents-and-api.md rule 5). That is the same checkpoint: the person
logged in with ID-porten says yes to exactly what is sent.

## What a fetch actually returns

From the first real response (test_data/skattemelding-314067630-2025.xml, an AS
for 2025), because the shape is not obvious and costs an afternoon to discover:

```
<skattemeldingOgNaeringsspesifikasjonforespoerselResponse>
  <dokumenter><skattemeldingdokument>
    <id>SKI:755:32858</id>
    <encoding>utf-8</encoding>
    <content>PD94bWwg...</content>      <-- base64, and the real document
    <type>skattemeldingUpersonligUtkast</type>
  </skattemeldingdokument></dokumenter>
```

The envelope is XML wrapping a **base64-encoded** inner XML document; a parser
that reads the envelope's namespace and stops has found nothing. Decoded, the
inner document is `urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:
upersonlig:ekstern:v5` - note `upersonlig`, which is the schema family for a
company, against `personlig` for a fodselsnummer. `type` names both the group
and the variant (`skattemeldingUpersonligUtkast`).

The utkast for a synthetic company is nearly empty - `partsnummer` and
`inntektsaar` and nothing else - so it proves the transport, not the parsing.

## Filing from Myntos (built 2026-10-22)

An aksjeselskap's skattemelding and næringsspesifikasjon are built from a
closed year, checked, filed and answered from the Skattemelding page
(`/skattemelding/`). The code is `backend/src/myntos/skattemelding/` (its
README says which of Skatteetaten's files each module reads), the client is
`integrations/skatteetaten/client.py`, the routes `api/v1/skattemelding/`.

| Step | Route | Who |
| --- | --- | --- |
| Read the year: the posts, the saldo groups, the equity reconciliation, the formue, what stops it, `systembruker_approved` | `GET /companies/{id}/skattemelding?aar=` | a person, or a key with `read` |
| Fetch gjeldende, complete it, build the envelope, `/valider` it, keep both | `POST …/skattemelding/kontroll` (and `GET …/validering-jobb/{job_id}`, `POST …/hent-fjoraret`) | the person on their ID-porten login, or Maskinporten systembruker for AS with approved `app_skd_formueinntekt-skattemelding-v2` (ENK always requires ID-porten); keys wait on `/godkjenning/` (`key_send`) |
| Create the instance, upload, `process/next` | `POST …/innsendinger/{id}/send` | the person, **always** on personal ID-porten (never systembruker); keys wait on `/godkjenning/` (`key_send`) |
| Fetch Skatteetaten's answer | `POST …/innsendinger/{id}/tilbakemelding` | the person on ID-porten; keys wait on `/godkjenning/` (`key_send`) |
| One filing, and its stored documents | `GET …/innsendinger/{id}`, `GET …/innsendinger/{id}/dokument?type=` | a person, or a key with `read` |

- **AS Maskinporten systembruker for validation and prior-year fetch:**
  `GET …/skattemelding` reports `systembruker_approved: true` when the company
  is an AS, Maskinporten systembruker is configured on the deployment, and the
  company has an approved Altinn 3 systembruker covering
  `app_skd_formueinntekt-skattemelding-v2`. On `POST …/skattemelding/kontroll`,
  `GET …/skattemelding/{year}/validering-jobb/{job_id}`, and
  `POST …/skattemelding/hent-fjoraret`, Myntos uses an active ID-porten login
  (`purpose="skattemelding"`) when present and otherwise falls back to a
  Maskinporten systembruker token (`systemuser_org=company.orgnr`,
  `external_ref=sys_user.external_ref`) against `SKATTEETATEN_API_BASE_URL`
  (`api.skatteetaten.no` / `api-test.sits.no`). Final submission
  (`POST …/innsendinger/{id}/send`) always requires personal ID-porten, and ENK
  always requires personal ID-porten on every Skatteetaten call because it files
  on the owner's fødselsnummer.

What it does, and the reason for each:

- **The fetch is gjeldende** (`GET /api/skattemelding/v2/<år>/<orgnr>`), not
  `utkast`: the first time it is the utkast, and after a filing it is the
  fastsatt melding, which is what a correction must start from. The fetch
  gives `partsnummer`, which the næringsspesifikasjon must carry, and the
  melding must be `upersonlig`, or the check stops.
- **Myntos sends nothing Skatteetaten derives** (sums, results, the computed
  depreciation), because the XSDs mark those and Skatteetaten refuses or
  overwrites them. The validation answer's `avvik` of type `mangler…` are
  exactly those values, filled in by Skatteetaten, and are expected on an
  accepted check.
- **The check keeps the envelope it sent**, byte for byte, with a sha256 of
  the næringsspesifikasjon. Sending files that stored envelope, and only
  while the books still build the same næringsspesifikasjon (409
  `skattemelding_changed` otherwise), so what Skatteetaten checked is what is
  filed. The person confirms the `skattemessig_resultat` they were shown.
- **A revisor confirms the næringsspesifikasjon** when Enhetsregisteret names
  one (role `REVI` on the company's snapshot). The instance is then created
  with `dataValues` `{"inntektsaar": "2025", "skalBekreftesAvRevisor": "true"}`
  (both strings, set when the instance is created), and the person's one `process/next` leaves it at `Task_2Revisor`. The revisor
  confirms in Skatteetaten's viewer,
  `https://skatt.skatteetaten.no/web/skattemelding-visning/altinn?appId=skd/formueinntekt-skattemelding-v2&instansId=<party>/<guid>`
  (test: `skatt-test.sits.no`), and the filing reads «Sendt, venter på
  revisor» until then. Without a snapshot Myntos does not know, and the check
  stops (`revisor_ukjent`) rather than guess: a wrong guess either files
  without the confirmation the law needs or waits for a revisor who does not
  exist. This path is Skatteetaten's documented flow and is covered by tests
  against stubs; it has **not** been run in TT02, because the synthetic AS has
  no revisor.
- **The upload is named**: `Content-Disposition: attachment;
  filename=skattemelding.xml`, unquoted, as Skatteetaten's examples send it.
- **The answer is the data element `tilbakemelding`**, the same document type
  as the validation answer (`skattemeldingOgNaeringsspesifikasjonResponse`),
  computed again on what was filed. Myntos stores it and takes the computed
  tax from it. Altinn's own `status.substatus` carries the words a person
  reads («Mottatt» / «Din skattemelding er mottatt…»), and those are stored as
  the outcome. A miss is ordinary: Skatteetaten answers a while after Altinn
  accepts, so `…/tilbakemelding` fetches it later.
- **A submission that stops halfway** keeps the filing as `feilet` with the
  step that failed, and the person checks Altinn before trying again: the
  instance may exist.

XSDs, vendored in `skattemelding/xsd/` with their hashes in the README: the
næringsspesifikasjon v6 (2025) and v7 (2026), the upersonlig skattemelding
v5 (2025) and v6 (2026), and the request/response envelope v2. A year with no
entry is refused, never written with a neighbour's schema.

**Proven in TT02** with the synthetic AS `314067630` (daglig leder
`08866995401`), through `digdir_check` against a local TT02 test instance:

- 2026-10-21: `--skattemelding 314067630 --year 2025` built and validated the
  pair: `validertOK`, computed tax 83 820, every `avvik` a derived value.
- 2026-10-22: `--submit` filed it (create, upload, `process/next` twice) and
  polled the answer: Altinn's status «Mottatt: Din skattemelding er mottatt»,
  instance `51889108/21800e12-17db-4e38-931d-d154aa24ce3d`. The validation and
  the answer are in `backend/tests/fixtures/skattemelding/`.

`--submit` is the one thing `digdir_check` sends rather than reads, and it
refuses any app URL without `.tt02.` in it.

**Production needs three settings in `.env`**, and the page says filing is
not available until all three are there:

```
SKATTEETATEN_API_BASE_URL=https://api.skatteetaten.no
SKATTEETATEN_IDPORTEN_API_BASE_URL=https://idporten.api.skatteetaten.no
ALTINN_SKATTEMELDING_APP_URL=https://skd.apps.altinn.no/skd/formueinntekt-skattemelding-v2
```

Production had the first two from 2026-10-09 (for the MVA validation) and
got the third on 2026-10-22. The scopes are already on the production
ID-porten client and in `IDPORTEN_SCOPES`
(`skatteetaten:formueinntekt/skattemelding`, `altinn:instances.read`/`.write`).

### A dissolved company's last year: forhåndsfastsetting (built 2026-10-22)

An aksjeselskap dissolved during a year files that year's skattemelding before
it is deleted, not the spring after (skatteforvaltningsloven § 8-2, with
tvangsmulkt when it is missing), together with any earlier year still owed.
In Myntos the person ends the books on the company's last day under
Årsavslutning (`company.wound_up_on`, `domain/arsoppgjor/winding_up.py`), so
the year's `end_date` is that day and the year closes the day after; the check
and the filing are then the routes above, with what follows. Read from
`docs/api-v2` in Skatteetaten's repository («Forhåndsfastsetting») and proven
in TT02 on 2026-10-22 with `314067630` for 2026: prepared, checked
`validertOK`, filed, answered «Mottatt» (instance
`51889108/99c4e6f2-099a-4a6d-96f8-74caf309b3cf`).

- **There is no melding to fetch until Myntos asks for one.** `GET` gjeldende
  for the running year answers **403 «Skatteplikt ikke registrert»**. `POST
  /api/skattemelding/v2/klargjoerforhaandsfastsetting/<år>/<orgnr>` (ID-porten
  host, the skattemelding scope, JSON) answers `{"status": "OK"}`, and the
  utkast appears **about 20 seconds later** (403 «Skattemeldingen er ikke
  tilgjengelig ennå» meanwhile). The check fetches first, prepares only when
  there is nothing or only an ordinary utkast while the year is running, then
  waits up to 30 seconds and otherwise asks the person to press again
  (`skattemelding_not_available`).
- **Its refusals are 400 with the same JSON**: `PART_HAR_GJELDENDE` (a
  gjeldende exists; also what 2025 answered for the company),
  `FORHAANDSFASTSETTING_ER_IKKE_STOETTET_FOR_INNTEKTSAAR` (2024 was refused),
  `PART_TYPE_ER_IKKE_STOETTET` (a person), `PART_HAR_UGYLDIG_STATUS_I_ER`
  (Enhetsregisteret does not mark the company dissolved, deleted, bankrupt or
  under tvangsoppløsning; **switched off in test**, which is why TT02 prepared
  a live synthetic company and production will not). Calling it again after
  `OK`, even after filing, answered `OK` and left the filed melding alone.
- **The utkast says which format to file in**:
  `gjelderForhaandsfastsetting/innsendingsformat/forhaandsfastsettingsformattype`,
  `aaretsSkattemelding` (the year's own XSDs; what TT02 served for 2026 in
  October, in the v6 namespace) or `fjoraaretsSkattemelding` (last year's
  schema and code lists, which Skatteetaten **production** serves throughout the
  entire calendar year N, right through December, until year N's ordinary
  model opens in early year N+1). Myntos supports both: `forhaandsfastsetting.resolve_format`
  resolves `schema_year = year` for `aaretsSkattemelding` and
  `schema_year = year - 1` for `fjoraaretsSkattemelding`, keeping
  `<inntektsaar>` and the accounting period in `year` while rebuilding and
  serializing against `schema_year`'s code lists and XSDs, and persisting
  `skjema_aar` in `filing.answers` so `matches_books` and `submit_filing` hash
  against the same schema year. A dissolved AS whose dissolution year is not
  yet vendored (`year` missing, `year - 1` present) is allowed via
  `service.supported_years_for(company)` so early filing works across year
  rollovers before year N's XSD is published. If Skatteetaten requests a
  missing schema year or unknown format, Myntos logs at `ERROR` (reaching
  `/drift/` and operator mail) and returns 422 without advising `skatteetaten.no`
  (since SBS is the only channel for an AS).
- **What is added**: `opplysningOmSkattesubjekt/erFulltAvvikletIInntektsaaret`
  (`boolsk` true) and `verdsettingAvAksje/likvidasjonsvederlagVedForhaandsfastsetting`
  (the payout to the shareholders, whole kroner, stated by the person and
  suggested from the equity that left other than through the result); the
  marker Skatteetaten wrote stays. Each envelope `dokument` gets
  `navneromVedForhaandsfastsetting`, the namespace of that document's own
  root. The næringsspesifikasjon's `regnskapsperiode` ends on the last day,
  and the payout is the equity change «annenNegativEndringIEgenkapital»;
  Skatteetaten has no type of its own for it and took that one.
- **The Altinn instance is the ordinary one**, `dataValues.inntektsaar` the
  running year; nothing marks the forhåndsfastsetting there.
- **A deleted company's roles are gone from Enhetsregisteret** (its
  `/roller` answers 404, which reads as no roles), so «no revisor» would be a
  guess: the check asks the person instead (`revisor`), and the overview says
  `revisor_unknown`. Enhetsregisteret answers a deleted unit with a 200 and
  `respons_klasse: SlettetEnhet` (it used to be 410); Myntos shows it as
  deleted (`deleted_on`) and still lets books be set up for it.

**A second filing for a year already filed (a correction) strips what
Skatteetaten derives.** Once a year is filed, the melding served is the
fastsatt one, and it carries Skatteetaten's own figures
(`inntektOgUnderskudd/samletUnderskudd`, `inntektsfradrag/underskudd`,
`inntektFoerFradragForEventueltAvgittKonsernbidrag`, `fremfoerbartUnderskudd…`,
all `skatt:erAvledet`). Sent back as served, TT02 refused the pair
(`validertMedFeil`, `avvikSkattemelding` on exactly those four, 2026-10-22)
as soon as the books differed from the first filing. `xmlwriter.merge` now
takes every derived element out of the fetched melding, and a section left
empty by that, before it adds Myntos's sections; the same check then answered
`validertOK`. A derived figure carrying `erOverstyrt` true stays: that is the
person having overridden Skatteetaten's figure on skatteetaten.no, and it is
theirs. What is still kept as served is a non-derived section the fetched
melding already has (`formueOgGjeld`, `opplysningOmSkattesubjekt`,
`verdsettingAvAksje`): a correction does not replace them with fresh figures
from the books, so a changed formue or payout in a correction has to be put
right on skatteetaten.no. The review says so (`…_fra_skatteetaten`).

Not tried in production yet: whether Altinn creates an instance for a deleted
party, and whether a former daglig leder still holds the right to file for
it there. The first real case is the owner's own AS, deleted 2026-07-21.

### Enkeltpersonforetak (ENK) skattemelding and næringsspesifikasjon (built 2026-11-28)

An enkeltpersonforetak (ENK) files its næringsspesifikasjon together with the
owner's personal skattemelding (`skattemeldingPersonlig`, XSD `skattemelding_v13`
for 2025 and `skattemelding_v14` for 2026), always on the owner's 11-digit
**fødselsnummer** (never the orgnr). Code lives in `skattemelding/personlig.py`
alongside `naeringsspesifikasjon/`, `service.py`, `codes.py`, `schema.py`,
and `api/v1/skattemelding/`:

- **Identity and privacy:** The check and submission use `attempt.pid` from the
  logged-in owner's ID-porten session (409 if the login has no `pid`) as the
  Skatteetaten path identifier and as `instanceOwner.personNumber` on the
  Altinn 3 instance. The request envelope omits `<tin>` (optional in
  `request_v2.xsd` and omitted in Skatteetaten's official ENK examples), and
  `answers` never stores the fødselsnummer.
- **Preserving personal items:** `personlig.complete` merges the fetched
  personal skattemelding with empty additions so every prefilled or user-edited
  personal post (salary, bank accounts, mortgages, private deductions,
  oppgavegiver) stays untouched. On a re-filing of a `Fastsatt` return, derived
  totals and non-overridden derived `<naering>` stubs (`naeringsinntektMv`,
  `samletGjeldOgFormuesobjekterINaering`) are stripped before merging, while
  any `erOverstyrt="true"` value is kept.
- **Hand-off default (`ikkeKomplett`):** ENK checks default to
  `innsendingstype="ikkeKomplett"` so the næringsspesifikasjon is transferred
  to the owner's personal return and the UI shows a direct link to
  `skatt.skatteetaten.no/web/skattemeldingen/{year}` (test: `skatt-test.sits.no`)
  to review personal items and submit. The owner may also opt into `komplett`
  for direct full submission.
- **Regnskapsplikt and auto-derived posts:** ENK defaults to
  `ingenRegnskapsplikt` (switching to `fullRegnskapsplikt` above 20 million NOK
  in assets per regnskapsloven § 1-2). Under `ingenRegnskapsplikt`,
  Skatteetaten's Kotlin calculators auto-create result and balance posts
  (`6000`, `3895`, `3890`, `7890`, saldo asset posts `1080` to `1280`, `1296`,
  `2095`, `2096`, `1500`, `1400`, `1401`) from their specifications. Myntos
  keeps all posts in the preview and omits auto-created posts from the XML when
  emitting the corresponding specification (`saldoavskrevetAnleggsmiddel`,
  `gevinstOgTapskonto`, `spesifikasjonAvOmloepsmiddel` including
  `buskap.year_count` for farms) so Skatteetaten never double-counts them.
- **Beregnet personinntekt (skatteloven § 12-10 ff.):** `personlig.compute_personinntekt`
  builds `spesifikasjonAvSkjermingsgrunnlag` (saldi, inventory, receivables,
  supplier debt, foretaksgjeld), reads `personinntekt.skjermingsrente` from the
  vendored yearly `satserIFormuesOgInntektsskatt` code list (4.6 % for
  2025/2026), applies finance adjustments (`8150` interest on foretaksgjeld
  deducted once), `antallMaanederDrevetIAar`, and `andelAvPersoninntektTilordnetInnehaver`.
  Only inputs are written to XML; Skatteetaten computes the derived deduction
  and final personinntekt.
- **Formue and equity:** ENK formue sums posts marked `overfoeresTilSME="true"`
  (excluding bank deposits `1920`, bank loans `2220`, self-produced farm feed
  `1401`, real estate, and shares). Pre-closing movements on `2055`/`2060`
  populate `privatkonto` and `kontantinnskudd` in `egenkapitalavstemming`.
- **ENK farm tax cards (`jordbrukskonto` § 14-82, `skogOgToemmerkonto` § 14-81,
  `jordbruksfradrag` § 8-1):** persisted per `(company_id, financial_year)` in
  `farm_tax_card` (`domain/arsoppgjor/skattekort.py`, `GET`/`PUT
  .../landbruk/skattekort`, edited on `/buskap/#skattekort` and summarised on
  `/skattemelding/`). Emits non-derived inputs into `<jordbruk><jordbrukskonto>`
  and `<skogbruk><skogOgToemmerkonto>` on `naeringsspesifikasjon` and
  `<naering><jordbruksfradrag>` on `skattemeldingPersonlig`, validated against
  both 2025 (`v6`/`v13`) and 2026 (`v7`/`v14`) official XSDs.
- **No forhåndsfastsetting:** Skatteetaten refuses `PART_TYPE_ER_IKKE_STOETTET`
  for personal returns, so `service.is_final` is always false for ENK.

- **Owned securities, formue valuations, saldo c2/linear/non-depreciable, PDF attachments & async validation (built 2026-11-29):**
  - `domain/verdipapirer/` (`OwnedSecurity`, `FormueValuation`) + `/verdipapirer/`
    UI and `api/v1/verdipapirer.py` CRUD routes feed AS fritaksmetoden permanent
    differences (100 % dividend reversal + 3 % taxable share + realized
    gain/loss) into `naeringsspesifikasjon/` and distinct tax formue values
    for real estate and shares into `upersonlig.py` and `personlig.py`.
  - Fixed-asset register and næringsspesifikasjon now support saldo group `c2`
    (30 % zero-emission vans), `lineaertavskrevetAnleggsmiddel`, and
    `ikkeAvskrivbartAnleggsmiddel` (including ENK `skjermingsgrunnlag`), all
    validated against vendored 2025 v6 and 2026 v7 XSDs.
  - Supporting PDF attachments (`GET/POST/DELETE .../skattemelding/{year}/vedlegg`)
    are sanitized and deduplicated via `integrations/altinn/attachments.py` and
    uploaded as `skattemelding-vedlegg` during submission.
  - Payloads exceeding `skattemelding_async_threshold_bytes` (default 10 MB)
    automatically start Skatteetaten's async validation API (HTTP 202) and are
    polled via `GET .../skattemelding/{year}/validering-jobb/{job_id}` until
    completed.

**Not built**, and what each means for a user:

- **Other organisation forms (ANS, DA, SA, NUF, ...):** refused with
  `organisasjonsform_ikke_stottet`; only AS and ENK are filed from Myntos.
- **Klage and endringsanmodning**: only `egenfastsetting` is sent. A
  correction before the deadline is a new egenfastsetting from the same page.
- **Live TT02 ENK smoke test:** all ENK XMLs (næringsspesifikasjon v6/v7,
  skattemeldingPersonlig v13/v14, request v2) are validated against official
  Skatteetaten XSDs in the test suite; live TT02 submission with a synthetic
  Tenor ENK owner is still pending.

## Taxpayer groups (2026)

All groups are supported via SBS: lønnstakere/pensjonister (P), personlig
næringsdrivende/ENK (**always filed on fødselsnummer, never orgnr**),
selskap med deltakerfastsetting (SDF), and upersonlige (AS etc.), for whom
**SBS is the only channel**. Altinn 2 shut down 2026-06-19; Altinn roles work
in access checks only until **2026-12-01** (then tilgangspakker).

## Årsregnskap to Regnskapsregisteret ("regnskapsmelding")

"Regnskapsmelding" is **not** an official live API as of July 2026; don't
scaffold against that name. The real machine channel is Brønnøysundregistrene's
**maskinell innrapportering** of årsregnskap: Altinn 3 apps
(`aarsregnskap-vanlig-202406` and nine siblings for other company types),
documented at `brreg.github.io/docs/apidokumentasjon/regnskapsregisteret/`.
Needs only `altinn:instances.read/write`; flow = instantiate → fill
hovedskjema/underskjema → attachments → lock → **sign** (auto-submits).
Same pattern: systembruker can fill, **signing requires ID-porten** (a
personnummer is legally attached). Reuses our Maskinporten/Altinn plumbing
wholesale. **Built 2026-11-28**: see [aarsregnskap.md](aarsregnskap.md) for the
full specification, RR-0002 / RR-0002-U XSDs, Altinn 3 state machine, routes,
and deployment notes. Support: `#annual-accounts-systeminnsending` on
digdir-samarbeid.slack.com.

## Onboarding (manual, slow; ROADMAP phase 0b)

1. Digdir Samarbeidsportalen account; ID-porten + Maskinporten integrations
   with the skattemelding scope + altinn:instances.read/write
2. Apply for test **and** prod API access via Skatteetaten's ekstern-Jira
   form (`eksternjira.sits.no/plugins/servlet/desk/site/global`), accept
   bruksvilkår. On the form:
   - *Tjenesteområder*: **Skattemeldingen** and **MVA-melding** only. The
     others are payroll (A-meldingen, Skattekort), shareholder register,
     third-party reporting or debt collection; they are not in scope, and
     asking for unused areas invites review delay. You can apply again later.
   - *Tjenester*: pick the **validering** and **innsending** services. Do
     **not** pick the deling/sharing read APIs ("Skattemelding API",
     "Næringsspesifikasjon API" on api-dokumentasjon); those consume
     reported data and require a legal basis (behandlingsgrunnlag), which is
     a different application entirely.
   - *Leverandør for hvilken virksomhet*: not industry-specific; state
     bookkeeping-obligated businesses generally rather than leaving it blank,
     so it doesn't come back as a clarifying question.
   - Årsregnskap is **not** on this form: that is Brønnøysundregistrene and
     needs only the Altinn scopes you already have.
3. Altinn systembruker against `app_skd_formueinntekt-skattemelding-v2`
4. Tenor synthetic test users; full flow against `…test.sits.no` + TT02

### The second application: the aksjonærregisteroppgave, and what comes after

Decided 2026-11-03: the application for the aksjonærregisteroppgave also asks
for what Myntos is expected to need next, so the slow step is waited on once.
This reverses "only what is in scope" from the first application. A longer
application may take longer to review, but a second review months later, with a
finished feature waiting on it, costs more. Every line below names the
FEATURES.md row it is for, so a reviewer asking what it is for gets an answer.

| Scope | Service | For (FEATURES.md) | What the system and each systembruker need |
| --- | --- | --- | --- |
| `skatteetaten:innrapporteringaksjonaerregisteroppgave` | RF-1086 | 3 | resource `ske-innrapportering-aksjonaerregisteroppgave` |
| `skatteetaten:innrapporteringamelding` | A-melding, and its avstemmingsrapport (A07) | 14, 43 | resources `ske-innrapportering-amelding`, `ske-avstemmingsinformasjon-amelding` |
| `skatteetaten:skattekorttilarbeidsgiver` | Tax cards for payroll | 14 | resource `ske-skattekort-til-arbeidsgiver` |
| `skatteetaten:innrapporteringbetalingerselvstendignaeringsdrivende` | RF-1321, payments to sole traders | not ranked yet; the API is ready if the duty turns out to apply to Myntos's customers | resource `ske-innrapportering-betalinger-selvstendig-naeringsdrivende` |
| `skatteetaten:kravogbetalinger` | Krav og betalinger: what a company owes Skatteetaten, has paid and has been repaid | 41, 43, 45 | resource `ske-krav-og-betalinger` (the `krav-og-utlegg` package reaches it too, and covers more) |
| `skatteetaten:frister` | Frister: a company's own deadlines | 22 | resource `ske-frister` (likewise) |
| `skatteetaten:skattdialogdokument` | Skatteetaten's letters and the skatteoppgjør, through Dialogporten | 41 | nothing to apply for: Skatteetaten (2026-11-19) says `formueinntekt/skattemelding` reaches it. This row used to say that held only for a transition period, and their answer does not say so, so ask again if Dialogporten starts refusing it |

**Krav og betalinger and Frister are sharing APIs, but not the kind refused
above.** Rettighetspakke `regnskapssystem` gives an end-user system a
company's *own* data on three conditions, quoted from Skatteetaten:
- Myntos must be integrated with at least one reporting API (A-melding, MVA
  innsending or skattemelding innlevering; Myntos has two).
- The company must have filed through Myntos at least once.
- The data may be used for nothing but showing it to that company.

Myntos is the company's databehandler for it (personvern § 3d). These two are
ordered through the brukerstøtte form, not on the scope application.

**Where it stands (probed 2026-11-25).** Every scope in the table above that
Myntos asked for is granted in production, and the production Maskinporten
client `a7693ab9` issues a token for each. That is one token request per
scope, with no API called. How it got there is below.

Skatteetaten granted Lindeman
Technologies AS «Frister API - Regnskapssystem» and «Krav og betalinger API -
Regnskapssystem», in test and production, on the brukerstøtte case
(2026-11-06), and the production Maskinporten client `a7693ab9` issues tokens
for both. The case's system description named four more scopes, and
Skatteetaten closed the case on 2026-11-19 without granting them:
- **`skattdialogdokument` is not needed**: «dere skal allerede ha tilgang til
  dialogdokument-tjenesten, gjennom scopet skatteetaten:formueinntekt/skattemelding».
- **The other three (aksjonærregisteroppgave, skattekort, RF-1321) have to be
  applied for «på vanlig måte»**: ticked as services on the access
  application, with the bruksvilkår accepted for each one. Naming them in the
  brukerstøtte form's free text did not count. Only what was ticked under
  «Velg tjeneste(r)» (Krav og betalinger, Frister) was handled.

On that form the services sit under «Hvilke tjenesteområder»:
- the aksjonærregisteroppgave under **Aksjonærregisteret**
- skattekort under **Skattekort til arbeidsgiver**
- RF-1321 under **Tredjepartsopplysninger**: «tredjepartsopplysninger om
  betalinger til selvstendig næringsdrivende» on api-dokumentasjon, not
  Kontrollopplysninger

Kontrollopplysninger is the SAF-T upload (saf-t.md).

All four are ticked onto `a7693ab9`. On 2026-11-21 Maskinporten refused each
with «Consumer has not been granted access to the scope», which means the grant
was missing, not the client registration. The three were then applied for on
the ordinary form. By 2026-11-25 `a7693ab9` issued tokens for all three:
aksjonærregisteroppgave, skattekort and RF-1321. `innrapporteringamelding` was not asked
for, because Samarbeidsportalen already showed it granted on 2026-11-03, and
`a7693ab9` issues it. What the grant does not do by itself:
- **Test has them too.** The test Maskinporten client `f8293b48` got a new key
  on 2026-11-25, after the old one was lost in the 2026-09-06 rebuild. It then
  issued tokens for all seven, so each is granted in test and ticked onto the
  client (maskinporten.md).
- **In production, Krav og betalinger may answer for nothing but Lindeman
  Technologies AS during Skatteetaten's pilot.** Its test tab says a
  regnskapssystem may look up every test company in test, "selv om de i
  pilotperioden kun kan gjøre oppslag for egen virksomhet i Prod" (read
  2026-11-03). Read that as the vendor's own company until Skatteetaten says
  otherwise, so `/meldinger/` states the pilot restriction plainly and maps
  401 and 403 to `ingen_tilgang_pilot` instead of leaking raw errors. A 404 is
  something else, and never the pilot (codes below).
  Frister's documentation has no such note.
- **Frister API, Krav og betalinger, and Altinn Dialogporten are built
  (2026-11-29).** Details below.
- Which rettighetspakker the organization holds can be checked at
  rettighetspakke-innsyn.skatteetaten.no.

### Frister API, Krav og betalinger, and Dialogporten (built 2026-11-29, both Skatteetaten clients rewritten 2026-12-24)

All three integrations run statelessly on behalf of the active company using
its approved Altinn 3 systembruker (`CompanySystemUser`, requested via
`/organisasjon/#altinn` and `api/v1/systembruker.py`, whose default resource
list includes `ske-innrapportering-aksjonaerregisteroppgave`, `ske-frister`,
`ske-krav-og-betalinger`, and `app_skd_formueinntekt-skattemelding-v2`).

- **Skatteetaten Frister API** (`integrations/skatteetaten/frister.py`,
  `domain/frister/service.py`, `GET /api/v1/companies/{company_id}/frister?fra_skatteetaten=true`):
  - Maskinporten scope: `skatteetaten:frister` (systembruker token for
    `company.orgnr`).
  - Endpoints (spec 1.0.0): `{host}/v1/regnskapssystem/{orgnr}/kommende` with
    `fraOgMed` and `tilOgMed`, and `.../forfalte`, which takes no dates. Hosts,
    codes and incomplete answers: next section.
  - Default `GET .../frister` remains fast and offline-computed from Norwegian
    law and public holidays (`kilde: "beregnet"`). Passing
    `fra_skatteetaten=true` (triggered by «Hent frister fra Skatteetaten» on
    `/frister/`) lays Skatteetaten's dates over the computed ones
    (`domain/frister/skatteetaten_overlay.py`). The same date confirms a row
    (`kilde: "skatteetaten"`), a later one is an extension and wins (the usual
    date stays in `opprinnelig_frist`), and what fits no row is added with
    Skatteetaten's own title.
  - The API gives a title, a description, a type and a date. It gives no year,
    no term, no earlier date and no «delivered». So nothing from it ever marks a
    duty as met, and a row from `forfalte` is shown with `done: null` and never
    «Over fristen» on that list alone.
  - Missing configuration, a missing systembruker, a refusal or a failed lookup
    of `kommende` falls back to the computed dates with a structured
    `skatteetaten_status`. An answer without all its parts is `delvis_hentet`,
    and `skatteetaten_mangler` says which.
- **Skatteetaten Krav og betalinger** (`integrations/skatteetaten/krav.py`,
  `domain/skatt/krav.py`, `api/v1/meldinger.py`,
  `GET /api/v1/companies/{company_id}/skatt/krav-og-betalinger`):
  - Maskinporten scope: `skatteetaten:kravogbetalinger` (systembruker token for
    `company.orgnr`).
  - Endpoints (spec 1.5.0) under `{host}/v1/regnskapssystem/{orgnr}/`:
    `aapnekrav` (what is open right now, takes no dates), and `krav`,
    `innbetalinger` and `utbetalinger` with `fraOgMed` / `tilOgMed`, at most one
    year (**365 inclusive days**, i.e. `end - 364 days` through `end`; wider
    ranges return 422 `invalid_krav_period`). `fraOgMed` and `tilOgMed` are
    both inclusive, so sending `end - 365 days` through `end` (366 days,
    1 year + 1 day in a non-leap year) causes Skatteetaten to reject
    `innbetalinger` and `utbetalinger` with HTTP 400 `KB-006` (observed in
    production 2026-12-25). The page uses `aapnekrav` and the two payment
    lists; `krav`, which also holds what is settled, is in the client without a
    caller. Hosts, codes and incomplete answers: next section.
  - The open claims are as they stand today, whatever period is asked for. The
    reconciliation (`/avstemming/`) says so when its own date has passed, and
    then gives no difference.
  - JSON numbers are parsed with `parse_float=Decimal` so every claim, payment,
    refund, and interest amount stays `Decimal` end to end.
  - Returns HTTP 200 with structured `status` (`ok`, `ufullstendig`,
    `ikke_konfigurert`, `mangler_systembruker`, `ingen_tilgang_pilot`,
    `utilgjengelig`), `mangler` and `pilot_merknad`, never leaking raw upstream
    responses or PII. Identifiers of persons and names of account owners are
    neither returned nor logged. A claim registered on somebody else than the
    company (the owner of an ENK) only carries `annen_part: true`.
  - `domain/skatt/krav.py` `open_claims(snapshot)` gives the open claims per type
    and period with amounts and due dates, and `komplett`. It is pure and has no
    caller yet: it is there for a check that compares the claims with the books,
    and such a check has to read `komplett` first.
- **Altinn Dialogporten** (`integrations/altinn/dialogporten.py`,
  `domain/altinn/dialoger.py`, `api/v1/meldinger.py`,
  `GET /api/v1/companies/{company_id}/altinn/dialoger` and
  `GET /api/v1/companies/{company_id}/altinn/dialoger/{dialog_id}`):
  - Maskinporten scope: `digdir:dialogporten` (direct Maskinporten
    systembruker token for `company.orgnr`; Dialogporten accepts Maskinporten
    systembruker tokens directly without Altinn token exchange).
  - Endpoints: `{ALTINN_PLATFORM_URL}/dialogporten/api/v1/enduser/dialogs`
    filtered by `party=urn:altinn:organization:identifier-no:{orgnr}`, plus
    `/{dialogId}` for detail view (transmissions, GUI actions, attachments).
  - Strict canonical UUID validation on `dialog_id` before any outbound call,
    defense-in-depth `party` ownership check against `company.orgnr` on every
    returned list item and detail dialog (mismatch returns 404), HTTPS-only
    external URL filtering, and deep-links to Altinn Arbeidsflate
    (`https://af.altinn.no/inbox/{id}` in production,
    `https://af.tt02.altinn.no/inbox/{id}` on TT02).
  - Surfaced on `/meldinger/` alongside «Krav og betalinger», with all external
    text rendered via `textContent` only and zero raw upstream content logged.

#### When an answer from Skatteetaten is empty, and when it is not

Until 2026-12-24 both clients called addresses, parameters and JSON fields that
are not in Skatteetaten's specs, and read every HTTP 404 as an empty list. A
wrong address would have told a company that it owed nothing. The tests confirmed
the same invented shape, so they passed. Follow the published specs
(`skatteetaten.github.io/api-dokumentasjon`, `api/kravogbetalinger` and
`api/frister`) and test against their examples, not against what the client
happens to send.

Each API has its own host, not the general `SKATTEETATEN_API_BASE_URL`:

| | Production | Test |
| --- | --- | --- |
| Krav og betalinger | `https://kravogbetalinger.api.skatteetaten.no/v1` | `https://kravogbetalinger.api.skatteetaten-test.no/v1` |
| Frister | `https://frister.api.skatteetaten.no/v1` | `https://frister.api.skatteetaten-test.no/v1` |

`SKATTEETATEN_API_BASE_URL` still decides which environment it is
(`resolve_dedicated_base_url` in `_common.py`, the same rule as the A-melding).
`SKATTEETATEN_KRAV_API_BASE_URL` and `SKATTEETATEN_FRISTER_API_BASE_URL`
override the host, and an override that names the general host resolves to the
right one.

| Code | HTTP | Means | Myntos |
| --- | --- | --- | --- |
| `KB-007`, `FRI-007` | 404 | Nothing found for the company | The only 404 that is an empty list (never logged at `ERROR`) |
| `KB-009` | 404 | No hit on the identifier | Could not fetch (`utilgjengelig`), and says that it does not mean «no claims» |
| `KB-003`, `FRI-003`, `DAS-002`, or no code | 404 | The address does not exist | Could not fetch |
| `KB-004`, `KB-005`, `FRI-004`, `FRI-005`, `FRI-009`, `DAS-008` | 401, 403 | No access | `ingen_tilgang_pilot` for claims, `utilgjengelig` for deadlines |
| `KB-001`, `KB-002`, `KB-006`, `KB-008`, `FRI-001`, `FRI-002`, `FRI-006`, `FRI-008` | 500, 400, 406 | Failed, or refused the request | Could not fetch |

An HTTP 200 can be incomplete too. Each of these becomes an entry in `mangler`
(claims) or `skatteetaten_mangler` (deadlines), and the page says so instead of
«ingen åpne krav»:

- `skjermet`: Skatteetaten hides one or more claims (`skjermet`).
- `feilmelding` with `avvikstype` `tekniskfeil` or `planlagtNedetid`: one of
  Skatteetaten's sources was down (`teknisk_feil`, `planlagt_nedetid`).
- A `kilde` in Frister whose `status` is not `OK`: that source's deadlines are
  the computed ones.
- A row without a readable amount: left out and reported (`uleselig`), never
  counted as zero.
- `innbetalinger`, `utbetalinger` or `forfalte` failed while the mandatory call
  (`aapnekrav`, `kommende`) worked (`ikke_hentet`, or `forfalte` for the
  deadlines).

**To a language model only to answer the company itself.** The agreement lets a
regnskapssystem use this data for nothing but showing it to the company it is
about. That is a condition on purpose, not on training or storage. The owner
decided on 2026-12-25 that the chat answering the company's own question is
showing it to them. Skatteetaten has not been asked, so
`KI_READS_SKATTEETATEN=false` closes both APIs to the built-in KI again without a
release: it then reads the computed deadlines, runs the reconciliation without
`fra_skatteetaten`, and is refused `/skatt/krav-og-betalinger` with a pointer to
the page.

What keeps it to that purpose, and must stay:

- They are read when somebody in the company asks in the chat, never in
  background work (Analyse, KI-revisor).
- Never for a company with its own KI backend, since only they know what theirs
  keeps.
- An answer made from them never enters the anonymous question log. It is saved
  in the company's own conversation like any other answer.

`/personvern/` (3d4) and `/ki/about/` say all of this. Change them together.

A company's own agent can read both routes with a key the company issued
(agents-and-api.md rule 8). Ask Skatteetaten about both in the same question.

What the specs and the documentation leave open (read 2026-12-24, neither API
called with the rewritten clients):

- Whether `forfalte` leaves out what has been delivered.
- What `KB-009` means for a company that has never had a claim.
- Whether a deadline on a weekend is given as the legal date or the next working
  day. Myntos accepts both as the same deadline and shows the working day.
- Whether the pilot still limits production to the vendor's own company.

Left out on purpose:
- **Sharing APIs that need hjemmel i lov** (aksjonær and aksjebeholdning,
  restanser, MVA-meldingsopplysning, the MVA register, skattemeldingupersonlig
  and the rest): closed to an end-user system, for the reason in step 2 above.
- **Third-party reporting that belongs to someone else.** Banks, insurers and
  funds report their own customers. A farm's milk, grain, slaughter, timber and
  eggs are reported by its buyers (Tine, Nortura and the others), not by the
  farm. «Skattefrie utbetalinger» is RF-1319, payments from public
  authorities, which the authorities report.
- **Third-party reporting for kinds of customer Myntos has no add-on for
  yet**, left off the 2026-11-21 application:
  - pass og stell (RF-1241, kindergartens and SFO)
  - boligselskap and boligsameie (RF-1139, RF-1140)
  - gaver til frivillige (RF-1310)

  Each goes on an application of its own when that add-on is built.
- **RF-1199** (foreign contractors, OAR): nothing in FEATURES.md asks for it
  yet.

In the same round, outside Skatteetaten:
- **Maskinporten clients.** Tick each scope onto test `f8293b48` and production
  `a7693ab9` as it is granted. A grant to the organization does nothing until
  each client has it. Both clients issue tokens for all six from the
  application and for `digdir:dialogporten` (probed 2026-11-25). For test,
  that was the first probe since its key was lost.
- **The system `938193045_myntos`, registered in production on 2026-11-25**
  with every resource in the table above, the skattemelding app, and MVA as the
  `merverdiavgift` access package. Production refused the MVA app as a resource
  because it is not delegable there (maskinporten.md, Systembruker). The TT02
  registration was brought to the same list the same day, with one `PUT`.
  - The system's list is a ceiling, and each company's request still names only
    what that company uses. A company that needs more later approves again, so
    the first request should ask for what the company will use within the year.
- **ID-porten client.** `altinn:clientdelegations/myclients.read`, for the
  regnskapsfører's client list (FEATURES.md 23), is on production `7af0f9b3`
  (2026-11-21), not yet on test `5aa404aa`.

## Gotchas

- Everything submitted to test becomes **searchable in Tenor**; never send
  real data to test.
- The shortest-lived scope in a combined token governs the whole token's
  lifetime.
- Validation errors include myndighetsfastsatt locks
  (`KanIkkeOverskriveMyndighetsfastsattVerdi`). Surface them in the UI;
  UP skatteplikt info arrives in the *valider* response, not in *hent*.
- Skatteetaten support is effectively unstaffed weeks 28–32 (Norwegian
  summer); plan onboarding around it.
- **Innrapportering A-melding (A02) og Tilbakemelding (A03)** run on dedicated
  hosts separate from `api.skatteetaten.no` (which returns HTTP 404 for
  `/api/amelding/v1`):
  - **Innrapportering (`skatteetaten/innrapportering-amelding-api` v0.1.2):**
    `https://innrapporteringamelding.api.skatteetaten.no/v1` in production and
    `https://innrapporteringamelding.api.skatteetaten-test.no/v1` in test
    (override via `SKATTEETATEN_AMELDING_API_BASE_URL`). Endpoint:
    `POST /v1/innsending/{periode}/{opplysningspliktig}` with required UUID
    `idempotencyKey` header, Maskinporten systembruker scope
    `skatteetaten:innrapporteringamelding` (Altinn resource
    `ske-innrapportering-amelding`), and **`Content-Type: application/json`**
    (`amelding/jsonwriter.py`, lowercase `leveranse`, integer `BeloepSomHeltall`,
    string decimal `BeloepSomDesimaltall`, array `virksomhet`/`inntektsmottaker`).
    The REST API rejects XML with `AMLD_1047`; `amelding/xmlwriter.py` (v2.3
    XSD) is kept for manual download and archiving. Returns
    `Leveransebekreftelse` (`dialogId`, `forsendelseId`, `meldingsId`).
  - **Tilbakemelding A03 (`skatteetaten/amelding-tilbakemelding-api` v0.1.0):**
    `https://ameldingtilbakemelding.api.skatteetaten.no/v1` in production and
    `https://ameldingtilbakemelding.api.skatteetaten-test.no/v1` in test
    (override via `SKATTEETATEN_AMELDING_TILBAKEMELDING_API_BASE_URL`).
    Skatteetaten posts A03 feedback as a new transmission on the submission's
    Altinn Dialogporten `dialogId` carrying `consumerType: "Api"` attachment URLs
    to `/v1/forsendelser/{forsendelseId}`. `amelding/service.py:poll_a03_feedback`
    reads `dialogId` via `integrations/altinn/dialogporten.py`
    (`digdir:dialogporten`), verifies `party_matches_orgnr` and trusted hostname,
    returns unchanged `sendt` while processing is still pending, and fetches
    `A-meldingTilbakemelding` (`mottak[]`, `mottattLeveranse[]`,
    `innbetalingsinformasjon`, nested `avvik[]`) with `skatteetaten:innrapporteringamelding`.
- **Avstemmingsrapport A-melding (A07)** runs on dedicated hosts separate from
  `api.skatteetaten.no` (`https://ameldingavstemmingsrapport.api.skatteetaten.no/v1`
  in production, `https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1`
  in test; OpenAPI `skatteetaten/avstemmingsrapport-amelding-api` v1.0.2, scope
  `skatteetaten:innrapporteringamelding`, resource
  `ske-avstemmingsinformasjon-amelding`). It is a three-step async flow
  (`POST /bestillinger` with `utenInntektsmottakere: true` → poll
  `GET /bestillinger/{id}` while `OPPRETTES` → `GET /rapporter/{id}`;
  `INGEN_DATA` / HTTP 204 means no A-melding was filed for the period).
  `integrations/skatteetaten/amelding/` resolves these hosts automatically
  from `SKATTEETATEN_API_BASE_URL` (override via
  `SKATTEETATEN_AMELDING_AVSTEMMING_API_BASE_URL`).
- **Skattekort til arbeidsgiver (`integrations/skatteetaten/skattekort.py`)**
  uses OpenAPI `skatteetaten/skattekort-til-arbeidsgiver-api` v3.0.1 under
  `/api/forskudd` (`https://api.skatteetaten.no/api/forskudd` in prod,
  `https://api-test.sits.no/api/forskudd` in test; override via
  `SKATTEETATEN_SKATTEKORT_API_BASE_URL`; scope
  `skatteetaten:skattekorttilarbeidsgiver`, Altinn systembruker resource
  `ske-skattekort-til-arbeidsgiver`, error codes `FOR_*`). The older guessed
  `/api/skattekorttilarbeidsgiver/v1` path returned HTTP 404 in production and
  was replaced. Flow:
  1. `POST /bestillSkattekort?idempotensid=<uuid>` with `inntektsaar`,
     `bestillingstype: "HENT_ALLE_OPPGITTE"`, `varslingstype: "INGEN_VARSEL"`,
     `kontaktinformasjon: {"epostadresse": ...}`, and
     `forespoerselOmSkattekortTilArbeidsgiver.arbeidsgiver` (chunked at at most
     1 000 `arbeidstakeridentifikator` per request). Returns
     `bestillingsreferanse`.
  2. Poll `GET /skattekortTilArbeidsgiver/svar/{bestillingsreferanse}`: HTTP 204
     means the order is still being processed; HTTP 200 returns
     `arbeidsgiver[].arbeidstaker[]` with `resultatForSkattekort` and
     `skattekort.forskuddstrekk[]` (Dialogporten delivery was retired
     2026-12-15).
  3. Match `loennFraHovedarbeidsgiver` vs `loennFraBiarbeidsgiver` from the
     employee's primary employment flag, handling `trekktabell`, `trekkprosent`,
     `frikort`, `kildeskattPaaLoenn`, and `ikkeTrekkplikt` (0 % withholding).
     Upstream errors are logged once at `WARNING` in the client with structured
     zero-PII context (`status`, `code`, `correlation_id`, `detail_keys`) so
     `domain_error_handler` records a single `/drift` error on HTTP 502.
- Follow `skatteetaten.no/samarbeidspartnere/sluttbrukersystemer/sbs-nyheter/`
  and the repo; fellesmøter are ~quarterly, announced there.
