"""Shared payload builder for NAV Foreldrepenger and Sykdom i familien (K9) LPS APIs."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from myntos.integrations.nav.errors import (
    avsender_payload,
    naturalytelse_to_pascal,
    parse_decimal,
    validate_nav_uuid,
    wire_amount,
)


def build_shared_inntektsmelding_payload(
    *,
    forespoersel_id: str,
    soeker_fnr: str,
    startdato: date,
    nav_ytelse: str,
    monthly_income: Decimal,
    contact_name: str,
    contact_phone: str,
    endring_aarsaker: list[dict[str, Any]] | None = None,
    employer_requests_refund: bool = True,
    refund_amount_monthly: Decimal | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the ``POST /v1/inntektsmelding/send-inn`` JSON body shared by Foreldrepenger and K9."""
    cleaned_aarsaker: list[dict[str, Any]] = []
    for item in endring_aarsaker or []:
        entry: dict[str, Any] = {"aarsak": str(item["aarsak"])}
        for src_key, dst_key in (
            ("fom", "fom"),
            ("tom", "tom"),
            ("gjelderFra", "gjelderFra"),
            ("gjelder_fra", "gjelderFra"),
        ):
            if item.get(src_key) and dst_key not in entry:
                entry[dst_key] = str(item[src_key])
        cleaned_aarsaker.append(entry)

    refusjon_block: dict[str, Any] | None = None
    if employer_requests_refund and refund_amount_monthly is not None:
        cleaned_ref_changes: list[dict[str, Any]] = []
        for ch in refusjon_endringer or []:
            amt = parse_decimal(
                ch.get("beloepPerMaaned") or ch.get("beloep_per_maaned") or ch.get("beloep")
            )
            start_str = ch.get("startdato") or ch.get("fom")
            if amt is not None and start_str:
                cleaned_ref_changes.append(
                    {
                        "beloepPerMaaned": wire_amount(amt),
                        "startdato": str(start_str),
                    }
                )
        refusjon_block = {
            "beloepPerMaaned": wire_amount(refund_amount_monthly),
            "endringer": cleaned_ref_changes,
        }

    nat_list: list[dict[str, Any]] = []
    for nat in naturalytelser or []:
        nat_type = naturalytelse_to_pascal(str(nat.get("naturalytelse") or "Annet"))
        amt = parse_decimal(
            nat.get("beloepPerMaaned") or nat.get("beloep_per_maaned") or nat.get("verdiBeloep")
        )
        bortfaller_fra = (
            nat.get("bortfallerFra") or nat.get("bortfaller_fra") or nat.get("sluttdato")
        )
        bortfaller_til = nat.get("bortfallerTil") or nat.get("bortfaller_til")
        if amt is not None and bortfaller_fra:
            nat_entry: dict[str, Any] = {
                "naturalytelse": nat_type,
                "beloepPerMaaned": wire_amount(amt),
                "bortfallerFra": str(bortfaller_fra),
            }
            if bortfaller_til:
                nat_entry["bortfallerTil"] = str(bortfaller_til)
            nat_list.append(nat_entry)

    return {
        "forespoerselId": validate_nav_uuid(forespoersel_id, label="forespoerselId"),
        "soekerFnr": soeker_fnr,
        "startdato": startdato.isoformat(),
        "ytelse": nav_ytelse,
        "inntekt": {
            "beloepPerMaaned": wire_amount(monthly_income),
            "endringAarsaker": cleaned_aarsaker,
        },
        "refusjon": refusjon_block,
        "naturalytelser": nat_list,
        "kontaktinformasjon": {
            "arbeidsgiverNavn": contact_name,
            "arbeidsgiverTlf": contact_phone,
        },
        "avsender": avsender_payload(),
    }
