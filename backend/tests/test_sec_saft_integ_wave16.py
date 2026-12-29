"""Wave 16 behavioral regression suite for SAF-T and integration security/reliability fixes.

Covers fresh-audit-15 findings:
- #11: ``saft/jobs/lifecycle.py`` ``_mark_running_in_tx`` leak on nested-commit + outer-rollback
  or uncommitted session close / ``CancelledError``.
- #12: ``saft/formats/regnskap_dump.py`` single-year restore dropping ``min_year`` stored GL &
  party opening balances when ``min_year in ib_vouchers_by_year``.
- #77: strict ``200 <= status_code < 300`` checks rejecting ``3xx`` redirects across Ademico,
  Altinn Correspondence, Altinn Dialogporten, Brreg, Norges Bank, and ZTL.
- #78: bounded streaming HTTP reads via ``send_bounded_request`` (incl. gzip bombs) across ZTL,
  Ademico, Brreg, Norges Bank, and all 8 Altinn clients.
- #87: chunked ``IN`` queries in ``saft/documents.py`` and ``saft/jobs/lifecycle.py``.
- #88: cumulative XML-sniff entry & byte budgets across nested ZIPs in ``saft/reader/archives.py``.
- #89: ``regnskap_dump_restore.py`` filtering ``posted_at IS NOT NULL`` and
  ``reverses_transaction_pk IS NULL``.
- #90: independent GL/party ``base_year`` in ``dump_export/opening.py`` and popping zeroed
  years in ``dump_export/master_data.py``.
- #91: ``saft/archive.py`` ``keep()`` pre-uploading outside DB tx, shielding commits with
  ``run_uninterruptible``, and cleaning uncommitted orphan blobs on ``BaseException``.
- #161: ASCII-only digit regexes in ``integrations/_http_safety.py`` (and Altinn orgnr/party IDs).
- #162: ``saft/archive.py:path_of`` stripping non-printable chars before ``..`` filtering.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import io
import json
import uuid
import zipfile
from collections.abc import AsyncIterator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bank.errors import OpenBankingRemoteError
from myntos.domain.bilag.models import Attachment, VoucherExplanation
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountOpeningBalance,
    Company,
    Journal,
    Party,
    PartyOpeningBalance,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.integrations import _http_safety, brreg, norgesbank
from myntos.integrations.ademico import AdemicoUnavailableError
from myntos.integrations.ademico import auth as ademico_auth
from myntos.integrations.ademico import documents as ademico_documents
from myntos.integrations.ademico import transport as ademico_transport
from myntos.integrations.ademico.types import _BasicCredentials, _OAuth2Credentials
from myntos.integrations.altinn import (
    authorized_parties,
    client_delegations,
    correspondence,
    dialogporten,
    instances,
    systemregister,
    systemuser,
)
from myntos.integrations.altinn import tokens as altinn_tokens
from myntos.integrations.ztl import ZtlClient
from myntos.integrations.ztl import transport as ztl_transport
from myntos.integrations.ztl.types import ZtlCredentials
from myntos.saft import archive as saft_archive
from myntos.saft import documents, intake, printout
from myntos.saft.dump_export import common as dump_common
from myntos.saft.dump_export import master_data
from myntos.saft.dump_export import opening as dump_opening
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats import regnskap_dump, regnskap_dump_restore
from myntos.saft.jobs import lifecycle
from myntos.saft.jobs.state import _SETTLED as SAFT_SETTLED
from myntos.saft.jobs.state import _running as saft_running
from myntos.saft.models import (
    FileKind,
    ImportedDocument,
    ImportPurpose,
    ImportStatus,
    SaftImport,
    SaftImportFile,
)
from myntos.saft.reader import archives as saft_archives
from myntos.storage.base import StorageError
from myntos.storage.local import LocalDocumentStorage
from myntos.storage.working import LocalWorkingStore
from tests.test_cashflow_api import ORGNR, PDF_BYTES
from tests.test_saft_vedlegg import cover, pages_pdf
from tests.test_sec_domain_saft_wave14 import _acct, _chunks, _seed_company, _zip_bytes
from tests.test_sec_domain_saft_wave15 import _add_import_tx, _dl, _dv, _make_dump_zip

THIS_YEAR = date.today().year
LAST_YEAR = THIS_YEAR - 1
ZERO = Decimal("0.00")
type DbEnv = tuple[AsyncEngine, async_sessionmaker[AsyncSession]]


@pytest_asyncio.fixture
async def db_env(database_url: str) -> AsyncIterator[DbEnv]:
    """Isolated per-test async SQLite engine with FK + savepoint rollback support."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _fk(dbapi_conn: Any, _rec: Any) -> None:
        cur = dbapi_conn.cursor()
        for pragma in (
            "PRAGMA foreign_keys=ON",
            "PRAGMA journal_mode=WAL",
            "PRAGMA busy_timeout=5000",
        ):
            cur.execute(pragma)
        cur.close()

    try:
        yield engine, async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def _transport_client(handler: Any) -> Any:
    def _factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        client_kwargs: dict[str, Any] = {
            "transport": httpx.MockTransport(handler),
            "follow_redirects": False,
            "trust_env": False,
        }
        if args and isinstance(args[0], str):
            client_kwargs["base_url"] = args[0]
        elif "base_url" in kwargs:
            client_kwargs["base_url"] = kwargs["base_url"]
        return httpx.AsyncClient(**client_kwargs)

    return _factory


def _gzip_bomb(uncompressed_size: int) -> tuple[bytes, dict[str, str]]:
    raw = b"A" * uncompressed_size
    compressed = gzip.compress(raw)
    return compressed, {"Content-Encoding": "gzip", "Content-Type": "application/json"}


# --- #11: SAF-T _mark_running_in_tx leak on nested commit / cancel / close ----------


