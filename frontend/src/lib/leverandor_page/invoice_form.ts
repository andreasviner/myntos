/**
 * Supplier invoice creation + attachment-retry state machine for
 * `/leverandorfaktura/`.
 *
 * Extracted from `src/pages/leverandorfaktura.astro` so that when saving
 * creates a supplier invoice (201) and a subsequent attachment upload is
 * refused, retrying NEVER POSTs a duplicate supplier invoice: the created
 * invoice ID is retained in form state, non-file inputs are locked, already
 * uploaded files are skipped, and retrying attaches only the remaining/replaced
 * files (or finishes cleanly if the user clears the file input).
 */

import {
  ApiError,
  attachSupplierInvoiceDocument,
  type SupplierInvoiceLinePayload,
} from '../api';
import {
  createSupplierInvoiceFx,
  type SupplierInvoiceFx,
  type CreateSupplierInvoiceFxPayload,
} from '../api_valuta_oppgjor';
import { refreshAfterWrite, refreshSafely } from '../async_guards';
import { clearStatus, el, setStatus } from '../dom';
import {
  confirmDuplicateSupplierInvoice,
  postWithDuplicateConfirm,
} from '../duplicate_supplier_confirm';
import { kroner } from '../format';
import { t } from '../i18n';
import {
  formatCurrencyAmount,
  formatExchangeRate,
  parsePositiveDecimalAmount,
} from '../leverandorfaktura';
import { readLineDimensionIds } from './dimensions';

export interface SupplierInvoiceCreateDeps {
  createInvoice: (
    companyId: number,
    payload: CreateSupplierInvoiceFxPayload,
  ) => Promise<SupplierInvoiceFx>;
  attachDocument: (companyId: number, invoiceId: number, file: File) => Promise<unknown>;
  confirmDuplicate?: (detailMessage: string) => Promise<boolean>;
}

const DEFAULT_DEPS: SupplierInvoiceCreateDeps = {
  createInvoice: createSupplierInvoiceFx,
  attachDocument: attachSupplierInvoiceDocument,
  confirmDuplicate: confirmDuplicateSupplierInvoice,
};

export interface SupplierFormSubmissionOutcome {
  status: 'completed' | 'attachment_failed' | 'create_failed' | 'cancelled';
  created: SupplierInvoiceFx | null;
  failedFileName?: string;
  errorMessage?: string;
}

/**
 * Pure-logic stateful submitter shared by the DOM controller and Vitest unit
 * tests. Guarantees `createInvoice` is called at most once per invoice even
 * when attachment uploads fail and the user retries one or more times.
 */
export class SupplierInvoiceSubmitter {
  private pendingInvoice: SupplierInvoiceFx | null = null;
  private uploadedFiles = new Set<File>();
  private inFlight = false;
  private readonly deps: SupplierInvoiceCreateDeps;

  constructor(deps: SupplierInvoiceCreateDeps = DEFAULT_DEPS) {
    this.deps = deps;
  }

  /** Currently created invoice awaiting attachment retry, or null for a fresh form. */
  get pending(): SupplierInvoiceFx | null {
    return this.pendingInvoice;
  }

  /** True while a create or attachment upload request is already running. */
  get busy(): boolean {
    return this.inFlight;
  }

  /** Reset retry state (called on form reset, close, or successful completion). */
  reset(): void {
    this.pendingInvoice = null;
    this.uploadedFiles.clear();
  }

