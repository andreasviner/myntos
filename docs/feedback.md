# Feedback from anybody, anonymous by default

Anybody can tell Myntos that something is wrong or missing: a person via the
floating «Tilbakemelding» button on every page of `myntos.no`,
`ansatt.myntos.no` and `timelister.myntos.no` (as well as «Gi tilbakemelding»
in the Help drawer and `Ctrl+K`/`⌘K`), on `/tilbakemelding/`, signed in or not,
an AI agent through `/api/v1/tilbakemeldinger` with or without a key, or a
developer with curl. The operator reads every item by hand. Built 2026-10-21
(migration `a84dfde214d1`), and extended 2026-11-30 (migration `d4e5f6a7b804`)
with the in-page feedback window across all frontends and an optional voluntary
`contact_email` field for senders who want a direct follow-up.

Read this before touching `domain/feedback/`, `api/v1/feedback.py`, the page,
the in-page feedback widget (`lib/feedbackwidget.ts`, portal `FeedbackWidget.astro`),
or the personvernerklæring's section e3. Everything below is a promise the page
and the privacy statement make, and each holds only as long as the code it
names stays the shape it is.

## Anonymous by construction (optional contact only by choice)

"We do not automatically store who you are" is kept by four things, and losing
any one of them breaks it:

1. **The table has no automatic identity column.** `feedback` has no `user_id`,
   no `company_id`, no IP address, no user agent and no foreign key at all.
   `contact_email` (RFC 5321 max 254 chars) is nullable and populated **only**
   when the sender explicitly types an e-mail address in the optional field,
   and never read from a session or account. `resolved_at` (migration
   `d8f9a0b1c218`) is a plain UTC timestamp set when an item is marked `done`,
   preserved across later replies or duplicate `done` saves, and cleared if
   reopened or declined, so resolution times stay measurable without
   `changed_at` drift.
   `test_the_table_has_no_column_that_could_name_the_sender` lists the columns
   exactly, so adding one fails a test that sends you here.
2. **The routes do not ask who is calling.** No `CurrentUser`,
   `CurrentCaller`, `CurrentCompany` or `OptionalSession` in
   `api/v1/feedback.py`. A signed-in person's browser sends the session cookie
   like on every request, and an agent may send its bearer token; nothing
   reads either. A garbage token is a 201 here, and a signed-in person who
   leaves `contact_email` blank gets `contact_email = None`
   (`test_a_signed_in_person_and_a_key_are_not_read`), which is the proof.
3. **The request leaves no line in the journal.** uvicorn logs every request
   with the client's address, which is the sender's own because Caddy forwards
   it (`X-Forwarded-For`); the journal would then hold "this IP sent feedback
   at 14:02", next to the row created at 14:02. `keep_out_of_the_access_log`
   drops uvicorn's access line for every path under `/api/v1/tilbakemeldinger`,
   installed by `create_app`. Caddy itself writes no access log for
   `api.myntos.no` (checked 2026-10-21: no `log` directive). **Turning on
   Caddy's access log, or putting the API behind a proxy that logs, breaks
   this**, and the personvernerklæring with it.
