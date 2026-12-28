/**
 * Email / uploaded bilag detail actions for `/innkommende/`:
 * booking (single-line, direct-account, or composite multi-line), PSD2 pay-now,
 * KI re-analysis, sender approval, dismiss, duplicate-jump, spam rescue, and reopen.
 */

import {
  ApiError,
  bookIncomingMail,
  dismissIncomingMail,
  getInboundEmailSettings,
  getSupplierInvoice,
  incomingMailFileUrl,
  reopenIncomingMail,
  type Company,
  type CompanyCatalogue,
  type InboundEmailSettings,
  type IncomingMailDetail,
  type InvoiceSuggestion,
  type KiLevel,
  type SuggestedCompositeLine,
} from './api';
import { toCompositeLineValues } from './composite_lines';
import { clearStatus, el, setStatus } from './dom';
import { postWithDuplicateConfirm } from './duplicate_supplier_confirm';
import { t } from './i18n';
import type { KiInputs } from './kiinput';
import { parseOre } from './meldinger';
import { extractSenderDomainRule } from './mottak';
import { normalizeNorwegianDecimal } from './number_parse';
import {
  rememberRecentDirectAccount,
  type MottakAccountPickerController,
} from './mottak_account_picker';
import { runMailKiAnalysis, type MailKiThinkingController } from './mottak_ai_panel';
import {
  parseMailBookingMode,
  parseMailPaymentMethod,
  parsePaidByRole,
} from './mottak_booking_mode';
import type { MottakCompositeController } from './mottak_composite';
import { supplierInvoiceToPsd2Summary } from './mottak_ehf_actions';
import {
  confirmPsd2PaymentEntry,
  estimatePsd2TargetFee,
  formatMoneyWithCurrency,
  openPsd2PayDialog,
  type Psd2PaymentReadiness,
} from './psd2_pay_flow';

export interface WireMailDetailActionsOptions {
  mailDetailStatus: HTMLParagraphElement;
  mailBookedStatus: HTMLParagraphElement;
  mailReopenStatus: HTMLParagraphElement;
  mailSpamStatus: HTMLParagraphElement;
  mailTypeSelect: HTMLSelectElement;
  mailTaxSelect: HTMLSelectElement;
  mailPartySelect: HTMLSelectElement;
  mailKiLevelToggle: HTMLButtonElement;
  mailKiPickerPanel: HTMLDivElement;
  ki: KiInputs;
  getCompany: () => Company;
  getCatalogue: () => CompanyCatalogue | null;
  getSelectedMail: () => IncomingMailDetail | null;
  setSelectedMail: (doc: IncomingMailDetail) => void;
  getCurrentPreviewUrl: () => string | null;
  isDirectAccountMode: () => boolean;
  getAccountPicker: () => MottakAccountPickerController | null;
  getSelectedProjectId?: () => number | null;
  getExtraMailIds?: () => number[];
  getCompositeCtrl: () => MottakCompositeController | null;
  getEmailSettings: () => InboundEmailSettings | null;
  setEmailSettings: (next: InboundEmailSettings | null) => void;
  getActiveThinking: () => MailKiThinkingController | null;
  setActiveThinking: (ctrl: MailKiThinkingController | null) => void;
  canPayViaPsd2: () => boolean;
  getPsd2Readiness: () => Psd2PaymentReadiness;
  clearAllMailStatuses: () => void;
  approveSenderEntry: (entry: string) => Promise<void>;
  setMailKiPickerOpen: (open: boolean) => void;
  placeMailKiLevelToggle: (analyzed: boolean) => void;
  syncMailTax: () => void;
  syncMailReverseChargeHint: () => void;
  syncAccountPickerFromType: () => void;
  updatePostingPreview: () => void;
  syncMottakCompact: (openIfReady: boolean) => void;
  drawChannelCards: () => void;
  drawMailDetail: (doc: IncomingMailDetail) => void;
  openMailDetail: (mailId: number, mode: 'push' | 'replace' | 'none') => Promise<void>;
  refreshList: () => Promise<void>;
}