  async submit(
    companyId: number,
    payload: CreateSupplierInvoiceFxPayload | null,
    files: readonly File[],
  ): Promise<SupplierFormSubmissionOutcome> {
    if (this.inFlight) {
      return { status: 'cancelled', created: this.pendingInvoice };
    }
    this.inFlight = true;
    try {
      let invoice = this.pendingInvoice;

      if (invoice === null) {
        if (payload === null) {
          return {
            status: 'create_failed',
            created: null,
            errorMessage: t(
              'Vi fikk ikke registrert leverandørfakturaen.',
              'Could not record the supplier invoice.',
            ),
          };
        }
        try {
          const result = await postWithDuplicateConfirm(
            (allowDuplicate) =>
              this.deps.createInvoice(
                companyId,
                allowDuplicate ? { ...payload, allow_duplicate: true } : payload,
              ),
            this.deps.confirmDuplicate ?? confirmDuplicateSupplierInvoice,
          );
          if (result.status === 'cancelled') {
            return { status: 'cancelled', created: null };
          }
          invoice = result.value;
          this.pendingInvoice = invoice;
          this.uploadedFiles.clear();
        } catch (error: unknown) {
          return {
            status: 'create_failed',
            created: null,
            errorMessage:
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke registrert leverandørfakturaen.',
                    'Could not record the supplier invoice.',
                  ),
          };
        }
      }

      for (const file of files) {
        if (this.uploadedFiles.has(file)) continue;
        try {
          await this.deps.attachDocument(companyId, invoice.id, file);
          this.uploadedFiles.add(file);
        } catch (error: unknown) {
          const reason =
            error instanceof ApiError
              ? error.message
              : t('Vedlegget ble avvist.', 'The attachment was rejected.');
          return {
            status: 'attachment_failed',
            created: invoice,
            failedFileName: file.name,
            errorMessage: reason,
          };
        }
      }

      const finished = invoice;
      this.reset();
      return { status: 'completed', created: finished };
    } finally {
      this.inFlight = false;
    }
  }
}

export function formatCreatedSupplierMessage(created: SupplierInvoiceFx): string {
  const fxNote =
    (created.currency || 'NOK').trim().toUpperCase() !== 'NOK'
      ? t(
          ` (${formatCurrencyAmount(created.gross_amount, created.currency)} = ${kroner(created.nok_gross_total)}, kurs ${formatExchangeRate(created.exchange_rate)})`,
          ` (${formatCurrencyAmount(created.gross_amount, created.currency)} = ${kroner(created.nok_gross_total)}, rate ${formatExchangeRate(created.exchange_rate)})`,
        )
      : '';
  return created.is_credit_note
    ? t(
        `Registrerte leverandørkreditnota nr. ${created.invoice_number}${fxNote} (bilag ${created.voucher_no}).`,
        `Recorded supplier credit note no. ${created.invoice_number}${fxNote} (voucher ${created.voucher_no}).`,
      )
    : t(
        `Registrerte leverandørfaktura nr. ${created.invoice_number}${fxNote} (bilag ${created.voucher_no}).`,
        `Recorded supplier invoice no. ${created.invoice_number}${fxNote} (voucher ${created.voucher_no}).`,
      );
}

export function formatAttachmentRetryMessage(
  created: SupplierInvoiceFx,
  failedFileName: string,
  reason: string,
): string {
  return created.is_credit_note
    ? t(
        `Leverandørkreditnota nr. ${created.invoice_number} er allerede registrert (bilag ${created.voucher_no}), men vedlegget «${failedFileName}» ble avvist: ${reason} Velg et annet vedlegg og prøv igjen, eller tøm filfeltet for å avslutte.`,
        `Supplier credit note no. ${created.invoice_number} is already recorded (voucher ${created.voucher_no}), but attachment "${failedFileName}" was rejected: ${reason} Choose another file and try again, or clear the file input to finish.`,
      )
    : t(
        `Leverandørfaktura nr. ${created.invoice_number} er allerede registrert (bilag ${created.voucher_no}), men vedlegget «${failedFileName}» ble avvist: ${reason} Velg et annet vedlegg og prøv igjen, eller tøm filfeltet for å avslutte.`,
        `Supplier invoice no. ${created.invoice_number} is already recorded (voucher ${created.voucher_no}), but attachment "${failedFileName}" was rejected: ${reason} Choose another file and try again, or clear the file input to finish.`,
      );
}

