/**
 * Draft-line state mapping and payload conversion for travel claims on `/reise/`.
 *
 * Extracted from `reise.astro` so reload formatting (Norwegian decimals /
 * exchange rates) and payload validation live in a focused, unit-testable module.
 */

import { normaliseAmount } from './amount';
import type { TravelClaimItem, TravelDiettType, TravelItemKind } from './api';
import type { TravelClaimItemFx, TravelClaimItemFxPayload } from './api_reise_utland';
import { formatDecimalInput, formatExchangeRateValue } from './format';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

export interface DraftLineState {
  item_kind: TravelItemKind;
  occurred_on: string;
  description: string;
  from_place: string;
  to_place: string;
  vehicle_reg: string;
  km: string;
  passengers: number;
  trailer: boolean;
  off_road: boolean;
  diett_type: TravelDiettType;
  country_code: string;
  quantity: number;
  breakfast_covered: boolean;
  lunch_covered: boolean;
  dinner_covered: boolean;
  gross_amount: string;
  currency: string;
  foreign_amount: string;
  exchange_rate: string;
  tax_code: string;
  account_number: string;
}

/** Map a saved claim item into localized editor input state (Norwegian decimal comma in nb). */
export function claimItemToDraftLine(item: TravelClaimItem): DraftLineState {
  const fx = item as unknown as TravelClaimItemFx;
  return {
    item_kind: item.item_kind,
    occurred_on: item.occurred_on,
    description: item.description,
    from_place: item.from_place ?? '',
    to_place: item.to_place ?? '',
    vehicle_reg: item.vehicle_reg ?? '',
    km: item.km ? formatDecimalInput(item.km) : '',
    passengers: item.passengers,
    trailer: item.trailer,
    off_road: item.off_road,
    diett_type: item.diett_type ?? 'over_hotell',
    country_code: fx.country_code ?? '',
    quantity: item.quantity,
    breakfast_covered: item.breakfast_covered,
    lunch_covered: item.lunch_covered,
    dinner_covered: item.dinner_covered,
    gross_amount: item.gross_amount
      ? formatDecimalInput(item.gross_amount, { minFractionDigitsIfNonInteger: 2 })
      : '',
    currency: fx.currency ?? 'NOK',
    foreign_amount: fx.foreign_amount
      ? formatDecimalInput(fx.foreign_amount, { minFractionDigitsIfNonInteger: 2 })
      : '',
    exchange_rate: fx.exchange_rate ? formatExchangeRateValue(fx.exchange_rate) : '',
    tax_code: item.tax_code ?? '0',
    account_number: item.account_number,
  };
}

/** Validate and convert one editor draft line into the travel claim API payload. */
export function draftLineToPayload(line: DraftLineState): TravelClaimItemFxPayload {
  if (line.item_kind === 'kjoring') {
    const km = normaliseAmount(line.km, 2);
    if (km === null || Number(km) <= 0) {
      throw new Error(
        t(
          'Oppgi et gyldig antall kilometer over 0 på kjørelinjen.',
          'Enter a valid number of kilometres greater than 0 on the mileage line.',
        ),
      );
    }
    return {
      item_kind: 'kjoring',
      occurred_on: line.occurred_on,
      description: line.description.trim(),
      from_place: line.from_place.trim() || null,
      to_place: line.to_place.trim() || null,
      vehicle_reg: line.vehicle_reg.trim() || null,
      km,
      passengers: line.passengers,
      trailer: line.trailer,
      off_road: line.off_road,
    };
  }
  if (line.item_kind === 'diett') {
    return {
      item_kind: 'diett',
      occurred_on: line.occurred_on,
      description: line.description.trim(),
      diett_type: line.diett_type,
      country_code: line.country_code || null,
      quantity: line.quantity,
      breakfast_covered: line.breakfast_covered,
      lunch_covered: line.lunch_covered,
      dinner_covered: line.dinner_covered,
    };
  }
  if (line.item_kind === 'nattillegg') {
    return {
      item_kind: 'nattillegg',
      occurred_on: line.occurred_on,
      description: line.description.trim(),
      quantity: line.quantity,
    };
  }
  const cur = (line.currency || 'NOK').trim().toUpperCase();
  if (cur !== 'NOK') {
    const fxAmt = normaliseAmount(line.foreign_amount, 2);
    if (fxAmt === null || Number(fxAmt) <= 0) {
      throw new Error(
        t(
          `Oppgi et gyldig beløp over 0 i ${cur} på utleggslinjen.`,
          `Enter a valid amount greater than 0 in ${cur} on the expense line.`,
        ),
      );
    }
    const fxRateRaw = line.exchange_rate.trim();
    const fxRate = fxRateRaw
      ? parseNorwegianAmount(fxRateRaw, { decimals: 6, allowThousandsDot: false })
      : null;
    if (fxRateRaw && (fxRate === null || Number(fxRate) <= 0)) {
      throw new Error(
        t(
          'Oppgi en gyldig valutakurs over 0, eller la feltet stå tomt for Norges Bank.',
          'Enter a valid exchange rate above 0, or leave the field blank for Norges Bank.',
        ),
      );
    }
    const grossRaw = line.gross_amount.trim();
    const grossOverride = grossRaw ? normaliseAmount(grossRaw, 2) : null;
    return {
      item_kind: 'utlegg',
      occurred_on: line.occurred_on,
      description: line.description.trim(),
      currency: cur,
      foreign_amount: fxAmt,
      exchange_rate: fxRate,
      gross_amount: grossOverride,
      tax_code: '0',
      account_number: line.account_number,
    };
  }
  const gross = normaliseAmount(line.gross_amount, 2);
  if (gross === null || Number(gross) <= 0) {
    throw new Error(
      t(
        'Oppgi et gyldig beløp over 0 på utleggslinjen.',
        'Enter a valid amount greater than 0 on the expense line.',
      ),
    );
  }
  return {
    item_kind: 'utlegg',
    occurred_on: line.occurred_on,
    description: line.description.trim(),
    currency: 'NOK',
    gross_amount: gross,
    tax_code: line.tax_code,
    account_number: line.account_number,
  };
}