/** Wire all booking, AI-reading, PSD2 payment, dismiss, spam-rescue, and reopen handlers for Mottatt mail items. */
export function wireMailDetailActions(options: WireMailDetailActionsOptions): void {
  const {
    mailDetailStatus,
    mailBookedStatus,
    mailReopenStatus,
    mailSpamStatus,
    mailTypeSelect,
    mailTaxSelect,
    mailPartySelect,
    mailKiLevelToggle,
    mailKiPickerPanel,
    ki,
    getCompany,
    getCatalogue,
    getSelectedMail,
    setSelectedMail,
    getCurrentPreviewUrl,
    isDirectAccountMode,
    getAccountPicker,
    getSelectedProjectId,
    getExtraMailIds,
    getCompositeCtrl,
    getEmailSettings,
    setEmailSettings,
    getActiveThinking,
    setActiveThinking,
    canPayViaPsd2,
    getPsd2Readiness,
    clearAllMailStatuses,
    approveSenderEntry,
    setMailKiPickerOpen,
    placeMailKiLevelToggle,
    syncMailTax,
    syncMailReverseChargeHint,
    syncAccountPickerFromType,
    updatePostingPreview,
    syncMottakCompact,
    drawChannelCards,
    drawMailDetail,
    openMailDetail,
    refreshList,
  } = options;

  el<HTMLButtonElement>('#mail-open-file-btn').addEventListener('click', () => {
    const previewUrl = getCurrentPreviewUrl();
    const selectedMail = getSelectedMail();
    if (previewUrl !== null) {
      window.open(previewUrl, '_blank', 'noopener,noreferrer');
    } else if (selectedMail !== null) {
      window.open(
        incomingMailFileUrl(getCompany().id, selectedMail.id),
        '_blank',
        'noopener,noreferrer',
      );
    }
  });

  el<HTMLButtonElement>('#approve-sender-btn').addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    void approveSenderEntry(selectedMail.sender_email);
  });

  el<HTMLButtonElement>('#approve-domain-btn').addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    const rule = extractSenderDomainRule(selectedMail.sender_email);
    if (rule !== null) void approveSenderEntry(rule);
  });

  mailKiLevelToggle.addEventListener('click', () => {
    setMailKiPickerOpen(mailKiPickerPanel.hidden);
  });

  el<HTMLButtonElement>('#mail-split-open').addEventListener('click', () => {
    const comp = getCompositeCtrl();
    if (comp === null) return;
    comp.openFromSingle({
      typeCode: mailTypeSelect.value,
      amount: el<HTMLInputElement>('#mail-book-amount').value,
      taxCode: mailTaxSelect.value,
    });
  });

  const mailKiBtn = el<HTMLButtonElement>('#mail-ki-btn');
  mailKiBtn.addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    const readiness = getPsd2Readiness();
    placeMailKiLevelToggle(false);
    runMailKiAnalysis({
      companyId: getCompany().id,
      doc: selectedMail,
      level: ki.level('innkommende-vedlegg'),
      hasPsd2: readiness.ready || readiness.accounts.length > 0,
      mailKiBtn,
      mailDetailStatus,
      mailTypeSelect,
      mailTaxSelect,
      mailPartySelect,
      catalogueTypes: getCatalogue()?.types,
      syncTax: syncMailTax,
      syncReverseCharge: syncMailReverseChargeHint,
      onTypeSuggested: () => syncAccountPickerFromType(),
      onCompositeSuggested: (suggestedLines: SuggestedCompositeLine[]) => {
        const cat = getCatalogue();
        const comp = getCompositeCtrl();
        if (cat !== null && comp !== null) {
          comp.openWithLines(toCompositeLineValues(suggestedLines, cat));
        }
      },
      onSingleSuggested: () => {
        getCompositeCtrl()?.close();
      },
      isStillSelected: (docId) => getSelectedMail()?.id === docId,
      onAnswered: (requested, actual) => ki.answered(requested, actual),
      onSuggestionApplied: (suggestion: InvoiceSuggestion, actualLevel: KiLevel) => {
        const cur = getSelectedMail();
        if (cur === null) return;
        setSelectedMail({ ...cur, ai_suggestion: suggestion, ai_analyzed_level: actualLevel });
        mailKiBtn.dataset.analyzed = 'true';
        setMailKiPickerOpen(false);
        queueMicrotask(() => placeMailKiLevelToggle(true));
        updatePostingPreview();
        syncMottakCompact(true);
      },
      onActiveThinkingChange: (ctrl) => setActiveThinking(ctrl),
      previousThinking: getActiveThinking(),
    });
  });

  const resolveMailBookingTarget = (): {
    type_code: string | null;
    account_number: string | null;
  } | null => {
    if (!isDirectAccountMode()) {
      return { type_code: mailTypeSelect.value, account_number: null };
    }
    const picker = getAccountPicker();
    const picked = picker?.getSelectedAccount() ?? null;
    if (picked === null) {
      setStatus(
        mailDetailStatus,
        t(
          'Velg en gyldig konto fra selskapets kontoplan før du bokfører.',
          'Select a valid account from the company chart of accounts before posting.',
        ),
      );
      picker?.focus();
      return null;
    }
    return { type_code: null, account_number: picked.number };
  };

  const mailBookForm = el<HTMLFormElement>('#mail-book-form');
  const mailBookSubmit = el<HTMLButtonElement>('#mail-book-submit');
  mailBookForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    const mailId = selectedMail.id;
    const occurredOn = el<HTMLInputElement>('#mail-book-date').value;
    const bookingMode = parseMailBookingMode(el<HTMLSelectElement>('#mail-book-mode').value);
    const asSupplierInvoice = bookingMode === 'supplier_invoice';
    const paidPrivately = bookingMode === 'private_outlay';
    const rawParty = mailPartySelect.value;
    const invoiceNumber = el<HTMLInputElement>('#mail-book-invoice-number').value.trim();
    const comp = getCompositeCtrl();
    const isComposite = comp !== null && comp.isActive();

    clearAllMailStatuses();

    if (!occurredOn) {
      setStatus(
        mailDetailStatus,
        t('Oppgi dato før du bokfører.', 'Enter a date before posting.'),
      );
      return;
    }
    if (asSupplierInvoice && (!rawParty || !invoiceNumber)) {
      setStatus(
        mailDetailStatus,
        t(
          'Velg leverandør og oppgi fakturanummer for å bokføre som ubetalt leverandørfaktura.',
          'Select a supplier and enter an invoice number to post as an unpaid supplier invoice.',
        ),
      );
      return;
    }

    let payloadLines = null;
    let target: { type_code: string | null; account_number: string | null } | null = null;
    let rawAmount = '';

    if (isComposite) {
      const checked = comp.toPayloadLines();
      if (typeof checked === 'string') {
        setStatus(mailDetailStatus, checked);
        return;
      }
      payloadLines = checked;
    } else {
      target = resolveMailBookingTarget();
      if (target === null) return;
      rawAmount = normalizeNorwegianDecimal(el<HTMLInputElement>('#mail-book-amount').value, {
        decimals: 2,
      });
      if (!rawAmount) {
        setStatus(
          mailDetailStatus,
          t(
            'Oppgi både dato og beløp før du bokfører.',
            'Enter both date and amount before posting.',
          ),
        );
        return;
      }
      if (!mailTaxSelect.value) {
        setStatus(
          mailDetailStatus,
          t('Velg mva-kode før du bokfører.', 'Select a VAT code before posting.'),
        );
        mailTaxSelect.focus();
        return;
      }
    }

    mailBookSubmit.disabled = true;
    const projectId = getSelectedProjectId?.() ?? null;
    const extraMailIds = getExtraMailIds?.() ?? [];
    const paidByRole = paidPrivately
      ? parsePaidByRole(el<HTMLSelectElement>('#mail-book-paid-by-role').value)
      : null;
    const paidByName = paidPrivately
      ? el<HTMLInputElement>('#mail-book-paid-by-name').value.trim() || null
      : null;
    const bookPayload = {
      ...(payloadLines !== null
        ? { lines: payloadLines }
        : {
            type_code: target?.type_code ?? null,
            account_number: target?.account_number ?? null,
            gross_amount: rawAmount,
            tax_code: mailTaxSelect.value || null,
          }),
      occurred_on: occurredOn,
      payment_method: parseMailPaymentMethod(el<HTMLSelectElement>('#mail-book-method').value),
      party_id: rawParty ? Number(rawParty) : null,
      description: el<HTMLInputElement>('#mail-book-desc').value.trim() || null,
      ...(projectId !== null ? { project_id: projectId } : {}),
      ...(extraMailIds.length > 0 ? { extra_mail_ids: extraMailIds } : {}),
      as_supplier_invoice: asSupplierInvoice,
      ...(paidPrivately
        ? {
            paid_privately: true,
            paid_by_role: paidByRole,
            paid_by_name: paidByName,
          }
        : {}),
      invoice_number: asSupplierInvoice ? invoiceNumber : null,
      due_date: asSupplierInvoice
        ? el<HTMLInputElement>('#mail-book-due-date').value || occurredOn
        : null,
      payment_reference: asSupplierInvoice
        ? el<HTMLInputElement>('#mail-book-kid').value.trim() || null
        : null,
      supplier_bank_account: asSupplierInvoice
        ? el<HTMLInputElement>('#mail-book-bank-account').value.trim() || null
        : null,
    };
    void postWithDuplicateConfirm((allowDuplicate) =>
      bookIncomingMail(getCompany().id, mailId, {
        ...bookPayload,
        ...(allowDuplicate ? { allow_duplicate: true } : {}),
      }),
    )
      .then(async (outcome) => {
        if (outcome.status === 'cancelled') return;
        const updated = outcome.value;
        if (target?.account_number) {
          rememberRecentDirectAccount(getCompany().id, target.account_number);
        }
        if (getSelectedMail()?.id === mailId) {
          drawMailDetail(updated);
        }
        await refreshList();
      })
      .catch((error: unknown) => {
        if (getSelectedMail()?.id !== mailId) return;
        setStatus(
          mailDetailStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke bokført e-postfakturaen.', 'Could not post the email invoice.'),
        );
      })
      .finally(() => {
        mailBookSubmit.disabled = false;
      });
  });

  const mailBookPayNowBtn = el<HTMLButtonElement>('#mail-book-pay-now-btn');
  mailBookPayNowBtn.addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null || !canPayViaPsd2()) return;
    const mailId = selectedMail.id;
    const occurredOn = el<HTMLInputElement>('#mail-book-date').value;
    const rawParty = mailPartySelect.value;
    const invoiceNumber = el<HTMLInputElement>('#mail-book-invoice-number').value.trim();
    const comp = getCompositeCtrl();
    const isComposite = comp !== null && comp.isActive();
    clearAllMailStatuses();

    if (!occurredOn) {
      setStatus(mailDetailStatus, t('Oppgi dato før du bokfører.', 'Enter a date before posting.'));
      return;
    }
    if (!rawParty || !invoiceNumber) {
      setStatus(
        mailDetailStatus,
        t(
          'Velg leverandør og oppgi fakturanummer for å bokføre som ubetalt leverandørfaktura.',
          'Select a supplier and enter an invoice number to post as an unpaid supplier invoice.',
        ),
      );
      return;
    }

    let payloadLines = null;
    let target: { type_code: string | null; account_number: string | null } | null = null;
    let rawAmount = '';

    if (isComposite) {
      const checked = comp.toPayloadLines();
      if (typeof checked === 'string') {
        setStatus(mailDetailStatus, checked);
        return;
      }
      payloadLines = checked;
      rawAmount = checked.reduce((acc, l) => acc + Number(l.gross_amount), 0).toFixed(2);
    } else {
      target = resolveMailBookingTarget();
      if (target === null) return;
      rawAmount = normalizeNorwegianDecimal(el<HTMLInputElement>('#mail-book-amount').value, {
        decimals: 2,
      });
      if (!rawAmount) {
        setStatus(
          mailDetailStatus,
          t(
            'Oppgi både dato og beløp før du bokfører.',
            'Enter both date and amount before posting.',
          ),
        );
        return;
      }
      if (!mailTaxSelect.value) {
        setStatus(
          mailDetailStatus,
          t('Velg mva-kode før du bokfører.', 'Select a VAT code before posting.'),
        );
        mailTaxSelect.focus();
        return;
      }
    }

    const readiness = getPsd2Readiness();
    const feeEst = estimatePsd2TargetFee(
      {
        kind: 'supplier_invoices',
        companyId: getCompany().id,
        invoices: [
          {
            id: 0,
            invoice_number: invoiceNumber,
            supplier_name: mailPartySelect.selectedOptions[0]?.textContent?.trim() ?? '',
            amount: rawAmount,
            currency: 'NOK',
            due_date: el<HTMLInputElement>('#mail-book-due-date').value || occurredOn,
            payment_reference: el<HTMLInputElement>('#mail-book-kid').value.trim() || null,
            supplier_bank_account:
              el<HTMLInputElement>('#mail-book-bank-account').value.trim() || null,
            country: 'NO',
          },
        ],
      },
      readiness.feeStatus,
    );

    void (async () => {
      const confirmed = await confirmPsd2PaymentEntry({
        amountDisplay: formatMoneyWithCurrency(rawAmount, 'NOK'),
        feeExclVat: feeEst.totalExclVat,
        feeExclVatOre: feeEst.totalExclVatOre,
        readiness,
      });
      if (!confirmed || getSelectedMail()?.id !== mailId) return;

      mailBookPayNowBtn.disabled = true;
      mailBookSubmit.disabled = true;
      mailBookPayNowBtn.textContent = t('Bokfører …', 'Posting …');
      try {
        const companyId = getCompany().id;
        const projectId = getSelectedProjectId?.() ?? null;
        const extraMailIds = getExtraMailIds?.() ?? [];
        const payNowPayload = {
          ...(payloadLines !== null
            ? { lines: payloadLines }
            : {
                type_code: target?.type_code ?? null,
                account_number: target?.account_number ?? null,
                gross_amount: rawAmount,
                tax_code: mailTaxSelect.value || null,
              }),
          occurred_on: occurredOn,
          payment_method: parseMailPaymentMethod(el<HTMLSelectElement>('#mail-book-method').value),
          party_id: Number(rawParty),
          description: el<HTMLInputElement>('#mail-book-desc').value.trim() || null,
          ...(projectId !== null ? { project_id: projectId } : {}),
          ...(extraMailIds.length > 0 ? { extra_mail_ids: extraMailIds } : {}),
          as_supplier_invoice: true,
          invoice_number: invoiceNumber,
          due_date: el<HTMLInputElement>('#mail-book-due-date').value || occurredOn,
          payment_reference: el<HTMLInputElement>('#mail-book-kid').value.trim() || null,
          supplier_bank_account:
            el<HTMLInputElement>('#mail-book-bank-account').value.trim() || null,
        };
        const outcome = await postWithDuplicateConfirm((allowDuplicate) =>
          bookIncomingMail(companyId, mailId, {
            ...payNowPayload,
            ...(allowDuplicate ? { allow_duplicate: true } : {}),
          }),
        );
        if (outcome.status === 'cancelled') return;
        const updated = outcome.value;
        if (target?.account_number) {
          rememberRecentDirectAccount(companyId, target.account_number);
        }
        if (getSelectedMail()?.id === mailId) {
          drawMailDetail(updated);
        }
        await refreshList();

        if (updated.supplier_invoice_id !== null) {
          try {
            const supplierInv = await getSupplierInvoice(companyId, updated.supplier_invoice_id);
            openPsd2PayDialog(
              {
                kind: 'supplier_invoices',
                companyId,
                invoices: [supplierInvoiceToPsd2Summary(supplierInv)],
              },
              readiness,
              { skipEntryGate: true },
            );
          } catch {
            setStatus(
              mailBookedStatus,
              t(
                'Fakturaen ble bokført som leverandørfaktura, men betalingsvinduet kunne ikke åpnes automatisk. Trykk «Betal i banken (PSD2)» over.',
                'The invoice was posted as a supplier invoice, but the payment dialog could not be opened automatically. Click "Pay in bank (PSD2)" above.',
              ),
            );
          }
        }
      } catch (error: unknown) {
        if (getSelectedMail()?.id !== mailId) return;
        setStatus(
          mailDetailStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke bokført e-postfakturaen.', 'Could not post the email invoice.'),
        );
      } finally {
        mailBookPayNowBtn.disabled = false;
        mailBookSubmit.disabled = false;
        mailBookPayNowBtn.textContent = t('Godkjenn og betal nå', 'Approve and pay now');
      }
    })();
  });

  const mailPayPsd2Btn = el<HTMLButtonElement>('#mail-pay-psd2-btn');
  mailPayPsd2Btn.addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null || selectedMail.supplier_invoice_id === null || !canPayViaPsd2()) {
      return;
    }
    const companyId = getCompany().id;
    const supplierInvId = selectedMail.supplier_invoice_id;
    mailPayPsd2Btn.disabled = true;
    clearStatus(mailBookedStatus);
    void getSupplierInvoice(companyId, supplierInvId)
      .then((invoice) => {
        if (
          invoice.is_credit_note ||
          invoice.payment_state === 'betalt' ||
          parseOre(invoice.outstanding) <= 0n
        ) {
          setStatus(
            mailBookedStatus,
            t('Leverandørfakturaen er allerede betalt.', 'The supplier invoice is already paid.'),
          );
          return;
        }
        openPsd2PayDialog(
          {
            kind: 'supplier_invoices',
            companyId,
            invoices: [supplierInvoiceToPsd2Summary(invoice)],
          },
          getPsd2Readiness(),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          mailBookedStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke hentet leverandørfakturaen.', 'Could not load the supplier invoice.'),
        );
      })
      .finally(() => {
        mailPayPsd2Btn.disabled = false;
      });
  });

  const mailDismissBtn = el<HTMLButtonElement>('#mail-dismiss-btn');
  const mailDupDismissBtn = el<HTMLButtonElement>('#mail-duplicate-dismiss-btn');
  const runDismissSelectedMail = (): void => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    const mailId = selectedMail.id;
    mailDismissBtn.disabled = true;
    mailDupDismissBtn.disabled = true;
    clearAllMailStatuses();
    void dismissIncomingMail(getCompany().id, mailId)
      .then(async (updated) => {
        if (getSelectedMail()?.id === mailId) {
          drawMailDetail(updated);
        }
        await refreshList();
      })
      .catch((error: unknown) => {
        if (getSelectedMail()?.id !== mailId) return;
        setStatus(
          mailDetailStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke avvist e-postfakturaen.', 'Could not dismiss the email invoice.'),
        );
      })
      .finally(() => {
        mailDismissBtn.disabled = false;
        mailDupDismissBtn.disabled = false;
      });
  };
  mailDismissBtn.addEventListener('click', runDismissSelectedMail);
  mailDupDismissBtn.addEventListener('click', runDismissSelectedMail);

  const mailDupOpenBtn = el<HTMLButtonElement>('#mail-duplicate-open-mail-btn');
  mailDupOpenBtn.addEventListener('click', () => {
    const targetId = Number(mailDupOpenBtn.dataset.mailId || '0');
    if (Number.isSafeInteger(targetId) && targetId > 0) {
      void openMailDetail(targetId, 'push');
    }
  });

  const mailSpamApproveBtn = el<HTMLButtonElement>('#mail-spam-approve-btn');
  mailSpamApproveBtn.addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    void approveSenderEntry(selectedMail.sender_email);
  });

  const mailSpamRescueBtn = el<HTMLButtonElement>('#mail-spam-rescue-btn');
  mailSpamRescueBtn.addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    const mailId = selectedMail.id;
    mailSpamRescueBtn.disabled = true;
    mailSpamApproveBtn.disabled = true;
    clearAllMailStatuses();
    void reopenIncomingMail(getCompany().id, mailId)
      .then(async (updated) => {
        const nextSettings = await getInboundEmailSettings(getCompany().id).catch(() =>
          getEmailSettings(),
        );
        setEmailSettings(nextSettings);
        drawChannelCards();
        if (getSelectedMail()?.id === mailId) {
          drawMailDetail(updated);
        }
        await refreshList();
      })
      .catch((error: unknown) => {
        if (getSelectedMail()?.id !== mailId) return;
        setStatus(
          mailSpamStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Fikk ikke flyttet e-posten fra Søppelpost til Innboks.',
                'Could not move the email from Spam to Inbox.',
              ),
        );
      })
      .finally(() => {
        mailSpamRescueBtn.disabled = false;
        mailSpamApproveBtn.disabled = false;
      });
  });

  const mailReopenBtn = el<HTMLButtonElement>('#mail-reopen-btn');
  mailReopenBtn.addEventListener('click', () => {
    const selectedMail = getSelectedMail();
    if (selectedMail === null) return;
    const mailId = selectedMail.id;
    mailReopenBtn.disabled = true;
    clearAllMailStatuses();
    void reopenIncomingMail(getCompany().id, mailId)
      .then(async (updated) => {
        if (getSelectedMail()?.id === mailId) {
          drawMailDetail(updated);
        }
        await refreshList();
      })
      .catch((error: unknown) => {
        if (getSelectedMail()?.id !== mailId) return;
        setStatus(
          mailReopenStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke åpnet e-postfakturaen på nytt.', 'Could not reopen the email invoice.'),
        );
      })
      .finally(() => {
        mailReopenBtn.disabled = false;
      });
  });
}
