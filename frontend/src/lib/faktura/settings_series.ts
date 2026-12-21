/**
 * Invoice number series settings controller for `/faktura/#nummerserie`.
 */
import {
  ApiError,
  getInvoiceNumberSeries,
  updateInvoiceNumberSeries,
  type InvoiceNumberFormat,
  type InvoiceYearSeparator,
} from '../api';
import { setStatus, show } from '../dom';
import {
  formatInvoicePreview,
  modeBounds,
  SEQUENTIAL_DIGIT_OPTIONS,
  validateSeriesInput,
  YEAR_DIGIT_OPTIONS,
} from '../faktura-series';
import { t } from '../i18n';
import { applySettingsSummaryBadge, invoiceSeriesSummaryBadge } from '../invoice-settings-summary';
import type { FakturaContext } from './state';

export function paintSettingsSummarySeries(ctx: FakturaContext): void {
  applySettingsSummaryBadge(
    'settings-summary-series',
    invoiceSeriesSummaryBadge(ctx.state.currentSeries),
  );
  ctx.state.settingsKidController?.setNextDocumentNumber(
    ctx.state.currentSeries?.next_document_number ?? null,
  );
}

export function selectedSeriesFormat(ctx: FakturaContext): InvoiceNumberFormat {
  return ctx.dom.seriesFmtSeq.checked ? 'sequential' : 'year_sequence';
}

export function selectedSeriesSeparator(ctx: FakturaContext): InvoiceYearSeparator {
  return ctx.dom.seriesSeparatorSelect.value === '' ? '' : '-';
}

export function populateSeriesDigitsOptions(
  ctx: FakturaContext,
  fmt: InvoiceNumberFormat,
  year: number,
  sep: InvoiceYearSeparator,
  desiredDigits: number,
): void {
  const allowed = fmt === 'year_sequence' ? YEAR_DIGIT_OPTIONS : SEQUENTIAL_DIGIT_OPTIONS;
  ctx.dom.seriesDigitsSelect.replaceChildren();
  for (const count of allowed) {
    const opt = document.createElement('option');
    opt.value = String(count);
    if (fmt === 'sequential' && count === 1) {
      opt.textContent = t(
        'Ingen nullutfylling (1, 2, 3 …)',
        'No zero-padding (1, 2, 3 …)',
      );
    } else {
      const example = formatInvoicePreview(fmt, 1, year, { digits: count, separator: sep });
      opt.textContent = t(`${count} sifre (${example})`, `${count} digits (${example})`);
    }
    ctx.dom.seriesDigitsSelect.append(opt);
  }
  const valid = allowed.includes(desiredDigits as never)
    ? desiredDigits
    : fmt === 'year_sequence'
      ? 4
      : 1;
  ctx.dom.seriesDigitsSelect.value = String(valid);
}

export function syncSeparatorLabels(ctx: FakturaContext, year: number, digits: number): void {
  const hyphenOpt = ctx.dom.seriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value="-"]');
  const noneOpt = ctx.dom.seriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value=""]');
  if (hyphenOpt !== null) {
    const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '-' });
    hyphenOpt.textContent = t(`Bindestrek (${ex})`, `Hyphen (${ex})`);
  }
  if (noneOpt !== null) {
    const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '' });
    noneOpt.textContent = t(`Ingen skilletegn (${ex})`, `No separator (${ex})`);
  }
}

