# Frontend conventions

Astro, prerendered, no framework, no client-side router. Every page is a `.astro`
file with a `<script>` block that runs on load; shared logic lives in
`frontend/src/lib/`. This file is the short version of what those pages assume
about each other. Read it before adding a page, and update it when one of these
rules changes.

For what the frontend *is* (rendering model, auth hint, page table), see
[ARCHITECTURE.md § Frontend](ARCHITECTURE.md#frontend).

---

## Visibility is the `hidden` attribute

Every script on the site shows and hides things by setting `element.hidden`
(usually through `show(node, visible)` in `lib/dom.ts`). Nothing toggles a class
and nothing writes `style.display`.

**This only works because `BaseLayout.astro` declares:**

```css
[hidden] {
  display: none !important;
}
```

The browser's own rule for `hidden` lives in the **user-agent stylesheet**, which
every author rule outranks regardless of specificity. So a single innocuous line
like `.field { display: block }` is enough to make `<label class="field" hidden>`
fully visible, with no error, no warning, and nothing in the markup to suggest
it. That bug shipped once: it left the "which organization?" picker on the
company-setup form visible for users who had exactly one organization, i.e. the
question the form had explicitly decided not to ask.

If you ever remove that rule, every `hidden` on the site becomes conditional on
what classes the element happens to carry.

## A page's `<style>` never reaches what its script builds

Astro scopes a page's `<style>` by stamping `data-astro-cid-*` onto the
elements in the template and adding the same attribute to every selector. A
node from `document.createElement` never gets the stamp, so a rule like
`.dropzone-files li { … }` compiles to a selector no generated row matches, and
is dead without a warning. Each time it shipped, it was found from a screenshot:
the register's thumbnails rendered at full size, because their 3rem rule was on
`/kontantstrom/`, so ten screenshots made one entry taller than the screen; and
the upload list ran its text together as «(184 kB)Fjernikke lest». The third
time, on 2026-10-15, it was eight pages at once: `/konto/`'s session list read
«Chrome på WindowsDenne enhetenLogget inn …» on one line, and `/mva/`,
`/kontoplan/`, `/saft/`, `/arsavslutning/`, `/inngaende-balanse/` and the
question and party lists on `/kontantstrom/` had rules that matched nothing.
A rule whose last part is a bare tag or attribute (`.filings > li`,
`tr[data-open] td`, `[role='option']`) is the easy one to miss, because there
is no class name to grep for.

Two ways out, both in use. Anchor the rule on an element that *is* in the
markup and reach the generated children with `:global()` inside a scoped
`<style>` (`/faktura/`'s line editor, the upload list on `/kontantstrom/`),
never inside `<style is:global>`, where Astro does not rewrite `:global()` and
ships it verbatim so browsers silently drop the rule (guarded by
`pnpm check:seo`); or, for anything more than one page builds, put it in
`BaseLayout` (the register's rows, the detail line and its files).

**A colour that does not exist is not a fallback.** `border: 1px solid
var(--line)` with no `--line` anywhere is not a thin grey line: a `var()` that
resolves to nothing makes the whole declaration invalid, the property falls
back to its initial value, and a later `border-style: dashed` then draws the
browser's own border, three pixels and black. That was the heavy black frame
around the model's question on `/kontantstrom/` until 2026-10-17, and nothing
in `astro check` or the console says so. The tokens are the ones `BaseLayout`
defines (`--border`, `--accent-line`, `--muted`, …); check a new one there
before using it.

**An id the layout already uses is the same bug wearing a different hat.**
`BaseLayout` gives `<main>` `id="innhold"`, because that is where the skip link
points, so a page that names its own wrapper `innhold` makes `el('#innhold')`
return the layout's `<main>` instead of the element the script meant. That
shipped too: `/invitasjon/` hid its loading message, never revealed the card
behind it, and on a dead token switched off the whole of `<main>` together with
the error it was trying to show. Both paths drew a blank page, with nothing in
the console and nothing in the markup to suggest why. An id has to be unique
against the layout, not only against the page.

**Do not name non-cookie legal notices `.consent` / `#*-consent`, and use `maybe()` for blocker-sensitive slots.**
Cookie-banner and annoyance blockers strip elements matching `.consent` or
`[id*="consent"]`, and anti-bot blockers can remove `#turnstile-slot`. On
`/registrer/`, a top-level `el('#register-consent')` crashed the entire script
before provider buttons or submit handlers mounted. Use neutral names
(`.terms-note` / `#register-terms`) and `maybe()` for auxiliary or
blocker-sensitive DOM nodes.

## A line break in the markup is a space

`astro.config.mjs` sets `compressHTML: true`. Astro 7 changed the default to
`'jsx'`, React's whitespace rules: a run of whitespace that holds a line break,
at the edge of a text node, is deleted. Prose here wraps wherever the line gets
long, which is often right before a link, a `<strong>` or a `{/* … */}`, so
under the default the front page read «ser du underMva-melding.SAF-T-filen
Skatteetaten …» with every space beside a link gone, and the same on every
page with a link in a sentence. Nothing fails and `astro check` is clean; it
shows only on screen. `true` is Astro's lossless mode: whitespace is still
compressed, but a break between two words stays a space. Do not drop the line
to "use the default".

## Session and chrome

- `lib/session.ts` owns the session. `loadSession()` fetches `/auth/me` **once
  per page load** and shares the promise, so a page with three widgets makes one
  request. Pass `force = true` only after something changed the session itself.
- `bootstrapChrome()` runs once from `BaseLayout` and sets `data-auth` on
  `<html>` to `inn` / `ut`. Markup marked `data-auth-only="inn"` or `"ut"` is
  shown or hidden by CSS from that attribute; this is separate from `hidden`
  and takes precedence over it.
- The `localStorage` hint (`myntos.signed-in`) exists only to avoid a flash of
  the wrong page before `/auth/me` answers. It is **not a credential** and grants
  nothing; a confirmed `401` from the API overrules it.
- **A network failure or `5xx` is not a sign-out.** `loadSession()` distinguishes
  `401` (`unauthenticated`) from transient transport/gateway errors (`unreachable`),
  and retries a fast transient failure (< 4 s, such as a deploy restart returning
  `502`) once after 1.2 s before surfacing an error. When `/auth/me` remains
  unreachable, `applyChrome()` keeps `myntos.signed-in`, `myntos.chrome`,
  `myntos.company`, and `data-auth="inn"` intact, withholds `SESSION_EVENT` and
  `dataset.sessionReady`, and reveals `[data-session-unreachable]` with a
  «Prøv igjen» probe. `redirectToLogin()` refuses to navigate to `/logg-inn/`
  while `isSessionUnreachable()` is true (unless `{ force: true }` is passed),
  hiding initial `.loading-box` placeholders inside `main.page` instead. The
  `ansatt/` and `timelister/` portals mirror the same fast retry and only wipe
  cached company/auth state or redirect on `401`.
- The company being worked on is **one record** in `localStorage`
  (`myntos.company`), owned by `lib/tenant.ts`, and `setActiveCompany(company)`
  is the only way to change it. Read
  [company-isolation.md](company-isolation.md#the-consistency-wall-frontend)
  before touching anything company-scoped: the id, the name and the
  confirmation mark are deliberately one value, `lib/api.ts` refuses any request
  that names a different company, and `myntos.chrome` is for account-level facts
  only. Cleared on sign-out.
- `canInCompany(company, permission)` is the only way a page should decide what
  to show about a set of books. Never branch on `role`: the role to permission
  table lives in the backend (`domain/identity/access.py`) and the frontend
  reads the result. `can(session, organizationId, permission)` is the
  account-level sibling, and an account now carries one question worth asking
  (may this person set up a company at all), so anything company-shaped that
  reaches for it is asking the wrong thing.
- **Ask the permission where you draw it. Never keep the answer in a variable.**
  `/organisasjon/` held `mayAdmin` as a boolean assigned just after the first
  draw, which is one step too late: every ordinary visit opened the page
  read-only, so an owner got no «Legg til konto» button, no pencils, and an
  empty account list telling them they could not add an account. It righted
  itself only when a rename or a register fetch happened to draw the card a
  second time, which is why it read as a permissions bug rather than an ordering
  one. The company on screen also moves, on a switch, a rename or a
  confirmation, and a permission copied out before that move is a permission for
  the previous company. `/organisasjon/` asks through two small functions now
  (`mayAdmin()`, `mayManage()`), for the same reason `bokene()` on that page is
  a function rather than a captured value.

## API access

- **A page is the API's first client, not its owner**
  ([agents-and-api.md](agents-and-api.md) rule 1). It calls documented
  `/api/v1` routes and nothing else; there is no frontend-only endpoint. When a
  page needs something the API does not offer, the route comes first, with its
  OpenAPI description and its skill, and the page follows. Anything a page can
  do, an agent or a developer's own frontend must be able to do the same way,
  except what rule 5 keeps away from keys.
- `lib/api.ts` is the single place that knows URLs. Pages import named functions,
  never build a path.
- Every request is `credentials: 'include'` against another origin; writes carry
  the `Origin` header the backend's CSRF check requires.
- **Always send `Accept-Language` for both `nb` and `en`.** `applyLanguageHeader()`
  in `lib/i18n.ts` (across `frontend/`, `ansatt/`, and `timelister/`) and
  `uploadWithProgress()`'s `XMLHttpRequest` must set `Accept-Language: nb`
  explicitly when Norwegian is active, never omit it. Leaving the header off
  lets a browser with an English OS/UI locale send `Accept-Language: en-US,…`,
  which made the backend answer Norwegian pages with English API errors. Both
  `nb` and `en` are CORS-safelisted values, so setting the header adds no
  preflight requests.
- `ApiError` carries the backend's own message. Show `error.message` when it is
  an `ApiError` and a written fallback otherwise, never a raw `String(error)`.
- `error.isUnauthenticated` (401) is the ordinary answer for a visitor, not a
  failure. `redirectToLogin()` preserves where they were going in `?neste=`,
  which is validated as site-relative so it cannot become an open redirect.
- `pnpm test` runs Vitest over `src/lib/*.test.ts`. It covers the company wall
  and is where a new invariant in `lib/` belongs; the `.astro` pages have no
  harness, so logic worth asserting is worth moving into `lib/`.
- A token in a link Myntos mails (address confirmation, password reset,
  company invitation) is in the **fragment**, read with
  `tokenFromFragment(location.hash)` from `lib/links.ts` and posted in a body.
  A fragment never reaches a server, so the token is in no access log and no
  Referer. Take it off the address bar with `forgetFragment()` once it is
  spent, not before: a reload halfway through typing a new password must not
  cost the person a fresh mail. `/invitasjon/` reads `#token=` first and keeps
  a legacy `?token=` fallback for older links.
- Anything that only works when the deployment sends mail asks
  `getProviders().email_delivery` first and stays `hidden` otherwise.
- A federated flow says what it is for: `providerStartUrl(code, redirectTo,
  intent)`. `/registrer/` passes `signup` and `/konto/` passes `link`; leaving
  it out means `login`, which for BankID refuses an identity linked to nothing
  instead of asking for an address. Every flow that fails comes back to the page
  it started from with `?error=<code>`, and `CALLBACK_ERRORS` in
  `lib/providers.ts` owns the wording for all of them. The held BankID signup
  arrives at `/fullfor-registrering/` with its token in the fragment, like a
  mailed link.
- **BankID is never a `link`.** An account that signs in with BankID signs in
  with nothing else (BankID's terms; see
  [integrations/bankid.md](integrations/bankid.md)), so both directions on
  `/konto/` are a switch that takes the other way in away, and each is a step
  with the warning, a ticked box and a button, not a link. To BankID:
  `startBankidLink(password, redirectTo)` POSTs, and the page sends the browser
  to the URL it answers with; a GET to `/start` is refused. From BankID:
  `requestSwitchToEmail()` mails a link to `/bytt-til-epost/#token=…`, read like
  any mailed link. `isBankidAccount` and `describeSignIn` in `lib/signin.ts`
  decide which of the two a page offers, and nothing offers «Koble til Google»
  to a BankID account. Anything next to a BankID button that changes how the
  account will sign in says so before the press (`renderProviderButtons(…,
  hints)`), not after.
- `request()` refuses, with `WrongCompanyError`, any path under
  `/companies/{id}/` whose id is not the company the page is about, and any
  answer carrying a different `company_id`. It subclasses `ApiError`, so the
  handling rule above already shows it. If you hit one, the bug is upstream: a
  stale `Company` held across a switch, not the guard.
- **A file shown inside a page is fetched, never framed from the API.** Every
  API answer carries `X-Frame-Options: DENY`, and the file routes send
  `Content-Disposition: attachment`, so an `<iframe src>` pointing at the API
  shows nothing, and a link to it downloads. `/faktura/` showed the draft's
  PDF only as a download, and a review step whose document has to be
  downloaded to be read gets passed without anyone reading it. Fetch the file
  through a `lib/api.ts` function that runs the company check first
  (`fetchFakturaPdf`, `fetchThumbnail`) and frame the object URL. That function
  returns null unless the answer has the type it expects: an object URL takes
  the page's origin, so an HTML page framed through one would run as
  myntos.no. Ask `navigator.pdfViewerEnabled` before offering a PDF frame,
  because Chrome on Android leaves it blank, and keep the download link beside
  it either way.

## Forms

- `novalidate` on the form; the server has the last word, and its message is the
  one shown. HTML constraints are advisory only (`minLength` is set from
  `/auth/providers`, so a hint can never promise a rule the backend does not
  enforce).
- Disable the submit button while a request is in flight and re-enable it in
  `.catch()` / `.finally()`.
- When a press is more than one request, the button says which one it is
  waiting on («Fører betalingen …», «Laster opp dokumentene … 4 av 10»). A
  disabled button that says nothing for eight seconds reads as a page that
  froze, and that was the report: posting a ten-file bilag sent the files one
  at a time, each a dozen round trips on the server. They go four at a time now
  (`settleLimited` in `lib/parallel.ts`), under the database pool of five, so
  the archive order is the order they finished in, not the order they were
  picked.
- Once the thing the user asked for has happened, the button is theirs again.
  Reloading a list afterwards is the page's business, and a failure there must
  not be reported as a failure of the post: «Vi fikk ikke ført betalingen»
  about a payment that was posted is an invitation to post it twice.
- One `.status` element per form, written through `setStatus(node, message,
  tone)`. It uses `textContent`, never `innerHTML`: some of these messages
  originate from the API and could one day contain something a user typed.
- An optional field is still a question. Anything the form can work without,
  and that the user may not know yet, is one more thing standing between them
  and the button: the invitation form dropped its "Navn (valgfritt)" for that
  reason, and keeps the name only when a board row already supplied one. Prefer
  filling such a value in from where it is known over asking for it.
- Only offer a choice when there is one. A `<select>` with a single option is
  worse than no select: it reads as a question the user is expected to have an
  opinion about. The company-setup form (`nytt-selskap.astro`) has no account
  picker at all: a person holds exactly one account that may add companies
  (signup makes one, and nobody joins another), so there is nothing to ask.
- What a narrow select must show goes first in each option. A closed
  `<select>` shows as much of its option as fits its column and cuts the
  rest, and Safari cuts hardest: «Mva-kode» read «1: Inngående mva, høy sa…»
  and never showed the rate, which is what a person looks at it for. It now
  reads «1: 25 % – Inngående mva, høy sats» (`lib/taxcodes.ts`).
- A list that one field makes shorter **hides** the options that no longer
  fit, never removes them. «Mva-kode» on `/kontantstrom/` shows only the codes
  for the chosen type's side of the trade (`books_as` against the code's
  `kind`), and a value can still arrive from a proposal, an answer or an entry
  being corrected after the list has narrowed. A select asked for a value it
  has no option for quietly takes none, so with the option removed the form
  would send something other than the code the bilag or the corrected entry
  had, and show nothing wrong.
- **Never store counterparty addresses in hidden or disabled DOM inputs.** Chrome
  Autofill still extracts `.value` from `<div hidden>` and `<fieldset disabled>`
  address fields (even with custom `autocomplete` tokens) when the form card
  hides after an XHR save, prompting «Save address?» for a customer's billing
  address. On `/faktura/`, `lib/faktura/buyer_fields.ts` keeps the six manual
  buyer fields in JS state (`ctx.state.buyerDraft`), uses `data-buyer-field`
  without `name` attributes, and leaves the DOM controls empty whenever the
  manual buyer editor is closed.

## Work the server finishes after answering

`/tidligere-program/` is the first page whose work outlives its request: the
SAF-T files go up once and are read and posted on the server
(ARCHITECTURE.md § Work done after the answer), and since 2026-10-22 Tripletex's
printout of the vouchers in the card «Vedlegg fra Tripletex» the same way
(`uploadPrintouts`, on the same upload helper). That card shows only with
«Tripletex» chosen under «Programmet du kommer fra» (`lib/programs.ts`): a
choice that adds what one program has and never takes the common upload
away, preselected by `?fra=` from the move guides and by what the person has
already uploaded. The shape, for the next one:

- **Show the upload, then let go.** The upload is the only part that needs the
  tab, and it gets a bar (`uploadSaftFiles` in `lib/api.ts` uses
  XMLHttpRequest, because fetch cannot report upload progress) and says to keep
  the page open until it is done. After that the page says, in so many words,
  that it can be closed.
- **Poll the record, never hold it.** The page asks for the import every 1.5 s
  while it is `reading` or `posting`, and a lost answer is not an error: the
  next poll asks again. On load it finds the import to show from the list
  (`currentImport` in `lib/saftimport.ts`), so a person coming back lands on
  the same state they left.
- **Long lists fold.** What an import adds was a bullet list on the page, and
  62 parties made the review four screens long. Counts first, as tiles; the
  list behind each in a `<details>` with a fixed height and a filter once it is
  long; notes folded under «… merknader å lese», errors never folded.

## A window is a `<dialog>`, and only for something you came to do

«Inviter en KI» on `/organisasjon/` is the first popup on the site, and the
shape it set is the one to copy: a `<dialog>` in the page's markup, opened with
`showModal()` (which keeps focus inside, makes the rest of the page inert, and
closes on Escape), with its states as sibling blocks shown one at a time with
`show()`. Anything secret it showed (the connection key) is emptied on the
dialog's `close` event, not on a button, because Escape and the backdrop close
it too.

It is a window because the owner asked for the consent text to stop standing on
the page for every visitor: the text a person must read before keys are switched
on is read once, in the window, at the moment they asked for a key, and the
page shows the list of keys only once there are any. That is the test for
another popup: something a person came to do, with something they must read
first. Information that is always true belongs on the page; an irreversible
action belongs in a review step (below), not in a window.

## Help articles name this page's labels

Every page is explained to AI assistants by the help articles in
`docs/agents/help/` whose frontmatter names it (`pages: /faktura/`), quoting
its labels exactly (docs/agents/README.md). **Renaming a button, a heading or
a menu item, or adding or removing a step, means updating those articles in
the same change.** `grep -rl "«Old label»" docs/agents/` finds them. A new page
needs at least one article, or `test_every_page_has_a_help_article` fails.

## Irreversible actions get a step, not a dialog

`window.confirm()` is fine for something a page can undo: deleting a draft,
removing a member. It is not fine for issuing a salgsdokument, which numbers the
document, posts it and can only be corrected with a kreditnota. `/faktura/`
shows a **review card** instead: the fields the buyer will receive, the account
it is paid to, and the compliance findings the backend returned, with the
confirm button disabled while anything blocks.

Two things follow from that:

- The findings shown are the backend's own (`violations` on the response, or
  `GET .../kontroll`). A second opinion computed in the browser could only ever
  disagree with the one that decides.
- Saving is not a question. A draft has to exist before the backend can check
  anything, so submitting the form saves it and opens the review; there is no
  "save draft" button beside "issue" asking the user to pick.

`/inngaende-balanse/` and `/arsavslutning/` follow the same shape without a
draft: the form asks the backend for a review (`.../kontroll`, the closing
plan), and the page shows the lines that will be posted, the sums and the
findings exactly as returned. What is posted is the reviewed lines, not the form
as it looks after «Tilbake». Closing a year adds a checkbox above the button,
because it locks the year for every colleague; reopening asks for a written
reason and is the one button there that the backend refuses without one.
Amounts typed into these forms go through `lib/amount.ts`, which turns
«1 234,56» into `"1234.56"` without ever making a number of it.

## A mark that is on every row is not a mark

The register says who entered a voucher, and it says it **only when the
register has more than one author** (`lib/authors.ts` owns that rule and is
tested on it). On a one-person set of books «Ført av Kari Nordmann» is on every
single row, answers nothing, and spends attention on the page a sole trader
uses most. The moment a colleague's name appears it is the fastest thing on the
row to read.

Two details that are the whole reason the rule is in `lib/` rather than in the
page:

- **"Not recorded" counts as an author.** A register where some rows are
  attributed and some are not has genuinely been written by more than one hand,
  and hiding the mark there would hide the one thing the reader needs: which
  rows nobody can be asked about. Such a row reads «ukjent», never blank, and
  never a name.
- **Authors are counted by id, not by name.** Two people called Ola Nordmann on
  the same books are two authors, and telling them apart is the point.

The same shape applies to anything else the interface may one day attribute:
decide it once over the whole listing, not per row, because the mark is a
statement about the set of books and not about the entry.

## A register row is one line

How many files a bilag has says nothing about how much the entry matters, so
it must not decide how much room the entry takes. The register on
`/kontantstrom/` shows **one badge per entry**: a single file is its badge
(«PDF 37 kB») and links straight to it; several are «10 FILER», which opens the
detail line where every file is listed with its thumbnail. Thumbnails are
fetched only when that line is opened (an `IntersectionObserver` never sees a
hidden row), so loading the register costs no pictures at all. It used to show
every file with its thumbnail in the row, and one AliExpress order of ten
screenshots and invoices filled the screen.

## The company's own details live in one place

`/organisasjon/#selskap` is the only editor for the company's bank accounts,
`vat_registered` and the date it took effect (`vat_registered_from`),
`in_foretaksregisteret` and the address. It needs
`organization:manage`: whether the business is VAT-registered is a statement
about the entity that every future invoice repeats, not a bookkeeping entry, and
neither is where a customer is told to send money.

The accounts are the one **list** on a page of facts, and they are a list
because a company has as many as its bank gave it. The rules the page follows:

- The marked one («Hovedkonto») is where an invoice is paid when it names none
  itself, and it is marked rather than merely first: the order is a hint, the
  word is the answer.
- There is no way to un-mark it. Moving it is promoting another account, which
  is the only shape that cannot leave a company with accounts and no default;
  the backend refuses the other direction with `primary_bank_account_required`.
- An empty list is a *line with colour*, not a missing field. It is what stops
  `/faktura/` issuing anything, so it has to read as something to do.

Anything that refuses work because one of them is missing must **link there**,
not merely mention it. `setStatus()` writes `textContent`, so a notice that
needs a link is markup in the page with `show()` toggling it, not a status
string. This is load-bearing: an invoice with no kontonummer cannot be issued at
all, and for a while the invoice page said so while offering nowhere to fix it.

The MVA settings are the one exception, and a narrow one. How long a VAT period
is and which kind of melding the company files are edited on `/mva/`, beside the
periods they change, with the same `organization:manage`. They mean nothing
anywhere else, and a select on `/organisasjon/` would change the page somebody
is not looking at.

The kontoplan is the other place the books are *set up* rather than written in,
and it has a permission of its own, `ledger:chart`, held by owners and admins:
a member who posts payments does not thereby regroup the accounts every other
member's entries land on. `/kontoplan/` asks `canInCompany(company,
'ledger:chart')` each time it draws, and the cash-flow form loads the
**company's** catalogue (`getCompanyCatalogue`), never the shared one, because
the VAT code a category proposes follows that company's registration and a
deactivated account's category is not offered.

`/organisasjon/` groups company settings into five tabs (`Oppsett`,
`Selskapet`, `Tilpasning`, `Tilgang`, `Tilkoblinger`) with an instant bilingual
search bar at the end of the tab bar powered by `lib/orgsearch.ts`. The
`Tilpasning` tab puts `Firmalogo` (upload/replace/remove + switcher preview) at
the top, followed by `Fakturering og betaling` (`Fakturanummerering`, `KID og
OCR på faktura`, `Automatisk purreplan`, `Utseende på faktura-PDF` (with 5 styles and 4 PDF logo placements), and
`Utseende på e-post` (with 5 styles and 5 email logo placements including
`top_right`, each with dedicated «Vis eksempel» preview modals and an «Endre
logo» jump back to `#selskap-logo`) and `Funksjoner og tillegg`. Every row is a
collapsed-by-default `<details class="org-acc">` showing live status pills so
the tab stays scannable on one viewport; `scrollToOrgSubAnchor()` automatically
opens the target `<details>` (or closest ancestor `<details>`) whenever a hash
link, setup step, or search hit jumps directly to a setting. `/faktura/#innstillinger` mirrors this same collapsed-by-default accordion
pattern in exactly two unified cards; `Vanlige fakturaer` (`Fakturanummerering`,
inline `KID og OCR på faktura`, `Firmalogo`, `Utseende på faktura-PDF`) and
`Faste fakturaer` (`Oppsett for faste fakturaer` `#oppsett-faste`, `Utseende på
e-post` `#epost-utseende`); via the shared summary-pill formatters in
`lib/invoice-settings-summary.ts` and auto-opens targeted rows on
`#nummerserie`, `#kid`, `#firmalogo`, `#utseende`, `#innstillinger-faste` /
`#oppsett-faste`, and `#epost-utseende` jumps.
Keep `tabForOrgHash()` and `subAnchorIdForOrgHash()` backward-compatible for
legacy fragments (`#ki`, `#efaktura`, `#enhetsregisteret`, `#logo`) and give
every linked section a real matching `id` so `pnpm check:seo` stays green. Note
that `BaseLayout.astro` styles generic inputs with
`input:not([type='checkbox']):not([type='radio'])` (specificity `(0,2,1)`), so
custom icon/pill inputs inside page stylesheets (such as `.org-search-input`)
must qualify under a container + tag selector (for example
`.org .org-search input.org-search-input`) so padding and radius are not
overridden. When a page moves its global styles into imported CSS modules
(`src/styles/organisasjon/*.css`), keep `import BaseLayout from
'../layouts/BaseLayout.astro'` as the **first** frontmatter import ahead of any
page-local components (such as `OrgBankIntegration.astro`) so Vite emits
`BaseLayout.*.css` before the page CSS bundle. Likewise, scope horizontal
inline-edit flex rules (`.org .org-endre > input, .org .org-endre > select`) to
direct children so `flex-basis` never stretches inputs or selects inside nested
column/grid forms vertically.

## Don't warn where you can decide

A banner saying "this company is not VAT-registered" is not a substitute for
selecting «Ikke mva-registrert» on the line and offering only 0 % options
(«Ikke mva-registrert» on `3100`, plus «Unntatt mva (utenfor mva-loven)» on
`3200` for businesses with mixed activity), which is what the line editor does,
mirroring the restriction the backend puts on model-proposed lines. Reserve the
banner for saying what has *already* been done. The same rule is why the
company-setup form sends
`vat_registered` / `in_foretaksregisteret` / `organisation_form` straight from
Enhetsregisteret instead of leaving them false and warning about it afterwards.

## Hide the accounting plumbing, never the consequences

Almost everyone using Myntos is a business owner who wants to send an invoice,
fix a date, or register a payment, not an accountant who wants to read NS 4102
account numbers or statutory paragraph citations mid-task. Norwegian bookkeeping
law stays 100% strict in the backend and fully traceable under `/bilag/` and
`/regnskap/`, while the everyday form speaks in plain actions:

- **Default view = the everyday task.** Show the one or two fields most users
  actually touch (for example, just «Ny fakturadato» on `#redate-card`), with
  plain-language hints and automatic defaults for the rest.
- **Fold mechanics and edge-case overrides into `<details>`.** Put debit/credit
  explanations (`1500` / `1920`), legal references (`§ 5-1-1`, `§ 5-2-7`,
  `GBS 1`), background voucher/credit-note previews, and optional manual
  overrides (such as overriding an auto-shifted due date or adding a memo)
  inside a collapsed `<details>` («Avansert» or «Avansert og regnskapsdetaljer»)
  so accountants and power users can inspect or adjust them in one click without
  overwhelming everyone else.
- **Keep real consequences and blockers directly visible.** Never fold away
  warnings the user must act on, such as «originalfakturaen er allerede sendt
  til kunden», a filed MVA period warning, a backdating legality warning, or a
  hard block from a locked period or closed year.

## Text

- Norwegian bokmål throughout, including code comments in `.astro` files (the
  `.ts` files under `lib/` are in English, as is the backend).
- Never "åpen kildekode": Myntos is source-available, not open source.
- No stress accent on «en»/«ett»: «en konto», never «én konto» or «Én». The
  accent is correct bokmål, but it is rare in ordinary Norwegian writing and
  common in machine-written text, so readers take it as a sign the page was
  generated (the owner's call, 2026-10-22). Where plain «en» could be read as
  the article, rewrite the sentence («samme konto», «for hvert år», «bare
  ett») instead of putting the accent back. Older pages still have it; fix it
  when touching them.
- No em dashes (U+2014) anywhere in user-facing copy on the website
  (Norwegian or English, across `frontend/`, `ansatt/`, `timelister/`, and the
  served `docs/agents/` help articles and skills). Use commas, colons,
  semicolons, periods, parentheses, or middle dots (`·`) for UI separators, and
  en dashes (`–`, U+2013) for empty table cells and numeric ranges.
- Label things by what they are to the user. "Sett opp regnskapet", not "opprett
  selskap": the company already exists, it is the books that are new.
- **Only use `kontakt@myntos.no` on the website** (and `conduct@myntos.no` for
  Code of Conduct reports). Only `kontakt@myntos.no`, `conduct@myntos.no`,
  `no-reply@myntos.no`, and `andreas@myntos.no` are routed to the owner's inbox;
  the `@myntos.no` catch-all goes to the inbound invoice Email Worker and drops
  everything else. Never invent `support@`, `personvern@`, `security@`, `post@`,
  `faktura@`, or other `@myntos.no` addresses in pages or copy unless the owner
  adds a Cloudflare Email Routing rule for them first.

## Every working page names its company

A page about a set of books says which set, in its own heading, and not only in
the shared header (which collapses behind the menu button on a narrow screen).
`/index.astro` is the pattern: the greeting is a small line above, the company
name is the `<h1>`, the orgnr sits under it, and «Bytt selskap» appears only
when the account holds more than one. The name goes in a
`[data-session-company]` slot so it is painted from the stored record before
first paint and corrected from `/companies` after, never assembled from a
different source than the figures on the page.

## The account is not on screen at all

**Selskap** (a set of books with an orgnr) is the only one of the two a user
ever sees. Members, invitations, the subscription and every figure belong to it.

**Organisasjon** is the account somebody signed up for. It owns the companies
and answers one question the interface still needs: whether this person may add
another one (`can(session, orgId, 'organization:manage')`, used by
`/nytt-selskap/` and the «Legg til selskap» link). It has a name in the
database; **no page may print it**, and there is no picker for it. An account is
routinely called after the first company set up under it, so such a name shown
near a different company is indistinguishable from a leak. It was reported as
one, which is why the Organisasjonen card, the account picker and the account
name on `/organisasjon/` are all gone. See
[company-isolation.md](company-isolation.md#the-account-is-not-a-company).

So on any page about a company:

- ask `canInCompany(company, permission)`, not `can(session, orgId, …)`. The
  role comes back on the company (`Company.role`, `Company.permissions`) because
  access is a row per person per company: the same person can own their own
  books and merely read a client's.
- members and invitations are `listMembers(companyId)` /
  `listInvitations(companyId)`. There is no account-level member list any more.
- say which books an action is about. «Medlemmer i DIALGA AS», not «Medlemmer»:
  the whole reason access moved is that "invite a colleague" used to hand over
  every client at once without saying so.

## A conversation with the KI is the same everywhere

`/ki/`, the help window, Kontohjelp and Analyse hold the same conversation, so
an answer can show text, charts, PDFs and drafts to approve in all of them, and
a KI that is asked for an invoice makes one wherever it is asked.

- The box is `KiInput.astro` with the page's own `<textarea>` in it, and
  `mountComposer` (`lib/ki_conversation/composer.ts`) for Enter and the height.
- The conversation is `mountConversation` (`lib/ki_conversation/`). A page
  brings its box, its list and a link to `/ki/`, and draws no message itself. Do
  not call `streamKiChatMessage` from a page: `codeql_sast_guards.test.ts` fails.
- The styles are `styles/ki-conversation.css`. A page where the conversation is
  the point imports them. Anywhere else, fetch both when somebody asks, with
  `import('./ki_conversation/styled')`.
- What the KI may do is decided by the skills in `myntos-ki`, where every such
  place shares one list. A page never has a smaller one of its own.

## Mascot and loader

Myntos's green-coin mascot (**«Mynt»**) and orbiting loading mark (**«Kjerne»**)
are generated as pure, parametric SVGs from one module:
`frontend/src/lib/mascot.ts`. Never paste raw mascot SVG markup or hex colours
into a page or script; everything reads `--mascot-*` and `--logo-*` tokens from
`BaseLayout.astro`, so light and dark themes switch automatically with zero JS.

### Using on an Astro page

```astro
import Mascot from '../components/Mascot.astro';
import Loader from '../components/Loader.astro';

<Mascot pose="velkommen" width={180} />
<Mascot pose="bilag" expression="celebrate" flip width={140} />
<Loader variant="screen" label="Henter regnskapet …" progress />
<Loader variant="inline" size={44} label="Leser bilaget …" />
```

Built-in poses (`MascotPose` in `lib/mascot.ts`): `velkommen`, `bilag`,
`faktura`, `mva`, `skatt`, `bank`, `flytting`, `kaffe`, `ki`, `tom`, `levert`,
`feil`, `skjold`. Leave `label` unset on `<Mascot />` when the illustration is purely
decorative (it emits `aria-hidden="true"`); pass a bokmål `label` when it
carries meaning.

### Using from a page's `<script>`

Because Astro's scoped `<style>` never reaches script-built DOM nodes (above),
all `.myntos-mascot` and `.myntos-loader*` layout rules and `@keyframes` live
globally in `BaseLayout.astro` (with motion turned off under
`prefers-reduced-motion: reduce`). Build live nodes with the helpers in
`lib/mascot.ts`:

```ts
import { createLoaderElement, createMascotElement } from '../lib/mascot';

slot.replaceChildren(createMascotElement('tom', { width: 150 }));
slot.replaceChildren(
  createLoaderElement({
    variant: 'inline',
    label: 'Kontrollerer mva-meldingen …',
    progress: true,
  }),
);
```

### Extending or modifying the mascot

Edit `frontend/src/lib/mascot.ts`; never duplicate shapes across files:

- **Adjust the coin globally** (rim thickness, notches, blush, inner ring):
  edit `COIN_GEOMETRY` or `buildCoinChassis()`. Both static `Mynt` and the
  `Kjerne` loader call `buildCoinChassis()`, so changes stay unified.
- **Add a pose, expression or prop**: add an entry to `MASCOT_EXPRESSIONS`,
  `MASCOT_PROPS` or `MASCOT_POSES` (each pose is one declarative object).
- **Guardrails in `mascot.test.ts`**: tests assert that every token in
  `MASCOT_TOKENS` is declared in both light and dark `BaseLayout.astro`, no hex
  colour leaks into any rendered SVG, every `<clipPath>` id is unique per call,
  and milled rim notches stay strictly inside the charcoal rim perimeter.

### Mynt on the analysis page

`lib/analyse_mynt_art.ts` draws the two helpers on `/analyse/` and gives each pose as custom properties;
`styles/analyse-mynt.css` only says when they move. Set `data-mynt` (`rolig`, `arbeider`) from the script.

### The living Mynt on the front page

The signed-out hero has a Mynt with joints instead of a finished pose. He uses the
same coin and the same tokens, and lives in these files under `frontend/src/lib/`:

- `mynt_rig.ts`: the joints, the springs that move them, and the drawing that
  follows from them. The still picture in the HTML comes from the same functions.
- `mynt_acts.ts`: what he does, as lists of moments. `PACE` is the one number for
  how fast. `STARTS` gives the phrases in the lead their CSS delays, so words and
  figure stay in step when a time or the pace changes.
- `mynt_actor.ts`: plays the acts without knowing about the page, so the tests can
  run a whole act without a browser.
- `mynt_art.ts`: draws him when the page is built.
- `mynt_stage.ts`: puts the frames on screen, and only while he moves and is seen.
- `home_hero.ts`: starts the acts, and listens to the pointer.

Three things to keep:

- **The first screen waits for nothing.** `home_hero.ts` is inlined in the page
  (`assetsInlineLimit` in `astro.config.mjs`). An import it shares with another
  script turns it into a file that has to be fetched, and he starts late again.
- **The signed-in overview is fetched on demand.** `index.astro` imports
  `dashboard_page.ts` only when there is a session. A static import sends every
  visitor the whole overview before anything on the page moves.
- **Nothing runs forever.** Once the opening sequence finishes, he occasionally
  performs small idle acts (calculator, receipt, paper plane, curious look, or
  stretch) while the visitor is active and the hero is on screen; after a minute
  without input he yawns and falls asleep (matching the overview mascot) until
  something moves, stops off screen, and stands still with his hand up under
  `prefers-reduced-motion` and without JavaScript.

**On the signed-in overview** he stands beside the question box
(`mynt_overview.ts`, acts in `mynt_overview_acts.ts`). People work there, many times
a day, so he only answers what they do: he looks at the box while they write, reads
a receipt when they attach a file, counts while the AI thinks, and nods when the
answer comes. He waves by himself once a day (`myntos.mynt-vinket`, listed on
`/personvern/`). Keep it that way: no show when the page opens, and never a
reaction to the company's figures. After three minutes without a touch he throws a
paper plane, and a minute later he falls asleep until something moves.

- `home_mynt.ts` fetches him when the figures are in place, never before, and not at
  all with less motion or with the AI switched off. Until then he is a picture.
- `home_ki_controller.ts` says what the AI is doing through `onWork`. Every way out
  of a question has to say so, or he goes on counting.
- He gets his own copy of the `mynt_*` files (`myntOwnCopy` in `astro.config.mjs`).
  Without it the files he shares with the hero become a file of their own, and the
  hero is no longer inlined. After a change to that, look in the built `index.html`:
  the script with `hero-stage` must have no `import`.

Further down, `components/home/HomeShoebox.astro` opens a box of receipts as the visitor scrolls.
It is driven by the scroll position alone (`home_shoebox.ts`).

### Shared layout and breathing classes

`BaseLayout.astro` defines global layout helpers so public pages and app states
(including dynamically created empty/loading DOM nodes) share the same calm
rhythm and responsive collapse at `<= 46rem`:

- `.hero-split` / `.hero-split-art`: two-column landing hero (copy + mascot).
- `.page-banner` / `.page-banner-copy` / `.page-banner-art`: airy page header
  with illustration on the right.
- `.cta-banner` / `.cta-banner-lead` / `.cta-banner-copy`: call-to-action card
  with mascot + copy + primary button.
- `.empty-box` (and `.empty-box-compact` inside cards/tables) +
  `.empty-box-actions`: centered empty state paired with `<Mascot />`.
- `.loading-box`: centered initial or modal loading state paired with
  `<Loader />`.
- `.auth-head`: compact auth-card header pairing heading/lead with `<Mascot />`.

Keep mascots purposeful (heroes, empty states, completion receipts, CTAs) rather
than decorating legal text or dense table rows.

## Theme

`lib/chrome.ts`. Light is the default and is the **absence** of
`data-theme`, so the CSS has one palette in `:root` and one override rather than
two fighting. The first application happens in an inline `<head>` script, before
first paint; `chrome.ts` only handles the toggle afterwards. The choice is stored
only when the visitor actively makes one: writing on every load would turn the
default into a decision they never made, and make a later change of default
invisible to everyone who had ever loaded the site.

## Chromeless mobile legal view (`?app=1`)

When the mobile app opens `/personvern/`, `/vilkar/`, `/databehandleravtale/`,
or `/ansvar/` with `?app=1` (and optional `?theme=light|dark`),
`BaseLayout.astro`, `appView.ts`, and `app-view.css` hide site chrome and
promotional banners, skip API/chrome bootstrapping, preserve `?app=1` on
sibling legal links, and de-link internal commercial/signup/app links into
non-clickable text.

## What search engines and AI assistants see

A page is indexed only when `lib/indexing.ts` names it. Everything else gets
`<meta name="robots" content="noindex, follow">` from `BaseLayout` and is left
out of the sitemap, because both read that one list. Until 2026-10-16 the
sitemap kept pages out with a hand list in `astro.config.mjs` instead, written
when there were five application pages. Every later one went in by default, and
the sitemap offered Google eighteen pages that send a signed-out visitor (and
Google's renderer, which runs the script) straight to `/logg-inn/`. The list now
runs the other way, so a new page is private until somebody decides it is
public, and `indexing.test.ts` fails if a page that calls `redirectToLogin` is
ever listed.

**A signed-in view on a public page ships in a `<template>`.** The front page
is the only such page: its overview is `<template id="dashboard-view">`, put
into `<section id="dashboard">` by the inline script when the hint says the
browser was signed in, or by `mountDashboard` when `/auth/me` says so. Until
2026-10-22 it was ordinary markup hidden by `data-auth-only="inn"`. Google, which
runs the script and reads the CSS, looked past it; the AI search crawlers, which
read the HTML as text, did not, and saw two h1s («Myntos: …» and «Oversikt
ubekreftet»), «Hei, der» and «Henter oversikten …» between the description and
the FAQ. Content in a template is not part of the document until it is cloned,
and it is never cloned for a visitor without a session, Google's renderer
included. A script that reaches into such a view looks its elements up after
the mount, not when the module loads (`VerifyEmailNotice` is the example).
Signed-in users can still read the public front page at `/?forside=1` (and
public anchors like `/#kronel`, decided by `lib/homeview.ts` and applied in
`BaseLayout`'s head script as `data-home-view="public"`): `data-auth="inn"`
stays intact, and the signed-in return bar («Offentlig forside. … Tilbake til
oversikten →») ships in `<template id="public-home-banner-view">` so crawlers
never see it in raw HTML. The same rule applies to the signed-in navigation
menus (`APP_MODULE_GROUPS`), company switcher, and contextual help drawer on
indexable public pages: `SignedInChromeTemplate.astro` wraps them in
`<template data-auth-inn-template>` so crawlers do not receive ~65 links to
`noindex` application routes on every sitemap URL, while returning signed-in
visitors unwrap them synchronously in `myntosInlineHeader()` (or via
`hydrateSignedInChrome()` in `applyChrome()` on fresh sessions). Indexable public reading pages (other than `/`,
`/logg-inn/`, and `/registrer/`) also carry `data-public-page="true"` on
`<html>` so `.footer-grid` stays visible for signed-in readers while working
accounting screens keep the slim footer. Employee-only (`ansatt`) accounts that
stay on public pages, `404.astro` (`[data-not-found]`), or `/konto/` receive
`data-portal-only="true"` on `<html>` (via `lib/company.ts`) to hide
`[data-books-only]` accounting chrome and surface `[data-portal-only-item]`
portal return links without bounce loops.

`pnpm check:seo`, run after `pnpm build` (and in CI), reads `dist/` the way such
a crawler does and fails on: a public page without exactly one title,
description, canonical and h1 outside a `<template>`; a title or description
another public page also has; a sitemap that disagrees with the robots meta;
an internal link or `#anchor` that leads nowhere; a public `<header>` linking
to a `noindex` application page outside `<template>`; the overview's text in the
front page's HTML; a `Disallow` in `robots.txt`; and any literal `:global(`
selector leaked into built `_astro/*.css` bundles.

The front page's title says what Myntos is and costs («Myntos: moderne og
gratis regnskapsprogram»), with the name first for the brand review; once the
overview is mounted the tab says «Myntos» again.

Nothing is refused in `robots.txt`. Google never reads the noindex of a page it
may not fetch, and indexes the bare URL from any link to it instead; that is
what the old `Disallow` lines did for `/kontantstrom/` and three others.

The rest of what a crawler reads lives in `BaseLayout`'s head:

- **Structured data** (`src/lib/structured_data.ts`) is one schema.org `@graph`:
  the organisation (`sameAs` strictly scoped to its Enhetsregisteret record,
  Myntos LinkedIn page, and Trustpilot when configured, never sister products
  or separate sites), the site (`alternateName: "myntos.no"`), the application
  (localized to `nb-NO` on Norwegian pages and `en` on `/about/`, with `sameAs`
  anchored to GitHub, LinkedIn, SaaSHub, and Trustpilot, `offers` at 0 NOK,
  `disambiguatingDescription`, and what is
  not built yet in its description, because answer engines quote it), a
  `SoftwareSourceCode` node (`codeRepository` pointing at GitHub and
  `targetProduct` pointing at `#software`), and a `WebPage` node per page. A page adds its own nodes with the `schema` prop,
  built from the same data it renders: the questions on `/priser/`,
  `/gratis-regnskapsprogram/`, `/regnskapsprogram/*` and `/kalkulator/*` as
  `FAQPage` (plus `WebApplication` on `/kalkulator/*`), each moving guide as `BreadcrumbList` and
  `HowTo` from `data/flytting.ts`, each comparison on `/sammenlign/*` as
  `BreadcrumbList` from `data/sammenligning.ts`, `/bankpriser/` as `Dataset`
  (including `license`, enforced by `check:seo`) and `BreadcrumbList` from
  `data/bankpriser.ts`, and `/ordbok/` plus
  `/ordbok/*` as `DefinedTermSet` / `DefinedTerm` and `BreadcrumbList` from
  `data/ordbok.ts`. Never write the text a
  second time for the markup; Google ignores structured data that says
  something the page does not, and an assistant repeats it anyway.
- **Every `name` on the home page is «Myntos»**, for the Google OAuth brand
  review described at `APP_NAME`. That is why the `WebPage` node has none.
- **`lang`** is `nb` except on `/about/`, which passes `lang="en"`. The header,
  footer and skip link are marked `lang="nb"` on such a page, since they stay
  bokmål.
- **The share image** is `public/og-image.png`, 1200×630, drawn from the logo
  by `pnpm og-image`. Regenerate it when the mark or the tagline changes.

`/404.html` is served for any page address that matches no file, with status
404 and `Cache-Control: no-store`, through each app's edge Worker
(`frontend/src/worker.ts`, `ansatt/src/worker.ts`, `timelister/src/worker.ts`)
and `wrangler.deploy.jsonc` (`not_found_handling: "none"`). A page kept out of
the index carries no canonical link, since the 404 page is served at whatever
address missed and would name the wrong one.

**Never let Cloudflare Static Assets apply `_headers` to a `/_astro/*` 404.**
`@astrojs/cloudflare` writes `/_astro/* → Cache-Control: public,
max-age=31536000, immutable` into `dist/client/_headers`, and Cloudflare
Workers Static Assets attaches `_headers` by URL path even when
`not_found_handling: "404-page"` serves a 404. A transient 404 during a deploy
rollout (for instance on `company.<hash>.js`) therefore came back as an
`immutable` 404 HTML page that Chrome kept for a year across normal reloads,
leaving the signed-in overview stuck on grey placeholders until a hard reload
(`Ctrl+Shift+R`). Two layers prevent it across all three frontends:

- **Edge Worker 404 & query-variant guard:** `wrangler.deploy.jsonc` sets
  `not_found_handling: "none"`, `frontend/src/worker.ts` handles `/_astro/*`
  directly (so `!/_astro/*` must never return to `run_worker_first`), and
  `ansatt`/`timelister` use asset-first routing so 200 OK assets bypass their
  Worker while misses fall through. Every 4xx/5xx response explicitly sends
  `Cache-Control: no-store` with no `ETag`, and missing `/_astro/*` paths
  return plain-text `404 Not Found` rather than `404.html`. In addition,
  `frontend/src/worker.ts` attaches `X-Robots-Tag: noindex, follow` to HTML
  responses carrying view/language toggle query parameters (`?forside=`,
  `?lang=`, `?app=`), because Google previously ignored
  `<link rel="canonical" href="https://myntos.no/">` on `/?forside=1&lang=en`
  once client-side JS translated the DOM to English, and `/about/` keeps clean
  canonical `href="/"` links while persisting the chosen language via
  `localStorage`.
- **Single-shot browser recovery:** the inline `<head>` script in
  `BaseLayout.astro`, `AnsattLayout.astro`, and `PortalLayout.astro` listens in
  the capture phase (`myntosInlineAssetRecovery`) for failed first-party
  `/_astro/` `<script>` or `<link rel="stylesheet">` loads and calls
  `window.location.reload()` at most once per path per 30 seconds (guarded by
  `sessionStorage` and `navigator.onLine`).

For assistants that read rather than crawl, `docs/agents/llms.txt` opens with
«About Myntos»: what it is, the price, what is not built yet, and where the data
is, each line linked to the public page that says it. Change it with the page:
see [agents/README.md](agents/README.md).

## English language support (`lib/i18n.ts`)

Norwegian Bokmål (`nb`) is the default shipped in every prerendered `.astro`
page (except `/about/`, which is English by default), keeping crawler HTML,
`check:seo`, and Norwegian page loads at zero extra cost. Visitors opt into
English (`en`) with the `EN` / `NO` toggle in the header, `?lang=en`, or the
**Språk / Language** selector on `/konto/` (which persists
`app_user.preferred_language` via `PATCH /api/v1/account/preferences`).

- **Zero FOUC:** an inline script in `BaseLayout`'s `<head>` reads `?lang=` and
  `localStorage['myntos.lang']` before first paint, sets `data-lang="en"`, and
  holds body opacity until the route's English bundle applies (with a 350ms
  safety fallback).
- **Code-split dictionaries:** shared chrome lives in `src/lib/i18n/en/common.ts`
  and page strings are split into per-domain modules under
  `src/lib/i18n/en/pages/`, loaded on demand by `src/lib/i18n/en/routes.ts`.
  Norwegian users download zero English translation bytes.
- **Lossless switching & protection:** original text nodes and attributes are
  stored in `WeakMap`s so switching back to `nb` restores every node verbatim
  without reloading or clearing form inputs. Mark user-owned or literal nodes
  (company names, user names, language codes, code blocks) with
  `data-no-translate` so the runtime never rewrites them.
- **Shared vs. route strings (avoid single-bundle traps):** Any label, button,
  tab, or placeholder used on pages in 2+ route bundles (such as `Innstillinger`,
  `Ansatte`, `Legg til ansatt`, `Lagre`, `Avbryt`) **must live in
  `src/lib/i18n/en/common.ts`**, not only in one page bundle. Keeping
  `Innstillinger` solely in `company_admin_core.ts` previously left the
  `Innstillinger` tab untranslated on `/faktura/` (`invoicing_sales.ts`).
- **API & portals:** `lib/api.ts`, `lib/api_portal.ts`, `uploadWithProgress()`
  XHRs, and interactive API calls attach an explicit `Accept-Language: nb` or
  `Accept-Language: en` header matching the active UI language (CORS-safelisted;
  never omit it in Norwegian mode, or English-locale browsers send
  `Accept-Language: en-US`). Direct browser navigations (OAuth start, ID-porten
  start, payslip PDF links) carry `?lang=nb|en`, and `ansatt/` and `timelister/`
  mirror the same runtime and cross-portal propagation. Any copy change in
  `ansatt/` or `timelister/` must update `ansatt/src/lib/i18n_en.ts` or
  `timelister/src/lib/i18n_en.ts` (and `portal-shared/i18n_en.ts` for shared
  portal chrome) in the same change.
- **Verification (mandatory, 100% strict):** Every change that adds a page or
  adds/edits Norwegian copy or help-article titles must register new routes in
  both `src/lib/i18n/en/routes.ts` and `scripts/check-i18n-routes.mjs`, add English
  translations to `common.ts` / `pages/*.ts` (or portal `i18n_en.ts`), and pass:
  - `cd frontend && pnpm build && pnpm check:i18n --strict` (fails on any
    missing HTML string, shared-missing string, or untranslated `<script>` /
    `src/lib/*.ts` DOM sink string)
  - `cd ansatt && pnpm check:shared && pnpm build && pnpm check:i18n`
  - `cd timelister && pnpm check:shared && pnpm build && pnpm check:i18n`

### Dynamic `<script>` DOM strings and AST verification

Dynamic UI text written from `<script>` blocks or `src/lib/*.ts` helpers used
to slip into the English UI untranslated for four concrete reasons:

1. **Static HTML audits skip `<script>`:** `extractStringsFromHtml()` ignores
   `<script>` tags, so a button label or status message built at runtime (for
   example `btn.textContent = 'Før forskuddstrekk'` or a local helper like
   `bulkStat('Før arbeidsgiveravgift', ...)`) never appeared in `dist/client/*.html`.
2. **Route-bundle isolation:** the runtime `MutationObserver` only translates
   strings present in `EN_COMMON` plus the active route's `pages/*.ts` bundle.
   Strings emitted by shared `src/lib/*.ts` modules loaded from `BaseLayout` or
   multiple pages (`helpdrawer.ts`, `kiinput.ts`, `mottak.ts`, `charts.ts`,
   `bank_payments.ts`, `psd2_pay_flow.ts`) leaked Norwegian on
   other routes whenever their translations lived only inside one page bundle.
3. **Async `textContent +=` races:** appending a Norwegian sentence with
   `el.textContent += ' ...'` inside a `.then()` runs after `MutationObserver`
   has already translated the existing text to English, producing a mixed
   English+Norwegian string that matches no dictionary key. Always assign the
   complete string (`el.textContent = baseText + ' ...'`) or use `t(nb, en)`.
4. **Reading already-translated DOM text:** interpolating `.textContent` read
   back from a translated element (such as `.plan-name`, which is `'AI Start'`
   in English mode) into a Norwegian template (`Kjøp ${name}`) fails any pattern
   that only matches the Norwegian form (`KI Start`).
5. **Untranslated prose duplicated in `data-*` attributes or cached labels:**
   `i18n.ts` translates visible text nodes plus `placeholder`, `aria-label`,
   `title`, `alt`, and `data-label` (for responsive mobile table cells), not
   custom `data-*` attributes like `data-suggestion` or `data-copy-text`.
   Starter prompt buttons (`/ki/`, `ansatt/ki`, `timelister/ki`) and copyable
   examples (`/llms/`) must read the visible translated `textContent` (or use
   `isEnglish()` / `t(nb, en)`), never a static Norwegian `data-*` attribute.
   Never cache `btn.textContent` or `input.placeholder` in `dataset` or closure
   variables across `nb <-> en` toggles; re-read via `t(nb, en)` and subscribe
   to `LANG_EVENT` on **`document`** (never `window`, as `LANG_EVENT` does not
   bubble). `scripts/check-i18n.mjs --strict` fails on any non-neutral prose in
   `data-suggestion`, `data-prompt`, `data-question`, `data-example`, or
   `data-copy-text`.

To prevent regressions:

- **Translate at the source or in the matching bundle:** either wrap dynamic
  strings in `t(nb, en)` or add matching exact entries / `patterns` to the
  route's `pages/*.ts` bundle (or `src/lib/i18n/en/common.ts` for any component,
  layout, or `src/lib/*.ts` helper used across 2+ bundles), and cover new
  patterns in `src/lib/i18n.test.ts`.
- **Static AST enforcement:** `scripts/check-i18n.mjs` in `frontend/`,
  `ansatt/`, and `timelister/` parses every `.astro` `<script>` block and
  `src/lib/*.ts` file with TypeScript's AST, traces user-visible DOM sinks
  (`.textContent`, `.innerText`, `.placeholder`, `.title`, `.ariaLabel`,
  `.innerHTML`, `setAttribute`, `createTextNode`, `new Option`, `append` /
  `replaceChildren`, `setStatus`, `window.confirm/alert/prompt`,
  `createLoaderElement`, `createMascotElement`, local `const` string/lookup
  bindings, and transitive local helper functions), skips `t(nb, en)` and
  `isEnglish()` branches, and fails CI if any string or Norwegian template
  literal is missing from its target bundle.

## Decimal formatting (PostgreSQL `Numeric` trailing zeros)

In production PostgreSQL (Neon), fixed-scale columns (`Numeric(24, 6)`,
`Numeric(38, 4)`, `Numeric(14, 3)`, `Numeric(9, 6)`, `Numeric(18, 8)`) return
decimal strings padded to the full column scale (`"1.000"`, `"10.0000"`,
`"0.000"`, `"25.000000"`, `"11.42500000"`), whereas SQLite in pytest keeps
unpadded values (`"1"`, `"10"`, `"25"`). Never render raw API decimal strings
or bare `.replace('.', ',')` into inputs or labels; always format through the
zero-float, locale-aware helpers in `src/lib/format.ts`:

- `formatDecimalInput(raw)` for quantities, percentages, discounts, and hours
  in `<input inputmode="decimal">` fields or inline percentages (`"1.000"` →
  `"1"`, `"25.000000"` → `"25"`, `"12.5000"` → `"12,5"` / `"12.5"`).
- `formatPriceInput(raw)` for unit/cost price inputs (`"10.0000"` → `"10"`,
  `"10.5000"` → `"10,50"`, `"10.5625"` → `"10,5625"`).
- `formatDecimalDisplay(raw)` for display cells that also want thousands
  grouping (`"1250.500"` → `"1 250,5"` / `"1,250.5"`).
- `formatExchangeRateValue(raw)` for FX rates (`"1.00000000"` → `"1"`,
  `"11.42500000"` → `"11,4250"`).
- On the backend, use `clean_decimal(...)` and `percent(...)` from
  `myntos.domain.faktura.vat` when serializing quantities and percentages.
