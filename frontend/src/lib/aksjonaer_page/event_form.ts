/**
 * Event form DOM helpers for `/aksjonaer/`.
 *
 * Extracted from `src/pages/aksjonaer.astro` to keep page scripts modular while
 * preserving exact DOM IDs, labels, and conditional RF-1086 event fields.
 */

import type { AksjonaerYear, ShareEventLinePayload, ShareEventPayload } from '../api';
import {
  allocateProportionalMoney,
  allocateSharesEvenly,
  computeExactLineAmount,
} from '../aksjonaer';
import { el, show } from '../dom';
import { normalizeNorwegianDecimal } from '../number_parse';
import { markNoTranslate, scrubEventLinesPii } from './pii_hygiene';

const CONTINUITY_SUBTYPES = new Set([
  'arv_gave_kontinuitet',
  'avgiftspliktig_arv_gave',
  'gavesalg',
  'overforing_kontinuitet',
  'skilsmisse',
]);

export function closingSharesForHolder(view: AksjonaerYear | null, holderId: number): number {
  if (!view) return 0;
  const classId = Number(el<HTMLSelectElement>('#ev-class').value);
  const sc = view.classes.find((c) => c.id === classId) ?? view.classes[0];
  const h = sc?.shareholders.find((item) => item.shareholder_id === holderId);
  return h?.closing_shares ?? 0;
}

