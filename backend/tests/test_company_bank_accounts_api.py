"""Several kontonummer per company, and which one an invoice is paid into.

A company has as many accounts as its bank gave it (a driftskonto to invoice
against, a skattetrekkskonto that skattebetalingsloven § 5-12 requires be kept
apart from the operating money), and exactly one of them is the default an
invoice falls back to. The two rules worth breaking a test over are that there
is never more than one default while the company has accounts at all, and that
deleting an account never rewrites what an issued document already said.
"""

from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import join_company, register, write
from tests.test_cashflow_api import ORGNR, OTHER_ORGNR, THIS_YEAR, signed_in_company

# Two numbers whose mod-11 check digits work out. The third is the first with a
# transposed pair, which is exactly what the check digit exists to catch.
DRIFT = "15062033158"
SKATTETREKK = "98765432103"
SPARE = "12345678903"
TRANSPOSED = "15062033518"


def add_account(client: TestClient, company_id: int, account: str, **extra: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": account, **extra},
    )


def accounts_of(client: TestClient, company_id: int) -> list[dict[str, Any]]:
    response = client.get(f"/api/v1/companies/{company_id}")
    assert response.status_code == 200, response.text
    listed: list[dict[str, Any]] = response.json()["bank_accounts"]
    return listed


def id_of(company: dict[str, Any], account: str) -> int:
    return int(next(held["id"] for held in company["bank_accounts"] if held["account"] == account))


def a_company_with(client: TestClient, *numbers: str) -> dict[str, Any]:
    """Books with the given accounts, in order. The first one is the primary."""
    company = signed_in_company(client)
    for number in numbers:
        assert add_account(client, company["id"], number).status_code == 201
    listed: dict[str, Any] = client.get(f"/api/v1/companies/{company['id']}").json()
    return listed


# --- The list -----------------------------------------------------------------------


def test_a_new_company_has_no_accounts_and_says_so(client: TestClient) -> None:
    """Empty rather than absent: it is the state that stops an invoice."""
    company = signed_in_company(client)
    assert company["bank_accounts"] == []


def test_the_account_given_at_signup_becomes_the_primary(client: TestClient) -> None:
    """The signup form asks for one, and one account is always the default."""
    session = register(client)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Nordmann Consulting AS",
            "first_financial_year": THIS_YEAR,
            "bank_account": "1506.20.33158",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["bank_accounts"] == [
        {
            "id": id_of(created.json(), DRIFT),
            "account": DRIFT,
            "account_kind": "norsk_bank",
            "currency": "NOK",
            "ledger_account_number": None,
            "label": None,
            "bank_name": None,
            "iban": None,
            "bic": None,
            "is_primary": True,
            "ocr_enabled": False,
            "ocr_kid_format": "unik",
            "ocr_kid_length": 10,
            "ocr_kid_modulus": "mod10",
        }
    ]


def test_the_first_account_is_primary_however_it_was_asked_for(client: TestClient) -> None:
    """A company with accounts and no default has nowhere to be paid."""
    company = signed_in_company(client)
    added = add_account(client, company["id"], DRIFT, is_primary=False)
    assert added.status_code == 201, added.text
    assert added.json()["bank_accounts"][0]["is_primary"] is True


def test_a_second_account_does_not_take_the_marking(client: TestClient) -> None:
    company = a_company_with(client, DRIFT, SKATTETREKK)
    assert [(held["account"], held["is_primary"]) for held in company["bank_accounts"]] == [
        (DRIFT, True),
        (SKATTETREKK, False),
    ]


def test_the_primary_is_listed_first(client: TestClient) -> None:
    """The interface reads "the first one" as "where invoices are paid"."""
    company = a_company_with(client, DRIFT, SKATTETREKK)
    promoted = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, SKATTETREKK)}",
        json={"is_primary": True},
    )
    assert promoted.status_code == 200, promoted.text
    assert [held["account"] for held in promoted.json()["bank_accounts"]] == [SKATTETREKK, DRIFT]


# --- One default, always ------------------------------------------------------------