@pytest.mark.asyncio
async def test_f11_mark_running_in_tx_nested_and_uncommitted_close(db_env: DbEnv) -> None:
    """#11: _running must never leak on nested-commit + outer-rollback or uncommitted close."""
    _, sessions = db_env
    pk_nested_outer_rb = 910_001
    pk_uncommitted_close = 910_002
    pk_nested_close = 910_003
    pk_outer_kept = 910_004
    pk_inner_rb = 910_005
    try:
        # 1. Nested savepoint commits, then outer transaction rolls back -> MUST discard.
        async with sessions() as db:
            await db.execute(sa.text("SELECT 1"))
            async with db.begin_nested():
                lifecycle._mark_running_in_tx(db, pk_nested_outer_rb)
                assert pk_nested_outer_rb in saft_running
            # Still tracked inside parent tx after nested commit.
            assert pk_nested_outer_rb in saft_running
            await db.rollback()
        assert pk_nested_outer_rb not in saft_running

        # 2. Root tx exits without commit or explicit rollback (e.g. CancelledError) -> discard.
        async with sessions() as db:
            await db.execute(sa.text("SELECT 1"))
            lifecycle._mark_running_in_tx(db, pk_uncommitted_close)
            assert pk_uncommitted_close in saft_running
        assert pk_uncommitted_close not in saft_running

        # 3. Nested commit followed by outer session close without commit -> discard.
        async with sessions() as db:
            await db.execute(sa.text("SELECT 1"))
            async with db.begin_nested():
                lifecycle._mark_running_in_tx(db, pk_nested_close)
        assert pk_nested_close not in saft_running

        # 4. Nested rollback discards ONLY nested PK; outer PK survives outer commit.
        async with sessions() as db:
            await db.execute(sa.text("SELECT 1"))
            lifecycle._mark_running_in_tx(db, pk_outer_kept)
            with contextlib.suppress(RuntimeError):
                async with db.begin_nested():
                    lifecycle._mark_running_in_tx(db, pk_inner_rb)
                    raise RuntimeError("abort savepoint")
            assert pk_inner_rb not in saft_running
            assert pk_outer_kept in saft_running
            await db.commit()
        assert pk_outer_kept in saft_running
    finally:
        for pk in (
            pk_nested_outer_rb,
            pk_uncommitted_close,
            pk_nested_close,
            pk_outer_kept,
            pk_inner_rb,
        ):
            saft_running.discard(pk)


# --- #12: Single-year regnskap-dump restore preserves min_year stored OB ------------


def test_f12_single_year_dump_prefers_stored_opening_balances_over_ib() -> None:
    """#12: Cancelling IB pair or partial IB delta in min_year must not drop stored OB."""
    yr = THIS_YEAR
    accounts = [
        {"number": "1920", "name": "Bank", "opening_balances": {str(yr): "15000.00"}},
        {"number": "1500", "name": "Kundefordringer", "opening_balances": {str(yr): "3000.00"}},
        {"number": "2050", "name": "Annen egenkapital", "opening_balances": {str(yr): "-18000.00"}},
    ]
    parties: list[dict[str, Any]] = [
        {
            "party_key": "cust:1",
            "party_type": "customer",
            "party_number": "1001",
            "name": "Kunde En AS",
            "balance_account": "1500",
            "opening_balances": {str(yr): "3000.00"},
        },
        {
            "party_key": "cust:2",
            "party_type": "customer",
            "party_number": "1002",
            "name": "Reversert Kunde AS",
            "balance_account": "1500",
        },
    ]

    # Case A: Cancelling IB voucher pair in min_year (net 0) alongside authoritative stored OB.
    raw_cancel = _make_dump_zip(
        manifest_overrides={"fiscal_years": [yr]},
        accounts=accounts,
        parties=parties,
        vouchers=[
            _dv(
                f"IB-{yr}-1",
                yr,
                f"{yr}-01-01",
                [
                    _dl("1920", "8000.00"),
                    _dl("1500", "500.00", pkey="cust:2", ptype="customer"),
                    _dl("2050", credit="8500.00"),
                ],
                jcode="IB",
            ),
            _dv(
                f"IB-{yr}-2",
                yr,
                f"{yr}-01-01",
                [
                    _dl("1920", credit="8000.00"),
                    _dl("1500", credit="500.00", pkey="cust:2", ptype="customer"),
                    _dl("2050", "8500.00"),
                ],
                jcode="IB",
            ),
            _dv(
                f"M-{yr}-1",
                yr,
                f"{yr}-03-10",
                [_dl("1920", "100.00"), _dl("3000", credit="100.00")],
            ),
        ],
    )
    parsed_cancel = regnskap_dump.parse_regnskap_dump_zip(
        raw_cancel, company_orgnr=ORGNR, company_name="Wave16 AS"
    )
    ob_map = {a.account_id: a.opening for a in parsed_cancel[0].balances.accounts}
    assert ob_map["1920"] == Decimal("15000.00")
    assert ob_map["1500"] == Decimal("3000.00")
    assert ob_map["2050"] == Decimal("-18000.00")
    p_map = {
        (p.kind, p.party_id, p.account_id): p.opening for p in parsed_cancel[0].balances.parties
    }
    assert p_map == {("kunde", "1001", "1500"): Decimal("3000.00")}

    # Case B: Partial IB adjustment delta in min_year while kontoplan.json holds full opening.
    raw_partial = _make_dump_zip(
        manifest_overrides={"fiscal_years": [yr]},
        accounts=[
            {"number": "1920", "name": "Bank", "opening_balances": {str(yr): "15500.00"}},
            {"number": "1500", "name": "Kundefordringer", "opening_balances": {str(yr): "3000.00"}},
            {
                "number": "2050",
                "name": "Annen egenkapital",
                "opening_balances": {str(yr): "-18500.00"},
            },
        ],
        parties=parties,
        vouchers=[
            _dv(
                f"IB-{yr}-adj",
                yr,
                f"{yr}-01-01",
                [_dl("1920", "500.00"), _dl("2050", credit="500.00")],
                jcode="IB",
            ),
        ],
    )
    parsed_partial = regnskap_dump.parse_regnskap_dump_zip(
        raw_partial, company_orgnr=ORGNR, company_name="Wave16 AS"
    )
    ob_partial = {a.account_id: a.opening for a in parsed_partial[0].balances.accounts}
    assert ob_partial["1920"] == Decimal("15500.00")
    assert ob_partial["1500"] == Decimal("3000.00")
    assert ob_partial["2050"] == Decimal("-18500.00")
    p_partial = {
        (p.kind, p.party_id, p.account_id): p.opening for p in parsed_partial[0].balances.parties
    }
    assert p_partial == {("kunde", "1001", "1500"): Decimal("3000.00")}

    # Case C: Myntos dump where GL stored OB is present and party OB was zeroed by IB.
    raw_zeroed_party = _make_dump_zip(
        manifest_overrides={"fiscal_years": [yr], "source_program": "myntos"},
        accounts=[
            {"number": "1920", "name": "Bank", "opening_balances": {str(yr): "10000.00"}},
            {
                "number": "2050",
                "name": "Annen egenkapital",
                "opening_balances": {str(yr): "-10000.00"},
            },
        ],
        parties=[
            {
                "party_key": "cust:1",
                "party_type": "customer",
                "party_number": "1001",
                "name": "Kunde En AS",
                "balance_account": "1500",
                "opening_balances": {},
            }
        ],
        vouchers=[
            _dv(
                f"IB-{yr}-zero",
                yr,
                f"{yr}-01-01",
                [
                    _dl("1500", credit="2000.00", pkey="cust:1", ptype="customer"),
                    _dl("2050", "2000.00"),
                ],
                jcode="IB",
            )
        ],
    )
    parsed_zeroed = regnskap_dump.parse_regnskap_dump_zip(
        raw_zeroed_party, company_orgnr=ORGNR, company_name="Wave16 AS"
    )
    assert parsed_zeroed[0].balances.parties == ()

    # Case D: Third-party / legacy dump with no stored OB falls back to min_year IB voucher.
    raw_ib_only = _make_dump_zip(
        manifest_overrides={"fiscal_years": [yr], "source_program": "kronel"},
        accounts=[],
        parties=[],
        vouchers=[
            _dv(
                f"IB-{yr}-1",
                yr,
                f"{yr}-01-01",
                [_dl("1920", "7000.00"), _dl("2000", credit="7000.00")],
                jcode="IB",
            )
        ],
    )
    parsed_ib_only = regnskap_dump.parse_regnskap_dump_zip(
        raw_ib_only, company_orgnr=ORGNR, company_name="Wave16 AS"
    )
    ob_ib_only = {a.account_id: a.opening for a in parsed_ib_only[0].balances.accounts}
    assert ob_ib_only["1920"] == Decimal("7000.00")
    assert ob_ib_only["2000"] == Decimal("-7000.00")


