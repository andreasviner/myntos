# The operator's page and the error log

What Myntos keeps that belongs to no company, in one place for whoever runs
the deployment: aggregate deployment statistics, every stranger's feedback in
their own words ([feedback.md](feedback.md)), and what failed on the server.
The page is `/drift/`, behind `/api/v1/drift/*`; the failures are the table
`server_error`, filled by a logging handler. Built 2026-10-28 (migration
`9c4f2e7a1b35`), the day a customer wrote that he got «Noe gikk galt hos oss»
importing from Fiken, and the only way to find out what had happened was to
ssh in and grep the journal, which names the client's address next to every
traceback.

Read this before touching `domain/server_errors/`, `domain/operator/`,
`auth/operator.py`, `api/v1/operator.py`, `pages/drift.astro`, `lib/drift.ts`,
**any log call at ERROR** (what it logs ends up here, minus its values), or the
personvernerklæring's bullet on server errors.

## Setting it up

```
cd backend
uv run python -m myntos.auth.operator
```

prints a new key, `myntos_op_…`, for the password manager, and the line
`OPERATOR_KEY_SHA256=…` for `.env`. Put the line in, restart the backend, open
`/drift/` and paste the key. The key is not stored anywhere on the machine; a
lost key is replaced by running the command again, and the old one stops
working at the restart that reads the new digest.

## The key, and why it is not a role

The objection to an operator page was always that reading every stranger's
words would be the most attractive route in Myntos, guarded by whatever an
operator role turned out to be ([feedback.md](feedback.md)). So it is not a
role, and not anything a person or a company has:

- **One key per deployment, 256 random bits behind a prefix**, stored as its
  SHA-256 digest like every other credential (ARCHITECTURE.md, Security
  model). Compared in constant time. No lockout, because guessing it is not a
  way in. The prefix lets a secret scanner, and a person, recognise it.
- **A bearer token, never a cookie.** The page sends it with
  `credentials: 'omit'`, so the session cookie stays home, and a cross-site
  request cannot add the header, so there is no CSRF to guard. No session, no
  membership and no company's key opens the routes: they answer 401
  `not_the_operator` for all of them, as for a wrong key.
- **Off unless set.** Without `OPERATOR_KEY_SHA256` every route answers 404
  `operator_page_off`, which is what a self-hosted deployment, the test suite
  and CI get. A value that is not a digest (the key pasted where its digest
  goes, the likely mistake) also leaves the page off, says so in the 404, and
  logs a warning at startup; it does **not** stop the backend from starting,
  because a typo in an optional setting must not close the books on the next
  restart.
- **A leaked key can do little, and one thing that reaches somebody.** The
  routes read (including optional feedback screenshots via
  `GET …/tilbakemeldinger/{number}/skjermbilde`), set a feedback item's status,
  manage public status notices,
  mark a failure resolved, and, since the owner asked on 2026-12-11, mail a
  thank-you to a feedback item's own `contact_email`
  (`POST …/tilbakemeldinger/{number}/epost`, [feedback.md](feedback.md)). So a
  stolen key could write to the people who left an address, as Myntos from
  `kontakt@myntos.no`: only to that address, never with the sender's own text,
  and no faster than the mail guard allows per recipient. Nothing else
  (`test_a_leaked_key_reaches_these_routes_and_nothing_else` in `myntos-ki`).
  Deleting is for good, so it stays in the shell
  (`python -m myntos.domain.feedback.triage`), and a route that deletes
  feedback, or mails any address other than the item's own, must not go under
  `/drift`. Feedback is never shown publicly.
- **Never for agents.** Core `/api/v1/drift/*` routes (`feil`, `tilbakemeldinger`, `statistikk`, in `api/v1/operator.py` + `domain/operator/stats.py`) are in `_NOT_FOR_AGENTS`, and the optional KI plugin's `GET /api/v1/drift/ki-sporsmal` is in `_PLUGIN_NOT_FOR_AGENTS` (`tests/test_agent_surface.py`), with `/drift/` in `_PAGES_WITHOUT_HELP`. On self-hosted installations without `myntos-ki`, `/drift/` serves errors, feedback, and core deployment statistics standalone (with all companies under `free` and KI cards hidden). An agent in the operator's terminal can use the triage command like the operator.
- The key stays in the tab's `sessionStorage` until the tab closes or «Lås» is
  pressed, never `localStorage`. Everything a stranger wrote is put on the page
  with `textContent`.

