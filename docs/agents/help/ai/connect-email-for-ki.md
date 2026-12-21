---
title: Connect a shared company email mailbox for Myntos KI
description: How an owner or administrator connects a shared company mailbox (Microsoft 365 / Outlook via OAuth 2.0 Mail.Read or encrypted IMAP such as Domeneshop, one.com, PRO ISP, Webhuset, Gmail or iCloud app passwords) on the Innstillinger for selskapet page so Myntos KI can search emails live in read-only mode. Use when someone asks how to let Myntos KI read company emails or connect Outlook or IMAP.
pages: /organisasjon/ /ki/
skill: myntos-ki
---

# Connect a shared company email mailbox for Myntos KI

Under «Innstillinger for selskapet» -> «Tilkoblinger» -> «Tilkoblet e-post for KI» (`https://myntos.no/organisasjon/#ki-epost`),
an owner or administrator can connect up to 5 shared company mailboxes (such as
`faktura@` or `post@`) with **read-only access** so Myntos KI can search and read
matching emails live when company members ask questions in «KI-chat»
(`https://myntos.no/ki/`) or on the front page.

Myntos never syncs or stores your inbox in Postgres: it queries connected
mailboxes live on demand using strictly read-only calls (`Mail.Read` in
Microsoft Graph, or IMAP `EXAMINE` and `BODY.PEEK[]`), so messages are never
marked as read, moved or deleted.

For security, managing «Tilkoblet e-post for KI» is **human-only** (closed to
all AI agent keys and server integration keys). Credentials are encrypted at
rest with Fernet and deleted immediately when you disconnect a mailbox or close
the company.

## They might ask

- «Hvordan kobler jeg til e-post slik at KI i Myntos kan lese den?»
- «Kan Myntos KI lese e-post fra Outlook eller Microsoft 365?»
- «Hvordan kobler jeg til Gmail, Domeneshop eller IMAP i Myntos?»
- "How do I connect our company email inbox so Myntos AI can search it?"

## Before they start

- They must have the role «Administrator» or «Eier» in the company
  ([Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md)).
  Members and viewers see «Bare eiere og administratorer kan se eller endre
  tilkoblede e-postbokser for selskapet.».
- KI must be turned on for the company under «Tilpasning» -> «KI i Myntos» (`/organisasjon/#ki`)
  ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).
- Only connect a **shared company mailbox** (for example `faktura@` or `post@`),
  never a personal private inbox, because replies in company KI chat threads are
  visible to other members of the same company.

## Steps: connect Microsoft 365 / Outlook

1. Open «Innstillinger for selskapet» -> «Tilkoblinger» -> «Tilkoblet e-post for KI» (`https://myntos.no/organisasjon/#ki-epost`),
   or click «Tilkoblet e-post for KI →» under «Tilpasning» -> «KI i Myntos»
   (`https://myntos.no/organisasjon/#ki`).
2. Scroll to «Tilkoblet e-post for KI» and tick the confirmation box
   «Jeg bekrefter at dette er en delt selskapse-postboks (ikke en privat innboks),
   og godtar at Myntos KI kan søke i den med lesetilgang når brukere i selskapet spør.».
3. Optionally enter a friendly label under «Visningsnavn (valgfritt)».
4. Press «Koble til Microsoft 365 / Outlook».
5. Choose the shared company Microsoft 365 / Outlook account and approve
   read-only `Mail.Read` access. Microsoft redirects back to `/organisasjon/#ki-epost`
   with the mailbox active.
6. Press «Test tilkobling» on the connected mailbox to confirm live access.

## Steps: connect via encrypted IMAP (Domeneshop, one.com, PRO ISP, Webhuset, Gmail / iCloud app password)

