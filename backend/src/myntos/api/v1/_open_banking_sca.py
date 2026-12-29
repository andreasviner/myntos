"""Provider-agnostic Open Banking / PSD2 SCA challenge schema and serializer."""

from __future__ import annotations

from pydantic import BaseModel

from myntos.integrations import open_banking


class ScaChallengeResponse(BaseModel):
    """BankID / bank-app Strong Customer Authentication challenge returned by a PSD2 provider."""

    sca_type: str
    url: str | None = None
    qr_image: str | None = None
    qr_code: str | None = None
    qr_type: str | None = None


def sca_response(
    sca: open_banking.OpenBankingScaChallenge | None,
) -> ScaChallengeResponse | None:
    """Serialize a provider-agnostic PSD2 SCA challenge for API responses."""
    if sca is None:
        return None
    return ScaChallengeResponse(
        sca_type=sca.sca_type,
        url=sca.url,
        qr_image=sca.qr_image,
        qr_code=sca.qr_code,
        qr_type=sca.qr_type,
    )
