# Deleting a person without deleting the books

Somebody can delete their Myntos account themselves, from `/konto/` on web or natively inside the mobile app (`GET` / `POST /api/v1/account/erasure`). That is
GDPR art. 17, and it runs straight into bokføringsloven: the account is the
person's, but much of what they did while signed in is a company's
bookkeeping, which the company must keep for five years whatever happens to the
person who kept it. This file is where the line between the two is drawn, and
why it is drawn there. Read it before touching
[`domain/identity/erasure.py`](../backend/src/myntos/domain/identity/erasure.py),
any column that points at `app_user`, or the session list.

A company can be deleted too, and there the same law points the other way:
the books must outlive the owner's request by five years, and must not
outlive the law. [Deleting a company](#deleting-a-company) is that half, and
[`domain/identity/closure.py`](../backend/src/myntos/domain/identity/closure.py)
is its code.

---

## What is whose

| Personal data of the account: **deleted** | The books' record: **kept** |
| --- | --- |
| Email address, password hash, lockout counters, confirmation, reset and switch-to-e-mail links, and the record of each "you sign in with BankID" mail (`user_email_token`) | Posted vouchers (`gl_transaction`), with `created_by_user_id` |
| Encrypted TOTP two-factor secret (`user_totp`), hashed single-use recovery codes (`user_recovery_code`), and pending second-factor login challenges (`totp_login_challenge`) | |
| Enrolled mobile biometric device public keys (`biometric_device`, storing only the NIST P-256 SPKI public key, device label, platform, and hashed device key id; no biometric templates ever leave the phone) and pending biometric login challenges (`biometric_login_challenge`) | |
| Mobile push notification devices (`push_device`), per-user notification switches (`notification_preference`), per-company mutes (`notification_company_mute`), and zero-PII delivery deduplication logs (`notification_delivery_log`, pruned automatically after 400 days). Push payloads carry zero amounts, customer/supplier names, or personal identifiers because Apple APNs and Expo/FCM relay outside the EEA | |
| Linked Google / Microsoft / Apple / BankID identities (`user_identity`), and unfinished links to one (`oauth_login_attempt.user_id`) | The bilag archive (`bilag_attachment`), with `uploaded_by_user_id` and `removed_by_user_id` (both `SET NULL` and triggering a tombstone so audit-trailed uploads and soft-removals stay answerable for five years) |
| The ID-porten link and its fødselsnummer (`user_government_identity`) | MVA, skattemelding, RF-1086, and årsregnskap filings (`mva_filing`, `skattemelding_filing`, `aksjonaer_filing`, `aarsregnskap_filing`) and annual accounts drafts (`aarsregnskap_draft`), with who prepared, checked, signed, and submitted them, and who recorded a term as filed from another program or took that back (`mva_filing_elsewhere.withdrawn_by_user_id`). A deleted company's stored answers, receipts, and archived XMLs/PDFs (`skattemelding_filing_document`, `mva_filing_document`, `aksjonaer_filing_document`, `aarsregnskap_filing_document`) go with its books at the purge |
| | Aksjeeierbok (`share_class`, `shareholder`, `share_opening_holding`, `share_event`, `share_event_line`, legal basis aksjeloven § 4-5 and skatteforvaltningsloven § 7-7 / personopplysningsloven § 12 for personal shareholders' fødselsnummer, masked in JSON, never logged, and raw RF-1086 XML downloads restricted to human users with `ledger:write` and closed to agent keys) and Altinn 3 systembruker records (`company_system_user`, `requested_by_user_id` SET NULL). `share_event.created_by_user_id` and `aksjonaer_filing.submitted_by_user_id` are actor columns that trigger a tombstone when a user deletes their account; all tables cascade from `company` at retention purge |
| | Payroll and A-melding (`payroll_settings`, `employee`, `employment`, `payroll_run`, `payroll_run_line`, `amelding_submission`, `amelding_reconciliation`; legal basis a-opplysningsloven § 4, bokføringsloven § 13, arbeidsmiljøloven § 14-15 (5), skatteforvaltningsloven § 7-12, and personopplysningsloven § 12). Employee `fnr` is encrypted at rest with Fernet (`PAYROLL_PII_ENCRYPTION_KEY`), deduplicated per company via keyed HMAC-SHA256 (`fnr_hmac`), masked as `DDMMYY *****` in every JSON response, never logged, never printed on payslip or Sammenstillingsoppgave PDFs, and never used as a PDF password. Raw A02 XML downloads carry unmasked `fnr` and are closed to agent keys (human `ledger:write` only); agent keys are also blocked from setting/changing `employee.bank_account` (rule 5). `payroll_run` (`created_by_user_id`, `posted_by_user_id`, `reversed_by_user_id`) and `amelding_submission` (`created_by_user_id`, `submitted_by_user_id`) trigger a tombstone when a user deletes their account; `payroll_settings.updated_by_user_id` and `amelding_reconciliation.created_by_user_id` are detached (`SET NULL`) without triggering a tombstone. Archived payslip PDFs (`payroll_run_line.payslip_storage_key`), A02 XMLs (`amelding_submission.a02_xml_storage_key`), and A03 receipts (`amelding_submission.a03_storage_key`) are included in repatriation ZIP exports (`saft/repatriation.py`) and deleted from `DocumentStorage` together with all 7 tables on retention purge (`closure.py`) |
| Government login attempts, which carry a pid and a sealed token | Who confirmed a company's ownership in Altinn (`company.verified_by_user_id`) |
| Every session, with its IP address and user agent | Salgsdokumenter, invoice reminders and collection warnings (`invoice_reminder`, with `created_by_user_id` SET NULL triggering a tombstone and archived reminder PDFs purged with the company's books), product catalogue (`product`, cascading from `company`), recurring invoice templates (`recurring_invoice`, with `created_by_user_id` SET NULL detached on erasure without triggering a tombstone, paused on company closure, counted in `has_books`, and deleted before `party` on retention purge), optional company invoice logo (`company.logo_storage_key`, deleted from `DocumentStorage` on immediate empty-company closure and on retention purge), supplier invoices (`supplier_invoice`, with `created_by_user_id`), accrual schedules (`accrual_schedule`, with `created_by_user_id` SET NULL and triggering a tombstone, plus `accrual_installment` cascading from `accrual_schedule` and `company` at purge), parties, opening balances |
| | Travel claims, employee outlays and ENK kjørebok (`travel_claim`, `travel_claim_item`): `travel_claim.created_by_user_id` and `travel_claim.approved_by_user_id` are `SET NULL` and trigger a user tombstone in `erasure.is_named_by_records` so approval and authoring history remain answerable for the five-year retention period; `erasure.has_books` counts `travel_claim`, and both tables cascade from `company` at retention purge |
| | Purchase and expense approval flows (`attestering_rule`, `attestering_request`, `attestering_step`): `attestering_rule` is mutable company configuration whose `created_by_user_id` and `approver_user_id` are `ON DELETE SET NULL` and detached explicitly in `erasure.py` without triggering a tombstone; `attestering_request.requested_by_user_id` and `attestering_step.actor_user_id` are `ON DELETE SET NULL` and trigger a user tombstone in `erasure.is_named_by_records` so who requested, approved, or rejected an expense remains answerable; `erasure.has_books` counts `attestering_request`, and all three tables cascade from `company` at retention purge |
| | Company loans, loan events, and AS dividends (`company_loan`, `company_loan_event`, `dividend_decision`, `dividend_payout`): all four tables carry `created_by_user_id` (`ON DELETE SET NULL`) and trigger a user tombstone in `erasure.is_named_by_records` so loan contract authorship, repayment postings, and generalforsamling dividend records remain traceable for five years (bokføringsloven § 13); `erasure.has_books` counts all four tables, and every row cascades from `company` (with `ON DELETE SET NULL` links to `gl_transaction` and `party`) at retention purge |
| | Company document archive (`company_document`): supporting papers kept beside the books (loan agreements, contracts, leases), optionally linked to `party`, `company_loan`, and `company_contract` (`ON DELETE SET NULL` so documents outlive what they were filed under). `uploaded_by_user_id` is `ON DELETE SET NULL` and detached explicitly in `erasure.py` without triggering a user tombstone (these files post no ledger vouchers and are deletable by the company). `company_document` does not count toward `erasure.has_books`; stored files are deleted from `DocumentStorage` on immediate empty-company deletion (`erasure.py` and `closure.py`) and on retention purge (`closure._stored_keys`), and are included under `dokumentarkiv/` in the complete data export (`saft/repatriation.py`) |
| | Imported bank statements and who imported them (`bank_statement_file.uploaded_by_user_id`), who confirmed a bank match (`bank_statement_line.matched_by_user_id`), and per-company bank rules (`bank_rule`, with `created_by_user_id` `SET NULL` detached on erasure without triggering a tombstone, cascading from `company` at purge) |
| | Who closed or reopened a financial year (`financial_year_event.user_id`) |
| | Who locked or unlocked a monthly accounting period (`period_lock.locked_by_user_id`, `period_lock.unlocked_by_user_id`, and `period_lock_event.user_id`): part of the company's bookkeeping control and audit trail (`erasure.has_books` checks `period_lock_event`, and `erasure.is_named_by_records` keeps a tombstone so the event log stays answerable) |
| | Revocable iCal deadline feed credential (`company_calendar_feed`, SHA-256 token hash only; `created_by_user_id` is `SET NULL` and does not trigger a tombstone). Deleted immediately on `closure.close_company` so closed books stop serving public `.ics` links; cascades on company purge |
| | Annual and monthly budgets (`budget`, `budget_line`, `budget.created_by_user_id` `SET NULL`), quotes and order confirmations (`quote`, `quote_line`, `quote.created_by_user_id` `SET NULL`, detached on erasure), and ENK farm tax cards (`farm_tax_card`, `updated_by_user_id` `SET NULL`): mutable planning, pre-sale commercial offers, and draft tax-return inputs that post no ledger vouchers, so none of them triggers a user tombstone (`erasure.py` does not keep a tombstone for them; posted vouchers and filings keep their own actor). All cascade from `company` at retention purge |
| | Time tracking, projects and rebill outlays (`time_project`, `time_entry`, `project_rebill_expense`) with `time_project.created_by_user_id`, `time_entry.user_id`, and `project_rebill_expense.created_by_user_id` all `ON DELETE SET NULL`: detached explicitly in `erasure.py` without triggering a user tombstone (once billed, the resulting `sales_document` carries its own statutory record). All three cascade from `company` at retention purge |
| | Outbound webhook endpoints and delivery history (`webhook_endpoint`, `webhook_delivery`): `webhook_endpoint.created_by_user_id` is `ON DELETE SET NULL` and detached in `erasure.py` without triggering a tombstone. Signing secrets are Fernet-encrypted (`WEBHOOK_ENCRYPTION_KEY`), payloads hold only non-PII event metadata (IDs and event type), active endpoints are disabled immediately on `closure.close_company`, and both tables cascade from `company` at purge |
| | Inventory, stocktakes, and customs declarations (`lager_stock_count`, `lager_movement`, `lager_purchase_order`, `skatt_ekstra_customs_declaration`): year-end stocktake count lists (`lager_stock_count`, bokføringsforskriften § 6-1, immutable even when variance is zero and no voucher is posted), inventory movements (`lager_movement`), and imported Tolletaten customs declarations (`skatt_ekstra_customs_declaration`) count toward `erasure.has_books` so companies holding them enter five-year statutory retention rather than immediate deletion. `lager_stock_count.created_by_user_id` triggers a user tombstone in `erasure.is_named_by_records` so who counted the stock stays answerable; `lager_movement.created_by_user_id`, `lager_purchase_order.created_by_user_id`, and `skatt_ekstra_customs_declaration.created_by_user_id` are `ON DELETE SET NULL` and detached on erasure. At retention purge (`closure._delete_books`), `lager_purchase_order` and `lager_movement` (which reference `party`, `lager_warehouse`, and `product` via `RESTRICT`) are deleted explicitly before `company` |
| | Third-party webshop, payment, and POS connectors (`commerce_connection`, `commerce_event`, `commerce_oauth_attempt`): merchant-selected external integrations (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, custom webhook) are not sub-processors of Lindeman Technologies AS; the company is controller for its own provider agreement and any non-EEA processing at that provider. Adapters extract only aggregated accounting totals, VAT buckets, fees, and settlement references (zero end-customer PII). Stored API keys, OAuth tokens, and webhook signing secrets are encrypted at rest with AES-256-GCM column-bound AAD (`EncryptedText`, fail-closed in production) and deleted immediately on disconnect or `closure.close_company` (which pauses connections, disables `auto_post` and polling, and wipes credentials while preserving historical `commerce_event` rows for 5-year audit trail). `commerce_connection.created_by_user_id` and `commerce_event.booked_by_user_id` are `ON DELETE SET NULL` and detached in `erasure.py` without triggering a tombstone (booked `gl_transaction` rows carry their own statutory author), short-lived `commerce_oauth_attempt` rows (15-minute TTL, `user_id` `ON DELETE CASCADE`) are pruned past expiry in `pruning.py` and deleted on account erasure, and all three tables cascade from `company` at retention purge |
| | The written reason beside a manual voucher or its reversal (`voucher_explanation`), which has no actor column: the voucher's own author is its author, so it names nobody the voucher does not |
| | Internal booking context on vouchers and sales documents (`voucher_context`, `sales_document_context`: human-written internal notes, user prompt text, prior KI notes/warnings, clarification choices, and field-level manual edit flags; never printed on customer invoices and never silencing missing-receipt checks). Neither table holds an `app_user` column (no extra tombstone) and both cascade on `company` and parent record purge |
| | Who chose an account's næringsspesifikasjon post (`account_grouping.chosen_by_user_id`) |
| | Who chose what the company shares with Myntos (`data_sharing_choice.chosen_by_user_id`), when they chose to share something: Myntos keeps what it was given on that choice and must be able to say who made it. The company's choice stands; it is the company's, not the person's ([data-sharing.md](data-sharing.md)) |
| The tokens of every key the person made for an agent (`agent_token`), and the name of the program that last used each key (`agent_key.last_used_client`) | Each key the person made, stopped: its name, its company, its dates (`agent_key`), because a voucher registered through it says so (`gl_transaction.created_via_agent_key_id`) |
| The files in requests those keys were still waiting to have approved (`agent_approval_file.content`) | The requests themselves, as a record of what was asked and decided (`agent_approval`, with `decided_by_user_id` SET NULL like every actor column) |
| | SAF-T imports and who started and posted them (`saft_import`, actor columns SET NULL like every other: the vouchers it posted name their author themselves, so the row keeps no one's name). The uploaded files (in the working store, `saft_import_file.storage_key`) are the company's books, not the person's, and are deleted once posted, thrown away or 14 days after the upload whatever happens to the person. The documents in an old program's complete export (Fiken's), kept on the yes (`imported_document`, `kept_by_user_id` SET NULL), are the books' documentation like the bilag archive, and go with the company at the purge |
| | The company's KI plan months (`ki_period`), monthly KI subscriptions (`ki_subscription`), weekly paid-KI usage counters (`ki_weekly_usage`), monthly KI billing invoice links (`ki_billing_invoice`), and saved KI chat threads/messages (`ki_chat_thread`, `ki_chat_message`), with actor columns (`bought_by_user_id`, `activated_by_user_id`, `created_by_user_id`) all `SET NULL`. Every row cascades from `company` on purge (and the seller company's own section 5-1 `sales_document` stays in the seller's books for five years, with `ki_billing_invoice.seller_document_id` `SET NULL`). None of these tables triggers a user tombstone (`erasure.py` does not look at them). Closing a company cancels any active `ki_subscription` so closed books are never billed again |
| | Connected read-only company mailboxes for KI (`ki_mailbox`, `ki_mailbox_oauth_attempt`; `myntos_ki.ki_mail` in the optional `myntos-ki` plugin): stores only connection metadata and Fernet-encrypted credentials (`KI_MAIL_ENCRYPTION_KEY`, falling back via HKDF to the deployment Fernet chain; fail-closed if unset), never synced emails or attachments. `ki_mailbox.connected_by_user_id` is `ON DELETE SET NULL` and detached in `erasure.py` without triggering a tombstone; unfinished `ki_mailbox_oauth_attempt` rows are deleted on erasure, pruned daily past expiry (`pruning.py`), and both tables are deleted immediately on `closure.close_company` so closed books never hold active IMAP/Microsoft credentials |
| | What KI read in the company's books (`ki_run`, `ki_voucher_analysis`, `ki_tag`, `ki_line_tag`, `ki_document`, `ki_document_line`, `ki_report`, `ki_finding_dismissal`) and the words the company searches by (`ki_topic`), owned by the optional `myntos-ki` plugin: who started a reading or an analysis (`ki_run.requested_by_user_id`), who set a finding aside (`ki_finding_dismissal.dismissed_by_user_id`), who confirmed or corrected a document reading (`ki_document.checked_by_user_id`) and who made a topic (`ki_topic.created_by_user_id`), all SET NULL and **not** a reason for a tombstone (`erasure.py` does not look at them): the tags, summaries and reports are read off the books, which name their own authors, and change nothing in them. Note that `ki_tag` (especially `motpart`) and `ki_voucher_analysis.summary` can carry personal data from vouchers, such as a sole trader's or private payee's name, and that `ki_document` holds everything read from a voucher's PDF or photo: its whole text, handwriting, stamps and items. They are the company's and go with it at the purge, by cascade from `company` and from the vouchers. An owner or administrator (`organization:manage`) can also delete everything KI read, wrote or was told about its findings for that company (every table but `ki_topic`, which a person made) at any time via «Slett KI-analysene» on `/analyse/` (`DELETE /api/v1/companies/{company_id}/analyse/ki-data`, closed to agent keys), cancelling active runs first and touching zero ledger vouchers |
| Every company and account membership | The person's **id and name**, on a tombstone row, when any of the above names them |
| Invitations addressed to them, pending or accepted | Invitations they *sent* to somebody else |

The left column is everything that exists because the person has an account.
The right column is everything that exists because a company keeps books, and
art. 17(3)(b) exempts processing that a legal obligation requires.
Bokføringsloven § 13 is that obligation for the books themselves.

### Invitations they sent stay

Each was given on behalf of a company to somebody else, and that person's way
in is not the sender's to withdraw by leaving. On the pending ones the link to
the sender is cut, so a stranger opening the invitation is not shown the name
of somebody who has left (`inviter_name` is already `None`-able for exactly
this). Invitations addressed *to* them go, because the address is theirs.

---

## Tombstone, not pseudonym, and only when needed

Every actor column (`created_by_user_id`, `uploaded_by_user_id`, the MVA
columns, `verified_by_user_id`) is `ON DELETE SET NULL`, deliberately: deleting
a person must never delete the bookkeeping they did. But SET NULL alone loses
something the books must keep. A voucher whose author is NULL reads «ukjent» in
the register, and its SAF-T `Transaction/SourceID` (exported as the user id)
stops meaning anyone. Bokføringsforskriften requires that it be possible to see
who registered an entry, for as long as the entry is kept, and an auditor reads
`SourceID` to ask exactly that. *(The paragraph number is not cited here because
it was not re-verified for this change; check it before relying on one.)*

So the account row has two possible ends:

- **Nothing retained names them: deleted outright.** The row goes, SET NULL
  takes care of any invitation that pointed at it, and nothing remains.
- **Something retained names them: a tombstone.** Same id, same `full_name`,
  `deleted_at` set, and nothing else: the email becomes
  `deleted-{id}@erased.invalid` (RFC 2606 reserved, refused by EmailStr, so
  nobody can register it first and make the erasure collide), no password, not
  active, no identities, no sessions, no memberships. The real address is free
  for a new signup, which starts from nothing.

**Pseudonymising the name was considered and rejected.** Replacing it with
"Slettet bruker 41" keeps an actor in the letter and defeats the purpose: the
company could no longer tell an auditor who booked an entry, and the books are
the company's record, not Myntos's to make less true. The name is the minimum
that keeps the record answerable; the address, the login and the
fødselsnummer are not needed for that and are not kept.

The tombstone's name is shown only where it already was: on the vouchers that
person entered, to people who can open those books
([company-isolation.md](company-isolation.md#the-one-query-that-reads-a-row-by-id-on-purpose)
explains why that lookup is safe). It is in no member list, since the
memberships are gone.

---

## Keys for agents

A key a person made (docs/agents-and-api.md) is a way into the books that works
without anybody signing in, so erasure stops it with the rest: its tokens are
deleted and it is marked stopped, `account_deleted`. The row stays, with the
name the person gave it and nothing that identifies a device: a voucher posted
through a key reads «Kari Nordmann via «Claude»», and the second half is part
of how that entry was registered, as much as the first.

`agent_key.user_id` cascades, which looks like it could delete that record and
does not: a voucher made through a key names the key's person as its author
too, so a person any such voucher names is kept as a tombstone, and their keys
with them. A person deleted outright registered nothing, with a key or
without.

A request a key was waiting to have approved (agents-and-api.md rule 13) can
never run once the key stops, so erasure empties the files sent with it. The
request row stays with the key, as the record of what was asked; one that ran
left its files in the bilag archive, where the books keep them. Files are
emptied the same way whenever a request stops waiting for any other reason.

The name of the agent's software (`last_used_client`, the first word of the
User-Agent it sent) is what the Tilgang page shows so a person can tell their
own agent from somebody else's. Coarse on screen like the session list, and
cleared on erasure, since only the person could ask what it was.

## Outbound webhooks and the EEA rule

Outbound webhooks (`/webhooks/`, `domain/webhooks/`) follow the same boundary
as agent keys: Myntos itself runs in Norway and the EEA and sends only minimal,
non-PII event metadata (`event_id`, `event_type`, `company_id`, `occurred_at`,
`resource_type`, `resource_id`), never customer names, voucher prose, or
attachments. Because the company itself chooses and configures the public HTTPS
receiver URL, that receiver may sit outside the EEA; the company is responsible
for the endpoint it connects, and `/webhooks/` states this explicitly. Webhook
endpoints are managed exclusively by human owners and administrators
(`organization:manage`) and are completely closed to all AI agent keys and
integration keys so no compromised key can register an external receiver.

## Feedback is nobody's

What anybody sends through the in-page feedback window, `/tilbakemelding/` or
`/api/v1/tilbakemeldinger` is stored without an account link
([feedback.md](feedback.md)): `feedback` has no column that points at
`app_user`, and the route never reads the session that came with the request.
If the sender voluntarily enters an optional `contact_email` to get a direct
reply, only that typed address is stored, never linked to `app_user` or any
company, never published, and never sent through Cloudflare in the operator
notification mail. So erasing an account has nothing to delete there, and
nothing there is tied to an account record. The sender's right to erasure is
the reference they were given, which withdraws the item immediately (including
any `contact_email`); a sender who lost it asks kontakt@myntos.no, and the
operator deletes what they describe once it is found. Anything a sender typed
(including any optional `contact_email`) stays until withdrawn, or until the
item is deleted a year after it was closed.

## Anonymous AI questions belong to nobody

Questions typed into Myntos's interactive AI boxes and into the question field
on `/analyse/` (`ki_question_log`, [operator.md](operator.md)) are scrubbed of PII and monetary figures before
insert and stored with **no** `user_id`, `company_id`, IP address, thread id, or
foreign key. An answer made from a company's connected mail is not stored, in its
own row or as the conversation before a later question. Erasing an account or closing/purging a company therefore has
nothing to link or delete there, and rows are purged automatically after 30
days (`KI_QUESTION_LOG_RETENTION_DAYS`).

## The trail of a background AI run belongs to the company

`ki_run_event` (in the optional `myntos-ki` plugin) is the other AI log, and it
is **not** anonymous: each line hangs on a `ki_run`, which has a company. It is
there so that a customer who says «it stopped» can be helped. A line holds a
step, an outcome code, how long it waited and took, the model, token counts, an
error type and the id of an attachment or report. Never a file name, a name, an
amount, a question, an answer or an error message: a fact that does not look
like a number or a code is stored as «?».

- Purged after 30 days (`KI_RUN_LOG_RETENTION_DAYS`), and at once with the run:
  «Slett KI-analysene» and the purge of the company both cascade to it.
- The run itself (kind, status, error code, times) stays with the other rows KI
  made for the company.
- No column names a person, so erasing an account has nothing to do there.
- Only the operator key reads it, and the answer never says whose run it is
  ([operator.md](operator.md)).

## When deletion is refused

Never half-done. Erasure is refused, with a message naming each company and
what to do, while the person is the **last owner** of books somebody still
needs:

- **Other people are on the books.** They would be left with no owner, which
  nothing else in Myntos allows either (the last-owner rule on
  `CompanyMembership`). Make one of them an owner first.
- **Anything has been entered.** A voucher, a bilag, a salgsdokument (even a
  draft), an MVA filing, a party or an opening balance. The books must stay
  readable and printable for five years (bokføringsforskriften § 7-5 puts that
  on the company; see ARCHITECTURE.md § Why EEA hosting is legal), and only an
  owner can hand them on. Invite whoever takes over as owner first.

Books with **nothing entered and nobody else on them** are deleted with the
account: there is nothing to keep, and leaving them would leave an unopenable
company holding a confirmed claim on an orgnr, which would greet its real
owner with «Selskapet er allerede registrert» when they confirm their own
books.

Books with entries that nobody will take over have a third way out: the owner
**deletes the company** first (below), and the refusal says so. Books already
deleted that way never block the erasure (fate `closed`): they are kept until
their date whoever owns them, and the owner's membership goes with the rest,
which means nobody can open them again before the purge.

An account (`organization`) left with no members and no companies is deleted.
One that still holds companies keeps them, and if its name was the placeholder
signup made from this person's name ("Kari Nordmann (privat)"), it is renamed,
slug included. A name somebody chose is left alone, because nothing knows whose
it is.

## Deleting a company

An owner can delete a company from `/slett-selskap/`. The person's data is
not what is at stake here; the books are, and two laws decide what may happen
to them.

**The books must outlive the request.** Bokføringsloven § 13 second paragraph:
the material in nr. 1 to 4 of the first paragraph (annual accounts and other
mandatory reporting, specifications, the documentation of what was entered,
the auditor's letters) is kept for **five years after the end of the financial
year**, and nr. 5 to 8 (agreements, correspondence, packing slips, price
lists) for three and a half. Lov 19. juni 2026 nr. 39, in force from 2027,
rewrites the paragraph and keeps both periods (read on Lovdata 2026-10-15).
The duty is the company's, and it does not end with the business: aksjeloven
§ 16-10 fourth paragraph makes whoever winds a company up see to it, and
Skatteetaten's principle statement «Oppbevaring av regnskapsmateriale ved
avvikling og konkurs» says there is no general exemption on winding-up or
bankruptcy (only a dispensation on application).

**The books must not outlive the law.** Past their retention they hold
personal data about customers, suppliers and employees that nothing requires
any more, and art. 5(1)(e) says it goes.

So deleting a company is one of two things:

| | When | What happens |
| --- | --- | --- |
| **Deleted at once** | Nothing entered: `has_books` in `erasure.py` says no, the same question the account erasure asks | The company row goes, and the cascades take what setup seeded |
| **Locked, then deleted** | Anything entered | `closed_at` and `retain_until` are set; the purge deletes it the day after `retain_until` |

**`retain_until`** is 31 December, five years after the later of this year
and the last financial year with a voucher in it (`closure.retention_end`).
This year because anything entered up to today belongs to a year no later than
this one; the last voucher year because a voucher may be dated ahead. Financial
years in Myntos are calendar years, except a dissolved company's last, which
ends on its last day (`company.wound_up_on`); keeping it to 31 December of that
year's fifth year keeps it a little longer than the law asks, never shorter.
The date is the date in Norway, not UTC:
deleted at 00:30 on 1 January, a company has entered something in the new year.

**Locked means**, all at once, in `closure.close_company`:

- `get_company_for_user` refuses it with the same 404 as an id nobody holds,
  so every route under `/companies/{id}/` is shut to it, the owner's included,
  and `/companies` leaves it out;
- every membership but the owners' is deleted, pending invitations go, every
  key stops (`company_closed`) with its tokens, waiting approvals lose their
  files, `agent_access_enabled` is switched off, active `webhook_endpoint` rows
  are deactivated so closed books stop emitting notifications, and any active
  `company_calendar_feed` row is deleted so the public `.ics` URL returns 404;
- what the company shares with Myntos goes back to `none`, logged with who
  deleted it, and opening the books again does not bring the old level back
  ([data-sharing.md](data-sharing.md));
- uploaded SAF-T import files are let go of (they are a working copy); the
  daily sweep (`saft.jobs.sweep`) deletes the stored objects, as it does
  those of books deleted outright, whose rows went with the company;
- the confirmed claim on the orgnr stops counting: the warning that
  somebody else has confirmed it (`ix_company_verified_orgnr`) asks about
  open companies only, so whoever runs the business next confirms it in
  their own books without being told about these.

Refused while a SAF-T import is being read or posted into the books.

**The orgnr is free in the account too.** `uq_company_open_orgnr` allows one
set of *open* books per orgnr per account, so the same number can be set up
again at once beside books kept locked (migration `f4a9d2c63b18`). The first
version kept the account-wide constraint, and a person who had tried Myntos
with a made-up orgnr, deleted it to start over, was refused for five years.
Unconfirmed books are not deleted at once on the strength of being
unconfirmed: plenty of real companies never confirm, and Myntos cannot tell a
made-up number from a real one.

**An owner may open it again** (`POST /companies/slettede/{id}/gjenapne`, the
«Slettede selskaper» card on `/konto/`) until the purge. Only the books come
back; colleagues, keys and the agent switch do not. Refused, `reopen_blocked`,
when new books for the same orgnr have been set up in the account since
(delete those first). Somebody having confirmed the same orgnr in other books
meanwhile does not block it: more than one confirmed claim on an orgnr is
allowed, and these books' own confirmation was made through Altinn like the
other's. This is what makes locking rather than deleting worth it:
SAF-T is the company's copy of the entries, but it carries no bilag, so a
company that left Myntos and is asked for a receipt by a bokettersyn three
years later gets it by opening the books again.

**The owner is sent to SAF-T first.** The page lists every year with vouchers
and links each to `/saft/?aar=…`, and asks them to tick that they have the
files before the button works. That is the "tell them to take their books"
half of the duty, and the part Myntos cannot do for them.

**The purge** (`closure.purge_expired`) runs once a day in the backend process
(`myntos.main._purge_daily`), so it is deployed with the code that decides
what it deletes and cannot be forgotten on a rebuilt machine. For each
company past its date it deletes the stored files first (bilag and their
thumbnails, bank statements, MVA receipts, the documents kept from an old
program's export: `DocumentStorage.delete`, which nothing else calls), then the rows, referrers first, because a few links
inside the books are RESTRICT on purpose and PostgreSQL checks those at once.
A customer's payment and the invoice it paid point at each other through RESTRICT
links (the invoice at its voucher, the payment's 1500 line at the invoice), and
a supplier invoice and its payment mirror the same RESTRICT pair on account 2400
(`supplier_invoice.transaction_pk` and `gl_transaction_line.settles_supplier_invoice_pk`),
so both settlement links are cleared first, then `sales_document` and
`supplier_invoice` are deleted, and then the vouchers and parties go in order.
One commit per company. Files before rows, because a failure halfway then
leaves rows pointing at missing files in books past retention, which is
harmless, rather than files nothing names, which nothing would ever delete. An
account left with no members and no companies goes too.

**Which company, as well as who.** Deleting also asks everybody to type the
company's name (`closure.require_name`, case and spacing ignored, checked
before the password so a typo never counts towards the lockout). The proof of
identity says it is the owner; the name says which of their companies they
meant, since the button sits on the settings page of whichever is active.
Considered and rejected: a typed «SLETT» instead of any proof for accounts
without a password. Every account has either a password or a provider it can
sign in with again in two clicks, so there is no account the weaker check
would be needed for, and the ID-porten login is not available for this
(Digdir's terms allow it for reaching public services, not as a product's own
step-up).

**Not recorded: who deleted it.** Only an owner can, it can be undone, and an
actor column would be one more place the erasure has to keep a name.

**Why not delete at once when the owner insists.** Myntos is the company's
processor for the books, and art. 28(3)(g) lets a processor delete on
instruction at the end of the service. It was considered and rejected: SAF-T
leaves the bilag behind, so deleting on request would let a company destroy
the primary documentation it must keep, in one click, from a session that may
not be the owner's. Keeping it locked costs a few megabytes; the other mistake
cannot be undone.

## Proving it is the owner

A session is not enough: it is what a borrowed laptop or a stolen cookie gives
somebody, and this is the one action nothing can undo.

- An account with a **password** must type it, every time. A wrong one counts
  towards the same lockout as a wrong login, so a hijacked session cannot use
  this endpoint as an unthrottled password oracle.
- An account with **no password** (Google, Microsoft, Apple or BankID only) has
  nothing to type, so the session must have been created within the last ten
  minutes: the page offers "logg inn på nytt" through the same provider and
  comes back.

Nobody is ever asked for a password they never made: whether the field is
shown is the backend's answer (`requires_password`), and an account that
signed up with BankID, Google, Microsoft or Apple is offered «Bekreft med …»,
which is that fresh login.

**Deleting a company is gentler** (`or_recent_login=True`): a sign-in within
the window is proof for every account, password or not. The page asks for
nothing else: no password field, and when the sign-in is too old, one line
and «Logg inn på nytt», which signs out and back in through whatever the
person uses and returns to the page (`signInAgain` in `lib/session.ts`). A
password field next to provider buttons was tried first and read as
clutter, and it asked a Google user for a password they had once set and
never used, which was reported. Accepted there because a deleted company can
be opened again, or lost nothing; deleting the account and switching to
BankID cannot be undone and keep the strict rule, where an account with a
password always types it. The backend still takes a password on that route,
for API clients that have one.

The same proof (`service.confirm_identity`) guards deleting a company, setting
up, disabling or regenerating recovery codes for two-factor authentication
(TOTP), and the switch to BankID, which
deletes the password and every other way in and so is, for the owner, almost
as final: a hijacked session that could do it would keep the account.

Both refusals are 403, never 401: a 401 tells the frontend the person is signed
out, and would send them to the login page mid-deletion.

---

## The session list

`GET /account/sessions` lists the live sessions (not revoked, not expired, not
idle past the timeout), marks the one in hand, and lets the person end any one
of them or all the others. A session id that is not the caller's is a 404, the
same as one that does not exist.

**What is stored did not change.** `user_session` has carried the user agent
(truncated to 255 characters) and the IP address since the first login, for
the purpose the personvernerklæring already states: recognising your own
logins, and investigating an incident. Nothing new was added for this list.

**What is shown is less than what is stored.** The list says "Firefox på
Linux", derived on read by `auth/devices.py`, and never the raw user agent
(which is closer to a fingerprint than a description) or the IP address. The
address answers the incident question, which is asked of us; on screen it
would invite a lookup of where it is, and answering that means sending it to a
geolocation service.

Ended sessions stay as rows for their audit value, until the account is
deleted: then they go, because "when was I logged out, and from where" is a
question only the person could ask.

## BankID

A BankID login keeps **one value**: the broker's `sub` on `user_identity`, a
pseudonym Idura documents as stable per tenant. Everything else the broker
sends is read and dropped, or not read at all:

- **The fødselsnummer is not asked for.** `BANKID_SCOPE` is `openid`, and Idura
  releases the number only for the `ssn` scope. Signing in needs a stable
  identifier, which `sub` already is, and personopplysningsloven § 12 allows a
  fødselsnummer only where there is a "saklig behov for sikker identifisering"
  that the method is needed for. A login has no such need. (The ID-porten link
  does store one, in `user_government_identity`, because filings are
  attributed to it; that is a different purpose with its own basis, and it is
  not touched by BankID.) If the broker sends the number anyway, for instance
  from an application switched to Idura's static scope strategy with SSN on,
  `bankid_profile` discards it and logs a warning without the value. A test
  reads the database file and asserts it is not there.
- **The name** becomes the account's name when somebody signs up with BankID,
  because that is what an account needs. A login or a link never changes the
  name on an existing account.
- **The birth date, `uniqueuserid`** (BankID's own identifier for the legal
  person, which Idura calls not sensitive but which is the same across every
  service that person uses) **and the certificate fields** are not read.
- **No address** comes from BankID. The one a BankID account has is what the
  person typed, unconfirmed until the ordinary confirmation link is opened.

A **held signup** (`pending_provider_signup`: the `sub`, the name, a token
digest) exists only between the BankID login and the typed address. It is
deleted when the account is created, any expired one (after thirty minutes) is
deleted whenever another is written or redeemed, and the daily pruning job
(`domain/identity/pruning.py`, hooked into `myntos.main._purge_daily`) sweeps
expired holds even on a quiet installation. It is not tied to an account, so
erasure has nothing to do with it.

**An account that signs in with BankID signs in with nothing else**, because
BankID's terms forbid using it to set up or restore a sign-in of our own
([integrations/bankid.md](integrations/bankid.md#bankid-is-the-only-way-into-a-bankid-account)).
For stored data that means less, not more: switching an account to BankID
deletes its password hash, every other `user_identity` row, and any TOTP
secret, recovery codes and login challenges (`user_totp`, `user_recovery_code`,
`totp_login_challenge`), and switching
back deletes the BankID row and the broker's pseudonym with it. Nothing new is
kept for either. The links are `user_email_token` rows like the reset link,
and so is the record that a reset request for a BankID account was answered
with "you sign in with BankID" (`bankid_notice`), which exists for the hourly
cap and holds no link.

**Erasure** deletes the `user_identity` row like any other provider's, and the
link attempts that name the account, which a tombstone would otherwise keep.
The broker, Idura, is a processor and keeps what its own agreement says;
Myntos sends it nothing on erasure, because nothing was sent to it in the first
place beyond the login itself.

## Daily pruning

`myntos.main._purge_daily` runs `domain/identity/pruning.prune_expired` right
after `closure.purge_expired`:

- Expired `OAuthLoginAttempt` rows (`expires_at <= now`) are deleted.
- Expired `KiMailboxOAuthAttempt` rows (`expires_at <= now`) are deleted.
- Expired `GovernmentLoginAttempt` rows are deleted once both `expires_at <= now`
  and any stored ID-porten access token is either expired
  (`token_expires_at <= now`), absent, or already spent (`used_at IS NOT NULL`),
  so government identifiers (`pid`) and sealed tokens do not linger past use.
- Expired `PendingProviderSignup` rows (`expires_at <= now`) are deleted even
  when no new BankID signup arrives on a quiet installation.
- Expired `TotpLoginChallenge` rows (`expires_at <= now`) are deleted once
  their 5-minute second-factor login window has passed.
- Expired `BiometricLoginChallenge` rows (`expires_at <= now`) are deleted once
  their 2-minute mobile biometric login window has passed.
- Erased-user tombstones (`app_user` rows with `deleted_at IS NOT NULL`) are
  re-checked with `erasure.is_named_by_records`: any tombstone no longer
  referenced by a retained voucher, bilag, filing, bank statement, grouping
  choice, or data-sharing choice across any company is deleted on the same day
  the last company keeping it is purged.

## Gaps

- **Open books are never purged.** Retention is enforced only for companies an
  owner deleted. Books somebody simply stopped using keep every year, however
  old, because nothing asks the company whether a year past its five may go.
- **The purge has only run against SQLite and local storage.** R2's DELETE is
  signed like its PUT and GET, but no object has been deleted from the real
  bucket yet. The first purge is due in 2032 at the earliest.
- **Bilag contents are not searched.** An uploaded receipt may well carry the
  person's name. It is the company's primary documentation and stays, by the
  same exemption, but nothing here tells the person that in more than a
  sentence.
- **Backups (Neon PITR GDPR-erasure safeguard).** Neon's point-in-time restore
  retains historical database pages across its restore window. To ensure a
  backup restore never brings an erased user account or a purged company back
  into use, Myntos maintains an external, strictly zero-PII erasure ledger
  outside PostgreSQL (`domain/identity/pitr_ledger.py`):
  - **What is recorded:** only numeric IDs, event kind, tombstone flag, and UTC
    ISO timestamp (`{"kind": "user_erasure", "user_id": …, "keeps_name": …,
    "erased_at": "…"}` or `{"kind": "company_purge", "company_id": …,
    "purged_at": "…"}`). Never emails, names, organisation numbers, or books.
  - **Where it lives:** under the dedicated `_erasure_ledger/` key prefix in the
    configured document storage backend (EU R2 in production, local disk in
    self-hosted deployments) or in an explicit `ERASURE_LEDGER_DIR` directory.
    Writes are best-effort post-commit hooks in `erasure.erase_account()` and
    `closure.purge_expired()` (discarded on rollback; failures log a static
    zero-PII `ERROR` to `/drift/` and never abort erasure or purge).
  - **Automatic expiry:** the daily maintenance loop prunes ledger entries older
    than `ERASURE_LEDGER_RETENTION_DAYS` (default 35 days, exceeding Neon's
    PITR window) so markers expire once no backup can resurrect them.
  - **Mandatory restore scrub procedure:** after any Neon PITR restore, run the
    idempotent scrub tool before reopening traffic to the restored database:
    ```bash
    cd backend
    uv run python -m myntos.domain.identity.pitr_scrub --dry-run
    uv run python -m myntos.domain.identity.pitr_scrub --apply
    ```
    `pitr_scrub` purges any resurrected past-retention companies first, then
    replays clean account erasure or tombstone stripping (stripping credentials,
    sessions, identities, and memberships even if an ownership transfer was
    rolled back by the restore), and prunes newly unreferenced tombstones.
