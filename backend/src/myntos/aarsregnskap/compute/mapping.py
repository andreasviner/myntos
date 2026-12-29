"""NS 4102 account classification, year aggregation, and RR-0002-U subtotal computation."""

from __future__ import annotations

from decimal import Decimal

from myntos.aarsregnskap.compute.schema import (
    BALANCE_LEAF_KEYS,
    BALANCE_LEAF_SIDE,
    OFF_BALANCE_LEAF_KEYS,
    RESULT_LEAF_KEYS,
    RESULT_LEAF_SIDE,
    ZERO,
)
from myntos.aarsregnskap.compute.types import (
    AccountMappingAssignment,
    LedgerAccountBalance,
    round_kr,
)
from myntos.domain.ledger.models import AccountType


def _account_int(number: str) -> int | None:
    digits = "".join(ch for ch in number if "0" <= ch <= "9")
    if len(digits) < 4:
        return None
    return int(digits[:4])


def _classify_result_account(account_number: str, account_type: AccountType) -> tuple[str, str]:
    """Return ``(leaf_key, side)`` where side is ``income``, ``cost``, or ``disposition``."""
    num = _account_int(account_number)
    if num is not None:
        if 3000 <= num <= 3299:
            return "salgsinntekt", "income"
        if 3300 <= num <= 3999:
            return "annen_driftsinntekt", "income"
        if 4290 <= num <= 4299:
            return "beholdningsendring_varer", "cost"
        if 4000 <= num <= 4999:
            return "varekostnad", "cost"
        if 5000 <= num <= 5999:
            return "lonnskostnad", "cost"
        if 6000 <= num <= 6049:
            return "avskrivning", "cost"
        if 6050 <= num <= 6099:
            return "nedskrivning", "cost"
        if 6100 <= num <= 7999:
            return "annen_driftskostnad", "cost"
        if 8000 <= num <= 8019:
            return "finansinntekt_konsern", "income"
        if 8020 <= num <= 8039:
            return "finansinntekt_andre_inv", "income"
        if 8040 <= num <= 8049:
            return "renteinntekt_konsern", "income"
        if 8050 <= num <= 8059:
            return "annen_renteinntekt", "income"
        if 8060 <= num <= 8099:
            return "annen_finansinntekt", "income"
        if 8100 <= num <= 8109:
            return "verdireduksjon_fin_instr", "cost"
        if 8110 <= num <= 8129:
            return "nedskrivning_fin_eiendeler", "cost"
        if 8130 <= num <= 8149:
            return "rentekostnad_konsern", "cost"
        if 8150 <= num <= 8159:
            return "annen_rentekostnad", "cost"
        if 8160 <= num <= 8199:
            return "annen_finanskostnad", "cost"
        if 8200 <= num <= 8299:
            if account_type is AccountType.INNTEKT:
                return "annen_finansinntekt", "income"
            return "annen_finanskostnad", "cost"
        if 8300 <= num <= 8799:
            return "skattekostnad", "cost"
        if 8900 <= num <= 8919:
            return "disp_fond", "disposition"
        if 8920 <= num <= 8929:
            return "disp_utbytte", "disposition"
        if 8930 <= num <= 8939:
            return "disp_konsernbidrag_avgitt", "disposition"
        if 8990 <= num <= 8999:
            return "disp_udekket_tap", "disposition"
        if 8800 <= num <= 8989:
            return "disp_annen_egenkapital", "disposition"

    if account_type is AccountType.INNTEKT:
        return "annen_driftsinntekt", "income"
    return "annen_driftskostnad", "cost"