## Deployment statistics: counts only, never a company

`GET /api/v1/drift/statistikk` (`domain/operator/stats.py`) answers the
operator's overview questions across the deployment:

- **Companies and users:** open companies (`closed_at IS NULL`), how many are
  Altinn-confirmed, how many have posted vouchers, closed companies held for
  five-year statutory retention, and active user accounts (excluding deleted
  tombstones).
- **Companies over time (`companies_over_time`):** one entry per calendar day
  (`Europe/Oslo`) from the earliest `company.created_at` (migration
  `c3d4e5f6a703`) through today, carrying end-of-day `active` and Altinn-confirmed
  `verified` open counts plus daily `created` and `closed` counts. Empty when no
  companies exist; the final day reconciles with `companies.active` and
  `companies.verified`. Rendered on `/drift/` with `lib/charts.ts` as a
  cumulative line chart or a newly-created column chart over the full history,
  last 90 days, or last 30 days.
- **KI tiers:** every open company grouped across `free` («Gratis») and the
  active KI plans (`start`, `pluss`, `pro`, plus any retired code still active),
  summing to `companies.active`. An active monthly `KiSubscription` outranks a
  running legacy `KiPeriod` (supplied by the optional `myntos-ki` plugin via
  `myntos.ext.operator_tier_counts`), and subscriptions
  set to end at period end are counted under `canceling`.
- **Login methods (`login_methods`):** active user accounts
  (`deleted_at IS NULL AND is_active IS TRUE`, reconciling with
  `companies.users`) grouped by sign-in method (`email` for accounts with a
  password, `google`, `microsoft`, `apple`, and `bankid`) and split by Altinn
  confirmation: `confirmed` counts users who hold a `CompanyMembership` on at
  least one open Altinn-confirmed company (`closed_at IS NULL AND verified_at
  IS NOT NULL`), and `unconfirmed` counts the rest (users with only unconfirmed
  companies or no company yet). A BankID account counts under `bankid` alone; a
  user holding multiple methods (e.g. both password and Google) is counted under
  each method while `total`, `confirmed`, `unconfirmed` and `multi_method`
  report distinct active users.
- **Invoices and EHF:** issued invoices, credit notes, drafts and 30-day
  issuance; outbound Peppol EHF transmissions (`sent = delivered + pending`,
  plus `failed` and 30-day count), received EHF documents, and open companies
  registered for Peppol sending and ELMA receiving.
- **Bookkeeping and filings:** posted vouchers, archived bilag files, and filed
  MVA, skattemelding, aksjonærregister (RF-1086) and årsregnskap (RR-0002)
  submissions.
- **Open Banking / PSD2 (`open_banking`):** strictly zero-PII aggregate health
  across the deployment: active ZTL environment (`sandbox` or `production`),
  API and webhook configuration booleans, accepted and in-progress company
  onboardings, active and expiring-soon consents, connected accounts, 30-day
  payment counts (`total`, `completed`, `failed`), currently pending payments
  (`Unsigned` / `PartlySigned` / `InProgress`), and inbound ZTL webhooks in the
  last 24 hours. Never includes organisation numbers, names, account numbers,
  or monetary amounts.
- **KI analysis (`ki_analyse`):** deployment-wide counts of KI analysis runs in
  the last 24 hours, 7 days and 30 days grouped by `kind` (`merking`, `dyp`,
  `revisor`, `rydding`) and `status` (`done`, `failed`, `cancelled`, `running`,
  `queued`), total tokens reported (`tokens_total`) and plan-charged
  (`tokens_charged`), failure counts grouped by `error_code`, stored `dyp` and
  `revisor` report counts, and total `dropped_paragraphs` across `dyp` reports.
- **Resolution times (`resolution`):** count and average solve duration in
  seconds for user-submitted bug reports (`feedback` rows with `kind = 'bug'`,
  `status = 'done'`, and logged `resolved_at`) and for resolved `server_error`
  kinds (`resolved_at - first_seen_at`).

It returns aggregate counts and nothing else: no company name, organisation
number, user email, prompt text, report prose or monetary amount, so it stays
inside the same boundary as the error log below and discloses no company's books
even if the operator key leaks.

