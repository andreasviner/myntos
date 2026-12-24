"""Prior-period MVA pattern-deviation checks (sales swings, net VAT, refunds, dropped codes)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myntos.domain.mva.reconciliation import Finding, _TermSnapshot

ZERO = Decimal("0.00")

#: Pattern-deviation thresholds (both must hold to avoid noise on small terms).
SWING_MIN_RATIO = Decimal("0.50")
SWING_MIN_AMOUNT = Decimal("10000.00")
#: Require at least two prior terms and a non-trivial baseline before flagging
#: percentage swings against an average, preventing noisy messages like
#: «1116 % høyere enn snittet for de siste 1 terminene».
SWING_MIN_PRIOR_TERMS = 2
SWING_MIN_SALES_BASELINE = Decimal("10000.00")
SWING_MIN_NET_BASELINE = Decimal("2500.00")


def prior_terms_label(count: int, *, en: bool = False) -> str:
    """Grammatically clean singular/plural phrase for prior-term comparisons."""
    if en:
        return "the previous period" if count == 1 else f"the last {count} periods"
    return "den forrige terminen" if count == 1 else f"de siste {count} terminene"


def prior_deviation_findings(
    *,
    termin_label: str,
    current_snap: _TermSnapshot,
    prior_snaps: Sequence[_TermSnapshot],
    en: bool,
) -> list[Finding]:
    """Compare ``current_snap`` against ``prior_snaps`` and return deviation findings."""
    from myntos.domain.mva.reconciliation import Finding, _fmt_nok, _fmt_pct

    findings: list[Finding] = []
    n_prior_count = len(prior_snaps)
    if n_prior_count == 0:
        return findings

    n_prior = Decimal(n_prior_count)
    avg_sales = sum((p.sales_basis for p in prior_snaps), start=ZERO) / n_prior
    avg_net = sum((p.net_vat for p in prior_snaps), start=ZERO) / n_prior
    prior_phrase = prior_terms_label(n_prior_count, en=en)

    if n_prior_count >= SWING_MIN_PRIOR_TERMS and avg_sales >= SWING_MIN_SALES_BASELINE:
        diff_sales = current_snap.sales_basis - avg_sales
        ratio_sales = abs(diff_sales) / avg_sales
        if abs(diff_sales) > SWING_MIN_AMOUNT and ratio_sales > SWING_MIN_RATIO:
            if en:
                verb = "higher" if diff_sales > ZERO else "lower"
                title_sales = "Large change in taxable sales basis"
                expl_sales = (
                    f"The sales basis for this period "
                    f"({_fmt_nok(current_snap.sales_basis, en=True)}) is "
                    f"{_fmt_pct(ratio_sales, en=True)} {verb} than the average of "
                    f"{prior_phrase} ({_fmt_nok(avg_sales, en=True)}). "
                    "Check that all sales invoices for this period are booked in the right "
                    "period."
                )
            else:
                verb = "høyere" if diff_sales > ZERO else "lavere"
                title_sales = "Stor endring i mva-grunnlag for salg"
                expl_sales = (
                    f"Salgsgrunnlaget i terminen ({_fmt_nok(current_snap.sales_basis)}) er "
                    f"{_fmt_pct(ratio_sales)} {verb} enn snittet for "
                    f"{prior_phrase} ({_fmt_nok(avg_sales)}). Kontroller at "
                    "alle salgsfakturaer for terminen er bokført i riktig periode."
                )
            findings.append(
                Finding(
                    kode="avvik_omsetning",
                    alvor="advarsel",
                    tittel=title_sales,
                    forklaring=expl_sales,
                    belop=diff_sales,
                    referanse=termin_label,
                )
            )

    if n_prior_count >= SWING_MIN_PRIOR_TERMS and abs(avg_net) >= SWING_MIN_NET_BASELINE:
        diff_net = current_snap.net_vat - avg_net
        ratio_net = abs(diff_net) / abs(avg_net)
        if abs(diff_net) > SWING_MIN_AMOUNT and ratio_net > SWING_MIN_RATIO:
            if en:
                verb = "higher" if diff_net > ZERO else "lower"
                title_net = "Large change in net VAT compared to previous periods"
                expl_net = (
                    f"Net VAT for this period ({_fmt_nok(current_snap.net_vat, en=True)}) is "
                    f"{_fmt_pct(ratio_net, en=True)} {verb} than the average of "
                    f"{prior_phrase} ({_fmt_nok(avg_net, en=True)})."
                )
            else:
                verb = "høyere" if diff_net > ZERO else "lavere"
                title_net = "Stor endring i netto mva sammenlignet med tidligere terminer"
                expl_net = (
                    f"Netto mva i terminen ({_fmt_nok(current_snap.net_vat)}) er "
                    f"{_fmt_pct(ratio_net)} {verb} enn snittet for "
                    f"{prior_phrase} ({_fmt_nok(avg_net)})."
                )
            findings.append(
                Finding(
                    kode="avvik_netto_mva",
                    alvor="advarsel",
                    tittel=title_net,
                    forklaring=expl_net,
                    belop=diff_net,
                    referanse=termin_label,
                )
            )

    if current_snap.net_vat < ZERO and all(p.net_vat > ZERO for p in prior_snaps):
        findings.append(
            Finding(
                kode="mva_til_gode_uvanlig",
                alvor="advarsel",
                tittel=(
                    "VAT return shows a refund, unlike previous periods"
                    if en
                    else "Mva-meldingen gir penger til gode, ulikt tidligere terminer"
                ),
                forklaring=(
                    (
                        f"This period results in a "
                        f"{_fmt_nok(abs(current_snap.net_vat), en=True)} "
                        f"refund, whereas {prior_phrase} had VAT "
                        "payable. Check whether this is due to larger purchases, credit "
                        "notes, or missing sales vouchers."
                    )
                    if en
                    else (
                        f"Denne terminen gir {_fmt_nok(abs(current_snap.net_vat))} til gode, "
                        f"mens {prior_phrase} ga mva å betale. "
                        "Kontroller om det skyldes større innkjøp, kreditnotaer eller "
                        "manglende salgsbilag."
                    )
                ),
                belop=current_snap.net_vat,
                referanse=termin_label,
            )
        )

    latest_prior = prior_snaps[0]
    required_hits = 1 if n_prior_count == 1 else 2
    for code in sorted(latest_prior.code_amounts):
        if code in current_snap.code_amounts:
            continue
        hits = sum(1 for snap in prior_snaps if code in snap.code_amounts)
        if hits >= required_hits:
            last_amount = latest_prior.code_amounts[code]
            findings.append(
                Finding(
                    kode="mva_kode_borte",
                    alvor="info",
                    tittel=(
                        f"Previously used VAT code {code} is 0 in this period"
                        if en
                        else f"Tidligere brukt mva-kode {code} er 0 i denne terminen"
                    ),
                    forklaring=(
                        (
                            f"SAF-T VAT code {code} was used in the previous period "
                            f"({latest_prior.termin.label}, {_fmt_nok(last_amount, en=True)}), "
                            "but has no entries in this period. Check that nothing is missing "
                            "or booked with the wrong VAT code."
                        )
                        if en
                        else (
                            f"SAF-T mva-kode {code} ble brukt i forrige termin "
                            f"({latest_prior.termin.label}, {_fmt_nok(last_amount)}), men har "
                            "ingen føringer i denne terminen. Kontroller at ingenting mangler "
                            "eller er ført med feil mva-kode."
                        )
                    ),
                    belop=last_amount,
                    referanse=f"Code {code}" if en else f"Kode {code}",
                )
            )
    return findings
