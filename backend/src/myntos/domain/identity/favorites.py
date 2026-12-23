"""Account-level pinned navigation shortcuts (Favorites bar, feedback #46).

Stores only allowlisted relative in-app paths (never external URLs, arbitrary
strings, or company-specific names/IDs) so the Favorites bar stays safe,
XSS-free, cross-device, and strictly isolated from company data
(docs/company-isolation.md).
"""

from __future__ import annotations

import json
from collections.abc import Sequence

MAX_FAVORITE_NAV_PATHS = 12

#: Every working in-app route that a signed-in user may pin to their Favorites bar.
#: Mirrors ``PRIMARY_NAV_QUICK_ITEMS`` and ``APP_MODULE_GROUPS`` in
#: ``frontend/src/lib/quicknav.ts``.
ALLOWED_FAVORITE_NAV_PATHS: frozenset[str] = frozenset(
    {
        "/",
        "/kontantstrom/",
        "/faktura/",
        "/innkommende/",
        "/analyse/",
        "/ki/",
        "/godkjenning/",
        # Bank og betaling
        "/bank/",
        "/betalinger/",
        "/organisasjon/#bankintegrasjon",
        "/firmakort/",
        "/leverandorfaktura/",
        "/autopost/",
        "/attestering/",
        "/oppgjor/",
        # Salg, lager og timer
        "/tilbud/",
        "/massefakturering/",
        "/crm/",
        "/parter/",
        "/produkter/",
        "/lager/",
        "/timer/",
        "/reise/",
        # Regnskap og kontroll
        "/bilag/",
        "/dokumentarkiv/",
        "/regnskap/",
        "/manuelt-bilag/",
        "/avstemming/",
        "/periodisering/",
        "/anlegg/",
        "/kontoplan/",
        "/avdelinger/",
        "/perioder/",
        "/byraa/",
        # Mva, skatt og år
        "/mva/",
        "/mva-registrering/",
        "/mva-justeringer/",
        "/toll-og-mva/",
        "/frister/",
        "/meldinger/",
        "/skattemelding/",
        "/aksjonaer/",
        "/aarsregnskap/",
        "/arsavslutning/",
        "/inngaende-balanse/",
        "/saft/",
        "/buskap/",
        "/private-uttak/",
        # Lønn, HR og plan
        "/lonn/",
        "/amelding/",
        "/vaktplan/",
        "/fravaer/",
        "/hr/",
        "/budsjett/",
        "/likviditet/",
        "/laan/",
        "/verdipapirer/",
        # Konsern, bransje og bytte
        "/konsern/",
        "/avtaler/",
        "/forening/",
        "/klimaregnskap/",
        "/avvikling/",
        "/tidligere-program/",
        # Oppsett og hjelp
        "/klienter/",
        "/organisasjon/",
        "/utvikler/",
        "/webhooks/",
        "/kontohjelp/",
        "/konto/",
    }
)


def normalize_favorite_nav_paths(paths: Sequence[str]) -> list[str]:
    """Validate, deduplicate, and bound a list of pinned navigation paths."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        path = str(raw).strip()
        if path not in ALLOWED_FAVORITE_NAV_PATHS:
            raise ValueError(f"ugyldig favorittlenke: {path!r}")
        if path not in seen:
            seen.add(path)
            cleaned.append(path)
    if len(cleaned) > MAX_FAVORITE_NAV_PATHS:
        raise ValueError(f"du kan ha høyst {MAX_FAVORITE_NAV_PATHS} favoritter i hurtigmenyen")
    return cleaned


def parse_favorite_nav_paths(raw: str | None) -> list[str]:
    """Read stored JSON into a validated, deduplicated list of allowlisted paths."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        if isinstance(item, str) and item in ALLOWED_FAVORITE_NAV_PATHS and item not in seen:
            seen.add(item)
            result.append(item)
            if len(result) >= MAX_FAVORITE_NAV_PATHS:
                break
    return result


def serialize_favorite_nav_paths(paths: Sequence[str]) -> str | None:
    """Serialize validated paths for ``app_user.favorite_nav_paths`` (NULL when empty)."""
    normalized = normalize_favorite_nav_paths(paths)
    return json.dumps(normalized) if normalized else None
