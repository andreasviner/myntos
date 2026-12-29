/**
 * Company-level settings controller for «Faste fakturaer» under
 * `/faktura/#innstillinger-faste` plus prerequisite-gate evaluation.
 */
import { ApiError, updateCompany, type Company, type RecurringDeliveryChannel } from '../api';
import {
  bankAccountDisplayName,
  bankAccountKindOf,
  formatAccountReference,
  invoiceEligibleBankAccounts,
} from '../bank_account_kinds';
import { setStatus, show } from '../dom';
import { t } from '../i18n';
import { setActiveCompany } from '../session';
import type { FakturaContext } from './state';

/** Populate the bank-account picker inside the recurring invoice form. */
export function populateRecurringBankAccounts(ctx: FakturaContext): void {
  const wrap = document.querySelector<HTMLElement>('#recurring-bank-wrap');
  const select = document.querySelector<HTMLSelectElement>('#recurring-bank-account');
  if (wrap === null || select === null) return;
  const accounts = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  show(wrap, accounts.length > 1);
  const previous = select.value;
  select.replaceChildren();
  const defaultOpt = document.createElement('option');
  defaultOpt.value = '';
  defaultOpt.textContent = t('Selskapets hovedkonto', 'Company primary account');
  select.append(defaultOpt);
  for (const konto of accounts) {
    const opt = document.createElement('option');
    opt.value = String(konto.id);
    const ref = formatAccountReference(konto.account, bankAccountKindOf(konto));
    const displayName = bankAccountDisplayName(konto);
    opt.textContent = displayName === null ? ref : `${ref} · ${displayName}`;
    select.append(opt);
  }
  if (previous && accounts.some((k) => String(k.id) === previous)) {
    select.value = previous;
  }
}

/** True when all company prerequisites for creating/using recurring invoices are complete. */
export function isRecurringSetupReady(company: Company | undefined): boolean {
  if (company === undefined) return false;
  return Boolean(company.recurring_setup_completed);
}

/** Normalized default delivery channel configured for this company. */
export function companyRecurringDefaultChannel(
  company: Company | undefined,
): RecurringDeliveryChannel {
  const raw = company?.recurring_default_channel;
  if (raw === 'ehf' || raw === 'epost' || raw === 'ehf_og_epost' || raw === 'ingen') {
    return raw;
  }
  return 'auto';
}

/** Jump to Faktura → Innstillinger → Faste fakturaer and focus the reply-to field when needed. */
export function openRecurringSettingsSection(
  ctx: FakturaContext,
  options: { focusEmail?: boolean } = {},
): void {
  ctx.actions.activateTab('logo');
  const details = document.querySelector<HTMLDetailsElement>('#oppsett-faste');
  if (details !== null) {
    details.open = true;
  }
  const section = document.querySelector<HTMLElement>('#innstillinger-faste');
  if (section !== null) {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    section.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
  }
  if (options.focusEmail && ctx.state.mayRegister) {
    const input = document.querySelector<HTMLInputElement>('#rec-set-email');
    if (input && !input.disabled) {
      window.setTimeout(() => input.focus(), 120);
    }
  }
}

function syncUseReplyButton(): void {
  const emailInput = document.querySelector<HTMLInputElement>('#rec-set-email');
  const bccInput = document.querySelector<HTMLInputElement>('#rec-set-bcc');
  const btn = document.querySelector<HTMLButtonElement>('#rec-set-bcc-use-reply');
  if (!emailInput || !bccInput || !btn) return;
  const reply = emailInput.value.trim();
  const bcc = bccInput.value.trim();
  show(
    btn,
    !bccInput.disabled && reply !== '' && reply.includes('@') && bcc.toLowerCase() !== reply.toLowerCase(),
  );
}

