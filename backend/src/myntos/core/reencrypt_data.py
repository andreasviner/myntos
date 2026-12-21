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
import sys
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.field_crypto import FieldCipher, resolve_field_cipher
from myntos.db.session import dispose_engine, get_session_factory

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


async def reencrypt_fields(
    session: AsyncSession,
    *,
    cipher: FieldCipher,
    apply: bool = False,
) -> FieldReencryptSummary:
    """Encrypt legacy plaintext values or rotate ciphertexts to ``cipher.primary_kid``."""
    summary = FieldReencryptSummary()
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
    if apply:
        await session.commit()
    return summary


async def _run(args: argparse.Namespace) -> int:
    cipher = resolve_field_cipher()
    if cipher is None:
        print(
            "Error: no field encryption key configured "
            "(set DATA_ENCRYPTION_KEY, STORAGE_ENCRYPTION_KEY, "
            "PAYROLL_PII_ENCRYPTION_KEY, or GOVERNMENT_TOKEN_KEY).",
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
        f"[{mode}] scanned={summary.scanned} already_current={summary.already_current} "
        f"reencrypted={summary.reencrypted}"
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
