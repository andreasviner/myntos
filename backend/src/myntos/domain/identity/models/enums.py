"""Shared constants, StrEnums, and SQLAlchemy VARCHAR-backed Enum column factories."""

from __future__ import annotations

import enum

from sqlalchemy import Enum

# 254 is the longest address RFC 5321 can deliver to; 320 is the conventional
# column width (64-char local part + "@" + 255-char domain) and costs nothing
# in PostgreSQL.
EMAIL_LENGTH = 320

# SHA-256 hex digest: the stored form of every bearer token in this module.
TOKEN_HASH_LENGTH = 64


class OrganizationRole(enum.StrEnum):
    """What a member may do inside one organization.

    Ordered from most to least privileged. The permissions each role carries
    are defined once, in :mod:`myntos.domain.identity.access`, never inferred
    from this ordering at a call site.
    """

    OWNER = "owner"
    ADMIN = "admin"
    # External accountant role sitting cleanly between member and admin: full
    # bookkeeping, payroll, chart-of-accounts, and year-end closing capabilities
    # without organization settings, member management, billing, or deletion.
    REGNSKAPSFORER = "regnskapsforer"
    MEMBER = "member"
    VIEWER = "viewer"
    REVISOR = "revisor"
    # Zero-books employee / time-logger role for timelister.myntos.no and
    # ansatt.myntos.no. Holds strictly self-scoped time, employee portal, and
    # isolated KI/agent permissions, never ledger:read or member:read.
    EMPLOYEE = "ansatt"
    # Zero-books sales & invoicing role restricted to outgoing sales invoices,
    # credit notes, reminders, recurring invoices, quotes/orders, customers, and
    # products (without bank/payment booking, bad-debt write-offs, suppliers,
    # general ledger, payroll, filings, or company settings).
    FAKTURA = "faktura"
    # Zero-books pre-sales role restricted to quotes and order confirmations
    # (/tilbud/), customers (never suppliers), and read-only products. Never
    # holds ledger:read, ledger:write, invoice conversion, or member access.
    TILBUD = "tilbud"


class IdentityProvider(enum.StrEnum):
    """An external login provider.

    "Gmail login" is Google's OpenID Connect: the same provider serves free
    ``@gmail.com`` accounts and Workspace domains, so there is nothing
    gmail-specific to model. The same holds for Microsoft, where one endpoint
    covers personal accounts and Entra ID tenants alike.

    ``bankid`` is Norwegian BankID through an OpenID Connect broker (Idura by
    default; docs/ARCHITECTURE.md, "Federated providers"). Unlike the other two
    it says who a person *is* and nothing about how to reach them: no email
    address comes back, so none of the email-based linking rules can apply to
    it, and the broker's ``sub`` is the only thing stored.

    Adding a member here needs no migration, which is exactly why the column is
    a plain VARCHAR rather than a PostgreSQL enum type (see the module
    docstring). Removing one does need care: a row still holding the old value
    can no longer be read, which is why ``7a3e5c1d9b24`` refuses to run while a
    ``vipps`` row exists rather than deleting it.
    """

    GOOGLE = "google"
    MICROSOFT = "microsoft"
    APPLE = "apple"
    BANKID = "bankid"


class OAuthIntent(enum.StrEnum):
    """What a federated flow was started *for*, decided before the provider is asked.

    The provider's answer is the same identity either way; what to do with it
    depends on which button the person pressed, and that cannot be inferred
    afterwards without guessing.

    - ``login``: sign in to the account this identity is linked to. For a
      provider that asserts an email address, this also creates or links an
      account by that address, as it always has. For one that asserts none
      (BankID), an identity linked to nothing is refused: a login button never
      creates an account.
    - ``signup``: the same, except that an address-less identity linked to
      nothing is held for a few minutes while the person types an email address
      (:mod:`myntos.domain.identity.provider_signup`).
    - ``link``: attach this identity to the account that started the flow,
      which must still be the one signed in when it comes back. For BankID
      this is a switch, not an addition: the account's password and other
      providers go, and the flow starts from ``POST /auth/bankid/link``, which
      asks for the password first, never from a GET.
    """

    LOGIN = "login"
    SIGNUP = "signup"
    LINK = "link"


class BiometricPlatform(enum.StrEnum):
    """Operating system of an enrolled mobile biometric device."""

    IOS = "ios"
    ANDROID = "android"


