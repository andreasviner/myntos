"""Company-level payroll settings (AGA zone, OTP rate, feriepenger defaults)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn import aga, feriepenger
from myntos.domain.lonn._decimals import check_payroll_decimal
from myntos.domain.lonn._guards import reject_nul_text
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import PayrollSettings


async def get_settings_for_company(db: AsyncSession, company: Company) -> PayrollSettings:
    """Return the company's payroll settings row, or an unsaved default instance."""
    row = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == company.id))
    if row is not None:
        return row
    return PayrollSettings(
        company_id=company.id,
        underenhet_orgnr=None,
        aga_zone="1",
        aga_beregningsregel="generelleNaeringer",
        default_feriepenger_rate=feriepenger.RATE_FIVE_WEEKS,
        otp_rate=Decimal("0.0200"),
        otp_provider_name=None,
        otp_provider_orgnr=None,
        default_payday_day=25,
        show_manual_tax_withholding=False,
        updated_at=utc_now(),
    )


async def upsert_settings(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    underenhet_orgnr: str | None = None,
    aga_zone: str = "1",
    aga_beregningsregel: str = "generelleNaeringer",
    default_feriepenger_rate: Decimal = feriepenger.RATE_FIVE_WEEKS,
    otp_rate: Decimal = Decimal("0.0200"),
    otp_provider_name: str | None = None,
    otp_provider_orgnr: str | None = None,
    default_payday_day: int = 25,
    show_manual_tax_withholding: bool | None = None,
) -> PayrollSettings:
    """Validate and save company payroll settings."""
    zone = aga.validate_aga_zone(aga_zone)
    rule = aga.validate_aga_rule(aga_beregningsregel)
    fp_rate = feriepenger.validate_feriepenger_rate(default_feriepenger_rate)
    otp_rate = check_payroll_decimal(
        otp_rate,
        error_message="OTP-sats må være mellom 0 % og 25 % (0.00 til 0.25)",
        max_abs=Decimal("1"),
    )
    if otp_rate < ZERO or otp_rate > Decimal("0.2500"):
        raise InvalidPayrollDataError("OTP-sats må være mellom 0 % og 25 % (0.00 til 0.25)")
    clean_otp_rate = otp_rate.quantize(Decimal("0.0001"))
    if isinstance(default_payday_day, bool) or not 1 <= default_payday_day <= 31:
        raise InvalidPayrollDataError("standard utbetalingsdag må være mellom 1 og 31")

    clean_underenhet: str | None = None
    if underenhet_orgnr is not None and underenhet_orgnr.strip():
        try:
            clean_underenhet = validate_orgnr(underenhet_orgnr)
        except InvalidOrgnrError as err:
            raise InvalidPayrollDataError(f"ugyldig virksomhetsnummer (underenhet): {err}") from err

    clean_otp_orgnr: str | None = None
    if otp_provider_orgnr is not None and otp_provider_orgnr.strip():
        try:
            clean_otp_orgnr = validate_orgnr(otp_provider_orgnr)
        except InvalidOrgnrError as err:
            raise InvalidPayrollDataError(f"ugyldig org.nr. for OTP-leverandør: {err}") from err

    reject_nul_text(otp_provider_name)
    clean_otp_name = (otp_provider_name or "").strip()[:128] or None

    row = await db.scalar(select(PayrollSettings).where(PayrollSettings.company_id == company.id))
    now = utc_now()
    if row is None:
        row = PayrollSettings(
            company_id=company.id,
            underenhet_orgnr=clean_underenhet,
            aga_zone=zone,
            aga_beregningsregel=rule,
            default_feriepenger_rate=fp_rate,
            otp_rate=clean_otp_rate,
            otp_provider_name=clean_otp_name,
            otp_provider_orgnr=clean_otp_orgnr,
            default_payday_day=default_payday_day,
            show_manual_tax_withholding=bool(show_manual_tax_withholding),
            updated_at=now,
            updated_by_user_id=user_id,
        )
        try:
            async with db.begin_nested():
                db.add(row)
                await db.flush()
            return row
        except IntegrityError:
            row = await db.scalar(
                select(PayrollSettings).where(PayrollSettings.company_id == company.id)
            )
            if row is None:
                raise
            row.underenhet_orgnr = clean_underenhet
            row.aga_zone = zone
            row.aga_beregningsregel = rule
            row.default_feriepenger_rate = fp_rate
            row.otp_rate = clean_otp_rate
            row.otp_provider_name = clean_otp_name
            row.otp_provider_orgnr = clean_otp_orgnr
            row.default_payday_day = default_payday_day
            if show_manual_tax_withholding is not None:
                row.show_manual_tax_withholding = show_manual_tax_withholding
            row.updated_at = now
            row.updated_by_user_id = user_id
    else:
        row.underenhet_orgnr = clean_underenhet
        row.aga_zone = zone
        row.aga_beregningsregel = rule
        row.default_feriepenger_rate = fp_rate
        row.otp_rate = clean_otp_rate
        row.otp_provider_name = clean_otp_name
        row.otp_provider_orgnr = clean_otp_orgnr
        row.default_payday_day = default_payday_day
        if show_manual_tax_withholding is not None:
            row.show_manual_tax_withholding = show_manual_tax_withholding
        row.updated_at = now
        row.updated_by_user_id = user_id

    await db.flush()
    return row
