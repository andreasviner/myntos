"""Application configuration.

All runtime configuration comes from environment variables (12-factor). In
development the repo-root ``.env`` file is read (see ``.env.example`` for the
documented list); in production, inject real environment variables and never
ship a ``.env`` file.
"""

import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[4]


def active_env_files() -> tuple[Path, ...]:
    """Locate the active deployment's ``.env`` file(s) without hardcoding ``REPO_ROOT``.

    Allows a sibling product package (installing ``myntos`` as an editable core
    dependency) to run from its own ``backend/`` directory (or pass
    ``MYNTOS_ENV_FILE`` when running Alembic across repos) while keeping its
    own database, storage paths, and secrets strictly isolated.
    """
    explicit = os.environ.get("MYNTOS_ENV_FILE", "").strip()
    if explicit:
        return (Path(explicit).expanduser().resolve(),)
    cwd = Path.cwd().resolve()
    if cwd.name == "backend" and (cwd.parent / ".env").is_file():
        return (cwd.parent / ".env", cwd / ".env")
    if (cwd / ".env").is_file():
        return (cwd / ".env",)
    return (REPO_ROOT / ".env", Path(".env"))


def active_app_root() -> Path:
    """Root directory of the active deployment (anchors relative ``./data`` and ``./secrets``)."""
    explicit = os.environ.get("MYNTOS_ENV_FILE", "").strip()
    if explicit:
        env_path = Path(explicit).expanduser().resolve()
        return env_path.parent
    cwd = Path.cwd().resolve()
    if cwd.name == "backend" and (cwd.parent / ".env").is_file():
        return cwd.parent
    return REPO_ROOT


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Later entries win, so a backend-local .env can override the repo root one.
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- General ---
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # --- Database ---
    database_url: str = "postgresql+asyncpg://myntos:myntos@localhost:5432/myntos"

    # --- CORS (JSON array in the env var) ---
    # Doubles as the trusted-origin allow-list for cookie-authenticated writes
    # (myntos.api.deps), so this is not only a browser-fetch concern.
    cors_origins: list[str] = ["http://localhost:4321"]

    # --- Application accounts (Myntos' own login) ---
    # Absolute URL of the frontend: post-login redirects and invitation links
    # are built from it, so it must be the origin a browser actually reaches.
    frontend_base_url: str = "http://localhost:4321"
    # Optional separated portal frontends (timelister.myntos.no and
    # ansatt.myntos.no). When set, employee invitations link directly to the
    # matching portal and OAuth / CORS / CSRF origin checks allow them cleanly.
    timelister_base_url: str | None = None
    ansatt_base_url: str | None = None

    @property
    def effective_timelister_base_url(self) -> str:
        """Base URL for timelister.myntos.no (falls back to ``frontend_base_url`` when unset)."""
        return (self.timelister_base_url or self.frontend_base_url).rstrip("/")

    @property
    def effective_ansatt_base_url(self) -> str:
        """Base URL for ansatt.myntos.no (falls back to ``frontend_base_url`` when unset)."""
        return (self.ansatt_base_url or self.frontend_base_url).rstrip("/")

    @property
    def all_cors_origins(self) -> list[str]:
        """CORS / CSRF trusted origins (strips plain HTTP/loopback origins in production)."""
        from myntos.core.security import resolve_cors_origins

        return resolve_cors_origins(self)

    session_cookie_name: str = "myntos_session"
    # Set when the API and the frontend live on different subdomains of one site
    # (e.g. ".myntos.no"). Left unset the cookie is host-only, which is the
    # safer default.
    session_cookie_domain: str | None = None
    # Absolute cap: a session dies at this age however active it has been.
    # Seven days covers a full workweek without mid-week friction while cutting
    # the maximum exposure window of a browser cookie or mobile bearer token.
    session_lifetime_days: int = 7
    # Idle cap. A signed-in session can post journal entries and read salary
    # figures, so an unattended browser must not stay usable indefinitely.
    # Twenty-four hours spans normal overnight gaps between workdays and retires
    # sessions left idle for a full day or over a weekend.
    session_idle_timeout_hours: int = 24

    # Length only; see myntos.auth.passwords for why composition rules are not
    # used. 10 is above the NIST SP 800-63B minimum of 8, and short enough that
    # people reach for a passphrase rather than a saved-somewhere-else password.
    # Reported by GET /auth/providers so the sign-up form states the same rule.
    password_min_length: int = 10
    # Per-account throttle. Broad, source-based rate limiting belongs at the
    # edge (Cloudflare), not here.
    login_max_failed_attempts: int = 10
    login_lockout_minutes: int = 15
    invitation_lifetime_days: int = 7
    # How long a "confirm your address" link works. Two days rather than the
    # invitation's seven: nothing is lost when it dies, because the person it was
    # sent to is signed in and can ask for another with one click.
    email_verification_lifetime_hours: int = 48
    # How long a password-reset link works. Short on purpose: the link is a
    # credential sitting in an inbox, and whoever asked for it is waiting for it
    # right now. A link found in a mailbox tomorrow should already be dead.
    password_reset_lifetime_minutes: int = 30
    # Per account and per kind of message, in any rolling hour. The reset
    # request is anonymous, so without this anybody can make Myntos mail a
    # stranger as often as they can press a button; it is the mail-side twin of
    # the login lockout above, and like it, it bounds one known address rather
    # than a sender (that belongs at the edge).
    account_mail_max_per_hour: int = 3
    # Minimum gap between interactive verification resends for the same account
    # so rapid double-clicks do not burn the hourly quota or trigger provider retries.
    email_verification_cooldown_seconds: int = 60
    # Per-IP rolling-hour caps for public unauthenticated endpoints that trigger
    # outbound email (registration and password reset) or dynamic OAuth 2.1 client
    # registration (RFC 7591 for MCP clients). Set to 0 to disable.
    auth_register_max_per_ip_per_hour: int = 5
    auth_password_reset_max_per_ip_per_hour: int = 10
    oauth_dcr_max_per_ip_per_hour: int = 60
    # Rolling-hour caps on company invitations so a newly created (especially
    # unverified) account cannot abuse the sending domain as an open invite relay.
    invitation_max_per_user_per_hour: int = 30
    invitation_max_per_company_per_hour: int = 20
    invitation_unverified_max_per_hour: int = 3

    # --- Two-factor authentication (TOTP for password accounts) ---
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt TOTP secrets at rest
    # in ``user_totp.secret_encrypted``. Unset, TOTP setup is unavailable (503)
    # rather than storing secrets in plaintext: a database dump must never hand
    # out live 2FA seeds. Generate one with:
    #   python -c "from cryptography.fernet import Fernet; \
    #              print(Fernet.generate_key().decode())"
    totp_encryption_key: str = ""
    # How long a step-2 login challenge lives after the password passed.
    totp_challenge_lifetime_minutes: int = 5
    # Wrong TOTP / recovery-code guesses allowed on one login challenge before
    # the challenge is retired (wrong guesses also count toward account lockout).
    totp_challenge_max_attempts: int = 5

    # --- Outbound webhooks (Phase 7 / docs/FEATURES.md #54) ---
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt per-endpoint HMAC
    # signing secrets at rest in ``webhook_endpoint.secret_encrypted``. Falls
    # back to ``TOTP_ENCRYPTION_KEY`` and then ``GOVERNMENT_TOKEN_KEY``; when
    # none is set, creating or signing webhooks fails closed (503) rather than
    # storing plaintext signing secrets.
    webhook_encryption_key: str = ""
    webhook_timeout_seconds: float = 10.0
    # Test-only override to allow non-HTTPS/loopback URLs in isolated test runs.
    # Never enabled in production.
    webhook_allow_insecure_urls: bool = False

    # --- Keys for agents and integrations (docs/agents-and-api.md) ---
    # What a person copies off the Tilgang page and pastes into a conversation
    # with their agent. It is good for one exchange and nothing else, and the
    # day is for the person who makes the key in the evening and connects the
    # agent the next morning; a pasted key that was never used dies on its own.
    agent_connection_key_lifetime_hours: int = 24
    # Short, because it is the one credential the agent sends on every request,
    # so it is the one most likely to end up in a log, a trace or a transcript.
    agent_access_token_lifetime_minutes: int = 15
    # A refresh chain nobody has used for this long is dead. An agent that is
    # in daily use never notices; one that was set up once and forgotten stops
    # being a standing way into the books.
    agent_refresh_idle_days: int = 30
    # And a key dies at this age however busy it is, so every key is re-issued,
    # and re-read by a person on the Tilgang page, at least once a year.
    agent_key_lifetime_days: int = 365
    # Per key. Generous for an agent doing real work, small next to what a key
    # copied into a script that loops would do. Counted in the process, which
    # is exact with the one uvicorn process this deployment runs; with more
    # workers it becomes a limit per worker.
    agent_key_requests_per_minute: int = 120
    # Refusals that only a confused or a stolen key produces (another
    # company's id, a route no key may call, a scope it was not given) within
    # ten minutes before the key is stopped. An agent that reads the
    # documentation hits a handful while it learns; a key being used to probe
    # hits this many in seconds.
    agent_key_refusals_before_suspension: int = 20
    # How long a request that waits for its person's approval keeps waiting.
    # Long enough for somebody who looks at Myntos once a week; short enough
    # that nobody approves, in March, a payment their agent proposed against
    # the books as they stood at Christmas. Expired requests are not run.
    agent_approval_lifetime_days: int = 14
    # The most a waiting request may carry, body and files together. Stored in
    # the database until it is decided, so it is bounded; a bilag is at most
    # 25 MB (MAX_ATTACHMENT_BYTES), and a request carrying more than one of
    # those should be several requests.
    agent_approval_max_bytes: int = 30 * 1024 * 1024
    # Bounds on waiting approval requests so a noisy or compromised agent key
    # cannot flood the approval queue or database storage.
    agent_approval_max_pending_per_key: int = 50
    agent_approval_max_pending_per_company: int = 100

    # --- Feedback from anybody (docs/feedback.md) ---
    # Everything that arrives in a rolling hour, from everybody together. The
    # senders are anonymous, so there is nobody to count one at a time, and a
    # limit per source address belongs at the edge rather than here (see
    # ARCHITECTURE.md § Security model). This bounds what a flood can write.
    feedback_max_per_hour: int = 60
    # Items nobody has read yet. Past this, new feedback is refused until the
    # operator has read some: a table nobody reads is not worth filling.
    feedback_max_unread: int = 500
    # Who is told that something arrived; unset, nobody is, and the operator
    # reads the list on the machine. The mail never carries the text.
    feedback_notify_to: str | None = None
    # How long an item that is done or declined is kept before the daily job
    # deletes it. Long enough to be asked about again, short enough that what
    # strangers wrote is not kept for ever. Open items are kept until closed.
    feedback_retention_days: int = 365

    # --- The operator's page and the error log (docs/operator.md) ---
    # The SHA-256 digest of the operator key, which opens /drift/: every
    # stranger's feedback and the server's recorded failures. Only the digest
    # is here, as for every credential in Myntos; the key is made by
    # `python -m myntos.auth.operator` and kept by the operator. Unset, or not
    # a digest, the page's routes answer 404 (``operator_key_digest``).
    operator_key_sha256: str | None = None
    # How long a kind of failure is kept after it last happened.
    server_error_retention_days: int = 90
    # Who is mailed when a kind of failure is new or open again; unset, falls
    # back to ``DEVELOPER_MAIL`` below, and if both are unset nobody is mailed
    # and the page has to be opened to be read. The mail carries the code that
    # failed and never its values (domain/server_errors/mail.py).
    server_error_notify_to: str | None = None
    # Developer address for server error notices when ``SERVER_ERROR_NOTIFY_TO``
    # is unset. Same code-only privacy guarantee (docs/operator.md).
    developer_mail: str | None = None

    # --- Outgoing email (optional; nothing below is required to run) ---
    #
    # Two transports, and a deployment picks one by configuring it. Left unset,
    # Myntos sends nothing at all and says so: an invitation still produces a
    # link for the inviter to pass on by hand, which is what happened before
    # there was any mail at all. Address confirmation and password reset are
    # simply not offered then, because both are a link only an inbox can carry.
    # A half-configured deployment is treated as unconfigured rather than as one
    # that fails on the first invitation.
    #
    # `mail_from` belongs to both, because the sender is a fact about the
    # product rather than about the wire.
    #
    # SMTP, first, because every provider speaks it and none of them have to be
    # trusted with the message before it leaves.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    # STARTTLS on the submission port is the ordinary case. Set SMTP_TLS_MODE to
    # "ssl" for implicit TLS (port 465), or to "none" for a local relay on
    # 127.0.0.1 that does not offer TLS at all. Never "none" over a network.
    smtp_tls_mode: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = 15.0
    # The envelope sender and what a recipient sees. `mail_from` must be an
    # address the SMTP host is allowed to send as, or the message is rejected
    # (or, worse, delivered to spam) however correct everything else is.
    mail_from: str | None = None
    mail_from_name: str = "Myntos"
    # Where a reply goes. Unset, replies go to `mail_from`, which may be a
    # no-reply mailbox nobody reads.
    mail_reply_to: str | None = None

    # Cloudflare Email Sending, second, for a deployment whose domain is on
    # Cloudflare already: the DNS the deliverability of an invitation actually
    # rests on (SPF, DKIM, DMARC) is then written by the same party that accepts
    # the message, so there is no set of records to keep in step by hand.
    #
    # The account is the one R2 uses; it is named separately rather than read
    # from `r2_account_id` because storage and mail are configured
    # independently, and a deployment that moves one should not silently move
    # the other. The token wants the "Send email" permission and nothing else.
    cloudflare_account_id: str | None = None
    cloudflare_email_token: SecretStr | None = None

    # --- Outbound mail reputation guard (core/mail_guard.py) ---
    # Protects the sending domain from bounce spikes, placeholder/reserved
    # domains (example.com, example.no, *.test, *.invalid), delete-and-re-register
    # loops, and runaway send bursts.
    mail_guard_enabled: bool = True
    mail_check_mx: bool = True
    mail_max_per_recipient_per_hour: int = 5
    mail_duplicate_cooldown_seconds: int = 60
    mail_global_max_per_minute: int = 30
    mail_global_max_per_hour: int = 250
    mail_bounce_suppression_hours: int = 24

    # --- Optional Cloudflare Turnstile bot protection (core/turnstile.py) ---
    # Inactive when unset (self-hosted, development, and tests). Setting both
    # activates invisible/managed bot verification on public signup and password
    # reset forms without requiring a frontend rebuild.
    turnstile_site_key: str | None = None
    turnstile_secret_key: SecretStr | None = None

    # --- Inbound email invoice intake (Mottatt) ---
    # Each company receives a dedicated ``<slug>@<inbound_email_domain>`` address
    # (e.g. ``test@myntos.no``). A Cloudflare Email Worker forwards incoming
    # messages to ``POST /api/v1/webhooks/inbound-email`` signed with HMAC-SHA256
    # using ``inbound_email_webhook_secret``. Left unset, the webhook refuses
    # requests (503) so nothing can be injected into a deployment that has not
    # enabled inbound email routing.
    inbound_email_domain: str = "myntos.no"
    inbound_email_webhook_secret: SecretStr | None = None
    inbound_email_max_per_hour: int = 60

    @property
    def inbound_email_configured(self) -> bool:
        """Whether the inbound email webhook secret and domain are configured."""
        return bool(
            self.inbound_email_domain.strip()
            and self.inbound_email_webhook_secret is not None
            and self.inbound_email_webhook_secret.get_secret_value().strip()
        )

    @property
    def ademico_webhook_configured(self) -> bool:
        """Whether a secret is set for Ademico's pushes to authenticate with."""
        return bool(
            self.ademico_webhook_secret is not None
            and self.ademico_webhook_secret.get_secret_value().strip()
        )

    @property
    def smtp_configured(self) -> bool:
        """Whether SMTP has both halves it needs: somewhere to send, and as whom."""
        return bool((self.smtp_host or "").strip()) and bool((self.mail_from or "").strip())

    @property
    def cloudflare_mail_configured(self) -> bool:
        """Whether Cloudflare Email Sending has an account, a token and a sender."""
        return (
            bool((self.cloudflare_account_id or "").strip())
            and self.cloudflare_email_token is not None
            and bool(self.cloudflare_email_token.get_secret_value().strip())
            and bool((self.mail_from or "").strip())
        )

    @property
    def turnstile_configured(self) -> bool:
        """Whether Cloudflare Turnstile site and secret keys are both configured."""
        return (
            bool((self.turnstile_site_key or "").strip())
            and self.turnstile_secret_key is not None
            and bool(self.turnstile_secret_key.get_secret_value().strip())
        )

    @property
    def mail_configured(self) -> bool:
        """Whether outgoing mail can actually be sent, by any transport.

        Never a partial answer: either one alone is a deployment that would fail
        at the first send. Everything that offers to send email asks this first
        and says plainly when the answer is no.
        """
        return self.smtp_configured or self.cloudflare_mail_configured

    # --- Federated sign-in (all optional; password login works without any) ---
    # A provider appears in the interface only when its three values are set,
    # so a half-configured one is absent rather than a button that fails.

    # Google Cloud Console → Credentials → OAuth client ID → "Web application".
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str | None = None
    google_well_known_url: str = "https://accounts.google.com/.well-known/openid-configuration"

    # Microsoft Entra ID (Azure AD). Register an application, add a Web
    # redirect URI, and create a client secret.
    microsoft_client_id: str | None = None
    microsoft_client_secret: SecretStr | None = None
    microsoft_redirect_uri: str | None = None
    # Which accounts may sign in: "common" (work, school and personal),
    # "organizations", "consumers", or a tenant GUID to allow only your own.
    # This is an authorization boundary, not a formality: with "common", any
    # Microsoft tenant in the world can start a sign-in.
    microsoft_tenant: str = "common"
    # Derived from the tenant unless set explicitly.
    microsoft_well_known_url: str | None = None

    # Sign in with Apple:
    # - Native iOS app verifies Apple RS256 identity tokens against `apple_bundle_id`
    #   (defaults to the active brand's mobile_bundle_id when unset).
    # - Web Sign in with Apple is offered on /logg-inn/ and /registrer/ once the
    #   Services ID, Team ID, Key ID, ES256 .p8 private key, and callback URL
    #   are all set.
    apple_bundle_id: str | None = None
    apple_issuer: str = "https://appleid.apple.com"
    apple_jwks_url: str = "https://appleid.apple.com/auth/keys"
    apple_client_id: str | None = None
    apple_team_id: str | None = None
    apple_key_id: str | None = None
    apple_private_key_path: Path | None = None
    apple_private_key: SecretStr | None = None
    apple_redirect_uri: str | None = None
    apple_well_known_url: str = "https://appleid.apple.com/.well-known/openid-configuration"

    # --- Mobile push notifications (APNs direct HTTP/2 & Expo Push API) ---
    # Direct APNs is used for iOS devices whenever key_id + team_id + private key
    # are configured so notifications go straight from Norway to Apple without a
    # third-party relay. Otherwise Expo Push API delivers both iOS and Android
    # push notifications (with iOS Time-Sensitive interruptionLevel support).
    push_notifications_enabled: bool = True
    push_expo_enabled: bool = True
    expo_access_token: SecretStr | None = None
    apns_key_id: str | None = None
    apns_team_id: str | None = None
    apns_bundle_id: str | None = None
    apns_private_key_path: Path | None = None
    apns_private_key: SecretStr | None = None
    apns_use_sandbox: bool = False
    # Background statutory deadline notification sweep (seconds; <= 0 disables).
    notification_sweep_interval_seconds: int = 900

    # BankID, through any OpenID Connect broker; Idura (formerly Criipto, part of
    # Stø, which runs BankID) is the documented one. docs/ARCHITECTURE.md,
    # "Federated providers", has the values and the pages they were read from.
    # Offered only when the issuer, the client id, the redirect URI and one
    # client credential are all set. This is never ID-porten: Digdir's terms do
    # not allow ID-porten as a private service's own login.
    #
    # The broker's issuer, e.g. https://myntos.test.idura.broker in Idura's
    # sandbox. The discovery document is read from
    # {issuer}/.well-known/openid-configuration, as OIDC Discovery 1.0 § 4
    # defines it. A bare domain is taken to mean https://{domain}, because that
    # is how Idura's dashboard shows it.
    bankid_issuer: str | None = None
    bankid_client_id: str | None = None
    bankid_redirect_uri: str | None = None
    # Client authentication. ``private_key_jwt`` when a key is set, which Idura
    # recommends and supports (token_endpoint_auth_methods_supported lists
    # client_secret_basic, client_secret_post and private_key_jwt): the key is
    # read exactly like the ID-porten one (myntos.auth.signing_keys), and its
    # public half is registered as the application's client JWKS. A secret
    # works too, for a broker or an application set up with one.
    bankid_jwk_path: Path | None = None
    bankid_jwk: SecretStr | None = None
    bankid_kid: str | None = None
    bankid_client_secret: SecretStr | None = None
    # Which BankID. Idura's values: ``urn:grn:authn:no:bankid:substantial`` for
    # BankID Biometrics, the app (assurance level substantial), and
    # ``urn:grn:authn:no:bankid`` for the classic code-device authenticators
    # (level high). Idura's page also names ``…:bankid:high`` for those, but
    # its discovery document does not list it, so it is not the example here.
    # Substantial is the default: this is a login to a bookkeeping program, not
    # a signature, and every filing still demands its own ID-porten login at
    # the high level.
    bankid_acr_values: str = "urn:grn:authn:no:bankid:substantial"
    # Never more than identity. Idura releases the name with ``openid`` alone;
    # a broker that needs ``profile`` for it can have it here. Never ``ssn``:
    # see myntos.auth.oidc.providers.bankid_profile for why the fødselsnummer
    # is not asked for.
    bankid_scope: str = "openid"

    # --- Maskinporten (docs/integrations/maskinporten.md) ---
    maskinporten_client_id: str | None = None
    maskinporten_well_known_url: str = (
        "https://test.maskinporten.no/.well-known/oauth-authorization-server"
    )
    maskinporten_scopes: str = ""
    # The private key that signs the JWT grant. Named ``jwk`` for the variable
    # that was already documented, but either encoding is read: a JWK document
    # (``{"kty":"RSA",...}``, possibly wrapped in a ``{"keys":[...]}`` set) or a
    # PEM private key. See myntos.auth.maskinporten.keys.
    maskinporten_jwk_path: Path | None = None
    # The same key inline, for a deployment whose credentials arrive as secret
    # bindings rather than as files. Takes precedence over the path when both
    # are set, because a container with an injected secret has no file to read.
    maskinporten_jwk: SecretStr | None = None
    # The key id registered in Samarbeidsportalen. Only needed when the key file
    # is a PEM, which carries no ``kid`` of its own; a JWK's own ``kid`` wins.
    # Maskinporten looks the signing key up by this value, so a mismatch is an
    # ``invalid_client``, not a signature error.
    maskinporten_kid: str | None = None
    # Acting on a client's behalf (regnskapsfører): the orgnr of the company
    # whose delegation is being used, added to the grant as ``consumer_org``.
    # Normally left unset and passed per request instead: a deployment that
    # keeps books for several companies cannot have one global value.
    maskinporten_consumer_org: str | None = None

    # --- ID-porten (required for validating/submitting MVA-melding & skattemelding) ---
    idporten_client_id: str | None = None
    idporten_well_known_url: str = "https://test.idporten.no/.well-known/openid-configuration"
    idporten_redirect_uri: str | None = None
    # Scopes beyond ``openid``. These are ordered from Skatteetaten and are
    # inert until granted, so they are configuration rather than constants:
    # requesting one the client does not have fails the whole authorization.
    idporten_scopes: str = ""
    # ID-porten clients authenticate with ``private_key_jwt`` (Digdir's default
    # and recommendation): the same key handling as Maskinporten, a separate
    # key because it is a separate client. A ``client_secret`` client works too;
    # set the secret instead and leave these unset.
    idporten_jwk_path: Path | None = None
    # The ID-porten key inline. See ``maskinporten_jwk``.
    idporten_jwk: SecretStr | None = None
    idporten_kid: str | None = None
    idporten_client_secret: SecretStr | None = None
    # Level of assurance demanded of the login. ``idporten-loa-high`` means
    # BankID/Buypass/Commfides rather than MinID, which is what Skatteetaten
    # requires for submissions, and what a signature legally attached to a
    # personnummer should demand anyway.
    idporten_acr_values: str = "idporten-loa-high"

    # Fernet key the stored government (ID-porten) access token is encrypted with.
    # Unset, the ID-porten login is unavailable rather than stored in the clear -
    # the token authorizes filing a tax return in a named person's name. Generate:
    #   python -c "from cryptography.fernet import Fernet; \
    #              print(Fernet.generate_key().decode())"
    government_token_key: str = ""

    # --- Payroll PII encryption (employee fødselsnummer at rest) ---
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt employee national IDs
    # (fødselsnummer / D-nummer) in ``employee.fnr_encrypted`` and derive the
    # keyed per-company HMAC-SHA256 uniqueness digest ``employee.fnr_hmac``.
    # When unset, falls back to ``government_token_key`` so deployments that
    # already provision one Fernet secret work cleanly; if both are unset,
    # employee creation fails closed (HTTP 503) rather than storing plaintext fnr.
    payroll_pii_encryption_key: str = ""

    # --- Public status monitoring (/api/v1/status & /status/) ---
    # How often the backend records a zero-PII health snapshot for the 90-day
    # uptime strip (seconds). Set to 0 to disable periodic recording (e.g. in tests).
    status_check_interval_seconds: int = 300
    status_check_retention_days: int = 90

    # --- Application-level document storage encryption (AES-256-GCM) ---
    # Dedicated 32-byte urlsafe-base64 key (same format as ``Fernet.generate_key()``)
    # used to derive the AES-256-GCM key-encryption key (KEK) for all bilag files,
    # attachments, logos, and temporary SAF-T/migration working copies in R2 or on
    # local disk. When unset, falls back via HKDF-SHA256 domain separation to
    # ``government_token_key`` if configured. Set ``storage_encryption_required=true``
    # in production to fail closed if no key is configured. Move retired keys into
    # ``storage_encryption_legacy_keys`` (comma-separated) during zero-downtime rotation.
    storage_encryption_key: str = ""
    storage_encryption_legacy_keys: str = ""
    storage_encryption_required: bool = False

    # --- Application-level database field encryption (AES-256-GCM) ---
    # Dedicated 32-byte urlsafe-base64 key for encrypting sensitive non-indexed
    # database text fields (employee bank accounts and addresses, sick-leave/absence
    # notes, and statutory MVA/skattemelding/årsregnskap/aksjonær XML payloads).
    # Falls back via HKDF-SHA256 domain separation to ``storage_encryption_key``,
    # ``payroll_pii_encryption_key``, or ``government_token_key`` when unset.
    data_encryption_key: str = ""
    data_encryption_legacy_keys: str = ""
    data_encryption_required: bool = False

    # --- Altinn (token exchange + instance APIs) ---
    altinn_platform_base_url: str = "https://platform.tt02.altinn.no"
    # Altinn 3 apps, one absolute URL each: the host differs between
    # environments, which is why these are configuration and not constants. The
    # MVA app id is ``…-v1`` in test as well as production; ``…-etm2`` was once
    # documented for test and answers 418 on tt02. The org
    # prefix is part of the path: ``skd`` for Skatteetaten, ``brg`` for
    # Brønnøysundregistrene.
    # Test: https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2
    # Prod: https://skd.apps.altinn.no/skd/formueinntekt-skattemelding-v2
    altinn_skattemelding_app_url: str | None = None
    # Test: https://skd.apps.tt02.altinn.no/skd/mva-melding-innsending-v1
    # Prod: https://skd.apps.altinn.no/skd/mva-melding-innsending-v1
    altinn_mva_app_url: str | None = None
    # Brønnøysundregistrene årsregnskap (RR-0002):
    # Test: https://brg.apps.tt02.altinn.no/brg/aarsregnskap-vanlig-202406
    # Prod: https://brg.apps.altinn.no/brg/aarsregnskap-vanlig-202406
    altinn_aarsregnskap_app_url: str | None = None

    # --- Altinn systembruker (system vendor registration) ---
    # Our own organisasjonsnummer, as the *vendor* of this system. Not the same
    # as maskinporten_consumer_org, which is a customer we act for: this is who
    # offers the system. It forms the system id, so it cannot be derived from a
    # token at registration time.
    altinn_vendor_orgnr: str = ""
    # The vendor-chosen half of the system id, which Altinn requires to be
    # "{vendor orgnr}_{name}". Permanent in practice: once a customer has
    # approved a system user against an id, changing it means every customer
    # approving again.
    altinn_system_name: str = "myntos"
    # Where a customer's browser may return after approving a system user.
    # Altinn requires https, so a loopback development URL is not valid here
    # even in test. The company page, because the approval is the company's and
    # a page that exists beats the purpose-built one this used to name: that
    # was /skatt/systembruker/godkjent, which never existed, and it would have
    # been the production registration's only allowed URL (2026-11-25).
    altinn_system_redirect_url: str = "https://myntos.no/organisasjon/"
    # Rolling-hour caps on Altinn 3 systembruker creation requests so an
    # unverified company cannot spam Altinn's vendor request API or probe
    # organisation numbers. Set to 0 to disable.
    system_user_max_per_user_per_hour: int = 10
    system_user_max_per_company_per_hour: int = 5

    # --- Skatteetaten ---
    # Three separate hosts, because Skatteetaten splits them by auth plane and
    # the test names do not follow one pattern (docs/integrations/).
    # Maskinporten plane - test: https://api-test.sits.no
    #                      prod: https://api.skatteetaten.no
    skatteetaten_api_base_url: str | None = None
    # Optional dedicated host overrides for Skatteetaten Frister and Krav og
    # betalinger (e.g. https://frister.api.skatteetaten.no/v1 or
    # https://kravogbetalinger.api.skatteetaten.no/v1). When unset, both fall
    # back to {skatteetaten_api_base_url}/api/{frister|kravogbetalinger}/v1.
    skatteetaten_frister_api_base_url: str | None = None
    skatteetaten_krav_api_base_url: str | None = None
    # Optional dedicated host/base overrides for Skatteetaten Skattekort til
    # arbeidsgiver, A-melding (A02/A03), and A07 Avstemmingsrapport. When unset,
    # Skattekort and A02/A03 fall back to
    # {skatteetaten_api_base_url}/api/{skattekorttilarbeidsgiver|amelding}/v1,
    # while A07 resolves to https://ameldingavstemmingsrapport.api.skatteetaten.no/v1
    # (or -test.no/v1 when SKATTEETATEN_API_BASE_URL points at a test host).
    skatteetaten_skattekort_api_base_url: str | None = None
    skatteetaten_amelding_api_base_url: str | None = None
    skatteetaten_amelding_avstemming_api_base_url: str | None = None
    # ID-porten plane (skattemelding), test: https://idporten-api-test.sits.no
    #                                  prod: https://idporten.api.skatteetaten.no
    skatteetaten_idporten_api_base_url: str | None = None
    # MVA validation, test: https://idporten-api-test.sits.no. Skatteetaten
    #                 documents idporten-api-sbstest.sits.no, which resets
    #                 every connection after the TLS handshake (mva.md,
    #                 Endpoints); the -test host answers the same path.
    #                 prod: https://idporten.api.skatteetaten.no
    skatteetaten_mva_api_base_url: str | None = None
    # Explicit opt-in URLs for Skatteetaten's Maskinporten MVA lookup APIs:
    # mvaregisteravgiftssubjekt and mvameldinginnsendingstatus. When unset, each
    # lookup stays disabled (returning a local fallback without calling
    # Maskinporten) unless its scope is explicitly listed in MASKINPORTEN_SCOPES
    # alongside SKATTEETATEN_API_BASE_URL.
    skatteetaten_mva_register_api_base_url: str | None = None
    skatteetaten_mva_status_api_base_url: str | None = None
    # Payload size threshold (bytes) above which skattemelding validation uses
    # Skatteetaten's asynchronous validation job API instead of the synchronous
    # endpoint (default 10 MB per Skatteetaten's v2 limit).
    skattemelding_async_threshold_bytes: int = 10 * 1024 * 1024

    # --- NAV LPS Inntektsmelding & Sykmelding APIs ---
    # Optional explicit base URL overrides. When unset, each API resolves to
    # NAV's production host when MASKINPORTEN_WELL_KNOWN_URL points to
    # production maskinporten.no and to NAV's ekstern.dev.nav.no test host
    # otherwise (see resolved_nav_*_base_url properties below).
    nav_sykepenger_api_base_url: str | None = None
    nav_foreldrepenger_api_base_url: str | None = None
    nav_sif_api_base_url: str | None = None

    # --- Ademico (the Peppol access point for sending and receiving EHF) ---
    # Optional like Løynd: without credentials and the environment token nothing
    # is sent or received, and the invoice page offers the XML to download as
    # before. Supports OAuth2 client credentials (preferred: ADEMICO_CLIENT_ID +
    # ADEMICO_CLIENT_SECRET + ADEMICO_TOKEN) and legacy Basic Auth (ADEMICO_USER
    # + ADEMICO_PASSWORD + ADEMICO_TOKEN). One account for the whole deployment;
    # each Myntos company is a legal entity under it, created when an admin
    # registers it (myntos.api.v1.peppol). Ademico Software is in Belgium and
    # hosts in the EEA: docs/integrations/peppol.md.
    ademico_client_id: str | None = None
    ademico_client_secret: SecretStr | None = None
    ademico_oauth2_token_url: str = "https://peppol-oauth2.ademico-software.com/oauth2/token"  # noqa: S105
    ademico_oauth2_scope: str = "peppol/document"
    ademico_user: str | None = None
    ademico_password: SecretStr | None = None
    ademico_token: SecretStr | None = None
    # Explicit API base URL override. Left unset, OAuth2 uses
    # https://peppol-api.ademico-software.com and Basic Auth uses
    # https://peppol-api1.ademico-software.com/domibus (Ademico V2 splits hosts
    # by auth mechanism).
    ademico_api_base_url: str | None = None
    # OpenPeppol's production BDXL SML DNS zone, queried directly (public DNS
    # NAPTR + SMP HTTP metadata) to check whether a Norwegian buyer can receive
    # EHF before issuing an invoice. Test environments use
    # ``participant.sml.test.tech.peppol.org``.
    peppol_sml_zone: str = "participant.sml.prod.tech.peppol.org"
    # Ademico pushes every event (a delivery, a buyer's answer, a received EHF)
    # to ademico_webhook_url with Basic Auth: user "ademico", password this
    # secret. Ademico cannot sign a body, so this is all that tells its push
    # from anyone else's, and a push is read back from Ademico before it is
    # believed anyway (myntos.integrations.peppol_sync). Unset, the webhook
    # answers 503 and the sweep below carries everything, fifteen minutes late.
    ademico_webhook_secret: SecretStr | None = None
    # What `python -m myntos.integrations.peppol_sync on` tells Ademico to call.
    ademico_webhook_url: str = "https://api.myntos.no/api/v1/webhooks/ademico"
    # The sweep behind the webhook: how often Myntos drains Ademico's pull
    # queue and checks its document list for anything no push brought (a push
    # during a restart, a push Ademico gave up on). Not the way events arrive,
    # only the way none is lost; 0 turns it off.
    peppol_sweep_interval_seconds: int = 900

    # --- Open Banking / PSD2 (ZTL Payment V2, optional) ---
    # Explicit environment selection: credentials, consents, and resource IDs
    # never cross environments, and production hosts are never derived by
    # string-editing sandbox URLs.
    ztl_environment: Literal["sandbox", "production"] = "sandbox"
    ztl_partner_id: str | None = None
    ztl_client_id: str | None = None
    ztl_client_secret: SecretStr | None = None
    ztl_secret: SecretStr | None = None
    ztl_secret_key_id: str | None = None
    ztl_test_partner_id: str | None = None
    ztl_test_client_id: str | None = None
    ztl_test_secret: SecretStr | None = None
    ztl_test_secret_key_id: str | None = None
    # Optional explicit endpoint overrides; when unset, defaults follow
    # ``ztl_environment`` cleanly (sandbox vs production).
    ztl_api_base_url: str | None = None
    ztl_oidc_base_url: str | None = None
    ztl_oauth_scope: str | None = None
    # Inbound ZTL lifecycle webhooks (``POST /api/v1/webhooks/ztl``).
    # Signing secret is used as raw UTF-8 bytes for HMAC-SHA256 over
    # ``{timestamp}.{raw_body}`` (never Base64-decoded).
    ztl_webhook_signing_secret: SecretStr | None = None
    ztl_webhook_bearer_token: SecretStr | None = None
    ztl_webhook_tolerance_seconds: int = 300
    # Default target URL registered by ``python -m myntos.integrations.ztl_sync on``.
    ztl_webhook_url: str = "https://api.myntos.no/api/v1/webhooks/ztl"
    # Background ZTL sweep cadence (seconds) for polling non-final onboardings,
    # payments, consent expiries, and unattended AIS syncs; 0 disables the loop.
    ztl_sweep_interval_seconds: int = 3600
    # PSD2 RTS Art. 36(5): maximum unattended AIS syncs per Oslo calendar day
    # per connected bank account when the PSU is not present. Default 2 keeps
    # unattended traffic safely inside banks' 4/24h cap even when a bank counts
    # entries + balances as two separate accesses (2 x 2 = 4).
    ztl_auto_sync_max_per_day: int = 2
    # Optional comma-separated Oslo wall-clock times (HH:MM) for unattended AIS
    # syncs (e.g. ``00:15,12:15``; empty string disables fixed clock slots and
    # uses pure interval pacing). When unset, derives ``ztl_auto_sync_max_per_day``
    # evenly spaced Oslo slots anchored at 00:15 (default: 00:15 and 12:15) so
    # midnight 00:00 bank bookings settle before the overnight sync runs.
    ztl_auto_sync_times_oslo: str | None = None
    # Paid-plan enforcement for live PSD2 bank integration (which incurs
    # per-company onboarding/connectivity fees in production). Unset defaults
    # to ``True`` in production and ``False`` in sandbox.
    ztl_require_paid_plan: bool | None = None
    # Pay-per-payment transaction fees (NOK excl. VAT, 25% MVA added on the
    # monthly section 5-1 invoice once closed-month unbilled fees reach the
    # threshold). International payments are free (0.00 NOK).
    ztl_domestic_payment_fee_nok: Decimal = Decimal("2.50")
    ztl_payroll_payment_fee_nok: Decimal = Decimal("5.00")
    ztl_international_payment_fee_nok: Decimal = Decimal("0.00")
    ztl_fee_billing_threshold_nok: Decimal = Decimal("100.00")
    # Explicit billing agreement requirement before initiating or approving
    # outgoing PSD2 payments. Unset follows ``ztl_paid_plan_required`` (True in
    # production, False in sandbox).
    ztl_require_fee_agreement: bool | None = None

    @property
    def ztl_paid_plan_required(self) -> bool:
        """Whether live ZTL PSD2 operations require a paid subscription tier."""
        if self.ztl_require_paid_plan is not None:
            return self.ztl_require_paid_plan
        return self.ztl_environment == "production"

    @property
    def ztl_fee_agreement_required(self) -> bool:
        """Whether outgoing PSD2 payments require an accepted fee billing agreement."""
        if self.ztl_require_fee_agreement is not None:
            return self.ztl_require_fee_agreement
        return self.ztl_paid_plan_required

    @property
    def ztl_webhook_configured(self) -> bool:
        """Whether an HMAC signing secret is set for inbound ZTL webhooks."""
        return bool(
            self.ztl_webhook_signing_secret is not None
            and self.ztl_webhook_signing_secret.get_secret_value().strip()
        )

    # --- Enhetsregisteret (Brønnøysundregistrene) ---
    # Open data, no credentials. Configurable only so tests can point it at a
    # stub instead of the real register.
    brreg_api_base_url: str = "https://data.brreg.no/enhetsregisteret/api"
    brreg_regnskap_api_base_url: str = "https://data.brreg.no/regnskapsregisteret/regnskap"

    # --- Document storage for bilag ---
    storage_backend: Literal["local", "r2"] = "local"
    local_storage_path: Path = Field(default_factory=lambda: active_app_root() / "data" / "bilag")
    r2_account_id: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: SecretStr | None = None
    r2_bucket: str | None = None
    # Part of the endpoint hostname, not a preference: a bucket created with
    # jurisdiction "eu" lives in a separate namespace reachable only at
    # <account>.eu.r2.cloudflarestorage.com, and the jurisdiction cannot be
    # changed after creation. Defaulting to "eu" means keeping accounting
    # records inside the EEA is what happens unless someone opts out.
    r2_jurisdiction: Literal["eu", "fedramp", "default"] = "eu"
    # Full override of the S3 endpoint, for a self-hosted S3-compatible store or
    # a test double. Normally derived from the account id and jurisdiction.
    r2_endpoint_url: str | None = None
    # --- Working copies: uploads a job reads and then deletes ---
    # The previous program's SAF-T files and printouts, kept until the import is
    # posted or thrown away and never more than 14 days. A bucket of their own,
    # beside the bilag archive and with the same account, keys and
    # jurisdiction, because the archive must never delete and these must
    # (myntos.storage.working).
    r2_working_bucket: str | None = None
    local_working_path: Path = Field(default_factory=lambda: active_app_root() / "data" / "working")

    @property
    def maskinporten_key_file(self) -> Path | None:
        """The Maskinporten key file as an absolute path, or ``None``."""
        return _repo_relative(self.maskinporten_jwk_path)

    @property
    def maskinporten_key_material(self) -> bytes | None:
        """The Maskinporten key given inline, or ``None``."""
        return _key_material(self.maskinporten_jwk)

    @property
    def idporten_key_material(self) -> bytes | None:
        """The ID-porten key given inline, or ``None``."""
        return _key_material(self.idporten_jwk)

    @property
    def idporten_key_file(self) -> Path | None:
        """The ID-porten key file as an absolute path, or ``None``."""
        return _repo_relative(self.idporten_jwk_path)

    @property
    def apns_private_key_material(self) -> bytes | None:
        """Direct APNs ES256 ``.p8`` signing key bytes (inline or from file), or ``None``."""
        inline = _key_material(self.apns_private_key)
        if inline is not None:
            return inline
        path = _repo_relative(self.apns_private_key_path)
        if path is None or not path.is_file():
            return None
        return path.read_bytes()

    @property
    def apns_configured(self) -> bool:
        """Whether direct Apple Push Notification service (APNs) credentials are set."""
        return bool(
            (self.apns_key_id or "").strip()
            and (self.apns_team_id or "").strip()
            and self.apns_private_key_material is not None
        )

    @property
    def push_transport_configured(self) -> bool:
        """Whether at least one push transport (direct APNs or Expo Push) is active."""
        return bool(
            self.push_notifications_enabled and (self.apns_configured or self.push_expo_enabled)
        )

    @field_validator(
        "bankid_jwk_path",
        "apns_private_key_path",
        "apple_private_key_path",
        "maskinporten_jwk_path",
        "idporten_jwk_path",
        mode="before",
    )
    @classmethod
    def _blank_path_is_unset(cls, value: object) -> object:
        """Read ``BANKID_JWK_PATH=`` as unset, not as the current directory.

        Pydantic turns an empty string into ``Path('.')``, which is truthy and
        resolves to the repository root: a deployment that copied the blank
        line from ``.env.example`` would have "a key" that is a directory.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("operator_key_sha256", mode="before")
    @classmethod
    def _blank_digest_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or None
        return value

    @field_validator(
        "server_error_notify_to",
        "developer_mail",
        "turnstile_site_key",
        "ademico_api_base_url",
        "ztl_partner_id",
        "ztl_client_id",
        "ztl_secret_key_id",
        "ztl_test_partner_id",
        "ztl_test_client_id",
        "ztl_test_secret_key_id",
        "ztl_api_base_url",
        "ztl_oidc_base_url",
        "ztl_oauth_scope",
        "ztl_require_paid_plan",
        "ztl_require_fee_agreement",
        "apns_key_id",
        "apns_team_id",
        "apns_bundle_id",
        "nav_sykepenger_api_base_url",
        "nav_foreldrepenger_api_base_url",
        "nav_sif_api_base_url",
        mode="before",
    )
    @classmethod
    def _blank_address_is_unset(cls, value: object) -> object:
        """Read blank optional address/URL/bool env vars as unset."""
        if isinstance(value, str):
            return value.strip() or None
        return value

    @property
    def error_notify_to(self) -> str | None:
        """Server error notice recipient: ``SERVER_ERROR_NOTIFY_TO``, else ``DEVELOPER_MAIL``."""
        return self.server_error_notify_to or self.developer_mail

    @property
    def _nav_is_production(self) -> bool:
        """Whether Maskinporten is pointed at Digdir's production issuer."""
        return "test.maskinporten.no" not in (self.maskinporten_well_known_url or "").lower()

    @property
    def resolved_nav_sykepenger_base_url(self) -> str:
        """Base URL for NAV's Sykepenger LPS API (``nav:helseytelser/sykepenger``)."""
        if self.nav_sykepenger_api_base_url:
            return self.nav_sykepenger_api_base_url.rstrip("/")
        return (
            "https://sykepenger-api.nav.no"
            if self._nav_is_production
            else "https://sykepenger-api.ekstern.dev.nav.no"
        )

    @property
    def resolved_nav_foreldrepenger_base_url(self) -> str:
        """Base URL for NAV's Foreldrepenger LPS API (``nav:inntektsmelding/foreldrepenger``)."""
        if self.nav_foreldrepenger_api_base_url:
            return self.nav_foreldrepenger_api_base_url.rstrip("/")
        return (
            "https://foreldrepenger-inntektsmelding-api.nav.no"
            if self._nav_is_production
            else "https://foreldrepenger-inntektsmelding-api.ekstern.dev.nav.no"
        )

    @property
    def resolved_nav_sif_base_url(self) -> str:
        """Base URL for NAV's Sykdom i familien (K9) LPS API (``nav:inntektsmelding/sif``)."""
        if self.nav_sif_api_base_url:
            return self.nav_sif_api_base_url.rstrip("/")
        return (
            "https://k9-inntektsmelding-api.nav.no"
            if self._nav_is_production
            else "https://k9-inntektsmelding-api.ekstern.dev.nav.no"
        )

    @property
    def operator_key_digest(self) -> str | None:
        """``OPERATOR_KEY_SHA256`` when it is a SHA-256 digest, else ``None``: the page is off.

        Pasting the key where its digest goes is the mistake this setting
        invites, and it would fail quietly: every key presented would be
        hashed and compared with a key, and never match. Not refused at
        startup, though, because a typo in an optional setting must not keep
        the books from opening on the next restart. The page stays off and
        says why (``require_operator``), and ``create_app`` logs a warning.
        """
        value = self.operator_key_sha256
        if value is None or len(value) != 64:
            return None
        return value if all(char in "0123456789abcdef" for char in value) else None

    @property
    def bankid_key_material(self) -> bytes | None:
        """The BankID client key given inline, or ``None``."""
        return _key_material(self.bankid_jwk)

    @property
    def bankid_key_file(self) -> Path | None:
        """The BankID client key file as an absolute path, or ``None``."""
        return _repo_relative(self.bankid_jwk_path)

    @property
    def apple_private_key_file(self) -> Path | None:
        """The Sign in with Apple ES256 .p8 key file as an absolute path, or ``None``."""
        return _repo_relative(self.apple_private_key_path)

    @property
    def session_cookie_secure(self) -> bool:
        """HTTPS-only cookies everywhere except local development.

        Derived rather than configurable: a deployment that has to *opt in* to
        secure cookies is a deployment where someone will forget.
        """
        return self.environment != "development"

    @model_validator(mode="after")
    def _enforce_production_guardrails(self) -> "Settings":
        """Fail closed at startup if dangerous development settings reach production."""
        if self.environment == "production":
            from myntos.core.security import enforce_production_settings

            enforce_production_settings(self)
        return self


def _key_material(secret: SecretStr | None) -> bytes | None:
    """Signing-key bytes from an inline setting, or ``None`` when it is blank.

    Newlines survive a secret binding badly, so a PEM pasted as a single line
    with ``\n`` escapes is accepted as well as a real multi-line one.
    """
    if secret is None:
        return None
    raw = secret.get_secret_value().strip()
    if not raw:
        return None
    if "\\n" in raw and "\n" not in raw:
        raw = raw.replace("\\n", "\n")
    return raw.encode("utf-8")


def _repo_relative(path: Path | None) -> Path | None:
    """Resolve a configured path against the repository root, not the cwd.

    ``.env`` documents ``./secrets/maskinporten.jwk.json``, and the backend is
    normally started from ``backend/``, so a relative path read literally would
    point at a file that is not there. Anchoring on the repo root makes the
    documented value mean what it looks like it means, and an absolute path
    (what production should use) passes through untouched.
    """
    if path is None:
        return None
    return path if path.is_absolute() else (active_app_root() / path).resolve()


@lru_cache
def get_settings() -> Settings:
    if Settings.model_config.get("env_file") is None:
        return Settings()
    return Settings(_env_file=active_env_files())
