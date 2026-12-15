"""Backfill seeded standard tax_rate.valid_from for companies with earlier open years.

Companies whose books started in a later year (for example 2027) and then
imported earlier years from another program (such as Fiken SAF-T for 2026 or
2022-2026) had ``open_earlier_years`` move ``tax_rate.valid_from`` backwards
only for VAT codes observed in the imported files. Every unused standard
Norwegian VAT code (such as code 11 at 15 % or 13 at 12 %) stayed stamped at
the original start year's 1 January (e.g. ``2027-01-01``), causing
``TaxRateNotFoundError`` on 2022+ open financial years and breaking
``GET /manuelt-bilag`` until repaired.

**What it infers:** Norway's current standard VAT rates (25 / 15 / 12 / 11.11 %)
have been continuously in force since 2022-01-01, and 0 % codes have always been
0 %. For every company with at least one ``financial_year``, any standard VAT
code in ``STANDARD_TAX_CODES`` holding a single open-ended ``tax_rate`` row
(``valid_to IS NULL``) with the exact seeded percentage whose ``valid_from`` is
later than ``target_valid_from`` (``date(min_year, 1, 1)`` for 0 % codes,
``max(date(min_year, 1, 1), date(2022, 1, 1))`` for positive codes) is widened
backwards to ``target_valid_from``, provided no other ``tax_rate`` row on that
``tax_code`` overlaps or collides with ``target_valid_from``.

**What it refuses to guess:** custom/non-standard tax codes, rates differing
from the seeded percentage, closed rate intervals (``valid_to IS NOT NULL``),
codes with conflicting historical rate rows, and positive rates before
``2022-01-01`` (where the low rate was temporarily 6 % in 2020-2021). Downgrade
is a no-op because widened rows cannot be distinguished from rows originally
seeded for ``min_year``.

Revision ID: p6f7a8b9c036
Revises: o5e6f7a8b935
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = "p6f7a8b9c036"
down_revision: str | Sequence[str] | None = "o5e6f7a8b935"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ZERO = Decimal("0.000000")
_STANDARD_RATES_FLOOR = date(2022, 1, 1)

# Exact seeded percentages from myntos.domain.ledger.chart.STANDARD_TAX_CODES.
_SEEDED_RATES: dict[str, Decimal] = {
    "0": Decimal("0.000000"),
    "1": Decimal("0.250000"),
    "11": Decimal("0.150000"),
    "12": Decimal("0.111100"),
    "13": Decimal("0.120000"),
    "14": Decimal("0.250000"),
    "15": Decimal("0.150000"),
    "3": Decimal("0.250000"),
    "31": Decimal("0.150000"),
    "32": Decimal("0.111100"),
    "33": Decimal("0.120000"),
    "5": Decimal("0.000000"),
    "6": Decimal("0.000000"),
    "51": Decimal("0.000000"),
    "52": Decimal("0.000000"),
    "81": Decimal("0.250000"),
    "82": Decimal("0.250000"),
    "83": Decimal("0.150000"),
    "84": Decimal("0.150000"),
    "85": Decimal("0.000000"),
    "86": Decimal("0.250000"),
    "87": Decimal("0.250000"),
    "88": Decimal("0.120000"),
    "89": Decimal("0.120000"),
    "91": Decimal("0.250000"),
    "92": Decimal("0.250000"),
}

financial_year = sa.table(
    "financial_year",
    sa.column("company_id", sa.Integer),
    sa.column("year", sa.Integer),
)
tax_code = sa.table(
    "tax_code",
    sa.column("id", sa.Integer),
    sa.column("company_id", sa.Integer),
    sa.column("code", sa.String),
)
tax_rate = sa.table(
    "tax_rate",
    sa.column("id", sa.Integer),
    sa.column("tax_code_id", sa.Integer),
    sa.column("valid_from", sa.Date),
    sa.column("valid_to", sa.Date),
    sa.column("rate", sa.Numeric(9, 6)),
)


def _target_valid_from(min_year: int, rate: Decimal) -> date:
    year_start = date(min_year, 1, 1)
    if rate == _ZERO:
        return year_start
    return max(year_start, _STANDARD_RATES_FLOOR)


def upgrade() -> None:
    bind = op.get_bind()
    min_years: dict[int, int] = {
        int(company_id): int(min_year)
        for company_id, min_year in bind.execute(
            sa.select(financial_year.c.company_id, sa.func.min(financial_year.c.year)).group_by(
                financial_year.c.company_id
            )
        ).fetchall()
        if min_year is not None
    }
    if not min_years:
        return

    codes_by_id: dict[int, tuple[int, str]] = {
        int(code_id): (int(company_id), str(code))
        for code_id, company_id, code in bind.execute(
            sa.select(tax_code.c.id, tax_code.c.company_id, tax_code.c.code).where(
                tax_code.c.code.in_(tuple(_SEEDED_RATES))
            )
        ).fetchall()
    }
    if not codes_by_id:
        return

    rates_by_code: dict[int, list[tuple[int, date, date | None, Decimal]]] = {}
    for rate_id, code_id, valid_from, valid_to, rate in bind.execute(
        sa.select(
            tax_rate.c.id,
            tax_rate.c.tax_code_id,
            tax_rate.c.valid_from,
            tax_rate.c.valid_to,
            tax_rate.c.rate,
        ).where(tax_rate.c.tax_code_id.in_(tuple(codes_by_id)))
    ).fetchall():
        rates_by_code.setdefault(int(code_id), []).append(
            (int(rate_id), valid_from, valid_to, Decimal(rate))
        )

    for code_id, (company_id, code) in codes_by_id.items():
        min_year = min_years.get(company_id)
        if min_year is None:
            continue
        expected_rate = _SEEDED_RATES[code]
        target = _target_valid_from(min_year, expected_rate)
        rows = rates_by_code.get(code_id, [])
        open_seeded = [
            row for row in rows if row[2] is None and row[3] == expected_rate and row[1] > target
        ]
        if len(open_seeded) != 1:
            continue
        rate_id = open_seeded[0][0]
        conflicts = any(
            other_id != rate_id and (other_to is None or other_to >= target)
            for other_id, _other_from, other_to, _other_rate in rows
        )
        if conflicts:
            continue
        bind.execute(tax_rate.update().where(tax_rate.c.id == rate_id).values(valid_from=target))


def downgrade() -> None:
    # Cannot distinguish rows widened by this backfill from rows originally
    # seeded at min(financial_year.year), so downgrade intentionally leaves
    # valid_from dates unchanged.
    pass
