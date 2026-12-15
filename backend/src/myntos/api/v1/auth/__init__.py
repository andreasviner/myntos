"""Sign-up, sign-in and sign-out.

Several ways in, one account model behind them: an email/password pair, a
Google or Microsoft account, or BankID through a broker. Every way ends with a
session cookie and a membership in at least one organization: signing up
creates one, and an invitation link joins an existing one.

This is Myntos' own login. It says nothing to Skatteetaten: submitting an
MVA-melding still requires a separate ID-porten login by a real person
(:mod:`myntos.auth.idporten`), and that holds for a BankID sign-in too, which is
bought from a broker and is not ID-porten. ID-porten itself is never a way in
here: Digdir's terms do not allow it as a private service's own login.

An account that signs in with BankID signs in with nothing else, because
BankID's terms forbid using a BankID login to set up or restore a sign-in of our
own (docs/integrations/bankid.md). That is why the BankID link starts with a
POST that asks for the password, why a reset request for a BankID account gets
a notice instead of a link, and why leaving BankID goes through a mailed link
(:func:`confirm_switch_to_email`).
"""

from __future__ import annotations

from fastapi import APIRouter

from . import email_invitations, mobile, oidc_callback, oidc_start, session_routes
from .email_invitations import (
    accept_invitation,
    confirm_switch_to_email,
    forgot_password,
    lookup_invitation,
    release_unconfirmed_email,
    reset_password,
    send_verification,
    verify_email,
)
from .helpers import (
    _APPLE_NATIVE_REPLAY_LIFETIME,
    _APPLE_NATIVE_REPLAY_NONCE,
    _FAILURE_PAGE,
    _MOBILE_EXCHANGE_LIFETIME,
    _MOBILE_EXCHANGE_NONCE,
    _MOBILE_OAUTH_PROVIDERS,
    _MOBILE_REDIRECT_PREFIX,
    _PKCE_PATTERN,
    OAUTH_ATTEMPT_LIFETIME,
    AppleVerifier,
    AppleWebClient,
    BankidClient,
    ProviderClient,
    _apple_verifier,
    _apple_web_client,
    _bankid_client,
    _client_for,
    _extract_mobile_challenge,
    _failed,
    _frontend_link,
    _frontend_url,
    _membership_response,
    _mobile_failed,
    _pkce_s256,
    _resolve_provider,
    _safe_redirect_path,
    _send_quietly,
    _session_response,
    _sign_in,
    _trusted_redirect_origins,
    _user_response,
    _verification_message,
    build_user_response,
    logger,
    verification_message,
)
from .mobile import exchange_mobile_oauth, login_apple_native
from .oidc_callback import (
    _complete_provider_callback,
    _finish_link,
    _unlinked,
    apple_form_post_callback,
    provider_callback,
)
from .oidc_start import (
    _begin,
    complete_provider_signup,
    lookup_provider_signup,
    provider_start,
    start_bankid_link,
    start_provider_link,
)
from .schemas import (
    AcceptInvitationRequest,
    AppleNativeLoginRequest,
    AuthorizationUrlResponse,
    BankidLinkRequest,
    BiometricChallengeRequest,
    BiometricChallengeResponse,
    BiometricVerifyRequest,
    ChangePasswordRequest,
    CompleteProviderSignupRequest,
    EmailTokenRequest,
    ForgotPasswordRequest,
    InvitationLookupResponse,
    LoginRequest,
    MailSentResponse,
    MembershipResponse,
    MobileOAuthExchangeRequest,
    ProviderResponse,
    ProviderSignupLookupResponse,
    ProvidersResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SessionResponse,
    TotpChallengeResponse,
    TotpLoginRequest,
    UserResponse,
)
from .session_routes import (
    biometric_challenge,
    biometric_verify,
    change_password,
    login,
    login_totp,
    logout,
    me,
    providers,
    register,
)

router = APIRouter(prefix="/auth")
router.include_router(session_routes.router)
router.include_router(email_invitations.router)
router.include_router(oidc_start.router)
router.include_router(oidc_callback.router)
router.include_router(mobile.router)

__all__ = [
    "OAUTH_ATTEMPT_LIFETIME",
    "_APPLE_NATIVE_REPLAY_LIFETIME",
    "_APPLE_NATIVE_REPLAY_NONCE",
    "_FAILURE_PAGE",
    "_MOBILE_EXCHANGE_LIFETIME",
    "_MOBILE_EXCHANGE_NONCE",
    "_MOBILE_OAUTH_PROVIDERS",
    "_MOBILE_REDIRECT_PREFIX",
    "_PKCE_PATTERN",
    "AcceptInvitationRequest",
    "AppleNativeLoginRequest",
    "AppleVerifier",
    "AppleWebClient",
    "AuthorizationUrlResponse",
    "BankidClient",
    "BankidLinkRequest",
    "BiometricChallengeRequest",
    "BiometricChallengeResponse",
    "BiometricVerifyRequest",
    "ChangePasswordRequest",
    "CompleteProviderSignupRequest",
    "EmailTokenRequest",
    "ForgotPasswordRequest",
    "InvitationLookupResponse",
    "LoginRequest",
    "MailSentResponse",
    "MembershipResponse",
    "MobileOAuthExchangeRequest",
    "ProviderClient",
    "ProviderResponse",
    "ProviderSignupLookupResponse",
    "ProvidersResponse",
    "RegisterRequest",
    "ResetPasswordRequest",
    "SessionResponse",
    "TotpChallengeResponse",
    "TotpLoginRequest",
    "UserResponse",
    "_apple_verifier",
    "_apple_web_client",
    "_bankid_client",
    "_begin",
    "_client_for",
    "_complete_provider_callback",
    "_extract_mobile_challenge",
    "_failed",
    "_finish_link",
    "_frontend_link",
    "_frontend_url",
    "_membership_response",
    "_mobile_failed",
    "_pkce_s256",
    "_resolve_provider",
    "_safe_redirect_path",
    "_send_quietly",
    "_session_response",
    "_sign_in",
    "_trusted_redirect_origins",
    "_unlinked",
    "_user_response",
    "_verification_message",
    "accept_invitation",
    "apple_form_post_callback",
    "biometric_challenge",
    "biometric_verify",
    "build_user_response",
    "change_password",
    "complete_provider_signup",
    "confirm_switch_to_email",
    "exchange_mobile_oauth",
    "forgot_password",
    "logger",
    "login",
    "login_apple_native",
    "login_totp",
    "logout",
    "lookup_invitation",
    "lookup_provider_signup",
    "me",
    "provider_callback",
    "provider_start",
    "providers",
    "register",
    "release_unconfirmed_email",
    "reset_password",
    "router",
    "send_verification",
    "start_bankid_link",
    "start_provider_link",
    "verification_message",
    "verify_email",
]
