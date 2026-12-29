"""Pass 2 security & correctness regression tests for ``be-aksjonaer``.

Covers:
1. Post-I/O TOCTOU re-verification on ``POST /aksjonaer/hent-fra-register``
   (session revocation, membership demotion, company closure, mandatory 2FA
   enabled mid-I/O, agent-key revocation / company agent-access disable, and
   company orgnr change, resolving the cross-part handoff from ``be-ledger-core``).
2. Post-I/O TOCTOU re-verification on ``POST /aksjonaer/prefill`` (session
   revocation, orgnr change, and Altinn systembruker revocation mid-I/O).
3. Post-I/O TOCTOU re-verification & fresh ORM reload on ``POST /aksjonaer/send``
   (session revocation, company closure, systembruker revocation, and live
   ``company.name`` propagation into Hovedskjema XML).
4. PostgreSQL ``int32`` (``int4``) bounds on all path/body IDs and service lookups.
5. NUL byte (``\\x00``) rejection across all request bodies, details, and query params.
6. Extreme negative-exponent ``Decimal`` normalization (``1e-50000``, ``0e-50000``)
   before ORM persistence (preventing PostgreSQL ``NUMERIC`` wire-scale 500s).
7. RF-1086 XML/ZIP prefill hardening: non-digit orgnr bypass prevention,
   concatenated ``<Skjema>`` root count cap, ZIP entry count cap, and single-ID
   shareholder invariant.
8. RF-1086 XSD & validation hardening: Post 9 ``PosHeltall15`` floor,
   withholding-tax country/rate XSD & finding validation, ``_clean_event_details``
   strict primitive/length checks, and Brreg ``register_prefill`` bigint/par bounds.
"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from lxml import etree
from sqlalchemy import select, update

from myntos.aksjonaer import compute, register_prefill, service, xmlwriter
from myntos.aksjonaer.errors import (
    AksjonaerFilingNotFoundError,
    InvalidAksjonaerDataError,
    ShareClassNotFoundError,
    ShareEventNotFoundError,
    ShareholderNotFoundError,
)
from myntos.aksjonaer.models import ShareClass, Shareholder
from myntos.api.v1 import aksjonaer as aksjonaer_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    OrganizationRole,
    UserSession,
)
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot
from myntos.integrations import brreg
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from tests.conftest import agent_header, write
from tests.test_aksjonaer_api import (
    ORGNR,
    SIBLING_ORGNR,
    TENOR_FNR_1,
    _approve_systembruker,
    _as_company,
    _configure_altinn_and_ske,
    _seed_register,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "aksjonaer"
HOVED_XSD = etree.XMLSchema(
    etree.parse(str(FIXTURES_DIR / "aksjonaerregisteroppgaveHovedskjema.xsd"))
)
UNDER_XSD = etree.XMLSchema(
    etree.parse(str(FIXTURES_DIR / "aksjonaerregisteroppgaveUnderskjema.xsd"))
)


def _brreg_unit(orgnr: str = ORGNR) -> brreg.RegisteredUnit:
    return brreg.RegisteredUnit(
        orgnr=orgnr,
        name="Fjord Tech AS",
        organisation_form="AS",
        organisation_form_description="Aksjeselskap",
        address_line="Bryggen 5",
        postal_code="5003",
        city="BERGEN",
        registered_in_vat_register=False,
        registered_in_foretaksregisteret=True,
        bankrupt=False,
        under_liquidation=False,
        established_on="2025-01-15",
        capital=brreg.Capital(amount="30000.00", currency="NOK", shares=3000),
    )


def _dummy_company() -> Any:
    return SimpleNamespace(
        id=1,
        orgnr=ORGNR,
        name="Test AS",
        organisation_form="AS",
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        email="post@test.example",
        phone=None,
    )


def _dummy_holder(hid: int = 1, **overrides: Any) -> Any:
    data: dict[str, Any] = {
        "id": hid,
        "kind": "person",
        "name": "Kari Nordmann",
        "national_id": TENOR_FNR_1,
        "orgnr": None,
        "foreign_id": None,
        "address": None,
        "postal_code": None,
        "city": None,
        "country_code": "NO",
        "email": None,
        "is_own_shares": False,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


# --- 1. Post-I/O TOCTOU on POST /aksjonaer/hent-fra-register --------------------


@pytest.mark.parametrize(
    ("mutation_kind", "expected_status", "expected_code"),
    [
        ("revoke_session", 401, None),
        ("demote_viewer", 403, "permission_denied"),
        ("close_company", 404, "company_not_found"),
        ("enable_2fa", 403, "two_factor_required"),
        ("change_orgnr", 409, "company_orgnr_locked"),
    ],
)
def test_hent_fra_register_blocks_writes_after_post_io_state_change(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    mutation_kind: str,
    expected_status: int,
    expected_code: str | None,
) -> None:
    """Resolve be-ledger-core handoff: re-verify live auth/2FA/company/orgnr after Brreg I/O."""
    company = _as_company(client)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def mutating_lookup(target: str) -> brreg.RegisteredUnit:
        async with sessions() as db:
            if mutation_kind == "revoke_session":
                await db.execute(update(UserSession).values(revoked_at=datetime.now(UTC)))
            elif mutation_kind == "demote_viewer":
                await db.execute(
                    update(CompanyMembership)
                    .where(CompanyMembership.company_id == cid)
                    .values(role=OrganizationRole.VIEWER)
                )
            elif mutation_kind == "close_company":
                await db.execute(
                    update(Company).where(Company.id == cid).values(closed_at=datetime.now(UTC))
                )
            elif mutation_kind == "enable_2fa":
                db.add(
                    CompanySecurityPolicy(
                        company_id=cid,
                        require_2fa_all=True,
                        require_2fa_accountants=True,
                        updated_at=datetime.now(UTC),
                    )
                )
            elif mutation_kind == "change_orgnr":
                await db.execute(
                    update(Company).where(Company.id == cid).values(orgnr=SIBLING_ORGNR)
                )
            await db.commit()
        return _brreg_unit(target)

    async def empty_roles(target: str, *, parent_orgnr: str | None = None) -> list[brreg.Role]:
        del target, parent_orgnr
        return []

    monkeypatch.setattr(brreg, "lookup_unit", mutating_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", empty_roles)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hent-fra-register",
        json={"aar": 2026, "opprett_aksjeklasse": True},
    )
    assert res.status_code == expected_status, res.text
    if expected_code is not None:
        assert res.json()["code"] == expected_code

    # Confirm zero register snapshot and zero share classes were persisted.
    async def verify_clean() -> tuple[int, int]:
        async with sessions() as db:
            snaps = list(
                await db.scalars(
                    select(CompanyRegisterSnapshot).where(CompanyRegisterSnapshot.company_id == cid)
                )
            )
            classes = list(await db.scalars(select(ShareClass).where(ShareClass.company_id == cid)))
            return len(snaps), len(classes)

    assert client.portal is not None
    assert client.portal.call(verify_clean) == (0, 0)


@pytest.mark.parametrize("revoke_mode", ["revoke_key", "disable_agent_access"])
def test_hent_fra_register_blocks_revoked_agent_key_after_brreg_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    revoke_mode: str,
) -> None:
    company = _as_company(client)
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read", "write"))
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def mutating_lookup(target: str) -> brreg.RegisteredUnit:
        async with sessions() as db:
            if revoke_mode == "revoke_key":
                await db.execute(
                    update(AgentKey)
                    .where(AgentKey.company_id == cid)
                    .values(revoked_at=datetime.now(UTC))
                )
            else:
                await db.execute(
                    update(Company).where(Company.id == cid).values(agent_access_enabled=False)
                )
            await db.commit()
        return _brreg_unit(target)

    async def empty_roles(target: str, *, parent_orgnr: str | None = None) -> list[brreg.Role]:
        del target, parent_orgnr
        return []

    monkeypatch.setattr(brreg, "lookup_unit", mutating_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", empty_roles)

    res = client.post(
        f"/api/v1/companies/{cid}/aksjonaer/hent-fra-register",
        json={"aar": 2026, "opprett_aksjeklasse": True},
        headers=headers,
    )
    expected_status = 400 if revoke_mode == "revoke_key" else 403
    assert res.status_code == expected_status, res.text
    expected = "agent_key_stopped" if revoke_mode == "revoke_key" else "agent_access_disabled"
    assert res.json()["code"] == expected

    async def count_rows() -> tuple[int, int]:
        async with sessions() as db:
            snaps = list(
                await db.scalars(
                    select(CompanyRegisterSnapshot).where(CompanyRegisterSnapshot.company_id == cid)
                )
            )
            classes = list(await db.scalars(select(ShareClass).where(ShareClass.company_id == cid)))
            return len(snaps), len(classes)

    assert client.portal is not None
    assert client.portal.call(count_rows) == (0, 0)


# --- 2. Post-I/O TOCTOU on POST /aksjonaer/prefill ------------------------------


@pytest.mark.parametrize(
    ("mutation_kind", "expected_status", "expected_code"),
    [
        ("revoke_session", 401, None),
        ("change_orgnr", 409, "company_orgnr_locked"),
        ("revoke_sysuser", 409, "system_user_not_approved"),
    ],
)
def test_fetch_prefill_blocks_import_after_post_io_state_change(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    mutation_kind: str,
    expected_status: int,
    expected_code: str | None,
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    company = _as_company(client)
    cid = company["id"]
    _approve_systembruker(client, cid, monkeypatch)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    valid_hoved = (
        '<Skjema skjemanummer="890" blankettnummer="RF-1086">'
        "<GenerellInformasjon-grp-2587><Selskap-grp-2588>"
        f"<EnhetOrganisasjonsnummer-datadef-18>{ORGNR}</EnhetOrganisasjonsnummer-datadef-18>"
        "<AksjeType-datadef-17659>01</AksjeType-datadef-17659>"
        "<Inntektsar-datadef-692>2026</Inntektsar-datadef-692>"
        "</Selskap-grp-2588></GenerellInformasjon-grp-2587>"
        "<Selskapsopplysninger-grp-2589>"
        "<AksjerMvAntallFjoraret-datadef-29166>100</AksjerMvAntallFjoraret-datadef-29166>"
        "<AksjeMvPalydendeFjoraret-datadef-23944>300</AksjeMvPalydendeFjoraret-datadef-23944>"
        "<AksjekapitalISINAksjetypeFjoraret-datadef-17663>30000"
        "</AksjekapitalISINAksjetypeFjoraret-datadef-17663>"
        "<AksjekapitalInnbetaltFjoraret-datadef-8020>30000"
        "</AksjekapitalInnbetaltFjoraret-datadef-8020>"
        "</Selskapsopplysninger-grp-2589></Skjema>"
    )

    class MutatingTokenProvider:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            async with sessions() as db:
                if mutation_kind == "revoke_session":
                    await db.execute(update(UserSession).values(revoked_at=datetime.now(UTC)))
                elif mutation_kind == "change_orgnr":
                    await db.execute(
                        update(Company).where(Company.id == cid).values(orgnr=SIBLING_ORGNR)
                    )
                elif mutation_kind == "revoke_sysuser":
                    await db.execute(
                        update(CompanySystemUser)
                        .where(CompanySystemUser.company_id == cid)
                        .values(status="rejected")
                    )
                await db.commit()
            return "stub-mp-token"

    monkeypatch.setattr(aksjonaer_api, "get_token_provider", MutatingTokenProvider)
    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    json={
                        "totalItems": 1,
                        "totalPages": 1,
                        "currentPage": 0,
                        "oppgaveStatus": "GODKJENT",
                        "dokumenter": [
                            {"aksjeklasse": "01", "namespace": "", "dokument": valid_hoved}
                        ],
                    },
                )
            )
        ),
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/prefill",
        json={"aar": 2026},
    )
    assert res.status_code == expected_status, res.text
    if expected_code is not None:
        assert res.json()["code"] == expected_code

    async def count_classes() -> int:
        async with sessions() as db:
            return len(
                list(await db.scalars(select(ShareClass).where(ShareClass.company_id == cid)))
            )

    assert client.portal is not None
    assert client.portal.call(count_classes) == 0


# --- 3. Post-I/O TOCTOU & fresh company reload on POST /aksjonaer/send ----------


@pytest.mark.parametrize(
    ("mutation_kind", "expected_status", "expected_code"),
    [
        ("revoke_session", 401, None),
        ("close_company", 404, "company_not_found"),
        ("revoke_sysuser", 409, "system_user_not_approved"),
    ],
)
def test_send_aksjonaer_blocks_submission_after_post_token_state_change(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    mutation_kind: str,
    expected_status: int,
    expected_code: str | None,
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(2027, 1, 15))
    company = _as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid)
    _approve_systembruker(client, cid, monkeypatch)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    skatteetaten_called = False

    class MutatingTokenProvider:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            async with sessions() as db:
                if mutation_kind == "revoke_session":
                    await db.execute(update(UserSession).values(revoked_at=datetime.now(UTC)))
                elif mutation_kind == "close_company":
                    await db.execute(
                        update(Company).where(Company.id == cid).values(closed_at=datetime.now(UTC))
                    )
                elif mutation_kind == "revoke_sysuser":
                    await db.execute(
                        update(CompanySystemUser)
                        .where(CompanySystemUser.company_id == cid)
                        .values(status="rejected")
                    )
                await db.commit()
            return "stub-mp-token"

    async def fail_if_called(*args: Any, **kwargs: Any) -> str:
        nonlocal skatteetaten_called
        del args, kwargs
        skatteetaten_called = True
        return "unexpected-call"

    monkeypatch.setattr(aksjonaer_api, "get_token_provider", MutatingTokenProvider)
    monkeypatch.setattr(ske_aksjonaer, "submit_hovedskjema", fail_if_called)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == expected_status, res.text
    if expected_code is not None:
        assert res.json()["code"] == expected_code
    assert skatteetaten_called is False


def test_send_aksjonaer_reloads_fresh_company_name_after_token_fetch(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(2027, 1, 15))
    company = _as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid)
    _approve_systembruker(client, cid, monkeypatch)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    captured_xml: list[str] = []

    class RenamingTokenProvider:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            async with sessions() as db:
                await db.execute(
                    update(Company).where(Company.id == cid).values(name="Fjord Tech Nytt Navn AS")
                )
                await db.commit()
            return "stub-mp-token"

    async def fake_hoved(token: str, *, xml: str, **kwargs: Any) -> str:
        del token, kwargs
        captured_xml.append(xml)
        return "11111111-2222-3333-4444-555555555555"

    async def fake_under(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    async def fake_confirm(*args: Any, **kwargs: Any) -> ske_aksjonaer.Leveransebekreftelse:
        del args, kwargs
        return ske_aksjonaer.Leveransebekreftelse(
            leveranse_referanse="ref-1", dialog_id="dlg-1", forsendelse_id="fors-1"
        )

    monkeypatch.setattr(aksjonaer_api, "get_token_provider", RenamingTokenProvider)
    monkeypatch.setattr(ske_aksjonaer, "submit_hovedskjema", fake_hoved)
    monkeypatch.setattr(ske_aksjonaer, "submit_underskjema", fake_under)
    monkeypatch.setattr(ske_aksjonaer, "confirm_submission", fake_confirm)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == 200, res.text
    assert len(captured_xml) == 1
    assert "Fjord Tech Nytt Navn AS" in captured_xml[0]


# --- 4. PostgreSQL int32 bounds & 5. NUL byte rejection -------------------------


def test_int32_id_bounds_and_nul_byte_rejection_return_422(client: TestClient) -> None:
    company = _as_company(client)
    cid = company["id"]
    sc_id, h1_id, _ = _seed_register(client, cid)
    overflow_id = 9_999_999_999

    # Path parameter int32 bounds
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser/{overflow_id}",
            json={"name": "Ny"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser/{overflow_id}",
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer/{overflow_id}",
            json={"name": "Ny"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer/{overflow_id}",
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/aksjonaer/hendelser/{overflow_id}",
        ).status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/aksjonaer/innsendinger/{overflow_id}").status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/aksjonaer/innsendinger/{overflow_id}/dokument"
        ).status_code
        == 422
    )

    # Body ID int32 bounds
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
            json={
                "kind": "person",
                "name": "Test",
                "opening_holdings": {str(overflow_id): 10},
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/hendelser",
            json={
                "share_class_id": overflow_id,
                "event_type": "utbytte",
                "event_date": "2026-06-01",
                "lines": [],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/hendelser",
            json={
                "share_class_id": sc_id,
                "event_type": "utbytte",
                "event_date": "2026-06-01",
                "lines": [{"shareholder_id": overflow_id, "shares": 10}],
            },
        ).status_code
        == 422
    )

    # NUL byte rejections across text fields, details, and query params
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
            json={"code": "02", "name": "A\x00aksjer"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/aksjonaerer",
            json={"kind": "person", "name": "Kari\x00Nordmann"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/hendelser",
            json={
                "share_class_id": sc_id,
                "event_type": "utbytte",
                "event_date": "2026-06-01",
                "description": "Utbytte\x00test",
                "lines": [],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/hendelser",
            json={
                "share_class_id": sc_id,
                "event_type": "utbytte",
                "event_date": "2026-06-01",
                "details": {"event_time": "12:00:00\x00"},
                "lines": [],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/aksjonaer/send",
            json={
                "aar": 2026,
                "share_class_id": sc_id,
                "contact_email": "post@example.no\x00",
                "bekreftet": True,
            },
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/aksjonaer/innsendinger/1/dokument",
            params={"type": "bad\x00type"},
        ).status_code
        == 422
    )
    assert h1_id > 0


def test_service_lookups_reject_out_of_range_int32_as_not_found(client: TestClient) -> None:
    company = _as_company(client)
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def check_direct() -> None:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            with pytest.raises(ShareClassNotFoundError):
                await service.get_share_class(db, comp, 9_999_999_999)
            with pytest.raises(ShareholderNotFoundError):
                await service.get_shareholder(db, comp, 9_999_999_999)
            with pytest.raises(ShareEventNotFoundError):
                await service.get_event(db, comp, 9_999_999_999)
            with pytest.raises(AksjonaerFilingNotFoundError):
                await service.get_filing(db, comp, 9_999_999_999)

    assert client.portal is not None
    client.portal.call(check_direct)


# --- 6. Extreme negative-exponent Decimal clamping before ORM persistence -------


def test_extreme_negative_exponent_decimals_are_quantized_before_db_write(
    client: TestClient,
) -> None:
    company = _as_company(client)
    cid = company["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/aksjeklasser",
        json={
            "code": "01",
            "name": "Ordinære aksjer",
            "opening_shares": 100,
            "opening_par_value": "1e-50000",
            "opening_share_capital": "0e-50000",
            "opening_paid_in_capital": "-1e-50000",
            "opening_paid_in_premium": "1e-50000",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert Decimal(body["opening_par_value"]) == Decimal("0.000000")
    assert Decimal(body["opening_share_capital"]) == Decimal("0.00")
    assert Decimal(body["opening_paid_in_capital"]) == Decimal("0.00")
    assert Decimal(body["opening_paid_in_premium"]) == Decimal("0.00")
    assert "E-" not in body["opening_par_value"].upper()
    assert "E-" not in body["opening_share_capital"].upper()


# --- 7. RF-1086 XML/ZIP prefill & import hardening ------------------------------


def test_prefill_xml_parser_blocks_nondigit_orgnr_root_fanout_zip_entries_and_dual_ids(
    client: TestClient,
) -> None:
    # 7a. Non-digit EnhetOrganisasjonsnummer must NOT bypass expected_orgnr check.
    bad_org_xml = (
        '<Skjema skjemanummer="890" blankettnummer="RF-1086">'
        "<GenerellInformasjon-grp-2587><Selskap-grp-2588>"
        "<EnhetOrganisasjonsnummer-datadef-18>NOT-A-NUMBER</EnhetOrganisasjonsnummer-datadef-18>"
        "<AksjeType-datadef-17659>01</AksjeType-datadef-17659>"
        "<Inntektsar-datadef-692>2026</Inntektsar-datadef-692>"
        "</Selskap-grp-2588></GenerellInformasjon-grp-2587>"
        "</Skjema>"
    )
    with pytest.raises(InvalidAksjonaerDataError):
        xmlwriter.parse_prefill_documents(
            [(None, bad_org_xml)], for_year=2026, expected_orgnr=ORGNR, strict=True
        )

    # 7b. Concatenated <Skjema> roots cannot bypass _MAX_UPLOAD_XML_DOCS cap.
    one_frag = '<Skjema skjemanummer="923" blankettnummer="RF-1086-U"></Skjema>'
    with pytest.raises(InvalidAksjonaerDataError):
        xmlwriter.parse_prefill_documents([(None, one_frag * 501)], for_year=2026, strict=True)

    # 7c. ZIP archive with > 5000 non-XML entries is rejected before unbounded iteration.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx in range(5001):
            zf.writestr(f"junk/{idx}.txt", b"")
    with pytest.raises(InvalidAksjonaerDataError, match="5000"):
        xmlwriter.extract_xml_documents_from_uploads([("many.zip", buf.getvalue())])

    # 7d. RF-1086-U containing BOTH FNR and orgnr persists ONLY the primary identifier.
    dual_id_xml = (
        '<Skjema skjemanummer="923" blankettnummer="RF-1086-U">'
        "<SelskapsOgAksjonaropplysninger-grp-3987>"
        "<Selskapsidentifikasjon-grp-3986>"
        f"<EnhetOrganisasjonsnummer-datadef-18>{ORGNR}</EnhetOrganisasjonsnummer-datadef-18>"
        "<AksjeType-datadef-17659>01</AksjeType-datadef-17659>"
        "<Inntektsar-datadef-692>2026</Inntektsar-datadef-692>"
        "</Selskapsidentifikasjon-grp-3986>"
        "<NorskUtenlandskAksjonar-grp-3988>"
        f"<AksjonarFodselsnummer-datadef-1156>{TENOR_FNR_1}</AksjonarFodselsnummer-datadef-1156>"
        f"<AksjonarOrganisasjonsnummer-datadef-7597>{SIBLING_ORGNR}"
        "</AksjonarOrganisasjonsnummer-datadef-7597>"
        "<AksjonarNavn-datadef-1153>Kari Nordmann</AksjonarNavn-datadef-1153>"
        "<AksjonarLandkode-datadef-17740>NO</AksjonarLandkode-datadef-17740>"
        "</NorskUtenlandskAksjonar-grp-3988>"
        "</SelskapsOgAksjonaropplysninger-grp-3987>"
        "<AntallAksjerUtbytteOgTilbakebetalingAvTidligereInnbetaltKapit-grp-3990>"
        "<AntallAksjerPerAksjonar-grp-3989>"
        "<AksjerAntallFjoraret-datadef-29168>100</AksjerAntallFjoraret-datadef-29168>"
        "</AntallAksjerPerAksjonar-grp-3989>"
        "</AntallAksjerUtbytteOgTilbakebetalingAvTidligereInnbetaltKapit-grp-3990>"
        "</Skjema>"
    )
    company = _as_company(client)
    cid = company["id"]
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/importer-xml",
        files=[("files", ("dual.xml", dual_id_xml.encode("utf-8"), "application/xml"))],
    )
    assert imp.status_code == 200, imp.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def load_holder() -> tuple[str, str | None, str | None, str | None]:
        async with sessions() as db:
            h = await db.scalar(select(Shareholder).where(Shareholder.company_id == cid))
            assert h is not None
            return h.kind, h.national_id, h.orgnr, h.foreign_id

    assert client.portal is not None
    assert client.portal.call(load_holder) == ("person", TENOR_FNR_1, None, None)


# --- 8. RF-1086 XSD, _clean_event_details, and Brreg bounds ---------------------


def test_hovedskjema_post9_pos_floor_and_underskjema_withholding_validation() -> None:
    comp = _dummy_company()
    h1 = _dummy_holder(1)

    # 8a. Post 9 preview with 0 shares must still satisfy PosHeltall15 (>= 1).
    ev_zero = SimpleNamespace(
        id=1,
        event_type="stiftelse",
        subtype="N",
        event_date=date(2026, 1, 10),
        description=None,
        total_shares=0,
        par_value_after=Decimal("1"),
        total_amount=Decimal("0.00"),
        premium_amount=None,
        amount_per_share=None,
        details=None,
        lines=[],
    )
    sc_zero = SimpleNamespace(
        id=1,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=None,
        opening_shares=0,
        opening_par_value=Decimal("0"),
        opening_share_capital=Decimal("0.00"),
        opening_paid_in_capital=Decimal("0.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[],
        events=[ev_zero],
    )
    cy_zero = compute.compute_year(
        company=comp,
        year=2026,
        share_classes=[sc_zero],  # type: ignore[list-item]
        shareholders=[h1],
        contact_email="post@test.example",
    )
    hoved_xml = xmlwriter.build_hovedskjema(
        cy_zero.classes[0], comp, xmlwriter.ContactInfo(email="post@test.example")
    )
    HOVED_XSD.assertValid(etree.fromstring(hoved_xml.encode("utf-8")))

    # 8b. Malformed withholding tax country/rate emits blocking findings AND XSD-safe XML.
    ev_bad_wt = SimpleNamespace(
        id=2,
        event_type="utbytte",
        subtype="Y",
        event_date=date(2026, 6, 1),
        description=None,
        total_shares=None,
        par_value_after=None,
        total_amount=Decimal("1000.00"),
        premium_amount=None,
        amount_per_share=Decimal("10"),
        details=None,
        lines=[
            SimpleNamespace(
                id=2,
                shareholder_id=1,
                role="mottaker",
                shares=100,
                amount=Decimal("1000.00"),
                paid_in_premium=None,
                withholding_tax=Decimal("150.00"),
                withholding_tax_rate=150,
                withholding_tax_country="USA",
                counterparty_national_id=None,
                counterparty_orgnr=None,
            )
        ],
    )
    sc_wt = SimpleNamespace(
        id=2,
        code="01",
        name="Ordinære aksjer",
        isin=None,
        opening_year=2025,
        opening_shares=100,
        opening_par_value=Decimal("300"),
        opening_share_capital=Decimal("30000.00"),
        opening_paid_in_capital=Decimal("30000.00"),
        opening_paid_in_premium=Decimal("0.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=100)],
        events=[ev_bad_wt],
    )
    cy_wt = compute.compute_year(
        company=comp,
        year=2026,
        share_classes=[sc_wt],  # type: ignore[list-item]
        shareholders=[h1],
        contact_email="post@test.example",
    )
    codes = {f.code for f in cy_wt.classes[0].findings}
    assert "kildeskatt_ugyldig_prosent" in codes
    assert "kildeskatt_ugyldig_landkode" in codes
    under_xml = xmlwriter.build_underskjema(
        cy_wt.classes[0], cy_wt.classes[0].shareholders[0], comp
    )
    under_doc = etree.fromstring(under_xml.encode("utf-8"))
    UNDER_XSD.assertValid(under_doc)
    assert under_doc.findtext(".//KildeskattLandkode-datadef-17744") is None


def test_clean_event_details_and_register_prefill_bounds() -> None:
    with pytest.raises(InvalidAksjonaerDataError):
        service._clean_event_details({"counterparty_orgnr": ["910000004"]})
    with pytest.raises(InvalidAksjonaerDataError):
        service._clean_event_details({"counterparty_par_value": {"nested": 1}})
    with pytest.raises(InvalidAksjonaerDataError):
        service._clean_event_details({"counterparty_par_value": "1" + "0" * 100})

    huge = register_prefill.build_register_prefill(
        unit={"capital": {"amount": "30000.00", "currency": "NOK", "shares": 10**25}},
        roles=[],
        fetched_at=datetime.now(UTC),
        year=2026,
    )
    assert huge.shares is None
    assert huge.par_value is None

    huge_par = register_prefill.build_register_prefill(
        unit={"capital": {"amount": "10000000000000.00", "currency": "NOK", "shares": 1}},
        roles=[],
        fetched_at=datetime.now(UTC),
        year=2026,
    )
    assert huge_par.par_value is None
    assert huge_par.par_value_exact is False
