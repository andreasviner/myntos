/**
 * Tilbakegående avgiftsoppgjør (mval § 8-6) UI controller for `/mva-registrering/`.
 *
 * Manages 3-year pre-registration purchase candidate selection, manual
 * pre-Myntos purchase rows, live sum calculation, voucher posting, copyable
 * MVA-melding merknad, and voucher reversals.
 */

import { formatOreBigInt, parseDecimalToOreBigInt } from './amount';
import {
  ApiError,
  createRetroactiveClaim,
  reverseRetroactiveClaim,
  type Company,
  type MvaRegistrationOverview,
  type RetroactiveCandidate,
  type RetroactiveItemInput,
} from './api';
import { el, setStatus, show } from './dom';
import { isoDate, kroner, todayIso } from './format';
import { t } from './i18n';
import { canInCompany } from './session';

const RETRO_TAX_CODES: ReadonlyArray<{ value: string; labelNb: string; labelEn: string }> = [
  { value: '1', labelNb: '1 – 25 % alminnelig', labelEn: '1 – 25 % standard' },
  { value: '11', labelNb: '11 – 15 % næringsmidler', labelEn: '11 – 15 % food' },
  { value: '13', labelNb: '13 – 12 % lav sats', labelEn: '13 – 12 % low rate' },
  { value: '12', labelNb: '12 – 11,11 % råfisk', labelEn: '12 – 11.11 % raw fish' },
];

export interface RetroController {
  render: (company: Company, data: MvaRegistrationOverview) => void;
  wire: () => void;
}

/** Normalise positive Norwegian/English decimal input (`2 500,50` -> `2500.50`) without floats. */
export function parseMoneyInput(raw: string): string | null {
  const ore = parseDecimalToOreBigInt(raw, { emptyAsZero: false });
  if (ore === null || ore <= 0n) return null;
  return formatOreBigInt(ore);
}

function buildCodeSelect(selectedCode: string, disabled: boolean): HTMLSelectElement {
  const select = document.createElement('select');
  select.className = 'retro-code-select';
  select.disabled = disabled;
  select.setAttribute('aria-label', t('Inngående mva-kode', 'Input VAT code'));
  for (const opt of RETRO_TAX_CODES) {
    const option = document.createElement('option');
    option.value = opt.value;
    option.textContent = t(opt.labelNb, opt.labelEn);
    option.selected = opt.value === selectedCode;
    select.append(option);
  }
  return select;
}

function appendCandidateRow(
  tbody: HTMLTableSectionElement,
  cand: RetroactiveCandidate,
  editable: boolean,
  onSumChange: () => void,
): void {
  const tr = document.createElement('tr');
  tr.dataset.sourceId = String(cand.source_transaction_id);
  tr.dataset.account = cand.account_number;
  tr.dataset.gross = cand.gross_amount;
  tr.dataset.description = cand.description;

  const checkTd = document.createElement('td');
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'retro-check';
  cb.disabled = !editable;
  cb.setAttribute(
    'aria-label',
    t(`Velg bilag ${cand.voucher_no}`, `Select voucher ${cand.voucher_no}`),
  );
  cb.addEventListener('change', onSumChange);
  checkTd.append(cb);

  const voucherTd = document.createElement('td');
  voucherTd.className = 'num';
  voucherTd.textContent = cand.voucher_no;

  const dateTd = document.createElement('td');
  dateTd.className = 'num';
  dateTd.textContent = isoDate(cand.occurred_on);

  const descTd = document.createElement('td');
  const descMain = document.createElement('div');
  descMain.className = 'retro-desc';
  descMain.textContent = cand.description || cand.account_description;
  const descMeta = document.createElement('div');
  descMeta.className = 'retro-acct-meta';
  descMeta.textContent = `${cand.account_number} ${cand.account_description}`;
  descTd.append(descMain, descMeta);

  const grossTd = document.createElement('td');
  grossTd.className = 'num';
  grossTd.textContent = kroner(cand.gross_amount);

  const codeTd = document.createElement('td');
  const codeSel = buildCodeSelect(cand.suggested_tax_code, !editable);
  codeTd.append(codeSel);

  const vatTd = document.createElement('td');
  vatTd.className = 'num';
  const vatInput = document.createElement('input');
  vatInput.type = 'text';
  vatInput.inputMode = 'decimal';
  vatInput.className = 'retro-vat-input';
  vatInput.value = cand.suggested_vat_amount.replace('.', ',');
  vatInput.disabled = !editable;
  vatInput.setAttribute(
    'aria-label',
    t(`Mva-beløp for bilag ${cand.voucher_no}`, `VAT amount for voucher ${cand.voucher_no}`),
  );
  vatInput.addEventListener('input', () => {
    if (!cb.checked && parseMoneyInput(vatInput.value) !== null) cb.checked = true;
    onSumChange();
  });
  vatTd.append(vatInput);

  tr.append(checkTd, voucherTd, dateTd, descTd, grossTd, codeTd, vatTd);
  tbody.append(tr);
}

