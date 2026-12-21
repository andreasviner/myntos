"""End-to-end tests for SAF-T multi-bank auto-splitting and pre-import account mapping.

Covers Fiken-style colon-suffixed bank sub-accounts (``1920:01``, ``1920:02``),
pre-posting overrides via ``PUT /companies/{company_id}/saft/innlesing/{import_id}/kontokobling``,
all statutory/chart guardrails, durable ``saft_account_mapping`` persistence across
parallel-run comparisons and subsequent years, single-bank and farm NIBIO non-regression,
``<Header><Company><BankAccount>`` ``GeneralLedgerAccountID`` matching, permissions,
company isolation, and English localization.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.ledger.models import Account
from myntos.saft.models import SaftAccountMapping
from tests.conftest import join_company, write
from tests.test_arsoppgjor_api import LAST_YEAR, _books, _company
from tests.test_saft_import import ORGNR
from tests.test_saft_innlesing import EARLIER, _codes, _get, _on_loop, _post, _upload

CURRENT = "balanseverdiForOmloepsmiddel"
EQUITY = "egenkapital"
LIAB = "kortsiktigGjeld"
REVENUE = "salgsinntekt"
COST = "annenDriftskostnad"

# Two valid Norwegian 11-digit mod-11 bank account numbers.
BANK_PRIMARY = "15062033158"
BANK_SECONDARY = "12345678903"

FikenAccount = tuple[str, str, str | None, str | None, str, str]
HeaderBank = tuple[str, str | None, str | None]  # (account_number, name, gl_account_id)


# --- Synthetic Fiken-style SAF-T builders -----------------------------------------------


def _balance_xml(prefix: str, value: str) -> str:
    amount = Decimal(value)
    side = "Debit" if amount >= 0 else "Credit"
    return f"<{prefix}{side}Balance>{abs(amount):.2f}</{prefix}{side}Balance>"


def _account_xml(account: FikenAccount) -> str:
    account_id, description, category, code, opening, closing = account
    grouping = (
        f"<GroupingCategory>{category}</GroupingCategory><GroupingCode>{code}</GroupingCode>"
        if category is not None and code is not None
        else ""
    )
    return (
        f"<Account><AccountID>{account_id}</AccountID>"
        f"<AccountDescription>{description}</AccountDescription>{grouping}"
        f"<AccountType>GL</AccountType>{_balance_xml('Opening', opening)}"
        f"{_balance_xml('Closing', closing)}</Account>"
    )


def _header_bank_xml(bank: HeaderBank) -> str:
    number, name, gl_id = bank
    parts = [f"<BankAccountNumber>{number}</BankAccountNumber>"]
    if name:
        parts.append(f"<BankAccountName>{name}</BankAccountName>")
    if gl_id:
        parts.append(f"<GeneralLedgerAccountID>{gl_id}</GeneralLedgerAccountID>")
    return f"<BankAccount>{''.join(parts)}</BankAccount>"


def _tx_line(
    record_id: str,
    account_id: str,
    amount: str,
    on: date,
    *,
    description: str = "Linje",
    tax: tuple[str, str, str] | None = None,
    customer: str | None = None,
    supplier: str | None = None,
) -> tuple[str, Decimal]:
    value = Decimal(amount)
    side = "Debit" if value >= 0 else "Credit"
    party = (
        f"<CustomerID>{customer}</CustomerID>"
        if customer is not None
        else f"<SupplierID>{supplier}</SupplierID>"
        if supplier is not None
        else ""
    )
    taxed = ""
    if tax is not None:
        code, base, vat = tax
        taxed = (
            f"<TaxInformation><TaxType>MVA</TaxType><TaxCode>{code}</TaxCode>"
            f"<TaxPercentage>25</TaxPercentage><TaxBase>{base}</TaxBase>"
            f"<{side}TaxAmount><Amount>{vat}</Amount></{side}TaxAmount></TaxInformation>"
        )
    xml = (
        f"<Line><RecordID>{record_id}</RecordID><AccountID>{account_id}</AccountID>"
        f"<ValueDate>{on.isoformat()}</ValueDate>{party}"
        f"<Description>{description}</Description>"
        f"<{side}Amount><Amount>{abs(value):.2f}</Amount></{side}Amount>{taxed}</Line>"
    )
    return xml, (value if value > 0 else Decimal("0.00"))


def _tx_xml(
    tx_id: str,
    on: date,
    description: str,
    lines: list[tuple[str, Decimal]],
) -> tuple[str, Decimal]:
    debit_sum = sum((debit for _, debit in lines), Decimal("0.00"))
    body = "".join(xml for xml, _ in lines)
    xml = (
        f"<Transaction><TransactionID>{tx_id}</TransactionID><Period>{on.month}</Period>"
        f"<PeriodYear>{on.year}</PeriodYear><TransactionDate>{on.isoformat()}</TransactionDate>"
        f"<Description>{description}</Description><GLPostingDate>{on.isoformat()}</GLPostingDate>"
        f"{body}</Transaction>"
    )
    return xml, debit_sum


def _build_fiken_saft(
    *,
    year: int = LAST_YEAR,
    orgnr: str = ORGNR,
    software: str = "Fiken AS",
    accounts: list[FikenAccount],
    vouchers: list[tuple[str, Decimal]],
    header_banks: list[HeaderBank] | None = None,
    customers_xml: str = "",
    suppliers_xml: str = "",
    end_date: date | None = None,
) -> bytes:
    end = end_date or date(year, 12, 31)
    total_debit = sum((debit for _, debit in vouchers), Decimal("0.00"))
    banks_xml = "".join(_header_bank_xml(bank) for bank in (header_banks or []))
    accounts_xml = "".join(_account_xml(account) for account in accounts)
    tx_body = "".join(xml for xml, _ in vouchers)
    entries = (
        f"<GeneralLedgerEntries><NumberOfEntries>{len(vouchers)}</NumberOfEntries>"
        f"<TotalDebit>{total_debit:.2f}</TotalDebit><TotalCredit>{total_debit:.2f}</TotalCredit>"
        f"<Journal><JournalID>GL</JournalID><Description>Hovedbok</Description><Type>GL</Type>"
        f"{tx_body}</Journal></GeneralLedgerEntries>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO"><Header>'
        "<AuditFileVersion>1.40</AuditFileVersion><AuditFileCountry>NO</AuditFileCountry>"
        f"<SoftwareCompanyName>{software}</SoftwareCompanyName>"
        f"<Company><RegistrationNumber>{orgnr}</RegistrationNumber><Name>Overgang AS</Name>"
        f"{banks_xml}</Company>"
        f"<SelectionCriteria><SelectionStartDate>{year}-01-01</SelectionStartDate>"
        f"<SelectionEndDate>{end.isoformat()}</SelectionEndDate></SelectionCriteria></Header>"
        f"<MasterFiles><GeneralLedgerAccounts>{accounts_xml}</GeneralLedgerAccounts>"
        f"<Customers>{customers_xml}</Customers><Suppliers>{suppliers_xml}</Suppliers>"
        f"<TaxTable><TaxTableEntry><TaxType>MVA</TaxType>"
        "<TaxCodeDetails><TaxCode>3</TaxCode><StandardTaxCode>3</StandardTaxCode></TaxCodeDetails>"
        "<TaxCodeDetails><TaxCode>1</TaxCode><StandardTaxCode>1</StandardTaxCode></TaxCodeDetails>"
        "</TaxTableEntry></TaxTable></MasterFiles>"
        f"{entries}</AuditFile>"
    ).encode()


def _fiken_two_bank_file(
    *,
    year: int = LAST_YEAR,
    orgnr: str = ORGNR,
    zero_opening: bool = False,
    header_banks: list[HeaderBank] | None = None,
    extra_accounts: list[FikenAccount] | None = None,
    extra_vouchers: list[tuple[str, Decimal]] | None = None,
    desc_01: str = "1920:01 - Nordea Brukskonto",
    desc_02: str = "1920:02 - DNB Sparekonto",
) -> bytes:
    """Two-bank Fiken SAF-T with IB (100k + 50k), a 12.5k sale, and a 20k bank transfer."""
    ib_01 = Decimal("0.00") if zero_opening else Decimal("100000.00")
    ib_02 = Decimal("0.00") if zero_opening else Decimal("50000.00")
    ib_eq = -(ib_01 + ib_02)

    close_01 = ib_01 + Decimal("12500.00") - Decimal("20000.00")
    close_02 = ib_02 + Decimal("20000.00")

    accounts: list[FikenAccount] = [
        ("1920:01", desc_01, CURRENT, "1920", f"{ib_01:.2f}", f"{close_01:.2f}"),
        ("1920:02", desc_02, CURRENT, "1920", f"{ib_02:.2f}", f"{close_02:.2f}"),
        ("2050", "Annen egenkapital", EQUITY, "2050", f"{ib_eq:.2f}", f"{ib_eq:.2f}"),
        ("3000", "Salgsinntekt", REVENUE, "3000", "0.00", "-10000.00"),
        ("2700", "Utgående merverdiavgift", LIAB, "2740", "0.00", "-2500.00"),
        # Unused zero-balance, zero-line template account: must be omitted from source_accounts.
        ("6999", "Ubrukt mal", COST, "7700", "0.00", "0.00"),
    ]
    if extra_accounts:
        accounts.extend(extra_accounts)

    vouchers: list[tuple[str, Decimal]] = [
        _tx_xml(
            "1",
            date(year, 2, 10),
            "Konsulentsalg",
            [
                _tx_line("1", "1920:01", "12500.00", date(year, 2, 10), description="Innbetaling"),
                _tx_line(
                    "2",
                    "3000",
                    "-10000.00",
                    date(year, 2, 10),
                    description="Salg",
                    tax=("3", "10000.00", "2500.00"),
                ),
                _tx_line("3", "2700", "-2500.00", date(year, 2, 10), description="Utgående mva"),
            ],
        ),
        _tx_xml(
            "2",
            date(year, 3, 5),
            "Overføring til sparekonto",
            [
                _tx_line(
                    "1",
                    "1920:02",
                    "20000.00",
                    date(year, 3, 5),
                    description="Overført fra brukskonto",
                ),
                _tx_line(
                    "2",
                    "1920:01",
                    "-20000.00",
                    date(year, 3, 5),
                    description="Overført til sparekonto",
                ),
            ],
        ),
    ]
    if extra_vouchers:
        vouchers.extend(extra_vouchers)

    return _build_fiken_saft(
        year=year,
        orgnr=orgnr,
        accounts=accounts,
        vouchers=vouchers,
        header_banks=header_banks,
    )


def _put_mapping(
    client: TestClient,
    company_id: int,
    import_id: int,
    mappings: list[dict[str, Any]],
    *,
    headers: dict[str, str] | None = None,
) -> Any:
    return write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/saft/innlesing/{import_id}/kontokobling",
        json={"mappings": mappings},
        headers=headers or {},
    )


def _source_by_id(review: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["source_id"]: item for item in review["source_accounts"]}


def _create_account(
    client: TestClient,
    company_id: int,
    number: str,
    description: str,
    *,
    year: int = LAST_YEAR,
    account_type: str = "eiendel",
    grouping_category: str = CURRENT,
    grouping_code: str = "1920",
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        params={"aar": year},
        json={
            "number": number,
            "description": description,
            "account_type": account_type,
            "grouping_category": grouping_category,
            "grouping_code": grouping_code,
        },
    )
    assert response.status_code == 201, response.text
    accounts: list[dict[str, Any]] = response.json()["accounts"]
    return next(acc for acc in accounts if acc["number"] == number)


def _db_account(client: TestClient, company_id: int, number: str) -> Account | None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _fetch() -> Account | None:
        async with sessions() as db:
            row: Account | None = await db.scalar(
                select(Account).where(
                    Account.company_id == company_id,
                    Account.account_number == number,
                )
            )
            return row

    return _on_loop(client, _fetch)


def _db_mappings(client: TestClient, company_id: int) -> list[SaftAccountMapping]:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _fetch() -> list[SaftAccountMapping]:
        async with sessions() as db:
            rows = await db.scalars(
                select(SaftAccountMapping)
                .where(SaftAccountMapping.company_id == company_id)
                .order_by(SaftAccountMapping.source_account_id)
            )
            return list(rows)

    return _on_loop(client, _fetch)


# --- 1. Fiken multi-bank auto-split (happy path) ----------------------------------------


def test_fiken_multi_bank_auto_split_posts_separate_balances_vouchers_and_overview(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]

    uploaded = _upload(client, cid, ("fiken.xml", _fiken_two_bank_file()))
    read = _get(client, cid, uploaded["id"])
    assert read["status"] == "ready", read
    assert read["may_post"] is True

    review = read["review"]
    assert review["postable"] is True, review["findings"]
    assert review["unused_source_accounts"] >= 1
    assert "bankkontoer_fordelt" in _codes(review)

    sources = _source_by_id(review)
    assert "6999" not in sources
    assert sources["1920:01"]["target_number"] == "1920"
    assert sources["1920:01"]["collision_group"] == "1920"
    assert sources["1920:01"]["is_bank_account"] is True
    assert sources["1920:01"]["auto_split"] is False
    assert sources["1920:01"]["target_exists"] is True
    assert Decimal(sources["1920:01"]["opening_balance"]) == Decimal("100000.00")
    assert Decimal(sources["1920:01"]["closing_balance"]) == Decimal("92500.00")
    assert sources["1920:01"]["line_count"] == 2

    assert sources["1920:02"]["target_number"] == "1921"
    assert sources["1920:02"]["collision_group"] == "1920"
    assert sources["1920:02"]["auto_split"] is True
    assert sources["1920:02"]["target_exists"] is False
    assert sources["1920:02"]["is_bank_account"] is True
    assert Decimal(sources["1920:02"]["opening_balance"]) == Decimal("50000.00")
    assert Decimal(sources["1920:02"]["closing_balance"]) == Decimal("70000.00")
    assert sources["1920:02"]["line_count"] == 1

    added = {item["number"]: item for item in review["accounts_to_add"]}
    assert "1921" in added
    assert added["1921"]["is_bank_account"] is True
    assert added["1921"]["description"] == "DNB Sparekonto"

    posted = _post(client, cid, read["id"])
    assert posted.status_code == 202, posted.text
    done = _get(client, cid, read["id"])
    assert done["status"] == "posted", done

    # Opening balance splits 1920:01 -> 1920 (100k) and 1920:02 -> 1921 (50k).
    opening_state = client.get(f"/api/v1/companies/{cid}/inngaende-balanse").json()
    ib_by_account = {
        line["account_number"]: Decimal(line["debit"]) - Decimal(line["credit"])
        for line in opening_state["standing"]["lines"]
    }
    assert ib_by_account["1920"] == Decimal("100000.00")
    assert ib_by_account["1921"] == Decimal("50000.00")

    # Inter-bank transfer posts Dr 1921 / Cr 1920 (never self-canceling 1920 <-> 1920).
    imported = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "journal": "IMPORT"}
    ).json()
    transfer = next(v for v in imported["vouchers"] if v["voucher_no"] == f"{LAST_YEAR}-2")
    transfer_sides = {
        (line["account_number"], Decimal(line["debit"]), Decimal(line["credit"]))
        for line in transfer["lines"]
    }
    assert transfer_sides == {
        ("1921", Decimal("20000.00"), Decimal("0.00")),
        ("1920", Decimal("0.00"), Decimal("20000.00")),
    }

    bal_1920 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "1920"}
    ).json()
    bal_1921 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "1921"}
    ).json()
    assert Decimal(bal_1920["closing_balance"]) == Decimal("92500.00")
    assert Decimal(bal_1921["closing_balance"]) == Decimal("70000.00")

    # 1921 is marked is_bank_account=True in DB and counted in the overview bank total.
    acct_1921 = _db_account(client, cid, "1921")
    assert acct_1921 is not None
    assert acct_1921.is_bank_account is True

    overview = client.get(
        f"/api/v1/companies/{cid}/cashflow/summary", params={"financial_year": LAST_YEAR}
    )
    assert overview.status_code == 200, overview.text
    assert Decimal(overview.json()["cash_position"]) == Decimal("162500.00")


# --- 2. Custom user mapping via PUT .../kontokobling ------------------------------------


def test_custom_mapping_to_new_bank_account_creates_and_routes(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]
    uploaded = _upload(client, cid, ("fiken.xml", _fiken_two_bank_file()))
    import_id = uploaded["id"]

    updated = _put_mapping(
        client,
        cid,
        import_id,
        [
            {
                "source_id": "1920:02",
                "target_number": "1925",
                "description": "DNB Driftskonto",
                "is_bank_account": True,
            }
        ],
    )
    assert updated.status_code == 202, updated.text

    read = _get(client, cid, import_id)
    assert read["status"] == "ready", read
    review = read["review"]
    sources = _source_by_id(review)
    assert sources["1920:02"]["target_number"] == "1925"
    assert sources["1920:02"]["auto_split"] is False
    assert sources["1920:02"]["target_exists"] is False
    assert sources["1920:02"]["is_bank_account"] is True

    added = {item["number"]: item for item in review["accounts_to_add"]}
    assert "1925" in added
    assert "1921" not in added
    assert added["1925"]["description"] == "DNB Driftskonto"
    assert added["1925"]["is_bank_account"] is True

    assert _post(client, cid, import_id).status_code == 202
    assert _get(client, cid, import_id)["status"] == "posted"

    acct_1925 = _db_account(client, cid, "1925")
    assert acct_1925 is not None
    assert acct_1925.description == "DNB Driftskonto"
    assert acct_1925.is_bank_account is True
    assert _db_account(client, cid, "1921") is None

    bal_1925 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "1925"}
    ).json()
    assert Decimal(bal_1925["closing_balance"]) == Decimal("70000.00")


def test_custom_mapping_to_existing_account_marks_bank_without_recreating(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]
    _create_account(client, cid, "1923", "Sparekonto eksisterende")
    before = _db_account(client, cid, "1923")
    assert before is not None and before.is_bank_account is False

    uploaded = _upload(client, cid, ("fiken.xml", _fiken_two_bank_file()))
    import_id = uploaded["id"]

    updated = _put_mapping(
        client,
        cid,
        import_id,
        [{"source_id": "1920:02", "target_number": "1923", "is_bank_account": True}],
    )
    assert updated.status_code == 202, updated.text

    read = _get(client, cid, import_id)
    review = read["review"]
    assert all(item["number"] != "1923" for item in review["accounts_to_add"])
    assert all(item["number"] != "1921" for item in review["accounts_to_add"])
    src_02 = _source_by_id(review)["1920:02"]
    assert src_02["target_number"] == "1923"
    assert src_02["target_exists"] is True
    assert src_02["is_bank_account"] is True

    assert _post(client, cid, import_id).status_code == 202
    assert _get(client, cid, import_id)["status"] == "posted"

    after = _db_account(client, cid, "1923")
    assert after is not None and after.is_bank_account is True
    bal_1923 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "1923"}
    ).json()
    assert Decimal(bal_1923["closing_balance"]) == Decimal("70000.00")


def test_empty_mappings_merges_auto_split_bank_accounts_back_to_1920(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]
    uploaded = _upload(client, cid, ("fiken.xml", _fiken_two_bank_file()))
    import_id = uploaded["id"]
    assert "bankkontoer_fordelt" in _codes(_get(client, cid, import_id)["review"])

    merged = _put_mapping(client, cid, import_id, [])
    assert merged.status_code == 202, merged.text

    read = _get(client, cid, import_id)
    review = read["review"]
    sources = _source_by_id(review)
    assert sources["1920:01"]["target_number"] == "1920"
    assert sources["1920:02"]["target_number"] == "1920"
    assert sources["1920:02"]["auto_split"] is False
    assert all(item["number"] != "1921" for item in review["accounts_to_add"])
    codes = _codes(review)
    assert "bankkontoer_fordelt" not in codes
    assert "kontoer_slatt_sammen" in codes

    assert _post(client, cid, import_id).status_code == 202
    assert _get(client, cid, import_id)["status"] == "posted"
    assert _db_account(client, cid, "1921") is None

    bal_1920 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "1920"}
    ).json()
    assert Decimal(bal_1920["closing_balance"]) == Decimal("162500.00")


def test_non_bank_pnl_remap_creates_non_bank_account_and_routes_vouchers(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]
    xml = _fiken_two_bank_file(
        extra_accounts=[("6540:01", "Inventar kontor", COST, "6500", "0.00", "4000.00")],
        extra_vouchers=[
            _tx_xml(
                "3",
                date(LAST_YEAR, 4, 1),
                "Kjøp av stol",
                [
                    _tx_line("1", "6540:01", "4000.00", date(LAST_YEAR, 4, 1)),
                    _tx_line("2", "1920:01", "-4000.00", date(LAST_YEAR, 4, 1)),
                ],
            )
        ],
    )
    uploaded = _upload(client, cid, ("fiken-pnl.xml", xml))
    import_id = uploaded["id"]

    updated = _put_mapping(
        client,
        cid,
        import_id,
        [
            {
                "source_id": "6540:01",
                "target_number": "6541",
                "description": "Kontorinventar spesial",
                "is_bank_account": False,
            }
        ],
    )
    assert updated.status_code == 202, updated.text

    read = _get(client, cid, import_id)
    added = {item["number"]: item for item in read["review"]["accounts_to_add"]}
    assert "6541" in added
    assert added["6541"]["is_bank_account"] is False
    assert added["6541"]["description"] == "Kontorinventar spesial"

    assert _post(client, cid, import_id).status_code == 202
    assert _get(client, cid, import_id)["status"] == "posted"

    acct_6541 = _db_account(client, cid, "6541")
    assert acct_6541 is not None
    assert acct_6541.is_bank_account is False
    bal_6541 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "6541"}
    ).json()
    assert Decimal(bal_6541["closing_balance"]) == Decimal("4000.00")


# --- 3. Guardrail validations -----------------------------------------------------------


def test_account_mapping_guardrails_reject_invalid_targets_and_states(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]

    # Create and deactivate an existing account to verify deactivated targets are refused.
    created_1928 = _create_account(client, cid, "1928", "Gammel bankkonto")
    deactivated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{created_1928['id']}",
        params={"aar": LAST_YEAR},
        json={"is_active": False},
    )
    assert deactivated.status_code == 200, deactivated.text

    xml = _fiken_two_bank_file(
        extra_accounts=[
            ("1500:10001", "Kunde Alfa", CURRENT, "1500", "0.00", "0.00"),
            ("2400:20001", "Leverandør Beta", LIAB, "2400", "0.00", "0.00"),
            ("2710", "Inngående mva", LIAB, "2740", "0.00", "500.00"),
            ("6540:01", "Inventar", COST, "6500", "0.00", "2000.00"),
        ],
        extra_vouchers=[
            _tx_xml(
                "3",
                date(LAST_YEAR, 4, 2),
                "Faktura fra leverandør",
                [
                    _tx_line(
                        "1",
                        "6540:01",
                        "2000.00",
                        date(LAST_YEAR, 4, 2),
                        tax=("1", "2000.00", "500.00"),
                    ),
                    _tx_line("2", "2710", "500.00", date(LAST_YEAR, 4, 2)),
                    _tx_line("3", "2400:20001", "-2500.00", date(LAST_YEAR, 4, 2)),
                ],
            ),
            _tx_xml(
                "4",
                date(LAST_YEAR, 4, 3),
                "Kundefordring oppgjort",
                [
                    _tx_line("1", "1500:10001", "1000.00", date(LAST_YEAR, 4, 3)),
                    _tx_line("2", "1920:01", "-1000.00", date(LAST_YEAR, 4, 3)),
                ],
            ),
        ],
    )
    uploaded = _upload(client, cid, ("guardrails.xml", xml))
    import_id = uploaded["id"]
    read = _get(client, cid, import_id)
    assert read["status"] == "ready", read
    sources = _source_by_id(read["review"])
    assert sources["1500:10001"]["locked_reason"] == "reskontro"
    assert sources["2400:20001"]["locked_reason"] == "reskontro"
    assert sources["2700"]["locked_reason"] == "mva"
    assert sources["2710"]["locked_reason"] == "mva"

    invalid_cases: list[tuple[str, dict[str, Any]]] = [
        ("reskontro AR", {"source_id": "1500:10001", "target_number": "1501"}),
        ("reskontro AP", {"source_id": "2400:20001", "target_number": "2401"}),
        ("mva output", {"source_id": "2700", "target_number": "2705"}),
        ("mva input", {"source_id": "2710", "target_number": "2715"}),
        ("balance to P&L", {"source_id": "1920:02", "target_number": "6540"}),
        ("P&L to balance", {"source_id": "6540:01", "target_number": "1921"}),
        ("non-digit target", {"source_id": "1920:02", "target_number": "abcd"}),
        ("class 9 target", {"source_id": "1920:02", "target_number": "9999"}),
        ("class 0 target", {"source_id": "1920:02", "target_number": "0100"}),
        ("deactivated target", {"source_id": "1920:02", "target_number": "1928"}),
        (
            "bank flag on class 6",
            {"source_id": "6540:01", "target_number": "6541", "is_bank_account": True},
        ),
        (
            "bank flag on reserved 1500",
            {"source_id": "1920:02", "target_number": "1500", "is_bank_account": True},
        ),
        (
            "bank flag on reserved 2400",
            {"source_id": "1920:02", "target_number": "2400", "is_bank_account": True},
        ),
        ("unknown source_id", {"source_id": "8888:99", "target_number": "8888"}),
    ]
    for label, entry in invalid_cases:
        resp = _put_mapping(client, cid, import_id, [entry])
        assert resp.status_code == 422, f"{label}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "invalid_account_mapping", f"{label}: {resp.json()}"

    # Too-short target number ("19") is rejected at request validation (422).
    too_short = _put_mapping(
        client, cid, import_id, [{"source_id": "1920:02", "target_number": "19"}]
    )
    assert too_short.status_code == 422, too_short.text

    # Comparison import refuses mapping updates with 422 import_not_postable.
    compared = _upload(client, cid, ("cmp.xml", _fiken_two_bank_file()), compare=True)
    cmp_resp = _put_mapping(client, cid, compared["id"], [])
    assert cmp_resp.status_code == 422, cmp_resp.text
    assert cmp_resp.json()["code"] == "import_not_postable"

    # Already-posted import refuses mapping updates (409 import_busy).
    assert _post(client, cid, import_id).status_code == 202
    assert _get(client, cid, import_id)["status"] == "posted"
    posted_resp = _put_mapping(client, cid, import_id, [])
    assert posted_resp.status_code == 409, posted_resp.text
    assert posted_resp.json()["code"] == "import_busy"


# --- 4. Zero-opening durable mapping, compare, and year-2 inheritance -------------------


def test_zero_opening_persists_mapping_for_compare_and_year_2_inheritance(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]

    year1_xml = _fiken_two_bank_file(year=EARLIER, zero_opening=True)
    uploaded_y1 = _upload(client, cid, (f"fiken-{EARLIER}.xml", year1_xml))
    y1_id = uploaded_y1["id"]
    y1_read = _get(client, cid, y1_id)
    assert y1_read["review"]["opening"]["action"] == "none"

    # Verify zero-opening voucher-only merge still emits kontoer_slatt_sammen.
    assert _put_mapping(client, cid, y1_id, []).status_code == 202
    merged_review = _get(client, cid, y1_id)["review"]
    assert "kontoer_slatt_sammen" in _codes(merged_review)

    # Now choose a custom bank target 1925 and post year 1.
    assert (
        _put_mapping(
            client,
            cid,
            y1_id,
            [
                {
                    "source_id": "1920:02",
                    "target_number": "1925",
                    "description": "DNB Sparekonto",
                    "is_bank_account": True,
                }
            ],
        ).status_code
        == 202
    )
    assert _post(client, cid, y1_id).status_code == 202
    assert _get(client, cid, y1_id)["status"] == "posted"

    # Durable saft_account_mapping row is persisted in DB.
    persisted = _db_mappings(client, cid)
    assert len(persisted) == 1
    assert persisted[0].source_account_id == "1920:02"
    assert persisted[0].target_account_number == "1925"
    assert persisted[0].is_bank_account is True

    # Both comparison endpoints match with zero account differences even without an IB voucher.
    sync_cmp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/sammenligning",
        files={"file": (f"fiken-{EARLIER}.xml", year1_xml, "application/xml")},
    )
    assert sync_cmp.status_code == 200, sync_cmp.text
    sync_body = sync_cmp.json()
    assert sync_body["matches"] is True, sync_body
    assert sync_body["accounts"] == []

    async_cmp = _upload(client, cid, (f"fiken-{EARLIER}.xml", year1_xml), compare=True)
    async_body = _get(client, cid, async_cmp["id"])["review"]
    assert async_body["kind"] == "sammenligning"
    assert async_body["matches"] is True, async_body
    assert async_body["accounts"] == []

    # Upload year 2 with the same 1920:01 and 1920:02: review auto-inherits 1920:02 -> 1925.
    year2_xml = _build_fiken_saft(
        year=LAST_YEAR,
        accounts=[
            ("1920:01", "Nordea Brukskonto", CURRENT, "1920", "-7500.00", "-12500.00"),
            ("1920:02", "DNB Sparekonto", CURRENT, "1920", "20000.00", "25000.00"),
            ("2050", "Annen egenkapital", EQUITY, "2050", "-10000.00", "-10000.00"),
            ("2740", "Oppgjørskonto mva", LIAB, "2740", "-2500.00", "-2500.00"),
        ],
        vouchers=[
            _tx_xml(
                "10",
                date(LAST_YEAR, 1, 15),
                "Ny overføring år 2",
                [
                    _tx_line("1", "1920:02", "5000.00", date(LAST_YEAR, 1, 15)),
                    _tx_line("2", "1920:01", "-5000.00", date(LAST_YEAR, 1, 15)),
                ],
            )
        ],
    )
    uploaded_y2 = _upload(client, cid, (f"fiken-{LAST_YEAR}.xml", year2_xml))
    y2_read = _get(client, cid, uploaded_y2["id"])
    assert y2_read["status"] == "ready", y2_read
    y2_sources = _source_by_id(y2_read["review"])
    assert y2_sources["1920:01"]["target_number"] == "1920"
    assert y2_sources["1920:02"]["target_number"] == "1925"
    assert y2_sources["1920:02"]["target_exists"] is True
    assert y2_sources["1920:02"]["auto_split"] is False
    assert y2_read["review"]["accounts_to_add"] == []
    assert "bankkontoer_fordelt" not in _codes(y2_read["review"])

    assert _post(client, cid, uploaded_y2["id"]).status_code == 202
    assert _get(client, cid, uploaded_y2["id"])["status"] == "posted"

    bal_1925_y2 = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": LAST_YEAR, "konto": "1925"}
    ).json()
    assert Decimal(bal_1925_y2["opening_balance"]) == Decimal("20000.00")
    assert Decimal(bal_1925_y2["closing_balance"]) == Decimal("25000.00")


# --- 5. Single-bank Fiken & Farm NIBIO non-regression -----------------------------------


def test_single_bank_fiken_stays_on_1920_without_auto_split(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]
    xml = _build_fiken_saft(
        year=LAST_YEAR,
        accounts=[
            ("1920:01", "Nordea Brukskonto", CURRENT, "1920", "80000.00", "92500.00"),
            ("2050", "Annen egenkapital", EQUITY, "2050", "-80000.00", "-80000.00"),
            ("3000", "Salgsinntekt", REVENUE, "3000", "0.00", "-10000.00"),
            ("2700", "Utgående mva", LIAB, "2740", "0.00", "-2500.00"),
        ],
        vouchers=[
            _tx_xml(
                "1",
                date(LAST_YEAR, 2, 1),
                "Salg",
                [
                    _tx_line("1", "1920:01", "12500.00", date(LAST_YEAR, 2, 1)),
                    _tx_line(
                        "2",
                        "3000",
                        "-10000.00",
                        date(LAST_YEAR, 2, 1),
                        tax=("3", "10000.00", "2500.00"),
                    ),
                    _tx_line("3", "2700", "-2500.00", date(LAST_YEAR, 2, 1)),
                ],
            )
        ],
    )
    uploaded = _upload(client, cid, ("single-bank.xml", xml))
    read = _get(client, cid, uploaded["id"])
    review = read["review"]
    src_01 = _source_by_id(review)["1920:01"]
    assert src_01["target_number"] == "1920"
    assert src_01["auto_split"] is False
    assert src_01["collision_group"] is None
    assert src_01["target_exists"] is True
    assert src_01["is_bank_account"] is True
    assert "bankkontoer_fordelt" not in _codes(review)
    assert review["accounts_to_add"] == []


def test_farm_nibio_accounts_stay_locked_and_extract_dimensions(client: TestClient) -> None:
    company = _books(client)
    cid = company["id"]
    farm_on = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})
    assert farm_on.status_code == 200, farm_on.text

    xml = _build_fiken_saft(
        year=LAST_YEAR,
        software="Tripletex",
        accounts=[
            ("1920", "Bankinnskudd", CURRENT, "1920", "50000.00", "40000.00"),
            ("145120", "Lagerbeh.: Storfe", CURRENT, "1400", "15000.00", "15000.00"),
            ("145120512", "Lagerbeh.: Storfe (Kyr)", CURRENT, "1400", "20000.00", "30000.00"),
            ("2050", "Annen egenkapital", EQUITY, "2050", "-85000.00", "-85000.00"),
        ],
        vouchers=[
            _tx_xml(
                "1",
                date(LAST_YEAR, 3, 10),
                "Kjøp av kyr",
                [
                    _tx_line("1", "145120512", "10000.00", date(LAST_YEAR, 3, 10)),
                    _tx_line("2", "1920", "-10000.00", date(LAST_YEAR, 3, 10)),
                ],
            )
        ],
    )
    uploaded = _upload(client, cid, ("farm.xml", xml))
    import_id = uploaded["id"]
    read = _get(client, cid, import_id)
    assert read["status"] == "ready", read
    review = read["review"]
    sources = _source_by_id(review)

    assert sources["145120"]["locked_reason"] == "landbruk_dimensjon"
    assert sources["145120"]["target_number"] == "1451"
    assert sources["145120512"]["locked_reason"] == "landbruk_dimensjon"
    assert sources["145120512"]["target_number"] == "1451"

    dims = {(item["code"], item["value"]) for item in review["dimensions_to_add"]}
    assert ("AVDELING", "20") in dims
    assert ("PRODUKT", "512") in dims

    rejected = _put_mapping(
        client,
        cid,
        import_id,
        [{"source_id": "145120512", "target_number": "1452"}],
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "invalid_account_mapping"


# --- 6. Header/Company/BankAccount GeneralLedgerAccountID matching ----------------------


def test_header_bank_account_gl_id_respects_primary_and_linked_ledger_account(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]
    _create_account(client, cid, "1924", "Nordea Drift")

    # Register BANK_PRIMARY as primary (no explicit GL -> 1920) and BANK_SECONDARY linked to 1924.
    b1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": BANK_PRIMARY, "label": "DNB Hovedkonto", "is_primary": True},
    )
    assert b1.status_code == 201, b1.text
    b2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": BANK_SECONDARY,
            "label": "Nordea Drift",
            "ledger_account_number": "1924",
            "is_primary": False,
        },
    )
    assert b2.status_code == 201, b2.text

    # Invert alphabetical order: 1920:02 carries BANK_PRIMARY and 1920:01 carries BANK_SECONDARY.
    xml = _fiken_two_bank_file(
        header_banks=[
            (BANK_SECONDARY, "Nordea Drift", "1920:01"),
            (BANK_PRIMARY, "DNB Hovedkonto", "1920:02"),
        ],
        desc_01="1920:01 - Nordea",
        desc_02="1920:02 - DNB",
    )
    uploaded = _upload(client, cid, ("header-banks.xml", xml))
    read = _get(client, cid, uploaded["id"])
    assert read["status"] == "ready", read
    sources = _source_by_id(read["review"])

    assert sources["1920:01"]["bank_account_number"] == BANK_SECONDARY
    assert sources["1920:01"]["target_number"] == "1924"
    assert sources["1920:01"]["target_exists"] is True

    assert sources["1920:02"]["bank_account_number"] == BANK_PRIMARY
    assert sources["1920:02"]["target_number"] == "1920"
    assert sources["1920:02"]["target_exists"] is True


def test_header_bank_account_primary_flag_wins_base_1920_over_alphabetical_order(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]
    b1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": BANK_PRIMARY, "label": "DNB Hovedkonto", "is_primary": True},
    )
    assert b1.status_code == 201, b1.text

    # 1920:02 is tied to primary BBAN via Header/Company/BankAccount, so 1920:02 gets 1920
    # and 1920:01 gets auto-split to 1921.
    xml = _fiken_two_bank_file(
        header_banks=[
            (BANK_SECONDARY, "Nordea Sparekonto", "1920:01"),
            (BANK_PRIMARY, "DNB Hovedkonto", "1920:02"),
        ],
        desc_01="Nordea Konto A",
        desc_02="DNB Konto B",
    )
    uploaded = _upload(client, cid, ("primary-wins.xml", xml))
    read = _get(client, cid, uploaded["id"])
    sources = _source_by_id(read["review"])

    assert sources["1920:02"]["bank_account_number"] == BANK_PRIMARY
    assert sources["1920:02"]["target_number"] == "1920"
    assert sources["1920:02"]["auto_split"] is False

    assert sources["1920:01"]["bank_account_number"] == BANK_SECONDARY
    assert sources["1920:01"]["target_number"] == "1921"
    assert sources["1920:01"]["auto_split"] is True


# --- 7. Permissions, company isolation, and English localization ------------------------


def test_cross_company_kontokobling_is_404_and_saved_mappings_are_isolated(
    client: TestClient,
) -> None:
    company_a = _books(client)
    cid_a = company_a["id"]
    company_b = _company(
        client, company_a["organization_id"], orgnr="915933149", name="Søsterselskap AS"
    )
    cid_b = company_b["id"]

    uploaded_a = _upload(client, cid_a, ("a.xml", _fiken_two_bank_file()))
    import_a = uploaded_a["id"]

    # Company B cannot update Company A's import (404, never leaks existence).
    cross = _put_mapping(client, cid_b, import_a, [])
    assert cross.status_code == 404, cross.text
    assert cross.json()["code"] == "import_not_found"

    # Company A saves 1920:02 -> 1925; Company B must not inherit Company A's mapping.
    assert (
        _put_mapping(
            client,
            cid_a,
            import_a,
            [{"source_id": "1920:02", "target_number": "1925", "is_bank_account": True}],
        ).status_code
        == 202
    )
    assert _post(client, cid_a, import_a).status_code == 202
    assert _get(client, cid_a, import_a)["status"] == "posted"

    uploaded_b = _upload(client, cid_b, ("b.xml", _fiken_two_bank_file(orgnr="915933149")))
    read_b = _get(client, cid_b, uploaded_b["id"])
    assert _source_by_id(read_b["review"])["1920:02"]["target_number"] == "1921"


def test_english_localization_on_findings_and_mapping_validation_errors(
    client: TestClient,
) -> None:
    company = _books(client)
    cid = company["id"]
    en_headers = {"Accept-Language": "en"}

    uploaded = _upload(client, cid, ("en.xml", _fiken_two_bank_file()))
    import_id = uploaded["id"]

    # Review finding bankkontoer_fordelt renders in English.
    en_read = client.get(f"/api/v1/companies/{cid}/saft/innlesing/{import_id}", headers=en_headers)
    assert en_read.status_code == 200, en_read.text
    split_finding = next(
        f for f in en_read.json()["review"]["findings"] if f["code"] == "bankkontoer_fordelt"
    )
    assert "multiple bank accounts" in split_finding["message"].lower()
    assert "Bankkontoer i filen" not in split_finding["message"]

    # Validation errors on PUT .../kontokobling render in English.
    cross_class = _put_mapping(
        client,
        cid,
        import_id,
        [{"source_id": "1920:02", "target_number": "6540"}],
        headers=en_headers,
    )
    assert cross_class.status_code == 422, cross_class.text
    assert "balance-sheet accounts" in cross_class.json()["detail"].lower()

    mva_err = _put_mapping(
        client,
        cid,
        import_id,
        [{"source_id": "2700", "target_number": "2705"}],
        headers=en_headers,
    )
    assert mva_err.status_code == 422, mva_err.text
    assert "vat account" in mva_err.json()["detail"].lower()

    unknown_err = _put_mapping(
        client,
        cid,
        import_id,
        [{"source_id": "7777:01", "target_number": "7777"}],
        headers=en_headers,
    )
    assert unknown_err.status_code == 422, unknown_err.text
    assert "does not exist in this import" in unknown_err.json()["detail"].lower()

    # Merge to 1920 and verify kontoer_slatt_sammen renders in English too.
    assert _put_mapping(client, cid, import_id, [], headers=en_headers).status_code == 202
    en_merged = client.get(
        f"/api/v1/companies/{cid}/saft/innlesing/{import_id}", headers=en_headers
    )
    assert en_merged.status_code == 200, en_merged.text
    merged_finding = next(
        f for f in en_merged.json()["review"]["findings"] if f["code"] == "kontoer_slatt_sammen"
    )
    assert "multiple sub-accounts" in merged_finding["message"].lower()


@pytest.mark.parametrize("strategy", ["existing_account", "merge_to_1920"])
def test_member_can_remap_to_existing_account_to_unlock_may_post(
    client: TestClient, strategy: str
) -> None:
    company = _books(client)
    cid = company["id"]
    if strategy == "existing_account":
        _create_account(client, cid, "1923", "Sparekonto")

    join_company(client, cid, email=f"medlem-{strategy}@example.no", role="member")

    uploaded = _upload(client, cid, ("member.xml", _fiken_two_bank_file()))
    import_id = uploaded["id"]
    initial = _get(client, cid, import_id)
    # Auto-split proposes new account 1921, which a Medlem (no ledger:chart) cannot add.
    assert initial["review"]["accounts_to_add"]
    assert initial["may_post"] is False

    # Mapping onto an existing account eliminates accounts_to_add and unlocks may_post.
    payload = (
        [{"source_id": "1920:02", "target_number": "1923"}]
        if strategy == "existing_account"
        else []
    )
    updated = _put_mapping(client, cid, import_id, payload)
    assert updated.status_code == 202, updated.text

    refreshed = _get(client, cid, import_id)
    assert refreshed["review"]["accounts_to_add"] == []
    assert refreshed["may_post"] is True

    posted = _post(client, cid, import_id)
    assert posted.status_code == 202, posted.text
    assert _get(client, cid, import_id)["status"] == "posted"
