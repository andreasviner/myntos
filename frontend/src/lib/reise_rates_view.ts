/**
 * Rates overview table, live comparison calculator, and provisional foreign-rate
 * banner rendering extracted from `reise.astro`.
 */

import type { TravelDiettType, TravelRateScheme, TravelRatesResponse } from './api';
import { normaliseAmount } from './amount';
import { el, show } from './dom';
import { kroner } from './format';
import { isEnglish, t } from './i18n';
import {
  estimateDiett,
  estimateKjoring,
  estimateNattillegg,
  foreignRatesProvisionalMessage,
  statensSchemeOptionLabel,
  sumSplits,
  type SplitEstimate,
} from './reise';

function cell(text: string, numeric = false): HTMLTableCellElement {
  const td = document.createElement('td');
  td.textContent = text;
  if (numeric) td.className = 'num';
  return td;
}

function fmtRate(raw: string): string {
  return isEnglish() ? raw.replace(',', '.') : raw.replace('.', ',');
}

export function renderRatesSectionIntoDom(
  r: Omit<TravelRatesResponse, 'company_id' | 'is_enk'>,
  foreignProvisional: boolean,
  foreignYear: number,
): void {
  el('#rates-year-badge').textContent = r.provisional
    ? t(`${r.year} (foreløpige satser)`, `${r.year} (provisional rates)`)
    : t(`Bekreftede satser for ${r.year}`, `Confirmed rates for ${r.year}`);
  show(el('#rates-provisional'), r.provisional);

  const foreignBanner = el<HTMLParagraphElement>('#foreign-rates-provisional');
  foreignBanner.textContent = foreignProvisional ? foreignRatesProvisionalMessage(foreignYear) : '';
  show(foreignBanner, foreignProvisional);

  const statensOpt = document.querySelector<HTMLOptionElement>(
    '#r-rate-scheme option[value="statens_sats"]',
  );
  if (statensOpt) {
    statensOpt.textContent = statensSchemeOptionLabel(r.km_statens);
  }

  const tbody = el<HTMLTableSectionElement>('#rates-table-body');
  const kmUnit = isEnglish() ? 'NOK/km' : 'kr/km';
  const rows: Array<[string, string, string, string]> = [
    [
      t('Kilometergodtgjørelse privat bil (inkl. elbil)', 'Mileage allowance, private car (incl. EV)'),
      `${fmtRate(r.km_tax_free)} ${kmUnit}`,
      `${fmtRate(r.km_statens)} ${kmUnit}`,
      `${fmtRate(r.km_excess)} ${kmUnit}`,
    ],
    [
      t(
        'Tillegg: passasjer, tilhenger/utstyr, skogs-/anleggsvei',
        'Supplements: passenger, trailer/equipment, forest/site road',
      ),
      t(
        `+${fmtRate(r.km_passenger_supplement)} kr/km per tillegg`,
        `+NOK ${fmtRate(r.km_passenger_supplement)}/km per supplement`,
      ),
      t(
        `+${fmtRate(r.km_passenger_supplement)} kr/km per tillegg`,
        `+NOK ${fmtRate(r.km_passenger_supplement)}/km per supplement`,
      ),
      isEnglish() ? '0.00 NOK/km' : '0,00 kr/km',
    ],
    [
      t('Ulegitimert nattillegg (innland)', 'Unsubstantiated overnight allowance (domestic)'),
      kroner(r.nattillegg_ulegitimert),
      kroner(r.nattillegg_ulegitimert),
      kroner('0.00'),
    ],
    ...r.diett.map((d): [string, string, string, string] => [
      `${t('Diett', 'Per diem')}: ${d.label}`,
      kroner(d.tax_free),
      kroner(d.statens),
      kroner(d.excess),
    ]),
    [
      t('Måltidstrekk (prosent av diettsats)', 'Meal deduction (% of per diem rate)'),
      t('Frokost -20 %, lunsj -30 %, middag -50 %', 'Breakfast -20%, lunch -30%, dinner -50%'),
      t('Frokost -20 %, lunsj -30 %, middag -50 %', 'Breakfast -20%, lunch -30%, dinner -50%'),
      t('Trekkes før fordeling', 'Deducted before split'),
    ],
    [
      t('ENK kjørebok (konto 7080 / 2060)', 'ENK mileage log (account 7080 / 2060)'),
      t(
        `${fmtRate(r.km_tax_free)} kr/km (under 6 000 km/år)`,
        `NOK ${fmtRate(r.km_tax_free)}/km (under 6,000 km/year)`,
      ),
      t('Ikke tillatt for ENK', 'Not allowed for ENK'),
      isEnglish() ? '0.00 NOK/km' : '0,00 kr/km',
    ],
  ];

  tbody.replaceChildren(
    ...rows.map(([label, taxFree, statens, excess]) => {
      const tr = document.createElement('tr');
      tr.append(cell(label), cell(taxFree, true), cell(statens, true), cell(excess, true));
      return tr;
    }),
  );
}

export function renderRatesCalculatorIntoDom(
  r: Omit<TravelRatesResponse, 'company_id' | 'is_enk'>,
): void {
  const kmRaw = normaliseAmount(el<HTMLInputElement>('#calc-km').value, 2) ?? '0';
  const passengers = Math.max(0, Number(el<HTMLInputElement>('#calc-passengers').value) || 0);
  const trailer = el<HTMLInputElement>('#calc-trailer').checked;
  const offRoad = el<HTMLInputElement>('#calc-offroad').checked;
  const diettCode = el<HTMLSelectElement>('#calc-diett-type').value as TravelDiettType | '';
  const diettQty = Math.max(1, Number(el<HTMLInputElement>('#calc-diett-qty').value) || 1);
  const nights = Math.max(0, Number(el<HTMLInputElement>('#calc-nights').value) || 0);
  const breakfast = el<HTMLInputElement>('#calc-breakfast').checked;
  const lunch = el<HTMLInputElement>('#calc-lunch').checked;
  const dinner = el<HTMLInputElement>('#calc-dinner').checked;

  const buildFor = (scheme: TravelRateScheme): SplitEstimate => {
    const parts: SplitEstimate[] = [
      estimateKjoring({ km: kmRaw, scheme, passengers, trailer, offRoad }, r),
    ];
    if (diettCode) {
      parts.push(
        estimateDiett(
          {
            diettType: diettCode,
            scheme,
            quantity: diettQty,
            breakfastCovered: breakfast,
            lunchCovered: lunch,
            dinnerCovered: dinner,
          },
          r,
        ),
      );
    }
    if (nights > 0) {
      parts.push(estimateNattillegg(nights, r));
    }
    return sumSplits(parts);
  };

  const skatteetaten = buildFor('skatteetaten_trekkfri');
  const statens = buildFor('statens_sats');

  const tbody = el<HTMLTableSectionElement>('#calc-result-body');
  const tr1 = document.createElement('tr');
  tr1.append(
    cell(t('Skatteetatens trekkfrie sats', 'Skatteetaten tax-free rate')),
    cell(kroner(skatteetaten.taxFree), true),
    cell(kroner(skatteetaten.taxable), true),
    cell(kroner(skatteetaten.gross), true),
  );
  const tr2 = document.createElement('tr');
  tr2.append(
    cell(t('Statens reiseregulativ', 'Government travel rates')),
    cell(kroner(statens.taxFree), true),
    cell(kroner(statens.taxable), true),
    cell(kroner(statens.gross), true),
  );
  tbody.replaceChildren(tr1, tr2);
}
