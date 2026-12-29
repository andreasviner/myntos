/**
 * Shared DOM helpers + CSV payment-service settlement controller for `/oppgjor/`.
 *
 * Guards CSV parsing with a monotonic `RequestSequence` (invalidated on every
 * file or field edit) and guards voucher booking with an explicit in-flight
 * lock so stale previews or rapid double-clicks can never double-book.
 */

import { parseOreBigInt } from '../amount';
import {
  ApiError,
  type BookedOppgjorVoucher,
  type Company,
  type LedgerAccount,
  type OppgjorVoucherLine,
} from '../api';
import {
  bookPaymentSettlementExtended,
  parsePaymentSettlementExtended,
  type BookSettlementExtendedRequest,
  type ExtendedProviderChoice,
  type SettlementParsePreviewExtended,
} from '../api_valuta_oppgjor';
import { createRequestSequence } from '../async_guards';
import { clearStatus, el, setStatus, show, tableCell as makeCell } from '../dom';
import { fileSize, formatDecimalInput, isoDate, kroner, todayIso } from '../format';
import { availableSalesTaxCodes, bilagUrl, isVatActiveOn, ROW_KIND_LABELS } from '../oppgjor';

export function oppgjorErrMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function renderNoticeList(
  box: HTMLElement,
  heading: string,
  items: readonly string[],
): void {
  if (items.length === 0) {
    box.replaceChildren();
    show(box, false);
    return;
  }
  const title = document.createElement('strong');
  title.textContent = heading;
  const ul = document.createElement('ul');
  for (const item of items) {
    const li = document.createElement('li');
    li.textContent = item;
    ul.append(li);
  }
  box.replaceChildren(title, ul);
  show(box, true);
}

export function renderVoucherLines(tbody: HTMLElement, lines: readonly OppgjorVoucherLine[]): void {
  tbody.replaceChildren(
    ...lines.map((line) => {
      const tr = document.createElement('tr');
      const taxLabel =
        line.tax_code !== null
          ? line.tax_rate !== null
            ? `Kode ${line.tax_code} (${formatDecimalInput(line.tax_rate)} %)`
            : `Kode ${line.tax_code}`
          : '';
      tr.append(
        makeCell(`${line.account_number} ${line.account_description}`),
        makeCell(line.description),
        makeCell(taxLabel),
        makeCell(parseOreBigInt(line.debit) > 0n ? kroner(line.debit) : '', true),
        makeCell(parseOreBigInt(line.credit) > 0n ? kroner(line.credit) : '', true),
      );
      return tr;
    }),
  );
}