## The error log: the code, never the data

It runs for every company, whatever it chose under «Del data for å forbedre
Myntos»: what it keeps names no company, so it is operation and not sharing
([data-sharing.md](data-sharing.md)). Anything that would make a row point at
a company breaks that, as well as what follows.

Every record logged at ERROR or above under the `myntos` logger is also boiled
down (`recorder.boil_down`) and counted in memory. A lifespan task writes the
counts every ten seconds, and once more when the process stops. One row per
*kind* of failure, with a count and the first and last time, so a page that
polls a broken route every two seconds is one row and not forty thousand.

What the row keeps:

- the exception's qualified type, and up to three types it was raised from;
- the latest traceback's frames: file (relative to `site-packages/` or `src/`,
  never the machine's own paths), line, function, and the source line read
  from the file. `traceback.extract_tb` without locals, so no value from the
  time is in it;
- the logger and the log line's **template**, before its arguments were put in;
- the route as its **template**, `POST /api/v1/companies/{company_id}/…`, or the
  normalized browser page path (`/faktura/`, `/companies/{id}/bilag/`) for
  frontend runtime errors. `UnhandledErrorMiddleware` (pure ASGI, so post-header
  `DbSession` commit, `BackgroundTasks`, and `StreamingResponse` crashes are
  captured too) binds the active request scope via `recorder.bind_request_scope`
  so *any* `logger.error` / `logger.exception` anywhere in the request call stack
  automatically inherits the route template without having to pass `extra`.
  `OuterErrorLoggingMiddleware` sits outermost as a safety net for crashes in
  outer middlewares (every HTTP middleware in `main.py`, namely
  `EnglishResponseAuditMiddleware`, `UnhandledErrorMiddleware`, `RequestLanguageMiddleware`,
  `IdempotencyMiddleware`, `BodySizeLimitMiddleware`, `CORSMiddleware`,
  `PortalScopedCorsMiddleware`, `SecurityHeadersMiddleware`, and
  `OuterErrorLoggingMiddleware`, is pure ASGI rather than `BaseHTTPMiddleware` so
  clean `ClientDisconnect` returns never raise `RuntimeError("No response returned.")`),
  `domain_error_handler` logs handled 5xx errors **and**
  unexpected write/posting 4xx domain errors escaping read-only `GET`/`HEAD`
  routes (`_UNEXPECTED_ON_READ_ERRORS`: `PostingError`/`TaxRateNotFoundError`,
  `UnknownTaxCodeError`, `UnknownCashFlowTypeError`, `TaxCodeNotAllowedError`,
  `InactiveAccountError`, plus zero-PII `ERROR` logs when `usable_tax_codes_with_rates` or
  cash-flow forecasts encounter a missing standard 2022+ VAT rate on an open
  financial year so broken read pages reach `/drift/` immediately),
  `http_error_handler` logs explicit 5xx `HTTPException`s (except HTTP 503 caused
  by an intentionally unconfigured optional OIDC provider,
  `ProviderNotConfiguredError` such as bot/crawler probes of
  `/auth/bankid/callback` when BankID is not enabled, which stay at WARNING so
  crawlers cannot inject `/drift/` rows or arm the 1-hour alert window, while
  broken/unreadable provider keys raise `ProviderMisconfiguredError` and still
  log at ERROR), and
  `validation_error_handler` logs first-party and approval-replay FastAPI 422
  `RequestValidationError`s at ERROR without request input values (while
  external third-party API/agent-key 422 payload mistakes via `myntos_at_` /
  `myntos_ik_` / `myntos_ck_` / `myntos_rt_` or `/agent/token` / `/agent/revoke`
  stay at WARNING in the journal so external client typos do not clutter
  `/drift/`). Lifespan background tasks carry done-callbacks
  (`_supervise_task`) and the event loop installs an unhandled exception handler
  so orphaned `asyncio.Task` crashes also reach `/drift/`. External integration
  failures that degrade gracefully (Løynd, Vertex AI EU, failed KI analysis runs,
  Brreg, Mollie, Ademico, Norges Bank, Peppol SMP, Open Banking, Altinn,
  Skatteetaten, Maskinporten, ID-porten, OIDC (including web flow-cookie
  mismatches, verified provider refusals on both web and mobile, and profile
  processing failures), outgoing mail, missing R2 archive blobs, and silent
  `bilag-zip` migration matcher/format anomalies; collapsed unstructured matches,
  unparseable or 0%-matched structured `bilag/<year>/` folders on existing voucher
  years, unrecognized accounting XML root elements, and archive decompression
  errors; and SAF-T ZIP / `<AuditFile>` detection, intake, and background
  import anomalies; split-part refusals, SAF-T-named ZIPs yielding no
  recognized export, archive extraction failures, structural `<AuditFile>` and
  non-SAF-T ledger parse failures, operational limit refusals (`MAX_FILES`,
  `MAX_UPLOAD_BYTES`, `MAX_DOCUMENT_BYTES`, `MAX_HEAD_BYTES`, `MAX_LINES`,
  `MAX_TOTAL_LINES`, nested ZIP / sniff caps, active-import cap), missing
  working-store objects, vendor-format blocking review findings
  (`flere_mva_koder`, `bilag_i_ubalanse`, `ukjent_konto`, `mva_kode_ukjent`),
  and unexpected background read/post domain errors) are logged at ERROR with static templates and zero customer content,
  prompts, or secrets. Likewise, when an English (`lang=en`) API response still
  carries untranslated Norwegian system prose in `error_messages_en.py` or on
  allowlisted system fields (`detail`, `error`, `step`, `findings`, `warnings`,
  `blocking`, `violations`, `validation_issues`, `review.findings`,
  `result.findings`), `myntos.core.i18n_audit` (`EnglishResponseAuditMiddleware`
  and `report_untranslated_text`) logs a zero-PII ERROR with a static template
  and allowlisted finding code only (zero text content, zero overhead on `nb`
  requests). Handled 4xx refusals and customer-owned custom KI backend
  / outbound webhook failures stay at WARNING so they remain traceable in the
  journal without cluttering `/drift/`.

