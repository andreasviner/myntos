"""Settings, data classes, and MIME/host helpers for EEA outbound document email.

Kept in its own module so :mod:`myntos.core.doc_mail` stays cohesive and modular
while re-exporting all public symbols unchanged.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from myntos.core.brand import brand_name
from myntos.core.config import Settings, active_env_files
from myntos.core.mail import _sanitize_mime_type
from myntos.domain.faktura.portal_models import DocumentEmailLog
from myntos.domain.identity.errors import EmailDeliveryUnavailableError

# Maximum combined raw bytes of attachments + inline images in one document email.
# Keeps MIME base64 (~26.7 MiB) under typical 25-35 MB SMTP caps and bounds RAM.
MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES: Final = 20 * 1024 * 1024


def _is_loopback_host(host: str) -> bool:
    cleaned = host.strip().lower().rstrip(".")
    if cleaned in {"localhost", "127.0.0.1", "::1"} or cleaned.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


def _parse_mime_type(
    content_type: str,
    *,
    default_maintype: str,
    default_subtype: str,
    required_maintype: str | None = None,
) -> tuple[str, str]:
    base_type = content_type.split(";", 1)[0]
    maintype, sep, subtype = base_type.partition("/")
    if not sep:
        return default_maintype, default_subtype
    return _sanitize_mime_type(
        maintype,
        subtype,
        default_maintype=default_maintype,
        default_subtype=default_subtype,
        required_maintype=required_maintype,
    )


def _default_not_configured_message() -> str:
    return (
        "E-postutsending av dokumenter er midlertidig utilgjengelig. "
        "Prøv igjen senere, eller bruk kundelenke eller last ned PDF i stedet."
    )


class DocumentMailNotConfiguredError(EmailDeliveryUnavailableError):
    """No EEA outbound document mail provider is configured (HTTP 503)."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(_default_not_configured_message() if message is None else message)


class EeaDocMailSettings(BaseSettings):
    """Runtime settings for the EEA outbound document email client.

    Reads only ``EEA_DOC_MAIL_*`` variables and deliberately never inspects
    ``SMTP_*``, ``CLOUDFLARE_*``, or ``MAIL_FROM`` so account mail cannot
    silently leak into document delivery.
    """

    model_config = SettingsConfigDict(
        env_file=None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    eea_doc_mail_smtp_host: str | None = None
    eea_doc_mail_smtp_port: int = 587
    eea_doc_mail_smtp_username: str | None = None
    eea_doc_mail_smtp_password: SecretStr | None = None
    eea_doc_mail_smtp_from: str | None = None
    eea_doc_mail_smtp_from_name: str = Field(default_factory=brand_name)
    eea_doc_mail_smtp_use_tls: bool = True
    eea_doc_mail_smtp_timeout_seconds: float = 20.0

    eea_doc_mail_http_url: str | None = None
    eea_doc_mail_http_api_key: SecretStr | None = None
    eea_doc_mail_api_key: SecretStr | None = None
    eea_doc_mail_http_from: str | None = None
    eea_doc_mail_from: str | None = None
    eea_doc_mail_http_timeout_seconds: float = 20.0

    @field_validator(
        "eea_doc_mail_smtp_host",
        "eea_doc_mail_smtp_username",
        "eea_doc_mail_smtp_from",
        "eea_doc_mail_http_url",
        "eea_doc_mail_http_from",
        "eea_doc_mail_from",
        mode="before",
    )
    @classmethod
    def _blank_str_is_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @field_validator("eea_doc_mail_smtp_from_name", mode="before")
    @classmethod
    def _blank_from_name_uses_brand(cls, value: object) -> object:
        if value is None:
            return brand_name()
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or brand_name()
        return value

    @field_validator(
        "eea_doc_mail_smtp_password",
        "eea_doc_mail_http_api_key",
        "eea_doc_mail_api_key",
        mode="before",
    )
    @classmethod
    def _blank_secret_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def effective_smtp_from(self) -> str | None:
        return self.eea_doc_mail_smtp_from or self.eea_doc_mail_from

    @property
    def effective_http_from(self) -> str | None:
        return self.eea_doc_mail_http_from or self.eea_doc_mail_smtp_from or self.eea_doc_mail_from

    @property
    def effective_http_api_key(self) -> str | None:
        secret = self.eea_doc_mail_http_api_key or self.eea_doc_mail_api_key
        if secret is None:
            return None
        val = secret.get_secret_value().strip()
        return val or None

    @property
    def smtp_configured(self) -> bool:
        return bool(self.eea_doc_mail_smtp_host and self.effective_smtp_from)

    @property
    def http_configured(self) -> bool:
        return bool(
            self.eea_doc_mail_http_url and self.effective_http_api_key and self.effective_http_from
        )


def get_eea_doc_mail_settings() -> EeaDocMailSettings:
    """Load EEA document mail settings, honoring the same ``env_file`` policy as core Settings."""
    if Settings.model_config.get("env_file") is None:
        return EeaDocMailSettings(_env_file=None)
    env_files = active_env_files()
    return EeaDocMailSettings(_env_file=env_files if env_files else None)


def is_eea_doc_mail_configured(settings: EeaDocMailSettings | None = None) -> bool:
    """Whether an EEA-compliant SMTP or HTTP document mail transport is configured."""
    resolved = settings if settings is not None else get_eea_doc_mail_settings()
    return resolved.smtp_configured or resolved.http_configured


def eea_doc_mail_provider(
    settings: EeaDocMailSettings | None = None,
) -> Literal["smtp", "http", "none"]:
    """Which EEA document transport is active (SMTP takes precedence over HTTP)."""
    resolved = settings if settings is not None else get_eea_doc_mail_settings()
    if resolved.smtp_configured:
        return "smtp"
    if resolved.http_configured:
        return "http"
    return "none"


@dataclass(frozen=True, slots=True)
class DocumentAttachment:
    """A binary file attached to an outbound business document email."""

    filename: str
    data: bytes
    content_type: str = "application/pdf"


@dataclass(frozen=True, slots=True)
class InlineImage:
    """An inline CID image embedded inside an HTML email via ``multipart/related``."""

    content_id: str
    filename: str
    data: bytes
    content_type: str = "image/jpeg"


@dataclass(frozen=True, slots=True)
class DocumentMailResult:
    """Result of one EEA outbound document email attempt, paired with its audit log row."""

    log: DocumentEmailLog
    sent: bool
    provider: Literal["smtp", "http"]
    error: str | None = None
    partial_refusals: int = 0