# --- #77: Strict 2xx status checks reject 3xx redirects -----------------------------


@pytest.mark.asyncio
async def test_f77_strict_2xx_rejects_3xx_across_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#77: 3xx redirect replies with follow_redirects=False must raise, never succeed."""

    def redirect_302(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/"})

    cid = str(uuid.uuid4())
    aid = str(uuid.uuid4())

    # 1. Ademico API + OAuth2 token endpoint.
    monkeypatch.setattr(
        ademico_transport,
        "_auth_config",
        lambda: _BasicCredentials(user="u", password="p", token="tok"),
    )
    monkeypatch.setattr(ademico_auth, "_pkg_client", _transport_client(redirect_302))
    monkeypatch.setattr(ademico_transport, "_pkg_client", _transport_client(redirect_302))
    with pytest.raises(AdemicoUnavailableError):
        await ademico_documents.list_notifications()
    with pytest.raises(AdemicoUnavailableError):
        await ademico_auth._fetch_oauth2_token(
            _OAuth2Credentials(
                client_id="c",
                client_secret="s",
                token="t",
                token_url="https://auth.example/oauth/token",
                scope="",
            )
        )

    # 2. Altinn Correspondence (list, overview, attachment download).
    monkeypatch.setattr(correspondence, "_client", _transport_client(redirect_302))
    with pytest.raises(correspondence.CorrespondenceError) as exc_list:
        await correspondence.list_correspondences("tok", orgnr=ORGNR)
    assert exc_list.value.status_code == 302
    with pytest.raises(correspondence.CorrespondenceError) as exc_ov:
        await correspondence.get_correspondence_overview("tok", correspondence_id=cid)
    assert exc_ov.value.status_code == 302
    with pytest.raises(correspondence.CorrespondenceError) as exc_dl:
        await correspondence.download_attachment("tok", correspondence_id=cid, attachment_id=aid)
    assert exc_dl.value.status_code == 302

    # 3. Altinn Dialogporten (list, detail).
    monkeypatch.setattr(dialogporten, "_client", _transport_client(redirect_302))
    with pytest.raises(dialogporten.DialogportenError) as exc_dl_list:
        await dialogporten.list_dialogs("tok", orgnr=ORGNR)
    assert exc_dl_list.value.status_code == 302
    with pytest.raises(dialogporten.DialogportenError) as exc_dl_det:
        await dialogporten.get_dialog("tok", dialog_id=cid)
    assert exc_dl_det.value.status_code == 302

    # 4. Brreg (Enhetsregisteret + Regnskapsregisteret).
    monkeypatch.setattr(brreg, "_client", _transport_client(redirect_302))
    with pytest.raises(brreg.RegisterUnavailableError):
        await brreg.lookup_unit(ORGNR)
    with pytest.raises(brreg.RegisterUnavailableError):
        await brreg.fetch_regnskap_history(ORGNR)

    # 5. Norges Bank.
    norgesbank._CACHE.clear()
    with (
        patch("myntos.integrations.norgesbank.httpx.AsyncClient", _transport_client(redirect_302)),
        pytest.raises(norgesbank.RateUnavailableError),
    ):
        await norgesbank.rate_for("EUR", on=date(2026, 5, 4))

    # 6. ZTL OAuth2 token + API request.
    ztl_client = ZtlClient()
    creds = ZtlCredentials(
        environment="sandbox",
        client_id="cid",
        client_secret="sec",
        partner_id=None,
        secret_key_id=None,
        api_base_url="https://api.ztl.example",
        oidc_base_url="https://oidc.ztl.example",
        onboarding_base_url="https://onb.ztl.example",
        oauth_scope="scope",
    )
    monkeypatch.setattr(ztl_client, "_oidc_client", _transport_client(redirect_302))
    with pytest.raises(OpenBankingRemoteError):
        await ztl_client._get_access_token(creds, force_refresh=True)


# --- #78: Bounded response reads via send_bounded_request (incl. gzip bombs) --------


@pytest.mark.asyncio
async def test_f78_send_bounded_request_gzip_bomb_and_valid_gzip() -> None:
    """#78: send_bounded_request stops gzip bombs, rejects oversized Content-Length, keeps gzip."""
    bomb_bytes, bomb_headers = _gzip_bomb(4096)
    assert len(bomb_bytes) < 128  # Tiny wire payload that expands past max_bytes=256.

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, content=bomb_bytes, headers=bomb_headers)
        )
    ) as client:
        with pytest.raises(_http_safety.ResponseTooLargeError) as exc:
            await _http_safety.send_bounded_request(
                client, "GET", "https://example.test/bomb", max_bytes=256
            )
        assert exc.value.status_code == 200
        assert exc.value.max_bytes == 256

    # Valid gzip payload within limit decompresses cleanly without double-decoding error.
    ok_payload = json.dumps({"ok": True}).encode("utf-8")
    ok_gz = gzip.compress(ok_payload)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                content=ok_gz,
                headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
            )
        )
    ) as client:
        resp = await _http_safety.send_bounded_request(
            client, "GET", "https://example.test/ok", max_bytes=1024
        )
        assert resp.json() == {"ok": True}
        assert "content-encoding" not in resp.headers

    # 3xx response uses max_error_bytes (not max_bytes).
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(302, content=b"x" * 200))
    ) as client:
        with pytest.raises(_http_safety.ResponseTooLargeError) as exc_302:
            await _http_safety.send_bounded_request(
                client,
                "GET",
                "https://example.test/redir",
                max_bytes=10_000,
                max_error_bytes=64,
            )
        assert exc_302.value.status_code == 302
        assert exc_302.value.max_bytes == 64


