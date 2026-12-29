"""Every route arrives with the half an agent needs, or the suite fails.

docs/agents-and-api.md rule 2: a feature is not done until every route it adds
is described in the OpenAPI document for a reader who does not know Norwegian
accounting, a skill under ``docs/agents/skills/`` teaches an agent to use it,
and ``llms.txt`` lists that skill. A rule like that lives in a document nobody
opens while building something else, and the feature that forgets it will be
the one built by someone with no reason to think about agents that day. So it
lives here too, where forgetting it is a red test rather than a gap found a
year later by a customer whose agent cannot do what the page can.

The routes are read out of the OpenAPI schema, for the reason
``test_company_boundary.py`` gives: a hand-written list is a list of what
somebody remembered.

This test was written on 2026-10-10, before the keys, ``llms.txt`` or a single
skill existed, and 43 of the 119 routes then had no description. Those routes
stood on the two lists below, and **the lists only shrank**: a route that got
its description or its skill left the list in the same change (a test failed
until it did, so the list could not rot into a set of stale excuses). Emptying
them was step 2 of the build plan in agents-and-api.md, and both have been
empty since 2026-10-21. They stay, empty, so that nobody mistakes their
absence for permission: **a new route never goes on them**. It is described
and taught, or it is put in ``_NOT_FOR_AGENTS`` with the reason no key may
ever call it.
"""

from __future__ import annotations

import ast
import inspect
import re
from functools import cache
from pathlib import Path
from typing import Any

from fastapi.routing import APIRoute, iter_route_contexts

from myntos.api.deps import (
    INTEGRATION_EXTENSION,
    KEY_ALWAYS_APPROVE_EXTENSION,
    KEY_APPROVAL_LABEL_EXTENSION,
    KEY_ID_PORTEN_EXTENSION,
    KEY_ID_PORTEN_PURPOSE_EXTENSION,
    KEY_MOTTAK_MAIL_EXTENSION,
    KEY_POST_LABEL_EXTENSION,
    KEY_POST_WHEN_EXTENSION,
    KEY_PREVIEW_EXTENSION,
    KEY_PSD2_EXTENSION,
    KEY_SCOPE_EXTENSION,
    KEY_SEND_EXTENSION,
)
from myntos.api.errors import error_catalog, error_code, handled_error_bases
from myntos.main import create_app
from myntos.saft.jobs.state import DOCUMENTS_NOT_KEPT

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / "docs" / "agents"
SKILLS_DIR = AGENTS_DIR / "skills"
HELP_DIR = AGENTS_DIR / "help"
LLMS_TXT = AGENTS_DIR / "llms.txt"
SOURCE_DIR = REPO_ROOT / "backend" / "src"
PAGES_DIR = REPO_ROOT / "frontend" / "src" / "pages"
PUBLISHED = "https://myntos.no/llms/"

_METHODS = {"get", "post", "put", "patch", "delete"}