def _classify_balance_account(account_number: str, account_type: AccountType) -> tuple[str, str]:
    """Return ``(leaf_key, side)`` where side is ``asset``, ``claim``, or ``loss``."""
    num = _account_int(account_number)
    if num is not None:
        if 1000 <= num <= 1019:
            return "utvikling", "asset"
        if 1020 <= num <= 1069:
            return "konsesjoner_rettigheter", "asset"
        if 1070 <= num <= 1079:
            return "utsatt_skattefordel", "asset"
        if 1080 <= num <= 1099:
            return "goodwill", "asset"
        if 1100 <= num <= 1199:
            return "tomter_bygninger", "asset"
        if 1200 <= num <= 1219:
            return "maskiner_anlegg", "asset"
        if 1220 <= num <= 1229:
            return "skip_rigg_fly", "asset"
        if 1230 <= num <= 1299:
            return "driftslosore_inventar", "asset"
        if 1300 <= num <= 1309:
            return "inv_datterselskap", "asset"
        if 1310 <= num <= 1319:
            return "inv_samme_konsern", "asset"
        if 1320 <= num <= 1329:
            return "laan_samme_konsern", "asset"
        if 1330 <= num <= 1339:
            return "inv_tilknyttet", "asset"
        if 1340 <= num <= 1349:
            return "laan_tilknyttet", "asset"
        if 1350 <= num <= 1369:
            return "inv_aksjer_andeler", "asset"
        if 1370 <= num <= 1379:
            return "obligasjoner", "asset"
        if 1380 <= num <= 1399:
            return "andre_langsiktige_fordringer", "asset"
        if 1400 <= num <= 1499:
            return "varer", "asset"
        if 1500 <= num <= 1549:
            return "kundefordringer", "asset"
        if 1550 <= num <= 1569:
            return "konsernfordringer", "asset"
        if 1570 <= num <= 1799:
            return "andre_kortsiktige_fordringer", "asset"
        if 1800 <= num <= 1829:
            return "markedsbaserte_aksjer", "asset"
        if 1830 <= num <= 1899:
            return "andre_fin_instrumenter", "asset"
        if 1900 <= num <= 1999:
            return "bankinnskudd_kontanter", "asset"
        if 2000 <= num <= 2009:
            return "selskapskapital", "claim"
        if 2010 <= num <= 2019:
            return "egne_aksjer", "claim"
        if 2020 <= num <= 2029:
            return "overkurs", "claim"
        if 2030 <= num <= 2039:
            return "annen_innskutt_egenkapital", "claim"
        if 2040 <= num <= 2049:
            return "fond", "claim"
        if 2050 <= num <= 2079:
            return "annen_egenkapital", "claim"
        if 2080 <= num <= 2099:
            # Udekket tap (ORID 249): positive when debit balance exists,
            # subtracted in sumOpptjentEgenkapital per Brreg formula.
            return "udekket_tap", "loss"
        if 2100 <= num <= 2119:
            return "pensjonsforpliktelser", "claim"
        if 2120 <= num <= 2129:
            return "utsatt_skatt", "claim"
        if 2130 <= num <= 2199:
            return "andre_avsetninger", "claim"
        if 2200 <= num <= 2209:
            return "konvertible_laan_lang", "claim"
        if 2210 <= num <= 2219:
            return "obligasjonslaan", "claim"
        if 2220 <= num <= 2249:
            return "gjeld_kredittinst_lang", "claim"
        if 2250 <= num <= 2269:
            return "langsiktig_konserngjeld", "claim"
        if 2270 <= num <= 2279:
            return "ansvarlig_laanekapital", "claim"
        if 2280 <= num <= 2299:
            return "ovrig_langsiktig_gjeld", "claim"
        if 2300 <= num <= 2399:
            return "gjeld_kredittinst_kort", "claim"
        if 2400 <= num <= 2499:
            return "leverandorgjeld", "claim"
        if 2500 <= num <= 2599:
            return "betalbar_skatt", "claim"
        if 2600 <= num <= 2799:
            return "skyldige_offentlige_avgifter", "claim"
        if 2800 <= num <= 2809:
            return "utbytte_gjeld", "claim"
        if 2810 <= num <= 2899:
            return "kortsiktig_konserngjeld", "claim"
        if 2900 <= num <= 2999:
            return "annen_kortsiktig_gjeld", "claim"

    if account_type is AccountType.EIENDEL:
        return "andre_kortsiktige_fordringer", "asset"
    if account_type is AccountType.EGENKAPITAL:
        return "annen_egenkapital", "claim"
    return "annen_kortsiktig_gjeld", "claim"


def _is_result_account(account_number: str, account_type: AccountType) -> bool:
    num = _account_int(account_number)
    if num is not None:
        return num >= 3000
    return account_type in (AccountType.INNTEKT, AccountType.KOSTNAD)