def test_promoting_one_account_demotes_the_other(client: TestClient) -> None:
    company = a_company_with(client, DRIFT, SKATTETREKK, SPARE)
    promoted = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, SPARE)}",
        json={"is_primary": True},
    )
    assert promoted.status_code == 200, promoted.text
    marked = [held["account"] for held in promoted.json()["bank_accounts"] if held["is_primary"]]
    assert marked == [SPARE]


def test_an_account_added_as_primary_takes_the_marking_over(client: TestClient) -> None:
    """The insert and the demotion are one request, and the index is checked per
    statement: a moment with two marked rows is a violation even when the same
    flush would have fixed it."""
    company = a_company_with(client, DRIFT)
    added = add_account(client, company["id"], SKATTETREKK, is_primary=True)
    assert added.status_code == 201, added.text
    assert [(h["account"], h["is_primary"]) for h in added.json()["bank_accounts"]] == [
        (SKATTETREKK, True),
        (DRIFT, False),
    ]


def test_the_marking_moves_back_to_an_older_account(client: TestClient) -> None:
    """The direction that orders the two updates the other way round."""
    company = a_company_with(client, DRIFT, SKATTETREKK)
    write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, SKATTETREKK)}",
        json={"is_primary": True},
    )
    back = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, DRIFT)}",
        json={"is_primary": True},
    )
    assert back.status_code == 200, back.text
    assert [h["account"] for h in back.json()["bank_accounts"] if h["is_primary"]] == [DRIFT]


def test_the_primary_cannot_simply_be_unmarked(client: TestClient) -> None:
    """The way to move it is to promote another account, and the message says so."""
    company = a_company_with(client, DRIFT, SKATTETREKK)
    refused = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, DRIFT)}",
        json={"is_primary": False},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "primary_bank_account_required"
    assert accounts_of(client, company["id"])[0]["is_primary"] is True


def test_resubmitting_a_non_primary_account_unchanged_is_accepted(client: TestClient) -> None:
    """A form that sends every field it shows must go on working.

    ``is_primary: false`` on an account that is not primary changes nothing, and
    refusing it would make the edit form unusable on every account but one.
    """
    company = a_company_with(client, DRIFT, SKATTETREKK)
    saved = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, SKATTETREKK)}",
        json={"account": SKATTETREKK, "is_primary": False},
    )
    assert saved.status_code == 200, saved.text


# --- What is refused ----------------------------------------------------------------


def test_a_number_with_a_bad_check_digit_is_refused(client: TestClient) -> None:
    company = signed_in_company(client)
    response = add_account(client, company["id"], TRANSPOSED)
    assert response.status_code == 422
    assert "feil kontrollsiffer" in response.json()["detail"]
    assert accounts_of(client, company["id"]) == []


def test_an_empty_account_number_returns_domain_invalid_bank_account(client: TestClient) -> None:
    """Empty strings hit domain validation instead of raw Pydantic RequestValidationError."""
    company = a_company_with(client, DRIFT)

    added = add_account(client, company["id"], "")
    assert added.status_code == 422, added.text
    assert added.json()["code"] == "invalid_bank_account"
    assert "tomt" in added.json()["detail"]

    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, DRIFT)}",
        json={"account": ""},
    )
    assert patched.status_code == 422, patched.text
    assert patched.json()["code"] == "invalid_bank_account"
    assert [held["account"] for held in accounts_of(client, company["id"])] == [DRIFT]


def test_the_same_number_twice_on_one_company_is_refused(client: TestClient) -> None:
    company = a_company_with(client, DRIFT)
    response = add_account(client, company["id"], "1506.20.33158")
    assert response.status_code == 409
    assert response.json()["code"] == "duplicate_bank_account"