function appendManualRow(
  container: HTMLTableSectionElement,
  onSumChange: () => void,
): void {
  const tr = document.createElement('tr');
  tr.className = 'retro-manual-row';

  const acctTd = document.createElement('td');
  const acctInput = document.createElement('input');
  acctInput.type = 'text';
  acctInput.inputMode = 'numeric';
  acctInput.maxLength = 4;
  acctInput.placeholder = '6500';
  acctInput.className = 'retro-manual-acct';
  acctInput.setAttribute('aria-label', t('Kostnads- eller eiendelskonto', 'Expense or asset account'));
  acctTd.append(acctInput);

  const descTd = document.createElement('td');
  const descInput = document.createElement('input');
  descInput.type = 'text';
  descInput.maxLength = 255;
  descInput.placeholder = t('Beskrivelse fra kvittering', 'Description from receipt');
  descInput.className = 'retro-manual-desc';
  descInput.setAttribute('aria-label', t('Beskrivelse', 'Description'));
  descTd.append(descInput);

  const codeTd = document.createElement('td');
  codeTd.append(buildCodeSelect('1', false));

  const vatTd = document.createElement('td');
  vatTd.className = 'num';
  const vatInput = document.createElement('input');
  vatInput.type = 'text';
  vatInput.inputMode = 'decimal';
  vatInput.placeholder = '0,00';
  vatInput.className = 'retro-vat-input';
  vatInput.setAttribute('aria-label', t('Mva-beløp', 'VAT amount'));
  vatInput.addEventListener('input', onSumChange);
  vatTd.append(vatInput);

  const actionTd = document.createElement('td');
  actionTd.className = 'num';
  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn btn-ghost btn-small';
  removeBtn.textContent = t('Fjern', 'Remove');
  removeBtn.addEventListener('click', () => {
    tr.remove();
    show(el('#retro-manual-wrap'), container.childElementCount > 0);
    onSumChange();
  });
  actionTd.append(removeBtn);

  tr.append(acctTd, descTd, codeTd, vatTd, actionTd);
  container.append(tr);
  show(el('#retro-manual-wrap'), true);
}