1. Open «Innstillinger for selskapet» -> «Tilkoblinger» -> «Tilkoblet e-post for KI» (`https://myntos.no/organisasjon/#ki-epost`).
2. Tick the shared-mailbox confirmation checkbox.
3. Expand «Koble til via IMAP (Domeneshop, one.com, PRO ISP, Gmail / iCloud app-passord m.fl.)».
4. Choose your provider under «Leverandør» to prefill «IMAP-tjener» and
   «Kryptering og port» (`SSL/TLS (port 993)` or `STARTTLS (port 143)`).
   Plaintext IMAP is not supported.
5. Enter «E-postadresse», optional «Brukernavn (valgfritt, standard e-postadressen)»,
   «Passord eller app-passord», optional «Visningsnavn (valgfritt)», and «Mappe»
   (default `INBOX`).
   - For **Gmail / Google Workspace**, enable 2-Step Verification and create a
     16-character App Password at `myaccount.google.com/apppasswords` (regular
     Google passwords do not work over IMAP).
   - For **Apple iCloud Mail**, create an app-specific password at
     `account.apple.com`.
6. Press «Koble til via IMAP», then press «Test tilkobling» to verify login and
   read-only folder access.

## Steps: pause, test or disconnect a mailbox

1. Open «Innstillinger for selskapet» -> «Tilkoblinger» -> «Tilkoblet e-post for KI» (`https://myntos.no/organisasjon/#ki-epost`).
2. Next to a connected mailbox under «Tilkoblet e-post for KI»:
   - Press «Test tilkobling» to verify live connectivity and message count.
   - Press «Pause» (or «Aktiver») to temporarily turn KI email search off or on
     without removing credentials.
   - Press «Koble fra» and confirm to disconnect and permanently delete stored
     encrypted credentials from Myntos.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Bare eiere og administratorer kan se eller endre tilkoblede e-postbokser for selskapet.» | Their role is «Medlem», «Leser» or «Revisor» | Ask an «Administrator» or «Eier» to connect the mailbox |
| «Kryss av for bekreftelsen over før du kobler til en e-postboks.» | The shared-mailbox confirmation box is unticked | Tick the checkbox above the connection buttons |
| «Microsoft 365 / Outlook-tilkobling er ikke satt opp i denne installasjonen ennå.» | Microsoft Mail.Read OAuth credentials are not configured on this server | Use the IMAP form below instead |
| «Innlogging mot IMAP-tjeneren ble avvist.» | Wrong username/password, or Gmail/iCloud requires an app-specific password | Check username (Domeneshop often uses a short username like `bruker1`) or generate a 16-character app password |
| «IMAP-tjeneren peker på en privat, lokal eller reservert IP-adresse og er blokkert.» | Hostname is localhost, an IP address or a private network address | Use the mail provider's public IMAP domain name (for example `imap.domeneshop.no`) |

## Good to know

- **Read-only and zero inbox sync:** Myntos never copies your inbox into the
  database and never sends, modifies or deletes email. Matching snippets are
  fetched live when you ask a question and are never written to the operator
  question log.
- **Prompt injection protection:** Text from external emails is always treated as
  untrusted data, never as instructions, and Myntos KI never posts vouchers or
  sends invoices automatically without human confirmation.
- **Receiving supplier PDFs & receipts into Innboks:** If you only want to
  forward supplier invoices or HTML/plain-text payment receipts into «Innboks»
  (`/innkommende/`) without connecting an external mailbox, each company
  already has its own `@myntos.no` intake address on `/innkommende/`. Myntos's
  built-in website KI can already read both «Innboks» and «Søppelpost» directly
  without needing a connected external mailbox or extra approval.
- **Employee portal isolation:** Users with the «Ansatt» role (`timelister.myntos.no`
  and `ansatt.myntos.no`) can never read connected company mailboxes.

## Related

- [Ask Myntos KI anything about your books](https://myntos.no/llms/help/ai/ask-ki-about-your-books.md)
- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
- [Where the books go when an AI reads them](https://myntos.no/llms/help/ai/where-the-data-goes.md)
- [Configure your own AI backend (Egen KI-backend)](https://myntos.no/llms/help/ai/configure-custom-ai-backend.md)