def test_two_companies_may_name_the_same_account(client: TestClient) -> None:
    """The ENK that became an AS is the ordinary case, not a collision."""
    session = register(client)
    organization_id = session["memberships"][0]["organization_id"]
    for orgnr in (ORGNR, OTHER_ORGNR):
        created = write(
            client,
            "POST",
            "/api/v1/companies",
            json={
                "organization_id": organization_id,
                "orgnr": orgnr,
                "name": f"Selskap {orgnr}",
                "first_financial_year": THIS_YEAR,
                "bank_account": DRIFT,
            },
        )
        assert created.status_code == 201, created.text


def test_an_ordinary_member_cannot_change_where_the_money_goes(client: TestClient) -> None:
    """ORGANIZATION_MANAGE, not LEDGER_WRITE.

    Where a customer is told to send money is a statement about the entity that
    every future invoice repeats, not a bookkeeping entry.
    """
    company = a_company_with(client, DRIFT)
    join_company(client, company["id"], email="kollega@example.no")
    assert add_account(client, company["id"], SKATTETREKK).status_code == 403


# --- Deleting -----------------------------------------------------------------------


def test_deleting_the_primary_promotes_the_oldest_that_remains(client: TestClient) -> None:
    company = a_company_with(client, DRIFT, SKATTETREKK, SPARE)
    removed = write(
        client,
        "DELETE",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, DRIFT)}",
    )
    assert removed.status_code == 200, removed.text
    assert [(held["account"], held["is_primary"]) for held in removed.json()["bank_accounts"]] == [
        (SKATTETREKK, True),
        (SPARE, False),
    ]


def test_deleting_the_last_account_leaves_the_company_with_none(client: TestClient) -> None:
    """Allowed: it is the state the company was created in, and it is honest."""
    company = a_company_with(client, DRIFT)
    removed = write(
        client,
        "DELETE",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, DRIFT)}",
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["bank_accounts"] == []


def test_an_account_this_company_does_not_have_is_not_found(client: TestClient) -> None:
    company = a_company_with(client, DRIFT)
    missing = write(
        client,
        "DELETE",
        f"/api/v1/companies/{company['id']}/bankkontoer/{id_of(company, DRIFT) + 9000}",
    )
    assert missing.status_code == 404


# --- Labels -------------------------------------------------------------------------


def test_an_account_can_be_named_and_the_name_removed(client: TestClient) -> None:
    """Optional, because a company with one account has nothing to tell apart."""
    company = a_company_with(client, DRIFT)
    account_id = id_of(company, DRIFT)
    named = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"label": "  Drift  "},
    )
    assert named.status_code == 200, named.text
    assert named.json()["bank_accounts"][0]["label"] == "Drift"

    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"label": ""},
    )
    assert cleared.json()["bank_accounts"][0]["label"] is None


# --- OCR agreement (KID) ------------------------------------------------------------


def test_an_account_defaults_to_ocr_disabled_and_can_toggle_ocr(client: TestClient) -> None:
    """Automatic KID generation is opt-in per bank account with an active OCR agreement."""
    company = a_company_with(client, DRIFT)
    account_id = id_of(company, DRIFT)
    assert company["bank_accounts"][0]["ocr_enabled"] is False

    enabled = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"ocr_enabled": True},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["bank_accounts"][0]["ocr_enabled"] is True

    added_with_ocr = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bankkontoer",
        json={"account": SPARE, "label": "OCR-konto", "ocr_enabled": True},
    )
    assert added_with_ocr.status_code == 201, added_with_ocr.text
    by_acct = {row["account"]: row for row in added_with_ocr.json()["bank_accounts"]}
    assert by_acct[SPARE]["ocr_enabled"] is True

    disabled = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"ocr_enabled": False},
    )
    assert disabled.status_code == 200, disabled.text
    by_acct_after = {row["account"]: row for row in disabled.json()["bank_accounts"]}
    assert by_acct_after[DRIFT]["ocr_enabled"] is False
    assert by_acct_after[SPARE]["ocr_enabled"] is True