export function showOppgjorReceipt(
  boxId: string,
  titleId: string,
  metaId: string,
  linkId: string,
  booked: BookedOppgjorVoucher,
  headingPrefix: string,
): void {
  el(titleId).textContent = `${headingPrefix} bokført som bilag ${booked.voucher_no}`;
  el(metaId).textContent =
    `Dato ${isoDate(booked.settlement_date)} | Journal ${booked.journal_id} | Sum ${kroner(booked.total_debit)} (${booked.lines.length} linjer)`;
  el<HTMLAnchorElement>(linkId).href = bilagUrl(booked.voucher_no);
  const box = el(boxId);
  show(box, true);
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

export interface SettlementCsvDeps {
  getCompany: () => Company;
  getRevenueAccounts: () => LedgerAccount[];
  getFeeAccounts: () => Array<{ number: string; description: string }>;
  mayWrite: () => boolean;
}

export function createSettlementCsvController(deps: SettlementCsvDeps) {
  const settlementForm = el<HTMLFormElement>('#settlement-form');
  const settlementStatus = el<HTMLParagraphElement>('#settlement-status');
  const settlementDropzone = el<HTMLDivElement>('#settlement-dropzone');
  const settlementFileInput = el<HTMLInputElement>('#settlement-file');
  const settlementFileInfo = el<HTMLSpanElement>('#settlement-file-info');
  const settlementProviderSelect = el<HTMLSelectElement>('#settlement-provider');
  const settlementTaxSelect = el<HTMLSelectElement>('#settlement-tax-code');
  const settlementIncomeSelect = el<HTMLSelectElement>('#settlement-income-account');
  const settlementFeeSelect = el<HTMLSelectElement>('#settlement-fee-account');
  const settlementDescInput = el<HTMLInputElement>('#settlement-description');
  const settlementClearingCheck = el<HTMLInputElement>('#settlement-use-clearing');
  const btnParseSettlement = el<HTMLButtonElement>('#btn-parse-settlement');
  const btnResetSettlement = el<HTMLButtonElement>('#btn-reset-settlement');
  const settlementPreviewCard = el<HTMLDivElement>('#settlement-preview-card');
  const btnBookSettlement = el<HTMLButtonElement>('#btn-book-settlement');

  const parseSeq = createRequestSequence();
  let selectedFile: File | null = null;
  let lastParsedSettlement: SettlementParsePreviewExtended | null = null;
  let lastSettlementOptions: {
    incomeAccount: string | null;
    feeAccount: string;
    useClearing: boolean;
    description: string | null;
  } | null = null;
  let isBooking = false;

  function populateControls(): void {
    const company = deps.getCompany();
    // CSV settlement date comes from inside the uploaded file, so a recently
    // deregistered company (`vat_registered_until`) still needs VAT codes available
    // for historical pre-deregistration settlements while defaulting to today's status.
    const vatActiveToday = isVatActiveOn(company, todayIso());
    const mayHaveVatHistory = isVatActiveOn(company) || company.vat_registered_until !== null;
    const taxOptions = availableSalesTaxCodes(mayHaveVatHistory);
    settlementTaxSelect.replaceChildren(
      ...taxOptions.map((opt) => {
        const node = document.createElement('option');
        node.value = opt.code;
        node.textContent = opt.label;
        return node;
      }),
    );
    settlementTaxSelect.value = vatActiveToday ? '3' : '0';

    const autoOpt = document.createElement('option');
    autoOpt.value = '';
    autoOpt.textContent = 'Standard for mva-koden (3000 / 3100)';
    settlementIncomeSelect.replaceChildren(
      autoOpt,
      ...deps.getRevenueAccounts().map((acc) => {
        const node = document.createElement('option');
        node.value = acc.number;
        node.textContent = `${acc.number} ${acc.description}`;
        return node;
      }),
    );

    settlementFeeSelect.replaceChildren(
      ...deps.getFeeAccounts().map((acc) => {
        const node = document.createElement('option');
        node.value = acc.number;
        node.textContent = `${acc.number} ${acc.description}`;
        return node;
      }),
    );
    settlementFeeSelect.value = '7770';
  }

  function invalidatePreview(): void {
    parseSeq.invalidate();
    lastParsedSettlement = null;
    lastSettlementOptions = null;
    // Restore the parse button immediately so editing a field while a request is
    // in flight does not leave the button stuck disabled when the stale request finishes.
    btnParseSettlement.disabled = false;
    btnParseSettlement.textContent = 'Les fil og forhåndsvis';
    show(settlementPreviewCard, false);
    show(btnResetSettlement, selectedFile !== null);
  }

  function updateSelectedFile(file: File | null): void {
    selectedFile = file;
    if (file === null) {
      settlementFileInfo.textContent =
        'Støtter Vipps MobilePay, Stripe, Klarna, Zettle, SumUp og Shopify Payments (UTF-8 eller Windows-1252, komma eller semikolon, inntil 5 MB)';
    } else {
      settlementFileInfo.textContent = `Valgt fil: ${file.name} (${fileSize(file.size)})`;
    }
    invalidatePreview();
  }

  function renderPreview(result: SettlementParsePreviewExtended): void {
    const { parsed, preview } = result;
    el('#settlement-preview-title').textContent = `Forhåndsvisning: ${preview.description}`;
    el('#settlement-preview-meta').textContent =
      `Oppgjørsdato ${isoDate(parsed.settlement_date)} | Referanse ${parsed.settlement_reference || 'uten referanse'} | ${parsed.transaction_count} transaksjonsrader (${parsed.currency})`;
    el('#settlement-provider-badge').textContent = parsed.provider_label;

    el('#s-kpi-sales').textContent = kroner(parsed.gross_sales);
    el('#s-kpi-refunds').textContent = kroner(parsed.refunds);
    el('#s-kpi-fees').textContent = kroner(parsed.fees);
    el('#s-kpi-net').textContent = kroner(parsed.net_payout);

    const allWarnings = [...preview.warnings];
    if (parseOreBigInt(parsed.discrepancy) !== 0n) {
      allWarnings.unshift(
        `Avvik mellom beregnet netto utbetaling og rapportert beløp i filen: ${kroner(parsed.discrepancy)}. Kontroller filen før bokføring.`,
      );
    }
    renderNoticeList(el('#settlement-warnings'), 'Merknader fra innlesingen', allWarnings);

    const autoItems = preview.will_create_accounts.map(
      (num) => `Konto ${num} opprettes automatisk i kontoplanen ved bokføring.`,
    );
    renderNoticeList(el('#settlement-autocreate'), 'Kontoplan', autoItems);

    renderVoucherLines(el('#settlement-lines-body'), preview.lines);
    el('#settlement-sum-debit').textContent = kroner(preview.total_debit);
    el('#settlement-sum-credit').textContent = kroner(preview.total_credit);

    const csvBody = el('#settlement-csv-rows-body');
    el('#settlement-rows-summary').textContent =
      `Vis leste transaksjonslinjer fra CSV (${parsed.rows.length} rader)`;
    csvBody.replaceChildren(
      ...parsed.rows.map((row) => {
        const tr = document.createElement('tr');
        tr.append(
          makeCell(String(row.row_number), true),
          makeCell(row.row_date ? isoDate(row.row_date) : ''),
          makeCell(ROW_KIND_LABELS[row.kind] ?? row.raw_type),
          makeCell(row.reference || row.description),
          makeCell(kroner(row.gross_amount), true),
          makeCell(kroner(row.fee_amount), true),
          makeCell(kroner(row.net_amount), true),
        );
        return tr;
      }),
    );

    show(btnBookSettlement, deps.mayWrite());
    show(settlementPreviewCard, true);
    show(btnResetSettlement, true);
  }

  async function handleParse(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (isBooking) return;
    clearStatus(settlementStatus);
    show(el('#settlement-receipt'), false);

    if (selectedFile === null) {
      setStatus(
        settlementStatus,
        'Velg en CSV-fil fra Vipps, Stripe, Klarna, Zettle, SumUp eller Shopify Payments først.',
      );
      return;
    }

    const company = deps.getCompany();
    const provider = settlementProviderSelect.value as ExtendedProviderChoice;
    const taxCode = settlementTaxSelect.value || null;
    const incomeAccount = settlementIncomeSelect.value || null;
    const feeAccount = settlementFeeSelect.value || '7770';
    const useClearing = settlementClearingCheck.checked;
    const description = settlementDescInput.value.trim() || null;

    const ticket = parseSeq.next();
    lastParsedSettlement = null;
    lastSettlementOptions = null;
    show(settlementPreviewCard, false);
    btnParseSettlement.disabled = true;
    btnParseSettlement.textContent = 'Leser fil …';
    try {
      const result = await parsePaymentSettlementExtended(company.id, selectedFile, {
        provider,
        tax_code: taxCode,
        income_account: incomeAccount,
        fee_account: feeAccount,
        use_clearing_account: useClearing,
        description,
      });
      if (!parseSeq.isCurrent(ticket)) return;
      lastParsedSettlement = result;
      lastSettlementOptions = { incomeAccount, feeAccount, useClearing, description };
      renderPreview(result);
    } catch (error) {
      if (!parseSeq.isCurrent(ticket)) return;
      invalidatePreview();
      setStatus(settlementStatus, oppgjorErrMessage(error, 'Kunne ikke lese oppgjørsfilen.'));
    } finally {
      if (parseSeq.isCurrent(ticket)) {
        btnParseSettlement.disabled = false;
        btnParseSettlement.textContent = 'Les fil og forhåndsvis';
      }
    }
  }

  async function handleBook(): Promise<void> {
    if (isBooking) return;
    clearStatus(settlementStatus);
    if (!deps.mayWrite()) {
      setStatus(settlementStatus, 'Du har ikke tilgang til å bokføre bilag i dette selskapet.');
      return;
    }
    if (lastParsedSettlement === null || lastSettlementOptions === null) {
      setStatus(settlementStatus, 'Les og forhåndsvis en oppgjørsfil før du bokfører.');
      return;
    }

    const company = deps.getCompany();
    const { parsed, preview } = lastParsedSettlement;
    const payload: BookSettlementExtendedRequest = {
      provider: parsed.provider,
      settlement_reference: parsed.settlement_reference,
      settlement_date: parsed.settlement_date,
      gross_sales: parsed.gross_sales,
      refunds: parsed.refunds,
      fees: parsed.fees,
      tax_code: preview.tax_code,
      income_account: lastSettlementOptions.incomeAccount ?? preview.income_account,
      payout_account: preview.payout_account,
      fee_account: lastSettlementOptions.feeAccount,
      use_clearing_account: lastSettlementOptions.useClearing,
      description: lastSettlementOptions.description ?? preview.description,
    };

    isBooking = true;
    btnBookSettlement.disabled = true;
    btnBookSettlement.textContent = 'Bokfører …';
    try {
      const booked = await bookPaymentSettlementExtended(company.id, payload);
      showOppgjorReceipt(
        '#settlement-receipt',
        '#settlement-receipt-title',
        '#settlement-receipt-meta',
        '#settlement-receipt-link',
        booked,
        'Betalingsoppgjøret er',
      );
      settlementFileInput.value = '';
      updateSelectedFile(null);
    } catch (error) {
      setStatus(
        settlementStatus,
        oppgjorErrMessage(error, 'Kunne ikke bokføre betalingsoppgjøret.'),
      );
    } finally {
      isBooking = false;
      btnBookSettlement.disabled = false;
      btnBookSettlement.textContent = 'Bokfør oppgjør';
    }
  }

  function wire(): void {
    settlementFileInput.addEventListener('change', () => {
      updateSelectedFile(settlementFileInput.files?.[0] ?? null);
    });

    settlementDropzone.addEventListener('dragover', (event) => {
      event.preventDefault();
      settlementDropzone.classList.add('is-dragover');
    });
    settlementDropzone.addEventListener('dragleave', () => {
      settlementDropzone.classList.remove('is-dragover');
    });
    settlementDropzone.addEventListener('drop', (event) => {
      event.preventDefault();
      settlementDropzone.classList.remove('is-dragover');
      const file = event.dataTransfer?.files?.[0] ?? null;
      if (file !== null) updateSelectedFile(file);
    });

    for (const ctrl of [
      settlementProviderSelect,
      settlementTaxSelect,
      settlementIncomeSelect,
      settlementFeeSelect,
      settlementDescInput,
      settlementClearingCheck,
    ]) {
      ctrl.addEventListener('change', invalidatePreview);
    }
    settlementDescInput.addEventListener('input', invalidatePreview);

    settlementForm.addEventListener('submit', (event) => {
      void handleParse(event);
    });
    btnBookSettlement.addEventListener('click', () => {
      void handleBook();
    });
    btnResetSettlement.addEventListener('click', () => {
      settlementFileInput.value = '';
      settlementDescInput.value = '';
      settlementClearingCheck.checked = false;
      clearStatus(settlementStatus);
      updateSelectedFile(null);
    });
    el('#settlement-receipt-close').addEventListener('click', () => {
      show(el('#settlement-receipt'), false);
    });
  }

  return { wire, populateControls };
}
