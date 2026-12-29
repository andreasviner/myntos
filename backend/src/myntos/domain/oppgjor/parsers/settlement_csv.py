"""Row aggregation and CSV entry point for payment-service settlement reports."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

from myntos.domain.oppgjor.errors import InvalidOppgjorError, UnsupportedSettlementFormatError
from myntos.domain.oppgjor.parsers.detection import PROVIDER_SPECS, ProviderSpec, detect_provider
from myntos.domain.oppgjor.parsers.primitives import (
    MAX_SETTLEMENT_ROWS,
    ZERO,
    ParsedSettlement,
    PaymentProvider,
    ProviderChoice,
    SettlementRow,
    SettlementRowKind,
    _check_currency,
    _decode_csv,
    _detect_delimiter,
    _has_any,
    _normalise_header,
    _pick,
    parse_date,
    parse_decimal,
)


def _standalone_fee_amount(
    spec: ProviderSpec,
    amount: Decimal,
    row_fee: Decimal,
    row_net_explicit: Decimal | None,
) -> Decimal:
    """Return signed fee cost of a standalone ``FEE`` row (positive = expense, negative = rebate).

    Providers with ``net_equals_gross_minus_fee=True`` follow ``net = gross - fee``
    on every row, including itemized fee rows where both ``gross`` (e.g. ``-2.94``)
    and ``fee`` (e.g. ``0.76``) are non-zero and ``net`` is ``-3.70``. Using only
    ``amount`` drops the ``fee`` column and understates 7770. Computing from
    ``amount`` and ``row_fee`` (rather than blindly copying ``net``) keeps the
    reconciliation discrepancy check active when a row's ``net`` is corrupted.
    """
    if spec.net_equals_gross_minus_fee:
        if amount <= ZERO:
            return -(amount - row_fee)
        if row_net_explicit is not None and row_net_explicit > ZERO:
            return -(amount - row_fee)
        return amount + row_fee

    if amount == ZERO:
        return abs(row_fee)
    if row_fee == ZERO:
        return abs(amount)
    # Standalone fee row where both amount and fee are set: if explicit net
    # confirms the provider repeated the same fee in both columns, avoid
    # double-counting; otherwise both columns contribute to the fee.
    if (
        row_net_explicit is not None
        and abs(amount) == abs(row_fee)
        and row_net_explicit == -abs(amount)
    ):
        return abs(amount)
    return abs(amount) + abs(row_fee)


def _parse_provider_rows(
    provider: PaymentProvider,
    raw_rows: list[tuple[int, dict[str, str]]],
    headers: set[str],
    filename: str | None,
) -> ParsedSettlement:
    spec = PROVIDER_SPECS[provider]

    if not _has_any(headers, spec.amount_cols):
        raise UnsupportedSettlementFormatError(
            f"CSV-filen mangler beløpskolonne for {provider.label}"
        )

    has_net_col = _has_any(headers, spec.net_cols)
    has_fee_col = _has_any(headers, spec.fee_cols)
    split_fee_cols = (
        spec.split_fee_cols
        if spec.split_fee_cols is not None
        and spec.split_fee_cols[0] in headers
        and spec.split_fee_cols[1] in headers
        else None
    )

    gross_sales = ZERO
    refunds = ZERO
    fees = ZERO
    summed_row_nets = ZERO
    has_any_explicit_net = False
    payout_row_net: Decimal | None = None
    payout_dates: list[date] = []
    all_dates: list[date] = []
    settlement_ref: str | None = None
    parsed_rows: list[SettlementRow] = []
    warnings: list[str] = []
    rounded_count = 0
    tx_count = 0

    for row_number, row in raw_rows:
        if all(not (v or "").strip() for v in row.values()):
            continue

        # Skip unsettled/failed rows declared by the provider's status rules.
        if spec.skip_status_cols and spec.skip_status_values:
            raw_status = ""
            for col in spec.skip_status_cols:
                candidate = (row.get(col) or "").strip()
                if candidate:
                    raw_status = candidate
                    break
            if raw_status.lower() in spec.skip_status_values:
                kind_noun = "rad" if spec.skip_status_label != "status" else "transaksjon"
                warnings.append(
                    f"Linje {row_number}: {kind_noun} med {spec.skip_status_label} "
                    f"{raw_status!r} ble hoppet over."
                )
                continue

        raw_currency, _ = _pick(row, spec.currency_cols)
        currency = _check_currency(raw_currency, row_number=row_number)

        raw_amount, amount_key = _pick(row, spec.amount_cols)
        amount, r1 = parse_decimal(raw_amount, row_number=row_number, field=amount_key)
        if r1:
            rounded_count += 1

        row_fee = ZERO
        if has_fee_col:
            raw_fee, fee_key = _pick(row, spec.fee_cols)
            row_fee, r2 = parse_decimal(raw_fee, row_number=row_number, field=fee_key)
            if r2:
                rounded_count += 1
        elif split_fee_cols is not None:
            col_a, col_b = split_fee_cols
            f1, r2 = parse_decimal(row.get(col_a), row_number=row_number, field=col_a)
            f2, r3 = parse_decimal(row.get(col_b), row_number=row_number, field=col_b)
            row_fee = f1 + f2
            if r2 or r3:
                rounded_count += 1

        row_net_explicit: Decimal | None = None
        if has_net_col:
            raw_net, net_key = _pick(row, spec.net_cols)
            if raw_net is not None:
                row_net_explicit, r4 = parse_decimal(raw_net, row_number=row_number, field=net_key)
                if r4:
                    rounded_count += 1

        raw_type, _ = _pick(row, spec.type_cols)
        kind = spec.classifier(raw_type or "", amount)
        if kind is None:
            warnings.append(
                f"Linje {row_number}: ukjent transaksjonstype {raw_type!r} ble hoppet over."
            )
            continue

        raw_date, _ = _pick(row, spec.date_cols)
        row_date = parse_date(raw_date)
        if row_date is not None:
            all_dates.append(row_date)

        raw_ref, _ = _pick(row, spec.ref_cols)
        if raw_ref and (settlement_ref is None or kind is SettlementRowKind.PAYOUT):
            settlement_ref = raw_ref

        raw_desc, _ = _pick(row, spec.desc_cols)
        description = raw_desc or raw_type or provider.label

        if kind is SettlementRowKind.PAYOUT:
            if row_date is not None:
                payout_dates.append(row_date)
            # Providers with payout_amount_negated report payout rows as negative net
            # leaving the settlement balance into the bank (and failed payouts as
            # positive reversals, so ``-payout_amt`` cancels them naturally). For
            # non-negated providers, failed/cancelled payout rows offset prior payouts.
            payout_amt = row_net_explicit if row_net_explicit is not None else amount
            is_payout_reversal = (raw_type or "").strip().lower() in {
                "payout_failure",
                "payout_cancellation",
                "payout_cancel",
            }
            if spec.payout_amount_negated:
                payout_val = -payout_amt
            else:
                payout_val = -abs(payout_amt) if is_payout_reversal else abs(payout_amt)
            payout_row_net = (payout_row_net or ZERO) + payout_val
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "payout",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=abs(amount),
                    fee_amount=abs(row_fee),
                    net_amount=payout_val,
                    currency=currency,
                )
            )
            continue

        tx_count += 1
        inline_fee = abs(row_fee)

        if kind is SettlementRowKind.SALE:
            sale_gross = abs(amount)
            gross_sales += sale_gross
            fees += inline_fee
            computed_net = sale_gross - inline_fee
            if row_net_explicit is not None:
                has_any_explicit_net = True
                summed_row_nets += row_net_explicit
                row_net_out = row_net_explicit
            else:
                row_net_out = computed_net
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "sale",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=sale_gross,
                    fee_amount=inline_fee,
                    net_amount=row_net_out,
                    currency=currency,
                )
            )
        elif kind is SettlementRowKind.REFUND:
            refund_gross = abs(amount)
            refunds += refund_gross
            # Providers with net_equals_gross_minus_fee may return a negative fee on a
            # refund (fee rebate) or 0. Keep fees exact: positive fee adds cost, negative
            # fee reduces it when rebated.
            if spec.net_equals_gross_minus_fee and row_fee < ZERO:
                fees += row_fee
                row_fee_out = row_fee
                computed_net = -refund_gross - row_fee
            else:
                fees += inline_fee
                row_fee_out = inline_fee
                computed_net = -refund_gross - inline_fee
            if row_net_explicit is not None:
                has_any_explicit_net = True
                summed_row_nets += row_net_explicit
                row_net_out = row_net_explicit
            else:
                row_net_out = computed_net
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "refund",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=refund_gross,
                    fee_amount=row_fee_out,
                    net_amount=row_net_out,
                    currency=currency,
                )
            )
        else:
            # Standalone fee row.
            fee_amt = _standalone_fee_amount(spec, amount, row_fee, row_net_explicit)
            fees += fee_amt
            if row_net_explicit is not None:
                has_any_explicit_net = True
                summed_row_nets += row_net_explicit
                row_net_out = row_net_explicit
            else:
                row_net_out = -fee_amt
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "fee",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=ZERO,
                    fee_amount=fee_amt,
                    net_amount=row_net_out,
                    currency=currency,
                )
            )

    if tx_count == 0:
        raise UnsupportedSettlementFormatError(
            f"fant ingen transaksjonslinjer i {provider.label}-filen"
        )

    if rounded_count > 0:
        warnings.append(
            f"{rounded_count} beløp i filen hadde mer enn to desimaler og ble avrundet "
            "til hele øre."
        )

    if fees < ZERO:
        warnings.append(
            f"Sum gebyrer ble negativ ({fees} kr) etter gebyrrefusjoner; kontroller oppgjøret."
        )

    settlement_date = max(payout_dates) if payout_dates else (max(all_dates) if all_dates else None)
    if settlement_date is None:
        raise UnsupportedSettlementFormatError(
            f"fant ingen gyldig oppgjørsdato i {provider.label}-filen"
        )

    expected_net = gross_sales - refunds - fees
    reported_net: Decimal | None = None
    if payout_row_net is not None:
        reported_net = payout_row_net
    elif has_net_col and has_any_explicit_net:
        reported_net = summed_row_nets

    discrepancy = ZERO
    if reported_net is not None and reported_net != expected_net:
        discrepancy = reported_net - expected_net
        warnings.append(
            f"Avvik i oppgjørsfilen: beregnet netto (salg {gross_sales} - refusjoner {refunds} - "
            f"gebyrer {fees} = {expected_net} kr) avviker fra oppgitt netto i filen "
            f"({reported_net} kr) med {discrepancy} kr. Kontroller tallene før bokføring."
        )

    if not settlement_ref:
        safe_name = "".join(ch for ch in (filename or "") if ord(ch) >= 0x20 and ord(ch) != 0x7F)
        base_name = safe_name.replace("\\", "/").rsplit("/", 1)[-1]
        stem = base_name.rsplit(".", 1)[0].strip()
        settlement_ref = stem or f"{provider.value}-{settlement_date.isoformat()}"
    settlement_ref = settlement_ref[:35]

    return ParsedSettlement(
        provider=provider,
        settlement_reference=settlement_ref,
        settlement_date=settlement_date,
        currency="NOK",
        gross_sales=gross_sales,
        refunds=refunds,
        fees=fees,
        net_payout=expected_net,
        reported_net_payout=reported_net,
        discrepancy=discrepancy,
        transaction_count=tx_count,
        rows=tuple(parsed_rows),
        warnings=tuple(warnings),
    )


def parse_settlement_csv(
    content: bytes | str,
    *,
    provider: ProviderChoice = "auto",
    filename: str | None = None,
) -> ParsedSettlement:
    """Parse a Vipps, Stripe, Klarna, Zettle, SumUp, or Shopify Payments settlement CSV."""
    text = _decode_csv(content)
    delimiter = _detect_delimiter(text)

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header_row: list[str] | None = None
    header_line_no = 0
    try:
        for line_no, raw in enumerate(reader, start=1):
            if any(cell.strip() for cell in raw):
                header_row = raw
                header_line_no = line_no
                break
        if not header_row or len(header_row) < 2:
            raise UnsupportedSettlementFormatError("CSV-filen mangler gyldig kolonneoverskrift")

        normalised_headers = [_normalise_header(col) for col in header_row]
        header_set = {h for h in normalised_headers if h}

        raw_rows: list[tuple[int, dict[str, str]]] = []
        for offset, raw in enumerate(reader, start=header_line_no + 1):
            if not any(cell.strip() for cell in raw):
                continue
            if len(raw_rows) >= MAX_SETTLEMENT_ROWS:
                raise InvalidOppgjorError(
                    f"Filen har flere enn {MAX_SETTLEMENT_ROWS} rader, "
                    "som overstiger maksgrensen per import"
                )
            mapped: dict[str, str] = {}
            for idx, key in enumerate(normalised_headers):
                if not key:
                    continue
                value = raw[idx] if idx < len(raw) else ""
                # Keep first non-empty occurrence if duplicate normalized headers exist.
                if key not in mapped or not mapped[key].strip():
                    mapped[key] = value
            raw_rows.append((offset, mapped))
    except csv.Error as error:
        raise UnsupportedSettlementFormatError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error

    if not raw_rows:
        raise UnsupportedSettlementFormatError("CSV-filen inneholder ingen datarader")

    if provider == "auto":
        resolved_provider = detect_provider(header_set, [row for _, row in raw_rows[:25]])
    else:
        try:
            resolved_provider = PaymentProvider(provider)
        except ValueError as error:
            raise UnsupportedSettlementFormatError(
                f"ukjent betalingsleverandør: {provider!r}"
            ) from error

    return _parse_provider_rows(resolved_provider, raw_rows, header_set, filename)