/** Populate & sync the «Faste fakturaer» settings card under Innstillinger from `ctx.state.company`. */
export function syncRecurringSettingsUI(ctx: FakturaContext): void {
  const company = ctx.state.company;
  if (company === undefined) return;

  const ready = isRecurringSetupReady(company);
  const hasBank = invoiceEligibleBankAccounts(company.bank_accounts).length > 0;
  const canEdit = ctx.state.mayRegister;

  const badge = document.querySelector<HTMLElement>('#recurring-settings-badge');
  if (badge !== null) {
    badge.textContent = ready ? t('Klar til bruk', 'Ready to use') : t('Ikke satt opp', 'Not set up');
    badge.dataset.tone = ready ? 'active' : 'warn';
  }

  const bankWarn = document.querySelector<HTMLElement>('#recurring-settings-bank-warn');
  if (bankWarn !== null) show(bankWarn, !hasBank);

  const readonlyHint = document.querySelector<HTMLElement>('#recurring-settings-readonly');
  if (readonlyHint !== null) show(readonlyHint, !canEdit);

  const emailInput = document.querySelector<HTMLInputElement>('#rec-set-email');
  const bccInput = document.querySelector<HTMLInputElement>('#rec-set-bcc');
  const channelSelect = document.querySelector<HTMLSelectElement>('#rec-set-channel');
  const saveBtn = document.querySelector<HTMLButtonElement>('#rec-set-save');
  const gotoBtn = document.querySelector<HTMLButtonElement>('#rec-set-goto-faste');

  if (emailInput) {
    emailInput.value = company.email ?? '';
    emailInput.disabled = !canEdit;
  }
  if (bccInput) {
    bccInput.value = company.invoice_bcc_email ?? '';
    bccInput.disabled = !canEdit;
  }
  if (channelSelect) {
    channelSelect.value = companyRecurringDefaultChannel(company);
    channelSelect.disabled = !canEdit;
  }
  if (saveBtn) {
    show(saveBtn, canEdit);
    saveBtn.disabled = !canEdit || !hasBank;
    saveBtn.textContent = ready
      ? t('Lagre innstillinger', 'Save settings')
      : t('Lagre og aktiver faste fakturaer', 'Save and enable recurring invoices');
  }
  if (gotoBtn) {
    show(gotoBtn, ready);
  }
  syncUseReplyButton();
}

export function bindRecurringSettingsEvents(
  ctx: FakturaContext,
  callbacks: { onSettingsSaved: () => void },
): void {
  const form = document.querySelector<HTMLFormElement>('#recurring-settings-form');
  const emailInput = document.querySelector<HTMLInputElement>('#rec-set-email');
  const bccInput = document.querySelector<HTMLInputElement>('#rec-set-bcc');
  const channelSelect = document.querySelector<HTMLSelectElement>('#rec-set-channel');
  const saveBtn = document.querySelector<HTMLButtonElement>('#rec-set-save');
  const statusEl = document.querySelector<HTMLParagraphElement>('#rec-set-status');

  emailInput?.addEventListener('input', syncUseReplyButton);
  bccInput?.addEventListener('input', syncUseReplyButton);

  document.querySelector<HTMLButtonElement>('#rec-set-bcc-use-reply')?.addEventListener('click', () => {
    if (!emailInput || !bccInput) return;
    const reply = emailInput.value.trim();
    if (!reply) return;
    bccInput.value = reply;
    syncUseReplyButton();
    bccInput.focus();
  });

  document.querySelector<HTMLButtonElement>('#rec-set-goto-faste')?.addEventListener('click', () => {
    ctx.actions.activateTab('faste');
  });

  form?.addEventListener('submit', (event) => {
    event.preventDefault();
    if (
      !ctx.state.mayRegister ||
      !emailInput ||
      !bccInput ||
      !channelSelect ||
      !saveBtn ||
      saveBtn.disabled ||
      !statusEl
    ) {
      return;
    }

    const email = emailInput.value.trim();
    if (email === '' || !email.includes('@')) {
      setStatus(
        statusEl,
        t(
          'Skriv inn en gyldig svaradresse (e-post) for selskapet.',
          'Enter a valid company reply-to email address.',
        ),
      );
      emailInput.focus();
      return;
    }

    const bcc = bccInput.value.trim();
    if (bcc !== '' && !bcc.includes('@')) {
      setStatus(
        statusEl,
        t(
          'Skriv inn en gyldig e-postadresse for blindkopi, eller la feltet stå tomt.',
          'Enter a valid email address for blind copy, or leave the field blank.',
        ),
      );
      bccInput.focus();
      return;
    }

    const channel = (channelSelect.value || 'auto') as RecurringDeliveryChannel;
    const wasReady = isRecurringSetupReady(ctx.state.company);

    saveBtn.disabled = true;
    setStatus(statusEl, t('Lagrer innstillinger …', 'Saving settings …'), 'ok');
    void updateCompany(ctx.state.company.id, {
      email,
      invoice_bcc_email: bcc || null,
      recurring_default_channel: channel,
      complete_recurring_setup: true,
    })
      .then((saved) => {
        ctx.state.company = saved;
        setActiveCompany(saved);
        syncRecurringSettingsUI(ctx);
        setStatus(
          statusEl,
          wasReady
            ? t('Innstillinger for faste fakturaer er lagret.', 'Recurring invoice settings saved.')
            : t(
                'Oppsettet er fullført. Faste fakturaer er nå klar til bruk.',
                'Setup complete. Recurring invoices are now ready to use.',
              ),
          'ok',
        );
        callbacks.onSettingsSaved();
      })
      .catch((error: unknown) => {
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t(
                'Kunne ikke lagre innstillinger for faste fakturaer.',
                'Could not save recurring invoice settings.',
              ),
        );
      })
      .finally(() => {
        saveBtn.disabled =
          !ctx.state.mayRegister ||
          invoiceEligibleBankAccounts(ctx.state.company.bank_accounts).length === 0;
      });
  });
}