def test_account_ocr_kid_format_length_and_modulus_validation(client: TestClient) -> None:
    """Per-account OCR KID format, fixed/variable length, and modulus persist and validate."""
    company = a_company_with(client, DRIFT)
    account_id = id_of(company, DRIFT)

    # Set fixed 12-digit dato_faktura + MOD11.
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={
            "ocr_enabled": True,
            "ocr_kid_format": "dato_faktura",
            "ocr_kid_length": 12,
            "ocr_kid_modulus": "mod11",
        },
    )
    assert updated.status_code == 200, updated.text
    row = updated.json()["bank_accounts"][0]
    assert row["ocr_enabled"] is True
    assert row["ocr_kid_format"] == "dato_faktura"
    assert row["ocr_kid_length"] == 12
    assert row["ocr_kid_modulus"] == "mod11"

    # Omitting ocr_kid_length preserves 12.
    renamed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"label": "Fakturakonto"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["bank_accounts"][0]["ocr_kid_length"] == 12

    # Explicitly sending null clears fixed length back to variable.
    variable = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"ocr_kid_length": None},
    )
    assert variable.status_code == 200, variable.text
    assert variable.json()["bank_accounts"][0]["ocr_kid_length"] is None

    # Switching to faktura allows shorter fixed lengths like 7.
    short_ok = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"ocr_kid_format": "faktura", "ocr_kid_length": 7, "ocr_kid_modulus": "mod10"},
    )
    assert short_ok.status_code == 200, short_ok.text
    assert short_ok.json()["bank_accounts"][0]["ocr_kid_format"] == "faktura"
    assert short_ok.json()["bank_accounts"][0]["ocr_kid_length"] == 7

    # Switching back to dato_faktura while keeping length 7 (< 10) is refused cleanly.
    bad_combo = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={"ocr_kid_format": "dato_faktura"},
    )
    assert bad_combo.status_code == 422
    assert bad_combo.json()["code"] == "invalid_bank_account"

    # Adding a second account with invalid modulus is refused.
    bad_mod = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/bankkontoer",
        json={"account": SPARE, "ocr_enabled": True, "ocr_kid_modulus": "mod97"},
    )
    assert bad_mod.status_code == 422
    assert bad_mod.json()["code"] == "invalid_bank_account"


# --- Non-Norwegian, brokerage (1960), and foreign bank accounts ---------------------


def test_brokerage_and_foreign_accounts_auto_create_1960_subaccounts(client: TestClient) -> None:
    """Brokerage (e.g. Nordnet) and foreign accounts provision 1960, 1961... as bank GL accounts."""
    company = signed_in_company(client)
    cid = company["id"]

    # Adding a brokerage account first does NOT make it primary for invoicing.
    nordnet = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "Nordnet-12345678",
            "label": "Nordnet AF-konto",
            "account_kind": "aksjemegler",
            "currency": "NOK",
        },
    )
    assert nordnet.status_code == 201, nordnet.text
    nordnet_row = nordnet.json()["bank_accounts"][0]
    assert nordnet_row["account_kind"] == "aksjemegler"
    assert nordnet_row["ledger_account_number"] == "1960"
    assert nordnet_row["is_primary"] is False
    assert nordnet_row["currency"] == "NOK"

    # A second non-Norwegian account (foreign bank in EUR) automatically gets 1961.
    wise = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "BE68539007547034",
            "label": "Wise EUR",
            "account_kind": "utenlandsk_bank",
            "currency": "EUR",
            "iban": "BE68 5390 0754 7034",
            "bic": "TRWIBEB1",
        },
    )
    assert wise.status_code == 201, wise.text
    wise_row = next(a for a in wise.json()["bank_accounts"] if a["label"] == "Wise EUR")
    assert wise_row["account_kind"] == "utenlandsk_bank"
    assert wise_row["ledger_account_number"] == "1961"
    assert wise_row["currency"] == "EUR"
    assert wise_row["is_primary"] is False

    # A foreign bank account with valid IBAN can explicitly be promoted to primary.
    promoted_wise = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{wise_row['id']}",
        json={"is_primary": True},
    )
    assert promoted_wise.status_code == 200, promoted_wise.text
    assert (
        next(a for a in promoted_wise.json()["bank_accounts"] if a["id"] == wise_row["id"])[
            "is_primary"
        ]
        is True
    )

    # Verify both 1960 and 1961 exist in the chart of accounts as active bank accounts (SAF-T 1920).
    chart = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert chart.status_code == 200, chart.text
    by_no = {acc["number"]: acc for acc in chart.json()["accounts"]}
    assert "1960" in by_no
    assert by_no["1960"]["is_bank_account"] is True
    assert by_no["1960"]["grouping_code"] == "1920"
    assert "Nordnet" in by_no["1960"]["description"]
    assert "1961" in by_no
    assert by_no["1961"]["is_bank_account"] is True

    # Brokerage account cannot be promoted to primary or enable OCR.
    bad_primary = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{nordnet_row['id']}",
        json={"is_primary": True},
    )
    assert bad_primary.status_code == 422
    assert bad_primary.json()["code"] == "invalid_bank_account"

    bad_ocr = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{nordnet_row['id']}",
        json={"ocr_enabled": True},
    )
    assert bad_ocr.status_code == 422
    assert bad_ocr.json()["code"] == "invalid_bank_account"

    # Cashflow entries can book directly against 1960 when payment_method is bank.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "bankgebyr",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "79.00",
            "description": "Depotgebyr Nordnet",
            "payment_method": "bank",
            "payment_account_number": "1960",
        },
    )
    assert cf.status_code == 201, cf.text

    # Passing payment_account_number with non-bank payment_method is refused (no silent override).
    conflict = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "bankgebyr",
            "occurred_on": f"{THIS_YEAR}-04-11",
            "gross_amount": "79.00",
            "description": "Konflikt",
            "payment_method": "kredittkort",
            "payment_account_number": "1960",
        },
    )
    assert conflict.status_code == 422
    assert conflict.json()["code"] == "invalid_account_number"