export function syncEventFormFields(
  view: AksjonaerYear | null,
  evWtToggle: HTMLInputElement,
): void {
  if (!view) return;
  const type = el<HTMLSelectElement>('#ev-type').value;
  const subtypeSelect = el<HTMLSelectElement>('#ev-subtype');
  const subtypeMap: Record<string, Record<string, string>> = {
    stiftelse: view.codes.emisjon_subtypes,
    nyemisjon: view.codes.emisjon_subtypes,
    overdragelse: view.codes.overdragelse_subtypes,
    utbytte: view.codes.utbytte_subtypes,
    fondsemisjon: view.codes.fondsemisjon_subtypes,
    kapitalforhoyelse_palydende: view.codes.kapitalforhoyelse_palydende_subtypes,
    kapitalnedsettelse: view.codes.kapitalnedsettelse_subtypes,
    likvidasjon: view.codes.likvidasjon_subtypes,
    fusjon_tilgang: view.codes.fusjon_tilgang_subtypes,
    fisjon_tilgang: view.codes.fisjon_tilgang_subtypes,
    fusjon_avgang: view.codes.fusjon_avgang_subtypes,
    fisjon_avgang: view.codes.fisjon_avgang_subtypes,
    utfisjonering_palydende: view.codes.utfisjonering_subtypes,
    klasseendring: view.codes.klasseendring_subtypes,
    tilbakebetaling_kapital: view.codes.tilbakebetaling_kapital_subtypes,
  };
  const choices = subtypeMap[type];
  const prevSub = subtypeSelect.value;
  if (choices) {
    subtypeSelect.replaceChildren(
      ...Object.entries(choices).map(([code, label]) => {
        const opt = document.createElement('option');
        opt.value = code;
        opt.textContent = label;
        return opt;
      }),
    );
    if (prevSub && Object.prototype.hasOwnProperty.call(choices, prevSub)) {
      subtypeSelect.value = prevSub;
    }
    show(el('#ev-subtype-wrap'), true);
  } else {
    subtypeSelect.replaceChildren();
    show(el('#ev-subtype-wrap'), false);
  }

  show(el('#ev-class-wrap'), view.classes.length > 1);

  const needsShares = [
    'stiftelse',
    'nyemisjon',
    'splitt',
    'spleis',
    'fondsemisjon',
    'likvidasjon',
    'fusjon_tilgang',
    'fisjon_tilgang',
    'fusjon_avgang',
    'fisjon_avgang',
    'klasseendring',
  ].includes(type);
  const needsPar = [
    'stiftelse',
    'nyemisjon',
    'splitt',
    'spleis',
    'fondsemisjon',
    'kapitalforhoyelse_palydende',
    'kapitalnedsettelse',
    'fusjon_tilgang',
    'fisjon_tilgang',
    'fusjon_avgang',
    'fisjon_avgang',
    'utfisjonering_palydende',
    'klasseendring',
  ].includes(type);
  const needsAmount = [
    'stiftelse',
    'nyemisjon',
    'utbytte',
    'fondsemisjon',
    'kapitalforhoyelse_palydende',
    'kapitalnedsettelse',
    'likvidasjon',
    'fusjon_tilgang',
    'fisjon_tilgang',
    'fusjon_avgang',
    'fisjon_avgang',
    'utfisjonering_palydende',
    'klasseendring',
    'tilbakebetaling_kapital',
  ].includes(type);
  const needsPremium = [
    'stiftelse',
    'nyemisjon',
    'kapitalforhoyelse_palydende',
    'fusjon_tilgang',
    'fisjon_tilgang',
  ].includes(type);
  const needsPerShare = [
    'utbytte',
    'fondsemisjon',
    'kapitalforhoyelse_palydende',
    'kapitalnedsettelse',
    'utfisjonering_palydende',
    'likvidasjon',
    'fusjon_avgang',
    'fisjon_avgang',
  ].includes(type);
  const needsRestructure = [
    'fusjon_tilgang',
    'fisjon_tilgang',
    'fusjon_avgang',
    'fisjon_avgang',
    'utfisjonering_palydende',
    'kapitalforhoyelse_palydende',
    'klasseendring',
  ].includes(type);
  const needsParent = [
    'fusjon_tilgang',
    'fisjon_tilgang',
    'fusjon_avgang',
    'fisjon_avgang',
    'utfisjonering_palydende',
  ].includes(type);

  show(el('#ev-shares-wrap'), needsShares);
  show(el('#ev-par-wrap'), needsPar);
  show(el('#ev-amount-wrap'), needsAmount);
  show(el('#ev-premium-wrap'), needsPremium);
  show(el('#ev-pershare-wrap'), needsPerShare);
  show(el('#ev-restructure-block'), needsRestructure);
  show(el('#ev-parent-block'), needsParent);

  const hasForeignHolder = view.shareholders.some(
    (h) => h.kind === 'utenlandsk' || h.country_code !== 'NO',
  );
  show(el('#ev-wt-toggle-wrap'), type === 'utbytte');
  if (type === 'utbytte' && hasForeignHolder) {
    evWtToggle.checked = true;
  } else if (type !== 'utbytte') {
    evWtToggle.checked = false;
  }

  const splitBtn = el<HTMLButtonElement>('#ev-split-btn');
  if (type === 'stiftelse' || type === 'nyemisjon') {
    splitBtn.textContent = 'Fordel likt';
    show(splitBtn, view.shareholders.length > 1);
  } else if (type === 'utbytte') {
    splitBtn.textContent = 'Fordel etter eierandel';
    show(splitBtn, view.shareholders.length > 0);
  } else {
    show(splitBtn, false);
  }

  const isOutgoing = ['fusjon_avgang', 'fisjon_avgang', 'utfisjonering_palydende'].includes(type);
  el('#ev-cp-orgnr-label').textContent = isOutgoing
    ? 'Overtakende selskaps org.nr. (9 siffer)'
    : 'Overdragende selskaps org.nr. (9 siffer)';
}

export function syncLineConditionalFields(evWtToggle: HTMLInputElement): void {
  const type = el<HTMLSelectElement>('#ev-type').value;
  const subtype = el<HTMLSelectElement>('#ev-subtype').value;
  const showContinuity = type === 'overdragelse' && CONTINUITY_SUBTYPES.has(subtype);
  const showWt = type === 'utbytte' && evWtToggle.checked;

  for (const row of el('#ev-lines').querySelectorAll<HTMLElement>('.line-row')) {
    for (const node of row.querySelectorAll<HTMLElement>('[data-cond="continuity"]')) {
      show(node, showContinuity);
      // Scrub sensitive counterparty national ID / orgnr when hidden so PII never lingers in DOM or submits silently.
      if (!showContinuity) {
        for (const inp of node.querySelectorAll<HTMLInputElement>('input')) {
          inp.value = '';
        }
      }
    }
    for (const node of row.querySelectorAll<HTMLElement>('[data-cond="wt"]')) {
      show(node, showWt);
    }
  }
}

