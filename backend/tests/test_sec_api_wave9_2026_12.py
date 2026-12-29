"""Wave 9 security, lock-ordering, and i18n regression tests for FastAPI v1 routes."""

from __future__ import annotations

import asyncio
import inspect
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import mva_elsewhere, mva_filing, mva_helpers
from myntos.api.v1.aarsregnskap import signing_archive as aarsregnskap_signing
from myntos.api.v1.open_banking_ztl.schemas import CancelPsd2InstructionRequest
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.api.v1.skattemelding import submission as skattemelding_submission
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.bank.payment_models import BankPaymentInstruction
from myntos.domain.faktura.portal_delivery import staged_purring_ref_id
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.reise.models import TravelClaim
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company

ORG_A = "910000012"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _setup_company(client: TestClient, *, email: str) -> int:
    session = register(client, email=email, full_name="Wave9 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Wave9 Sikkerhet AS")
    return int(company["id"])


def test_filing_routes_follow_canonical_company_first_lock_and_release_before_http() -> None:
    """Item 5 + zero-tail: MVA, skattemelding, and aarsregnskap lock Company first & release I/O."""
    lock_src = inspect.getsource(mva_helpers.lock_company_and_mva_filing)
    assert "select(Company.id)" in lock_src
    assert lock_src.index("select(Company.id)") < lock_src.index("select(MvaFiling)")
    assert "populate_existing=True" in lock_src

    # mva_filing routes must not lock MvaFiling before Company and must release DB before HTTP.
    submit_src = inspect.getsource(mva_filing.submit_filing)
    assert "lock=True" not in submit_src

    feedback_src = inspect.getsource(mva_filing.fetch_feedback)
    assert "lock=True" not in feedback_src
    assert "release_db_before_io" in feedback_src
    assert feedback_src.index("release_db_before_io") < feedback_src.index("client.feedback")
    assert "lock_company_and_mva_filing" in feedback_src

    inner_submit_src = inspect.getsource(mva_filing._submit_validated_filing)
    assert "release_db_before_io" in inner_submit_src
    assert inner_submit_src.index("release_db_before_io") < inner_submit_src.index(
        "_call_exchange_id_porten_token"
    )
    assert inner_submit_src.index("make_pending_instance_marker") < inner_submit_src.index(
        "client.create_instance"
    )

    one_click_src = inspect.getsource(mva_filing.validate_and_submit_period)
    assert "with_for_update" not in one_click_src

    # Zero-tail: mva_elsewhere.withdraw must not lock MvaFiling before Company.
    withdraw_src = inspect.getsource(mva_elsewhere.withdraw_filed_elsewhere)
    assert "lock=True" not in withdraw_src

    # Zero-tail: skattemelding & aarsregnskap release DB before Altinn HTTP and lock Company first.
    skatt_fb_src = inspect.getsource(skattemelding_submission.fetch_feedback)
    assert "release_db_before_io" in skatt_fb_src
    assert skatt_fb_src.index("release_db_before_io") < skatt_fb_src.index("client.feedback")
    assert skatt_fb_src.index("lock_company_for_skattemelding_write") < skatt_fb_src.index(
        "select(SkattemeldingFiling)"
    )

    from myntos.api.v1.aarsregnskap import helpers as aarsregnskap_helpers

    aars_poll_src = inspect.getsource(aarsregnskap_signing.refresh_aarsregnskap_status)
    assert "release_db_before_io" in aars_poll_src
    assert aars_poll_src.index("release_db_before_io") < aars_poll_src.index("fetch_status")
    assert "lock_company_and_aarsregnskap_filing" in aars_poll_src
    aars_lock_src = inspect.getsource(aarsregnskap_helpers.lock_company_and_aarsregnskap_filing)
    assert aars_lock_src.index("select(Company.id)") < aars_lock_src.index("lock=True")

    aars_sign_src = inspect.getsource(aarsregnskap_signing.sign_aarsregnskap_filing)
    assert "release_db_before_io" in aars_sign_src
    assert aars_sign_src.index("release_db_before_io") < aars_sign_src.index(
        "_call_exchange_id_porten_token"
    )