export interface SupplierInvoiceFormHost {
  getCompanyId: () => number;
  mayWrite?: () => boolean;
  form: HTMLFormElement;
  submitBtn: HTMLButtonElement;
  formStatus: HTMLParagraphElement;
  partySelect: HTMLSelectElement;
  linesContainer: HTMLDivElement;
  creditNoteCheck: HTMLInputElement;
  currencySelect: HTMLSelectElement;
  exchangeRateInput: HTMLInputElement;
  exchangeRateDateInput: HTMLInputElement;
  filesInput: HTMLInputElement;
  resetForm: () => void;
  refreshList: (throwOnError?: boolean) => Promise<void>;
}

export interface SupplierInvoiceFormController {
  resetPendingState: () => void;
  isAwaitingAttachmentRetry: () => boolean;
}

/**
 * Lock or unlock non-file controls (including the external `#is-credit-note`
 * checkbox in `.form-head-controls`) while a newly created supplier invoice is
 * waiting for its rejected attachment to be replaced or cleared.
 */
function setInvoiceFieldsLocked(
  form: HTMLFormElement,
  filesInput: HTMLInputElement,
  creditNoteCheck: HTMLInputElement,
  locked: boolean,
): void {
  const controls: Array<
    HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement | HTMLButtonElement
  > = [
    ...form.querySelectorAll<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement | HTMLButtonElement
    >('input, select, textarea, button'),
    creditNoteCheck,
  ];
  for (const control of controls) {
    if (
      control === filesInput ||
      control.id === 'submit-invoice-btn' ||
      control.id === 'close-form-btn'
    ) {
      continue;
    }
    if (locked) {
      if (!control.disabled) {
        control.dataset.lockedForAttachment = '1';
        control.disabled = true;
      }
    } else if (control.dataset.lockedForAttachment === '1') {
      delete control.dataset.lockedForAttachment;
      control.disabled = false;
    }
  }
}