@pytest.mark.asyncio
async def test_f78_bounded_reads_enforced_across_all_listed_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#78: Every listed integration client enforces streaming byte caps (incl. gzip bombs)."""
    bomb_bytes, bomb_headers = _gzip_bomb(2048)

    def bomb_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=bomb_bytes, headers=bomb_headers)

    cid = str(uuid.uuid4())
    aid = str(uuid.uuid4())
    inst_ref = instances.InstanceRef(party_id=50001, instance_guid=cid)
    cfg = Settings(
        altinn_platform_base_url="https://platform.tt02.altinn.no",
        altinn_vendor_orgnr=ORGNR,
        altinn_system_name="myntos",
        altinn_system_redirect_url="https://myntos.no/altinn",
        maskinporten_client_id="client-1",
    )

    # 1. ZTL OAuth2 token + API JSON endpoint (default max_bytes).
    ztl_client = ZtlClient()
    creds = ZtlCredentials(
        environment="sandbox",
        client_id="cid",
        client_secret="sec",
        partner_id=None,
        secret_key_id=None,
        api_base_url="https://api.ztl.example",
        oidc_base_url="https://oidc.ztl.example",
        onboarding_base_url="https://onb.ztl.example",
        oauth_scope="scope",
    )
    monkeypatch.setattr(ztl_transport, "_MAX_TOKEN_RESPONSE_BYTES", 128)
    monkeypatch.setattr(ztl_transport, "_MAX_JSON_RESPONSE_BYTES", 128)
    monkeypatch.setattr(ztl_client, "_require_credentials", lambda: creds)
    monkeypatch.setattr(ztl_client, "_oidc_client", _transport_client(bomb_handler))
    with pytest.raises(OpenBankingRemoteError):
        await ztl_client._get_access_token(creds, force_refresh=True)

    async def _fake_tok(_creds: Any, *, force_refresh: bool = False) -> str:
        return "tok"

    monkeypatch.setattr(ztl_client, "_get_access_token", _fake_tok)
    monkeypatch.setattr(ztl_client, "_api_client", _transport_client(bomb_handler))
    with pytest.raises(OpenBankingRemoteError):
        await ztl_client._request("GET", "/v2/accounts", action_nb="henting av kontoer")

    # 2. Ademico JSON transport + OAuth2 token endpoint.
    monkeypatch.setattr(ademico_transport, "_MAX_JSON_RESPONSE_BYTES", 128)
    monkeypatch.setattr(ademico_auth, "_MAX_TOKEN_RESPONSE_BYTES", 128)
    monkeypatch.setattr(
        ademico_transport,
        "_auth_config",
        lambda: _BasicCredentials(user="u", password="p", token="tok"),
    )
    monkeypatch.setattr(ademico_transport, "_pkg_client", _transport_client(bomb_handler))
    monkeypatch.setattr(ademico_auth, "_pkg_client", _transport_client(bomb_handler))
    with pytest.raises(AdemicoUnavailableError):
        await ademico_documents.list_notifications()
    with pytest.raises(AdemicoUnavailableError):
        await ademico_auth._fetch_oauth2_token(
            _OAuth2Credentials(
                client_id="c",
                client_secret="s",
                token="t",
                token_url="https://auth.example/oauth/token",
                scope="",
            )
        )

    # 3. Brreg (Enhetsregisteret + Regnskapsregisteret).
    monkeypatch.setattr(brreg, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(brreg, "_client", _transport_client(bomb_handler))
    with pytest.raises(brreg.RegisterUnavailableError):
        await brreg.lookup_unit(ORGNR)
    with pytest.raises(brreg.RegisterUnavailableError):
        await brreg.fetch_regnskap_history(ORGNR)

    # 4. Norges Bank.
    norgesbank._CACHE.clear()
    monkeypatch.setattr(norgesbank, "_MAX_RESPONSE_BYTES", 128)
    with (
        patch("myntos.integrations.norgesbank.httpx.AsyncClient", _transport_client(bomb_handler)),
        pytest.raises(norgesbank.RateUnavailableError),
    ):
        await norgesbank.rate_for("USD", on=date(2026, 5, 4))

    # 5. Altinn authorized_parties.
    monkeypatch.setattr(authorized_parties, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(authorized_parties, "_client", _transport_client(bomb_handler))
    with pytest.raises(altinn_tokens.AltinnError):
        await authorized_parties.fetch_authorized_parties("tok")

    # 6. Altinn client_delegations.
    monkeypatch.setattr(client_delegations, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(client_delegations, "_client", _transport_client(bomb_handler))
    with pytest.raises(altinn_tokens.AltinnError):
        await client_delegations.fetch_my_clients("tok")

    # 7. Altinn correspondence (list, overview, download).
    monkeypatch.setattr(correspondence, "_MAX_JSON_RESPONSE_BYTES", 128)
    monkeypatch.setattr(correspondence, "_client", _transport_client(bomb_handler))
    with pytest.raises(correspondence.CorrespondenceError):
        await correspondence.list_correspondences("tok", orgnr=ORGNR)
    with pytest.raises(correspondence.CorrespondenceError):
        await correspondence.get_correspondence_overview("tok", correspondence_id=cid)
    with pytest.raises(correspondence.CorrespondenceError) as exc_att:
        await correspondence.download_attachment(
            "tok", correspondence_id=cid, attachment_id=aid, max_bytes=128
        )
    assert exc_att.value.code == "attachment_too_large"

    # 8. Altinn dialogporten (list, detail).
    monkeypatch.setattr(dialogporten, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(dialogporten, "_client", _transport_client(bomb_handler))
    with pytest.raises(dialogporten.DialogportenError):
        await dialogporten.list_dialogs("tok", orgnr=ORGNR)
    with pytest.raises(dialogporten.DialogportenError):
        await dialogporten.get_dialog("tok", dialog_id=cid)

    # 9. Altinn instances (JSON + download_data).
    monkeypatch.setattr(instances, "_MAX_JSON_RESPONSE_BYTES", 128)
    monkeypatch.setattr(instances, "_client", _transport_client(bomb_handler))
    app_client = instances.AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/app")
    with pytest.raises(instances.AltinnInstanceError):
        await app_client.get_instance(inst_ref, token="tok")
    with pytest.raises(instances.AltinnInstanceError):
        await app_client.download_data(inst_ref, token="tok", element_id=aid, max_bytes=128)

    # 10. Altinn systemregister (GET, PUT, POST).
    monkeypatch.setattr(systemregister, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(systemregister, "_client", _transport_client(bomb_handler))
    with pytest.raises(systemregister.SystemRegisterError):
        await systemregister.get_system("tok", settings=cfg)
    with pytest.raises(systemregister.SystemRegisterError):
        await systemregister.update_system("tok", settings=cfg)
    with pytest.raises(systemregister.SystemRegisterError):
        await systemregister.register_system("tok", settings=cfg)

    # 11. Altinn systemuser (POST, GET).
    monkeypatch.setattr(systemuser, "_MAX_RESPONSE_BYTES", 128)
    monkeypatch.setattr(systemuser, "_client", _transport_client(bomb_handler))
    with pytest.raises(systemuser.SystemUserError):
        await systemuser.request_system_user(
            "tok",
            customer_orgnr=ORGNR,
            external_ref="ref-1",
            resources=(systemregister.SKATTEMELDING_RESOURCE,),
            settings=cfg,
        )
    with pytest.raises(systemuser.SystemUserError):
        await systemuser.get_request("tok", cid, settings=cfg)

    # 12. Altinn tokens.
    monkeypatch.setattr(altinn_tokens, "_MAX_TOKEN_RESPONSE_BYTES", 128)
    monkeypatch.setattr(altinn_tokens, "_client", _transport_client(bomb_handler))
    with pytest.raises(altinn_tokens.AltinnAuthError):
        await altinn_tokens.exchange_token("mp-tok", plane="maskinporten")


# --- #87: Chunked IN queries in saft/documents.py and saft/jobs/lifecycle.py --------


@pytest.mark.asyncio
async def test_f87_chunked_in_queries_in_documents_and_lifecycle(
    tmp_path: Path, db_env: DbEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#87: Large IN queries are chunked to stay below asyncpg's 32,767 bind-param limit."""
    engine, sessions = db_env
    monkeypatch.setattr(documents, "_IN_CHUNK_SIZE", 2)
    monkeypatch.setattr(lifecycle, "_IN_CHUNK_SIZE", 2)

    storage = LocalDocumentStorage(tmp_path / "bilag")
    working = LocalWorkingStore(tmp_path / "working")

    max_in_params = 0

    import re

    in_clause_re = re.compile(r"\bIN\s*\(([^)]*)\)")

    def _track_sql(
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        nonlocal max_in_params
        for match in in_clause_re.finditer(statement):
            qmarks = match.group(1).count("?")
            if qmarks:
                max_in_params = max(max_in_params, qmarks)

    event.listen(engine.sync_engine, "before_cursor_execute", _track_sql)
    try:
        async with sessions() as db:
            user, comp = await _seed_company(db)
            journal = Journal(
                company_id=comp.id,
                journal_id=IMPORT_JOURNAL_ID,
                description="Importert",
                journal_type="import",
            )
            db.add(journal)
            await db.flush()
            acc_1920 = await _acct(db, comp.id, "1920")
            acc_3000 = await _acct(db, comp.id, "3000")
            for idx in range(1, 6):
                tx = Transaction(
                    journal_id=journal.id,
                    transaction_id=f"T-{idx}",
                    financial_year=THIS_YEAR,
                    period=3,
                    transaction_date=date(THIS_YEAR, 3, idx),
                    gl_posting_date=date(THIS_YEAR, 3, idx),
                    description=f"Tripletex bilag {idx}",
                    source_document_id=f"Tripletex bilag {idx}-{THIS_YEAR}",
                    posted_at=utc_now(),
                )
                tx.lines = [
                    TransactionLine(
                        record_id="1",
                        account=acc_1920,
                        description="Bank",
                        debit=Decimal("100.00"),
                        credit=ZERO,
                    ),
                    TransactionLine(
                        record_id="2",
                        account=acc_3000,
                        description="Salg",
                        debit=ZERO,
                        credit=Decimal("100.00"),
                    ),
                ]
                db.add(tx)
            # Also seed 5 stale settled imports with kept files for lifecycle.sweep().
            old_ts = utc_now() - timedelta(days=30)
            for idx in range(5):
                kept = await working.save(_chunks(b"dummy"))
                imp = SaftImport(
                    company_id=comp.id,
                    purpose=ImportPurpose.IMPORT.value,
                    status=ImportStatus.POSTED.value,
                    created_at=old_ts,
                    updated_at=old_ts,
                    files=[
                        SaftImportFile(
                            position=0,
                            filename=f"f{idx}.xml",
                            size=5,
                            storage_key=kept.key,
                            kind=FileKind.EXPORT.value,
                        )
                    ],
                )
                db.add(imp)
            await db.commit()

        pdf_pages: list[list[str]] = []
        for idx in range(1, 6):
            pdf_pages.append(
                cover(
                    str(idx),
                    THIS_YEAR,
                    [(f"{THIS_YEAR}-03-0{idx}", "Salg", "1920", "100.00")],
                    orgnr=ORGNR,
                )
            )
            pdf_pages.append([f"Kvittering {idx}"])
        pdf_bytes = pages_pdf(pdf_pages)
        parsed = printout.read(pdf_bytes, name="bilag.pdf")

        max_in_params = 0
        async with sessions() as db:
            comp_row = await db.scalar(select(SaftImport.id).limit(1))
            assert comp_row is not None
            company_obj = (
                await db.scalars(select(Journal).where(Journal.journal_id == IMPORT_JOURNAL_ID))
            ).first()
            assert company_obj is not None
            comp_obj = (
                await db.scalars(select(Company).where(Company.id == company_obj.company_id))
            ).one()
            doc_plan = await documents.plan(db, company=comp_obj, printouts=[("bilag.pdf", parsed)])
            assert len([v for v in doc_plan.vouchers if v.attach_to]) == 5
            added = await documents.attach(
                db,
                storage,
                company=comp_obj,
                plan=doc_plan,
                file_index=0,
                content=pdf_bytes,
                user_id=user.id,
            )
            assert added == 5
            await db.commit()
        # With _IN_CHUNK_SIZE=2, no IN query binds all 5 PKs (at most 2 PKs + company_id = 3).
        assert max_in_params <= 3

        max_in_params = 0
        monkeypatch.setattr(lifecycle, "_ORPHAN_GRACE", timedelta(seconds=0))
        deleted = await lifecycle.sweep(sessions, working)
        assert deleted == 5
        # Each chunked IN clause holds at most 2 stale IDs (or len(_SETTLED)=3 statuses).
        assert max_in_params <= max(2, len(SAFT_SETTLED))
        async with sessions() as db:
            remaining_keys = list(
                await db.scalars(
                    select(SaftImportFile.storage_key).where(
                        SaftImportFile.storage_key.is_not(None)
                    )
                )
            )
            assert remaining_keys == []
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _track_sql)


# --- #88: Cumulative XML-sniff count & byte budgets across nested ZIPs --------------


def test_f88_nested_saft_members_enforces_cumulative_entry_and_byte_budgets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#88: nested_saft_members must share one XML-sniff count and byte cap across inner ZIPs."""
    # Case A: Entry count budget exceeded across inner ZIPs (3 inner ZIPs * 2 XML = 6 > 5).
    monkeypatch.setattr(saft_archives, "_MAX_XML_SNIFF_ENTRIES", 5)
    outer_entries = _zip_bytes(
        {
            f"inner_{i}.zip": _zip_bytes({f"a{j}.xml": b"<Invoice/>" for j in range(2)})
            for i in range(3)
        }
    )
    with (
        zipfile.ZipFile(io.BytesIO(outer_entries)) as zf,
        pytest.raises(InvalidSaftFileError),
    ):
        saft_archives.nested_saft_members(zf)

    # Case B: Cumulative byte budget exceeded across inner ZIPs (3 * 1000 > 2048).
    monkeypatch.setattr(saft_archives, "_MAX_XML_SNIFF_ENTRIES", 100)
    monkeypatch.setattr(saft_archives, "_MAX_XML_SNIFF_BYTES", 2048)
    padded_xml = b"<!--" + (b"x" * 980) + b"--><Invoice/>"
    outer_bytes = _zip_bytes(
        {f"inner_{i}.zip": _zip_bytes({"doc.xml": padded_xml}) for i in range(3)}
    )
    with (
        zipfile.ZipFile(io.BytesIO(outer_bytes)) as zf,
        pytest.raises(InvalidSaftFileError),
    ):
        saft_archives.nested_saft_members(zf)

    # Case C: Valid nested SAF-T within both budgets succeeds.
    valid_outer = _zip_bytes({"y1.zip": _zip_bytes({"saft.xml": b"<AuditFile/>"})})
    with zipfile.ZipFile(io.BytesIO(valid_outer)) as zf:
        found = saft_archives.nested_saft_members(zf)
        assert len(found) == 1
        assert found[0].inner_name == "saft.xml"


# --- #89: regnskap_dump_restore skips unposted and reversal vouchers ----------------


@pytest.mark.asyncio
async def test_f89_restore_dump_artifacts_skips_unposted_and_reversal_vouchers(
    tmp_path: Path, db_env: DbEnv
) -> None:
    """#89: Primary bilag PDFs and explanations must attach only to posted non-reversal vouchers."""
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "bilag")
    working = LocalWorkingStore(tmp_path / "working")

    async with sessions() as db:
        user, comp = await _seed_company(db)
        doc_id = regnskap_dump._expected_source_document_id("Myntos", "1", THIS_YEAR)
        orig_tx = await _add_import_tx(
            db, comp.id, tx_id=f"{THIS_YEAR}-1", on=date(THIS_YEAR, 3, 10), doc_id=doc_id
        )
        # Posted reversal voucher carrying the same source_document_id:
        rev_tx = await _add_import_tx(
            db, comp.id, tx_id=f"{THIS_YEAR}-1-REV", on=date(THIS_YEAR, 3, 11), doc_id=doc_id
        )
        rev_tx.reverses_transaction_pk = orig_tx.id
        # Unposted draft voucher carrying the same source_document_id:
        draft_tx = await _add_import_tx(
            db, comp.id, tx_id=f"{THIS_YEAR}-1-DRAFT", on=date(THIS_YEAR, 3, 12), doc_id=doc_id
        )
        draft_tx.posted_at = None

        job = await lifecycle.create(
            db,
            company=comp,
            purpose=ImportPurpose.IMPORT,
            files=[
                intake.KeptFile(
                    filename="dump.zip",
                    size=100,
                    key="k",
                    kind=FileKind.EXPORT,
                )
            ],
            til=None,
            user_id=user.id,
            key_id=None,
        )
        orig_id, rev_id, draft_id, comp_id, job_id, uid = (
            orig_tx.id,
            rev_tx.id,
            draft_tx.id,
            comp.id,
            job.id,
            user.id,
        )
        await db.commit()
    saft_running.discard(job_id)

    voucher = _dv(
        f"{THIS_YEAR}-1",
        THIS_YEAR,
        f"{THIS_YEAR}-03-10",
        [_dl("1920", "500.00"), _dl("3000", credit="500.00")],
        atts=[{"archive_path": "bilag/kvittering.pdf", "filename": "kvittering.pdf"}],
    )
    voucher["explanation"] = "Begrunnelse etter bokføringsloven § 5-12"
    raw_zip = _make_dump_zip(
        vouchers=[voucher],
        extra_files={"bilag/kvittering.pdf": PDF_BYTES},
    )
    work_key = (await working.save(_chunks(raw_zip))).key

    async def _noop(_d: int, _t: int) -> None:
        return None

    res = await regnskap_dump_restore.restore_dump_artifacts(
        sessions,
        storage,
        working,
        key=work_key,
        file_name="dump.zip",
        company_id=comp_id,
        import_pk=job_id,
        software="Myntos",
        user_id=uid,
        progress=_noop,
    )
    assert res is not None
    assert res["attached"] == 1

    async with sessions() as db:
        att_tx_pks = list(await db.scalars(select(Attachment.transaction_pk)))
        expl_tx_pks = list(await db.scalars(select(VoucherExplanation.transaction_pk)))
        assert att_tx_pks == [orig_id]
        assert expl_tx_pks == [orig_id]
        assert rev_id not in att_tx_pks
        assert draft_id not in att_tx_pks


# --- #90: Independent GL/party base_year & popping zeroed OB years ------------------


@pytest.mark.asyncio
async def test_f90_dump_export_independent_base_years_and_zeroed_ib_pop(db_env: DbEnv) -> None:
    """#90: GL & party base years are independent; IB zeroing a year removes stale stored OB."""
    _, sessions = db_env
    y1, y2 = LAST_YEAR, THIS_YEAR

    async with sessions() as db:
        _, comp = await _seed_company(db)
        acc_1920 = await _acct(db, comp.id, "1920")
        acc_1500 = await _acct(db, comp.id, "1500")
        acc_2050 = await _acct(db, comp.id, "2050")
        acc_3000 = await _acct(db, comp.id, "3000")

        cust = Party(
            company_id=comp.id,
            party_type=PartyType.KUNDE,
            party_id="1001",
            name="Kunde AS",
            balance_account=acc_1500,
        )
        db.add(cust)
        await db.flush()

        # Case A: AccountOpeningBalance exists for y2, while PartyOpeningBalance does NOT.
        # Prior-year y1 party movement (+2500 on 1500) must still carry forward into y2!
        db.add(
            AccountOpeningBalance(
                account_id=acc_1920.id,
                financial_year=y2,
                opening_debit=Decimal("5000.00"),
                opening_credit=ZERO,
            )
        )
        db.add(
            AccountOpeningBalance(
                account_id=acc_2050.id,
                financial_year=y2,
                opening_debit=ZERO,
                opening_credit=Decimal("5000.00"),
            )
        )
        salg_j = Journal(
            company_id=comp.id, journal_id="SALG", description="Salg", journal_type="sales"
        )
        ib_j = Journal(
            company_id=comp.id,
            journal_id=OPENING_JOURNAL_ID,
            description="IB",
            journal_type="opening",
        )
        db.add_all([salg_j, ib_j])
        await db.flush()

        y1_sale = Transaction(
            journal_id=salg_j.id,
            transaction_id=f"S-{y1}-1",
            financial_year=y1,
            period=6,
            transaction_date=date(y1, 6, 15),
            gl_posting_date=date(y1, 6, 15),
            description="Faktura år 1",
            posted_at=utc_now(),
        )
        y1_sale.lines = [
            TransactionLine(
                record_id="1",
                account=acc_1500,
                party=cust,
                description="Kunde",
                debit=Decimal("2500.00"),
                credit=ZERO,
            ),
            TransactionLine(
                record_id="2",
                account=acc_3000,
                description="Salg",
                debit=ZERO,
                credit=Decimal("2500.00"),
            ),
        ]
        db.add(y1_sale)
        await db.flush()

        accounts = list(
            await db.scalars(
                select(Account)
                .where(Account.company_id == comp.id)
                .options(
                    sa.orm.selectinload(Account.opening_balances),
                    sa.orm.selectinload(Account.groupings),
                )
            )
        )
        parties = list(
            await db.scalars(
                select(Party)
                .where(Party.company_id == comp.id)
                .options(
                    sa.orm.selectinload(Party.opening_balances),
                    sa.orm.selectinload(Party.balance_account),
                )
            )
        )
        derived = await dump_opening.derive_dump_openings(
            db, company=comp, fiscal_years=[y2], accounts=accounts, parties=parties
        )
        assert derived.account_by_year[(y2, "1920")] == Decimal("5000.00")
        assert derived.party_by_year[(y2, cust.id)] == Decimal("2500.00")

        # Case B: Stored non-zero y2 AccountOpeningBalance & PartyOpeningBalance zeroed by a y2 IB
        # voucher must NOT survive as stale entries in kontoplan.json / parter.json.
        db.add(
            PartyOpeningBalance(
                party_id=cust.id,
                financial_year=y2,
                opening_debit=Decimal("1000.00"),
                opening_credit=ZERO,
            )
        )
        ib_zero = Transaction(
            journal_id=ib_j.id,
            transaction_id=f"IB-{y2}-ZERO",
            financial_year=y2,
            period=1,
            transaction_date=date(y2, 1, 1),
            gl_posting_date=date(y2, 1, 1),
            description="Nullstill IB",
            posted_at=utc_now(),
        )
        ib_zero.lines = [
            TransactionLine(
                record_id="1",
                account=acc_1920,
                description="Bank",
                debit=ZERO,
                credit=Decimal("5000.00"),
            ),
            TransactionLine(
                record_id="2",
                account=acc_1500,
                party=cust,
                description="Kunde",
                debit=ZERO,
                credit=Decimal("1000.00"),
            ),
            TransactionLine(
                record_id="3",
                account=acc_2050,
                description="EK",
                debit=Decimal("6000.00"),
                credit=ZERO,
            ),
        ]
        db.add(ib_zero)
        await db.flush()

        comp_id = comp.id
        cust_id = cust.id
        db.expire_all()
        comp = (await db.scalars(select(Company).where(Company.id == comp_id))).one()
        accounts = list(
            await db.scalars(
                select(Account)
                .where(Account.company_id == comp_id)
                .options(
                    sa.orm.selectinload(Account.opening_balances),
                    sa.orm.selectinload(Account.groupings),
                )
            )
        )
        parties = list(
            await db.scalars(
                select(Party)
                .where(Party.company_id == comp_id)
                .options(
                    sa.orm.selectinload(Party.opening_balances),
                    sa.orm.selectinload(Party.balance_account),
                )
            )
        )
        derived_after = await dump_opening.derive_dump_openings(
            db, company=comp, fiscal_years=[y2], accounts=accounts, parties=parties
        )
        assert (y2, "1920") not in derived_after.account_by_year
        assert (y2, cust_id) not in derived_after.party_by_year

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            writer = dump_common._DumpWriter(zf, (2026, 1, 1, 0, 0, 0))
            accs_json = master_data._export_accounts(
                writer,
                accounts=accounts,
                year=None,
                fiscal_years=[y2],
                derived_account_openings=derived_after.account_by_year,
            )
            _, parties_json = master_data._export_parties(
                writer,
                parties=parties,
                year=None,
                fiscal_years=[y2],
                derived_party_openings=derived_after.party_by_year,
            )
        acc_1920_entry = next(a for a in accs_json if a["number"] == "1920")
        assert str(y2) not in acc_1920_entry["opening_balances"]
        assert str(y2) not in parties_json[0]["opening_balances"]


# --- #91 & #162: archive.keep() pre-upload / shielded commit / orphan cleanup + path_of ---


@pytest.mark.asyncio
async def test_f91_archive_keep_no_db_during_io_orphan_cleanup_and_shielded_commit(
    tmp_path: Path, db_env: DbEnv
) -> None:
    """#91: archive.keep() never holds DB across R2 I/O, cleans orphans, preserves commits."""
    _, sessions = db_env
    storage = LocalDocumentStorage(tmp_path / "bilag")
    working = LocalWorkingStore(tmp_path / "working")

    async with sessions() as db:
        user, comp = await _seed_company(db)
        job = await lifecycle.create(
            db,
            company=comp,
            purpose=ImportPurpose.IMPORT,
            files=[intake.KeptFile(filename="exp.zip", size=50, key="k", kind=FileKind.EXPORT)],
            til=None,
            user_id=user.id,
            key_id=None,
        )
        comp_id, job_id, uid = comp.id, job.id, user.id
        await db.commit()
    saft_running.discard(job_id)

    export_zip = _zip_bytes({"Bilag/a.pdf": PDF_BYTES, "Bilag/b.pdf": PDF_BYTES + b"1"})
    work_key = (await working.save(_chunks(export_zip))).key

    # Part 1: Cancellation on 2nd storage.save must delete the uncommitted 1st blob,
    # and zero DB sessions may be open while storage.save runs.
    open_sessions = 0
    saved_keys: list[str] = []

    class _TrackingSessionFactory:
        def __call__(self) -> Any:
            inner = sessions()

            class _Ctx:
                async def __aenter__(self) -> AsyncSession:
                    nonlocal open_sessions
                    open_sessions += 1
                    return await inner.__aenter__()

                async def __aexit__(self, *exc: Any) -> Any:
                    nonlocal open_sessions
                    open_sessions -= 1
                    return await inner.__aexit__(*exc)

            return _Ctx()

    class _CancelOnSecondSaveStorage:
        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            assert open_sessions == 0, "DB session held open during storage.save()"
            if len(saved_keys) == 1:
                raise asyncio.CancelledError
            key = await storage.save(content=content, filename=filename, content_type=content_type)
            saved_keys.append(key)
            return key

        async def delete(self, key: str) -> None:
            await storage.delete(key)

    async def _noop(_d: int, _t: int) -> None:
        return None

    with pytest.raises(asyncio.CancelledError):
        await saft_archive.keep(
            _TrackingSessionFactory(),  # type: ignore[arg-type]
            _CancelOnSecondSaveStorage(),  # type: ignore[arg-type]
            working,
            key=work_key,
            file_name="exp.zip",
            company_id=comp_id,
            import_pk=job_id,
            software="Fiken",
            user_id=uid,
            progress=_noop,
        )
    assert len(saved_keys) == 1
    assert not (tmp_path / "bilag" / saved_keys[0]).exists(), "uncommitted orphan blob leaked"

    # Part 2: Cancellation right after db.commit() (during session __aexit__) must NOT
    # delete committed § 13 blobs.
    class _CancelOnExitAfterCommitFactory:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self) -> Any:
            self.calls += 1
            call_num = self.calls
            inner = sessions()

            class _Ctx:
                async def __aenter__(self) -> AsyncSession:
                    return await inner.__aenter__()

                async def __aexit__(self, *exc: Any) -> Any:
                    await inner.__aexit__(*exc)
                    # Call 1 is the initial read snapshot; call 2 is the batch commit.
                    if call_num == 2 and exc[0] is None:
                        raise asyncio.CancelledError
                    return None

            return _Ctx()

    with pytest.raises(asyncio.CancelledError):
        await saft_archive.keep(
            _CancelOnExitAfterCommitFactory(),  # type: ignore[arg-type]
            storage,
            working,
            key=work_key,
            file_name="exp.zip",
            company_id=comp_id,
            import_pk=job_id,
            software="Fiken",
            user_id=uid,
            progress=_noop,
        )
    async with sessions() as db:
        rows = list(
            await db.scalars(select(ImportedDocument).where(ImportedDocument.company_id == comp_id))
        )
        assert len(rows) == 2
        for row in rows:
            assert (tmp_path / "bilag" / row.storage_key).exists()

    # Part 3: StorageError commits earlier uploaded blobs in batch before propagating.
    export_zip2 = _zip_bytes({"Bilag/c.pdf": PDF_BYTES + b"2", "Bilag/d.pdf": PDF_BYTES + b"3"})
    work_key2 = (await working.save(_chunks(export_zip2))).key
    stored_before_err: list[str] = []

    class _FailOnSecondStorage:
        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            if len(stored_before_err) == 1:
                raise StorageError("disk full")
            key = await storage.save(content=content, filename=filename, content_type=content_type)
            stored_before_err.append(key)
            return key

        async def delete(self, key: str) -> None:
            await storage.delete(key)

    with pytest.raises(StorageError):
        await saft_archive.keep(
            sessions,
            _FailOnSecondStorage(),  # type: ignore[arg-type]
            working,
            key=work_key2,
            file_name="exp2.zip",
            company_id=comp_id,
            import_pk=job_id,
            software="Fiken",
            user_id=uid,
            progress=_noop,
        )
    assert len(stored_before_err) == 1
    assert (tmp_path / "bilag" / stored_before_err[0]).exists()
    async with sessions() as db:
        paths = set(
            await db.scalars(
                select(ImportedDocument.path).where(ImportedDocument.company_id == comp_id)
            )
        )
        assert "Bilag/c.pdf" in paths


def test_f162_path_of_strips_non_printable_before_dot_dot_filtering() -> None:
    """#162: Control chars inside ``.\x00.`` must never coalesce into ``..`` segments."""
    # Python's ZipInfo.__init__ truncates at NUL, while raw central-directory entries can carry it.
    nul_info = zipfile.ZipInfo("placeholder")
    nul_info.filename = ".\x00./etc/passwd"
    assert saft_archive.path_of(nul_info) == "etc/passwd"
    assert saft_archive.path_of(zipfile.ZipInfo(".\x01./etc/passwd")) == "etc/passwd"
    assert saft_archive.path_of(zipfile.ZipInfo(".\n./.\r./secret.pdf")) == "secret.pdf"
    assert saft_archive.path_of(zipfile.ZipInfo("Bilag/.\x07./kvittering.pdf")) == (
        "Bilag/kvittering.pdf"
    )
    assert saft_archive.path_of(zipfile.ZipInfo("Bilag/ .. /k.pdf")) == "Bilag/k.pdf"
    # Even truncation at 1024 chars cannot leave a trailing ``..`` segment.
    long_path = saft_archive.path_of(zipfile.ZipInfo("a" * 1021 + "/..hidden"))
    assert ".." not in long_path.split("/")


# --- #161: ASCII-only digit regexes in _http_safety.py ------------------------------


def test_f161_http_safety_ascii_only_digits() -> None:
    """#161: Non-ASCII Unicode numerals must never match orgnr, fnr, or Altinn ID regexes."""
    arabic_orgnr = "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668"
    fullwidth_orgnr = "\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18"
    arabic_fnr = "\u0660\u0661\u0660\u0661\u0669\u0660\u0661\u0662\u0663\u0664\u0665"

    assert _http_safety.safe_orgnr_segment("938193045") == "938193045"
    with pytest.raises(ValueError):
        _http_safety.safe_orgnr_segment(arabic_orgnr)
    with pytest.raises(ValueError):
        _http_safety.safe_orgnr_segment(fullwidth_orgnr)

    assert _http_safety.scrub_fnr_text("feil på 01019012345 i svar") == "feil på [fnr] i svar"
    assert _http_safety._FNR_RE.search(arabic_fnr) is None

    with pytest.raises(correspondence.CorrespondenceError):
        correspondence.orgnr_on_behalf_of(arabic_orgnr)
    assert correspondence.recipient_matches_orgnr(arabic_orgnr, arabic_orgnr) is False
    with pytest.raises(instances.AltinnInstanceError):
        instances.InstanceRef.parse(f"\u0661\u0662\u0663/{uuid.uuid4()}")
    assert authorized_parties._digits(arabic_orgnr) is None
    assert client_delegations._orgnr(arabic_orgnr) is None
