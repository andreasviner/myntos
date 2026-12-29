"""PostgreSQL INT32 primary-key and UTF-8 NUL-byte guards for payroll inputs."""

from __future__ import annotations

from myntos.domain.lonn.errors import InvalidPayrollDataError

MAX_PG_INT32 = 2_147_483_647
NUL_BYTE_ERROR = "feltet inneholder ugyldige tegn"


def is_valid_pg_int32(value: int) -> bool:
    """Return whether ``value`` is a positive signed 32-bit integer valid for PG ``INT4`` PKs."""
    return not isinstance(value, bool) and 1 <= value <= MAX_PG_INT32


def reject_nul_text(value: str | None) -> str | None:
    """Reject PostgreSQL-illegal UTF-8 NUL bytes (``\\x00``) in optional text inputs."""
    if value is not None and "\x00" in value:
        raise InvalidPayrollDataError(NUL_BYTE_ERROR)
    return value


def reject_nul_required(value: str) -> str:
    """Reject PostgreSQL-illegal UTF-8 NUL bytes (``\\x00``) in required text inputs."""
    if "\x00" in value:
        raise InvalidPayrollDataError(NUL_BYTE_ERROR)
    return value