What it does not keep, by design, and `test_the_table_has_no_column_that_could_name_anybody`
lists the columns so that adding one sends you here:

- no user, company, IP address or user agent, and no foreign key;
- **no exception message.** `KeyError: 'Ola Nordmann AS'`, a database error
  quoting the row it refused and a parser quoting the bilag are all messages.
  The type is kept, the words are not;
- **no log arguments.** This is why ruff's `G` rules are on: an f-string or a
  `%` inside the log call would put the values into the template, and the
  template is kept. `logger.exception("SAF-T-innlesing %s feilet", import_pk)`,
  never `logger.exception(f"SAF-T-innlesing {import_pk} feilet")`. A record
  whose message is not a string at all keeps only its type (`<dict>`);
- **not the path asked for**, which names the company. The template does not.

Two failures are the same kind when the logger, the template, the route, the
types and the (file, function) of Myntos's own frames match (including
`/_astro/` frontend assets with Vite's 8-character build hash stripped inside
the fingerprint so one frontend bug stays on one row across deploys). Line
numbers are left out of that, so a deploy that moves code does not split a
failure in two; the stored frames are the latest occurrence's, so the line
numbers shown are the running code's.

### Browser and mobile runtime errors (`POST /api/v1/klientfeil`)

All three static frontends (`myntos.no`, `timelister.myntos.no`, and
`ansatt.myntos.no`) and the native mobile companion app (`mobile`, sending
`X-Myntos-Client: mobile_app` without a browser `Origin` header) report
unhandled JavaScript exceptions, unhandled promise rejections, local file
upload preparation errors, corrupt SSE frames, non-JSON 5xx proxy responses,
`WrongCompanyError` tenant-wall triggers, unexpected non-`ApiError` runtime
exceptions inside guarded `catch` blocks, and untranslated/mixed Norwegian
prose remaining inside system findings, error, or status containers in English
UI (`kind: "untranslated_en_ui"`, `exception: "I18nLeakError"`, carrying only
the sanitized page path and allowlisted slot name such as `i18n.findings`).

- **Same zero-PII boundary as server errors:** the client strips error messages,
  query strings, URL hashes, numeric/UUID/token path segments, and all
  extension/third-party stack frames before sending, with `credentials: 'omit'`
  so session cookies and bearer tokens never accompany error reports.
