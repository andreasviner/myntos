"""ORM model for activity-based climate & ESG overrides (klimaregnskap)."""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base


class ClimateScope(enum.StrEnum):
    SCOPE_1 = "scope_1"
    SCOPE_2 = "scope_2"
    SCOPE_3 = "scope_3"


class ClimateActivityUnit(enum.StrEnum):
    KWH = "kWh"
    LITER_DIESEL = "liter_diesel"
    LITER_BENSIN = "liter_bensin"
    KM_BIL = "km_bil"
    KM_FLY = "km_fly"
    KG_CO2E = "kg_co2e"


VALID_SCOPES: frozenset[str] = frozenset(s.value for s in ClimateScope)
VALID_ACTIVITY_UNITS: frozenset[str] = frozenset(u.value for u in ClimateActivityUnit)


class ClimateActivityOverride(Base):
    """Physical activity-based emission entry (kWh, litres fuel, km travel, or direct kg CO2e)."""

    __tablename__ = "climate_activity_override"
    __table_args__ = (
        CheckConstraint("scope IN ('scope_1', 'scope_2', 'scope_3')", name="scope"),
        CheckConstraint(
            "activity_unit IN ("
            "'kWh', 'liter_diesel', 'liter_bensin', 'km_bil', 'km_fly', 'kg_co2e'"
            ")",
            name="unit",
        ),
        CheckConstraint("activity_amount >= 0 AND co2e_kg >= 0", name="non_neg"),
        Index("ix_klima_ov_co_year", "company_id", "financial_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_klima_ov_company"),
        nullable=False,
    )
    financial_year: Mapped[int] = mapped_column(Integer, nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    activity_amount: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False)
    activity_unit: Mapped[str] = mapped_column(String(24), nullable=False)
    co2e_kg: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_klima_ov_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
