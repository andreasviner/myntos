/**
 * Inline 1-tap statutory clarification prompts for `/kontantstrom/`:
 * - Property rent (`husleie`, 6300) defaults to code `0` (mval. § 3-11) and
 *   offers a 1-tap toggle to code `1` (25 % VAT) when the landlord is
 *   voluntarily VAT-registered (mval. § 2-3).
 * - Separate legal entities (AS, ASA, SA, NUF, STI, FLI, etc.) have no 2060
 *   private account: `privatuttak` is omitted from the category list, and if
 *   a user types withdrawal keywords in the description field we show a calm
 *   non-blocking hint pointing to Payroll (/lonn/), Loans & dividends
 *   (/laan/), or a reported shareholder loan.
 */

import { LANG_EVENT, t } from '../i18n';
import { currentDirection, type KontantstromContext } from './state';

/** Organisation forms that are separate legal entities without a 2060 Privatkonto. */
export const NON_PRIVATE_ACCOUNT_FORMS: ReadonlySet<string> = new Set([
  'AS',
  'ASA',
  'SA',
  'NUF',
  'STI',
  'FLI',
  'BA',
  'BRL',
  'BBL',
  'IKS',
  'KF',
  'SF',
  'KS',
]);

const OWNER_WITHDRAWAL_RE =
  /\b(?:privatuttak|eieruttak|privatkonto|2060|uttak\s+til\s+eier|uttak\s+fra\s+as|ta\s+ut\s+penger|privat\s+uttak|privat\s+bruk|owner\s+withdrawal|private\s+withdrawal|owner\s+draw)\b/i;

export function isSeparateLegalEntityForm(organisationForm: string | null | undefined): boolean {
  const form = (organisationForm ?? '').trim().toUpperCase();
  return form !== '' && NON_PRIVATE_ACCOUNT_FORMS.has(form);
}

export function mentionsOwnerWithdrawal(text: string): boolean {
  return OWNER_WITHDRAWAL_RE.test(text);
}

export interface TypePromptsController {
  syncRentVatPrompt(): void;
  syncAsWithdrawalHint(): void;
}

export function createTypePrompts(ctx: KontantstromContext): TypePromptsController {
  // --- 1-tap rent VAT prompt (mounted after <label id="type-field">, never inside it) ---
  const rentBox = document.createElement('div');
  rentBox.className = 'type-vat-prompt';
  rentBox.id = 'husleie-vat-prompt';
  rentBox.setAttribute('role', 'region');
  rentBox.hidden = true;

  const rentQuestion = document.createElement('p');
  rentQuestion.className = 'ask-text';
  rentQuestion.id = 'husleie-vat-prompt-text';
  rentBox.setAttribute('aria-labelledby', rentQuestion.id);

  const rentOptions = document.createElement('div');
  rentOptions.className = 'ask-options';
  rentOptions.setAttribute('role', 'group');
  rentOptions.setAttribute('aria-labelledby', rentQuestion.id);

  const btnNoVat = document.createElement('button');
  btnNoVat.type = 'button';
  btnNoVat.className = 'ask-option';
  btnNoVat.dataset.taxCode = '0';

  const btnVat25 = document.createElement('button');
  btnVat25.type = 'button';
  btnVat25.className = 'ask-option';
  btnVat25.dataset.taxCode = '1';

  rentOptions.append(btnNoVat, btnVat25);
  rentBox.append(rentQuestion, rentOptions);

  const typeField = document.getElementById('type-field');
  typeField?.insertAdjacentElement('afterend', rentBox);

  const applyRentTax = (code: '0' | '1'): void => {
    ctx.taxSelect.value = code;
    ctx.touched.add('tax_code');
    ctx.taxSelect.dispatchEvent(new Event('change'));
    ctx.actions.refreshCompactCard();
    syncRentVatPrompt();
  };

  btnNoVat.addEventListener('click', () => applyRentTax('0'));
  btnVat25.addEventListener('click', () => applyRentTax('1'));

  function renderRentCopy(): void {
    rentQuestion.textContent = t('Er det MVA på fakturaen?', 'Is there VAT on the invoice?');
    btnNoVat.textContent = t(
      'Nei, uten MVA (frivillig registrering ikke oppgitt)',
      'No, without VAT (voluntary registration not stated)',
    );
    btnVat25.textContent = t(
      'Ja, 25 % MVA (utleier er frivillig registrert)',
      'Yes, 25% VAT (landlord is voluntarily registered)',
    );
  }

  function syncRentVatPrompt(): void {
    const canOffer =
      !ctx.splitting &&
      ctx.catalogue !== undefined &&
      ctx.catalogue.vat_registered &&
      ctx.typeSelect.value === 'husleie' &&
      ctx.catalogue.tax_codes.some((c) => c.code === '1');
    rentBox.hidden = !canOffer;
    if (!canOffer) return;
    renderRentCopy();
    const activeCode = ctx.taxSelect.value || '0';
    btnNoVat.setAttribute('aria-pressed', String(activeCode === '0'));
    btnVat25.setAttribute('aria-pressed', String(activeCode === '1'));
  }

  // --- Calm AS withdrawal hint under the description box ---
  const withdrawalHint = document.createElement('p');
  withdrawalHint.className = 'as-withdrawal-hint';
  withdrawalHint.id = 'as-withdrawal-hint';
  withdrawalHint.setAttribute('role', 'note');
  withdrawalHint.hidden = true;

  const explainField = ctx.descriptionBox.closest('.field');
  explainField?.append(withdrawalHint);

  function renderWithdrawalHint(): void {
    const form = (ctx.company?.organisation_form ?? 'AS').trim().toUpperCase() || 'AS';
    withdrawalHint.replaceChildren();

    const lonnLink = document.createElement('a');
    lonnLink.href = '/lonn/';
    lonnLink.textContent = t('Lønn', 'Payroll');

    const laanLink = document.createElement('a');
    laanLink.href = '/laan/';
    laanLink.textContent = t('Lån og utbytte', 'Loans and dividends');

    withdrawalHint.append(
      t(
        `Et ${form} er en egen juridisk person og har ikke privatkonto (2060). Uttak til eier føres i stedet som lønn under `,
        `A ${form} is a separate legal entity and has no private account (2060). Owner payouts are instead recorded as salary under `,
      ),
      lonnLink,
      t(', vedtatt utbytte under ', ', approved dividends under '),
      laanLink,
      t(
        ', eller et aksjonærlån som må innrapporteres.',
        ', or a reported shareholder loan.',
      ),
    );
  }

  function syncAsWithdrawalHint(): void {
    const shouldShow =
      ctx.company !== undefined &&
      isSeparateLegalEntityForm(ctx.company.organisation_form) &&
      currentDirection(ctx) !== 'inn' &&
      mentionsOwnerWithdrawal(ctx.descriptionBox.value);
    withdrawalHint.hidden = !shouldShow;
    if (shouldShow) renderWithdrawalHint();
  }

  ctx.descriptionBox.addEventListener('input', syncAsWithdrawalHint);
  ctx.taxSelect.addEventListener('change', syncRentVatPrompt);
  document.addEventListener(LANG_EVENT, () => {
    syncRentVatPrompt();
    syncAsWithdrawalHint();
  });

  return {
    syncRentVatPrompt,
    syncAsWithdrawalHint,
  };
}
