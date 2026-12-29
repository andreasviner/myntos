"""Parsers for Skatteetaten A03 tilbakemelding JSON and Dialogporten feedback links.

Supports Skatteetaten's OpenAPI 3.0.3 ``skatteetaten/amelding-tilbakemelding-api``
(v0.1.0, ``A-meldingTilbakemelding`` with top-level ``mottak[]``), plus a legacy
flat fallback for older stubs/tests, and extracts the A03 ``forsendelseId`` from
Altinn Dialogporten ``transmissions`` while enforcing trusted-host SSRF guards.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from myntos.integrations._http_safety import scrub_fnr_text
from myntos.integrations.altinn.dialogporten import DialogDetail, parse_dialog_uuid
from myntos.integrations.skatteetaten._common import clean_scalar_text
from myntos.integrations.skatteetaten._common import parse_iso_date as _parse_date

from .types import A03Feedback, A03PaymentInfo, SkatteetatenAmeldingError

_FORSENDELSE_PATH_RE = re.compile(r"/forsendelser/([0-9a-fA-F-]{36})(?:$|/)")
_FEEDBACK_TX_TYPES = frozenset({"acceptance", "rejection", "decision", "information", "correction"})
_MAX_AVVIK_DEPTH = 64


def _clean_str(value: Any, *, max_len: int = 500) -> str | None:
    return clean_scalar_text(value, max_len=max_len)


def _scrub_avvik_str(value: Any, *, max_len: int = 500) -> str | None:
    """Normalise whitespace, scrub 11-digit fnr/D-nummer tokens, and cap length."""
    # Allow a small margin before slicing so an 11-digit identifier straddling
    # ``max_len`` is still matched and redacted as a whole token.
    cleaned = _clean_str(value, max_len=max_len + 32)
    if cleaned is None:
        return None
    scrubbed = scrub_fnr_text(cleaned, limit=max_len + 32)
    return scrubbed[:max_len].strip() or None


def _collect_nested_avvik(
    node: Any,
    out: list[dict[str, str]],
    seen: set[tuple[str, str, str]],
    *,
    _depth: int = 0,
) -> None:
    """Recursively collect ``Avvik`` objects without copying recipient PII."""
    if _depth > _MAX_AVVIK_DEPTH:
        raise SkatteetatenAmeldingError(
            "Tilbakemeldingen (A03) fra Skatteetaten er for dypt nøstet."
        )
    if isinstance(node, list):
        for item in node:
            _collect_nested_avvik(item, out, seen, _depth=_depth + 1)
        return
    if not isinstance(node, dict):
        return

    raw_avvik = node.get("avvik")
    if isinstance(raw_avvik, list):
        for item in raw_avvik:
            if not isinstance(item, dict):
                continue
            sev = (
                _scrub_avvik_str(item.get("alvorlighetsgrad") or item.get("severity"), max_len=64)
                or "info"
            )
            kode = _scrub_avvik_str(item.get("id") or item.get("kode"), max_len=150) or ""
            navn = _scrub_avvik_str(item.get("navn"), max_len=300) or ""
            detaljer = (
                _scrub_avvik_str(
                    item.get("detaljer")
                    or item.get("beskrivelse")
                    or item.get("melding")
                    or item.get("tekst"),
                    max_len=500,
                )
                or ""
            )
            if navn and detaljer and navn.casefold() != detaljer.casefold():
                beskrivelse = f"{navn}: {detaljer}"[:500]
            else:
                beskrivelse = detaljer or navn
            dedup_key = (sev, kode, beskrivelse)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            out.append(
                {
                    "alvorlighetsgrad": sev,
                    "kode": kode,
                    "beskrivelse": beskrivelse,
                }
            )

    for key, val in node.items():
        if key == "avvik":
            continue
        if isinstance(val, (dict, list)):
            _collect_nested_avvik(val, out, seen, _depth=_depth + 1)


def _select_mottak(mottak_list: list[Any], *, meldings_id: str | None) -> dict[str, Any] | None:
    dicts = [m for m in mottak_list if isinstance(m, dict)]
    if not dicts:
        return None
    if meldings_id:
        for item in dicts:
            trigger = _clean_str(item.get("tilbakemeldingEtterMottakAvMeldingsId"), max_len=150)
            if trigger == meldings_id:
                return item
        for item in dicts:
            leveranser = item.get("mottattLeveranse")
            if isinstance(leveranser, list):
                for lev in leveranser:
                    if (
                        isinstance(lev, dict)
                        and _clean_str(lev.get("meldingsId"), max_len=150) == meldings_id
                    ):
                        return item
    return dicts[-1]


def _select_leveranse(
    leveranser: Any,
    *,
    meldings_id: str | None,
    trigger_meldings_id: str | None,
) -> dict[str, Any] | None:
    if not isinstance(leveranser, list):
        return None
    dicts = [lev for lev in leveranser if isinstance(lev, dict)]
    if not dicts:
        return None
    for target in (meldings_id, trigger_meldings_id):
        if not target:
            continue
        for lev in dicts:
            if _clean_str(lev.get("meldingsId"), max_len=150) == target:
                return lev
    return dicts[-1]


def _parse_openapi_tilbakemelding(
    body: dict[str, Any],
    *,
    forsendelses_id: str,
    raw_bytes: bytes,
    meldings_id: str | None,
) -> A03Feedback:
    mottak_list = body.get("mottak")
    mottak = _select_mottak(
        mottak_list if isinstance(mottak_list, list) else [],
        meldings_id=meldings_id,
    )
    if mottak is None:
        return A03Feedback(
            forsendelses_id=forsendelses_id,
            status="sendt",
            status_code=None,
            payment=A03PaymentInfo(),
            messages=(),
            raw_bytes=raw_bytes,
        )

    trigger_id = _clean_str(mottak.get("tilbakemeldingEtterMottakAvMeldingsId"), max_len=150)
    lev = _select_leveranse(
        mottak.get("mottattLeveranse"),
        meldings_id=meldings_id,
        trigger_meldings_id=trigger_id,
    )

    messages: list[dict[str, str]] = []
    seen_msgs: set[tuple[str, str, str]] = set()
    if isinstance(mottak.get("avvik"), list):
        _collect_nested_avvik({"avvik": mottak["avvik"]}, messages, seen_msgs)
    if lev is not None:
        _collect_nested_avvik(lev, messages, seen_msgs)
    _collect_nested_avvik(mottak.get("mottattPeriode"), messages, seen_msgs)

    raw_status = _scrub_avvik_str(lev.get("mottakstatus"), max_len=64) if lev is not None else None
    low = (raw_status or "").lower()
    has_rejection_avvik = any(
        (m.get("alvorlighetsgrad") or "").lower() == "avvisning" for m in messages
    )
    if low == "avvist" or has_rejection_avvik:
        norm_status = "avvist"
    elif low in {"mottatt", "erstattet", "godkjent", "ok"}:
        norm_status = "godkjent"
    else:
        norm_status = "sendt"

    raw_innbetaling = mottak.get("innbetalingsinformasjon")
    pay_obj: dict[str, Any] = raw_innbetaling if isinstance(raw_innbetaling, dict) else {}

    def _pay_str(*keys: str) -> str | None:
        for k in keys:
            val = _clean_str(pay_obj.get(k), max_len=64)
            if val:
                return val
        return None

    # OpenAPI Innbetalingsinformasjon provides a single ``forfallsdato`` (AGA/term due date).
    # Only overwrite forskuddstrekk_forfall when an explicit forskuddstrekk due date exists,
    # preserving 2026 next-business-day payday due dates already stored on submission.
    payment = A03PaymentInfo(
        kontonummer=_pay_str("kontonummer", "konto"),
        forskuddstrekk_kid=_pay_str("kidForForskuddstrekk", "forskuddstrekkKid"),
        forskuddstrekk_forfall=_parse_date(
            pay_obj.get("forskuddstrekkForfallsdato") or pay_obj.get("forfallsdatoForskuddstrekk")
        ),
        aga_kid=_pay_str("kidForArbeidsgiveravgift", "arbeidsgiveravgiftKid", "agaKid"),
        aga_forfall=_parse_date(
            pay_obj.get("arbeidsgiveravgiftForfallsdato")
            or pay_obj.get("forfallsdatoArbeidsgiveravgift")
            or pay_obj.get("forfallsdato")
        ),
    )

    return A03Feedback(
        forsendelses_id=forsendelses_id,
        status=norm_status,
        status_code=raw_status,
        payment=payment,
        messages=tuple(messages),
        raw_bytes=raw_bytes,
    )


def parse_a03_feedback(
    body: dict[str, Any],
    *,
    forsendelses_id: str,
    raw_bytes: bytes,
    meldings_id: str | None = None,
) -> A03Feedback:
    """Parse either OpenAPI 3.0.3 ``A-meldingTilbakemelding`` or flat A03 feedback JSON."""
    if isinstance(body.get("mottak"), list):
        return _parse_openapi_tilbakemelding(
            body,
            forsendelses_id=forsendelses_id,
            raw_bytes=raw_bytes,
            meldings_id=meldings_id,
        )

    raw_code = (
        _scrub_avvik_str(body.get("status") or body.get("tilbakemeldingsstatus"), max_len=64) or ""
    )
    low = raw_code.lower()
    if low in {"godkjent", "ok", "accepted", "godkjent_med_advarsel", "ferdig_godkjent", "mottatt"}:
        norm_status = "godkjent"
    elif low in {"avvist", "feilet", "rejected", "error"}:
        norm_status = "avvist"
    else:
        norm_status = "sendt"

    raw_pay = body.get("betalingsinformasjon") or body.get("innbetalingsinformasjon")
    pay_obj: dict[str, Any] = raw_pay if isinstance(raw_pay, dict) else {}

    def _pay_str(*keys: str) -> str | None:
        for k in keys:
            val = _clean_str(pay_obj.get(k), max_len=64)
            if val:
                return val
        return None

    payment = A03PaymentInfo(
        kontonummer=_pay_str("kontonummer", "konto"),
        forskuddstrekk_kid=_pay_str(
            "forskuddstrekkKid", "kidForskuddstrekk", "kidForForskuddstrekk"
        ),
        forskuddstrekk_forfall=_parse_date(
            pay_obj.get("forskuddstrekkForfallsdato")
            or pay_obj.get("forskuddstrekkForfall")
            or pay_obj.get("forfallsdatoForskuddstrekk")
        ),
        aga_kid=_pay_str(
            "arbeidsgiveravgiftKid",
            "kidArbeidsgiveravgift",
            "kidForArbeidsgiveravgift",
            "agaKid",
        ),
        aga_forfall=_parse_date(
            pay_obj.get("arbeidsgiveravgiftForfallsdato")
            or pay_obj.get("agaForfall")
            or pay_obj.get("forfallsdatoArbeidsgiveravgift")
            or pay_obj.get("forfallsdato")
        ),
    )

    raw_msgs = body.get("avvik") or body.get("meldinger") or body.get("tilbakemeldinger") or []
    messages: list[dict[str, str]] = []
    if isinstance(raw_msgs, list):
        for item in raw_msgs:
            if not isinstance(item, dict):
                continue
            messages.append(
                {
                    "alvorlighetsgrad": _scrub_avvik_str(
                        item.get("alvorlighetsgrad") or item.get("severity"),
                        max_len=64,
                    )
                    or "info",
                    "kode": _scrub_avvik_str(item.get("kode") or item.get("id"), max_len=150) or "",
                    "beskrivelse": _scrub_avvik_str(
                        item.get("beskrivelse")
                        or item.get("detaljer")
                        or item.get("navn")
                        or item.get("melding")
                        or item.get("tekst"),
                        max_len=500,
                    )
                    or "",
                }
            )

    return A03Feedback(
        forsendelses_id=forsendelses_id,
        status=norm_status,
        status_code=raw_code or None,
        payment=payment,
        messages=tuple(messages),
        raw_bytes=raw_bytes,
    )


def _forsendelse_id_from_trusted_url(url: str | None, *, trusted_host: str) -> str | None:
    if not url or not trusted_host:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != trusted_host:
        return None
    match = _FORSENDELSE_PATH_RE.search(parsed.path or "")
    if match is None:
        return None
    return parse_dialog_uuid(match.group(1))


def extract_dialog_a03_forsendelse_id(
    dialog: DialogDetail,
    *,
    submission_forsendelse_id: str,
    trusted_base_url: str,
) -> tuple[str | None, bool]:
    """Find the A03 feedback ``forsendelseId`` inside a Dialogporten dialog.

    Returns ``(feedback_forsendelse_id, has_feedback_transmission)``:
    - Prefers transmissions linked to ``submission_forsendelse_id`` via
      ``related_transmission_id`` (picking the newest if multiple exist).
    - Reads ``attachment.api_url`` (falling back to ``attachment.url``) ONLY when
      its HTTPS hostname matches ``trusted_base_url`` (SSRF defense).
    - Falls back to the feedback transmission's own UUID when linked via
      ``related_transmission_id`` or typed as ``Acceptance`` / ``Rejection``.
    - Returns ``(None, False)`` when no feedback transmission has arrived yet.
    """
    trusted_host = (urlparse(trusted_base_url).hostname or "").lower()
    sub_id_norm = submission_forsendelse_id.strip().lower()

    candidates: list[tuple[int, float, int, str]] = []
    for idx, tx in enumerate(dialog.transmissions):
        tx_id_raw = (tx.id or "").strip()
        tx_id_uuid = parse_dialog_uuid(tx_id_raw)
        if tx_id_raw.lower() == sub_id_norm:
            continue

        rel_norm = (tx.related_transmission_id or "").strip().lower()
        is_related = bool(sub_id_norm and rel_norm == sub_id_norm)

        url_fid: str | None = None
        for att in tx.attachments:
            url_fid = _forsendelse_id_from_trusted_url(
                att.api_url, trusted_host=trusted_host
            ) or _forsendelse_id_from_trusted_url(att.url, trusted_host=trusted_host)
            if url_fid is not None:
                break

        tx_type_low = (tx.type or "").strip().lower()
        ts = tx.created_at.timestamp() if isinstance(tx.created_at, datetime) else 0.0

        if is_related and (url_fid or tx_id_uuid):
            candidates.append((3, ts, idx, url_fid or tx_id_uuid or ""))
        elif url_fid is not None:
            candidates.append((2, ts, idx, url_fid))
        elif (
            tx_id_uuid is not None
            and tx_type_low in _FEEDBACK_TX_TYPES
            and tx_type_low != "submission"
        ):
            candidates.append((1, ts, idx, tx_id_uuid))

    if not candidates:
        return None, False

    candidates.sort(key=lambda row: (row[0], row[1], row[2]))
    return candidates[-1][3], True
