"""Shared validation-finding response schema and localization helper for v1 routers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel

from myntos.core.error_messages_en import localize_text


class _SeverityLike(Protocol):
    @property
    def value(self) -> str: ...


class _FindingLike(Protocol):
    @property
    def severity(self) -> _SeverityLike: ...

    @property
    def code(self) -> str: ...

    @property
    def message(self) -> str: ...


class FindingResponse(BaseModel):
    severity: str
    code: str
    message: str


def localize_findings(findings: Sequence[_FindingLike]) -> list[FindingResponse]:
    """Convert domain validation findings into localized API response items."""
    return [
        FindingResponse(
            severity=finding.severity.value,
            code=finding.code,
            message=localize_text(finding.message),
        )
        for finding in findings
    ]