# How a skill names a route: the method and the path exactly as the OpenAPI
# document spells it, parameters and all ("POST /api/v1/companies/{company_id}/
# faktura"). Exact, so that a renamed path parameter is a skill that no longer
# matches rather than a skill that quietly still looks right.
_ROUTE_IN_TEXT = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE) (/api/v1/[^\s`'\")\]?#]+)")

# Agent Skills format: lowercase letters, digits and hyphens, at most 64.
_SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# Patterns for error codes documented in skills: both refusal tables under
# ``## Refusals`` and inline HTTP-status + backticked code references.
_REFUSALS_SECTION = re.compile(r"^##\s+Refusals\b.*?(?=^##\s+|\Z)", re.MULTILINE | re.DOTALL)
_INLINE_STATUS_CODE = re.compile(r"\b(?:202|4\d\d|5\d\d)\s+`([a-z][a-z0-9_]+)`")
_BACKTICK_CODE = re.compile(r"`([a-z][a-z0-9_]+)`")
_ASYNC_STATUS_PREFIX = re.compile(r"`(?:posted|failed)`\s+with\s+")
_DIRECT_JSON_CODE = re.compile(r'"code"\s*:\s*"([a-z][a-z0-9_]+)"')

# Error codes emitted by optional in-process plugins (such as Myntos KI) that
# are documented in public docs/agents/skills/ when core tests run standalone.
_PLUGIN_ERROR_CODES: frozenset[str] = frozenset(
    {
        "analysis_report_not_found",
        "analysis_run_not_found",
        "bank_figures_closed",
        "chart_request",
        "chat_action_already_executed",
        "document_reading_not_found",
        "duplicate_topic",
        "invalid_analysis_period",
        "invalid_search",
        "invalid_topic",
        "ki_chat_document_not_found",
        "ki_chat_thread_not_found",
        "ki_invoice_not_found",
        "ki_model_unavailable",
        "ki_plan_required",
        "ki_turned_off",
        "topic_not_found",
        "unknown_dataset",
    }
)

# Async import job ``error_code`` values stored on SaftImport rows outside HTTP
# exception hierarchies (documented in myntos-tidligere-program).
_ASYNC_JOB_ERROR_CODES: frozenset[str] = frozenset({DOCUMENTS_NOT_KEPT, "review_changed"})

# Why a route is closed to every key. Each has to be rule 5 of
# agents-and-api.md (filing, money, access, deleting the account or a company,
# the token vault) or something as hard. "Agents would not need this" is not a
# reason; developers building their own frontend use the same API.
_SIGN_IN = (
    "A key is not a way into Myntos (agents-and-api.md rule 3): signing in, signing up and "
    "the links mailed for them belong to the person, in a browser."
)
_ACCOUNT = (
    "The person's own account: its sessions, its ways in, deleting it. Managing access and "
    "deleting the account are never a key's (rule 5)."
)
_ACCESS = (
    "Who may open these books, keys included. Managing access is never a key's (rule 5), "
    "and neither is reading who has it."
)
_MONEY = (
    "Where the company is paid. One changed kontonummer and the next invoice pays somebody "
    "else, which is what a stolen key would be used for (rule 5)."
)
_GOVERNMENT = (
    "The person's own ID-porten login: starting it, its callback, the parties Altinn says it "
    "may act for, and claiming a company with it. Logging in is the person's own act, not "
    "something a key can ask for; what is sent with the login (the checks and filings) is "
    "key_send and waits for the person's approval (rule 5)."
)
_ONE_COMPANY = (
    "Above the one company a key belongs to: the account that owns companies is never shown, "
    "and a key sees one set of books (rule 3); GET /api/v1/agent/me names it."
)
_APPROVING = (
    "Approving or declining what a key asked is the person's yes or no (rule 13). A key that "
    "could approve requests would make every key a key that may do everything."
)
_DELETING_A_COMPANY = (
    "Deleting a company, seeing the ones deleted and opening them again. Deleting a company is "
    "never a key's (rule 5): it takes the books out of reach of everybody who keeps them."
)
_COMPANY_SWITCHES = (
    "Carries ki_enabled, whether the company's bilag may reach a model at all, which is the "
    "company's decision about its tools and not one its tools may make (CLAUDE.md rule 5)."
)
_DATA_SHARING = (
    "What the books let Myntos keep for its own use, up to every bilag as it is, not "
    "anonymised: the company's decision about what leaves its books, and not one its tools "
    "may make (docs/data-sharing.md)."
)
_PEPPOL_REGISTRATION = (
    "Registering the company with the Peppol access point and enabling or disabling receiving in "
    "ELMA decides which business invoices go out and arrive in the name of. Moving a company's "
    "Peppol inbox is the company's own act, never one its tools may make (rule 5)."
)
_EMAIL_INBOX_SECURITY = (
    "Enabling or disabling the company's @myntos.no invoice inbox, changing its sender policy, or "
    "approving external senders controls who may feed invoices into the books: an admin security "
    "decision, never one an agent key may make (rule 5)."
)
_INBOUND_EMAIL_WEBHOOK = (
    "Internal server-to-server webhook called exclusively by the Cloudflare Email Worker with an "
    "HMAC-SHA256 deployment secret; never callable by user sessions or agent keys."
)
_ADEMICO_WEBHOOK = (
    "Ademico's server-to-server notice that a Peppol document was delivered or received, for "
    "any company under the deployment. Basic Auth with a deployment secret, and every document "
    "it names is read back from Ademico; never callable by sessions or agent keys."
)
_KI_PURCHASE = (
    "Activating, switching, canceling or paying for a KI plan: monthly subscription billing "
    "and Mollie checkout. A key never commits the company to spend money (rule 5); reading the "
    "plans, weekly quota, and KI invoices is KEY_READ."
)
_MOLLIE_WEBHOOK = (
    "Mollie's server-to-server notice that a payment changed. Carries only a payment id, which "
    "Myntos looks up at Mollie with its own key; never callable by sessions or agent keys."
)
_OPERATOR = (
    "The operator's page: every stranger's feedback in their own words and the server's "
    "failures, which belong to no company. Opened by the operator key alone, never by a "
    "session or a company's key (docs/operator.md)."
)
_DELETE_KI_DATA = (
    "Permanently deletes every stored KI analysis row for a company (summaries, tags, reports, "
    "dismissals and runs): an irreversible owner action on the Analyse page, never for agent keys."
)
_CUSTOM_KI_BACKEND = (
    "Configuring, testing, or removing a company's custom AI backend controls where accounting "
    "prompts and bilag texts are sent for inference and stores encrypted API keys: an admin "
    "privacy and security boundary, never open to agent or integration keys (rule 5)."
)
_KI_MAIL_MANAGEMENT = (
    "Connecting, testing, toggling, or disconnecting read-only company mailboxes for Myntos KI "
    "stores encrypted OAuth tokens or IMAP passwords and defines which external email inboxes KI "
    "may query: an admin privacy and security boundary, never open to agent or integration keys "
    "(rule 5)."
)
_MOTTAK_MAIL_AI = (
    "Browser-session only on-demand KI re-analysis of Mottatt email documents; external agents "
    "read cached suggestions or download attachments through GET .../mottak/epost* once approved "
    "on /godkjenning/."
)

# Routes supplied by optional in-process plugins (such as Myntos KI) that are
# closed to agent keys when that plugin is installed.
_PLUGIN_NOT_FOR_AGENTS: dict[str, str] = {
    "DELETE /api/v1/companies/{company_id}/analyse/ki-data": _DELETE_KI_DATA,
    "POST /api/v1/webhooks/mollie": _MOLLIE_WEBHOOK,
    "PUT /api/v1/companies/{company_id}/ki/abonnement": _KI_PURCHASE,
    "DELETE /api/v1/companies/{company_id}/ki/abonnement": _KI_PURCHASE,
    "GET /api/v1/companies/{company_id}/ki/backend": _CUSTOM_KI_BACKEND,
    "PUT /api/v1/companies/{company_id}/ki/backend": _CUSTOM_KI_BACKEND,
    "POST /api/v1/companies/{company_id}/ki/backend/test": _CUSTOM_KI_BACKEND,
    "DELETE /api/v1/companies/{company_id}/ki/backend": _CUSTOM_KI_BACKEND,
    "GET /api/v1/companies/{company_id}/ki/epost": _KI_MAIL_MANAGEMENT,
    "POST /api/v1/companies/{company_id}/ki/epost/imap": _KI_MAIL_MANAGEMENT,
    "PATCH /api/v1/companies/{company_id}/ki/epost/{mailbox_id}": _KI_MAIL_MANAGEMENT,
    "POST /api/v1/companies/{company_id}/ki/epost/{mailbox_id}/test": _KI_MAIL_MANAGEMENT,
    "DELETE /api/v1/companies/{company_id}/ki/epost/{mailbox_id}": _KI_MAIL_MANAGEMENT,
    "POST /api/v1/companies/{company_id}/ki/epost/microsoft/start": _KI_MAIL_MANAGEMENT,
    "GET /api/v1/epost-tilkobling/microsoft/callback": _KI_MAIL_MANAGEMENT,
    "POST /api/v1/companies/{company_id}/ki/betaling": _KI_PURCHASE,
    "GET /api/v1/companies/{company_id}/ki/betaling/{reference}": _KI_PURCHASE,
    "POST /api/v1/companies/{company_id}/mottak/epost/{mail_id}/analyser": _MOTTAK_MAIL_AI,
    "POST /api/v1/companies/{company_id}/mottak/epost/{mail_id}/analyser/strom": _MOTTAK_MAIL_AI,
    "GET /api/v1/drift/ki-sporsmal": _OPERATOR,
    "PUT /api/v1/drift/ki-sporsmal/{number}/status": _OPERATOR,
    "POST /api/v1/drift/ki-sporsmal/klassifiser": _OPERATOR,
    "GET /api/v1/drift/ki-kjoringer": _OPERATOR,
    "GET /api/v1/drift/ki-kjoringer/{number}": _OPERATOR,
}

# Routes documented in public docs/agents/skills/ (published to myntos.no/llms/)
# that are mounted only when the optional Myntos KI plugin is installed.
_PLUGIN_SKILL_ROUTES: frozenset[str] = frozenset(
    {
        "GET /api/v1/companies/{company_id}/analyse",
        "GET /api/v1/companies/{company_id}/analyse/sok",
        "GET /api/v1/companies/{company_id}/analyse/valg",
        "GET /api/v1/companies/{company_id}/analyse/temaer",
        "POST /api/v1/companies/{company_id}/analyse/temaer",
        "PATCH /api/v1/companies/{company_id}/analyse/temaer/{tema_id}",
        "DELETE /api/v1/companies/{company_id}/analyse/temaer/{tema_id}",
        "GET /api/v1/companies/{company_id}/analyse/verdt-en-titt",
        "GET /api/v1/companies/{company_id}/analyse/dokumenter/{dokument_id}",
        "POST /api/v1/companies/{company_id}/analyse/dokumenter/{dokument_id}/bekreft",
        "POST /api/v1/companies/{company_id}/analyse/lesing",
        "GET /api/v1/companies/{company_id}/analyse/datasett",
        "GET /api/v1/companies/{company_id}/analyse/datasett/{navn}",
        "GET /api/v1/companies/{company_id}/analyse/kjoringer/{run_id}",
        "GET /api/v1/companies/{company_id}/analyse/rapporter",
        "GET /api/v1/companies/{company_id}/analyse/rapporter/{report_id}",
        "POST /api/v1/companies/{company_id}/analyse/funn/angre",
        "POST /api/v1/companies/{company_id}/analyse/funn/avvis",
        "POST /api/v1/companies/{company_id}/analyse/kjoringer",
        "POST /api/v1/companies/{company_id}/analyse/kjoringer/{run_id}/avbryt",
        "DELETE /api/v1/companies/{company_id}/ansatt/ki/samtaler/{thread_id}",
        "GET /api/v1/companies/{company_id}/ansatt/ki/samtaler",
        "GET /api/v1/companies/{company_id}/ansatt/ki/samtaler/{thread_id}",
        "GET /api/v1/companies/{company_id}/ansatt/ki/status",
        "POST /api/v1/companies/{company_id}/ansatt/ki/samtaler",
        "POST /api/v1/companies/{company_id}/ansatt/ki/samtaler/{thread_id}/meldinger",
        "POST /api/v1/companies/{company_id}/ansatt/ki/samtaler/{thread_id}/meldinger/strom",
        "POST /api/v1/companies/{company_id}/ansatt/ki/samtaler/{thread_id}/utfor-forslag",
        "POST /api/v1/companies/{company_id}/ansatt/utlegg/les-kvittering",
        "POST /api/v1/companies/{company_id}/cashflow/forslag",
        "POST /api/v1/companies/{company_id}/cashflow/forslag/strom",
        "POST /api/v1/companies/{company_id}/cashflow/forslag/{reading_id}/svar",
        "POST /api/v1/companies/{company_id}/cashflow/forslag/{reading_id}/svar/strom",
        "POST /api/v1/companies/{company_id}/faktura/forslag",
        "POST /api/v1/companies/{company_id}/faktura/forslag/strom",
        "POST /api/v1/companies/{company_id}/faktura/linjeforslag",
        "POST /api/v1/companies/{company_id}/faktura/linjeforslag/strom",
        "POST /api/v1/companies/{company_id}/faste-fakturaer/forslag",
        "POST /api/v1/companies/{company_id}/bank/ki-forslag",
        "POST /api/v1/companies/{company_id}/faste-fakturaer/forslag/strom",
        "DELETE /api/v1/companies/{company_id}/ki/samtaler/{thread_id}",
        "GET /api/v1/companies/{company_id}/ki",
        "GET /api/v1/companies/{company_id}/ki/fakturaer",
        "GET /api/v1/companies/{company_id}/ki/fakturaer/{invoice_id}/pdf",
        "GET /api/v1/companies/{company_id}/ki/samtaler",
        "GET /api/v1/companies/{company_id}/ki/samtaler/{thread_id}",
        "GET /api/v1/companies/{company_id}/ki/samtaler/{thread_id}/dokumenter/{document_id}/pdf",
        "GET /api/v1/ki/planer",
        "POST /api/v1/companies/{company_id}/ki/les",
        "POST /api/v1/companies/{company_id}/ki/ruter",
        "POST /api/v1/companies/{company_id}/ki/ruter/strom",
        "POST /api/v1/companies/{company_id}/ki/samtaler",
        "POST /api/v1/companies/{company_id}/ki/samtaler/{thread_id}/meldinger",
        "POST /api/v1/companies/{company_id}/ki/samtaler/{thread_id}/meldinger/strom",
        "POST /api/v1/companies/{company_id}/ki/samtaler/{thread_id}/utfor-forslag",
    }
)
_SHAREHOLDER_XML = (
    "Returns unmasked shareholder national IDs (fødselsnummer) in RF-1086-U XML; "
    "restricted to human users with ledger:write and never open to agent keys (docs/gdpr.md)."
)
_AMELDING_XML = (
    "Returns unmasked employee national IDs (fødselsnummer) in A-melding A02 XML; "
    "restricted to human users with ledger:write and never open to agent keys (docs/gdpr.md)."
)
_NAV_SYKMELDING_PDF = (
    "Returns NAV's official sykmelding PDF containing unmasked employee fødselsnummer (fnr) "
    "and sensitive sick-leave details; restricted to human users with ledger:write and never "
    "open to agent keys (docs/gdpr.md)."
)
_EXPORT_ARCHIVES = (
    "Downloads the complete company ZIP archive containing archived statutory filing XMLs "
    "(which may carry unmasked fødselsnummer), Mottatt emails, and bank statements without "
    "passing per-source approval gates; human-only in the browser (docs/gdpr.md, rule 5). "
    "Agents use GET .../saft/fil or GET .../eksport/excel instead."
)
_CALENDAR_FEED_TOKEN = (
    "Creates, revokes or serves a secret unauthenticated iCal subscription URL; "
    "issuing or reading raw subscription tokens stays in the browser and out of AI chats."
)
_OUTBOUND_WEBHOOKS = (
    "Managing outbound webhook endpoints, rotating HMAC signing secrets, testing URLs, and reading "
    "delivery logs controls where company events leave Myntos: an admin security boundary, never "
    "open to agent or integration keys (rule 5)."
)
_ATTESTERING_CONTROLS = (
    "Configuring purchase/expense approval rules and approving or rejecting attestering requests "
    "are human financial controls; an API key must never lower approval thresholds or self-approve "
    "a purchase (rule 5)."
)
_PAYMENT_APPROVAL = (
    "Approving a payment batch for bank remittering (pain.001) moves money out of the company; "
    "human-only four-eyes approval, never callable by API keys (rule 5)."
)
_CUSTOMER_PORTAL = (
    "Unauthenticated customer-facing share link portal addressed by an opaque 256-bit token; "
    "meant for external customers in a browser, never called by company API keys."
)
_AUTOPOST_SWITCH = (
    "Enabling or disabling automatic invoice posting and setting its confidence/amount ceilings "
    "controls whether AI posts vouchers without human review; admin-only in browser (rule 5)."
)
_SECURITY_POLICY = (
    "Enforcing or relaxing a company's mandatory 2FA/passkey policy is an owner security control, "
    "never callable by API keys (rule 5)."
)
_OAUTH_MCP = (
    "OAuth 2.1 client registration, interactive user authorization, PKCE token exchange, and "
    "the Streamable HTTP MCP transport authenticate external clients directly rather than via "
    "a single-company REST agent key."
)
_SANDBOX_MGMT = (
    "Creating, resetting, or deleting developer sandbox companies operates above a single "
    "company's books in the user's browser account (rule 3)."
)
_CLIENT_ERRORS = (
    "Anonymous browser runtime error ingestion from Myntos web frontends; origin-checked "
    "operational telemetry, never callable by company API keys."
)

_ZTL_WEBHOOK = (
    "ZTL Payment V2 server-to-server lifecycle webhook authenticated by HMAC-SHA256 "
    "signature (X-ZTL-Webhook-Signature) and optional bearer token; never callable by "
    "user sessions or company API keys."
)
_OPEN_BANKING_HUMAN = (
    "Live PSD2 company onboarding, consent revocation, and initiating, approving, or "
    "cancelling real bank payments and payroll move money or bind the company legally: "
    "strictly human-only under rule 5, never callable by agent or integration keys."
)
_COMMERCE_CONNECTOR_HUMAN = (
    "Creating, editing, pausing, testing, rotating webhook secrets for, starting OAuth "
    "for, or deleting third-party webshop/payment/POS connectors handles external secrets "
    "and opt-in auto-posting permissions: strictly human-only under rule 5, never callable "
    "by agent or integration keys."
)
_COMMERCE_CONNECTOR_WEBHOOK = (
    "Inbound server-to-server webhook endpoint for connected third-party webshops, payment "
    "providers, and POS systems authenticated per connection via provider/HMAC signatures; "
    "never callable by user sessions or company API keys."
)

# Routes no key may ever call, so no skill teaches them, each with its reason.
# Every route is here or declares a key scope (myntos.api.deps.KEY_READ and its
# siblings): see test_every_route_has_decided_about_keys.
_NOT_FOR_AGENTS: dict[str, str] = {
    "GET /api/v1/companies/{company_id}/eksport/komplett": _EXPORT_ARCHIVES,
    "GET /api/v1/companies/{company_id}/eksport/dump": _EXPORT_ARCHIVES,
    "PUT /api/v1/companies/{company_id}/autopost/innstillinger": _AUTOPOST_SWITCH,
    "PUT /api/v1/companies/{company_id}/sikkerhet/2fa-policy": _SECURITY_POLICY,
    "POST /api/v1/companies/{company_id}/betalinger/remittering/{batch_id}/godkjenn": (
        _PAYMENT_APPROVAL
    ),
    "POST /api/v1/companies/{company_id}/betalinger/remittering/{batch_id}/eksporter-pain001": (
        _PAYMENT_APPROVAL
    ),
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/onboarding": _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/onboarding/avbryt": (
        _OPEN_BANKING_HUMAN
    ),
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/onboarding/utland": (
        _OPEN_BANKING_HUMAN
    ),
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/gebyravtale": _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/abonnement/avslutt": (
        _OPEN_BANKING_HUMAN
    ),
    "DELETE /api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}": (
        _OPEN_BANKING_HUMAN
    ),
    (
        "POST /api/v1/companies/{company_id}/betalinger/bankkobling/"
        "kontoer/{connected_account_id}/registrer-bankkonto"
    ): _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/betalinger": _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/lonn": _OPEN_BANKING_HUMAN,
    (
        "POST /api/v1/companies/{company_id}/betalinger/bankkobling/leverandorfakturaer"
    ): _OPEN_BANKING_HUMAN,
    (
        "POST /api/v1/companies/{company_id}/betalinger/bankkobling/lonnskjoringer/{payroll_run_id}"
    ): _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/mva/{filing_id}": (
        _OPEN_BANKING_HUMAN
    ),
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/skattekrav": _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/betalinger/bankkobling/betalinger/godkjenn": (
        _OPEN_BANKING_HUMAN
    ),
    (
        "POST /api/v1/companies/{company_id}/betalinger/bankkobling/"
        "betalinger/{instruction_id}/oppdater-kurs"
    ): _OPEN_BANKING_HUMAN,
    (
        "POST /api/v1/companies/{company_id}/betalinger/bankkobling/"
        "betalinger/{instruction_id}/avbryt"
    ): _OPEN_BANKING_HUMAN,
    "POST /api/v1/companies/{company_id}/reise/{claim_id}/godkjenn": _PAYMENT_APPROVAL,
    "POST /api/v1/auth/{provider}/link": _SIGN_IN,
    "PUT /api/v1/companies/{company_id}/lonn/ansatte/{employee_id}/bruker": _ACCESS,
    "GET /api/v1/companies/{company_id}/timer/prosjekter/{project_id}/medlemmer": _ACCESS,
    "PUT /api/v1/companies/{company_id}/timer/prosjekter/{project_id}/medlemmer": _ACCESS,
    "GET /api/v1/companies/{company_id}/timer/timelister/team": _ACCESS,
    "GET /api/v1/vis-dokument/{token}": _CUSTOMER_PORTAL,
    "GET /api/v1/vis-dokument/{token}/pdf": _CUSTOMER_PORTAL,
    "GET /api/v1/vis-dokument/{token}/vedlegg/{attachment_id}": _CUSTOMER_PORTAL,
    "POST /api/v1/vis-dokument/{token}/svar": _CUSTOMER_PORTAL,
    "GET /api/v1/account/passkeys": _ACCOUNT,
    "POST /api/v1/account/passkeys/register/begin": _ACCOUNT,
    "POST /api/v1/account/passkeys/register/finish": _ACCOUNT,
    "DELETE /api/v1/account/passkeys/{passkey_id}": _ACCOUNT,
    "POST /api/v1/auth/passkeys/login/begin": _SIGN_IN,
    "POST /api/v1/auth/passkeys/login/finish": _SIGN_IN,
    "GET /.well-known/oauth-protected-resource": _OAUTH_MCP,
    "GET /.well-known/oauth-protected-resource/api/v1/mcp": _OAUTH_MCP,
    "GET /.well-known/oauth-authorization-server": _OAUTH_MCP,
    "GET /.well-known/oauth-authorization-server/api/v1/mcp": _OAUTH_MCP,
    "GET /.well-known/openid-configuration": _OAUTH_MCP,
    "GET /.well-known/openai-apps-challenge": _OAUTH_MCP,
    "GET /authorize": _OAUTH_MCP,
    "POST /api/v1/oauth/register": _OAUTH_MCP,
    "GET /api/v1/oauth/clients": _OAUTH_MCP,
    "POST /api/v1/oauth/clients": _OAUTH_MCP,
    "DELETE /api/v1/oauth/clients/{client_id}": _OAUTH_MCP,
    "GET /api/v1/oauth/authorize/info": _OAUTH_MCP,
    "POST /api/v1/oauth/authorize": _OAUTH_MCP,
    "POST /api/v1/oauth/token": _OAUTH_MCP,
    "GET /api/v1/mcp": _OAUTH_MCP,
    "POST /api/v1/mcp": _OAUTH_MCP,
    "GET /api/v1/sandbox": _SANDBOX_MGMT,
    "POST /api/v1/sandbox": _SANDBOX_MGMT,
    "POST /api/v1/sandbox/{company_id}/nullstill": _SANDBOX_MGMT,
    "DELETE /api/v1/sandbox/{company_id}": _SANDBOX_MGMT,
    "GET /api/v1/account/devices": _ACCOUNT,
    "POST /api/v1/account/devices": _ACCOUNT,
    "DELETE /api/v1/account/devices/{device_id}": _ACCOUNT,
    "POST /api/v1/account/devices/revoke-all": _ACCOUNT,
    "GET /api/v1/account/notifications/preferences": _ACCOUNT,
    "PATCH /api/v1/account/notifications/preferences": _ACCOUNT,
    "GET /api/v1/account/notifications/devices": _ACCOUNT,
    "PUT /api/v1/account/notifications/devices": _ACCOUNT,
    "DELETE /api/v1/account/notifications/devices/{installation_id}": _ACCOUNT,
    "POST /api/v1/account/notifications/test": _ACCOUNT,
    "GET /api/v1/account/notifications/deadline-email/unsubscribe": _ACCOUNT,
    "POST /api/v1/account/notifications/deadline-email/unsubscribe": _ACCOUNT,
    "PUT /api/v1/account/email": _ACCOUNT,
    "PUT /api/v1/account/profile": _ACCOUNT,
    "POST /api/v1/account/email-change/request": _ACCOUNT,
    "GET /api/v1/account/erasure": _ACCOUNT,
    "POST /api/v1/account/erasure": _ACCOUNT,
    "GET /api/v1/account/identities": _ACCOUNT,
    "DELETE /api/v1/account/identities/{provider}": _ACCOUNT,
    "PATCH /api/v1/account/preferences": _ACCOUNT,
    "GET /api/v1/account/sessions": _ACCOUNT,
    "POST /api/v1/account/sessions/revoke-others": _ACCOUNT,
    "DELETE /api/v1/account/sessions/{session_id}": _ACCOUNT,
    "POST /api/v1/account/switch-to-email": _ACCOUNT,
    "GET /api/v1/account/totp": _ACCOUNT,
    "POST /api/v1/account/totp/confirm": _ACCOUNT,
    "POST /api/v1/account/totp/disable": _ACCOUNT,
    "POST /api/v1/account/totp/recovery-codes": _ACCOUNT,
    "POST /api/v1/account/totp/setup": _ACCOUNT,
    "POST /api/v1/auth/apple/callback": _SIGN_IN,
    "POST /api/v1/auth/apple/native": _SIGN_IN,
    "POST /api/v1/auth/bankid/link": _SIGN_IN,
    "POST /api/v1/auth/biometric/challenge": _SIGN_IN,
    "POST /api/v1/auth/biometric/verify": _SIGN_IN,
    "POST /api/v1/auth/email/release": _SIGN_IN,
    "POST /api/v1/auth/email/verification": _SIGN_IN,
    "POST /api/v1/auth/email/verify": _SIGN_IN,
    "POST /api/v1/auth/email-change/confirm": _SIGN_IN,
    "POST /api/v1/auth/invitations/accept": _SIGN_IN,
    "POST /api/v1/auth/invitations/lookup": _SIGN_IN,
    "POST /api/v1/auth/login": _SIGN_IN,
    "POST /api/v1/auth/login/totp": _SIGN_IN,
    "POST /api/v1/auth/logout": _SIGN_IN,
    "GET /api/v1/auth/me": _SIGN_IN,
    "POST /api/v1/auth/mobile/exchange": _SIGN_IN,
    "POST /api/v1/auth/password": _SIGN_IN,
    "POST /api/v1/auth/password/forgot": _SIGN_IN,
    "POST /api/v1/auth/password/reset": _SIGN_IN,
    "POST /api/v1/auth/provider-signup": _SIGN_IN,
    "POST /api/v1/auth/provider-signup/lookup": _SIGN_IN,
    "GET /api/v1/auth/providers": _SIGN_IN,
    "POST /api/v1/auth/register": _SIGN_IN,
    "POST /api/v1/auth/switch-to-email/confirm": _SIGN_IN,
    "GET /api/v1/auth/{provider}/callback": _SIGN_IN,
    "GET /api/v1/auth/{provider}/start": _SIGN_IN,
    "GET /api/v1/companies": _ONE_COMPANY,
    "GET /api/v1/companies/logos": _ONE_COMPANY,
    "POST /api/v1/companies": _ONE_COMPANY,
    "GET /api/v1/klienter": _ONE_COMPANY,
    "GET /api/v1/klienter/api-nokler": _ACCESS,
    "POST /api/v1/klienter/api-nokler/opprett": _ACCESS,
    "POST /api/v1/klienter/api-nokler/stopp": _ACCESS,
    "GET /api/v1/organizations": _ONE_COMPANY,
    "POST /api/v1/organizations": _ONE_COMPANY,
    "GET /api/v1/organizations/{organization_id}": _ONE_COMPANY,
    "PATCH /api/v1/organizations/{organization_id}": _ONE_COMPANY,
    "PATCH /api/v1/companies/{company_id}": _COMPANY_SWITCHES,
    "PUT /api/v1/companies/{company_id}/datadeling": _DATA_SHARING,
    "GET /api/v1/companies/{company_id}/sletting": _DELETING_A_COMPANY,
    "POST /api/v1/companies/{company_id}/sletting": _DELETING_A_COMPANY,
    "GET /api/v1/companies/slettede": _DELETING_A_COMPANY,
    "POST /api/v1/companies/slettede/{company_id}/gjenapne": _DELETING_A_COMPANY,
    "GET /api/v1/companies/{company_id}/agent-keys": _ACCESS,
    "POST /api/v1/companies/{company_id}/agent-keys": _ACCESS,
    "DELETE /api/v1/companies/{company_id}/agent-keys/{key_id}": _ACCESS,
    "PUT /api/v1/companies/{company_id}/agent-keys/{key_id}/psd2": _ACCESS,
    "PUT /api/v1/companies/{company_id}/agent-keys/{key_id}/mottak-epost": _ACCESS,
    "PUT /api/v1/companies/{company_id}/agent-access": _ACCESS,
    "GET /api/v1/companies/{company_id}/integrasjonsnokler": _ACCESS,
    "POST /api/v1/companies/{company_id}/integrasjonsnokler": _ACCESS,
    "DELETE /api/v1/companies/{company_id}/integrasjonsnokler/{key_id}": _ACCESS,
    "GET /api/v1/companies/{company_id}/webhooks": _OUTBOUND_WEBHOOKS,
    "POST /api/v1/companies/{company_id}/webhooks": _OUTBOUND_WEBHOOKS,
    "PATCH /api/v1/companies/{company_id}/webhooks/{webhook_id}": _OUTBOUND_WEBHOOKS,
    "DELETE /api/v1/companies/{company_id}/webhooks/{webhook_id}": _OUTBOUND_WEBHOOKS,
    "POST /api/v1/companies/{company_id}/webhooks/{webhook_id}/roter": _OUTBOUND_WEBHOOKS,
    "POST /api/v1/companies/{company_id}/webhooks/{webhook_id}/test": _OUTBOUND_WEBHOOKS,
    "GET /api/v1/companies/{company_id}/webhooks/{webhook_id}/leveringer": _OUTBOUND_WEBHOOKS,
    (
        "POST /api/v1/companies/{company_id}/webhooks/{webhook_id}"
        "/leveringer/{delivery_id}/send-pa-nytt"
    ): _OUTBOUND_WEBHOOKS,
    "GET /api/v1/companies/{company_id}/members": _ACCESS,
    "PATCH /api/v1/companies/{company_id}/members/{user_id}": _ACCESS,
    "DELETE /api/v1/companies/{company_id}/members/{user_id}": _ACCESS,
    "GET /api/v1/companies/{company_id}/invitations": _ACCESS,
    "POST /api/v1/companies/{company_id}/invitations": _ACCESS,
    "DELETE /api/v1/companies/{company_id}/invitations/{invitation_id}": _ACCESS,
    "POST /api/v1/companies/{company_id}/invitations/{invitation_id}/send-again": _ACCESS,
    "GET /api/v1/companies/{company_id}/register": _ACCESS,
    "POST /api/v1/companies/{company_id}/godkjenninger/{approval_id}/godkjenn": _APPROVING,
    "POST /api/v1/companies/{company_id}/godkjenninger/{approval_id}/avvis": _APPROVING,
    "POST /api/v1/companies/{company_id}/attestering/regler": _ATTESTERING_CONTROLS,
    "PATCH /api/v1/companies/{company_id}/attestering/regler/{attestering_rule_id}": (
        _ATTESTERING_CONTROLS
    ),
    "DELETE /api/v1/companies/{company_id}/attestering/regler/{attestering_rule_id}": (
        _ATTESTERING_CONTROLS
    ),
    (
        "POST /api/v1/companies/{company_id}/attestering/foresporsler/"
        "{attestering_request_id}/godkjenn"
    ): _ATTESTERING_CONTROLS,
    "POST /api/v1/companies/{company_id}/attestering/foresporsler/{attestering_request_id}/avvis": (
        _ATTESTERING_CONTROLS
    ),
    "POST /api/v1/companies/{company_id}/bankkontoer": _MONEY,
    "PATCH /api/v1/companies/{company_id}/bankkontoer/{bank_account_id}": _MONEY,
    "DELETE /api/v1/companies/{company_id}/bankkontoer/{bank_account_id}": _MONEY,
    "POST /api/v1/companies/{company_id}/bekreft": _GOVERNMENT,
    "POST /api/v1/companies/{company_id}/altinn/systembruker": _GOVERNMENT,
    "POST /api/v1/companies/{company_id}/altinn/systembruker/oppdater": _GOVERNMENT,
    "GET /api/v1/companies/{company_id}/aksjonaer/xml": _SHAREHOLDER_XML,
    "GET /api/v1/companies/{company_id}/aksjonaer/innsendinger/{aksjonaer_filing_id}/dokument": (
        _SHAREHOLDER_XML
    ),
    "GET /api/v1/companies/{company_id}/amelding/xml": _AMELDING_XML,
    "GET /api/v1/companies/{company_id}/amelding/innsendinger/{amelding_id}/xml": _AMELDING_XML,
    "GET /api/v1/companies/{company_id}/fravaer/nav/sykmeldinger/{sykmelding_id}/pdf": (
        _NAV_SYKMELDING_PDF
    ),
    "POST /api/v1/companies/{company_id}/frister/kalender": _CALENDAR_FEED_TOKEN,
    "DELETE /api/v1/companies/{company_id}/frister/kalender": _CALENDAR_FEED_TOKEN,
    "GET /api/v1/frister/kalender/{token}.ics": _CALENDAR_FEED_TOKEN,
    "POST /api/v1/companies/{company_id}/peppol": _PEPPOL_REGISTRATION,
    "PUT /api/v1/companies/{company_id}/peppol/mottak": _PEPPOL_REGISTRATION,
    "PUT /api/v1/companies/{company_id}/mottak/epost-innstillinger": _EMAIL_INBOX_SECURITY,
    "GET /api/v1/skatt/altinn/authorized-parties": _GOVERNMENT,
    "GET /api/v1/skatt/altinn/klienter": _GOVERNMENT,
    "GET /api/v1/skatt/idporten/callback": _GOVERNMENT,
    "GET /api/v1/skatt/idporten/mobile/launch": _GOVERNMENT,
    "POST /api/v1/skatt/idporten/mobile/start": _GOVERNMENT,
    "GET /api/v1/skatt/idporten/start": _GOVERNMENT,
    "GET /api/v1/skatt/status": _GOVERNMENT,
    "POST /api/v1/klientfeil": _CLIENT_ERRORS,
    "POST /api/v1/companies/{company_id}/koblinger": _COMMERCE_CONNECTOR_HUMAN,
    "PATCH /api/v1/companies/{company_id}/koblinger/{connection_id}": _COMMERCE_CONNECTOR_HUMAN,
    "DELETE /api/v1/companies/{company_id}/koblinger/{connection_id}": _COMMERCE_CONNECTOR_HUMAN,
    "POST /api/v1/companies/{company_id}/koblinger/{connection_id}/test": (
        _COMMERCE_CONNECTOR_HUMAN
    ),
    "POST /api/v1/companies/{company_id}/koblinger/{connection_id}/roter-webhook": (
        _COMMERCE_CONNECTOR_HUMAN
    ),
    "POST /api/v1/companies/{company_id}/koblinger/oauth/{provider}/start": (
        _COMMERCE_CONNECTOR_HUMAN
    ),
    "GET /api/v1/koblinger/oauth/callback": _COMMERCE_CONNECTOR_HUMAN,
}

# Internal operator (/drift/*) and server-to-server inbound webhook routes that
# are intentionally excluded from the public /api/v1/openapi.json schema. None
# may take a {company_id} or declare a key scope.
_HIDDEN_INTERNAL_ROUTES: dict[str, str] = {
    "POST /api/v1/webhooks/ztl": _ZTL_WEBHOOK,
    "POST /api/v1/webhooks/inbound-email": _INBOUND_EMAIL_WEBHOOK,
    "POST /api/v1/webhooks/ademico": _ADEMICO_WEBHOOK,
    "POST /api/v1/webhooks/koblinger/{public_id}": _COMMERCE_CONNECTOR_WEBHOOK,
    "GET /api/v1/drift/feil": _OPERATOR,
    "PUT /api/v1/drift/feil/{number}/status": _OPERATOR,
    "GET /api/v1/drift/statistikk": _OPERATOR,
    "GET /api/v1/drift/tilbakemeldinger": _OPERATOR,
    "GET /api/v1/drift/tilbakemeldinger/{number}/skjermbilde": _OPERATOR,
    "PUT /api/v1/drift/tilbakemeldinger/{number}/status": _OPERATOR,
    "POST /api/v1/drift/tilbakemeldinger/{number}/epost": _OPERATOR,
    "GET /api/v1/drift/status/hendelser": _OPERATOR,
    "POST /api/v1/drift/status/hendelser": _OPERATOR,
    "PATCH /api/v1/drift/status/hendelser/{incident_id}": _OPERATOR,
    "DELETE /api/v1/drift/status/hendelser/{incident_id}": _OPERATOR,
}


def _active_not_for_agents() -> dict[str, str]:
    """Core refused routes plus any plugin refused routes mounted in this environment."""
    operations = _operations()
    return {
        **_NOT_FOR_AGENTS,
        **{op: reason for op, reason in _PLUGIN_NOT_FOR_AGENTS.items() if op in operations},
    }


# Routes that existed without an OpenAPI description on 2026-10-10. Empty
# since 2026-10-21, when the last nine (signing in, members, invitations, the
# account) were described, and closed: nothing goes back on it.
_UNDESCRIBED_BEFORE_THE_RULE = frozenset[str]()

# Every route that existed on 2026-10-10, when there were no skills. Closed.
_UNTAUGHT_BEFORE_THE_RULE = frozenset[str]()


# --- What there is ---------------------------------------------------------------


@cache
def _schema_operations() -> dict[str, dict[str, Any]]:
    """``"METHOD /path"`` to its OpenAPI operation, for every route."""
    schema = create_app().openapi()
    return {
        f"{method.upper()} {path}": operation
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if method in _METHODS
    }


@cache
def _operations() -> dict[str, str]:
    """``"METHOD /path"`` to its OpenAPI description, for every route."""
    return {
        op: (operation.get("description") or "").strip()
        for op, operation in _schema_operations().items()
    }


@cache
def _key_scopes() -> dict[str, str | None]:
    """``"METHOD /path"`` to what it declares about keys: a scope, "none", or nothing."""
    return {
        op: operation.get(KEY_SCOPE_EXTENSION) for op, operation in _schema_operations().items()
    }


def _routes_named_in(text: str) -> set[str]:
    return {f"{method} {path.rstrip('.,;:')}" for method, path in _ROUTE_IN_TEXT.findall(text)}


def _skill_files() -> list[Path]:
    return sorted(SKILLS_DIR.glob("*/SKILL.md")) if SKILLS_DIR.is_dir() else []


def _frontmatter(text: str) -> dict[str, str]:
    """The ``key: value`` lines between the opening ``---`` pair.

    Deliberately not YAML: the two fields a skill needs are one line each, and
    a parser this small refusing a folded description is a feature, because
    some agents read the frontmatter with something equally naive.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if sep and key.strip() and not key.startswith((" ", "\t")):
            fields[key.strip()] = value.strip()
    return {}


@cache
def _taught() -> frozenset[str]:
    names: set[str] = set()
    for skill in _skill_files():
        names |= _routes_named_in(skill.read_text(encoding="utf-8"))
    return frozenset(names)


# --- Guards on the guard ---------------------------------------------------------


def test_the_schema_is_read() -> None:
    """If the schema ever came back empty, every check below would pass on nothing."""
    assert len(_operations()) > 100


def test_a_route_in_a_skill_is_recognised() -> None:
    """The pattern that finds routes in a skill, against the way skills write them.

    A pattern that silently matched nothing would make every route look
    untaught and every skill look harmless, and the failure would read as a
    missing skill rather than a broken test.
    """
    text = (
        "1. Call `POST /api/v1/companies/{company_id}/faktura` with the lines.\n"
        "2. Then GET /api/v1/companies/{company_id}/faktura/{document_id}/kontroll.\n"
        "Not this: GET /something/else, nor GETTING /api/v1/x."
    )
    assert _routes_named_in(text) == {
        "POST /api/v1/companies/{company_id}/faktura",
        "GET /api/v1/companies/{company_id}/faktura/{document_id}/kontroll",
    }


# --- Rule 1: one API, and it is public -------------------------------------------


def test_no_route_is_hidden_from_the_schema() -> None:
    """Only explicit internal operator and server-to-server webhook routes may omit OpenAPI.

    Any other route left out of the OpenAPI document would be a frontend-only
    surface (rule 1) and would walk past the company-boundary and agent-surface
    checks that read the schema.
    """
    app = create_app()
    schema_ops = _operations()
    hidden_ops: dict[str, APIRoute] = {}
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if not isinstance(route, APIRoute) or route.include_in_schema:
            continue
        for method in sorted(route.methods or ()):
            if method.lower() in _METHODS:
                hidden_ops[f"{method.upper()} {context.path}"] = route

    assert set(hidden_ops) == set(_HIDDEN_INTERNAL_ROUTES), (
        "Unexpected routes hidden from /api/v1/openapi.json. Only internal /drift/* "
        "operator routes and server-to-server inbound webhooks may use include_in_schema=False. "
        f"unexpected={sorted(set(hidden_ops) - set(_HIDDEN_INTERNAL_ROUTES))}, "
        f"missing={sorted(set(_HIDDEN_INTERNAL_ROUTES) - set(hidden_ops))}"
    )
    for op, route in hidden_ops.items():
        assert "{company_id}" not in op, f"Company-scoped route must never be hidden: {op}"
        assert (route.openapi_extra or {}).get(KEY_SCOPE_EXTENSION) is None, (
            f"Hidden internal route must remain closed to agent keys: {op}"
        )
        assert op not in schema_ops, f"Hidden internal route leaked into OpenAPI schema: {op}"


# --- Rule 2: described -----------------------------------------------------------


def test_every_route_has_a_description() -> None:
    """A route's docstring is its OpenAPI description: what agents and developers read.

    Write it for someone who has never kept Norwegian books: what the route
    does, when to call it, what it refuses and why, and the bokmål word the
    user will say for it.
    """
    missing = sorted(
        op
        for op, description in _operations().items()
        if not description and op not in _UNDESCRIBED_BEFORE_THE_RULE
    )
    assert not missing, (
        "These routes have no OpenAPI description (docs/agents-and-api.md rule 2). "
        "Give the route function a docstring. Do not add them to "
        f"_UNDESCRIBED_BEFORE_THE_RULE: that list is closed. {missing}"
    )


def test_the_undescribed_list_only_shrinks() -> None:
    operations = _operations()
    stale = sorted(
        op for op in _UNDESCRIBED_BEFORE_THE_RULE if op not in operations or operations[op]
    )
    assert not stale, (
        "These routes are described now, or gone. Take them off "
        f"_UNDESCRIBED_BEFORE_THE_RULE so the list keeps meaning something: {stale}"
    )


# --- Rule 2: taught --------------------------------------------------------------


def test_every_route_is_taught_or_refused() -> None:
    """A route is named in a skill, or listed as one no key may call, with the reason."""
    refused = _active_not_for_agents()
    untaught = sorted(
        op
        for op in _operations()
        if op not in _taught() and op not in refused and op not in _UNTAUGHT_BEFORE_THE_RULE
    )
    assert not untaught, (
        "No skill in docs/agents/skills/ names these routes (docs/agents-and-api.md "
        "rule 2). Teach them in the feature's SKILL.md, written as `METHOD /path` exactly "
        "as the OpenAPI document spells it; or, if no key may ever call them (rule 5), "
        "add them to _NOT_FOR_AGENTS with the reason. Do not add them to "
        f"_UNTAUGHT_BEFORE_THE_RULE: that list is closed. {untaught}"
    )


def test_the_untaught_list_only_shrinks() -> None:
    operations = _operations()
    refused = _active_not_for_agents()
    stale = sorted(
        op
        for op in _UNTAUGHT_BEFORE_THE_RULE
        if op not in operations or op in _taught() or op in refused
    )
    assert not stale, (
        "These routes are taught or refused now, or gone. Take them off "
        f"_UNTAUGHT_BEFORE_THE_RULE: {stale}"
    )


def test_refused_routes_exist_and_say_why() -> None:
    operations = _operations()
    scopes = _key_scopes()
    for op, reason in _active_not_for_agents().items():
        assert op in operations, f"{op} is in _NOT_FOR_AGENTS but is not a route"
        assert len(reason.split()) >= 4, f"{op} needs a reason, not a label: {reason!r}"
        assert op not in _taught(), (
            f"{op} is refused to every key, yet a skill teaches it. One of them is wrong."
        )
        assert scopes[op] is None, (
            f"{op} is refused to every key here, yet declares {KEY_SCOPE_EXTENSION}: "
            f"{scopes[op]!r}. One of them is wrong."
        )


# --- Rule 5: every route has decided about keys -----------------------------------


def test_every_route_has_decided_about_keys() -> None:
    """Open to keys with a scope, public, or closed with a reason. Never undecided.

    The gate in myntos.api.deps refuses a key on any route that declares no
    scope, so a route nobody thought about is already safe. That is the floor,
    not the decision: a route closed by default is one an agent cannot use for
    no stated reason, and a feature its page can do and its agent cannot is
    half a feature (rule 1). So a new route says which it is.
    """
    scopes = _key_scopes()
    refused = _active_not_for_agents()
    undecided = sorted(op for op, scope in scopes.items() if scope is None and op not in refused)
    assert not undecided, (
        "These routes neither declare a key scope nor say why no key may call them. Put "
        "openapi_extra=KEY_READ, key_write('…'), key_post('…') or KEY_PREVIEW on the route "
        "(myntos.api.deps), or "
        f"NO_KEY_NEEDED if it asks for no credential; or add it to _NOT_FOR_AGENTS with "
        f"the reason: {undecided}"
    )


@cache
def _api_function_references() -> dict[tuple[str, str], frozenset[str]]:
    """Map ``(module, function_name)`` to every identifier referenced in its body."""
    refs_by_func: dict[tuple[str, str], frozenset[str]] = {}
    api_dir = SOURCE_DIR / "myntos" / "api"
    for path in api_dir.rglob("*.py"):
        rel = path.relative_to(SOURCE_DIR).with_suffix("")
        mod = ".".join(rel.parts).removesuffix(".__init__")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            refs: set[str] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name):
                    refs.add(sub.id)
                elif isinstance(sub, ast.Attribute):
                    refs.add(sub.attr)
            refs_by_func[(mod, node.name)] = frozenset(refs)
    return refs_by_func


@cache
def _government_login_symbol_names() -> frozenset[str]:
    """Transitive closure of API helper names that invoke ``government_login_for``."""
    refs_by_func = _api_function_references()
    tainted: set[str] = {"government_login_for"}
    changed = True
    while changed:
        changed = False
        for (_mod, fname), refs in refs_by_func.items():
            if fname not in tainted and (refs & tainted):
                tainted.add(fname)
                changed = True
    return frozenset(tainted)


def _endpoint_uses_government_login(route: APIRoute) -> bool:
    """Whether ``route.endpoint`` invokes ``government_login_for`` directly or via a helper."""
    refs = _api_function_references().get(
        (route.endpoint.__module__, route.endpoint.__name__), frozenset()
    )
    if refs & _government_login_symbol_names():
        return True
    return "government_login_for(" in inspect.getsource(route.endpoint)


def test_what_goes_as_the_person_waits_for_the_person() -> None:
    """A route that spends the person's ID-porten login is a send, or closed to keys.

    Whatever goes to Skatteetaten or Altinn as the person waits for their yes
    every time (rule 5, key_send), so a route that opens their login and
    declares KEY_READ or key_post would let a key act as them on its own.
    Walks both direct ``government_login_for`` calls and API helper wrappers
    (such as ``_call_government_login_for`` and ``_resolve_read_or_validate_auth``),
    and enforces that every ``id_porten=True`` send also names its required
    ``id_porten_purpose``.
    """
    # FastAPI mounts an included router lazily, so `app.routes` holds the
    # routers rather than their routes, and a plain walk of it found nothing and
    # passed. The route contexts are what the app actually serves.
    routes = [
        (context.path, context.original_route)
        for context in iter_route_contexts(create_app().routes)
        if isinstance(context.original_route, APIRoute)
    ]
    assert len(routes) > 100, "the walk no longer finds the routes; this test would pass on none"
    id_porten_routes = [
        (path, route) for path, route in routes if _endpoint_uses_government_login(route)
    ]
    assert len(id_porten_routes) >= 10, (
        "unexpectedly few routes using government_login_for; check AST helper discovery"
    )
    loose = sorted(
        f"{method} {path}"
        for path, route in id_porten_routes
        if (extra := route.openapi_extra or {}).get(KEY_SCOPE_EXTENSION) is not None
        and not (
            extra.get(KEY_SEND_EXTENSION)
            and extra.get(KEY_ID_PORTEN_EXTENSION)
            and str(extra.get(KEY_ID_PORTEN_PURPOSE_EXTENSION) or "").strip()
        )
        for method in sorted(route.methods or ())
    )
    assert not loose, (
        "These routes send with the person's ID-porten login but a key could call them "
        "without purpose-checked personal approval. Declare them "
        f"key_send('…', id_porten=True, id_porten_purpose='…'): {loose}"
    )
    missing_purpose = sorted(
        op
        for op, operation in _schema_operations().items()
        if operation.get(KEY_ID_PORTEN_EXTENSION) is True
        and not str(operation.get(KEY_ID_PORTEN_PURPOSE_EXTENSION) or "").strip()
    )
    assert not missing_purpose, (
        f"These id_porten=True routes omit x-myntos-key-id-porten-purpose: {missing_purpose}"
    )


def test_no_id_porten_route_is_open_to_integrations() -> None:
    """A server's integration key never acts with somebody's ID-porten login (rule 15).

    It sends without asking, which the owner allowed for invoices on Peppol
    and for nothing that goes to the state as a person. The gate refuses such
    a route even if it declared the purpose; this keeps the declaration from
    being made at all. Both ways of seeing it: the extension, and any direct or
    helper-wrapped call that opens the login.
    """
    routes = [
        (context.path, context.original_route)
        for context in iter_route_contexts(create_app().routes)
        if isinstance(context.original_route, APIRoute)
    ]
    assert len(routes) > 100, "the walk no longer finds the routes; this test would pass on none"
    open_to_integrations = [
        (path, route)
        for path, route in routes
        if (route.openapi_extra or {}).get(INTEGRATION_EXTENSION)
    ]
    assert open_to_integrations, "no route declares a purpose; this test would pass on none"
    wrong = sorted(
        f"{method} {path}"
        for path, route in open_to_integrations
        if (route.openapi_extra or {}).get(KEY_ID_PORTEN_EXTENSION)
        or _endpoint_uses_government_login(route)
        for method in sorted(route.methods or ())
    )
    assert not wrong, f"These go with a person's ID-porten login and must not be: {wrong}"


def test_a_skill_teaches_only_what_a_key_can_call() -> None:
    """A skill that teaches a route a key is refused on sends every agent into a 403."""
    scopes = _key_scopes()
    closed = sorted(op for op in _taught() if op in scopes and scopes[op] is None)
    assert not closed, f"Skills teach routes no key may call: {closed}"


# --- The skills and the front door -----------------------------------------------


def _skill_problems(skill: Path) -> list[str]:
    text = skill.read_text(encoding="utf-8")
    fields = _frontmatter(text)
    folder = skill.parent.name
    problems = []
    if fields.get("name") != folder:
        problems.append(f"frontmatter name must be {folder!r}")
    if not _SKILL_NAME.match(folder) or len(folder) > 64:
        problems.append("the folder is not a skill name (lowercase, digits, hyphens, <= 64)")
    if not 20 <= len(fields.get("description", "")) <= 1024:
        problems.append("the description must say what it does and when to use it")
    named = _routes_named_in(text)
    if not named:
        problems.append("it names no route, so it teaches nothing this test can see")
    known = set(_operations()) | _PLUGIN_SKILL_ROUTES
    unknown = sorted(named - known)
    if unknown:
        problems.append(f"it names routes that do not exist: {unknown}")
    return problems


@cache
def _live_error_codes() -> frozenset[str]:
    """Every machine-readable error ``code`` the backend can emit.

    Walks both :func:`error_catalog` (all entries in ``_STATUS_BY_ERROR`` plus
    transport codes) and every loaded subclass of :func:`handled_error_bases`
    (subclasses inheriting status via MRO still emit their own ``error_code``).
    Calling ``_schema_operations()`` first guarantees all routers and domain
    error modules are imported.
    """
    _schema_operations()
    codes = {code for code, _, _ in error_catalog()}

    def _walk(cls: type[Exception]) -> None:
        codes.add(error_code(cls))
        for sub in cls.__subclasses__():
            _walk(sub)

    for base in handled_error_bases():
        _walk(base)
    # Include direct JSONResponse refusal codes (such as ``saft_not_exportable``)
    # returned by route handlers that attach structured ``findings`` payloads.
    for path in (SOURCE_DIR / "myntos" / "api" / "v1").rglob("*.py"):
        codes.update(_DIRECT_JSON_CODE.findall(path.read_text(encoding="utf-8")))
    return frozenset(codes) | _ASYNC_JOB_ERROR_CODES | _PLUGIN_ERROR_CODES


def _error_codes_named_in(text: str) -> set[str]:
    """Extract API error codes referenced in a skill's Refusals tables or status pairs."""
    codes: set[str] = set(_INLINE_STATUS_CODE.findall(text))
    for match in _REFUSALS_SECTION.finditer(text):
        in_refusal_table = False
        header_seen = False
        for raw_line in match.group(0).splitlines():
            line = raw_line.strip()
            if not line.startswith("|"):
                in_refusal_table = False
                header_seen = False
                continue
            cols = [cell.strip() for cell in line.strip("|").split("|")]
            if not cols:
                continue
            first = cols[0]
            if not header_seen:
                header_seen = True
                lower_h = first.lower()
                in_refusal_table = "code" in lower_h or "status" in lower_h
                continue
            if first.startswith("---"):
                continue
            if not in_refusal_table:
                continue
            lower_cell = first.lower()
            if "(finding" in lower_cell or "no code" in lower_cell or "no `code`" in lower_cell:
                continue
            if "`detail`" in lower_cell and "list" in lower_cell:
                continue
            cleaned = _ASYNC_STATUS_PREFIX.sub("", first)
            codes.update(_BACKTICK_CODE.findall(cleaned))
    return codes


def test_error_codes_in_a_skill_are_recognised() -> None:
    """Guard on the error-code extractor so silent non-matching cannot hide broken skills."""
    sample = (
        "Returns 409 `closed_financial_year` when closed.\n\n"
        "## Refusals, and what to do about each\n\n"
        "| Status and code | Means | Do |\n"
        "| --- | --- | --- |\n"
        "| 404 `connection_not_found` / `voucher_not_found` | Missing | Retry |\n"
        "| `posted` with `documents_not_kept` | Partial | Retry |\n"
        "| `ingen_satser` (finding) | Domain finding | Wait |\n"
        "| 422 with a `detail` list | Pydantic | Fix |\n\n"
        "A blocking `violations` entry:\n\n"
        "| `field` | Fix |\n"
        "| --- | --- |\n"
        "| `buyer_name` | Fill in |\n"
    )
    assert _error_codes_named_in(sample) == {
        "closed_financial_year",
        "connection_not_found",
        "voucher_not_found",
        "documents_not_kept",
    }


def test_every_error_code_documented_in_skills_exists() -> None:
    """Every error code taught in a skill must match the live backend error catalogue.

    A skill that tells an agent to branch on a nonexistent code (for example
    ``connector_not_found`` instead of ``connection_not_found``, or
    ``financial_year_closed`` instead of ``closed_financial_year``) makes every
    agent miss the refusal and mishandle recovery.
    """
    known = _live_error_codes()
    assert len(known) > 300, "live error catalogue unexpectedly small; check discovery"
    unknown_by_skill: dict[str, list[str]] = {}
    for skill in _skill_files():
        referenced = _error_codes_named_in(skill.read_text(encoding="utf-8"))
        unknown = sorted(referenced - known)
        if unknown:
            unknown_by_skill[str(skill.relative_to(REPO_ROOT))] = unknown
    assert not unknown_by_skill, (
        "Skills document error codes that do not exist in the live backend error catalogue "
        f"(backend/src/myntos/api/errors/): {unknown_by_skill}"
    )


def test_every_skill_is_well_formed() -> None:
    """The Agent Skills frontmatter, so Claude installs it and other models can read it.

    One test over every skill rather than one per skill, because a parametrize
    over an empty folder reports a skip, and a skip in a suite that is
    otherwise all green is the kind of noise people learn to read past.
    """
    problems = {
        str(skill.relative_to(REPO_ROOT)): found
        for skill in _skill_files()
        if (found := _skill_problems(skill))
    }
    assert not problems, problems


def test_llms_txt_lists_every_skill() -> None:
    """Rule 12: ``llms.txt`` is where an agent starts; a skill it does not list is never found."""
    skills = [path.parent.name for path in _skill_files()]
    assert skills, f"No skill files found under {SKILLS_DIR.relative_to(REPO_ROOT)}"
    assert LLMS_TXT.is_file(), f"There are skills but no {LLMS_TXT.relative_to(REPO_ROOT)}"
    index = LLMS_TXT.read_text(encoding="utf-8")
    unlisted = [name for name in skills if f"{PUBLISHED}skills/{name}.md" not in index]
    assert not unlisted, (
        f"llms.txt does not link these skills as {PUBLISHED}skills/<name>.md: {unlisted}"
    )


# --- Rule 13: a request that waits says what it asks ------------------------------


def test_every_writing_route_says_what_it_asks() -> None:
    """A key that may only ask to write has each request shown to its person, in bokmål.

    The label is the end of the sentence «Claude vil …» on /godkjenning/, and a
    request the person cannot read is one they approve blind or decline for no
    reason. So a route that writes declares one (``key_write("…")``,
    ``key_post("…")``), or says it stores nothing (``KEY_PREVIEW``) and so has
    nothing to approve.
    """
    unlabelled = sorted(
        op
        for op, operation in _schema_operations().items()
        if operation.get(KEY_SCOPE_EXTENSION) in {"write", "post"}
        and not operation.get(KEY_PREVIEW_EXTENSION)
        and not str(operation.get(KEY_APPROVAL_LABEL_EXTENSION) or "").strip()
    )
    assert not unlabelled, (
        "These routes write but do not say, in bokmål, what a person is asked to approve "
        "when a key's request to them waits (docs/agents-and-api.md rule 13). Declare them "
        f"with key_write('…') or key_post('…') from myntos.api.deps: {unlabelled}"
    )


def test_every_psd2_route_says_what_it_asks() -> None:
    """Every PSD2 bank-data route waiting on /godkjenning/ must carry a bokmål approval label."""
    unlabelled = sorted(
        op
        for op, operation in _schema_operations().items()
        if operation.get(KEY_PSD2_EXTENSION) is True
        and not str(operation.get(KEY_APPROVAL_LABEL_EXTENSION) or "").strip()
    )
    assert not unlabelled, (
        "These PSD2 routes hold for human approval on /godkjenning/ but have no bokmål label. "
        f"Declare them with key_psd2_read('…') or psd2=True on key_write/key_post/key_send: "
        f"{unlabelled}"
    )


def test_every_mottak_mail_route_says_what_it_asks() -> None:
    """Every Mottatt email-read route waiting on /godkjenning/ must carry a bokmål label."""
    unlabelled = sorted(
        op
        for op, operation in _schema_operations().items()
        if operation.get(KEY_MOTTAK_MAIL_EXTENSION) is True
        and not str(operation.get(KEY_APPROVAL_LABEL_EXTENSION) or "").strip()
    )
    assert not unlabelled, (
        "These Mottatt email-read routes hold for human approval on /godkjenning/ but have no "
        f"bokmål label. Declare them with key_mottak_mail_read('…'): {unlabelled}"
    )


def test_every_conditional_post_route_says_what_it_asks() -> None:
    """Every ``key_write(..., post_when_*)`` route must carry a bokmål posting approval label."""
    unlabelled = sorted(
        op
        for op, operation in _schema_operations().items()
        if operation.get(KEY_POST_WHEN_EXTENSION)
        and not str(operation.get(KEY_POST_LABEL_EXTENSION) or "").strip()
    )
    assert not unlabelled, (
        f"These routes escalate from write to post conditionally but omit post_label: {unlabelled}"
    )


def test_every_always_approve_and_send_route_carries_label_and_is_not_preview() -> None:
    """Held ``key_send`` and ``always_approve=True`` routes must carry a label and never preview."""
    ops = _schema_operations()
    bad_send = sorted(
        op
        for op, operation in ops.items()
        if operation.get(KEY_SEND_EXTENSION) is True
        and (
            operation.get(KEY_SCOPE_EXTENSION) != "post"
            or operation.get(KEY_PREVIEW_EXTENSION) is True
            or not str(operation.get(KEY_APPROVAL_LABEL_EXTENSION) or "").strip()
        )
    )
    assert not bad_send, (
        f"Malformed key_send declarations (must be post, non-preview, labelled): {bad_send}"
    )
    bad_always = sorted(
        op
        for op, operation in ops.items()
        if operation.get(KEY_ALWAYS_APPROVE_EXTENSION) is True
        and (
            operation.get(KEY_PREVIEW_EXTENSION) is True
            or not str(operation.get(KEY_APPROVAL_LABEL_EXTENSION) or "").strip()
        )
    )
    assert not bad_always, (
        f"Malformed always_approve declarations (must be non-preview and labelled): {bad_always}"
    )


# --- Rule 14: every page has its help ---------------------------------------------

# Pages no help article explains, each with the reason. A page a person uses
# to keep the books is never here: an AI asked how to do something on it has
# to find the answer (docs/agents/README.md, the help half).
_PAGES_WITHOUT_HELP: dict[str, str] = {
    "/404/": "The answer to an address that does not exist; nothing to do there.",
    "/about/": "About the company behind Myntos; nothing to do there.",
    "/ansvar/": "The disclaimer, read rather than used.",
    "/bankpriser/": "A public price comparison of Norwegian banks, read rather than used.",
    "/betalte-tillegg/": (
        "Public breakdown of optional paid add-ons and free alternatives; read rather than used."
    ),
    "/drift/": (
        "The operator's page (docs/operator.md), opened by the deployment's operator key. "
        "Nobody keeping books uses it, and its workflow is in docs/operator.md."
    ),
    "/funksjoner/": "The public feature list, which describes what the help explains.",
    "/gratis-regnskapsprogram/": (
        "Public overview of free accounting programs in Norway, read rather than used."
    ),
    "/kalkulator/": (
        "Public interactive Norwegian accounting calculators (VAT, AGA, mileage, "
        "salary vs. dividend, hourly rate), used without a company account."
    ),
    "/ordbok/": (
        "Public Norwegian accounting glossary index, read rather than used; interactive "
        "account lookup is covered by Kontohjelp."
    ),
    "/priser/": "The public price list; nothing to do there.",
    "/regnskapsprogram/": (
        "Public overview of Myntos by Norwegian company type (AS, ENK, holding), "
        "read rather than used."
    ),
    "/sammenlign/": "Myntos compared with other programs, read rather than used.",
    "/personvern/": "The privacy statement, read rather than used.",
    "/vilkar/": "The terms, read rather than used.",
}

_HELP_FIELDS = ("title", "description", "pages")


def _site_pages() -> set[str]:
    """Every page the frontend builds, as its path on the site, dynamic ones left out."""
    pages: set[str] = set()
    for page in PAGES_DIR.rglob("*.astro"):
        relative = page.relative_to(PAGES_DIR).with_suffix("")
        if any(part.startswith("[") for part in relative.parts):
            continue
        parts = [part for part in relative.parts if part != "index"]
        pages.add("/" + "".join(f"{part}/" for part in parts))
    return pages


def _help_files() -> list[Path]:
    return sorted(HELP_DIR.glob("*/*.md")) if HELP_DIR.is_dir() else []


def _help_problems(article: Path) -> list[str]:
    text = article.read_text(encoding="utf-8")
    fields = _frontmatter(text)
    problems = [
        f"no {field}: in the frontmatter" for field in _HELP_FIELDS if not fields.get(field)
    ]
    if not 20 <= len(fields.get("description", "")) <= 1024:
        problems.append("the description must say what it answers and when to use it")
    if not _SKILL_NAME.match(article.stem) or not _SKILL_NAME.match(article.parent.name):
        problems.append("the area and the file are lowercase words joined by hyphens")
    unknown_pages = sorted(set(fields.get("pages", "").split()) - _site_pages())
    if unknown_pages:
        problems.append(f"it names pages the site does not have: {unknown_pages}")
    skill = fields.get("skill")
    if skill and not (SKILLS_DIR / skill / "SKILL.md").is_file():
        problems.append(f"it names a skill that does not exist: {skill}")
    return problems


def test_every_help_article_is_well_formed() -> None:
    problems = {
        str(article.relative_to(REPO_ROOT)): found
        for article in _help_files()
        if (found := _help_problems(article))
    }
    assert not problems, problems


def test_every_page_has_a_help_article() -> None:
    """A page of the app with no article is a page an AI cannot help anybody use.

    Add an article under docs/agents/help/<area>/ whose ``pages:`` names the
    page, and list it in llms.txt. Only public pages with nothing to do on them,
    and the operator's own page, may stand on ``_PAGES_WITHOUT_HELP``, with the
    reason.
    """
    explained: set[str] = set()
    for article in _help_files():
        explained |= set(_frontmatter(article.read_text(encoding="utf-8")).get("pages", "").split())
    missing = sorted(_site_pages() - explained - set(_PAGES_WITHOUT_HELP))
    assert not missing, (
        "No help article in docs/agents/help/ explains these pages (docs/agents-and-api.md "
        f"rule 14, docs/agents/README.md): {missing}"
    )
    stale = sorted(set(_PAGES_WITHOUT_HELP) - _site_pages())
    assert not stale, f"_PAGES_WITHOUT_HELP names pages that are gone: {stale}"


def test_llms_txt_lists_every_help_article() -> None:
    help_files = _help_files()
    assert help_files, f"No help articles found under {HELP_DIR.relative_to(REPO_ROOT)}"
    index = LLMS_TXT.read_text(encoding="utf-8")
    unlisted = [
        str(article.relative_to(HELP_DIR))
        for article in help_files
        if f"{PUBLISHED}help/{article.parent.name}/{article.name}" not in index
    ]
    assert not unlisted, f"llms.txt does not link these help articles: {unlisted}"


def test_every_link_into_the_published_docs_points_at_a_file() -> None:
    """A link in llms.txt, a skill or an article to a file that is not there is a dead end.

    The AI following it fetched this file from somewhere else and has nothing
    to go on but the link.
    """
    pattern = re.compile(re.escape(PUBLISHED) + r"(skills|help)/([a-z0-9/-]+)\.md")
    sources = [LLMS_TXT, *_skill_files(), *_help_files()]
    dead: dict[str, list[str]] = {}
    for source in sources:
        for half, name in pattern.findall(source.read_text(encoding="utf-8")):
            target = SKILLS_DIR / name / "SKILL.md" if half == "skills" else HELP_DIR / f"{name}.md"
            if not target.is_file():
                dead.setdefault(str(source.relative_to(REPO_ROOT)), []).append(f"{half}/{name}")
    assert not dead, dead
