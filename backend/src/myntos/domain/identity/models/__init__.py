"""Application accounts, organizations and login sessions.

This is the *application* identity plane (who is logged into Myntos), and it
is deliberately separate from :mod:`myntos.auth.idporten` and
:mod:`myntos.auth.maskinporten`, which answer a different question: who we are
to Skatteetaten. A user signs into Myntos with an email/password, a Google or
Microsoft account, or BankID through a broker; when that same user later
submits an MVA-melding they authenticate *again* with ID-porten, because
Skatteetaten requires a personal ID-porten login for submissions and will never
accept a Myntos session as evidence of anything. Signing in with BankID does
not change that: it is a login to Myntos, bought from a broker, and says
nothing to the state.

Five decisions shape the tables below, and they are the ones that would be
expensive to reverse:

1. **The organization is the tenant, not the company.** :class:`Organization`
   is the Myntos account: it owns the members, and it is what a subscription
   will attach to. :class:`~myntos.domain.ledger.models.Company` is a
   bookkeeping-obligated entity with an orgnr. A regnskapsfører is one
   organization holding many companies; a single AS is one organization holding
   one. Because entitlements resolve on the organization, inviting a colleague
   never multiplies the bill and every company in the organization is covered
   by the same plan.

2. **Password and federated credentials coexist on one user.** The password
   hash lives on :class:`User`; each federated login is a row in
   :class:`UserIdentity`. Someone who signed up with a password can add Google
   later (or drop it again) and keep the same user id, the same memberships
   and the same audit trail. Modelling "login with Google" as a second user
   account would fork the memberships instead. **BankID is the exception**: an
   account with a ``bankid`` row has no password and no other provider, because
   BankID's terms forbid using it to set up or restore a sign-in of our own.
   The row is the whole marker; there is no flag to drift from it. See
   :func:`~myntos.domain.identity.service.is_bankid_account`.

3. **A federated identity is only linked to an existing account when the
   provider asserts a verified email**, or when the person linking it is
   already signed in to that account. Matching on the email address alone is
   an account-takeover primitive; see
   :func:`~myntos.domain.identity.service.sign_in_with_provider`. BankID asserts
   no address at all, so for it the second way is the only one; see
   :func:`~myntos.domain.identity.service.link_provider`.

4. **Sessions are server-side and revocable.** A stateless JWT cannot be
   withdrawn before it expires, which is the wrong default for a system holding
   accounting records: "log me out everywhere" and "lock the account we just
   found compromised" both have to take effect immediately. The cookie carries
   an opaque random token; the database stores only its hash.

5. **Role, provider and intent columns are VARCHAR, not PostgreSQL enums.**
   The lists are expected to change (another provider, another role, and one
   provider has already gone), and changing a native enum means an ``ALTER
   TYPE`` in a migration. The ledger's
   ``account_type``/``party_type`` stay native because those sets are closed by
   accounting rules; these are not.
"""

from __future__ import annotations

from myntos.domain.identity.models.agents import (
    AgentApproval,
    AgentApprovalFile,
    AgentKey,
    AgentToken,
)
from myntos.domain.identity.models.auth_methods import (
    BiometricDevice,
    BiometricLoginChallenge,
    TotpLoginChallenge,
    UserRecoveryCode,
    UserTotp,
)
from myntos.domain.identity.models.enums import (
    EMAIL_LENGTH,
    TOKEN_HASH_LENGTH,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKeyKind,
    AgentKeyScope,
    AgentKeyStop,
    AgentTokenKind,
    BiometricPlatform,
    EmailTokenPurpose,
    FilingType,
    IdentityProvider,
    IntegrationPurpose,
    OAuthIntent,
    OrganizationRole,
    _approval_kind_type,
    _approval_status_type,
    _biometric_platform_type,
    _integration_purpose_type,
    _intent_type,
    _key_kind_type,
    _provider_type,
    _purpose_type,
    _role_type,
    _stop_type,
    _token_kind_type,
)
from myntos.domain.identity.models.organizations import (
    CompanyMembership,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
)
from myntos.domain.identity.models.sessions import (
    GovernmentLoginAttempt,
    IdempotencyRecord,
    OAuthLoginAttempt,
    PendingProviderSignup,
    UserEmailToken,
    UserSession,
)
from myntos.domain.identity.models.users import (
    User,
    UserGovernmentIdentity,
    UserIdentity,
)

__all__ = [
    "EMAIL_LENGTH",
    "TOKEN_HASH_LENGTH",
    "AgentApproval",
    "AgentApprovalFile",
    "AgentApprovalKind",
    "AgentApprovalStatus",
    "AgentKey",
    "AgentKeyKind",
    "AgentKeyScope",
    "AgentKeyStop",
    "AgentToken",
    "AgentTokenKind",
    "BiometricDevice",
    "BiometricLoginChallenge",
    "BiometricPlatform",
    "CompanyMembership",
    "EmailTokenPurpose",
    "FilingType",
    "GovernmentLoginAttempt",
    "IdempotencyRecord",
    "IdentityProvider",
    "IntegrationPurpose",
    "OAuthIntent",
    "OAuthLoginAttempt",
    "Organization",
    "OrganizationInvitation",
    "OrganizationMembership",
    "OrganizationRole",
    "PendingProviderSignup",
    "TotpLoginChallenge",
    "User",
    "UserEmailToken",
    "UserGovernmentIdentity",
    "UserIdentity",
    "UserRecoveryCode",
    "UserSession",
    "UserTotp",
    "_approval_kind_type",
    "_approval_status_type",
    "_biometric_platform_type",
    "_integration_purpose_type",
    "_intent_type",
    "_key_kind_type",
    "_provider_type",
    "_purpose_type",
    "_role_type",
    "_stop_type",
    "_token_kind_type",
]
