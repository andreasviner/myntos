"""Optional sample-data seeding for practice test companies (*testforetak*).

Populates a newly created ``Company(is_test=True)`` with realistic, synthetic
Norwegian customers, a supplier, products, posted cash-flow vouchers, and
editable invoice drafts so evaluators can immediately click through the
overview, income statement, balance sheet, VAT overview, and invoicing without
entering data from scratch first.

Kept separate from :mod:`myntos.domain.ledger.test_company` so lightweight
guard helpers (``require_non_test_company``, ``next_synthetic_orgnr``) stay
free of cross-domain imports into ``faktura`` and ``produkter``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.faktura import service as faktura_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import PRIVATE_ORG_FORM, Company, PartyType
from myntos.domain.ledger.service._common import SEEDED_VAT_RATES_FIRST_YEAR
from myntos.domain.produkter import service as produkter_service

# Synthetic Mod-11 orgnrs reserved in ``test_company._RESERVED_SYNTHETIC_ORGNRS``
# so seeded counterparties never collide with a generated test company's orgnr.
_SAMPLE_CUSTOMER_1_ORGNR = "999000029"
_SAMPLE_CUSTOMER_2_ORGNR = "999000037"
_SAMPLE_SUPPLIER_1_ORGNR = "999000045"


def _sample_date(financial_year: int, month: int, day: int, *, today: date) -> date:
    """Place a sample voucher inside ``financial_year`` without dating ahead of today."""
    clamp = today if financial_year == today.year else date(financial_year, 12, 31)
    return min(date(financial_year, month, day), clamp)


async def seed_test_company_sample_data(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    financial_year: int,
) -> None:
    """Seed synthetic Norwegian sample data into a newly created test company.

    Adapts accounts, descriptions, and VAT codes to the chosen
    ``organisation_form`` (``AS`` vs ``ENK``) and ``vat_registered`` flag, and
    never enables external API/agent access.
    """
    if not company.is_test:
        raise ValueError("seed_test_company_sample_data may only run on a test company")

    today = oslo_today()
    vat_registered = bool(company.vat_registered)
    # Positive seeded VAT rates start on 2022-01-01 (SEEDED_VAT_RATES_FIRST_YEAR),
    # so sample data in an earlier historical year stays VAT-free (kode 0) rather
    # than failing with TaxRateNotFoundError.
    use_vat = vat_registered and financial_year >= SEEDED_VAT_RATES_FIRST_YEAR
    form_upper = (company.organisation_form or "").strip().upper()
    is_enk = form_upper == "ENK"
    is_private = bool(company.is_private) or form_upper == PRIVATE_ORG_FORM
    sale_tax_code = "3" if use_vat else "0"
    sale_type_code = "salg_hoy_sats" if use_vat else "salg_utenfor_loven"
    expense_tax_code = None if use_vat else "0"
    # Anchor invoice drafts inside financial_year when seeding a future year so
    # VAT rates (valid from date(financial_year, 1, 1)) resolve cleanly.
    draft_today = max(today, date(financial_year, 1, 1))

    customer_1 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Nordlys Konsult AS",
        orgnr=_SAMPLE_CUSTOMER_1_ORGNR,
        address_line="Storgata 12",
        postal_code="0155",
        city="Oslo",
    )
    customer_2 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name="Fjord Design AS",
        orgnr=_SAMPLE_CUSTOMER_2_ORGNR,
        address_line="Bryggen 8",
        postal_code="5003",
        city="Bergen",
    )
    supplier_1 = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.LEVERANDOR,
        name="Sky Infrastruktur AS",
        orgnr=_SAMPLE_SUPPLIER_1_ORGNR,
        address_line="Teknologiveien 4",
        postal_code="7030",
        city="Trondheim",
    )

    await produkter_service.create_product(
        db,
        company=company,
        name="Rådgivningstime",
        description="Eksempelprodukt i testforetak",
        unit="time",
        unit_price=Decimal("1250.00"),
        tax_code=sale_tax_code,
    )
    await produkter_service.create_product(
        db,
        company=company,
        name="Månedlig driftsavtale",
        description="Eksempelprodukt i testforetak",
        unit="mnd",
        unit_price=Decimal("8900.00"),
        tax_code=sale_tax_code,
    )

    d1 = _sample_date(financial_year, 1, 15, today=today)
    d2 = _sample_date(financial_year, 2, 10, today=today)
    d3 = _sample_date(financial_year, 2, 24, today=today)
    d4 = _sample_date(financial_year, 3, 5, today=today)
    d5 = _sample_date(financial_year, 3, 18, today=today)

    if is_private:
        equity_amount = Decimal("25000.00")
        equity_description = "Privat innskudd (eksempel)"
    elif is_enk:
        equity_amount = Decimal("25000.00")
        equity_description = "Privat innskudd i foretaket (eksempel)"
    else:
        equity_amount = Decimal("100000.00")
        equity_description = "Innskudd aksjekapital (eksempel)"

    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="egenkapitalinnskudd",
        occurred_on=d1,
        gross_amount=equity_amount,
        description=equity_description,
        created_by_user_id=user_id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=sale_type_code,
        occurred_on=d2,
        gross_amount=Decimal("31250.00") if use_vat else Decimal("25000.00"),
        description="Rådgivningshonorar, Nordlys Konsult AS",
        tax_code=None if use_vat else "0",
        party_pk=customer_1.id,
        created_by_user_id=user_id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=sale_type_code,
        occurred_on=d3,
        gross_amount=Decimal("18750.00") if use_vat else Decimal("15000.00"),
        description="Designleveranse, Fjord Design AS",
        tax_code=None if use_vat else "0",
        party_pk=customer_2.id,
        created_by_user_id=user_id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="datakostnad",
        occurred_on=d4,
        gross_amount=Decimal("4500.00"),
        description="Skytjenester og serverdrift, Sky Infrastruktur AS",
        tax_code=expense_tax_code,
        party_pk=supplier_1.id,
        created_by_user_id=user_id,
    )
    await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code="kontorrekvisita",
        occurred_on=d5,
        gross_amount=Decimal("1850.00"),
        description="Kontorutstyr og rekvisita (eksempel)",
        tax_code=expense_tax_code,
        created_by_user_id=user_id,
    )

    await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer_1.id,
        due_date=draft_today + timedelta(days=14),
        note=(
            "Eksempelfaktura i testforetaket. Du kan redigere, slette eller utstede "
            "den som testfaktura."
        ),
        lines=[
            faktura_service.LineInput(
                description="Rådgivningstime",
                quantity=Decimal("10"),
                unit_price=Decimal("1250.00"),
                tax_code=sale_tax_code,
            )
        ],
        today=draft_today,
    )
    await faktura_service.create_draft(
        db,
        company=company,
        party_pk=customer_2.id,
        due_date=draft_today + timedelta(days=14),
        note="Eksempelfaktura i testforetaket.",
        lines=[
            faktura_service.LineInput(
                description="Månedlig driftsavtale",
                quantity=Decimal("1"),
                unit_price=Decimal("8900.00"),
                tax_code=sale_tax_code,
            )
        ],
        today=draft_today,
    )
    await db.flush()