def _resolve_result_line(
    account_number: str,
    account_type: AccountType,
    account_mapping: dict[str, str] | None = None,
) -> tuple[str, str, str, bool]:
    """Return ``(mapped_key, side, default_key, is_custom)`` for a P&L account."""
    default_key, default_side = _classify_result_account(account_number, account_type)
    if account_mapping:
        custom = account_mapping.get(account_number.strip())
        if custom and custom in RESULT_LEAF_SIDE:
            return custom, RESULT_LEAF_SIDE[custom], default_key, custom != default_key
    return default_key, default_side, default_key, False


def _resolve_balance_line(
    account_number: str,
    account_type: AccountType,
    account_mapping: dict[str, str] | None = None,
) -> tuple[str, str, str, bool]:
    """Return ``(mapped_key, side, default_key, is_custom)`` for a balance-sheet account."""
    default_key, default_side = _classify_balance_account(account_number, account_type)
    if account_mapping:
        custom = account_mapping.get(account_number.strip())
        if custom and custom in BALANCE_LEAF_SIDE:
            return custom, BALANCE_LEAF_SIDE[custom], default_key, custom != default_key
    return default_key, default_side, default_key, False


def _aggregate_year(
    movements: list[LedgerAccountBalance],
    cumulative: list[LedgerAccountBalance],
    account_mapping: dict[str, str] | None = None,
) -> tuple[
    dict[str, Decimal],
    dict[str, Decimal],
    dict[str, Decimal],
    dict[str, list[str]],
    list[AccountMappingAssignment],
]:
    """Aggregate one year's P&L, balance sheet, payroll breakdown, and account mapping."""
    exact: dict[str, Decimal] = dict.fromkeys(
        (*RESULT_LEAF_KEYS, *BALANCE_LEAF_KEYS, *OFF_BALANCE_LEAF_KEYS), ZERO
    )
    payroll = {
        "lonn": ZERO,
        "aga": ZERO,
        "pensjon": ZERO,
        "andre": ZERO,
    }
    extras = {
        "bundne_bankinnskudd": ZERO,
    }
    accounts_by_key_sets: dict[str, set[str]] = {}
    assignments: list[AccountMappingAssignment] = []

    # --- P&L (movements within the financial year) ---
    for item in movements:
        if not _is_result_account(item.account_number, item.account_type):
            continue
        key, side, default_key, is_custom = _resolve_result_line(
            item.account_number, item.account_type, account_mapping
        )
        amount = -item.net if side == "income" else item.net
        exact[key] += amount
        accounts_by_key_sets.setdefault(key, set()).add(item.account_number)
        assignments.append(
            AccountMappingAssignment(
                account_number=item.account_number,
                description=item.description,
                statement="resultat",
                default_key=default_key,
                mapped_key=key,
                is_custom=is_custom,
                amount=round_kr(amount),
            )
        )

        if key == "lonnskostnad":
            num = _account_int(item.account_number)
            if num is not None and 5000 <= num <= 5399:
                payroll["lonn"] += amount
            elif num is not None and 5400 <= num <= 5419:
                payroll["aga"] += amount
            elif num is not None and ((5420 <= num <= 5499) or (5940 <= num <= 5949)):
                payroll["pensjon"] += amount
            else:
                payroll["andre"] += amount

    # --- Balance sheet (cumulative posted lines through end of year) ---
    vat_net = ZERO  # debit - credit across unmapped 2700..2749
    vat_items: list[LedgerAccountBalance] = []
    undisposed = ZERO  # cumulative credit - debit across all P&L accounts
    for item in cumulative:
        if _is_result_account(item.account_number, item.account_type):
            undisposed -= item.net
            continue
        num = _account_int(item.account_number)
        has_custom_balance = bool(
            account_mapping
            and account_mapping.get(item.account_number.strip()) in BALANCE_LEAF_SIDE
        )
        if num is not None and 2700 <= num <= 2749 and not has_custom_balance:
            vat_net += item.net
            vat_items.append(item)
            continue
        if num is not None and 1950 <= num <= 1959:
            extras["bundne_bankinnskudd"] += item.net
        key, side, default_key, is_custom = _resolve_balance_line(
            item.account_number, item.account_type, account_mapping
        )
        signed = item.net if side in ("asset", "loss") else -item.net
        exact[key] += signed
        accounts_by_key_sets.setdefault(key, set()).add(item.account_number)
        assignments.append(
            AccountMappingAssignment(
                account_number=item.account_number,
                description=item.description,
                statement="balanse",
                default_key=default_key,
                mapped_key=key,
                is_custom=is_custom,
                amount=round_kr(signed),
            )
        )

    # Net VAT across 2700-2749: credit balance is short-term tax liability;
    # debit balance (Skatteetaten owes VAT refund) is a short-term receivable.
    if vat_net > ZERO:
        exact["andre_kortsiktige_fordringer"] += vat_net
        for item in vat_items:
            accounts_by_key_sets.setdefault("andre_kortsiktige_fordringer", set()).add(
                item.account_number
            )
            assignments.append(
                AccountMappingAssignment(
                    account_number=item.account_number,
                    description=item.description,
                    statement="balanse",
                    default_key="andre_kortsiktige_fordringer",
                    mapped_key="andre_kortsiktige_fordringer",
                    is_custom=False,
                    amount=round_kr(item.net),
                )
            )
    elif vat_net < ZERO:
        exact["skyldige_offentlige_avgifter"] += -vat_net
        for item in vat_items:
            accounts_by_key_sets.setdefault("skyldige_offentlige_avgifter", set()).add(
                item.account_number
            )
            assignments.append(
                AccountMappingAssignment(
                    account_number=item.account_number,
                    description=item.description,
                    statement="balanse",
                    default_key="skyldige_offentlige_avgifter",
                    mapped_key="skyldige_offentlige_avgifter",
                    is_custom=False,
                    amount=round_kr(-item.net),
                )
            )

    # If the financial year is still open, undisposed result sits on P&L
    # accounts instead of equity. Fold it into annen_egenkapital / udekket_tap
    # so the preview balance sheet balances cleanly while the closing finding
    # still blocks submission until årsavslutning is run.
    if undisposed != ZERO:
        if undisposed > ZERO:
            if exact["udekket_tap"] > ZERO:
                cover = min(undisposed, exact["udekket_tap"])
                exact["udekket_tap"] -= cover
                exact["annen_egenkapital"] += undisposed - cover
            else:
                exact["annen_egenkapital"] += undisposed
        else:
            loss = -undisposed
            if exact["annen_egenkapital"] > ZERO:
                cover = min(loss, exact["annen_egenkapital"])
                exact["annen_egenkapital"] -= cover
                exact["udekket_tap"] += loss - cover
            else:
                exact["udekket_tap"] += loss

    # Normalize negative annen_egenkapital into udekket_tap (or negative
    # udekket_tap into annen_egenkapital) so presentation matches regnskapsloven.
    if exact["annen_egenkapital"] < ZERO:
        exact["udekket_tap"] += -exact["annen_egenkapital"]
        exact["annen_egenkapital"] = ZERO
    if exact["udekket_tap"] < ZERO:
        exact["annen_egenkapital"] += -exact["udekket_tap"]
        exact["udekket_tap"] = ZERO

    accounts_by_key = {k: sorted(v) for k, v in accounts_by_key_sets.items()}
    assignments.sort(key=lambda a: (0 if a.statement == "resultat" else 1, a.account_number))
    return exact, payroll, extras, accounts_by_key, assignments