- **First-party inline-script ownership (`myntosInline*`) and frameless injection filtering:**
  browser extensions and iOS WKWebView user scripts (`WKUserScript` `user-script:`,
  `evaluateJavaScript`, extension `eval` / `<anonymous>` / `VM*` snippets) inject
  scripts whose stack either points at the page URL (`<page>`) at arbitrary line
  numbers or produces zero first-party frames (`frames: []`). Every executable
  `<script is:inline>` IIFE and timer callback in Myntos therefore uses a
  `myntosInline*` function name, `clienterrors.ts` drops unhandled web errors
  with zero first-party frames or unowned `<page>`-only frames (and recognizes
  V8 `async`/`new`/`[as ...]` frames so real first-party stacks are preserved),
  and `api/v1/client_errors.py` mirrors the frameless / line-1 guard server-side
  so cached pre-deploy tabs cannot pollute `/drift/` (while keeping all `/_astro/`,
  `myntosInline*`, `caught_error`, API/SSE, i18n, and mobile reports).
- **Strict server allowlisting & anti-amplification:** `api/v1/client_errors.py`
  checks `Origin` against `settings.all_cors_origins` for web apps (and requires
  no `Origin` plus `X-Myntos-Client: mobile_app` for `app="mobile"`), reads the
  body manually with a 16 KiB ceiling (so malformed bot traffic never trips
  `validation_error_handler` and never pollutes `/drift/`), maps an allowlisted
  `kind` enum to a server-owned static `template`, forces `code=None` on every
  frame, applies a global in-memory rate limit (zero IP addresses stored), and
  suppresses `/api/v1/klientfeil` from `uvicorn.access`.
- **Stored in the same `server_error` table** under `myntos.frontend.web`,
  `myntos.frontend.timelister`, `myntos.frontend.ansatt`, or
  `myntos.frontend.mobile`, displayed on `/drift/` with a client source badge
  and source filter (and without the backend `journalctl` command).

The journal still has the whole of it: the message, the values, the request
line with the client's address. Each failure on the page carries the
`journalctl` command for the minutes around its last occurrence, in UTC. That
is the way from the page to the details, and it needs the machine.

A source line can still hold a literal someone wrote into the code. That is
code, not data: a test that raises `RuntimeError("Ola Nordmann AS")` sees the
name in its frame, and the tests raise from a variable for that reason.

### What is caught, and what is not

Only `myntos.*` loggers: a library that logs an error it then handled has not
failed, and a request it broke is caught anyway, by the middleware. Below
ERROR is not caught, and `_log_our_own` keeps the `myntos` logger at most at
ERROR even if `LOG_LEVEL=CRITICAL` (applying `LOG_LEVEL` on the stderr stream
handler) so `RECORDER` never drops errors. The recorder's own complaint, when
the database is down or the flush loop hits an unexpected error, is a WARNING
for that reason, and `_notify` wraps mail delivery in `suppress_recording()` so
a mail failure logged by `myntos.core.mail` at ERROR cannot recurse back into
the recorder. Meanwhile the counts are put back and tried with the next write,
at most 200 kinds held at once; past that the journal has them.

A failure the operator marked resolved opens again by itself when it happens
again after that moment. Kinds not seen for `SERVER_ERROR_RETENTION_DAYS` (90)
are deleted by the daily purge in `main.py`, resolved or not.

### The mail: a ping, never the data

The page has to be opened to be read, and nobody opens it on a hunch. On
2026-11-02 an MVA-melding stopped at Altinn with a 500, and the operator
learnt it from the person who had pressed the button. So, with
`SERVER_ERROR_NOTIFY_TO=<address>` or `DEVELOPER_MAIL=<address>` in `.env`
(`SERVER_ERROR_NOTIFY_TO` wins if both are set), the write that stores the
counts also mails that address when a kind of failure is **new, or open
again** after being marked resolved. A kind already open does not mail again.

- **What it carries:** the page's own columns for up to five kinds (number,
  route template, exception type, logger, log template), how many are open,
  and the link to `/drift/`. Code, never values: mail leaves through
  Cloudflare without an EEA promise (ARCHITECTURE.md § What the mail provider
  sees), which is the same reason the row keeps what it keeps.
  `server_errors/mail.py` builds it, and the tests hold that a value logged as
  an argument is not in it.
