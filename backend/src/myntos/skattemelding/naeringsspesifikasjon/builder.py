"""Building a :class:`Naeringsspesifikasjon` from plain ledger figures (:class:`Grunnlag`)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from myntos.core.formatting import format_decimal as _fmt_dec
from myntos.core.formatting import format_kroner as _fmt_kr
from myntos.domain.anlegg.rules import Saldogruppe
from myntos.domain.anlegg.saldo import SaldoSpecification, SaldoYear
from myntos.domain.arsoppgjor.findings import Finding, feil, merknad
from myntos.skattemelding import codes
from myntos.skattemelding.naeringsspesifikasjon.types import (
    _COST_CATEGORIES,
    _EQUITY,
    _HUNDRED,
    _NEVER_NEGATIVE,
    _RATE,
    _TAX,
    ENK_FULL_REGNSKAPSPLIKT_ASSETS,
    GENERAL_RULES,
    SECTIONS,
    SMALL_COMPANY_RULES,
    ZERO,
    EquityChange,
    GainLossLine,
    Grunnlag,
    LinearAssetLine,
    Naeringsspesifikasjon,
    NonDepreciableAssetLine,
    PermanentDifference,
    Post,
    Regnskapsplikt,
    SaldoLine,
    TemporaryDifferenceLine,
    Virksomhetstype,
    _money,
    small_company_thresholds,
)


def _asset_total(grunnlag: Grunnlag) -> Decimal:
    return sum(
        (
            a.closing
            for a in grunnlag.accounts
            if a.category is not None and a.category.startswith("balanseverdi")
        ),
        ZERO,
    )


def _form(grunnlag: Grunnlag) -> tuple[Regnskapsplikt, Virksomhetstype] | Finding:
    form = (grunnlag.organisation_form or "").upper()
    if form == "AS":
        return Regnskapsplikt.FULL, Virksomhetstype.OEVRIG_SELSKAP
    if form == "ENK":
        regnskapsplikt = (
            Regnskapsplikt.FULL
            if _asset_total(grunnlag) > ENK_FULL_REGNSKAPSPLIKT_ASSETS
            else Regnskapsplikt.INGEN
        )
        return regnskapsplikt, Virksomhetstype.ENKELTPERSONFORETAK
    return feil(
        "organisasjonsform_ikke_stottet",
        "Myntos lager næringsspesifikasjonen bare for aksjeselskap (AS) og "
        "enkeltpersonforetak (ENK) foreløpig, ikke for organisasjonsformen "
        f"«{grunnlag.organisation_form or 'ukjent'}».",
    )


def _posts(
    grunnlag: Grunnlag,
    regnskapsplikt: Regnskapsplikt,
    business_type: Virksomhetstype,
    findings: list[Finding],
) -> list[Post]:
    code_year = grunnlag.effective_schema_year
    known = codes.posts(code_year)
    sums: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    behind: dict[tuple[str, str], list[str]] = defaultdict(list)
    for account in grunnlag.accounts:
        if account.opening == 0 and account.closing == 0:
            continue
        category, code = account.category, account.code
        if category == codes.SAFT_ONLY_CATEGORY:
            # The disposition of the result (8800 and its kind): in SAF-T, not here.
            continue
        if category is None or code is None or (category, code) == ("NA", "NA"):
            findings.append(
                feil(
                    "konto_uten_post",
                    f"Konto {account.number} {account.name} har saldo, men ingen post i "
                    "næringsspesifikasjonen. Velg posten under Kontoplan.",
                )
            )
            continue
        section = SECTIONS.get(category)
        if section is None:
            findings.append(
                feil(
                    "post_ikke_stottet",
                    f"Konto {account.number} {account.name} står på en post for {category}, "
                    "som Myntos ikke sender i næringsspesifikasjonen. Den er for banker, "
                    "forsikringsselskaper og liknende.",
                )
            )
            continue
        if (category, code) not in known:
            list_label = (
                f"{code_year} (fjorårets skjema som brukes til forhåndsfastsetting for "
                f"{grunnlag.year})"
                if code_year != grunnlag.year
                else str(grunnlag.year)
            )
            findings.append(
                feil(
                    "ukjent_post",
                    f"Konto {account.number} {account.name} står på post {code}, som ikke "
                    f"finnes i Skatteetatens liste for {list_label}. Velg en annen post "
                    "under Kontoplan.",
                )
            )
            continue
        net = account.closing - account.opening if section.result else account.closing
        sums[(category, code)] += -net if section.credit_side else net
        behind[(category, code)].append(account.number)

    posts: list[Post] = []
    for (category, code), raw_natural in sorted(sums.items(), key=lambda item: item[0][1]):
        natural = _money(raw_natural)
        if natural == 0:
            continue
        entry = known[(category, code)]
        subtracted = entry.kategori == "negativ"
        amount = -natural if subtracted else natural
        if not entry.allows(regnskapsplikt=regnskapsplikt.value, business_type=business_type.value):
            who = (
                f"et enkeltpersonforetak med {regnskapsplikt.text}"
                if business_type is Virksomhetstype.ENKELTPERSONFORETAK
                else f"et selskap med {regnskapsplikt.text}"
            )
            findings.append(
                feil(
                    "post_ikke_tillatt",
                    f"Post {code} {entry.name} kan ikke brukes av {who} "
                    f"(kontoene {', '.join(behind[(category, code)])}). "
                    "Skatteetaten avviser den. Velg en annen post under Kontoplan.",
                )
            )
        if code in _NEVER_NEGATIVE and amount < 0:
            findings.append(
                feil(
                    "post_negativ",
                    f"Post {code} {entry.name} kan ikke være negativ, og er {amount} i regnskapet.",
                )
            )
        posts.append(
            Post(
                category=category,
                code=code,
                name=entry.name,
                amount=amount,
                subtracted=subtracted,
                natural=natural,
                accounts=tuple(behind[(category, code)]),
            )
        )
    return posts


_JORDBRUKSKONTO_TEMP_TYPES = frozenset({"positivSaldoJordbrukskonto", "negativSaldoJordbrukskonto"})
_TOEMMERKONTO_TEMP_TYPES = frozenset({"positivSaldoToemmerkonto", "negativSaldoToemmerkonto"})


def _clean_percent(value: Decimal) -> Decimal:
    """Strip trailing fractional zeros without emitting scientific notation like ``2E+1``."""
    normalized = value.normalize()
    if normalized == 0:
        return Decimal("0")
    return Decimal(format(normalized, "f"))


def _rate(part: Decimal, whole: Decimal) -> Decimal:
    if not whole:
        return ZERO
    return _clean_percent((part / whole * _HUNDRED).quantize(_RATE))


def _posted_saldo_outdated(saldo: SaldoYear) -> bool:
    """Whether posted depreciation/income violates statutory sign or 0-100 % rate bounds."""
    basis = _money(saldo.basis)
    dep = _money(saldo.depreciation)
    inc = _money(saldo.income)
    to_gtk = _money(saldo.to_gain_loss_account)
    if dep < ZERO or inc < ZERO:
        return True
    if saldo.saldogruppe is Saldogruppe.IKKE_AVSKRIVBAR:
        return dep != ZERO or inc != ZERO
    if saldo.saldogruppe is Saldogruppe.LINEAER:
        if inc != ZERO:
            return True
        if to_gtk != ZERO or basis <= ZERO:
            return dep != ZERO
        return dep > basis
    if to_gtk != ZERO:
        return dep != ZERO or inc != ZERO
    if basis > ZERO:
        if inc != ZERO or dep > basis:
            return True
        if not saldo.small_rest and saldo.max_depreciation > ZERO and dep > saldo.max_depreciation:
            return True
        rate = _rate(dep, basis)
        return rate < ZERO or rate > _HUNDRED
    if basis < ZERO:
        if dep != ZERO or inc > -basis:
            return True
        if saldo.min_income > ZERO and inc < saldo.min_income:
            return True
        rate = _rate(inc, -basis)
        return rate < ZERO or rate > _HUNDRED
    return dep != ZERO or inc != ZERO


def _saldi(
    spec: SaldoSpecification | None, findings: list[Finding]
) -> tuple[
    list[SaldoLine],
    list[LinearAssetLine],
    list[NonDepreciableAssetLine],
    GainLossLine | None,
]:
    if spec is None:
        return [], [], [], None
    gtk = spec.gain_loss_account
    has_gtk = any((gtk.opening, gtk.gains, gtk.losses, gtk.income, gtk.deduction, gtk.closing))
    if not spec.saldi and not has_gtk:
        return [], [], [], None
    if spec.saldi and not spec.posted:
        findings.append(
            feil(
                "avskrivning_ikke_fort",
                "Årets avskrivning er ikke ført under Anlegg. Næringsspesifikasjonen sender "
                "saldoene med den avskrivningen regnskapet har, så før den først.",
            )
        )
    lines: list[SaldoLine] = []
    linear_lines: list[LinearAssetLine] = []
    non_dep_lines: list[NonDepreciableAssetLine] = []
    for saldo in spec.saldi:
        if spec.posted and _posted_saldo_outdated(saldo):
            findings.append(
                feil(
                    "avskrivning_utdatert",
                    f"Bokført avskrivning for {saldo.label} stemmer ikke lenger med "
                    f"saldogrunnlaget ({_money(saldo.basis)} kr). Reverser og før årets "
                    "avskrivning på nytt under Anlegg før innsending.",
                )
            )
        if saldo.saldogruppe is Saldogruppe.LINEAER:
            linear_lines.append(_linear_line(saldo))
            continue
        if saldo.saldogruppe is Saldogruppe.IKKE_AVSKRIVBAR:
            non_dep_lines.append(_non_depreciable_line(saldo))
            continue
        lines.append(_saldo_line(saldo))
    gain_loss = None
    if has_gtk:
        base = gtk.basis
        taken = gtk.income if base > 0 else gtk.deduction
        gain_loss = GainLossLine(
            opening=_money(gtk.opening),
            gains=_money(gtk.gains),
            losses=_money(gtk.losses),
            income=_money(gtk.income),
            deduction=_money(gtk.deduction),
            closing=_money(gtk.closing),
            rate_percent=_rate(abs(taken), abs(base)),
        )
    return lines, linear_lines, non_dep_lines, gain_loss


def _linear_line(saldo: SaldoYear) -> LinearAssetLine:
    cost = (
        _money(saldo.cost) if saldo.cost is not None else _money(saldo.additions or saldo.opening)
    )
    return LinearAssetLine(
        key=saldo.key,
        label=saldo.label,
        acquired_on=saldo.acquired_on,
        disposed_on=saldo.disposed_on,
        opening=_money(saldo.opening),
        additions=_money(saldo.additions),
        cost=cost,
        useful_life_years=saldo.useful_life_years,
        grants=_money(saldo.grants),
        disposals=_money(saldo.disposals),
        basis=_money(saldo.basis),
        depreciation=_money(saldo.depreciation),
        to_gain_loss_account=_money(saldo.to_gain_loss_account),
        closing=_money(saldo.closing),
    )


def _non_depreciable_line(saldo: SaldoYear) -> NonDepreciableAssetLine:
    return NonDepreciableAssetLine(
        key=saldo.key,
        label=saldo.label,
        acquired_on=saldo.acquired_on,
        disposed_on=saldo.disposed_on,
        opening=_money(saldo.opening),
        additions=_money(saldo.additions),
        grants=_money(saldo.grants),
        disposals=_money(saldo.disposals),
        basis=_money(saldo.basis),
        to_gain_loss_account=_money(saldo.to_gain_loss_account),
        closing=_money(saldo.closing),
    )


def _saldo_line(saldo: SaldoYear) -> SaldoLine:
    basis = _money(saldo.basis)
    if basis > 0:
        rate = _rate(saldo.depreciation, basis)
    elif basis < 0:
        rate = _rate(saldo.income, -basis)
    else:
        rate = _clean_percent(saldo.rate * _HUNDRED) if saldo.rate is not None else ZERO
    return SaldoLine(
        key=saldo.key,
        saldogruppe=saldo.saldogruppe.value,
        label=saldo.label,
        opening=_money(saldo.opening),
        additions=_money(saldo.additions),
        grants=_money(saldo.grants),
        disposals=_money(saldo.disposals),
        basis=basis,
        depreciation=_money(saldo.depreciation),
        income=_money(saldo.income),
        to_gain_loss_account=_money(saldo.to_gain_loss_account),
        closing=_money(saldo.closing),
        rate_percent=rate,
        # An asset still owned at year end. A collective group (a-d) is a pool
        # of things still owned unless the saldo is gone; a single asset (e-i)
        # that left in the year is not.
        physical=saldo.closing != 0 or saldo.disposals == 0,
    )


def build(grunnlag: Grunnlag) -> Naeringsspesifikasjon:
    """The year's næringsspesifikasjon and what stops it, from plain figures."""
    findings: list[Finding] = []
    decided = _form(grunnlag)
    if isinstance(decided, Finding):
        findings.append(decided)
        regnskapsplikt, business_type = Regnskapsplikt.FULL, Virksomhetstype.OEVRIG_SELSKAP
    else:
        regnskapsplikt, business_type = decided
    if not grunnlag.year_closed:
        if business_type is Virksomhetstype.ENKELTPERSONFORETAK:
            findings.append(
                feil(
                    "aret_er_apent",
                    f"Avslutt {grunnlag.year} under Årsavslutning først. Næringsspesifikasjonen "
                    "lages fra et avsluttet år, fordi det er avslutningen som flytter årets "
                    "resultat og privatkontoen til egenkapitalen.",
                )
            )
        else:
            findings.append(
                feil(
                    "aret_er_apent",
                    f"Avslutt {grunnlag.year} under Årsavslutning først. Næringsspesifikasjonen "
                    "lages fra et avsluttet år, fordi det er avslutningen som fører "
                    "skattekostnaden og flytter årets resultat til egenkapitalen.",
                )
            )

    if (
        business_type is Virksomhetstype.ENKELTPERSONFORETAK
        and regnskapsplikt is Regnskapsplikt.FULL
    ):
        findings.append(
            merknad(
                "enk_full_regnskapsplikt",
                "Eiendelene er over 20 millioner kroner, så enkeltpersonforetaket sendes med "
                "full regnskapsplikt (regnskapsloven § 1-2).",
            )
        )

    posts = _posts(grunnlag, regnskapsplikt, business_type, findings)
    saldi, linear_assets, non_depreciable_assets, gain_loss = _saldi(grunnlag.saldo, findings)
    active_jk = (
        grunnlag.jordbrukskonto if business_type is Virksomhetstype.ENKELTPERSONFORETAK else None
    )
    active_tk = (
        grunnlag.toemmerkonto if business_type is Virksomhetstype.ENKELTPERSONFORETAK else None
    )

    # Årsresultat as Skatteetaten sums it: each section with its own sign,
    # income added and costs (the tax among them) taken away. Under
    # ingenRegnskapsplikt, document.py omits posts Skatteetaten derives from
    # specifications (6000/3895 from saldi/linear assets, 3890/7890 from GTK,
    # and 3910/7910/7911/3911/7912/7913 from active farm accounts). Reflect
    # those exact derivation deltas in ``result`` so ``fordeltSkattemessigResultat``
    # matches Skatteetaten, while keeping ``book_result`` for equity reconciliation.
    book_result = _money(
        sum(
            (
                -p.natural if p.category in _COST_CATEGORIES else p.natural
                for p in posts
                if p.result_side
            ),
            ZERO,
        )
    )
    derived_result_delta = ZERO
    if regnskapsplikt is Regnskapsplikt.INGEN:

        def _post_sum(category: str, code: str) -> Decimal:
            return sum(
                (p.natural for p in posts if p.category == category and p.code == code),
                ZERO,
            )

        if gain_loss is not None:
            omitted_3890 = _post_sum("annenDriftsinntekt", "3890") if gain_loss.income > 0 else ZERO
            omitted_7890 = (
                _post_sum("annenDriftskostnad", "7890") if gain_loss.deduction > 0 else ZERO
            )
            derived_result_delta += (gain_loss.income - omitted_3890) - (
                gain_loss.deduction - omitted_7890
            )
        if saldi or linear_assets:
            saldo_depreciation = _money(
                sum((s.depreciation for s in saldi), ZERO)
                + sum((a.depreciation for a in linear_assets), ZERO)
            )
            booked_6000 = _money(_post_sum("annenDriftskostnad", "6000"))
            if saldo_depreciation > 0:
                derived_result_delta += booked_6000 - saldo_depreciation
            if saldo_depreciation != booked_6000:
                findings.append(
                    merknad(
                        "avskrivning_avviker_fra_saldo",
                        f"Post 6000 i regnskapet ({booked_6000} kr) avviker fra årets avskrivning "
                        f"i anleggsregisteret ({saldo_depreciation} kr). For et "
                        "enkeltpersonforetak uten regnskapsplikt regner Skatteetaten ut post 6000 "
                        "fra saldoskjemaet.",
                    )
                )
        if saldi:
            saldo_income = _money(sum((s.income for s in saldi), ZERO))
            if saldo_income > 0:
                booked_3895 = _money(_post_sum("annenDriftsinntekt", "3895"))
                derived_result_delta += saldo_income - booked_3895
        if active_tk is not None:
            if active_tk.income > 0:
                derived_result_delta -= _post_sum("annenDriftsinntekt", "3910")
            if active_tk.transferred != 0:
                derived_result_delta += _post_sum("annenDriftskostnad", "7910")
            if active_tk.deduction > 0:
                derived_result_delta += _post_sum("annenDriftskostnad", "7911")
        if active_jk is not None:
            if active_jk.income > 0:
                derived_result_delta -= _post_sum("annenDriftsinntekt", "3911")
            if active_jk.transferred != 0:
                derived_result_delta += _post_sum("annenDriftskostnad", "7912")
            if active_jk.deduction > 0:
                derived_result_delta += _post_sum("annenDriftskostnad", "7913")
    result = _money(book_result + derived_result_delta)

    assets = sum((p.natural for p in posts if p.category.startswith("balanseverdi")), ZERO)
    claims = sum(
        (p.natural for p in posts if not p.result_side and SECTIONS[p.category].credit_side), ZERO
    )
    if assets != claims and grunnlag.year_closed:
        findings.append(
            feil(
                "balansen_gar_ikke_opp",
                f"Eiendelene ({_money(assets)}) og gjeld og egenkapital ({_money(claims)}) er "
                "ikke like store. Det betyr at noe står på en konto uten post, eller at årets "
                "resultat ikke er flyttet til egenkapitalen.",
            )
        )

    # The tax cost is not deductible, and is reversed as a permanent difference
    # for exactly the amount on the posts (N_AVVIK_TILBAKEFØRT_SKATTEKOSTNAD
    # refuses more than 10 kroner off). Permanent differences only exist under
    # fullRegnskapsplikt.
    code_year = grunnlag.effective_schema_year
    tax = sum((p.natural for p in posts if p.category == _TAX), ZERO)
    permanent: list[PermanentDifference] = []
    if regnskapsplikt is Regnskapsplikt.FULL:
        types = codes.by_code(code_year, codes.PERMANENT_DIFFERENCE)
        if tax:
            name = "positivSkattekostnad" if tax > 0 else "negativSkattekostnad"
            entry = types[name]
            permanent.append(
                PermanentDifference(
                    type=name,
                    name=entry.name,
                    amount=_money(abs(tax)),
                    adds=entry.kategori == "tillegg",
                )
            )
        # AS fritaksmetoden (skatteloven § 2-38): permanent differences from
        # qualifying equity holdings registered under Verdipapirer.
        fm = grunnlag.fritaksmetoden if business_type is Virksomhetstype.OEVRIG_SELSKAP else None
        if fm is not None and fm.has_adjustments:
            for code_name, raw_amount in (
                ("tilbakefoeringAvInntektsfoertUtbytte", fm.exempt_dividends),
                ("skattepliktigDelAvUtbytterOgUtdelinger", fm.taxable_three_percent),
                (
                    "regnskapsmessigGevinstVedRealisasjonAvFinansielleInstrumenter",
                    fm.exempt_realized_gain,
                ),
                (
                    "regnskapsmessigTapVedRealisasjonAvFinansielleInstrumenter",
                    fm.non_deductible_realized_loss,
                ),
            ):
                if raw_amount > ZERO and code_name in types:
                    entry = types[code_name]
                    permanent.append(
                        PermanentDifference(
                            type=code_name,
                            name=entry.name,
                            amount=_money(raw_amount),
                            adds=entry.kategori == "tillegg",
                        )
                    )
            findings.append(
                merknad(
                    "fritaksmetoden_fra_verdipapirer",
                    "Permanente forskjeller etter fritaksmetoden (skatteloven § 2-38) er tatt "
                    "med fra verdipapirregisteret (utbytte med 3 %-sjablong og realisert "
                    "gevinst/tap).",
                )
            )
    additions = sum((d.amount for d in permanent if d.adds), ZERO)
    deductions = sum((d.amount for d in permanent if not d.adds), ZERO)
    temporary_change = ZERO
    temp_lines: list[TemporaryDifferenceLine] = []
    if regnskapsplikt is Regnskapsplikt.FULL and grunnlag.temporary_differences:
        temp_types = codes.by_code(code_year, codes.TEMPORARY_DIFFERENCE)
        who = (
            f"et enkeltpersonforetak med {regnskapsplikt.text}"
            if business_type is Virksomhetstype.ENKELTPERSONFORETAK
            else f"et selskap med {regnskapsplikt.text}"
        )
        for item in grunnlag.temporary_differences:
            td_entry = temp_types.get(item.type)
            if td_entry is None:
                findings.append(
                    feil(
                        "ukjent_midlertidig_forskjellstype",
                        f"Ukjent midlertidig forskjellstype «{item.type}» for "
                        f"inntektsår {code_year}.",
                    )
                )
                continue
            if td_entry.petroleum_only:
                findings.append(
                    feil(
                        "midlertidig_forskjell_ikke_tillatt",
                        f"Midlertidig forskjellstype «{item.type}» ({td_entry.name}) gjelder "
                        "bare petroleumsvirksomhet og støttes ikke.",
                    )
                )
                continue
            if not td_entry.allows(
                regnskapsplikt=regnskapsplikt.value, business_type=business_type.value
            ):
                findings.append(
                    feil(
                        "midlertidig_forskjell_ikke_tillatt",
                        f"Midlertidig forskjellstype «{item.type}» ({td_entry.name}) kan ikke "
                        f"brukes av {who}.",
                    )
                )
                continue
            if active_jk is not None and item.type in _JORDBRUKSKONTO_TEMP_TYPES:
                findings.append(
                    merknad(
                        "midlertidig_forskjell_dekket_av_landbrukskonto",
                        f"Midlertidig forskjell «{td_entry.name}» beregnes allerede fra aktiv "
                        "jordbrukskonto og ble ikke talt dobbelt.",
                    )
                )
                continue
            if active_tk is not None and item.type in _TOEMMERKONTO_TEMP_TYPES:
                findings.append(
                    merknad(
                        "midlertidig_forskjell_dekket_av_landbrukskonto",
                        f"Midlertidig forskjell «{td_entry.name}» beregnes allerede fra aktiv "
                        "tømmerkonto og ble ikke talt dobbelt.",
                    )
                )
                continue
            adds = td_entry.kategori == "tillegg"
            tk = td_entry.tilleggskategori
            regn_val = _money(item.regnskapsmessig) if item.regnskapsmessig is not None else None
            skatt_val = _money(item.skattemessig) if item.skattemessig is not None else None
            regn_prev_val = (
                _money(item.regnskapsmessig_forrige)
                if item.regnskapsmessig_forrige is not None
                else None
            )
            skatt_prev_val = (
                _money(item.skattemessig_forrige) if item.skattemessig_forrige is not None else None
            )
            r_cur = regn_val or ZERO
            s_cur = skatt_val or ZERO
            r_prev = regn_prev_val or ZERO
            s_prev = skatt_prev_val or ZERO

            if tk == "regnskapsmessigOgSkattemessig":
                diff_cur = (r_cur - s_cur) if adds else (s_cur - r_cur)
                diff_prev = (r_prev - s_prev) if adds else (s_prev - r_prev)
                change = _money(diff_prev - diff_cur)
            elif tk == "regnskapsmessig":
                diff_cur = r_cur if adds else -r_cur
                diff_prev = r_prev if adds else -r_prev
                change = _money(diff_prev - diff_cur)
            elif tk == "skattemessig":
                diff_cur = s_cur if adds else -s_cur
                diff_prev = s_prev if adds else -s_prev
                change = _money(diff_prev - diff_cur)
            else:
                # One-off temporary difference (e.g. fusion/conversion codes 191-196).
                one_off = r_cur if regn_val is not None else s_cur
                diff_cur = ZERO
                diff_prev = ZERO
                change = _money(one_off if adds else -one_off)

            temporary_change += change
            temp_lines.append(
                TemporaryDifferenceLine(
                    type=item.type,
                    name=td_entry.name,
                    tilleggskategori=tk,
                    adds=adds,
                    regnskapsmessig=regn_val,
                    skattemessig=skatt_val,
                    regnskapsmessig_forrige=regn_prev_val,
                    skattemessig_forrige=skatt_prev_val,
                    beskrivelse=(item.beskrivelse or "").strip()[:255] or None,
                    forskjell=_money(diff_cur),
                    forskjell_forrige=_money(diff_prev),
                    endring=change,
                )
            )
    if active_jk is not None:
        jk_effect = _money(active_jk.income - active_jk.deduction - active_jk.transferred)
        temporary_change += jk_effect
        findings.append(
            merknad(
                "jordbrukskonto_inkludert",
                f"Jordbrukskonto (skatteloven § 14-82) er tatt med i næringsspesifikasjonen "
                f"med sats {_fmt_dec(active_jk.rate_percent)} % "
                f"(utgående saldo {_fmt_kr(active_jk.closing)} kr).",
            )
        )
    if active_tk is not None:
        tk_effect = _money(active_tk.income - active_tk.deduction - active_tk.transferred)
        temporary_change += tk_effect
        findings.append(
            merknad(
                "toemmerkonto_inkludert",
                f"Tømmerkonto (skatteloven § 14-81) er tatt med i næringsspesifikasjonen "
                f"med sats {_fmt_dec(active_tk.rate_percent)} % "
                f"(utgående saldo {_fmt_kr(active_tk.closing)} kr).",
            )
        )
    temporary_change = _money(temporary_change)
    taxable_result = _money(result + additions - deductions + temporary_change)

    equity = [a for a in grunnlag.accounts if a.category == _EQUITY]
    equity_opening = (
        _money(grunnlag.opening_equity_override)
        if grunnlag.opening_equity_override is not None
        else _money(-sum((a.opening for a in equity), ZERO))
    )
    equity_closing = _money(-sum((a.closing for a in equity), ZERO))
    changes = _equity_changes(
        code_year,
        book_result,
        equity_opening,
        equity_closing,
        findings,
        wound_up=grunnlag.wound_up,
        is_enk=business_type is Virksomhetstype.ENKELTPERSONFORETAK,
        private_withdrawals=_money(max(ZERO, grunnlag.private_withdrawals)),
        private_injections=_money(max(ZERO, grunnlag.private_injections)),
    )

    rules: str | None = None
    if regnskapsplikt is Regnskapsplikt.FULL:
        revenue = sum((p.natural for p in posts if p.category == "salgsinntekt"), ZERO)
        rev_limit, bal_limit, _emp_limit, section_ref = small_company_thresholds(grunnlag.year)
        rules = SMALL_COMPANY_RULES
        if revenue > rev_limit and assets > bal_limit:
            rules = GENERAL_RULES
            findings.append(
                merknad(
                    "ikke_sma_foretak",
                    "Salgsinntektene og balansesummen er begge over grensene for små foretak "
                    f"(regnskapsloven {section_ref}), så næringsspesifikasjonen sier at "
                    "årsregnskapet følger regnskapslovens alminnelige regler.",
                )
            )

    return Naeringsspesifikasjon(
        year=grunnlag.year,
        start=grunnlag.start,
        end=grunnlag.end,
        regnskapsplikt=regnskapsplikt,
        business_type=business_type,
        rules=rules,
        has_auditor=grunnlag.has_auditor,
        posts=tuple(posts),
        saldi=tuple(saldi),
        gain_loss=gain_loss,
        permanent=tuple(permanent),
        equity_opening=equity_opening,
        equity_changes=tuple(changes),
        equity_closing=equity_closing,
        result=result,
        additions=_money(additions),
        deductions=_money(deductions),
        temporary_change=temporary_change,
        taxable_result=taxable_result,
        findings=tuple(findings),
        wound_up=grunnlag.wound_up,
        farm_count_totals=grunnlag.farm_count_totals,
        jordbrukskonto=active_jk,
        toemmerkonto=active_tk,
        private_withdrawals=_money(max(ZERO, grunnlag.private_withdrawals)),
        private_injections=_money(max(ZERO, grunnlag.private_injections)),
        linear_assets=tuple(linear_assets),
        non_depreciable_assets=tuple(non_depreciable_assets),
        temporary_differences=tuple(temp_lines),
        schema_year=code_year,
    )