class EmailTokenPurpose(enum.StrEnum):
    """What a link mailed to an account's own address is for.

    One table holds every kind, and the purpose is part of every lookup, so a
    confirmation link can never be replayed as a password reset or an email
    change. Stored as a VARCHAR guarded by ``ck_user_email_token_purpose_valid``.

    - ``switch_to_password`` is the link a BankID account asks for to move to
      e-mail and password. Not ``reset_password``, though it also sets one:
      a reset is asked for anonymously and must never reach a BankID account,
      and this one is asked for by a signed-in BankID account and also removes
      the BankID. One purpose for both would make "refuse a reset for a BankID
      account" and "accept this link for a BankID account" the same lookup.
    - ``bankid_notice`` is not a link at all. It records that a reset request
      for a BankID account with a confirmed address was answered with "you sign
      in with BankID", so the hourly cap counts those messages like any other.
      The token is minted only because the column requires one; it is never
      sent, and nothing redeems this purpose.
    - ``release_unconfirmed_email`` is the single-use link mailed when an
      anonymous password-reset request hits a BankID account whose email
      address has never been confirmed. Redeeming it moves that BankID account
      onto a synthetic ``@released.invalid`` placeholder so the real owner of
      the inbox can register their own account, without signing the caller in,
      setting a password, or exposing or deleting the BankID account.
    - ``change_email`` is the single-use confirmation link mailed to a user's
      requested ``new_email`` address after they re-confirm their identity (and
      TOTP second factor if enabled). Redeeming it atomically moves
      ``app_user.email`` to ``new_email``, marks the new address verified, and
      revokes all active sessions.
    """

    VERIFY_EMAIL = "verify_email"
    RESET_PASSWORD = "reset_password"  # noqa: S105 - a purpose name, not a password
    SWITCH_TO_PASSWORD = "switch_to_password"  # noqa: S105 - a purpose name, not a password
    BANKID_NOTICE = "bankid_notice"
    RELEASE_UNCONFIRMED_EMAIL = "release_unconfirmed_email"
    CHANGE_EMAIL = "change_email"


class AgentKeyScope(enum.StrEnum):
    """What a key may do, on top of what its person may do.

    Three, because the line that matters to a person is not read against write
    but undoable against final:

    - ``read``: everything a viewer sees. Every key has it.
    - ``write``: what can still be discarded or changed back. A draft invoice,
      a party, a proposal read off a bilag, a bank line matched to a voucher.
    - ``post``: what cannot. Posting or correcting a voucher, issuing an
      invoice or a kreditnota, closing a year, adding to the bilag archive.
      Never given by default (docs/agents-and-api.md rule 6): a posted voucher
      is history, so the person's yes has to come before, not after.

    Which routes need which scope is declared on each route
    (:data:`myntos.api.deps.KEY_READ` and its siblings), and a route that
    declares none cannot be called with a key at all.
    """

    READ = "read"
    WRITE = "write"
    POST = "post"


class AgentKeyStop(enum.StrEnum):
    """Why a key stopped working, as the Tilgang page will say it.

    A VARCHAR like the role and provider columns, so a new reason needs no
    migration. Each is recorded because the page has to tell the person what
    happened and whether it was them, and "revoked" alone answers neither.
    """

    PERSON = "person"
    AGENT = "agent"
    REUSE = "reuse"
    REFUSALS = "refusals"
    ACCESS_OFF = "access_off"
    MEMBER_REMOVED = "member_removed"
    PASSWORD_RESET = "password_reset"  # noqa: S105 - a reason name, not a password
    # An unconfirmed account taken back by a provider that verified the
    # address: whoever signed up before the owner could have made the key.
    RECLAIMED = "reclaimed"
    BANKID = "bankid"
    ACCOUNT_DELETED = "account_deleted"
    COMPANY_CLOSED = "company_closed"
    # An integration key's person is no longer an owner of the books. Only an
    # owner may hold one (docs/agents-and-api.md rule 15), so a role taken
    # away stops it, where an agent key would only lose what the role gave.
    NOT_OWNER = "not_owner"


class AgentKeyKind(enum.StrEnum):
    """Who holds a key: an AI agent or a program, or a server's integration.

    - ``agent``: everything rules 3 to 13 of docs/agents-and-api.md describe.
      A connection key pasted into a chat, exchanged for a rotating chain,
      scopes the person chose, every send waiting for the person.
    - ``integration``: a server's static secret (``myntos_ik_``), made by an
      owner, bound to the IP addresses the owner gave, and able to call the
      routes of one ``purpose`` and nothing else. It sends invoices without
      asking, which no agent key may: the owner's decision of 2026-11-26
      (rule 15). Never pasted into a chat, so it has no exchange and no
      chain, and kept in a server's settings, so it has no yearly expiry.
    """

    AGENT = "agent"
    INTEGRATION = "integration"