def _compute_totals(values: dict[str, int]) -> dict[str, int]:
    """Compute every RR-0002-U subtotal from whole-krone leaf values."""
    v = dict(values)

    v["sum_driftsinntekter"] = v["salgsinntekt"] + v["annen_driftsinntekt"]
    v["sum_driftskostnader"] = (
        v["beholdningsendring_varer"]
        + v["varekostnad"]
        + v["lonnskostnad"]
        + v["avskrivning"]
        + v["nedskrivning"]
        + v["annen_driftskostnad"]
    )
    v["driftsresultat"] = v["sum_driftsinntekter"] - v["sum_driftskostnader"]

    v["sum_finansinntekter"] = (
        v["finansinntekt_konsern"]
        + v["finansinntekt_andre_inv"]
        + v["renteinntekt_konsern"]
        + v["annen_renteinntekt"]
        + v["annen_finansinntekt"]
    )
    v["sum_finanskostnader"] = (
        v["verdireduksjon_fin_instr"]
        + v["nedskrivning_fin_eiendeler"]
        + v["rentekostnad_konsern"]
        + v["annen_rentekostnad"]
        + v["annen_finanskostnad"]
    )
    v["netto_finans"] = v["sum_finansinntekter"] - v["sum_finanskostnader"]
    v["resultat_for_skatt"] = v["driftsresultat"] + v["netto_finans"]
    v["aarsresultat"] = v["resultat_for_skatt"] - v["skattekostnad"]

    v["sum_overfoeringer"] = (
        v["disp_fond"]
        + v["disp_utbytte"]
        - v["disp_konsernbidrag_mottatt"]
        + v["disp_konsernbidrag_avgitt"]
        + v["disp_udekket_tap"]
        + v["disp_annen_egenkapital"]
    )

    v["sum_immaterielle"] = (
        v["utvikling"] + v["konsesjoner_rettigheter"] + v["utsatt_skattefordel"] + v["goodwill"]
    )
    v["sum_varige_driftsmidler"] = (
        v["tomter_bygninger"]
        + v["maskiner_anlegg"]
        + v["skip_rigg_fly"]
        + v["driftslosore_inventar"]
    )
    v["sum_finansielle_anleggsmidler"] = (
        v["inv_datterselskap"]
        + v["inv_samme_konsern"]
        + v["laan_samme_konsern"]
        + v["inv_tilknyttet"]
        + v["laan_tilknyttet"]
        + v["inv_aksjer_andeler"]
        + v["obligasjoner"]
        + v["andre_langsiktige_fordringer"]
    )
    v["sum_anleggsmidler"] = (
        v["sum_immaterielle"] + v["sum_varige_driftsmidler"] + v["sum_finansielle_anleggsmidler"]
    )

    v["sum_varer"] = v["varer"]
    v["sum_fordringer"] = (
        v["kundefordringer"] + v["andre_kortsiktige_fordringer"] + v["konsernfordringer"]
    )
    v["sum_investeringer"] = v["markedsbaserte_aksjer"] + v["andre_fin_instrumenter"]
    v["sum_bankinnskudd"] = v["bankinnskudd_kontanter"]
    v["sum_omlopsmidler"] = (
        v["sum_varer"] + v["sum_fordringer"] + v["sum_investeringer"] + v["sum_bankinnskudd"]
    )
    v["sum_eiendeler"] = v["sum_anleggsmidler"] + v["sum_omlopsmidler"]

    v["sum_innskutt_egenkapital"] = (
        v["selskapskapital"] + v["egne_aksjer"] + v["overkurs"] + v["annen_innskutt_egenkapital"]
    )
    # Brreg formula (ORID 9702): 27579 + 23857 + 3274 - 249 + 7734.
    v["sum_opptjent_egenkapital"] = (
        v["fond"] + v["avsatt_utbytte"] + v["annen_egenkapital"] - v["udekket_tap"]
    )
    v["sum_egenkapital"] = v["sum_innskutt_egenkapital"] + v["sum_opptjent_egenkapital"]

    v["sum_avsetninger"] = v["pensjonsforpliktelser"] + v["utsatt_skatt"] + v["andre_avsetninger"]
    v["sum_annen_langsiktig_gjeld"] = (
        v["konvertible_laan_lang"]
        + v["obligasjonslaan"]
        + v["gjeld_kredittinst_lang"]
        + v["langsiktig_konserngjeld"]
        + v["ansvarlig_laanekapital"]
        + v["ovrig_langsiktig_gjeld"]
    )
    v["sum_langsiktig_gjeld"] = v["sum_avsetninger"] + v["sum_annen_langsiktig_gjeld"]

    v["sum_kortsiktig_gjeld"] = (
        v["gjeld_kredittinst_kort"]
        + v["leverandorgjeld"]
        + v["betalbar_skatt"]
        + v["skyldige_offentlige_avgifter"]
        + v["utbytte_gjeld"]
        + v["kortsiktig_konserngjeld"]
        + v["annen_kortsiktig_gjeld"]
    )
    v["sum_gjeld"] = v["sum_langsiktig_gjeld"] + v["sum_kortsiktig_gjeld"]
    v["sum_egenkapital_og_gjeld"] = v["sum_egenkapital"] + v["sum_gjeld"]
    return v