- **One an hour at most.** The quiet hour starts when a mail goes, and news
  inside it is not mailed later either: the page lists it, and the mail that
  went said how many were open. The hour is the process's (`notified_at` in
  memory), so a restart can mail sooner.
- **Unset, nothing is sent**, and nothing else changes: the failures are
  stored and on the page either way. A mail that fails to go is a WARNING,
  never an ERROR, for the reason the recorder's own complaints are.

The hosted deployment's `*@myntos.no` catch-all routes to the inbound invoice
Email Worker (`myntos-inbound-email`), not to the owner, so `drift@myntos.no`
is **not** forwarded automatically (only `kontakt@myntos.no`,
`conduct@myntos.no`, `no-reply@myntos.no`, and `andreas@myntos.no` have
explicit routing rules). Set `DEVELOPER_MAIL` or `SERVER_ERROR_NOTIFY_TO` to a
routed address or directly to the operator's mailbox.

## Anonymous AI questions (`GET` / `PUT` / `POST /api/v1/drift/ki-sporsmal`)

To understand what users actually ask Myntos's AIs and where answers or
workflows fall short, `ki_question_log` (in the optional `myntos-ki` plugin,
migrations `a7b8c9d0e107`, `d0e1f2a3b410`, and `b0c1d2e3f420`) records user
prompts, redacted AI replies, allowlisted `skills_used`, and redacted prior
turns (`previous_messages`, up to 12 turns) centrally inside
`KiRequest.finish()` in `myntos-ki`'s KI router (plus the deterministic no-model
fallback in the same route). Every interactive AI surface (`frontpage`, `chat`,
`help`, `faktura`, `bilag`, `timelister`, `ansatt`) attaches a lightweight
`KiQuestionMeta` to `ki_request()` so logging lives in one place alongside
weekly quota accounting. The question field on `/analyse/` is the exception: no
model answers there, so the search itself records what a signed-in person typed
(`surface = analyse`, `ki_used = false`, never a filter or an agent key's call),
with one line on how it was understood and how many lines it found in place of
an answer. Background `analyse` jobs ask no question of anybody's and leave a
trail of their own ([below](#background-ai-runs-get-apiv1driftki-kjoringer)).

- **Strict anonymity & PII redaction:** `ki_question_log` has **no**
  `company_id`, `user_id`, `ip`, `thread_id`, or foreign key
  (`test_the_table_has_no_column_that_could_name_anybody`). Before insert,
  `myntos_ki.ki_questions.redact` deterministically scrubs `question`, `answer`,
  and every entry in `previous_messages` of company names, user names, party
  names, email addresses, external URLs, IBANs, Norwegian VAT/bare orgnrs,
  11-digit bank accounts and fødselsnumre, long digit strings, phone numbers,
  monetary amounts, and unknown `<Name> AS/ASA/NUF/ANS/DA` strings, while
  keeping 4-digit NS 4102 accounts, calendar years/dates, and internal
  `/frister/`-style routes readable. `skills_used` keeps only short lowercase
  allowlist-shaped skill names.
- **Triage status tags (30-day retention):** Every new row starts at
  `triage_status = 0` (`Ubehandlet`) alongside optional `triage_note` (max 240
  chars, also scrubbed through `redact` before saving) and `triage_updated_at`:
  `0` unprocessed, `1` OK, `2` technical error, `3` missing feature, `4` AI
  knowledge gap / wrong answer, `5` spam/test, `6` UX friction, `7` needs human
  review, `8` model too weak (model misunderstood intent/context or failed basic
  reasoning), plus `+20` handled variants (`22, 23, 24, 26, 27, 28`) once an
  actionable item has been analyzed and fixed or logged. Because these columns
  live directly on `ki_question_log`, triage tags expire and purge automatically
  with the row after 30 days.
- **Best-effort savepoint:** `ki_question_log.record()` runs inside
  `db.begin_nested()` and logs any storage error at WARNING only, so logging can
  never fail or roll back a user's AI response.
- **30-day retention:** rows older than `KI_QUESTION_LOG_RETENTION_DAYS` (30 by
  default) are purged automatically by the daily purge loop in `main.py`.
- **Collapsed, paginated & triagable on `/drift/`:** `GET /api/v1/drift/ki-sporsmal`
  accepts optional `surface`, `outcome`, `triage_status`, `q` (matching
  `question`, `answer`, or `triage_note`), `limit`, `offset`, and
  `include_items=false` (summary-only counts without row payloads). `/drift/`
  loads only summary counts and clickable status chips by default and fetches
  20 rows per page only when expanded. `PUT /api/v1/drift/ki-sporsmal/{number}/status`
  updates a row's triage status and optional note, and
  `POST /api/v1/drift/ki-sporsmal/klassifiser` classifies unprocessed (`0`) rows
  serially one-by-one (with a gentle 2 s pause between items) using Løynd's free
  tier (`loynd-lite`) only. All text is rendered strictly with `textContent` on
  `/drift/`.

## Background AI runs (`GET /api/v1/drift/ki-kjoringer`)

For «it stopped» and «it took all night». Every run behind `/analyse/`
(tagging, document reading, «Dyp analyse», «KI-revisor») leaves a trail in
`ki_run_event` for 30 days, and the page shows the customer the run's number.

- `GET /api/v1/drift/ki-kjoringer?problemer=true&dager=30&limit=&offset=`: the
  runs, newest first. With `problemer=true` only those that failed or ended with
  an error code, those still active that nothing has been heard from for two
  hours, and those with a question, document or batch that did not go well.
- `GET /api/v1/drift/ki-kjoringer/{number}`: one run step by step, and the
  documents it read, by the id of their attachment.

Both are numbers and codes by construction (`myntos_ki.operator.runs` picks its
columns by name): never the company, the period's figures, the run's notices or
what a document says. On `/drift/`, **KI-kjøringer** looks a number up and
fetches the list only when it is opened. Outcomes are shown as the codes they
are. The ones that mean trouble in a customer's words:

| Outcome | Where | What it means |
|---|---|---|
| `ki_unavailable` | question, run | The model did not answer, also after waiting and trying again. `cause` and `http` say why |
| `ki_quota_exhausted`, `ki_plan_required`, `ki_subscription_required` | question, run | The company's KI plan is used up or missing for the level asked for |
| `ki_turned_off` | run | Somebody turned KI off for the company while it ran |
| `internal_error`, `error` | run, question | A fault in the code: look in the error log for the same time |
| `not_opened` | document | The file could not be fetched from the store |
| `uleselig` | document | The file holds nothing KI can read. `reasons` says why |
| `feilet` | document | The model gave no usable answer. A later run tries again |
| `some_failed` | vouchers | Some of a batch gave no usable tags, counted by reason |

`again` (taken up after a restart), `reused` (the stored report was still right)
and `cancelled` (somebody stopped it) are news, not trouble.

What goes wrong in the filings is logged at ERROR since 2026-11-02 (a check
or a submission that failed at Skatteetaten or Altinn, for both the
MVA-melding and the skattemelding, plus unsupported/unknown forhåndsfastsetting
formats, unexpected `klargjoerforhaandsfastsetting` refusals, and Skatteetaten
`validertMedFeil` rejections, all logged with static templates and enum codes
only, zero customer data), so it lands here and in the mail.

## Tests

`tests/test_server_errors.py` holds what is kept and what is not, grouping,
reopening, storing after a failed write and the purge.
`tests/test_operator_core.py` holds the key: off until set, a session or a company's
key is not it, the digest is not it, and what the routes may change. The
recorder is process-wide, so `conftest.an_empty_error_recorder` empties it
around every test; without that, a failure one test logs on purpose would be
written into the next test's database by its lifespan.

## Gaps

- **One key, one person.** There is no second operator and no record of who
  looked, because there is nobody else to tell apart.
- **Opaque third-party browser errors.** Cross-origin `"Script error."` events
  and failures originating solely inside browser extensions or blocked
  third-party scripts are intentionally dropped to keep `/drift/` actionable.

## Public status notices (`/api/v1/drift/status/hendelser` -> `/status/`)

Public customers never access `/drift/`. Instead, the operator can publish,
update, resolve, or delete public service notices and scheduled maintenance
entries from the **Driftsmeldinger** section on `/drift/`, backed by
`GET`/`POST /api/v1/drift/status/hendelser` and
`PATCH`/`DELETE /api/v1/drift/status/hendelser/{incident_id}` (behind
`require_operator`, never exposed to sessions or agent keys). Active incidents
immediately surface on `GET /api/v1/status` and `/status/` and roll into the
90-day uptime history strip.
