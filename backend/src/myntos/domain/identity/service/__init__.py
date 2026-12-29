"""Account, organization and membership operations.

Everything that reads or writes the identity tables lives here, so the API layer
contains no business rules; it maps HTTP to these functions and their errors.
Sessions are the one exception: they are handled in
:mod:`myntos.auth.sessions`, because a session is a credential rather than a
domain object.

These functions do not commit; the request-scoped session owns the transaction
(:func:`myntos.db.session.get_session`), which is what keeps "create the user,
create their organization, make them its owner" from being able to half-happen.
The single exception is the failed-login counter, which has to survive the
request that failed and says so where it commits.
"""

from __future__ import annotations

from myntos.domain.identity.service.common import (
    FULL_NAME_MAX_LENGTH,
    FULL_NAME_MIN_LENGTH,
    RECENT_LOGIN_WINDOW,
    _unique_slug,
    get_user_by_email,
    is_bankid_account,
    normalise_email,
    revoke_pending_government_attempts,
    revoke_pending_login_challenges,
    revoke_pending_oauth_attempts,
    revoke_pending_oauth_codes,
    revoke_unconfirmed_totp,
    slugify,
    update_full_name,
    validate_email_address,
    validate_full_name,
)
from myntos.domain.identity.service.invitations import (
    InvitationDescription,
    accept_invitation,
    describe_invitation,
    invitation_matches_email,
    invite_member,
    list_invitations,
    resend_invitation,
    revoke_invitation,
)
from myntos.domain.identity.service.organizations import (
    change_member_role,
    count_company_owners,
    create_organization,
    default_organization_name,
    get_company_membership,
    get_membership,
    grant_company_access,
    list_company_members,
    list_memberships,
    remove_member,
    rename_organization,
)
from myntos.domain.identity.service.passwords import (
    authenticate_with_password,
    change_password,
    confirm_identity,
    record_failed_login,
    register_with_password,
)
from myntos.domain.identity.service.providers import (
    ProviderSignIn,
    can_remove_identity,
    government_identity_for,
    link_government_identity,
    link_provider,
    list_identities,
    sign_in_with_linked_identity,
    sign_in_with_provider,
    unlink_provider,
)

__all__ = [
    "FULL_NAME_MAX_LENGTH",
    "FULL_NAME_MIN_LENGTH",
    "RECENT_LOGIN_WINDOW",
    "InvitationDescription",
    "ProviderSignIn",
    "_unique_slug",
    "accept_invitation",
    "authenticate_with_password",
    "can_remove_identity",
    "change_member_role",
    "change_password",
    "confirm_identity",
    "count_company_owners",
    "create_organization",
    "default_organization_name",
    "describe_invitation",
    "get_company_membership",
    "get_membership",
    "get_user_by_email",
    "government_identity_for",
    "grant_company_access",
    "invitation_matches_email",
    "invite_member",
    "is_bankid_account",
    "link_government_identity",
    "link_provider",
    "list_company_members",
    "list_identities",
    "list_invitations",
    "list_memberships",
    "normalise_email",
    "record_failed_login",
    "register_with_password",
    "remove_member",
    "rename_organization",
    "resend_invitation",
    "revoke_invitation",
    "revoke_pending_government_attempts",
    "revoke_pending_login_challenges",
    "revoke_pending_oauth_attempts",
    "revoke_pending_oauth_codes",
    "revoke_unconfirmed_totp",
    "sign_in_with_linked_identity",
    "sign_in_with_provider",
    "slugify",
    "unlink_provider",
    "update_full_name",
    "validate_email_address",
    "validate_full_name",
]