export function addEventLineRow(
  view: AksjonaerYear | null,
  evWtToggle: HTMLInputElement,
  preset?: {
    shareholderId?: number;
    shares?: string;
    amount?: string;
  },
): void {
  if (!view) return;
  const type = el<HTMLSelectElement>('#ev-type').value;
  const row = document.createElement('div');
  row.className = 'line-row';

  const holderWrap = document.createElement('label');
  holderWrap.className = 'field';
  const holderLbl = document.createElement('span');
  holderLbl.textContent = 'Aksjonær';
  const holderSel = document.createElement('select');
  holderSel.dataset.field = 'shareholder_id';
  holderSel.replaceChildren(
    ...view.shareholders.map((h) => {
      const opt = document.createElement('option');
      opt.value = String(h.id);
      opt.textContent = h.name;
      markNoTranslate(opt);
      return opt;
    }),
  );
  if (preset?.shareholderId !== undefined) {
    holderSel.value = String(preset.shareholderId);
  }
  holderWrap.append(holderLbl, holderSel);
  row.append(holderWrap);

  if (type === 'overdragelse') {
    const roleWrap = document.createElement('label');
    roleWrap.className = 'field';
    const roleLbl = document.createElement('span');
    roleLbl.textContent = 'Rolle';
    const roleSel = document.createElement('select');
    roleSel.dataset.field = 'role';
    const optIn = document.createElement('option');
    optIn.value = 'mottaker';
    optIn.textContent = 'Kjøper / mottaker';
    const optOut = document.createElement('option');
    optOut.value = 'avgiver';
    optOut.textContent = 'Selger / avgiver';
    roleSel.append(optIn, optOut);
    roleWrap.append(roleLbl, roleSel);
    row.append(roleWrap);
  }

  const sharesWrap = document.createElement('label');
  sharesWrap.className = 'field';
  const sharesLbl = document.createElement('span');
  sharesLbl.textContent = type === 'utbytte' ? 'Antall aksjer (for utbyttet)' : 'Antall aksjer';
  const sharesInp = document.createElement('input');
  sharesInp.type = 'number';
  sharesInp.min = '0';
  sharesInp.value =
    preset?.shares !== undefined
      ? preset.shares
      : type === 'utbytte' && holderSel.value
        ? String(closingSharesForHolder(view, Number(holderSel.value)))
        : '0';
  sharesInp.dataset.field = 'shares';
  sharesWrap.append(sharesLbl, sharesInp);
  row.append(sharesWrap);

  const amtWrap = document.createElement('label');
  amtWrap.className = 'field';
  const amtLbl = document.createElement('span');
  amtLbl.textContent = 'Beløp (kr)';
  const amtInp = document.createElement('input');
  amtInp.type = 'text';
  amtInp.inputMode = 'decimal';
  if (preset?.amount !== undefined) amtInp.value = preset.amount;
  amtInp.dataset.field = 'amount';
  amtWrap.append(amtLbl, amtInp);
  row.append(amtWrap);

  let amountTouched = Boolean(preset?.amount);
  amtInp.addEventListener('input', () => {
    amountTouched = amtInp.value.trim() !== '';
  });
  if (type === 'stiftelse' || type === 'nyemisjon') {
    sharesInp.addEventListener('input', () => {
      if (amountTouched) return;
      const qty = Number(sharesInp.value || '0');
      const parVal = el<HTMLInputElement>('#ev-par').value.trim();
      const computed = computeExactLineAmount(qty, parVal);
      if (computed) amtInp.value = computed;
    });
  }

  if (type === 'utbytte') {
    holderSel.addEventListener('change', () => {
      const known = closingSharesForHolder(view, Number(holderSel.value));
      if (known > 0) sharesInp.value = String(known);
    });
  }

  if (['stiftelse', 'nyemisjon', 'kapitalforhoyelse_palydende'].includes(type)) {
    const premWrap = document.createElement('label');
    premWrap.className = 'field';
    const premLbl = document.createElement('span');
    premLbl.textContent = 'Overkurs (kr, valgfri)';
    const premInp = document.createElement('input');
    premInp.type = 'text';
    premInp.inputMode = 'decimal';
    premInp.dataset.field = 'paid_in_premium';
    premWrap.append(premLbl, premInp);
    row.append(premWrap);
  }

  if (type === 'overdragelse') {
    const subtype = el<HTMLSelectElement>('#ev-subtype').value;
    const showContinuity = CONTINUITY_SUBTYPES.has(subtype);

    const cpFnrWrap = document.createElement('label');
    cpFnrWrap.className = 'field';
    cpFnrWrap.dataset.cond = 'continuity';
    cpFnrWrap.hidden = !showContinuity;
    const cpFnrLbl = document.createElement('span');
    cpFnrLbl.textContent = 'Motparts FNR (kontinuitet)';
    const cpFnrInp = document.createElement('input');
    cpFnrInp.type = 'text';
    cpFnrInp.inputMode = 'numeric';
    cpFnrInp.maxLength = 15;
    cpFnrInp.autocomplete = 'off';
    cpFnrInp.spellcheck = false;
    cpFnrInp.placeholder = '11 siffer (GK/OK/ES)';
    cpFnrInp.dataset.field = 'counterparty_national_id';
    cpFnrWrap.append(cpFnrLbl, cpFnrInp);
    row.append(cpFnrWrap);

    const cpOrgWrap = document.createElement('label');
    cpOrgWrap.className = 'field';
    cpOrgWrap.dataset.cond = 'continuity';
    cpOrgWrap.hidden = !showContinuity;
    const cpOrgLbl = document.createElement('span');
    cpOrgLbl.textContent = 'Motparts org.nr. (kontinuitet)';
    const cpOrgInp = document.createElement('input');
    cpOrgInp.type = 'text';
    cpOrgInp.inputMode = 'numeric';
    cpOrgInp.maxLength = 12;
    cpOrgInp.autocomplete = 'off';
    cpOrgInp.placeholder = '9 siffer (GK/OK)';
    cpOrgInp.dataset.field = 'counterparty_orgnr';
    cpOrgWrap.append(cpOrgLbl, cpOrgInp);
    row.append(cpOrgWrap);
  }

  if (type === 'utbytte') {
    const showWt = evWtToggle.checked;

    const wtWrap = document.createElement('label');
    wtWrap.className = 'field';
    wtWrap.dataset.cond = 'wt';
    wtWrap.hidden = !showWt;
    const wtLbl = document.createElement('span');
    wtLbl.textContent = 'Kildeskatt (kr, valgfri)';
    const wtInp = document.createElement('input');
    wtInp.type = 'text';
    wtInp.inputMode = 'decimal';
    wtInp.dataset.field = 'withholding_tax';
    wtWrap.append(wtLbl, wtInp);
    row.append(wtWrap);

    const wtRateWrap = document.createElement('label');
    wtRateWrap.className = 'field';
    wtRateWrap.dataset.cond = 'wt';
    wtRateWrap.hidden = !showWt;
    const wtRateLbl = document.createElement('span');
    wtRateLbl.textContent = 'Kildeskatt (%)';
    const wtRateInp = document.createElement('input');
    wtRateInp.type = 'number';
    wtRateInp.min = '0';
    wtRateInp.max = '100';
    wtRateInp.placeholder = '15';
    wtRateInp.dataset.field = 'withholding_tax_rate';
    wtRateWrap.append(wtRateLbl, wtRateInp);
    row.append(wtRateWrap);

    const wtCountryWrap = document.createElement('label');
    wtCountryWrap.className = 'field';
    wtCountryWrap.dataset.cond = 'wt';
    wtCountryWrap.hidden = !showWt;
    const wtCountryLbl = document.createElement('span');
    wtCountryLbl.textContent = 'Kildeskatt land (ISO-2)';
    const wtCountryInp = document.createElement('input');
    wtCountryInp.type = 'text';
    wtCountryInp.maxLength = 2;
    wtCountryInp.placeholder = 'SE';
    wtCountryInp.dataset.field = 'withholding_tax_country';
    wtCountryWrap.append(wtCountryLbl, wtCountryInp);
    row.append(wtCountryWrap);
  }

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn btn-ghost btn-small';
  removeBtn.textContent = 'Fjern';
  removeBtn.addEventListener('click', () => {
    scrubEventLinesPii(row);
    row.remove();
  });
  row.append(removeBtn);

  el('#ev-lines').append(row);
}

