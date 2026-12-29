"""Regression tests for be-core-infra pass 4 security and bounds audit."""

from __future__ import annotations

from decimal import Decimal

import pytest

from myntos.core import amount_parse, doc_mail, security
from myntos.core.config import Settings, get_settings

pytestmark = pytest.mark.usefixtures("test_settings")


# --- 1. amount_parse.py: bounded error formatting for huge ints & Decimals ----


def test_amount_parse_rejects_huge_int_without_int_max_str_digits_crash() -> None:
    """Ints past bit_length cap raise the Norwegian range error without repr conversion."""
    with pytest.raises(ValueError, match=r"^beløpet er utenfor gyldig tallområde$"):
        amount_parse.parse_strict_decimal(10**5000)

    with pytest.raises(ValueError, match=r"^beløpet er utenfor gyldig tallområde$"):
        amount_parse.parse_strict_decimal(-(10**4000))


def test_amount_parse_rejects_huge_decimal_without_reflecting_unbounded_digits() -> None:
    """Oversized Decimal values raise a short range error without reflecting all digits."""
    huge_int_decimal = Decimal("1" + ("0" * 50_000))
    huge_frac_decimal = Decimal("1." + ("0" * 50_000))

    for value in (huge_int_decimal, huge_frac_decimal):
        with pytest.raises(ValueError) as exc_info:
            amount_parse.parse_strict_decimal(value)
        assert str(exc_info.value) == "beløpet er utenfor gyldig tallområde"


# --- 2. security.py: urlsplit CRLF/control/backslash origin sanitization ------


@pytest.mark.parametrize(
    "origin",
    [
        "https://myn\r\ntos.no",
        "https://myn\ttos.no",
        "https://myn\ntos.no",
        "https://myntos.no\x00",
        "https://myn\x85tos.no",
        "https://myn\u2028tos.no",
        "https://myntos.no\x85",
        "https://myntos.no\u2028",
        "https://myntos.no\\evil",
        "https://myntos.no evil",
    ],
)
def test_is_insecure_production_origin_rejects_crlf_controls_and_backslashes(
    origin: str,
) -> None:
    """urlsplit's silent CR/LF/TAB stripping must not admit malformed production origins."""
    assert security.is_insecure_production_origin(origin) is True

    prod = Settings(
        environment="production",
        database_url="postgresql+asyncpg://prod:secret@db.internal/myntos",
        frontend_base_url="https://myntos.no",
        cors_origins=["https://myntos.no", origin],
    )
    assert prod.all_cors_origins == ["https://myntos.no"]


def test_is_insecure_production_origin_still_allows_space_padded_https_origin() -> None:
    assert security.is_insecure_production_origin("  https://myntos.no  ") is False


# --- 3. doc_mail.py: HTTP relay URL rejects embedded CRLF/controls/backslash --


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0\r\n.0.1/send",
        "https://relay.eea\t.eu/send",
        "https://relay.eea.eu\\evil/send",
        "https://relay.eea.eu/send\u2028bad",
        "https://relay.eea.eu/has space",
    ],
)
async def test_doc_mail_http_rejects_url_with_embedded_controls_whitespace_or_backslash(
    bad_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://prod:secret@db.internal/myntos")
    get_settings.cache_clear()
    try:
        msg = doc_mail.build_document_mime_message(
            sender_email="faktura@post.myntos.no",
            sender_name="Fjord AS",
            recipient_email="kunde@sorvindu.no",
            subject="Faktura 1",
            text_body="Hei",
        )
        cfg = doc_mail.EeaDocMailSettings(
            eea_doc_mail_http_url=bad_url,
            eea_doc_mail_http_api_key="secret",
            eea_doc_mail_http_from="faktura@post.myntos.no",
        )
        with pytest.raises(RuntimeError, match="invalid EEA HTTP relay URL"):
            await doc_mail._deliver_http(
                message=msg,
                sender_email="faktura@post.myntos.no",
                recipient_email="kunde@sorvindu.no",
                subject="Faktura 1",
                text_body="Hei",
                html_body=None,
                attachments=(),
                settings=cfg,
            )
    finally:
        get_settings.cache_clear()