export function bindSupplierInvoiceForm(host: SupplierInvoiceFormHost): SupplierInvoiceFormController {
  const submitter = new SupplierInvoiceSubmitter();

  const restoreNormalUi = (): void => {
    setInvoiceFieldsLocked(host.form, host.filesInput, host.creditNoteCheck, false);
    host.submitBtn.textContent = host.creditNoteCheck.checked
      ? t('Registrer kreditnota', 'Record credit note')
      : t('Registrer leverandørfaktura', 'Record supplier invoice');
  };

  const resetPendingState = (): void => {
    submitter.reset();
    restoreNormalUi();
  };

  const readPayload = (): CreateSupplierInvoiceFxPayload | null => {
    const partyRaw = host.partySelect.value;
    const invoiceNumber = el<HTMLInputElement>('#invoice-number').value.trim();
    const invoiceDate = el<HTMLInputElement>('#invoice-date').value;
    const dueDate = el<HTMLInputElement>('#due-date').value;
    if (!partyRaw) {
      setStatus(
        host.formStatus,
        t(
          'Velg en leverandør før du registrerer fakturaen.',
          'Select a supplier before recording the invoice.',
        ),
      );
      return null;
    }
    if (!invoiceNumber || !invoiceDate || !dueDate) {
      setStatus(
        host.formStatus,
        t(
          'Fyll ut fakturanummer, fakturadato og forfallsdato.',
          'Fill in invoice number, invoice date, and due date.',
        ),
      );
      return null;
    }

    const linePayloads: SupplierInvoiceLinePayload[] = [];
    for (const row of host.linesContainer.querySelectorAll<HTMLElement>('.line-row')) {
      const typeCode = row.querySelector<HTMLSelectElement>('.line-type')?.value ?? '';
      const taxCode = row.querySelector<HTMLSelectElement>('.line-tax')?.value || null;
      const rawAmount = parsePositiveDecimalAmount(
        row.querySelector<HTMLInputElement>('.line-amount')?.value ?? '',
        { decimals: 2 },
      );
      const lineDesc = row.querySelector<HTMLInputElement>('.line-desc')?.value.trim() || null;
      if (!typeCode || rawAmount === null) {
        setStatus(
          host.formStatus,
          t(
            'Hver linje må ha både kostnadskategori og et gyldig beløp over 0.',
            'Each line must have both an expense category and a valid amount greater than 0.',
          ),
        );
        return null;
      }
      const dimIds = readLineDimensionIds(row);
      linePayloads.push({
        type_code: typeCode,
        gross_amount: rawAmount,
        tax_code: taxCode,
        description: lineDesc,
        ...(dimIds.length > 0 ? { dimension_value_ids: dimIds } : {}),
      });
    }
    if (linePayloads.length === 0) {
      setStatus(
        host.formStatus,
        t('Legg til minst en kostnadslinje.', 'Add at least one expense line.'),
      );
      return null;
    }

    const currency = (host.currencySelect.value || 'NOK').toUpperCase();
    const exchangeRateRaw = host.exchangeRateInput.value.trim();
    let parsedExchangeRate: string | null = null;
    if (currency !== 'NOK' && exchangeRateRaw !== '') {
      parsedExchangeRate = parsePositiveDecimalAmount(exchangeRateRaw, {
        decimals: 8,
        allowThousandsDot: false,
      });
      if (parsedExchangeRate === null) {
        setStatus(
          host.formStatus,
          t(
            'Valutakurs må være et gyldig tall over 0 (for eksempel 11,4525).',
            'Exchange rate must be a valid number greater than 0 (for example 11.4525).',
          ),
        );
        return null;
      }
    }
    const exchangeRateDate = host.exchangeRateDateInput.value || null;

    return {
      party_id: Number(partyRaw),
      invoice_number: invoiceNumber,
      invoice_date: invoiceDate,
      due_date: dueDate,
      payment_reference: el<HTMLInputElement>('#payment-reference').value.trim() || null,
      supplier_bank_account: el<HTMLInputElement>('#supplier-bank-account').value.trim() || null,
      currency,
      exchange_rate: currency !== 'NOK' ? parsedExchangeRate : null,
      exchange_rate_date: currency !== 'NOK' ? exchangeRateDate : null,
      is_credit_note: host.creditNoteCheck.checked,
      description: el<HTMLInputElement>('#invoice-description').value.trim() || null,
      lines: linePayloads,
    };
  };

  host.form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (submitter.busy) return;
    if (host.mayWrite && !host.mayWrite()) return;
    clearStatus(host.formStatus);

    const isRetry = submitter.pending !== null;
    const payload = isRetry ? null : readPayload();
    if (!isRetry && payload === null) return;

    const files = Array.from(host.filesInput.files ?? []);
    host.submitBtn.disabled = true;

    void submitter
      .submit(host.getCompanyId(), payload, files)
      .then(async (outcome) => {
        if (outcome.status === 'cancelled') {
          return;
        }
        if (outcome.status === 'completed' && outcome.created !== null) {
          restoreNormalUi();
          host.resetForm();
          await refreshAfterWrite(
            () => host.refreshList(true),
            host.formStatus,
            formatCreatedSupplierMessage(outcome.created),
          );
          return;
        }
        if (outcome.status === 'attachment_failed' && outcome.created !== null) {
          setInvoiceFieldsLocked(host.form, host.filesInput, host.creditNoteCheck, true);
          host.submitBtn.textContent = t('Last opp vedlegg på nytt', 'Retry attachment upload');
          setStatus(
            host.formStatus,
            formatAttachmentRetryMessage(
              outcome.created,
              outcome.failedFileName ?? t('fil', 'file'),
              outcome.errorMessage ?? t('Vedlegget ble avvist.', 'The attachment was rejected.'),
            ),
          );
          await refreshSafely(() => host.refreshList(true));
          return;
        }
        setStatus(
          host.formStatus,
          outcome.errorMessage ??
            t('Vi fikk ikke registrert leverandørfakturaen.', 'Could not record the supplier invoice.'),
        );
      })
      .finally(() => {
        host.submitBtn.disabled = false;
      });
  });

  return {
    resetPendingState,
    isAwaitingAttachmentRetry: () => submitter.pending !== null,
  };
}
