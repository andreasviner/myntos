"""Liveness and API metadata endpoints used by deploy targets, SDKs, and developers."""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from myntos import __version__, ext
from myntos.api.deps import NO_KEY_NEEDED
from myntos.api.errors import error_catalog
from myntos.core.config import get_settings

router = APIRouter(tags=["meta"])


class HealthResponse(BaseModel):
    status: str = Field(description="Always `'ok'` when the process is serving.")
    version: str = Field(description="Running Myntos backend version.")
    environment: str = Field(
        description="Deployment environment (`production`, `development`, `test`)."
    )
    features: dict[str, bool] = Field(
        default_factory=dict,
        description="Optional capabilities provided by installed in-process plugins.",
    )


class ErrorCodeEntry(BaseModel):
    code: str = Field(description="Stable machine-readable snake_case error code returned in JSON.")
    http_status: int = Field(description="HTTP status code emitted with this error code.")
    description: str = Field(description="Short English summary of when this code is returned.")


class ErrorCatalogResponse(BaseModel):
    envelope: dict[str, str] = Field(
        description="Canonical JSON error envelope returned for every handled refusal."
    )
    count: int = Field(description="Total number of documented error codes.")
    errors: list[ErrorCodeEntry] = Field(description="Sorted list of all error codes.")


@router.get("/health", openapi_extra=NO_KEY_NEEDED)
async def health() -> HealthResponse:
    """Whether the API is up. No credentials, and nothing about anybody's books.

    For deploy scripts and uptime checks, and for an agent that got no answer
    from anything else and needs to know whether the problem is the service or
    its own request. Says only that the process is serving: it does not touch
    the database, so a slow database is not reported as a dead API.
    """
    return HealthResponse(
        status="ok",
        version=__version__,
        environment=get_settings().environment,
        features=ext.health_features(),
    )


@router.get("/meta/errors", openapi_extra=NO_KEY_NEEDED)
async def list_error_codes() -> ErrorCatalogResponse:
    """Machine-readable catalog of every stable API error code and its HTTP status.

    No credentials required. Generated live from the backend's error-to-HTTP
    mapping so SDK authors, integrations, and AI agents can discover every
    ``code`` the API emits without scraping docs. Every handled refusal returns
    ``{"detail": "<localized text>", "code": "<snake_case_code>"}``; branch on
    ``code`` and optionally display ``detail`` (Norwegian Bokmål by default, or
    English when ``Accept-Language: en`` / ``X-Myntos-Language: en`` is sent).
    """
    entries = [
        ErrorCodeEntry(code=code, http_status=http_status, description=description)
        for code, http_status, description in error_catalog()
    ]
    detail_desc = (
        "Human-readable message in Norwegian Bokmål by default "
        "(or English when Accept-Language: en / X-Myntos-Language: en is sent)"
        if "en" in ext.brand().supported_languages
        else "Human-readable message in Norwegian Bokmål"
    )
    return ErrorCatalogResponse(
        envelope={
            "detail": detail_desc,
            "code": "Stable machine-readable snake_case identifier to branch on",
        },
        count=len(entries),
        errors=entries,
    )