class IntegrationPurpose(enum.StrEnum):
    """What an integration key is for, and so which routes it may call.

    One so far. Each route an integration key may call says which purpose it
    belongs to (:data:`myntos.api.deps.INTEGRATION_EXTENSION`), so a new
    purpose is a new word here and on its routes, never a wider old one.
    """

    # Invoicing: parties, drafts, issuing, the PDF and the EHF, the Peppol
    # lookup, the send and its transmission. Never payments or credit notes.
    FAKTURA = "faktura"


class AgentTokenKind(enum.StrEnum):
    ACCESS = "access"
    REFRESH = "refresh"


class AgentApprovalKind(enum.StrEnum):
    """What a person is asked to approve.

    - ``request``: a call a key made that needs a scope it may only ask for.
      It is stored whole and run, as the key, when its person approves it.
    - ``filing``: a key asking its person to file something to the state,
      which no key may ever do (docs/agents-and-api.md rule 5). Nothing is
      stored to run: approving it is the person going to the page that files
      and doing it there with their own ID-porten login.
    """

    REQUEST = "request"
    FILING = "filing"


class AgentApprovalStatus(enum.StrEnum):
    """Where a waiting request has got to, as stored.

    Two more states are derived on read and never stored, like a key's
    ``expired`` (:func:`myntos.domain.identity.approvals.status_of`): a pending
    request past its deadline has ``expired``, and one whose key has stopped is
    ``key_stopped``. Storing them would be one more thing for the clock, and
    for every place that stops a key, to make wrong.
    """

    PENDING = "pending"
    # Claimed by an approval and being run. Set and committed before the run
    # starts, so two presses of «Godkjenn» cannot run one request twice; a row
    # left here means the process died mid-run, and the page says to check.
    RUNNING = "running"
    # Ran, and the route answered 2xx.
    DONE = "done"
    # Ran, and the route refused it. ``result`` holds what it said.
    FAILED = "failed"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


class FilingType(enum.StrEnum):
    """What a key may ask its person to file, on the page where the person files it."""

    MVA_MELDING = "mva_melding"
    # An aksjeselskap's skattemelding and næringsspesifikasjon for one income
    # year. Yearly, so a request for it has no period (``filing_period`` NULL).
    SKATTEMELDING = "skattemelding"


def _biometric_platform_type() -> Enum:
    return Enum(
        BiometricPlatform,
        name="biometric_platform",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


def _role_type() -> Enum:
    # values_callable stores "owner" rather than SQLAlchemy's default of the
    # member *name* ("OWNER"), matching the ledger models. A fresh instance per
    # column keeps two tables from sharing one SchemaType object.
    return Enum(
        OrganizationRole,
        name="organization_role",
        native_enum=False,
        length=32,
        values_callable=lambda e: [member.value for member in e],
    )


def _provider_type() -> Enum:
    return Enum(
        IdentityProvider,
        name="identity_provider",
        native_enum=False,
        length=32,
        values_callable=lambda e: [member.value for member in e],
    )


def _intent_type() -> Enum:
    return Enum(
        OAuthIntent,
        name="oauth_intent",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


def _purpose_type() -> Enum:
    return Enum(
        EmailTokenPurpose,
        name="email_token_purpose",
        native_enum=False,
        length=32,
        values_callable=lambda e: [member.value for member in e],
    )


def _stop_type() -> Enum:
    return Enum(
        AgentKeyStop,
        name="agent_key_stop",
        native_enum=False,
        length=32,
        values_callable=lambda e: [member.value for member in e],
    )


def _key_kind_type() -> Enum:
    return Enum(
        AgentKeyKind,
        name="agent_key_kind",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


def _integration_purpose_type() -> Enum:
    return Enum(
        IntegrationPurpose,
        name="integration_purpose",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


def _token_kind_type() -> Enum:
    return Enum(
        AgentTokenKind,
        name="agent_token_kind",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


def _approval_kind_type() -> Enum:
    return Enum(
        AgentApprovalKind,
        name="agent_approval_kind",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )


def _approval_status_type() -> Enum:
    return Enum(
        AgentApprovalStatus,
        name="agent_approval_status",
        native_enum=False,
        length=16,
        values_callable=lambda e: [member.value for member in e],
    )
