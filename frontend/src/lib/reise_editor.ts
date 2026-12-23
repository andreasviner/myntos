/**
 * Interactive draft-line DOM editor for travel claims and outlays on `/reise/`.
 *
 * Extracted from `src/pages/reise.astro` so:
 * 1. Typing a date into `<input type="date">` NEVER re-renders or destroys the
 *    input out from under the cursor.
 * 2. Outlay VAT codes (`tax_code`) are synchronized in-place only once a
 *    plausible 4-digit year ISO date is entered, and the user's preferred VAT
 *    code is preserved if an intermediate or pre-registration date briefly
 *    forces `0` before the user finishes editing the date.
 */

import type {
  Company,
  TravelDiettType,
  TravelItemKind,
  TravelRateScheme,
  TravelRatesResponse,
} from './api';
import { COMMON_TRAVEL_CURRENCIES, type ForeignDiettRate } from './api_reise_utland';
import { kroner, todayIso } from './format';
import { t } from './i18n';
import { isVatActiveOn } from './oppgjor';
import {
  OUTLAY_ACCOUNTS,
  allowedOutlayTaxCodes,
  itemKindLabel,
  type SplitEstimate,
} from './reise';
import type { DraftLineState } from './reise_draft';

const PLAUSIBLE_ISO_DATE_RE = /^(?:19|20|21)\d{2}-\d{2}-\d{2}$/;

/** True only for a complete, plausible ISO calendar date (not partial typing like "0002-04-15"). */
export function isPlausibleIsoDate(raw: string): boolean {
  return PLAUSIBLE_ISO_DATE_RE.test(raw.trim());
}

/**
 * Synchronize an outlay line's VAT `<select>` in place without rebuilding the
 * row DOM, preserving `preferredTaxCode` across temporary pre-registration dates.
 */
export function syncOutlayVatSelect(
  vatSelect: HTMLSelectElement,
  line: DraftLineState,
  company: Pick<Company, 'vat_registered' | 'vat_registered_from'>,
  preferredTaxCodeRef: { value: string },
): void {
  const isForeignCurrency = (line.currency || 'NOK') !== 'NOK';
  const effectiveDate = isPlausibleIsoDate(line.occurred_on) ? line.occurred_on : todayIso();
  const vatActive = isVatActiveOn(company, effectiveDate);
  const allowed = allowedOutlayTaxCodes(vatActive, isForeignCurrency);
  const allowedValues = new Set<string>(allowed.map((tc) => tc.code));

  vatSelect.replaceChildren(
    ...allowed.map((tc) => {
      const opt = document.createElement('option');
      opt.value = tc.code;
      opt.textContent = tc.label;
      return opt;
    }),
  );

  if (!vatActive || isForeignCurrency) {
    line.tax_code = '0';
  } else if (allowedValues.has(line.tax_code) && line.tax_code !== '0') {
    preferredTaxCodeRef.value = line.tax_code;
  } else if (allowedValues.has(preferredTaxCodeRef.value)) {
    line.tax_code = preferredTaxCodeRef.value;
  } else if (!allowedValues.has(line.tax_code)) {
    line.tax_code = '0';
  }

  vatSelect.value = line.tax_code;
  vatSelect.disabled = isForeignCurrency || !vatActive;
}

export function buildField(labelText: string, control: HTMLElement): HTMLLabelElement {
  const label = document.createElement('label');
  label.className = 'field';
  const span = document.createElement('span');
  span.textContent = labelText;
  label.append(span, control);
  return label;
}

export function buildCheck(
  labelText: string,
  checked: boolean,
  onChange: (val: boolean) => void,
): HTMLLabelElement {
  const label = document.createElement('label');
  label.className = 'check';
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.checked = checked;
  input.addEventListener('change', () => onChange(input.checked));
  const span = document.createElement('span');
  span.textContent = labelText;
  label.append(input, span);
  return label;
}

export interface RenderDraftLinesOptions {
  container: HTMLElement;
  draftLines: DraftLineState[];
  allowedKinds: TravelItemKind[];
  scheme: TravelRateScheme;
  rates: Omit<TravelRatesResponse, 'company_id' | 'is_enk'>;
  foreignDiettList: readonly ForeignDiettRate[];
  company: Pick<Company, 'vat_registered' | 'vat_registered_from'>;
  estimateDraftLine: (line: DraftLineState, scheme: TravelRateScheme) => SplitEstimate;
  onSummaryChange: () => void;
  onRerender: () => void;
}