export function renderSeriesPreviewAndBounds(
  ctx: FakturaContext,
  syncControlsFromServer: boolean,
): void {
  if (ctx.state.currentSeries === null) {
    show(ctx.dom.seriesPreview, false);
    return;
  }
  const fmt = selectedSeriesFormat(ctx);
  const year = ctx.state.currentSeries.current_year;
  const bounds = modeBounds(ctx.state.currentSeries, fmt);

  if (syncControlsFromServer) {
    ctx.dom.seriesSeparatorSelect.value = ctx.state.currentSeries.year_separator === '' ? '' : '-';
    populateSeriesDigitsOptions(ctx, fmt, year, selectedSeriesSeparator(ctx), bounds.digits);
    ctx.dom.seriesNextInput.value = String(bounds.nextNumber);
  } else {
    const currentDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
    populateSeriesDigitsOptions(ctx, fmt, year, selectedSeriesSeparator(ctx), currentDigits);
  }

  const activeDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
  const activeSep = selectedSeriesSeparator(ctx);
  syncSeparatorLabels(
    ctx,
    year,
    fmt === 'year_sequence' ? activeDigits : ctx.state.currentSeries.year_digits,
  );

  ctx.dom.seriesExampleYear.textContent = formatInvoicePreview('year_sequence', 1, year, {
    digits: fmt === 'year_sequence' ? activeDigits : ctx.state.currentSeries.year_digits,
    separator: fmt === 'year_sequence' ? activeSep : ctx.state.currentSeries.year_separator,
  });
  const seqPreviewDigits =
    fmt === 'sequential' ? activeDigits : ctx.state.currentSeries.sequential_digits;
  ctx.dom.seriesExampleSeq.textContent =
    seqPreviewDigits > 1
      ? `${formatInvoicePreview('sequential', 1, year, { digits: seqPreviewDigits })}, ${formatInvoicePreview('sequential', 2, year, { digits: seqPreviewDigits })} …`
      : '1, 2, 3 …';

  show(ctx.dom.seriesSeparatorField, fmt === 'year_sequence');
  ctx.dom.seriesNextLabel.textContent =
    fmt === 'year_sequence'
      ? t(`Neste løpenummer i ${year}`, `Next sequence number in ${year}`)
      : t('Neste fakturanummer', 'Next invoice number');
  ctx.dom.seriesNextInput.min = String(bounds.minimumNextNumber);
  ctx.dom.seriesNextInput.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesFmtYear.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesFmtSeq.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesDigitsSelect.disabled = !ctx.state.mayWrite;
  ctx.dom.seriesSeparatorSelect.disabled = !ctx.state.mayWrite;
  show(ctx.dom.seriesActions, ctx.state.mayWrite);

  const formatOpts = { digits: activeDigits, separator: activeSep };
  const parsed = Number(ctx.dom.seriesNextInput.value.trim());
  const previewSeq =
    Number.isInteger(parsed) && parsed >= bounds.minimumNextNumber ? parsed : bounds.nextNumber;
  const formattedNext = formatInvoicePreview(fmt, previewSeq, year, formatOpts);
  ctx.dom.seriesPreviewNumber.textContent = formattedNext;
  const unchanged =
    fmt === ctx.state.currentSeries.number_format &&
    previewSeq === ctx.state.currentSeries.next_number &&
    activeDigits === ctx.state.currentSeries.sequence_digits &&
    (fmt === 'sequential' || activeSep === ctx.state.currentSeries.year_separator);
  ctx.dom.seriesPreviewKid.textContent = unchanged
    ? ctx.state.currentSeries.next_payment_reference
    : t('Beregnes ved lagring', 'Calculated on save');
  show(ctx.dom.seriesPreview, true);

  if (bounds.highestIssued !== null) {
    const highestText = formatInvoicePreview(fmt, bounds.highestIssued, year, formatOpts);
    ctx.dom.seriesNextHint.textContent =
      fmt === 'year_sequence'
        ? t(
            `Høyeste utstedte i ${year} er ${highestText}. Minste tillatte løpenummer er ${bounds.minimumNextNumber}.`,
            `Highest issued in ${year} is ${highestText}. Minimum allowed sequence number is ${bounds.minimumNextNumber}.`,
          )
        : t(
            `Høyeste utstedte nummer er ${highestText}. Minste tillatte nummer er ${bounds.minimumNextNumber}.`,
            `Highest issued number is ${highestText}. Minimum allowed number is ${bounds.minimumNextNumber}.`,
          );
  } else {
    ctx.dom.seriesNextHint.textContent =
      fmt === 'year_sequence'
        ? t(
            `Ingen dokumenter utstedt i ${year}-serien ennå. Minste tillatte løpenummer er ${bounds.minimumNextNumber}.`,
            `No documents issued in the ${year} series yet. Minimum allowed sequence number is ${bounds.minimumNextNumber}.`,
          )
        : t(
            `Ingen dokumenter utstedt i fortløpende serie ennå. Minste tillatte nummer er ${bounds.minimumNextNumber}.`,
            `No documents issued in the sequential series yet. Minimum allowed number is ${bounds.minimumNextNumber}.`,
          );
  }
}

