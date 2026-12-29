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
import { createRequestSequence, type RequestSequence } from '../async_guards';
import { setStatus, show } from '../dom';
import {
  formatInvoicePreview,
  modeBounds,
  normalizeDocumentPrefix,
  SEQUENTIAL_DIGIT_OPTIONS,
  validateSeriesInput,
  validateSeriesPrefix,
  YEAR_DIGIT_OPTIONS,
} from '../faktura-series';
import { t } from '../i18n';
import { applySettingsSummaryBadge, invoiceSeriesSummaryBadge } from '../invoice-settings-summary';
import { buildKidPreview, normalizeKidFormat } from '../kid';
import type { FakturaContext } from './state';

export function paintSettingsSummarySeries(ctx: FakturaContext): void {
  applySettingsSummaryBadge(
    'settings-summary-series',
    invoiceSeriesSummaryBadge(ctx.state.currentSeries),
  );
  ctx.state.settingsKidController?.setNextDocumentNumber(
    ctx.state.currentSeries?.next_document_number ?? null,
    ctx.state.currentSeries?.prefix ?? '',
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
  prefix = '',
): void {
  const allowed = fmt === 'year_sequence' ? YEAR_DIGIT_OPTIONS : SEQUENTIAL_DIGIT_OPTIONS;
  ctx.dom.seriesDigitsSelect.replaceChildren();
  for (const count of allowed) {
    const opt = document.createElement('option');
    opt.value = String(count);
    if (fmt === 'sequential' && count === 1) {
      opt.textContent =
        prefix !== ''
          ? t(
              `Ingen nullutfylling (${prefix}1, ${prefix}2, ${prefix}3 …)`,
              `No zero-padding (${prefix}1, ${prefix}2, ${prefix}3 …)`,
            )
          : t('Ingen nullutfylling (1, 2, 3 …)', 'No zero-padding (1, 2, 3 …)');
    } else {
      const example = formatInvoicePreview(fmt, 1, year, { digits: count, separator: sep, prefix });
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

export function syncSeparatorLabels(
  ctx: FakturaContext,
  year: number,
  digits: number,
  prefix = '',
): void {
  const hyphenOpt = ctx.dom.seriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value="-"]');
  const noneOpt = ctx.dom.seriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value=""]');
  if (hyphenOpt !== null) {
    const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '-', prefix });
    hyphenOpt.textContent = t(`Bindestrek (${ex})`, `Hyphen (${ex})`);
  }
  if (noneOpt !== null) {
    const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '', prefix });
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
  const serverPrefix = normalizeDocumentPrefix(ctx.state.currentSeries.prefix);
  const canChangePrefix = ctx.state.currentSeries.can_change_prefix !== false;

  if (syncControlsFromServer) {
    ctx.dom.seriesPrefixInput.value = serverPrefix;
    ctx.dom.seriesSeparatorSelect.value = ctx.state.currentSeries.year_separator === '' ? '' : '-';
    populateSeriesDigitsOptions(
      ctx,
      fmt,
      year,
      selectedSeriesSeparator(ctx),
      bounds.digits,
      serverPrefix,
    );
    ctx.dom.seriesNextInput.value = String(bounds.nextNumber);
  } else {
    const currentDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
    const livePrefix = canChangePrefix
      ? normalizeDocumentPrefix(ctx.dom.seriesPrefixInput.value)
      : serverPrefix;
    populateSeriesDigitsOptions(
      ctx,
      fmt,
      year,
      selectedSeriesSeparator(ctx),
      currentDigits,
      livePrefix,
    );
  }

  const activePrefix = canChangePrefix
    ? normalizeDocumentPrefix(ctx.dom.seriesPrefixInput.value)
    : serverPrefix;
  const activeDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
  const activeSep = selectedSeriesSeparator(ctx);
  syncSeparatorLabels(
    ctx,
    year,
    fmt === 'year_sequence' ? activeDigits : ctx.state.currentSeries.year_digits,
    activePrefix,
  );

  ctx.dom.seriesExampleYear.textContent = formatInvoicePreview('year_sequence', 1, year, {
    digits: fmt === 'year_sequence' ? activeDigits : ctx.state.currentSeries.year_digits,
    separator: fmt === 'year_sequence' ? activeSep : ctx.state.currentSeries.year_separator,
    prefix: activePrefix,
  });
  const seqPreviewDigits =
    fmt === 'sequential' ? activeDigits : ctx.state.currentSeries.sequential_digits;
  ctx.dom.seriesExampleSeq.textContent =
    seqPreviewDigits > 1 || activePrefix !== ''
      ? `${formatInvoicePreview('sequential', 1, year, { digits: seqPreviewDigits, prefix: activePrefix })}, ${formatInvoicePreview('sequential', 2, year, { digits: seqPreviewDigits, prefix: activePrefix })} …`
      : '1, 2, 3 …';

  show(ctx.dom.seriesSeparatorField, fmt === 'year_sequence');
  ctx.dom.seriesNextLabel.textContent =
    fmt === 'year_sequence'
      ? t(`Neste løpenummer i ${year}`, `Next sequence number in ${year}`)
      : t('Neste fakturanummer', 'Next invoice number');
  ctx.dom.seriesNextInput.min = String(bounds.minimumNextNumber);
  ctx.dom.seriesPrefixInput.disabled = !ctx.state.mayWriteBooks || !canChangePrefix;
  ctx.dom.seriesPrefixHint.textContent = canChangePrefix
    ? t(
        '1–8 bokstaver eller tall, valgfritt bindestrek til slutt (f.eks. INV- eller FAK-). Kan ikke endres etter første utstedte faktura.',
        '1–8 letters or digits, optional trailing hyphen (e.g. INV- or FAK-). Locked once the first invoice is issued.',
      )
    : t(
        'Prefikset er låst fordi det allerede er utstedt minst ett dokument (bokføringsforskriften § 5-1-3).',
        'Prefix is locked because at least one document has already been issued (Bookkeeping Regulation § 5-1-3).',
      );
  ctx.dom.seriesNextInput.disabled = !ctx.state.mayWriteBooks;
  ctx.dom.seriesFmtYear.disabled = !ctx.state.mayWriteBooks;
  ctx.dom.seriesFmtSeq.disabled = !ctx.state.mayWriteBooks;
  ctx.dom.seriesDigitsSelect.disabled = !ctx.state.mayWriteBooks;
  ctx.dom.seriesSeparatorSelect.disabled = !ctx.state.mayWriteBooks;
  show(ctx.dom.seriesActions, ctx.state.mayWriteBooks);

  const formatOpts = { digits: activeDigits, separator: activeSep, prefix: activePrefix };
  const parsed = Number(ctx.dom.seriesNextInput.value.trim());
  const previewSeq =
    Number.isInteger(parsed) && parsed >= bounds.minimumNextNumber ? parsed : bounds.nextNumber;
  const formattedNext = formatInvoicePreview(fmt, previewSeq, year, formatOpts);
  ctx.dom.seriesPreviewNumber.textContent = formattedNext;
  const unchanged =
    fmt === ctx.state.currentSeries.number_format &&
    activePrefix === serverPrefix &&
    previewSeq === ctx.state.currentSeries.next_number &&
    activeDigits === ctx.state.currentSeries.sequence_digits &&
    (fmt === 'sequential' || activeSep === ctx.state.currentSeries.year_separator);
  const primaryAccount =
    ctx.state.company?.bank_accounts.find((konto) => konto.is_primary) ??
    ctx.state.company?.bank_accounts[0];
  const kidFormat = normalizeKidFormat(primaryAccount?.ocr_kid_format);
  ctx.dom.seriesPreviewKid.textContent = unchanged
    ? ctx.state.currentSeries.next_payment_reference
    : buildKidPreview(formattedNext, {
        format: kidFormat,
        length: primaryAccount?.ocr_kid_length ?? null,
        modulus: primaryAccount?.ocr_kid_modulus ?? 'mod10',
        prefix: activePrefix,
      });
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