export function renderReiseDraftLines(options: RenderDraftLinesOptions): void {
  const {
    container,
    draftLines,
    allowedKinds,
    scheme,
    rates,
    foreignDiettList,
    company,
    estimateDraftLine,
    onSummaryChange,
    onRerender,
  } = options;

  container.replaceChildren(
    ...draftLines.map((line, index) => {
      const row = document.createElement('div');
      row.className = 'line-row';

      const head = document.createElement('div');
      head.className = 'line-row-head';
      const heading = document.createElement('strong');
      heading.textContent = t(`Linje ${index + 1}`, `Line ${index + 1}`);
      const previewSpan = document.createElement('span');
      previewSpan.className = 'line-row-preview';

      const refreshPreview = (): void => {
        const split = estimateDraftLine(line, scheme);
        previewSpan.textContent =
          split.taxableOre > 0
            ? t(
                `Trekkfritt ${kroner(split.taxFree)} + trekkpliktig ${kroner(split.taxable)} = ${kroner(split.gross)}`,
                `Tax-free ${kroner(split.taxFree)} + taxable ${kroner(split.taxable)} = ${kroner(split.gross)}`,
              )
            : t(`Sum: ${kroner(split.gross)}`, `Total: ${kroner(split.gross)}`);
        onSummaryChange();
      };

      const removeBtn = document.createElement('button');
      removeBtn.type = 'button';
      removeBtn.className = 'btn btn-ghost btn-small';
      removeBtn.textContent = t('Fjern', 'Remove');
      removeBtn.disabled = draftLines.length <= 1;
      removeBtn.addEventListener('click', () => {
        draftLines.splice(index, 1);
        onRerender();
      });

      head.append(heading, previewSpan, removeBtn);

      const fields = document.createElement('div');
      fields.className = 'line-fields';

      const kindSelect = document.createElement('select');
      for (const kind of allowedKinds) {
        const opt = document.createElement('option');
        opt.value = kind;
        opt.textContent = itemKindLabel(kind);
        kindSelect.append(opt);
      }
      kindSelect.value = line.item_kind;
      kindSelect.addEventListener('change', () => {
        line.item_kind = kindSelect.value as TravelItemKind;
        onRerender();
      });

      const dateInput = document.createElement('input');
      dateInput.type = 'date';
      dateInput.value = line.occurred_on;

      let syncRowVat: (() => void) | null = null;
      dateInput.addEventListener('input', () => {
        line.occurred_on = dateInput.value;
        // Update VAT options in-place ONLY once a complete, plausible 4-digit
        // year is present; never rebuild the DOM while the user is typing.
        if (syncRowVat !== null && isPlausibleIsoDate(dateInput.value)) {
          syncRowVat();
        }
      });
      dateInput.addEventListener('change', () => {
        line.occurred_on = dateInput.value;
        if (syncRowVat !== null) {
          syncRowVat();
        }
      });

      fields.append(buildField(t('Linjetype', 'Line type'), kindSelect), buildField(t('Dato', 'Date'), dateInput));

      const checksWrap = document.createElement('div');
      checksWrap.className = 'line-checks';

      if (line.item_kind === 'kjoring') {
        const fromIn = document.createElement('input');
        fromIn.type = 'text';
        fromIn.value = line.from_place;
        fromIn.placeholder = 'Oslo kontor';
        fromIn.addEventListener('input', () => {
          line.from_place = fromIn.value;
        });

        const toIn = document.createElement('input');
        toIn.type = 'text';
        toIn.value = line.to_place;
        toIn.placeholder = 'Drammen kunde';
        toIn.addEventListener('input', () => {
          line.to_place = toIn.value;
        });

        const kmIn = document.createElement('input');
        kmIn.type = 'text';
        kmIn.inputMode = 'decimal';
        kmIn.value = line.km;
        kmIn.placeholder = '85';
        kmIn.addEventListener('input', () => {
          line.km = kmIn.value;
          refreshPreview();
        });

        const passIn = document.createElement('input');
        passIn.type = 'number';
        passIn.min = '0';
        passIn.max = '20';
        passIn.value = String(line.passengers);
        passIn.addEventListener('input', () => {
          line.passengers = Math.max(0, Number(passIn.value) || 0);
          refreshPreview();
        });

        const regIn = document.createElement('input');
        regIn.type = 'text';
        regIn.value = line.vehicle_reg;
        regIn.placeholder = 'EK12345';
        regIn.addEventListener('input', () => {
          line.vehicle_reg = regIn.value;
        });

        const descIn = document.createElement('input');
        descIn.type = 'text';
        descIn.value = line.description;
        descIn.placeholder = t('Formål / beskrivelse', 'Purpose / description');
        descIn.addEventListener('input', () => {
          line.description = descIn.value;
        });

        fields.append(
          buildField(t('Fra', 'From'), fromIn),
          buildField(t('Til', 'To'), toIn),
          buildField(t('Kilometer', 'Kilometres'), kmIn),
          buildField(t('Passasjerer', 'Passengers'), passIn),
          buildField(t('Reg.nr (valgfritt)', 'Reg. no. (optional)'), regIn),
          buildField(t('Beskrivelse', 'Description'), descIn),
        );

        checksWrap.append(
          buildCheck(t('Tilhenger / utstyr (+1,00 kr/km)', 'Trailer / equipment (+1.00 NOK/km)'), line.trailer, (v) => {
            line.trailer = v;
            refreshPreview();
          }),
          buildCheck(t('Skogs- / anleggsvei (+1,00 kr/km)', 'Forest / construction road (+1.00 NOK/km)'), line.off_road, (v) => {
            line.off_road = v;
            refreshPreview();
          }),
        );
      } else if (line.item_kind === 'diett') {
        const countrySelect = document.createElement('select');
        const domesticOpt = document.createElement('option');
        domesticOpt.value = '';
        domesticOpt.textContent = t('Innland (Norge)', 'Domestic (Norway)');
        countrySelect.append(domesticOpt);
        for (const f of foreignDiettList) {
          const opt = document.createElement('option');
          opt.value = f.code;
          opt.textContent = t(`${f.label} (${kroner(f.daily_rate)}/døgn)`, `${f.label} (${kroner(f.daily_rate)}/day)`);
          countrySelect.append(opt);
        }
        countrySelect.value = line.country_code;
        countrySelect.addEventListener('change', () => {
          line.country_code = countrySelect.value;
          refreshPreview();
        });

        const diettSelect = document.createElement('select');
        for (const d of rates.diett) {
          const opt = document.createElement('option');
          opt.value = d.code;
          opt.textContent = `${d.label} (${kroner(d.tax_free)})`;
          diettSelect.append(opt);
        }
        diettSelect.value = line.diett_type;
        diettSelect.addEventListener('change', () => {
          line.diett_type = diettSelect.value as TravelDiettType;
          refreshPreview();
        });

        const qtyIn = document.createElement('input');
        qtyIn.type = 'number';
        qtyIn.min = '1';
        qtyIn.max = '365';
        qtyIn.value = String(line.quantity);
        qtyIn.addEventListener('input', () => {
          line.quantity = Math.max(1, Number(qtyIn.value) || 1);
          refreshPreview();
        });

        const descIn = document.createElement('input');
        descIn.type = 'text';
        descIn.value = line.description;
        descIn.placeholder = t('Valgfri kommentar', 'Optional comment');
        descIn.addEventListener('input', () => {
          line.description = descIn.value;
        });

        fields.append(
          buildField(t('Reisemål / utenlandsdiett', 'Destination / foreign per diem'), countrySelect),
          buildField(t('Diettype', 'Per diem type'), diettSelect),
          buildField(t('Antall døgn/dager', 'Number of days'), qtyIn),
          buildField(t('Beskrivelse', 'Description'), descIn),
        );

        checksWrap.append(
          buildCheck(t('Frokost dekket (-20 %)', 'Breakfast covered (-20%)'), line.breakfast_covered, (v) => {
            line.breakfast_covered = v;
            refreshPreview();
          }),
          buildCheck(t('Lunsj dekket (-30 %)', 'Lunch covered (-30%)'), line.lunch_covered, (v) => {
            line.lunch_covered = v;
            refreshPreview();
          }),
          buildCheck(t('Middag dekket (-50 %)', 'Dinner covered (-50%)'), line.dinner_covered, (v) => {
            line.dinner_covered = v;
            refreshPreview();
          }),
        );
      } else if (line.item_kind === 'nattillegg') {
        const qtyIn = document.createElement('input');
        qtyIn.type = 'number';
        qtyIn.min = '1';
        qtyIn.max = '365';
        qtyIn.value = String(line.quantity);
        qtyIn.addEventListener('input', () => {
          line.quantity = Math.max(1, Number(qtyIn.value) || 1);
          refreshPreview();
        });

        const descIn = document.createElement('input');
        descIn.type = 'text';
        descIn.value = line.description;
        descIn.placeholder = t(
          'Overnatting privat eller uten kvittering',
          'Private overnight stay or without receipt',
        );
        descIn.addEventListener('input', () => {
          line.description = descIn.value;
        });

        fields.append(
          buildField(t('Antall netter (452 kr/natt)', 'Number of nights (452 NOK/night)'), qtyIn),
          buildField(t('Beskrivelse', 'Description'), descIn),
        );
      } else {
        // Outlay with receipt (NOK or foreign currency)
        const descIn = document.createElement('input');
        descIn.type = 'text';
        descIn.value = line.description;
        descIn.placeholder = t(
          'Flybillett, hotell, parkering eller servering',
          'Flight ticket, hotel, parking, or meal',
        );
        descIn.addEventListener('input', () => {
          line.description = descIn.value;
        });

        const currencySelect = document.createElement('select');
        for (const cur of COMMON_TRAVEL_CURRENCIES) {
          const opt = document.createElement('option');
          opt.value = cur;
          opt.textContent = cur;
          currencySelect.append(opt);
        }
        currencySelect.value = line.currency || 'NOK';
        currencySelect.addEventListener('change', () => {
          line.currency = currencySelect.value;
          if (line.currency !== 'NOK') {
            line.tax_code = '0';
          } else {
            line.foreign_amount = '';
            line.exchange_rate = '';
          }
          onRerender();
        });

        const isForeignCurrency = (line.currency || 'NOK') !== 'NOK';

        const grossIn = document.createElement('input');
        grossIn.type = 'text';
        grossIn.inputMode = 'decimal';
        grossIn.value = line.gross_amount;
        grossIn.placeholder = isForeignCurrency
          ? t('Beregnes automatisk', 'Calculated automatically')
          : '1 250,00';
        grossIn.addEventListener('input', () => {
          line.gross_amount = grossIn.value;
          refreshPreview();
        });

        const accSelect = document.createElement('select');
        for (const acc of OUTLAY_ACCOUNTS) {
          const opt = document.createElement('option');
          opt.value = acc.number;
          opt.textContent = `${acc.number} ${acc.description}`;
          accSelect.append(opt);
        }
        accSelect.value = line.account_number;
        accSelect.addEventListener('change', () => {
          line.account_number = accSelect.value;
        });

        const vatSelect = document.createElement('select');
        vatSelect.dataset.role = 'outlay-vat-code';
        const preferredTaxCodeRef = { value: line.tax_code || '0' };
        syncRowVat = () => syncOutlayVatSelect(vatSelect, line, company, preferredTaxCodeRef);
        syncRowVat();
        vatSelect.addEventListener('change', () => {
          line.tax_code = vatSelect.value;
          preferredTaxCodeRef.value = vatSelect.value;
        });

        fields.append(buildField(t('Beskrivelse', 'Description'), descIn), buildField(t('Valuta', 'Currency'), currencySelect));

        if (isForeignCurrency) {
          const fxAmtIn = document.createElement('input');
          fxAmtIn.type = 'text';
          fxAmtIn.inputMode = 'decimal';
          fxAmtIn.value = line.foreign_amount;
          fxAmtIn.placeholder = t(`Beløp i ${line.currency}`, `Amount in ${line.currency}`);
          fxAmtIn.addEventListener('input', () => {
            line.foreign_amount = fxAmtIn.value;
            refreshPreview();
          });

          const fxRateIn = document.createElement('input');
          fxRateIn.type = 'text';
          fxRateIn.inputMode = 'decimal';
          fxRateIn.value = line.exchange_rate;
          fxRateIn.placeholder = t('Valgfri (henter Norges Bank)', 'Optional (fetches Norges Bank)');
          fxRateIn.addEventListener('input', () => {
            line.exchange_rate = fxRateIn.value;
            refreshPreview();
          });

          fields.append(
            buildField(t(`Beløp (${line.currency})`, `Amount (${line.currency})`), fxAmtIn),
            buildField(t('Valutakurs (valgfri)', 'Exchange rate (optional)'), fxRateIn),
            buildField(t('NOK (valgfri overstyring)', 'NOK (optional override)'), grossIn),
          );
        } else {
          fields.append(buildField(t('Bruttobeløp (kr)', 'Gross amount (NOK)'), grossIn));
        }

        fields.append(buildField(t('Konto', 'Account'), accSelect), buildField(t('Mva-kode', 'VAT code'), vatSelect));
      }

      row.append(head, fields);
      if (checksWrap.childElementCount > 0) {
        row.append(checksWrap);
      }
      refreshPreview();
      return row;
    }),
  );
  onSummaryChange();
}