export function distributeEventLines(): void {
  const type = el<HTMLSelectElement>('#ev-type').value;
  const rows = Array.from(el('#ev-lines').querySelectorAll<HTMLElement>('.line-row'));
  if (rows.length === 0) return;

  if (type === 'stiftelse' || type === 'nyemisjon') {
    const totalShares = Number(el<HTMLInputElement>('#ev-shares').value || '0');
    const parVal = el<HTMLInputElement>('#ev-par').value.trim();
    const totalAmt = el<HTMLInputElement>('#ev-amount').value.trim();
    if (totalShares <= 0) return;
    const split = allocateSharesEvenly(totalShares, rows.length);
    const amounts = totalAmt ? allocateProportionalMoney(totalAmt, split) : null;
    rows.forEach((row, idx) => {
      const sharesInp = row.querySelector<HTMLInputElement>('[data-field="shares"]');
      const amtInp = row.querySelector<HTMLInputElement>('[data-field="amount"]');
      if (sharesInp) sharesInp.value = String(split[idx]);
      if (amtInp) {
        amtInp.value =
          (amounts ? amounts[idx] : '') || computeExactLineAmount(split[idx], parVal);
      }
    });
    return;
  }

  if (type === 'utbytte') {
    const totalAmt = el<HTMLInputElement>('#ev-amount').value.trim();
    if (!totalAmt) return;
    const weights = rows.map((row) => {
      const sharesInp = row.querySelector<HTMLInputElement>('[data-field="shares"]');
      return Number(sharesInp?.value || '0');
    });
    const amounts = allocateProportionalMoney(totalAmt, weights);
    rows.forEach((row, idx) => {
      const amtInp = row.querySelector<HTMLInputElement>('[data-field="amount"]');
      if (amtInp) amtInp.value = amounts[idx];
    });
  }
}