const seriesRefreshSequences = new WeakMap<FakturaContext, RequestSequence>();

function seriesRefreshSequence(ctx: FakturaContext): RequestSequence {
  let seq = seriesRefreshSequences.get(ctx);
  if (seq === undefined) {
    seq = createRequestSequence();
    seriesRefreshSequences.set(ctx, seq);
  }
  return seq;
}

export async function refreshNumberSeries(ctx: FakturaContext): Promise<void> {
  const seq = seriesRefreshSequence(ctx);
  const ticket = seq.next();
  const companyId = ctx.state.company.id;
  try {
    const fetched = await getInvoiceNumberSeries(companyId);
    if (!seq.isCurrent(ticket) || ctx.state.company.id !== companyId) return;
    ctx.state.currentSeries = fetched;
    ctx.dom.seriesFmtYear.checked = ctx.state.currentSeries.number_format === 'year_sequence';
    ctx.dom.seriesFmtSeq.checked = ctx.state.currentSeries.number_format === 'sequential';
    renderSeriesPreviewAndBounds(ctx, true);
    paintSettingsSummarySeries(ctx);
  } catch {
    if (!seq.isCurrent(ticket) || ctx.state.company.id !== companyId) return;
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

  ctx.dom.seriesPrefixInput.addEventListener('input', () => {
    setStatus(ctx.dom.seriesStatus, '');
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesNextInput.addEventListener('input', () => {
    renderSeriesPreviewAndBounds(ctx, false);
  });

  ctx.dom.seriesForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.state.mayWriteBooks || ctx.state.currentSeries === null || ctx.dom.seriesSubmit.disabled) return;
    setStatus(ctx.dom.seriesStatus, '');
    const fmt = selectedSeriesFormat(ctx);
    const bounds = modeBounds(ctx.state.currentSeries, fmt);
    const activeDigits = Number(ctx.dom.seriesDigitsSelect.value) || bounds.digits;
    const activeSep = selectedSeriesSeparator(ctx);
    const canChangePrefix = ctx.state.currentSeries.can_change_prefix !== false;
    let validatedPrefix: string | undefined = undefined;
    if (canChangePrefix) {
      const checkedPrefix = validateSeriesPrefix(ctx.dom.seriesPrefixInput.value);
      if (!checkedPrefix.ok) {
        setStatus(ctx.dom.seriesStatus, checkedPrefix.message);
        ctx.dom.seriesPrefixInput.focus();
        return;
      }
      validatedPrefix = checkedPrefix.value;
    }
    const checked = validateSeriesInput(
      ctx.dom.seriesNextInput.value,
      bounds.minimumNextNumber,
      fmt,
      ctx.state.currentSeries.current_year,
      {
        digits: activeDigits,
        separator: activeSep,
        prefix: validatedPrefix ?? normalizeDocumentPrefix(ctx.state.currentSeries.prefix),
      },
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
            ...(validatedPrefix !== undefined ? { prefix: validatedPrefix } : {}),
          }
        : {
            number_format: fmt,
            next_number: checked.value,
            sequence_digits: activeDigits,
            ...(validatedPrefix !== undefined ? { prefix: validatedPrefix } : {}),
          };
    void updateInvoiceNumberSeries(ctx.state.company.id, payload)
      .then(async (updated) => {
        seriesRefreshSequence(ctx).invalidate();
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
