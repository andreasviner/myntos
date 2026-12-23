# Maskinporten

Machine-to-machine auth for Norwegian government APIs. Verified against
official sources 2026-07-18. The code contract is
`myntos.auth.maskinporten.client.TokenProvider`, and
`JwtGrantTokenProvider` in the same module implements it; what the
deployment owner supplies is the client registration and the key, not code.

> **Scope of what Maskinporten buys you (2026):** retrieval and information
> APIs only. Validation and **submission** of MVA-melding and skattemelding
> require **ID-porten** (a person). Don't design headless submission; see
> [ARCHITECTURE.md](../ARCHITECTURE.md#the-two-auth-planes-this-is-the-part-everyone-gets-wrong).

## Endpoints (verified live)

| | Test | Production |
| --- | --- | --- |
| Well-known | `https://test.maskinporten.no/.well-known/oauth-authorization-server` | `https://maskinporten.no/.well-known/oauth-authorization-server` |
| Issuer / `aud` | `https://test.maskinporten.no/` | `https://maskinporten.no/` |
| Token endpoint | `https://test.maskinporten.no/token` | `https://maskinporten.no/token` |

Fetch issuer/token endpoint from the well-known document at runtime (Digdir's
recommendation) rather than hardcoding. `ver2.maskinporten.no` is dead
(since 2024-06-10); distrust old docs that mention it.

## The JWT grant (RFC 7523)

POST `application/x-www-form-urlencoded` to the token endpoint with
`grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer` and
`assertion=<signed JWT>`:

| Claim / header | Value | Sharp edge |
| --- | --- | --- |
| `aud` | The issuer string | **Must match exactly, trailing slash included, single value**, else `invalid_grant` |
| `iss` | Your `client_id` | |
| `scope` | Whitespace-separated scopes | |
| `iat`/`exp` | UTC | `exp − iat ≤ 120 s`; `iat` checked against Maskinporten's clock with ~10 s tolerance; server clock skew is a real failure mode |
| `jti` | UUID per request | Grants are **single-use**: never retry with the same assertion, regenerate |
| header `kid` **or** `x5c` | Pre-registered JWK id, or full virksomhetssertifikat chain | |
| Signing | RS256/RS384/RS512 | |

Response: `access_token` (self-contained JWT, **non-revocable**),
`expires_in`, `scope`. Treat the token as opaque; cache in memory until
`expires_in − 30 s`, keyed by
`(scope, organization, systemuser_org, external_ref)`: the sorted scopes, the
delegating organization, and the system user's customer and `externalRef`
(`auth/maskinporten/client.py`), because a token carries its authority in its
claims. Actual lifetimes vary
per scope (some 10 min, Skatteetaten's skattemelding scope issues 8 h tokens).

## Client registration & keys

- Register in Digdir self-service: `sjolvbetjening.samarbeid.digdir.no`
  (prod) / `sjolvbetjening.test.samarbeid.digdir.no` (test, self-signup with
  org-domain email). Client: `integration_type` Maskinporten,
  `token_endpoint_auth_method` `private_key_jwt`, grant type jwt-bearer.

### Scopes to put on the Maskinporten client

The scope picker is filtered by API provider: select **Skatteetaten** and
**Digitaliseringsdirektoratet/Altinn**, not the hundreds of unrelated ones.

| Scope | Why |
| --- | --- |
| `altinn:instances.read` | Read Altinn 3 app instances (skattemelding, MVA, brreg årsregnskap) |
| `altinn:instances.write` | Create instances and upload data |
| `skatteetaten:formueinntekt/skattemelding` | Fetch/validate skattemelding + næringsspesifikasjon |
| `skatteetaten:formueinntekt/skattemelding/eiendom` | Optional: property valuation data |

**Do not** add: `altinn:serviceowner/*` (service owners only; fails
delegation checks for end-user systems), KRR scopes (contact register,
irrelevant), or `skatteetaten:mvameldingvalidering`, which is an **ID-porten**
scope and belongs on the separate ID-porten client, since MVA validation and
submission require a logged-in person. The production Maskinporten client does
carry it, and Maskinporten issues tokens for it (ROADMAP, phase 0b); that is
harmless and unused, because validation always goes out on the person's token
and no code path asks Maskinporten for it. (`skatteetaten:mvameldinginnsending`
is retired altogether; see mva.md.)

The Altinn scopes are available immediately. Skatteetaten's scopes can be
*added* to the client in both environments, but they stay inert (the portal
marks them **"Tilgang mangler"**) until Skatteetaten grants your
organization access. **This applies to the test environment too**, so
skattemelding work is gated on the application (ekstern-Jira form + accepting
the bruksvilkår), not just production. Leaving ungranted scopes registered is
harmless; just don't request them in the JWT grant, since Maskinporten
rejects the whole token request if any requested scope is unauthorized.

Useful consequence: `altinn:instances.read` / `.write` alone are enough for
the **Brønnøysundregistrene årsregnskap** filing, so that integration is not
blocked by Skatteetaten onboarding.

Naming: include the environment in the display name (e.g.
`Myntos (test)`), because test and prod are separate registrations and
you will have both. Keep the description specific: Digdir and the API
providers read it when reviewing access requests.
- **Default: per-installation self-generated RSA JWK** (`kid` header).
  Digdir explicitly recommends this over spreading virksomhetssertifikat.
  Registered keys **expire after max 1 year**; build a rotation runbook or
  production silently breaks on the anniversary.
- Optionally support `x5c` with a Buypass/Commfides virksomhetssertifikat for
  enterprises that have one. Suppliers must never hold customers'
  certificates.
- One Maskinporten client and one ID-porten client per environment, each
  meant to hold only scopes some code path requests; never copy a client's key
  across installations. Not one client per API: a Maskinporten token is already
  requested with just the scope its call needs, and an ID-porten login is
  requested with only the scopes its `purpose` needs (see
  [Purpose-scoped ID-porten logins](#purpose-scoped-id-porten-logins-least-privilege)),
  so more clients would mean more keys to rotate and no narrower token
  ([ARCHITECTURE.md § Security model](../ARCHITECTURE.md#security-model)).

## Altinn token exchange

For Altinn 3 apps (skattemelding, MVA) the Maskinporten/ID-porten token is
not the final credential; exchange it:
`GET {altinn_platform}/authentication/api/v1/exchange/{maskinporten|id-porten}`
(test `platform.tt02.altinn.no`, prod `platform.altinn.no`). The returned
Altinn JWT is what the app APIs accept. End-user systems use scopes
`altinn:instances.read` / `altinn:instances.write` (the
`altinn:serviceowner/*` family is for service owners; requesting the wrong
one fails delegation checks).

Two things this fails on, both verified 2026-08-24:

- **`?test=true` is required on a test platform.** Without it the ID-porten
  exchange answers **403** and says nothing about a missing parameter.
  `myntos.integrations.altinn.tokens` derives it from the platform host, so it
  cannot be forgotten when environments change.
- **The ID-porten client needs an Altinn scope of its own.** The exchange is
  refused **403** for a token carrying only `openid`, which is what an
  ID-porten client registered with no Altinn scope issues: `scope: "openid"` and
  **no `aud` claim at all**, so there is nothing for Altinn to authorize.

  **Any one `altinn:*` scope fixes it**, registered on the ID-porten client in
  Samarbeidsportalen and then requested in `IDPORTEN_SCOPES`. What the scope
  *is* does not matter to the exchange; that the token has an Altinn audience at
  all does.

  This paragraph said "the scope is `altinn:enduser`" until 2026-09-03, because
  that is what was added in test on 2026-08-24 and the exchange went from 403 to
  a token with nothing else changed. It was the wrong conclusion from a true
  observation. **Production disproves it**: its ID-porten client has never held
  `altinn:enduser`, requests
  `altinn:accessmanagement/authorizedparties` as its only `altinn:*` scope, and
  exchanges tokens on every company confirmation. `altinn:enduser` came from
  Altinn's Altinn-2-era
  [ID-porten tutorial](https://altinn.github.io/docs/api/rest/kom-i-gang/tutorial-postman/id-porten-token/),
  and Samarbeidsportalen no longer offers it on either client: the
  `altinn:enduser/*` scopes still in the picker are labelled LEGACY and point at
  the same name without the prefix. Do not go looking for the checkbox.

  A separate report ([Altinn/altinn-authentication#7](https://github.com/Altinn/altinn-authentication/issues/7))
  says a test person must have logged into `tt02.altinn.no` once before their
  token can be exchanged. **Tried, and it changed nothing** (2026-08-24) - the
  missing scope was the whole cause. Recorded so nobody spends a second
  afternoon on it.

  Only the *person* plane is affected: the Maskinporten exchange works without
  any of this, because those tokens carry `altinn:instances.*`.

## Purpose-scoped ID-porten logins (least privilege)

`IDPORTEN_SCOPES` configures the **ceiling** of scopes registered and enabled on
the deployment's ID-porten client. At runtime, however, `GET /api/v1/skatt/idporten/start`
and `GET /api/v1/skatt/status` accept an optional `purpose` parameter so each
workflow asks ID-porten only for the minimal scopes it actually uses:

| `purpose` | Requested scopes (intersected with configured `IDPORTEN_SCOPES`) | Used for |
| --- | --- | --- |
| `identitet` | `openid` (+ `profile` if configured) | Personal identity link («Koble til ID-porten» on `/organisasjon/#tilgang`); **zero Altinn scopes** |
| `bekreft` | `openid`, `altinn:accessmanagement/authorizedparties` (+ `profile`) | Company ownership confirmation (`POST /api/v1/companies/{id}/bekreft`) and the Altinn authorized-parties picker on `/nytt-selskap/`; **never** requests `altinn:instances.read`/`.write` (inbox/archive/signing) or `skatteetaten:*` |
| `klienter` | `openid`, `altinn:clientdelegations/myclients.read` (+ `profile`, `altinn:accessmanagement/authorizedparties`) | Fetching delegated accountant clients on `/klienter/` |
| `mva` | `openid`, `skatteetaten:mvameldingvalidering`, `altinn:instances.read`, `altinn:instances.write` (+ `profile`) | Validating and submitting MVA-melding |
| `skattemelding` | `openid`, `skatteetaten:formueinntekt/skattemelding`, `altinn:instances.read`, `altinn:instances.write` (+ `profile`) | Fetching, validating, and submitting skattemelding + næringsspesifikasjon |
| `aarsregnskap` | `openid`, `altinn:instances.read`, `altinn:instances.write` (+ `profile`) | Creating and board-signing årsregnskap (RR-0002) in Altinn 3 |
| *(omitted)* | Full configured `IDPORTEN_SCOPES` | Backward-compatible fallback for callers that do not pass `purpose` |

**Why `bekreft` never asks for `altinn:instances.*` or `skatteetaten:*`:**
confirming a company or listing the companies a person may act for only calls
Altinn's `authorizedparties` API, which requires only
`altinn:accessmanagement/authorizedparties` (and as § Altinn token exchange
above proves, that single `altinn:*` scope already gives the token the Altinn
audience needed for token exchange). Asking for inbox/instance read-write or
tax-filing scopes during onboarding or company confirmation violates least
privilege and makes ID-porten's consent screen request far broader permissions
than the action uses.

**Scope recording, short lifetime, and agent approvals:**

- `GovernmentLoginAttempt` records both `requested_scope` and `granted_scope`.
- **No `refresh_token` is ever stored.** Only the short-lived `access_token` is
  Fernet-sealed (`sealed_token`), expires strictly per ID-porten's own
  `expires_in` (`exp`), and expired attempts are pruned daily.
- `GET /api/v1/skatt/status` accepts optional `?purpose=...` (reporting
  `logged_in: true` only when the user holds an unexpired login whose granted
  scopes satisfy that purpose) and returns `purposes: list[str]` listing every
  purpose currently satisfied by the caller's usable login(s).
- Held agent-key requests that require ID-porten (`key_send(..., id_porten=True)`)
  declare their required purpose in OpenAPI as `x-myntos-key-id-porten-purpose`,
  and approval checks `has_usable_login(..., purpose=...)` so a narrow
  `identitet` or `bekreft` login never satisfies an `mva`, `skattemelding`, or
  `aarsregnskap` approval.
- Note also that **Altinn 3 systembruker approval confirms company ownership
  without any ID-porten login in Myntos at all** (see
  [The approval is the customer's, in Altinn, and cannot be ours](#the-approval-is-the-customers-in-altinn-and-cannot-be-ours)).

## Which companies a person may report for: `altinn:accessmanagement/authorizedparties`

Altinn already holds the answer the setup form would otherwise ask a
regnskapsfører to type once per client. One call, with an **exchanged Altinn
token**:

```
GET {altinn_platform}/accessmanagement/api/v1/authorizedparties?includeAltinn2=true&includeAccessPackages=true&includeInactiveParties=true
Authorization: Bearer <Altinn token>
```

It answers with the parties the token's holder may act for (the same list
Altinn's own "Velg aktør" picker is built from) as a JSON array, main units
carrying their subunits.

Five things decide whether it works:

- **The scope is `altinn:accessmanagement/authorizedparties`**, registered on
  the **ID-porten** client in Samarbeidsportalen and requested in
  `IDPORTEN_SCOPES`. Without it: **403**, naming nothing. The
  `…/authorizedparties.resourceowner` variant is a different scope for service
  owners looking up somebody else's list, and is not what an end-user system
  asks for.
- **It is a person's list.** The endpoint reads `userId` off the Altinn token,
  and a Maskinporten-derived token has none: that is a **401**, and it reads
  exactly like a bad token. So the ID-porten plane is the only one that answers
  here, which is also why the scope belongs on that client and not on the
  Maskinporten one.
- **`includeAltinn2=true`.** Left out, roles that still live in Altinn 2 are
  omitted and the list is quietly short: no error, just missing clients.
- **`includeAccessPackages=true`.** Altinn roles stop counting in access checks
  on **2026-12-01**, replaced by Altinn 3 access packages (`tilgangspakker`).
  Sending `includeAccessPackages=true` asks Altinn to include
  `authorizedAccessPackages` on each party so package-only access (with an
  empty `authorizedRoles` list) works end to end through company setup and
  ownership confirmation.
- **`includeInactiveParties=true`.** Altinn defaults to `auto`, which follows
  the user's Altinn profile preference (`ShouldShowDeletedEntities`, off by
  default). Requesting `true` ensures dissolved companies are returned (marked
  with `isDeleted: true`) so their representatives can still set up and confirm
  them in Myntos for the final tax return (forhåndsfastsetting).

Two fields in the answer are easy to skip and both matter.
`onlyHierarchyElementWithNoAccess` marks a party included *solely* to hold its
subunits: the person has no rights on it at all, so `myntos.api.v1.skatt`
filters it out along with every party that has no organisasjonsnummer (those
are persons, identified by fødselsnummer, which never leaves the server).
`isDeleted` marks a dissolved company the person still holds rights on:
`myntos.api.v1.skatt` keeps it with `is_deleted: true` so `/nytt-selskap/`
can display it clearly marked as deleted and allow setting it up and confirming
ownership via Altinn.

Verify it against a live environment with the diagnostic, which reads the list
as a synthetic person and reports how many companies came back:

```bash
cd backend
uv run python -m myntos.auth.digdir_check --person <synthetic fnr>
```

## Delegated client list for accountants: `altinn:clientdelegations/myclients.read`

Accountants and auditors using Altinn 3 client delegations (klientdelegering)
receive access to client organisations through their firm rather than only
direct board roles. Altinn's Access Management enduser API exposes those
delegated clients with an **exchanged person Altinn token**:

```
GET {altinn_platform}/accessmanagement/api/v1/enduser/clientdelegations/my/clients
Authorization: Bearer <Altinn token>
```

Implemented in `backend/src/myntos/integrations/altinn/client_delegations.py`
and exposed to the browser at `GET /api/v1/skatt/altinn/klienter` (surfaced on
`/klienter/` under «Hent klienter fra Altinn», closed to agent keys):

- **Scope:** `altinn:clientdelegations/myclients.read` on the **ID-porten**
  client (live on production client `7af0f9b3` since 2026-11-21) and listed in
  `IDPORTEN_SCOPES`. Without it, Myntos returns HTTP 502 with machine code
  `client_delegations_scope_missing` so the UI explains what is missing instead
  of showing an opaque gateway failure.
- **Does not spend the ID-porten login:** `used_at` stays empty, matching
  `GET /api/v1/skatt/altinn/authorized-parties`.
- **Pagination and privacy:** follows same-origin `links.next` pages (capped to
  prevent runaway loops), drops deleted units and personal clients without a
  9-digit orgnr (fødselsnummer never leaves the integration), deduplicates by
  orgnr, and matches `already_in_myntos` / `company_id` strictly against the
  caller's own active `CompanyMembership`s.

## Representing a taxpayer

**Verified working 2026-08-24**, and the single most useful thing in this
document: a real skattemelding was fetched for AS `314067630` (income year 2025)
by a TestID login as `08866995401`, its daglig leder. That is the product's own
shape - a person logged in as themselves, reading a client company's melding.

The recipe, both parts required:

1. `skatteetaten:formueinntekt/skattemelding` in the ID-porten token. Dropping
   it turns every answer into a **403 with an empty body**, which is the
   signature of a missing API scope and is worth recognising on sight.
2. Real Altinn rights over the company. Being daglig leder in Enhetsregisteret
   is enough - no delegation has to be set up by hand for a role holder.
   Skatteetaten checks them itself, against `app_skd_formueinntekt-skattemelding-v2`.

**`digdir:skattemelding` is not part of it.** This section used to list it
first, as the scope that "carries the Altinn rights", and the 2026-08-24 token
did hold it. But that run removed only the Skatteetaten scope to see what broke;
nobody removed this one. On **2026-10-09** the same fetch ran in TT02 with it
absent from `IDPORTEN_SCOPES` and came back with the same 714-byte utkast.
Skatteetaten's own onboarding guide (`docs/api-v2/README.md` in their repo)
never mentions it either: the ID-porten client needs the skattemelding scope
plus `altinn:instances.read`/`.write`, and nothing else. It took an untested
step in a recipe to make it look like the one thing production was missing.

Two things this does *not* do.

**It does not rescue the machine plane.** A Maskinporten token carrying both
scopes still answers **400 `SME-EKSTERN-005`**, "Det er ikke mulig aa sjekke om
paalogget bruker har noedvendige rettigheter til aa representere skattepliktig".
Read it literally: there is no paalogget bruker in a machine token, so there are
no rights to check. `consumer_org` does not help either (tried). Retrieval for a
named taxpayer wants a person, or a system user (see
[Systembruker](#systembruker-acting-without-a-person-present) below).

**It does not reach a person's own melding.** A fodselsnummer is not an
organisation anybody holds Altinn rights for, so that path rests on
`skatteetaten:formueinntekt/skattemelding` alone.

> **Expiry date on this mechanism.** It works today because daglig leder is an
> Altinn *role*, and Altinn roles count in access checks only until
> **2026-12-01**, after which access moves to tilgangspakker. The scope should
> survive; what a role holder automatically gets will not. Re-verify before
> then.

## Which scope is where (probed 2026-08-28)

Three states, and a call that fails looks the same in all three:

1. **Granted** to the organisation, by the API provider's service desk
2. **Registered on a client**, by us in Samarbeidsportalen - *per client*, and
   this is the step that keeps getting missed
3. **Requested** in `MASKINPORTEN_SCOPES` / `IDPORTEN_SCOPES`

A scope must be all three. Requesting one that is not granted fails the **whole**
token request, so step 3 waits for step 1.

`profile` is the exception that needs no grant from anybody: it is Digdir's own,
so only steps 2 and 3 apply. It adds the `name` claim, from Folkeregisteret, and
it is the only thing that lets a person's ID-porten login be recognised in a
company's styreliste in Enhetsregisteret. Without it the organisasjon page can
only say "trolig" where it could say "bekreftet"; nothing breaks, because
`domain/identity/register_match.py` falls back to the name on the account. See
[../register-access.md](../register-access.md).

Also: **test and production are separate**. Adding a scope to a production client
does nothing for `f8293b48`, which is a test client. The table below is the
**test clients**; production's grants were checked separately (ROADMAP, phase
0b).

| Scope | Maskinporten `f8293b48` | ID-porten `5aa404aa` |
| --- | --- | --- |
| `altinn:instances.read` / `.write` | usable | n/a (comes via the exchange) |
| `altinn:enduser` | n/a | **retired** - not in the picker, and not needed: any `altinn:*` scope gives the token its audience |
| `digdir:skattemelding` | usable | usable, **not needed** - see Representing a taxpayer |
| `skatteetaten:formueinntekt/skattemelding` (+ `/eiendom`) | usable | usable |
| `skatteetaten:mvameldingvalidering` | not registered | usable |
| `altinn:accessmanagement/authorizedparties` | granted, **not on this client** | usable |
| `altinn:delegationrequests.read` / `.write` | usable | not registered |
| `altinn:clientdelegations.read` / `.write` | usable | not registered |
| `altinn:authentication/systemregister.write` | usable | not registered |
| `altinn:authentication/systemuser.request.read` / `.write` | usable | not registered |
| `altinn:correspondence.read` | usable (issued 2026-12-13; prod `a7693ab9` still needs ticking in Samarbeidsportalen) | not registered |
| `altinn:events.subscribe` | granted, not on client | not registered |
| `digdir:dialogporten` | usable (issued 2026-11-25) | not registered |
| `nav:helseytelser/sykepenger` | usable (issued 2026-12-13, prod + test) | not registered |
| `nav:inntektsmelding/foreldrepenger` | usable (issued 2026-12-13, prod + test) | not registered |
| `nav:inntektsmelding/sif` | usable (issued 2026-12-13, prod + test) | not registered |
| `skatteetaten:mvameldinginnsending` | **retired** - see mva.md | **retired** |

**2026-11-25, with a new key on `f8293b48`** (its first since the 2026-09-06
rebuild): test Maskinporten issues tokens for all seven Skatteetaten and
Digdir scopes from the second grant round, so they are both granted in test and
ticked onto the client. The aksjonærregisteroppgave scope was missing from the
portal's «Legg til nytt scope» picker that day because the client already had
it. A missing scope in the picker is no evidence about the grant: ask for a
token. The same day, the portal kept the `kid` given in the pasted JWK. The
2026-10-09 ID-porten test key had come back with a UUID instead, so read the kid
off the Nøkler tab every time.

Granted for org `938193045` in **both test and production** (Altinn Servicedesk,
2026-08-28): the twelve Altinn/Digdir scopes above other than
`authorizedparties`, which was already held.

To re-check any of this rather than trusting the table, ask Maskinporten for a
token with one scope and read the refusal: `invalid_scope ... invalid scopes for
client` means not registered on that client. The same wording is used for a scope
that does not exist, so it cannot tell you whether a name is real - only the
portal's picker can. A scope that *is* on the client but not granted to the
organisation gets a different answer: `invalid_scope - Consumer has not been
granted access to the scope …` (production client, 2026-11-21). So Maskinporten
does tell step 1 from step 2. ID-porten's authorization endpoint answers an
unregistered scope with `Scope … not registered on client`. Whether it checks
the grant before the login has not been seen, because every scope on the
ID-porten clients was granted when they were probed.

## Applying for a scope Skatteetaten has not granted

Adding a scope in Samarbeidsportalen only *declares* it. The portal then shows
**"Tilgang mangler"** and the client-level banner "Det er lagt til scopes pa
klienten som virksomheten din ikke har tilgang til". Requesting such a scope in a
token fails the **whole** request, so a declared-but-ungranted scope must stay
out of `MASKINPORTEN_SCOPES` and `IDPORTEN_SCOPES` until the grant lands.

Access is applied for through **Skatteetaten's own service desk**, not through
Digdir and not through the portal:

    https://eksternjira.sits.no/plugins/servlet/desk/site/global

One request can cover several services and both test and production, and it
requires accepting the terms of use for the services asked for. Two
prerequisites catch people out:

1. **Access to the service desk itself** has to be delegated in Altinn before
   the form can be submitted - Hovedadministrator or Begrenset signeringsrett.
2. **A konsumentavtale and an egenerklaering** must be signed by the
   organisation, and production access is only granted after a *successful test*
   in the test environment. So the test integration is a prerequisite for
   production, not a parallel track.

No processing time is published, and the MVA scopes are documented as being
handled manually, so assume weeks rather than days.

Sources: skatteetaten.no "Her kan du soke om tilgang til tjenester for
innrapportering" and "Fa tilgang til data".

## Systembruker: acting without a person present

The only thing the person-present chain cannot do is retrieval for a named
taxpayer with no human in the loop: the machine plane answers 400
`SME-EKSTERN-005` because a client-credentials token has no logged-in user whose
rights can be checked. Systembruker fixes that by giving the token a subject.

It also outlives a deadline the proven route does not. Reading a client's
skattemelding works today because daglig leder is an Altinn **role**, and roles
stop counting in access checks on **2026-12-01**.

**Registered in TT02 on 2026-08-28** (`myntos.integrations.altinn.systemregister`):

| | |
| --- | --- |
| System id | `938193045_myntos` |
| Altinn's own handle | `426f7e05-23e1-4fd3-b256-e929063b0a30` |
| Declared rights | `app_skd_formueinntekt-skattemelding-v2`, `app_skd_mva-melding-innsending-v1` in August. Since 2026-11-25, production's list, below: TT02 had made the MVA app non-delegable too, and offers the same `merverdiavgift` package |
| Maskinporten client | `f8293b48-…` (test) |
| `isVisible` | **true** (findable in Altinn's catalogue) |

Four things learned doing it:

- **The id is `{vendor orgnr}_{name}` and is permanent in practice.** Once a
  customer has approved a system user against it, changing it means every
  customer approving again.
- **`rights` is a ceiling, not a grant.** It bounds what the system may ever
  request; the customer's approval is what grants it, per customer. In August
  the list was the two apps submitted to then. Production's list is longer
  (below).
- **`allowedredirecturls` must be https.** The loopback URL ID-porten requires
  is rejected here, so the deployed frontend is the only valid answer even in
  test.
- **The create call answers with a bare uuid string, not an object**, and the
  registration is confirmed by reading the system back rather than by parsing
  that.

`isVisible` controls being *found*, not being *usable*: an invisible system can
still have system users, because the vendor generates the confirmation URL
itself. Updating the registration is `PUT {vendor}/{system id}` with the **whole
document** - a partial body missing `clientId` would unhook the system from its
Maskinporten client, and nothing would say so until the next token request.

**Registered in production on 2026-11-25**, with the owner's go-ahead:

| | |
| --- | --- |
| System id | `938193045_myntos` (the same id as TT02; the environments do not share a register) |
| Altinn's own handle | `f0145a50-510a-427f-b4e1-35fc6eb3fe79` |
| Declared rights | `app_skd_formueinntekt-skattemelding-v2` and one Skatteetaten resource per scope granted by then (`systemregister.SYSTEM_RESOURCES`; skatteetaten.md, «The second application») |
| Access packages | `urn:altinn:accesspackage:merverdiavgift`, for MVA only |
| Maskinporten client | `a7693ab9-…` (production) |
| Allowed redirect | `https://myntos.no/organisasjon/` |
| `isVisible` | **true** |

What production taught that TT02 had not:

- **The MVA app is not delegable in production.** Its resource registry entry
  says `delegable: false`. The first attempt named it in `rights`, as TT02 had
  accepted, and got 400 `AUTH.VLD-00021` «One or more resources specified in
  rights is marked as not delegable». MVA went over to access packages on
  2026-04-15, so a system user reaches it only through a package. Of the
  packages its policy accepts, `merverdiavgift` is the only one that is about
  MVA. The rest are the regnskapsfører and revisor packages. So a customer who
  wants MVA through a system user is asked for `merverdiavgift`
  (`request_system_user(access_packages=…)`).
- **Before declaring anything, ask the resource registry.** It is public and
  takes no token:
  - `GET https://platform.altinn.no/resourceregistry/api/v1/resource/{id}`
    answers `delegable`.
  - `…/{id}/policy/subjects` lists every access package and role that reaches
    the resource.

  That is how Frister and Krav og betalinger were found to be plain delegable
  resources (`ske-frister`, `ske-krav-og-betalinger`). The `krav-og-utlegg`
  package also reaches them, but it is a bundle, so the resources went in
  instead.
- **The register takes a plain Maskinporten token** with
  `altinn:authentication/systemregister.write`. There is no exchange step.
- **Self-healing additive rights sync on `AUTH-00001`:** When new delegable
  resources are added to `systemregister.SYSTEM_RESOURCES` in code before a
  manual `update_system` has been run, a customer requesting one of them receives
  HTTP 400 `AUTH-00001` from Altinn. `POST /companies/{id}/altinn/systembruker`
  detects `AUTH-00001`, calls `systemregister.sync_missing_rights()` (an
  additive-only `PUT` that merges live rights, packages, client IDs, and redirect
  URLs without ever shrinking them or auto-registering an absent system), and
  retries the request once.

### The approval is the customer's, in Altinn, and cannot be ours

Creating a system-user request returns a `confirmUrl` on Altinn's own access
management UI:

    POST {platform}/authentication/api/v1/systemuser/request/vendor
    -> 201 {"id": "...", "status": "New",
            "confirmUrl": "https://am.ui.tt02.altinn.no/accessmanagement/ui/
                           systemuser/request?id=..."}

Somebody at the customer with the tilgangsstyring or hovedadministrator access
package opens that, logs in, and approves. **The vendor cannot approve on their
behalf** - which is the entire point, since the approval is what authorizes us
to act with nobody watching.

**Approving a systembruker also confirms company ownership in Myntos:** a
company no longer needs a separate ID-porten confirmation before creating a
systembruker request. Creating a request (`POST /api/v1/companies/{id}/altinn/systembruker`)
is rate-limited (rolling-hour per user and per company) and checks
`company_already_claimed` (requiring explicit `even_if_claimed` confirmation)
when the company is not yet confirmed. When Myntos polls the approved request
(`POST .../altinn/systembruker/oppdater`, «Sjekk status i Altinn»), it verifies
that Altinn's approved `partyOrgNo` matches the company's `orgnr` and
automatically stamps `verified_at` and `verified_by_user_id` on the company  - 
scoping access to that single company and chosen services (the recommended
default set, or a narrower subset such as RF-1086 alone under «Avansert» on
`/organisasjon/#altinn`) while Myntos holds zero ID-porten token.

Tried and confirmed (2026-08-28): the end user can `GET` the request with an
exchanged ID-porten token (200), but `POST .../approve` answers **403**. The
approve endpoints belong to the access-management API, which requires
`altinn:accessmanagement/enduser:requests.read` / `.write` - scopes we do not
hold. Adding them would let an automated test approve headlessly with TestID;
they are not needed for the product, where a real customer clicks.

### It works. Verified end to end 2026-08-28

A customer approved (TestID as `08866995401`, daglig leder of `314067630`), and
then, with **nobody logged in**:

    200  GET api-test.sits.no/api/skattemelding/v2/utkast/2025/314067630

The same call with a plain client-credentials token answers 400
`SME-EKSTERN-005`. The Maskinporten-to-Altinn exchange also accepts a
systembruker token, so the instance APIs are reachable on this plane too.

The token's `authorization_details` is what makes the difference:

    [{"type": "urn:altinn:systemuser",
      "systemuser_org": {"authority": "iso6523-actorid-upis",
                         "ID": "0192:314067630"},
      "systemuser_id": ["ffa04a65-397d-4df9-ad64-4425ef0d4a45"],
      "system_id": "938193045_myntos"}]

`consumer` remains `0192:938193045` - us. The token says who we are *and* whose
system user we are acting as, which is the subject Skatteetaten could not find
before.

**The trap, and it cost the first attempt: `externalRef` is part of the system
user's identity.** Altinn documents it as needed "only when multiple system users
point to the same system", which reads as optional. It is not: a request created
with one produces a system user keyed by it, and a token request that omits it is
answered

    404  invalid_altinn_customer_configuration

which names nothing. `myntos.integrations.altinn.systemuser` therefore requires
it and returns it on the request object, so a caller never has to remember what
it sent.

### What remains for unattended submission

Retrieval and AS skattemelding validation are wired up: `SkattemeldingClient`
passes `systemuser_org` and `external_ref` to `JwtGrantTokenProvider` so AS
companies with an approved systembruker covering
`app_skd_formueinntekt-skattemelding-v2` can fetch prior-year returns and
validate their skattemelding without an active ID-porten session (while ENK
always requires ID-porten). Final submission still requires a person by
Skatteetaten's own policy, so systembruker does not change `.../send` - see
skatteetaten.md.

The grant side is **done**: `JwtGrantTokenProvider.get_access_token` takes
`systemuser_org` and emits RFC 9396 `authorization_details` of type
`urn:altinn:systemuser` inside the assertion. It refuses to combine that with
`consumer_org`, since a grant is either a delegation or a system user, and the
cache key includes the customer - a token carries its authority in its claims,
so sharing one across customers would be acting with the wrong authority.

## Acting for clients (regnskapsfører)

- **Today (classic):** customer delegates the API scope to the supplier in
  Altinn; the supplier adds `"consumer_org": "<customer orgnr>"` to the JWT
  grant; the token gains `consumer`/`supplier`/`delegation_source` claims.
  Store each client company's orgnr for this.
- **New model (Altinn 3 systembruker):** vendor registers its system in the
  Altinn systemregister, customers approve a system-user request, tokens are
  requested with RAR `authorization_details` (`urn:altinn:systemuser`).
  Access packages (tilgangspakker) arrived service by service through 2026
  (skattemelding 2026-02-01, MVA 2026-04-15), Altinn 2 shut down 2026-06-19,
  and Altinn roles stop counting in access checks on 2026-12-01, when the
  packages replace them.

## Implementation (Python)

No maintained Python library exists, so this is a thin module over `PyJWT`
(`pyjwt[crypto]`) and `httpx`. References used: Digdir's
`felleslosninger/jwt-grant-generator` (Java, canonical grant construction),
`ks-no/fiks-maskinporten` (token-caching design), `torleifg/maskinporten-scripts`
(Python example).

| What | Where |
| --- | --- |
| The JWT grant, discovery, token cache | `myntos.auth.maskinporten.client` |
| Key loading (JWK **or** PEM), public JWK, RFC 7638 thumbprint | `myntos.auth.signing_keys` |
| ID-porten authorization-code flow (`private_key_jwt`) | `myntos.auth.idporten.client` |
| Altinn token exchange, machine-token cache | `myntos.integrations.altinn.tokens` |
| Altinn 3 instance lifecycle | `myntos.integrations.altinn.instances` |
| The companies a person may report for | `myntos.integrations.altinn.authorized_parties` |
| Skattemelding fetch/validate/submit | `myntos.integrations.skatteetaten.client` |
| MVA validation and submission | `myntos.integrations.skatteetaten.mva` |
| Aksjonærregisteroppgaven (RF-1086) prefill & submission | `myntos.integrations.skatteetaten.aksjonaer` |
| Registering the system in Altinn's systemregister | `myntos.integrations.altinn.systemregister` |
| System-user requests and approval polling | `myntos.integrations.altinn.systemuser`, `myntos.domain.altinn`, `myntos.api.v1.systembruker` |
| Altinn 3 Correspondence API (Tolletaten `deklarasjonsoversikt-altinn3`, requires Altinn token exchange) | `myntos.integrations.altinn.correspondence`, `myntos.domain.skatt_ekstra.toll` |
| NAV LPS APIs (Sykepenger, Foreldrepenger, K9/SIF, raw Maskinporten systembruker JWT) | `myntos.integrations.nav.*`, `myntos.domain.fravaer.nav_sync` ([nav-inntektsmelding.md](nav-inntektsmelding.md)) |
| Tests (Digdir, Altinn and NAV stubbed) | `tests/test_digdir_auth.py`, `tests/test_altinn_submission.py`, `tests/test_altinn_authorized_parties.py`, `tests/test_altinn_systemregister.py`, `tests/test_altinn_systemuser.py`, `tests/test_altinn_correspondence.py`, `tests/test_aksjonaer_xml.py`, `tests/test_aksjonaer_api.py`, `tests/test_nav_lps_clients.py`, `tests/test_nav_inntektsmelding_api.py` |

Key handling: the private key is read from `MASKINPORTEN_JWK_PATH` (or an
injected secret env var); never from the repo; never logged, and neither are
tokens. Both encodings are accepted (a JWK document or a PEM private key)
because a key from `openssl genrsa` is as registrable as one from Digdir's
self-service.

**The `kid` is the trap.** Digdir looks the signing key up by the `kid` in the
JWT header, and a value that matches no registered key is answered with
`invalid_client`, which says nothing about key ids. A JWK carries its own and
that one is used; a PEM carries none, so `MASKINPORTEN_KID` (or `IDPORTEN_KID`)
is required for one. To see what to register and what to set:

```bash
cd backend
uv run python -m myntos.auth.digdir_key show maskinporten          # existing key
uv run python -m myntos.auth.digdir_key generate --out ../secrets/idporten.pem
```

Both print the public JWK to paste into Samarbeidsportalen, and write it to a
`.public.jwk.json` file next to the private key so a 4096-bit modulus is copied
from a file rather than out of a terminal.

**Read the `kid` back from the portal.** The helper proposes the RFC 7638
thumbprint, but Samarbeidsportalen assigns a **UUID** of its own to a registered
key (observed 2026-08-23: key `5c613c2f-…` on the test client), and the portal's
value is what the JWT header must carry. Set `MASKINPORTEN_KID` from the Nøkler
tab, not from the helper's output.

### Annual key rotation runbook

Digdir expires registered Maskinporten and ID-porten JWKs after **at most one
year**. An expired key silently fails every token request with `invalid_client`.

**Monitoring & early warning:**

- **At startup:** `myntos.main.create_app` calls
  `myntos.auth.signing_keys.warn_expiring_digdir_keys`, which checks the file
  modification time (`mtime`) of configured `MASKINPORTEN_JWK_PATH` and
  `IDPORTEN_JWK_PATH` keys and logs a `WARNING` once a key is within **30 days**
  of the 365-day limit (or past it).
- **On demand / scheduled check:** run the CLI checker (exits `0` when all keys
  are healthy, `1` when any key is within `--warn-days` of expiry, expired, or
  unreadable):

```bash
cd backend
uv run python -m myntos.auth.digdir_key check-age              # both Maskinporten and ID-porten
uv run python -m myntos.auth.digdir_key check-age --warn-days 45
```

**Zero-downtime rotation checklist** (repeat for both `maskinporten` and
`idporten`, and separately for test and production):

1. **Generate a new 4096-bit key pair** beside the existing file (never
   overwrite the live key):
   ```bash
   cd backend
   uv run python -m myntos.auth.digdir_key generate --out ../secrets/maskinporten-2027.pem
   ```
   This writes the private key with mode `0600` and its public half to
   `../secrets/maskinporten-2027.public.jwk.json`.
2. **Register the new public JWK alongside the old one** in Samarbeidsportalen
   (`sjolvbetjening.samarbeid.digdir.no` for prod, `….test.…` for test) under
   the client's **Nøkler** tab. **Do not remove the old key yet**: Digdir allows
   multiple active keys on a client during rollover.
3. **Read the exact `kid` back from the Nøkler tab.** Samarbeidsportalen may
   keep the thumbprint or assign a UUID; copy what the portal displays.
4. **Switch the configuration** in `.env`: update `MASKINPORTEN_JWK_PATH` and
   `MASKINPORTEN_KID` (or `IDPORTEN_JWK_PATH` and `IDPORTEN_KID`) to the new
   file and portal `kid`.
5. **Restart the backend and verify live auth** before touching the old key:
   ```bash
   cd backend
   uv run python -m myntos.auth.digdir_key check-age
   uv run python -m myntos.auth.digdir_check
   ```
   For ID-porten, also complete one sign-in on `/organisasjon/` or `/mva/` and
   confirm the callback succeeds.
6. **Remove the old key** from the client's **Nøkler** tab in
   Samarbeidsportalen, and remove or securely archive the old private key file
   on disk.

## Test vs prod

Fully separate universes: separate client registrations, separate test
certificates, synthetic organizations/persons from **Tenor Testdatasøk** in
TT02. A working test setup proves nothing about prod, and prod scope access
requires manual approval by Skatteetaten.