export function createRetroController(
  getCompany: () => Company | null,
  onReload: () => Promise<void>,
): RetroController {
  let latestOverview: MvaRegistrationOverview | null = null;
  let copyTimer: number | undefined;

  function collectItems(): { items: RetroactiveItemInput[]; error: string | null } {
    const items: RetroactiveItemInput[] = [];
    const candRows = el<HTMLTableSectionElement>('#retro-candidates-body').querySelectorAll('tr');
    for (const tr of candRows) {
      const cb = tr.querySelector<HTMLInputElement>('.retro-check');
      if (cb === null || !cb.checked) continue;
      const vatRaw = tr.querySelector<HTMLInputElement>('.retro-vat-input')?.value ?? '';
      const vat = parseMoneyInput(vatRaw);
      if (vat === null) {
        return {
          items: [],
          error: t(
            'Kontroller at alle valgte kjøp har et gyldig mva-beløp større enn 0.',
            'Check that every selected purchase has a valid VAT amount greater than 0.',
          ),
        };
      }
      const code = tr.querySelector<HTMLSelectElement>('.retro-code-select')?.value ?? '1';
      items.push({
        source_transaction_id: Number(tr.dataset.sourceId),
        account_number: tr.dataset.account ?? '',
        tax_code: code,
        vat_amount: vat,
        original_gross_amount: tr.dataset.gross ?? null,
        description: tr.dataset.description ?? '',
      });
    }

    const manualRows = el<HTMLTableSectionElement>('#retro-manual-body').querySelectorAll('tr');
    for (const tr of manualRows) {
      const acct = tr.querySelector<HTMLInputElement>('.retro-manual-acct')?.value.trim() ?? '';
      const vatRaw = tr.querySelector<HTMLInputElement>('.retro-vat-input')?.value ?? '';
      const desc = tr.querySelector<HTMLInputElement>('.retro-manual-desc')?.value.trim() ?? '';
      const code = tr.querySelector<HTMLSelectElement>('.retro-code-select')?.value ?? '1';
      if (acct === '' && vatRaw.trim() === '' && desc === '') continue;
      if (!/^\d{4}$/.test(acct)) {
        return {
          items: [],
          error: t(
            'Hver manuell linje må ha et gyldig 4-sifret kontonummer.',
            'Each manual row must have a valid 4-digit account number.',
          ),
        };
      }
      const vat = parseMoneyInput(vatRaw);
      if (vat === null) {
        return {
          items: [],
          error: t(
            'Hver manuell linje må ha et gyldig mva-beløp større enn 0.',
            'Each manual row must have a valid VAT amount greater than 0.',
          ),
        };
      }
      items.push({
        account_number: acct,
        tax_code: code,
        vat_amount: vat,
        description: desc,
      });
    }
    return { items, error: null };
  }

  function updateSummary(): void {
    let totalOre = 0n;
    let count = 0;
    for (const tr of el<HTMLTableSectionElement>('#retro-candidates-body').querySelectorAll('tr')) {
      const cb = tr.querySelector<HTMLInputElement>('.retro-check');
      if (cb === null || !cb.checked) continue;
      const ore = parseDecimalToOreBigInt(
        tr.querySelector<HTMLInputElement>('.retro-vat-input')?.value ?? '',
        { emptyAsZero: false },
      );
      if (ore !== null && ore > 0n) {
        totalOre += ore;
        count += 1;
      }
    }
    for (const tr of el<HTMLTableSectionElement>('#retro-manual-body').querySelectorAll('tr')) {
      const ore = parseDecimalToOreBigInt(
        tr.querySelector<HTMLInputElement>('.retro-vat-input')?.value ?? '',
        { emptyAsZero: false },
      );
      if (ore !== null && ore > 0n) {
        totalOre += ore;
        count += 1;
      }
    }
    el('#retro-selected-count').textContent = t(
      `${count} kjøp valgt`,
      `${count} ${count === 1 ? 'purchase' : 'purchases'} selected`,
    );
    el('#retro-selected-total').textContent = kroner(formatOreBigInt(totalOre));
  }

  function render(company: Company, data: MvaRegistrationOverview): void {
    latestOverview = data;
    const canPost = canInCompany(company, 'ledger:write') && data.vat_registered;

    el('#retro-window-note').textContent = t(
      `Kjøp fra ${isoDate(data.retroactive_window_start)} til ${isoDate(data.retroactive_window_end)} (inntil 3 år før registrering).`,
      `Purchases from ${isoDate(data.retroactive_window_start)} to ${isoDate(data.retroactive_window_end)} (up to 3 years before registration).`,
    );
    show(el('#retro-not-registered-note'), !data.vat_registered);

    const tbody = el<HTMLTableSectionElement>('#retro-candidates-body');
    tbody.replaceChildren();
    for (const cand of data.retroactive_candidates) {
      appendCandidateRow(tbody, cand, canPost, updateSummary);
    }
    show(el('#retro-candidates-wrap'), data.retroactive_candidates.length > 0);
    show(el('#retro-candidates-empty'), data.retroactive_candidates.length === 0);

    const dateInput = el<HTMLInputElement>('#retro-date');
    if (dateInput.value === '') {
      dateInput.value = data.vat_registered_from ?? todayIso();
    }
    const submitBtn = el<HTMLButtonElement>('#retro-submit');
    submitBtn.disabled = !canPost;
    show(el('#retro-controls'), canInCompany(company, 'ledger:write'));
    el<HTMLButtonElement>('#retro-add-manual').disabled = !canPost;
    el<HTMLButtonElement>('#retro-select-all').disabled =
      !canPost || data.retroactive_candidates.length === 0;

    // Suggested MVA-melding merknad box
    const merknadBox = el('#retro-merknad-box');
    if (data.suggested_melding_merknad !== null) {
      el('#retro-merknad-text').textContent = data.suggested_melding_merknad;
      show(merknadBox, true);
    } else {
      show(merknadBox, false);
    }

    // Booked retroactive claims
    const claimsBody = el<HTMLTableSectionElement>('#retro-claims-body');
    claimsBody.replaceChildren();
    const canWrite = canInCompany(company, 'ledger:write');
    for (const claim of data.retroactive_claims) {
      const tr = document.createElement('tr');
      if (claim.is_reversal || claim.reversed_by_id !== null) tr.className = 'row-muted';

      const noTd = document.createElement('td');
      noTd.className = 'num';
      noTd.textContent = claim.voucher_no;

      const dTd = document.createElement('td');
      dTd.className = 'num';
      dTd.textContent = isoDate(claim.occurred_on);

      const descTd = document.createElement('td');
      descTd.textContent = claim.description;

      const countTd = document.createElement('td');
      countTd.className = 'num';
      countTd.textContent = String(claim.item_count);

      const vatTd = document.createElement('td');
      vatTd.className = 'num';
      vatTd.textContent = kroner(claim.total_vat);

      const actionTd = document.createElement('td');
      actionTd.className = 'num';
      if (claim.is_reversal) {
        const tag = document.createElement('span');
        tag.className = 'muted';
        tag.textContent = t('Reversering', 'Reversal');
        actionTd.append(tag);
      } else if (claim.reversed_by_id !== null) {
        const tag = document.createElement('span');
        tag.className = 'muted';
        tag.textContent = t('Reversert', 'Reversed');
        actionTd.append(tag);
      } else if (canWrite) {
        const revBtn = document.createElement('button');
        revBtn.type = 'button';
        revBtn.className = 'btn btn-ghost btn-small';
        revBtn.textContent = t('Reverser', 'Reverse');
        revBtn.addEventListener('click', () => {
          const active = getCompany();
          if (active === null || !canInCompany(active, 'ledger:write')) return;
          revBtn.disabled = true;
          const claimStatus = el<HTMLParagraphElement>('#retro-claims-status');
          setStatus(claimStatus, '');
          void reverseRetroactiveClaim(active.id, claim.id)
            .then(async (rev) => {
              setStatus(
                claimStatus,
                t(
                  `Reversert som bilag ${rev.voucher_no}. Kjøpsbilagene er frigjort igjen.`,
                  `Reversed as voucher ${rev.voucher_no}. Source purchases are available again.`,
                ),
                'ok',
              );
              await onReload();
            })
            .catch((error: unknown) => {
              setStatus(
                claimStatus,
                error instanceof ApiError
                  ? error.message
                  : t('Kunne ikke reversere oppgjøret.', 'Could not reverse the claim.'),
              );
              revBtn.disabled = false;
            });
        });
        actionTd.append(revBtn);
      }

      tr.append(noTd, dTd, descTd, countTd, vatTd, actionTd);
      claimsBody.append(tr);
    }
    show(el('#retro-claims-section'), data.retroactive_claims.length > 0);
    updateSummary();
  }

  function wire(): void {
    el<HTMLButtonElement>('#retro-select-all').addEventListener('click', () => {
      const boxes = Array.from(
        el<HTMLTableSectionElement>('#retro-candidates-body').querySelectorAll<HTMLInputElement>(
          '.retro-check:not(:disabled)',
        ),
      );
      const anyUnchecked = boxes.some((b) => !b.checked);
      for (const b of boxes) b.checked = anyUnchecked;
      updateSummary();
    });

    el<HTMLButtonElement>('#retro-add-manual').addEventListener('click', () => {
      appendManualRow(el<HTMLTableSectionElement>('#retro-manual-body'), updateSummary);
    });

    el<HTMLButtonElement>('#retro-copy-merknad').addEventListener('click', () => {
      const text = latestOverview?.suggested_melding_merknad ?? '';
      if (text === '') return;
      const btn = el<HTMLButtonElement>('#retro-copy-merknad');
      void navigator.clipboard
        ?.writeText(text)
        .then(() => {
          btn.textContent = t('Kopiert', 'Copied');
          window.clearTimeout(copyTimer);
          copyTimer = window.setTimeout(() => {
            btn.textContent = t('Kopier merknad', 'Copy note');
          }, 2000);
        })
        .catch(() => undefined);
    });

    el<HTMLFormElement>('#retro-form').addEventListener('submit', (event) => {
      event.preventDefault();
      const company = getCompany();
      if (company === null || !canInCompany(company, 'ledger:write') || !latestOverview?.vat_registered) return;
      const statusEl = el<HTMLParagraphElement>('#retro-status');
      const { items, error } = collectItems();
      if (error !== null) {
        setStatus(statusEl, error);
        return;
      }
      if (items.length === 0) {
        setStatus(
          statusEl,
          t(
            'Velg minst ett kjøp eller legg til en manuell linje først.',
            'Select at least one purchase or add a manual row first.',
          ),
        );
        return;
      }
      const occurredOn = el<HTMLInputElement>('#retro-date').value;
      if (occurredOn === '') {
        setStatus(statusEl, t('Velg bokføringsdato.', 'Choose a posting date.'));
        return;
      }
      const desc = el<HTMLInputElement>('#retro-description').value.trim();
      const submitBtn = el<HTMLButtonElement>('#retro-submit');
      submitBtn.disabled = true;
      setStatus(statusEl, '');

      void createRetroactiveClaim(company.id, {
        occurred_on: occurredOn,
        description: desc,
        items,
      })
        .then(async (voucher) => {
          el<HTMLTableSectionElement>('#retro-manual-body').replaceChildren();
          show(el('#retro-manual-wrap'), false);
          el<HTMLInputElement>('#retro-description').value = '';
          setStatus(
            statusEl,
            t(
              `Ført tilbakegående avgiftsoppgjør som bilag ${voucher.voucher_no} (${kroner(voucher.total_vat)}).`,
              `Posted retroactive input VAT deduction as voucher ${voucher.voucher_no} (${kroner(voucher.total_vat)}).`,
            ),
            'ok',
          );
          await onReload();
        })
        .catch((err: unknown) => {
          setStatus(
            statusEl,
            err instanceof ApiError
              ? err.message
              : t(
                  'Kunne ikke føre tilbakegående avgiftsoppgjør.',
                  'Could not post the retroactive input VAT deduction.',
                ),
          );
        })
        .finally(() => {
          submitBtn.disabled = false;
        });
    });
  }

  return { render, wire };
}