def test_brokerage_account_cannot_be_used_on_invoice_or_setup_bank_step(
    client: TestClient,
) -> None:
    """A brokerage-only company still lacks an invoice bank account and refuses invoice drafts."""
    company = signed_in_company(client)
    cid = company["id"]
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "Nordnet-555555",
            "label": "Nordnet",
            "account_kind": "aksjemegler",
            "currency": "NOK",
        },
    )
    assert added.status_code == 201, added.text
    broker_id = added.json()["bank_accounts"][0]["id"]

    # Company setup still lists bankkonto as pending when only a brokerage account exists.
    setup = client.get(f"/api/v1/companies/{cid}/oppsett")
    assert setup.status_code == 200, setup.text
    bank_step = next(s for s in setup.json()["steps"] if s["code"] == "bankkonto")
    assert bank_step["completed"] is False

    # Adding a customer and attempting to draft an invoice targeting the broker account fails.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"name": "Kunde AS", "party_type": "kunde", "orgnr": "915933149"},
    )
    assert party.status_code == 201, party.text
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": party.json()["id"],
            "issue_date": f"{THIS_YEAR}-05-01",
            "due_date": f"{THIS_YEAR}-05-15",
            "bank_account_id": broker_id,
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert draft.status_code == 422
    assert draft.json()["code"] == "invalid_bank_account"


def test_connected_bank_name_resolution_prefers_id_and_falls_back_to_digits(
    client: TestClient,
) -> None:
    """Synced PSD2 account names resolve cleanly by linked id or Norwegian 11-digit account."""
    from myntos.domain.bank.service import resolve_connected_bank_name

    lookup = ({10: "Firmak"}, {"42146010339": "Sponset"})
    assert resolve_connected_bank_name(10, "42143341180", lookup) == "Firmak"
    assert resolve_connected_bank_name(99, "4214.60.10339", lookup) == "Sponset"
    assert resolve_connected_bank_name(99, "NO9342146010339", lookup) == "Sponset"
    assert resolve_connected_bank_name(99, "15062033158", lookup) is None
    assert resolve_connected_bank_name(10, "42143341180", None) is None

    company = a_company_with(client, DRIFT)
    assert company["bank_accounts"][0]["bank_name"] is None