def payout(nsp: Naeringsspesifikasjon) -> Decimal | None:
    """What the books say a wound-up company paid its shareholders, or None.

    The equity that left the company in its last year other than through the
    result: for a dissolved company that is the payout (likvidasjonsvederlag),
    and it is only a suggestion, because a correction against equity in the
    same year would count as well. The person confirms it on the page.
    """
    if not nsp.wound_up:
        return None
    return next(
        (c.amount for c in nsp.equity_changes if c.type == "annenNegativEndringIEgenkapital"),
        ZERO,
    )


def _equity_changes(
    year: int,
    result: Decimal,
    opening: Decimal,
    closing: Decimal,
    findings: list[Finding],
    *,
    wound_up: bool = False,
    is_enk: bool = False,
    private_withdrawals: Decimal = ZERO,
    private_injections: Decimal = ZERO,
) -> list[EquityChange]:
    """The year's result, and whatever else moved the equity, as Skatteetaten's types.

    For a wound-up company the rest is, as a rule, the payout to the
    shareholders, and is sent as «andre negative endringer» like any other:
    Skatteetaten has no type of its own for it, and took it so in TT02 on
    2026-10-22. The payout itself is stated in the skattemelding
    (myntos.skattemelding.upersonlig).
    """
    types = codes.by_code(year, codes.EQUITY_CHANGE)
    changes: list[EquityChange] = []

    def add(name: str, amount: Decimal) -> None:
        entry = types[name]
        changes.append(
            EquityChange(
                type=name,
                name=entry.name,
                amount=_money(abs(amount)),
                adds=entry.kategori == "tillegg",
            )
        )

    if result > 0:
        add("aaretsOverskudd", result)
    elif result < 0:
        add("aaretsUnderskudd", result)
    if is_enk:
        if private_injections > 0:
            add("kontantinnskudd", private_injections)
        if private_withdrawals > 0:
            add("privatkonto", private_withdrawals)
        other = _money(closing - opening - result + private_withdrawals - private_injections)
    else:
        other = _money(closing - opening - result)
    if other < 0 and wound_up and not is_enk:
        add("annenNegativEndringIEgenkapital", other)
        findings.append(
            merknad(
                "utbetaling_ved_opplosning",
                f"Egenkapitalen ble redusert med {-other} utover årets resultat. For et oppløst "
                "selskap er det normalt utbetalingen til aksjonærene, og den står som «andre "
                "negative endringer i egenkapital». Beløpet aksjonærene fikk, oppgir du når du "
                "kontrollerer skattemeldingen.",
            )
        )
    elif other:
        # A capital increase, a dividend Myntos did not book as one, a
        # correction against equity: Myntos cannot tell which, so it says
        # so, and the person can name it on skatteetaten.no.
        add(
            "annenPositivEndringIEgenkapital" if other > 0 else "annenNegativEndringIEgenkapital",
            other,
        )
        if is_enk:
            findings.append(
                merknad(
                    "annen_endring_i_egenkapital",
                    f"Egenkapitalen endret seg med {other} utover årets resultat og privatkontoen. "
                    "Den står som «andre endringer i egenkapital». Var det et kontantinnskudd, "
                    "tinginnskudd eller privat uttak, kan typen rettes på skatteetaten.no etter "
                    "innsendingen.",
                )
            )
        else:
            findings.append(
                merknad(
                    "annen_endring_i_egenkapital",
                    f"Egenkapitalen endret seg med {other} utover årets resultat. Den står som "
                    "«andre endringer i egenkapital». Var det en kapitalforhøyelse eller et "
                    "utbytte og du ønsker en egen type på posten, må skattemeldingen leveres via "
                    "et årsoppgjørsprogram som støtter denne spesifikasjonen.",
                )
            )
    return changes