def test_approval_drift_warning_is_localized_for_english_callers(client: TestClient) -> None:
    """Item 27: target_fingerprint drift warning translates cleanly on Accept-Language: en."""
    cid = _setup_company(client, email="wave9-drift-en@example.no")

    claim_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Opprinnelig kvittering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": oslo_today().isoformat(),
                    "description": "Kaffe",
                    "gross_amount": "75.00",
                }
            ],
        },
    )
    assert claim_res.status_code == 201, claim_res.text
    claim_id = int(claim_res.json()["id"])

    headers = agent_header(client, cid, scopes=("read", "write"))
    held = client.post(
        f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_id}/vedlegg",
        files={"file": ("kvittering.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
        headers=headers,
    )
    assert held.status_code == 202, held.text
    approval_id = int(held.json()["approval_id"])

    async def _mutate() -> None:
        async with _sessions(client)() as db:
            await db.execute(
                update(TravelClaim).where(TravelClaim.id == claim_id).values(title="Endret tittel")
            )
            await db.commit()

    asyncio.run(_mutate())

    en_res = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}",
        headers={"Accept-Language": "en"},
    )
    assert en_res.status_code == 200, en_res.text
    en_targets: list[str] = en_res.json()["target"]
    assert any(
        "Warning: The underlying record changed after this request was created" in line
        for line in en_targets
    ), en_targets
    assert not any("Grunnlaget er endret" in line for line in en_targets), en_targets

    nb_res = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}",
        headers={"Accept-Language": "nb"},
    )
    assert nb_res.status_code == 200, nb_res.text
    nb_targets: list[str] = nb_res.json()["target"]
    assert any("Advarsel: Grunnlaget er endret" in line for line in nb_targets), nb_targets


def test_cancel_psd2_allows_omitting_callback_url_for_local_dismissal(
    client: TestClient,
) -> None:
    """Item 9: omitting callback_url works for local dismissal, rejected for live ZTL cancel."""
    req = CancelPsd2InstructionRequest(confirm_dismiss_unconfirmed=True)
    assert req.callback_url is None

    cid = _setup_company(client, email="wave9-cancel-nocb@example.no")
    now = utc_now()

    async def _seed_instructions() -> tuple[int, int]:
        async with _sessions(client)() as db:
            unknown = BankPaymentInstruction(
                company_id=cid,
                provider="ztl",
                kind="domestic",
                external_payment_id=None,
                end_to_end_id="E2E-WAVE9-UNKNOWN",
                source_account="12345678903",
                source_currency="NOK",
                creditor_name="Leverandor AS",
                creditor_account="98765432100",
                creditor_country="NO",
                amount=Decimal("100.00"),
                currency="NOK",
                due_date=date(2026, 6, 1),
                status="Unknown",
                created_at=now,
                updated_at=now,
            )
            live = BankPaymentInstruction(
                company_id=cid,
                provider="ztl",
                kind="domestic",
                external_payment_id="ztl-live-pay-9",
                end_to_end_id="E2E-WAVE9-LIVE",
                source_account="12345678903",
                source_currency="NOK",
                creditor_name="Leverandor AS",
                creditor_account="98765432100",
                creditor_country="NO",
                amount=Decimal("200.00"),
                currency="NOK",
                due_date=date(2026, 6, 1),
                status="Scheduled",
                created_at=now,
                updated_at=now,
            )
            db.add_all([unknown, live])
            await db.commit()
            return int(unknown.id), int(live.id)

    unknown_id, live_id = asyncio.run(_seed_instructions())

    # Local dismissal succeeds with {"confirm_dismiss_unconfirmed": true} and NO callback_url.
    dismissed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{unknown_id}/avbryt",
        json={"confirm_dismiss_unconfirmed": True},
    )
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["cancellation_request_status"] == "DismissedLocally"
    assert dismissed.json()["instruction"]["status"] == "Cancelled"

    # Live ZTL payment cancellation without callback_url is refused cleanly with 422.
    live_no_cb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{live_id}/avbryt",
        json={},
    )
    assert live_no_cb.status_code == 422, live_no_cb.text
    assert live_no_cb.json()["code"] == "invalid_open_banking_request"


def test_email_log_api_decodes_stage_scoped_and_legacy_negative_ref_ids(
    client: TestClient,
) -> None:
    """Contract #274: GET /utsendelse/epost/logg decodes both stage-scoped and legacy sentinels."""
    cid = _setup_company(client, email="wave9-staged-decode@example.no")
    now = utc_now()

    async def _seed() -> None:
        async with _sessions(client)() as db:
            db.add_all(
                [
                    DocumentEmailLog(
                        company_id=cid,
                        document_kind=DocumentEmailKind.PURRING,
                        document_ref_id=staged_purring_ref_id(123, 2),
                        recipient_email="stage@example.no",
                        subject="Purring steg 2",
                        status=DocumentEmailStatus.SENDT,
                        sent_at=now,
                    ),
                    DocumentEmailLog(
                        company_id=cid,
                        document_kind=DocumentEmailKind.PURRING,
                        document_ref_id=-456,
                        recipient_email="legacy@example.no",
                        subject="Legacy purring",
                        status=DocumentEmailStatus.FEILET,
                        sent_at=now,
                    ),
                ]
            )
            await db.commit()

    asyncio.run(_seed())

    res = client.get(f"/api/v1/companies/{cid}/utsendelse/epost/logg")
    assert res.status_code == 200, res.text
    by_email = {row["recipient_email"]: row for row in res.json()}

    assert by_email["stage@example.no"]["document_ref_id"] is None
    assert by_email["stage@example.no"]["staged_sales_document_id"] == 123
    assert by_email["legacy@example.no"]["document_ref_id"] is None
    assert by_email["legacy@example.no"]["staged_sales_document_id"] == 456
