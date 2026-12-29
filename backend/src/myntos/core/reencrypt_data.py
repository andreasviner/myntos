"""Encrypt existing legacy plaintext database fields or rotate ``DATA_ENCRYPTION_KEY``.

Run from ``backend/``:

    uv run python -m myntos.core.reencrypt_data           # dry-run (default)
    uv run python -m myntos.core.reencrypt_data --apply   # encrypt plaintext / rotate KEK

Processes every :class:`~myntos.core.field_crypto.EncryptedText` column directly
using parameterized SQL updates without ever logging field contents or PII.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.config import Settings, get_settings
from myntos.core.field_crypto import FieldCipher, resolve_field_cipher
from myntos.db.session import dispose_engine, get_session_factory
from myntos.domain.lonn import pii as payroll_pii
from myntos.domain.webhooks import crypto as webhook_crypto

logger = logging.getLogger(__name__)


def _has_webhook_key_env(settings: Settings) -> bool:
    return bool(
        settings.webhook_encryption_key.strip()
        or settings.totp_encryption_key.strip()
        or settings.government_token_key.strip()
    )


# Allowlisted (table, column, aad) triples matching every EncryptedText column.
ENCRYPTED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("employee", "bank_account", "employee.bank_account"),
    ("employee", "address_line", "employee.address_line"),
    ("absence_record", "notes", "absence_record.notes"),
    ("absence_record", "rejection_reason", "absence_record.rejection_reason"),
    ("commerce_connection", "credentials_encrypted", "commerce_connection.credentials_encrypted"),
    (
        "commerce_connection",
        "webhook_secret_encrypted",
        "commerce_connection.webhook_secret_encrypted",
    ),
    ("inntektsmelding_draft", "income_basis_note", "inntektsmelding_draft.income_basis_note"),
    ("inntektsmelding_draft", "nav_error_message", "inntektsmelding_draft.nav_error_message"),
    (
        "inntektsmelding_draft",
        "endring_aarsaker_json",
        "inntektsmelding_draft.endring_aarsaker_json",
    ),
    ("inntektsmelding_draft", "naturalytelser_json", "inntektsmelding_draft.naturalytelser_json"),
    (
        "inntektsmelding_draft",
        "refusjon_endringer_json",
        "inntektsmelding_draft.refusjon_endringer_json",
    ),
    ("nav_forespoersel", "periods_json", "nav_forespoersel.periods_json"),
    ("nav_forespoersel", "egenmeldinger_json", "nav_forespoersel.egenmeldinger_json"),
    ("nav_sykmelding", "employee_name", "nav_sykmelding.employee_name"),
    ("nav_sykmelding", "periods_json", "nav_sykmelding.periods_json"),
    ("nav_sykmelding", "egenmeldinger_json", "nav_sykmelding.egenmeldinger_json"),
    ("nav_sykmelding", "followup_note", "nav_sykmelding.followup_note"),
    ("skattemelding_filing", "request_xml", "skattemelding_filing.request_xml"),
    ("skattemelding_filing", "validation_xml", "skattemelding_filing.validation_xml"),
    ("skattemelding_validation_job", "request_xml", "skattemelding_validation_job.request_xml"),
    ("mva_filing", "melding_xml", "mva_filing.melding_xml"),
    ("mva_filing", "validation_xml", "mva_filing.validation_xml"),
    ("aarsregnskap_filing", "hovedskjema_xml", "aarsregnskap_filing.hovedskjema_xml"),
    ("aarsregnskap_filing", "underskjema_xml", "aarsregnskap_filing.underskjema_xml"),
    ("aksjonaer_filing", "hovedskjema_xml", "aksjonaer_filing.hovedskjema_xml"),
)


@dataclass
class FieldReencryptSummary:
    scanned: int = 0
    already_current: int = 0
    reencrypted: int = 0
    payroll_pii_scanned: int = 0
    payroll_pii_already_current: int = 0
    payroll_pii_reencrypted: int = 0
    webhooks_scanned: int = 0
    webhooks_already_current: int = 0
    webhooks_reencrypted: int = 0


async def reencrypt_fields(
    session: AsyncSession,
    *,
    cipher: FieldCipher | None,
    apply: bool = False,
    include_payroll_pii: bool = True,
    include_webhooks: bool = True,
) -> FieldReencryptSummary:
    """Encrypt legacy plaintext values or rotate ciphertexts across all encrypted stores.

    Covers:
    1. Every :class:`~myntos.core.field_crypto.EncryptedText` column in ``ENCRYPTED_COLUMNS``.
    2. Employee fødselsnummer ciphertext & HMACs (``reencrypt_employee_pii``).
    3. Webhook signing secrets (``reencrypt_webhook_secrets``).
    """
    summary = FieldReencryptSummary()
    if cipher is not None:
        for table, column, aad in ENCRYPTED_COLUMNS:
            # Table and column names come exclusively from ENCRYPTED_COLUMNS above.
            rows = (
                await session.execute(
                    text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")  # noqa: S608
                )
            ).all()
            for row_id, raw_value in rows:
                summary.scanned += 1
                if not isinstance(raw_value, str) or not cipher.needs_reencrypt(raw_value):
                    summary.already_current += 1
                    continue
                plaintext = cipher.decrypt(raw_value, aad=aad)
                sealed = cipher.encrypt(plaintext, aad=aad)
                if apply:
                    await session.execute(
                        text(f"UPDATE {table} SET {column} = :val WHERE id = :id"),  # noqa: S608
                        {"val": sealed, "id": row_id},
                    )
                summary.reencrypted += 1

    settings = get_settings()
    if include_payroll_pii and payroll_pii.is_pii_encryption_configured(settings):
        pii_res = await payroll_pii.reencrypt_employee_pii(session, settings=settings, apply=apply)
        summary.payroll_pii_scanned = pii_res.scanned
        summary.payroll_pii_already_current = pii_res.already_current
        summary.payroll_pii_reencrypted = pii_res.reencrypted

    if include_webhooks:
        if webhook_crypto.is_webhooks_configured(settings):
            wh_res = await webhook_crypto.reencrypt_webhook_secrets(
                session, settings=settings, apply=apply
            )
            summary.webhooks_scanned = wh_res.scanned
            summary.webhooks_already_current = wh_res.already_current
            summary.webhooks_reencrypted = wh_res.reencrypted
        elif _has_webhook_key_env(settings):
            logger.warning(
                "Skipping webhook secret re-encryption: configured webhook/fallback key is invalid"
            )

    if apply:
        await session.commit()
    return summary


async def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    cipher = resolve_field_cipher()
    has_pii = payroll_pii.is_pii_encryption_configured(settings)
    has_wh = webhook_crypto.is_webhooks_configured(settings)
    if cipher is None and not has_pii and not has_wh:
        print(
            "Error: no encryption key configured "
            "(set DATA_ENCRYPTION_KEY, STORAGE_ENCRYPTION_KEY, "
            "PAYROLL_PII_ENCRYPTION_KEY, WEBHOOK_ENCRYPTION_KEY, or GOVERNMENT_TOKEN_KEY).",
            file=sys.stderr,
        )
        return 2
    try:
        factory = get_session_factory()
        async with factory() as session:
            summary = await reencrypt_fields(session, cipher=cipher, apply=args.apply)
    finally:
        await dispose_engine()

    mode = "APPLIED" if args.apply else "DRY-RUN"
    print(
        f"[{mode}] fields(scanned={summary.scanned} current={summary.already_current} "
        f"reencrypted={summary.reencrypted}) "
        f"payroll_pii(scanned={summary.payroll_pii_scanned} "
        f"current={summary.payroll_pii_already_current} "
        f"reencrypted={summary.payroll_pii_reencrypted}) "
        f"webhooks(scanned={summary.webhooks_scanned} "
        f"current={summary.webhooks_already_current} "
        f"reencrypted={summary.webhooks_reencrypted})"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Encrypt legacy plaintext database fields or rotate DATA_ENCRYPTION_KEY."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit re-encrypted field values to the database (default is dry-run).",
    )
    args = parser.parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