4. **The operator's notice carries neither text nor `contact_email`.**
   `FEEDBACK_NOTIFY_TO` gets one mail per quiet hour saying a number and a kind
   arrived, never the words and never the sender's e-mail address, because mail
   leaves through Cloudflare without an EEA promise (ARCHITECTURE.md, "What the
   mail provider sees") and people write what is on their screen, which in an
   accounting program is somebody's books.

What anonymity costs, said on the page because the person pays it: **without
an optional e-mail address, nobody can find an item again for its sender.** The
answer to a send carries a **reference**, 120 random bits, shown once and
stored only as a SHA-256 digest (it deletes a row, so it is a credential). It
is the only key to the item: `GET …/{reference}` for the status and the reply,
`DELETE …/{reference}` to withdraw it (which also deletes any `contact_email`).
The answer's `url` is `/tilbakemelding/#ref=…`, in the fragment like a mailed
link, so the reference reaches no server log, the static site's included. In
the in-page feedback `<dialog>`, closing the dialog wipes any shown reference
link from the DOM (`lib/feedbackwidget.ts`, `FeedbackWidget.astro`).

## Nothing submitted is ever shown publicly

There is no public list of feedback: `GET /api/v1/tilbakemeldinger` does not
exist. Only the operator reads feedback, on `/drift/` (and through `triage` on
the machine), and only the holder of an item's secret reference can read that
single item back (`GET /api/v1/tilbakemeldinger/{reference}`). Nobody can see
what strangers have written, because senders have free text and may paste
anything from their screen.

## The cap, and why it counts everybody together

The senders are anonymous, so there is nobody to count one at a time, and a
limit per source address is not the application's to keep
(ARCHITECTURE.md § Security model: no source-based rate limiting in the
application; it would belong in Caddy). Two caps on the table instead, both
counted from rows:

- `FEEDBACK_MAX_PER_HOUR` (60): everything that arrived in a rolling hour.
  429 `feedback_busy`, `Retry-After: 3600`.
- `FEEDBACK_MAX_UNREAD` (500): items still `new`. 503 `feedback_inbox_full`,
  `Retry-After: 86400`. A table nobody reads is not worth filling, and this is
  what stops a flood from growing the database without bound.

Both are a denial of the feedback box, not of Myntos: a flood fills the hour
and legitimate senders wait. That is the accepted cost of not knowing who
anybody is. If it happens, a rate limit per address in Caddy is the next step,
and it must not log what it limits.

Text is 10 to 5000 characters after trimming; control characters other than
newline and tab are removed, because the operator reads it in a terminal. A
`page` and an `agent_name` are one line each. An optional `contact_email` is
validated with Pydantic's `EmailStr` (up to 254 characters) and normalised when
non-blank; invalid addresses fail with 422 `invalid_feedback`. `source`
(`person` or `agent`) and `agent_name` are taken on trust and decide nothing; a
person's submission never keeps a program name.

## Where people reach the feedback box

Every non-minimal page on `myntos.no` (except `/tilbakemelding/` and `/drift/`)
and every non-minimal page on `ansatt.myntos.no` and `timelister.myntos.no`
carries a floating bottom-right «Tilbakemelding» button that opens an in-page
`<dialog>` without leaving the current page or losing unsaved work. On
`myntos.no`, the same dialog also opens from «Gi tilbakemelding» in the Help
drawer (`#hjelp-skuff`) and from «Gi tilbakemelding» in `Ctrl+K` / `⌘K`
QuickNav. The `page` field is prefilled automatically from the current pathname
(never query parameters or fragments; prefixed with `ansatt.myntos.no` or
`timelister.myntos.no` on the portals) and can be edited or cleared before
sending. Zero network requests happen until the sender presses «Send
tilbakemelding».

## The operator reads and thanks on a page, and deletes in the shell

Reading, the status and a thank-you are on `/drift/` (docs/operator.md),
opened by the deployment's operator key and nothing else: every item with the
sender's text, newest first, and a status to set.

**Thanking a sender from the page (2026-12-11).** The owner asked to write a
short message on an item with a `contact_email` and have «Ferdig» send it.
`POST /api/v1/drift/tilbakemeldinger/{number}/epost` (`{message, mark_done}`)
mails `feedback_reply` to that item's own address and to nothing else, from
`kontakt@myntos.no`, with the same subject every time («Takk for
tilbakemeldingen din til Myntos (#12)»). The owner's choices, and why each holds:

- **Sent, never stored.** The message is not written to `reply` or anywhere
  else; the sender's reference shows the status, not this text. A stored copy
  would be one more place a stranger's correspondence lives.
- **No text, no mail.** «Ferdig» in the status list sends only when the box
  has something in it; empty, it changes the status alone. «Fyll inn
  takkemelding» puts in a default thank-you for the kind (`lib/drift.ts`),
  always in Bokmål because the mail is, and never over text already written.
- **The status follows the mail, not the other way.** `mark_done` closes the
  item only once the transport took the message. Unconfigured mail or a
  refusal (the mail guard's 60-second cooldown per recipient and subject means
  a second send to the same item right after the first is refused) answers 200
  with `email_sent: false` and a Bokmål `error`, and leaves the status as it
  was.
- **From the contact mailbox, on the sending domain only.** `Mail.from_address`
  asks for `kontakt@`; `resolve_sender` in `core/mail.py` grants it only on
  the domain of `MAIL_FROM`, so a self-hosted deployment that sends as its own
  domain keeps SPF and DKIM aligned and falls back to `MAIL_FROM`. The answer's
  `sender` says which address was used.
- **Neutral Trustpilot link, brand-controlled.** When
  `BrandConfig.trustpilot_url` is set (default
  `https://no.trustpilot.com/review/myntos.no` on Myntos, `None` on sibling or
  custom brand plugins unless opted in), `feedback_reply` appends a single
  neutral Trustpilot review invitation to both the plain-text and HTML parts.

Deleting cannot be undone, so it stays in the shell, with the stored reply:

```
cd backend
uv run python -m myntos.domain.feedback.triage list                 # unread
uv run python -m myntos.domain.feedback.triage list --status all
uv run python -m myntos.domain.feedback.triage show 12              # marks it read
uv run python -m myntos.domain.feedback.triage reply 12 "Rettet i dag."
uv run python -m myntos.domain.feedback.triage reply 12 --status done - < reply.txt
uv run python -m myntos.domain.feedback.triage status 12 planned    # read, planned, done, declined
uv run python -m myntos.domain.feedback.triage delete 12            # spam, or a sender's request
```

When the sender provided a voluntary `contact_email`, `triage reply` commits
the reply to the database first and then automatically sends **only the
operator's reply** via the configured mailer (`feedback_reply` in
`domain/feedback/mail.py`, from and `Reply-To: kontakt@myntos.no`, the same
mail the page sends), never quoting the sender's raw submission text so no
accounting data travels over outbound mail. Pass `--no-mail` to update the
stored reply without sending an e-mail.

Until 2026-10-28 there was no page at all, and this section said why: a route
that reads every stranger's words would be the most attractive one in Myntos,
guarded by whatever an operator role turned out to be. The owner asked for
the page anyway, after a customer's report had to be answered from the
journal over ssh, and the objection is met rather than dropped. It is not a
role: there is no operator account, membership or session, only one 256-bit
key per deployment, stored as its digest, that no company's key or login can
stand in for. Unset, the routes answer 404. And it is not the whole of the
shell's power: a deletion is for good, so it stays there. Since 2026-12-11 a
leaked key can do one thing that reaches somebody: mail a sender who left an
address, from `kontakt@myntos.no`, with words the key's holder wrote. Only
that address, never the sender's own text, at most what the mail guard lets
through per recipient. That was accepted for being able to thank people from
the page (`test_a_leaked_key_reaches_these_routes_and_nothing_else` in
`myntos-ki` lists every route the key opens). On the production box the
command reads `<repo>/.env`, so it is production's feedback, as the page is.

Wherever the text is shown, it was written by a stranger to be read by
whoever reads it. `show` prints it between markers labelled untrusted, because
if the operator's terminal has an assistant in it, that is who reads it
(docs/agents-and-api.md rule 7, from the other side). The page puts it in with
`textContent` only, and the same goes for an assistant in the operator's
browser.

## Retention

Done and declined items are deleted `FEEDBACK_RETENTION_DAYS` (365) after
they were closed, by the daily job in `main.py` that also purges deleted
companies. Open items are kept until closed, because somebody is waiting for
them. A sender's withdrawal deletes at once. Nothing points at `app_user`, so
account erasure (docs/gdpr.md) has nothing to do here, and the reference is
the sender's whole right to erasure; a sender who lost it writes to
kontakt@myntos.no, and the operator deletes the item once it is found.

## For agents

Every route is `NO_KEY_NEEDED` and taught by the skill `myntos-tilbakemelding`;
the help area `feedback/` explains the page. `llms.txt` tells an agent working
in the books to report what does not match its documentation, saying route,
status and `code` and never anything from the books, and to tell its person
in one sentence before it sends. An AI with no HTTP requests (a chat
assistant helping somebody) writes the report into a link instead:
`/tilbakemelding/#type=feil&tekst=…&side=…` opens the form filled in, and the
person presses the button. `lib/feedback.ts` reads and builds that fragment.

Inside Myntos's own conversational KI (provided by the optional `myntos-ki`
plugin's `skills` module), the built-in
`tilbakemelding` skill handles missing features (`request`) and errors (`bug`):
it always asks the user first (informing them that most errors and feature
requests are fixed in under 24 hours) and refuses server-side to write until
the user confirms on a subsequent turn. Before storing, the text is scrubbed
through `myntos_ki.ki_questions.redact` against company name, orgnr, user name,
counterparties, emails, bank accounts, and monetary amounts, and stored with
`source="agent"`, `agent_name="Myntos KI"`, and `contact_email=None`.

## Gaps

- **No dedup.** Two reports of the same bug are two rows; the operator reads
  both on `/drift/` and can see recurring needs directly.
- **No way to answer a sender who lost the reference**, by design.
- **The caps live in the database, not at the edge.** A determined flood
  costs the hour's feedback; see the cap above.
- **No attachments.** A screenshot would be the most useful thing a person
  could send and the most likely to carry somebody's books, so not without a
  way to strip them that nobody has designed.