export async function refreshNumberSeries(ctx: FakturaContext): Promise<void> {
  try {
    ctx.state.currentSeries = await getInvoiceNumberSeries(ctx.state.company.id);
    ctx.dom.seriesFmtYear.checked = ctx.state.currentSeries.number_format === 'year_sequence';
    ctx.dom.seriesFmtSeq.checked = ctx.state.currentSeries.number_format === 'sequential';
    renderSeriesPreviewAndBounds(ctx, true);
    paintSettingsSummarySeries(ctx);
  } catch {
    ctx.state.currentSeries = null;
    show(ctx.dom.seriesPreview, false);
    paintSettingsSummarySeries(ctx);
  }
}

export function bindSeriesEvents(ctx: FakturaContext): void {
  ctx.dom.seriesFmtYear.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, true);
  });

  ctx.dom.seriesFmtSeq.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, true);
  });

  ctx.dom.seriesDigitsSelect.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesSeparatorSelect.addEventListener('change', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesNextInput.addEventListener('input', () => {
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.state.mayWrite || ctx.state.currentSeries === null) return;
    setStatus(ctx.dom.seriesStatus, '');
    const fmt = selectedSeriesFormat(ctx);
    const bounds = modeBounds(ctx.state.currentSeries, fmt);
    const activeDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
    const activeSep = selectedSeriesSeparator(ctx);
    const checked = validateSeriesInput(
      ctx.dom.seriesNextInput.value,
      bounds.minimumNextNumber,
      fmt,
      ctx.state.currentSeries.current_year,
      { digits: activeDigits, separator: activeSep },
    );
    if (!checked.ok) {
      setStatus(ctx.dom.seriesStatus, checked.message);
      ctx.dom.seriesNextInput.focus();
      return;
    }
    const defaultLabel =
      ctx.dom.seriesSubmit.textContent ?? t('Lagre fakturanummerering', 'Save invoice numbering');
    ctx.dom.seriesSubmit.disabled = true;
    ctx.dom.seriesSubmit.textContent = t('Lagrer …', 'Saving …');
    const payload =
      fmt === 'year_sequence'
        ? {
            number_format: fmt,
            next_number: checked.value,
            sequence_digits: activeDigits,
            year_separator: activeSep,
          }
        : {
            number_format: fmt,
            next_number: checked.value,
            sequence_digits: activeDigits,
          };
    void updateInvoiceNumberSeries(ctx.state.company.id, payload)
      .then(async (updated) => {
        ctx.state.currentSeries = updated;
        ctx.dom.seriesFmtYear.checked = updated.number_format === 'year_sequence';
        ctx.dom.seriesFmtSeq.checked = updated.number_format === 'sequential';
        renderSeriesPreviewAndBounds(ctx, true);
        paintSettingsSummarySeries(ctx);
        await ctx.actions.refreshKidPreview();
        setStatus(
          ctx.dom.seriesStatus,
          t(
            `Fakturanummereringen er oppdatert. Neste dokument får nummer ${updated.next_document_number}.`,
            `Invoice numbering updated. The next document will be numbered ${updated.next_document_number}.`,
          ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.dom.seriesStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Kunne ikke oppdatere fakturanummereringen.',
                'Could not update invoice numbering.',
              ),
        );
      })
      .finally(() => {
        ctx.dom.seriesSubmit.textContent = defaultLabel;
        ctx.dom.seriesSubmit.disabled = false;
      });
  });
}