export function readEventFormPayload(eventForm: HTMLFormElement): ShareEventPayload {
  const fd = new FormData(eventForm);
  const type = String(fd.get('event_type') ?? '');
  const subtype = String(fd.get('subtype') ?? '').trim() || null;
  const dec = (name: string, allowThousandsDot = true): string | null => {
    const raw = String(fd.get(name) ?? '').trim();
    return raw ? normalizeNorwegianDecimal(raw, { allowThousandsDot }) : null;
  };
  const intVal = (name: string): number | null => {
    const raw = String(fd.get(name) ?? '').replace(/\s+/g, '');
    if (!raw) return null;
    if (!/^-?\d+$/.test(raw)) return null;
    const parsed = Number(raw);
    return Number.isSafeInteger(parsed) ? parsed : null;
  };
  const isFieldVisible = (inp: HTMLInputElement | null): boolean =>
    inp !== null && !inp.closest('[hidden]');

  const lines: ShareEventLinePayload[] = [];
  for (const row of el('#ev-lines').querySelectorAll<HTMLElement>('.line-row')) {
    const holderSel = row.querySelector<HTMLSelectElement>('[data-field="shareholder_id"]');
    const roleSel = row.querySelector<HTMLSelectElement>('[data-field="role"]');
    const sharesInp = row.querySelector<HTMLInputElement>('[data-field="shares"]');
    const amtInp = row.querySelector<HTMLInputElement>('[data-field="amount"]');
    const premInp = row.querySelector<HTMLInputElement>('[data-field="paid_in_premium"]');
    const wtInp = row.querySelector<HTMLInputElement>('[data-field="withholding_tax"]');
    const wtRateInp = row.querySelector<HTMLInputElement>('[data-field="withholding_tax_rate"]');
    const wtCountryInp = row.querySelector<HTMLInputElement>(
      '[data-field="withholding_tax_country"]',
    );
    const cpFnrInp = row.querySelector<HTMLInputElement>(
      '[data-field="counterparty_national_id"]',
    );
    const cpOrgInp = row.querySelector<HTMLInputElement>('[data-field="counterparty_orgnr"]');
    if (!holderSel) continue;
    const wtVisible = isFieldVisible(wtInp);
    const cpVisible = isFieldVisible(cpFnrInp);
    const wtRateRaw = wtVisible ? (wtRateInp?.value.replace(/\s+/g, '') ?? '') : '';
    const wtRateParsed = wtRateRaw && /^\d+$/.test(wtRateRaw) ? Number(wtRateRaw) : null;
    const sharesRaw = (sharesInp?.value ?? '0').replace(/\s+/g, '');
    const sharesParsed = /^\d+$/.test(sharesRaw) ? Number(sharesRaw) : Number(sharesRaw || '0');
    lines.push({
      shareholder_id: Number(holderSel.value),
      role: (roleSel?.value as 'mottaker' | 'avgiver') ?? 'mottaker',
      shares: Number.isFinite(sharesParsed) ? sharesParsed : 0,
      amount: amtInp?.value.trim() ? normalizeNorwegianDecimal(amtInp.value) : null,
      paid_in_premium: premInp?.value.trim() ? normalizeNorwegianDecimal(premInp.value) : null,
      withholding_tax:
        wtVisible && wtInp?.value.trim() ? normalizeNorwegianDecimal(wtInp.value) : null,
      withholding_tax_rate: wtRateParsed,
      withholding_tax_country: wtVisible
        ? wtCountryInp?.value.trim().toUpperCase() || null
        : null,
      counterparty_national_id: cpVisible ? cpFnrInp?.value.trim() || null : null,
      counterparty_orgnr: cpVisible ? cpOrgInp?.value.trim() || null : null,
    });
  }

  const details: Record<string, unknown> = {};
  const strField = (name: string): string | null => {
    const raw = String(fd.get(name) ?? '').trim();
    return raw || null;
  };
  const detailPairs: Array<[string, unknown]> = [
    ['counterparty_orgnr', strField('counterparty_orgnr')],
    ['counterparty_share_class', strField('counterparty_share_class')],
    ['counterparty_isin', strField('counterparty_isin')?.toUpperCase() ?? null],
    ['counterparty_shares', intVal('counterparty_shares')],
    ['counterparty_par_value', dec('counterparty_par_value', false)],
    ['parent_orgnr', strField('parent_orgnr')],
    ['parent_share_class', strField('parent_share_class')],
    ['parent_isin', strField('parent_isin')?.toUpperCase() ?? null],
    ['parent_shares', intVal('parent_shares')],
    ['parent_par_value', dec('parent_par_value', false)],
    ['paid_in_capital_change', dec('paid_in_capital_change')],
    ['paid_in_premium_change', dec('paid_in_premium_change')],
    ['event_time', strField('event_time')],
  ];
  for (const [k, v] of detailPairs) {
    if (v !== null && v !== '') details[k] = v;
  }

  return {
    share_class_id: Number(fd.get('share_class_id')),
    event_type: type,
    subtype,
    event_date: String(fd.get('event_date') ?? ''),
    description: String(fd.get('description') ?? '').trim() || null,
    total_shares: intVal('total_shares'),
    par_value_after: dec('par_value_after', false),
    total_amount: dec('total_amount'),
    premium_amount: dec('premium_amount'),
    amount_per_share: dec('amount_per_share', false),
    details: Object.keys(details).length > 0 ? details : null,
    lines,
  };
}
