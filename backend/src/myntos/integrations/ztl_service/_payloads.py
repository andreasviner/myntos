"""Account normalization, address parsing, and ZTL V2 payment payload builders."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import BankConnectedAccount, BankConsent
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.bankkonto import validate_bank_account, validate_iban
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.integrations import ztl

from ._common import (
    _SANDBOX_MOCK_ACCOUNT_RE,
    _SANDBOX_MOCK_BIC,
    PaymentLineInput,
    _safe_quantize_amount,
)

_BUILDING_NUMBER_RE = re.compile(r"^\d+[A-Za-z0-9/-]*$")


def _normalise_payment_account(
    raw: str,
    *,
    country_code: str,
    bic_context: str | None,
) -> tuple[str, str]:
    """Validate and classify a recipient account as ``("bban", val)`` or ``("iban", val)``."""
    cleaned = re.sub(r"[\s.-]+", "", (raw or "").strip().upper())
    if not cleaned:
        raise InvalidOpenBankingRequestError(
            "Mottakers kontonummer mangler. Oppgi et gyldig kontonummer eller IBAN."
        )
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", cleaned):
        try:
            validate_iban(cleaned)
        except InvalidBankAccountError as error:
            raise InvalidOpenBankingRequestError(
                f"Ugyldig IBAN-kontonummer ({cleaned}). Kontroller kontrollsifrene."
            ) from error
        return "iban", cleaned

    cc = country_code.strip().upper()
    if cc == "NO":
        if not re.fullmatch(r"\d{11}", cleaned):
            raise InvalidOpenBankingRequestError(
                f"Ugyldig norsk kontonummer ({raw}). Et norsk kontonummer må ha 11 sifre."
            )
        try:
            validate_bank_account(cleaned)
        except Exception as error:
            raise InvalidOpenBankingRequestError(
                f"Ugyldig norsk kontonummer ({raw}): kontrollsifferet (mod-11) stemmer ikke."
            ) from error
        return "bban", cleaned

    # Sandbox Denmark mock bank trigger accounts (99990000000001..12) or non-NO BBAN.
    if (
        ztl.resolve_environment() == "sandbox"
        and bic_context == _SANDBOX_MOCK_BIC
        and _SANDBOX_MOCK_ACCOUNT_RE.fullmatch(cleaned)
    ):
        return "bban", cleaned

    if re.fullmatch(r"[A-Z0-9]{6,34}", cleaned):
        return "bban", cleaned

    raise InvalidOpenBankingRequestError(f"Ugyldig kontonummerformat ({raw}).")


def _build_domestic_payload(
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    end_to_end_id: str,
) -> dict[str, Any]:
    src_acct_obj: dict[str, str]
    if source_acct.bban:
        src_acct_obj = {"type": "bban", "bban": re.sub(r"[\s.-]+", "", source_acct.bban)}
    elif source_acct.iban:
        src_acct_obj = {"type": "iban", "iban": re.sub(r"[\s.-]+", "", source_acct.iban.upper())}
    else:
        raise InvalidOpenBankingRequestError("Avsenderkonto mangler BBAN og IBAN.")

    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    # Domestic Norwegian NOK payments (especially with OCR/KID) run on domestic
    # NICS rails using an 11-digit BBAN. Unwrap a Norwegian IBAN (NO + 2 check
    # digits + 11-digit BBAN) to BBAN so the bank accepts KID and domestic
    # clearing even if an incoming supplier EHF carried a Norwegian IBAN.
    if (
        to_type == "iban"
        and item.currency.strip().upper() == "NOK"
        and item.creditor_country.strip().upper() == "NO"
        and to_val.startswith("NO")
        and len(to_val) == 15
        and to_val[4:].isdigit()
    ):
        try:
            to_val = validate_bank_account(to_val[4:])
            to_type = "bban"
        except InvalidBankAccountError:
            pass
    to_acct_obj = {"type": to_type, to_type: to_val}

    from_block: dict[str, Any] = {
        "account": src_acct_obj,
        "contactInformation": {"name": (company.name or "Selskap")[:70]},
        "currency": source_acct.currency,
    }
    if company.orgnr:
        from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

    payload: dict[str, Any] = {
        "metadata": {"endToEndId": end_to_end_id},
        "from": from_block,
        "to": {
            "account": to_acct_obj,
            "contactInformation": {"name": item.creditor_name.strip()[:70]},
        },
        "amount": {
            "amount": f"{item.amount.quantize(ORE):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "purposeCode": item.purpose_code or "SUPP",
    }
    if item.kid and item.kid.strip():
        payload["remittanceInformation"] = {"type": "ocr", "value": item.kid.strip()}
    elif item.message and item.message.strip():
        payload["remittanceInformation"] = {"type": "message", "value": item.message.strip()}
    return payload


def _split_street_and_building(raw_street: str, raw_building: str | None) -> tuple[str, str | None]:
    """Split a street line into ``(streetName, buildingNumber)`` without inventing placeholders."""
    street = raw_street.strip()
    building = (raw_building or "").strip()
    if building:
        return street[:70], building[:16]
    parts = street.rsplit(None, 1)
    if (
        len(parts) == 2
        and _BUILDING_NUMBER_RE.fullmatch(parts[1]) is not None
        and any(ch.isalpha() for ch in parts[0])
    ):
        return parts[0].strip()[:70], parts[1].strip()[:16]
    return street[:70], None


def _build_debtor_cross_border_address(company: Company) -> dict[str, str]:
    """Validate and build the company's real postal address for cross-border/FX payments.

    Never fabricates a synthetic address (e.g. ``Storgata 1, 0150 Oslo``) or a
    hardcoded building number ``"1"``: cross-border AML/ISO 20022 screening
    requires the sender's actual registered postal address.
    """
    street_raw = (company.address_line or "").strip()
    post_code = (company.postal_code or "").strip()
    city = (company.city or "").strip()
    missing: list[str] = []
    if not street_raw:
        missing.append("gateadresse")
    if not post_code:
        missing.append("postnummer")
    if not city:
        missing.append("poststed")
    if missing:
        missing_text = ", ".join(missing)
        raise InvalidOpenBankingRequestError(
            f"Utenlandsbetaling krever selskapets fullstendige adresse ({missing_text}). "
            "Legg inn selskapets adresse under Innstillinger → Selskap før du sender betalingen."
        )
    street_name, building_no = _split_street_and_building(street_raw, None)
    address: dict[str, str] = {
        "streetName": street_name,
        "city": city[:35],
        "postCode": post_code[:16],
        "country": "NO",
    }
    if building_no:
        address["buildingNumber"] = building_no
    return address


def _build_creditor_cross_border_address(item: PaymentLineInput) -> dict[str, str]:
    """Validate and build a real creditor postal address for cross-border/FX payments."""
    street_raw = (item.creditor_street or "").strip()
    post_code = (item.creditor_post_code or "").strip()
    city = (item.creditor_city or "").strip()
    missing: list[str] = []
    if not street_raw:
        missing.append("gateadresse")
    if not post_code:
        missing.append("postnummer")
    if not city:
        missing.append("poststed")
    if missing:
        recipient = item.creditor_name.strip() or "mottaker"
        missing_text = ", ".join(missing)
        raise InvalidOpenBankingRequestError(
            f"Utenlandsbetaling til {recipient} krever mottakerens fullstendige adresse "
            f"({missing_text}). Legg inn leverandørens eller mottakerens adresse før du "
            "sender betalingen."
        )
    street_name, building_no = _split_street_and_building(street_raw, item.creditor_building_number)
    address: dict[str, str] = {
        "streetName": street_name,
        "city": city[:35],
        "postCode": post_code[:16],
        "country": item.creditor_country.strip().upper(),
    }
    if building_no:
        address["buildingNumber"] = building_no
    return address


def _build_cross_border_payload(
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    end_to_end_id: str,
) -> dict[str, Any]:
    src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
    src_bic = (source_acct.bic or consent.bic or "").strip().upper()
    if not src_bban or not src_bic:
        raise InvalidOpenBankingRequestError(
            "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC."
        )

    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    if to_type == "iban":
        to_acct: dict[str, Any] = {"type": "iban", "iban": to_val}
        if item.creditor_bic:
            to_acct["bic"] = item.creditor_bic.strip().upper()
    else:
        if not item.creditor_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode."
            )
        to_acct = {
            "type": "bban",
            "bban": to_val,
            "bic": item.creditor_bic.strip().upper(),
        }
        if item.clearing_code:
            to_acct["clearingCode"] = item.clearing_code.strip()

    from_addr = _build_debtor_cross_border_address(company)
    to_addr = _build_creditor_cross_border_address(item)

    from_block: dict[str, Any] = {
        "account": {"type": "bban", "bic": src_bic, "bban": src_bban},
        "contactInformation": {
            "name": (company.name or "Selskap")[:70],
            "address": from_addr,
        },
        "currency": source_acct.currency,
    }
    if company.orgnr:
        from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

    payload: dict[str, Any] = {
        "metadata": {"endToEndId": end_to_end_id},
        "from": from_block,
        "to": {
            "account": to_acct,
            "contactInformation": {
                "name": item.creditor_name.strip()[:70],
                "address": to_addr,
            },
        },
        "amount": {
            "amount": f"{item.amount.quantize(ORE):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "remittanceInformation": {
            "message": (item.message or item.kid or "Payment")[:140],
        },
    }
    if item.regulatory_reporting_code:
        reg: dict[str, str] = {"code": item.regulatory_reporting_code.strip()}
        if item.regulatory_reporting_info:
            reg["information"] = item.regulatory_reporting_info.strip()[:140]
        payload["regulatoryReporting"] = reg
    return payload


def _is_cross_border(item: PaymentLineInput, *, source_currency: str) -> bool:
    return (
        item.creditor_country.strip().upper() != "NO"
        or item.currency.strip().upper() != source_currency.strip().upper()
    )


def _validate_line_basic(
    item: PaymentLineInput,
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    constraints: ztl.ZtlBankConstraint | None,
    today: date,
) -> bool:
    """Validate basic payment fields before sending to ZTL; returns True when cross-border."""
    if not item.creditor_name.strip():
        raise InvalidOpenBankingRequestError("Mottakers navn mangler.")
    if _safe_quantize_amount(item.amount) <= ZERO:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.")
    if item.due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato kan ikke ligge tilbake i tid. Velg dagens dato eller senere."
        )
    if item.kid and item.message:
        raise InvalidOpenBankingRequestError(
            "Oppgi enten KID eller betalingsmelding, ikke begge deler samtidig."
        )
    if item.kid and item.kid.strip() and not kid_module.is_valid(item.kid.strip()):
        raise InvalidOpenBankingRequestError(
            f"KID-nummeret ({item.kid.strip()}) feilet MOD10/MOD11-kontroll."
        )
    to_type, _ = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    cross_border = _is_cross_border(item, source_currency=source_acct.currency)
    if cross_border:
        src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
        src_bic = (source_acct.bic or consent.bic or "").strip().upper()
        if not src_bban or not src_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC."
            )
        if to_type != "iban" and not item.creditor_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode."
            )
        _build_debtor_cross_border_address(company)
        _build_creditor_cross_border_address(item)
    elif constraints is not None and item.message:
        max_len = constraints.max_unstructured_remittance_length
        if max_len > 0 and len(item.message.strip()) > max_len:
            raise InvalidOpenBankingRequestError(
                f"Betalingsmeldingen er for lang for valgt bank (maks {max_len} tegn)."
            )
    return cross_border
