/**
 * Draft form payload reader, form populator, and statement/mapping helpers for
 * `/aarsregnskap/` (RR-0002).
 *
 * Extracted from `src/pages/aarsregnskap.astro` so dividend, FTE, and whole-krone
 * note inputs parse Norwegian numbers cleanly via `number_parse.ts` without ever
 * silently coercing unreadable text to `0` or emitting `-0`.
 */

import type {
  AarsregnskapCustomNote,
  AarsregnskapFilingDocument,
  AarsregnskapFilingStatus,
  AarsregnskapLine,
  AarsregnskapOverview,
  FinancialYearStatus,
  SaveAarsregnskapDraftPayload,
} from './api';
import { isZeroDecimal } from './amount';
import {
  aarsregnskapDocumentFilename,
  aarsregnskapDocumentPath,
  aarsregnskapPdfFilename,
  aarsregnskapPdfPath,
  aarsregnskapXmlFilename,
  aarsregnskapXmlPath,
  documentTypeLabel,
  filingStatusLabel,
  findingActionForAarsregnskap,
  formatBoardMembersText,
  formatWholeKr,
  parseBoardMembersText,
  parseWholeKrInput,
  submissionReadinessText,
  type AarsregnskapPdfKind,
  type AarsregnskapWorkspaceTab,
  type AarsregnskapXmlPart,
} from './aarsregnskap';
import { el, setStatus, show, tableCell as makeCell } from './dom';
import { downloadCompanyBlob } from './faktura/downloads';
import { formatDecimalInput } from './format';
import { isEnglish, t } from './i18n';
import { normalizeNorwegianDecimal, parseNorwegianAmount } from './number_parse';

/**
 * Read a whole-krone integer note field.
 *
 * Empty input defaults to `0`, valid Norwegian integers normalize `-0` to `0`,
 * and non-empty unreadable/fractional input passes through as raw text so
 * server-side validation returns its field error rather than silently saving `0`.
 */
export function parseIntNoteValue(raw: string): number | string {
  const trimmed = raw.trim();
  if (trimmed === '') return 0;
  const normalized = parseNorwegianAmount(trimmed, { decimals: 0 });
  if (normalized === null) return trimmed;
  const parsed = Number(normalized);
  if (!Number.isSafeInteger(parsed)) return trimmed;
  return parsed === 0 ? 0 : parsed;
}

function readIntNoteField(selector: string): number | string {
  return parseIntNoteValue(el<HTMLInputElement>(selector).value);
}

/** Normalise a decimal input string for API payload, turning blank or `-0` into `'0'`. */
export function normalizeNonNegativeDecimalOrPassThrough(raw: string): string {
  const normalized = normalizeNorwegianDecimal(raw, { decimals: 2 });
  if (!normalized) return '0';
  return isZeroDecimal(normalized) ? '0' : normalized;
}

export function wholeKrLabel(value: number | null | undefined): string {
  const formatted = formatWholeKr(value);
  if (formatted === '-') return formatted;
  return isEnglish() ? `NOK ${formatted}` : `${formatted} kr`;
}

/** Format a whole-krone integer or decimal string without routing through floats. */
export function wholeKrLabelFromString(raw: string | null | undefined): string {
  if (raw === null || raw === undefined) return '-';
  const trimmed = raw.trim();
  if (!trimmed) return '-';
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (match === null) return '-';
  const [, sign, whole = '0'] = match;
  const stripped = whole.replace(/^0+(?=\d)/, '');
  const isZero = stripped === '0';
  const grouped = stripped.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  const formatted = `${sign === '-' && !isZero ? '-' : ''}${grouped}`;
  return isEnglish() ? `NOK ${formatted}` : `${formatted} kr`;
}

export function appendCustomNoteRow(
  item: AarsregnskapCustomNote,
  writable: boolean,
  onDirty: () => void,
): void {
  const list = el('#custom-notes-list');
  const wrap = document.createElement('div');
  wrap.className = 'custom-note-item';

  const top = document.createElement('div');
  top.className = 'custom-note-top';
  const titleInput = document.createElement('input');
  titleInput.type = 'text';
  const titleLabel = t('Notetittel', 'Note title');
  titleInput.placeholder = titleLabel;
  titleInput.setAttribute('aria-label', titleLabel);
  titleInput.maxLength = 120;
  titleInput.value = item.tittel;
  titleInput.disabled = !writable;

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn btn-ghost btn-small';
  removeBtn.textContent = t('Fjern', 'Remove');
  removeBtn.hidden = !writable;
  removeBtn.addEventListener('click', () => {
    wrap.remove();
    onDirty();
  });

  top.append(titleInput, removeBtn);

  const textarea = document.createElement('textarea');
  textarea.rows = 3;
  const textLabel = t('Notetekst', 'Note text');
  textarea.placeholder = textLabel;
  textarea.setAttribute('aria-label', textLabel);
  textarea.value = item.tekst;
  textarea.disabled = !writable;

  wrap.append(top, textarea);
  list.append(wrap);
}

export function collectCustomNotes(): AarsregnskapCustomNote[] {
  const items = el('#custom-notes-list').querySelectorAll<HTMLElement>('.custom-note-item');
  const out: AarsregnskapCustomNote[] = [];
  for (const item of items) {
    const title = item.querySelector<HTMLInputElement>('input')?.value.trim() ?? '';
    const text = item.querySelector<HTMLTextAreaElement>('textarea')?.value.trim() ?? '';
    if (title || text) out.push({ tittel: title, tekst: text });
  }
  return out;
}

export function renderStatementTable(
  tbody: HTMLElement,
  lines: AarsregnskapLine[],
  options: { editingPrior: boolean; writable: boolean; priorOverrides: Record<string, number> },
): void {
  tbody.replaceChildren();
  for (const line of lines) {
    const tr = document.createElement('tr');
    if (line.kind === 'sum') tr.className = 'sum-row';
    const labelTd = makeCell(line.label);
    if (line.kind === 'post' && line.accounts && line.accounts.length > 0) {
      const accSpan = document.createElement('span');
      accSpan.className = 'line-accounts';
      const accLabel =
        line.accounts.length === 1 ? t('Konto', 'Account') : t('Kontoer', 'Accounts');
      accSpan.textContent = `${accLabel} ${line.accounts.join(', ')}`;
      labelTd.append(accSpan);
    }
    tr.append(labelTd);
    tr.append(makeCell(line.note_ref ?? '', 'num'));
    tr.append(makeCell(formatWholeKr(line.current), 'num'));

    const priorTd = document.createElement('td');
    priorTd.className = 'num';
    if (options.editingPrior && line.editable_prior && options.writable) {
      const input = document.createElement('input');
      input.type = 'text';
      input.inputMode = 'numeric';
      input.className = 'prior-input';
      input.dataset.priorKey = line.key;
      input.setAttribute(
        'aria-label',
        `${line.label} (${t('fjorår', 'prior year')})`,
      );
      const overrideVal = options.priorOverrides[line.key];
      if (overrideVal !== undefined) {
        input.value = String(overrideVal);
      } else if (line.prior !== null) {
        input.placeholder = String(line.prior);
      } else {
        input.placeholder = '0';
      }
      priorTd.append(input);
    } else {
      priorTd.textContent = formatWholeKr(line.prior);
    }
    tr.append(priorTd);
    tbody.append(tr);
  }
}

export function renderAccountMapping(data: AarsregnskapOverview, writable: boolean): void {
  const assignments = data.account_assignments ?? [];
  const customCount = assignments.filter((a) => a.is_custom).length;
  el('#mapping-summary').textContent =
    customCount > 0
      ? t(
          `Kontomapping til Brønnøysund-linjer (RR-0002-U) (${customCount} tilpasset)`,
          `Account mapping to Brønnøysund lines (RR-0002-U) (${customCount} customised)`,
        )
      : t(
          'Kontomapping til Brønnøysund-linjer (RR-0002-U)',
          'Account mapping to Brønnøysund lines (RR-0002-U)',
        );
  const tbody = el<HTMLTableSectionElement>('#mapping-body');
  tbody.replaceChildren();
  const resOpts = data.available_result_lines ?? [];
  const balOpts = data.available_balance_lines ?? [];

  for (const item of assignments) {
    const tr = document.createElement('tr');
    if (item.is_custom) tr.className = 'mapping-custom';
    tr.append(makeCell(item.account_number));
    tr.append(makeCell(item.description));
    tr.append(makeCell(formatWholeKr(item.amount), 'num'));
    const selTd = document.createElement('td');
    const select = document.createElement('select');
    select.className = 'mapping-select';
    select.dataset.accountNumber = item.account_number;
    select.dataset.defaultKey = item.default_key;
    select.setAttribute('aria-label', `${item.account_number} ${item.description}`);
    select.disabled = !writable;
    const options = item.statement === 'resultat' ? resOpts : balOpts;
    for (const opt of options) {
      const option = document.createElement('option');
      option.value = opt.key;
      option.textContent =
        opt.key === item.default_key
          ? `${opt.label} ${t('(standard)', '(default)')}`
          : opt.label;
      select.append(option);
    }
    select.value = item.mapped_key;
    selTd.append(select);
    tr.append(selTd);
    tbody.append(tr);
  }

  show(el('#mapping-table-wrap'), assignments.length > 0);
  show(el('#mapping-empty'), assignments.length === 0);
  show(el('#mapping-actions'), writable && assignments.length > 0);
}

export function collectAccountMappingOverrides(): Record<string, string> {
  const selects = document.querySelectorAll<HTMLSelectElement>('select.mapping-select');
  const mapping: Record<string, string> = {};
  for (const sel of selects) {
    const acc = sel.dataset.accountNumber;
    const defKey = sel.dataset.defaultKey;
    if (!acc) continue;
    if (sel.value && sel.value !== defKey) mapping[acc] = sel.value;
  }
  return mapping;
}

export function collectPriorOverrides(
  existing: Record<string, number>,
): { ok: true; overrides: Record<string, number | null> } | { ok: false; error: string } {
  const inputs = document.querySelectorAll<HTMLInputElement>('input[data-prior-key]');
  const overrides: Record<string, number | null> = { ...existing };
  for (const input of inputs) {
    const key = input.dataset.priorKey;
    if (!key) continue;
    const raw = input.value.trim();
    if (!raw) {
      delete overrides[key];
    } else {
      const parsed = parseWholeKrInput(raw);
      if (parsed === null) {
        return {
          ok: false,
          error: t(
            `Ugyldig heltall for linjen «${key}»: ${raw}`,
            `Invalid whole number for line "${key}": ${raw}`,
          ),
        };
      }
      overrides[key] = parsed;
    }
  }
  return { ok: true, overrides };
}

export function populateAarsregnskapDraftForm(
  data: AarsregnskapOverview,
  draftForm: HTMLFormElement,
  writable: boolean,
  onDirty: () => void,
): void {
  const d = data.draft;
  el<HTMLInputElement>('#d-approval-date').value = d.approval_date ?? '';
  el<HTMLInputElement>('#d-rep').value = d.confirming_representative ?? '';
  el<HTMLInputElement>('#d-email').value = d.contact_email ?? '';
  el<HTMLInputElement>('#d-dividend').value = formatDecimalInput(d.dividend_proposed ?? '0');
  el<HTMLInputElement>('#d-small').checked = d.small_company;
  el<HTMLInputElement>('#d-no-audit').checked = d.auditor_elected_out;
  el<HTMLInputElement>('#d-ext-prep').checked = d.prepared_by_external_accountant;
  el<HTMLInputElement>('#d-ext-assist').checked = d.external_accountant_assistance;
  el<HTMLInputElement>('#d-parent').checked = d.is_parent;
  el<HTMLInputElement>('#d-winding').checked = d.winding_up_accounts;

  el<HTMLInputElement>('#d-board-date').value = d.board_meeting_date ?? '';
  el<HTMLInputElement>('#d-board-place').value = d.board_place ?? '';
  el<HTMLInputElement>('#d-gm-date').value = d.general_meeting_date ?? '';
  el<HTMLInputElement>('#d-gm-place').value = d.general_meeting_place ?? '';
  el<HTMLInputElement>('#d-gm-chair').value = d.general_meeting_chair ?? '';
  el<HTMLInputElement>('#d-gm-cosigner').value = d.general_meeting_cosigner ?? '';
  el<HTMLTextAreaElement>('#d-board-members').value = formatBoardMembersText(d.board_members);

  const n = data.notes;
  el<HTMLTextAreaElement>('#n-prinsipper').value = n.regnskapsprinsipper;
  el<HTMLInputElement>('#n-usikker-drift').checked = n.usikkerhet_fortsatt_drift;
  el<HTMLTextAreaElement>('#n-usikker-tekst').value = n.usikkerhet_fortsatt_drift_tekst;
  show(el('#n-usikker-wrap'), n.usikkerhet_fortsatt_drift);

  el<HTMLInputElement>('#n-aarsverk').value = formatDecimalInput(n.antall_aarsverk);
  el<HTMLInputElement>('#n-otp-plikt').checked = n.har_otp_plikt;
  el('#n-lonn-summary').textContent = t(
    `Fra regnskapet: Lønn ${wholeKrLabel(n.lonn_aarets)}, arbeidsgiveravgift ` +
      `${wholeKrLabel(n.arbeidsgiveravgift_aarets)}, pensjon ` +
      `${wholeKrLabel(n.pensjon_aarets)}, andre ytelser ` +
      `${wholeKrLabel(n.andre_ytelser_aarets)} (sum ${wholeKrLabel(n.sum_lonnskostnad_aarets)}).`,
    `From the ledger: Salaries ${wholeKrLabel(n.lonn_aarets)}, employer NIC ` +
      `${wholeKrLabel(n.arbeidsgiveravgift_aarets)}, pension ` +
      `${wholeKrLabel(n.pensjon_aarets)}, other benefits ` +
      `${wholeKrLabel(n.andre_ytelser_aarets)} (total ${wholeKrLabel(n.sum_lonnskostnad_aarets)}).`,
  );
  el<HTMLTextAreaElement>('#n-lonn-tekst').value = n.lonnskostnad_fritekst;
  el<HTMLTextAreaElement>('#n-aksje-tekst').value = n.aksjekapital_tekst;

  const fa = n.anleggsmidler;
  el('#n-anlegg-summary').textContent = t(
    `Varige driftsmidler balanseført 31.12: ${wholeKrLabel(fa.tangible_carrying_value)} ` +
      `(årets avskrivning ${wholeKrLabel(fa.tangible_year_depreciation)}). ` +
      `Immaterielle eiendeler 31.12: ${wholeKrLabel(fa.intangible_carrying_value)}.`,
    `Tangible fixed assets carrying value 31 Dec: ${wholeKrLabel(fa.tangible_carrying_value)} ` +
      `(year depreciation ${wholeKrLabel(fa.tangible_year_depreciation)}). ` +
      `Intangible assets 31 Dec: ${wholeKrLabel(fa.intangible_carrying_value)}.`,
  );
  el<HTMLTextAreaElement>('#n-anlegg-tekst').value = n.anleggsmidler_fritekst;

  el('#n-ek-summary').textContent = t(
    `Egenkapital: IB ${wholeKrLabel(n.egenkapital_ib)}, årsresultat ` +
      `${wholeKrLabel(n.egenkapital_aarsresultat)}, utbytte ${wholeKrLabel(n.egenkapital_utbytte)}, ` +
      `UB ${wholeKrLabel(n.egenkapital_ub)}.`,
    `Equity: opening balance ${wholeKrLabel(n.egenkapital_ib)}, net income ` +
      `${wholeKrLabel(n.egenkapital_aarsresultat)}, dividends ${wholeKrLabel(n.egenkapital_utbytte)}, ` +
      `closing balance ${wholeKrLabel(n.egenkapital_ub)}.`,
  );
  el<HTMLTextAreaElement>('#n-skatt-tekst').value = n.skatt_tekst;

  el<HTMLInputElement>('#n-bundne').value = String(n.bundne_bankinnskudd);
  el<HTMLInputElement>('#n-gjeld-5').value = String(n.gjeld_over_fem_aar);
  el<HTMLInputElement>('#n-pant-gjeld').value = String(n.pantstillelser_gjeld);
  el<HTMLInputElement>('#n-pant-verdi').value = String(n.pantsatte_eiendeler_verdi);
  el<HTMLInputElement>('#n-garantier').value = String(n.garantiforpliktelser);
  el<HTMLInputElement>('#n-laan-styret').value = String(n.laan_til_styret);
  el<HTMLInputElement>('#n-laan-dl').value = String(n.laan_til_daglig_leder);
  el<HTMLTextAreaElement>('#n-gjeld-tekst').value = n.gjeld_fritekst;
  el<HTMLTextAreaElement>('#n-laan-tekst').value = n.laan_fritekst;
  el<HTMLTextAreaElement>('#n-ytterligere').value = n.ytterligere_opplysninger;

  el('#custom-notes-list').replaceChildren();
  for (const custom of n.egendefinerte_noter) {
    appendCustomNoteRow(custom, writable, onDirty);
  }

  for (const control of draftForm.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
    'input, textarea',
  )) {
    control.disabled = !writable;
  }
}

export function readAarsregnskapDraftPayload(
  year: number,
  customNotes: AarsregnskapCustomNote[],
): SaveAarsregnskapDraftPayload {
  const dividendRaw = normalizeNonNegativeDecimalOrPassThrough(
    el<HTMLInputElement>('#d-dividend').value,
  );
  const aarsverkRaw = normalizeNonNegativeDecimalOrPassThrough(
    el<HTMLInputElement>('#n-aarsverk').value,
  );

  return {
    aar: year,
    small_company: el<HTMLInputElement>('#d-small').checked,
    is_parent: el<HTMLInputElement>('#d-parent').checked,
    winding_up_accounts: el<HTMLInputElement>('#d-winding').checked,
    auditor_elected_out: el<HTMLInputElement>('#d-no-audit').checked,
    prepared_by_external_accountant: el<HTMLInputElement>('#d-ext-prep').checked,
    external_accountant_assistance: el<HTMLInputElement>('#d-ext-assist').checked,
    approval_date: el<HTMLInputElement>('#d-approval-date').value || null,
    confirming_representative: el<HTMLInputElement>('#d-rep').value.trim() || null,
    contact_email: el<HTMLInputElement>('#d-email').value.trim() || null,
    dividend_proposed: dividendRaw,
    board_meeting_date: el<HTMLInputElement>('#d-board-date').value || null,
    board_place: el<HTMLInputElement>('#d-board-place').value.trim() || null,
    board_members: parseBoardMembersText(el<HTMLTextAreaElement>('#d-board-members').value),
    general_meeting_date: el<HTMLInputElement>('#d-gm-date').value || null,
    general_meeting_place: el<HTMLInputElement>('#d-gm-place').value.trim() || null,
    general_meeting_chair: el<HTMLInputElement>('#d-gm-chair').value.trim() || null,
    general_meeting_cosigner: el<HTMLInputElement>('#d-gm-cosigner').value.trim() || null,
    notes: {
      regnskapsprinsipper: el<HTMLTextAreaElement>('#n-prinsipper').value,
      usikkerhet_fortsatt_drift: el<HTMLInputElement>('#n-usikker-drift').checked,
      usikkerhet_fortsatt_drift_tekst: el<HTMLTextAreaElement>('#n-usikker-tekst').value,
      antall_aarsverk: aarsverkRaw,
      har_otp_plikt: el<HTMLInputElement>('#n-otp-plikt').checked,
      lonnskostnad_fritekst: el<HTMLTextAreaElement>('#n-lonn-tekst').value,
      aksjekapital_tekst: el<HTMLTextAreaElement>('#n-aksje-tekst').value,
      anleggsmidler_fritekst: el<HTMLTextAreaElement>('#n-anlegg-tekst').value,
      skatt_tekst: el<HTMLTextAreaElement>('#n-skatt-tekst').value,
      bundne_bankinnskudd: readIntNoteField('#n-bundne'),
      gjeld_over_fem_aar: readIntNoteField('#n-gjeld-5'),
      pantstillelser_gjeld: readIntNoteField('#n-pant-gjeld'),
      pantsatte_eiendeler_verdi: readIntNoteField('#n-pant-verdi'),
      garantiforpliktelser: readIntNoteField('#n-garantier'),
      laan_til_styret: readIntNoteField('#n-laan-styret'),
      laan_til_daglig_leder: readIntNoteField('#n-laan-dl'),
      gjeld_fritekst: el<HTMLTextAreaElement>('#n-gjeld-tekst').value,
      laan_fritekst: el<HTMLTextAreaElement>('#n-laan-tekst').value,
      ytterligere_opplysninger: el<HTMLTextAreaElement>('#n-ytterligere').value,
      egendefinerte_noter: customNotes,
    },
  };
}

export function localizedFilingStatusLabel(status: AarsregnskapFilingStatus): string {
  if (!isEnglish()) return filingStatusLabel(status);
  const map: Record<AarsregnskapFilingStatus, string> = {
    klargjort: 'Prepared in Altinn (unlocked)',
    laast: 'Locked in Altinn, ready to sign',
    signert: 'Signed and submitted to the Register of Company Accounts',
    mottatt: 'Received with receipt',
    feilet: 'Failed',
  };
  return map[status] ?? filingStatusLabel(status);
}

export function localizedDocumentTypeLabel(docType: string): string {
  if (!isEnglish()) return documentTypeLabel(docType);
  const map: Record<string, string> = {
    hovedskjema: 'Main form (XML)',
    underskjema: 'Company accounts (XML)',
    vedlegg_pdf: 'Attached annual accounts (PDF)',
    kvittering_pdf: 'Altinn receipt (PDF)',
    signatur_json: 'Signature proof (JSON)',
  };
  return map[docType] ?? documentTypeLabel(docType);
}

export function localizedSubmissionReadinessText(data: AarsregnskapOverview): string {
  if (!isEnglish()) return submissionReadinessText(data);
  if (!data.submission_available) {
    return 'Submission to the Brønnøysund Register Centre is not configured in this installation yet. You can still download XML and PDF.';
  }
  if (data.blocked) {
    return 'Resolve the errors at the top of the page before the annual accounts can be submitted to Altinn.';
  }
  if (data.systembruker_approved && data.id_porten_logged_in) {
    return 'Altinn system user and ID-porten are ready. You can prepare with the system user or submit and sign directly with ID-porten.';
  }
  if (data.systembruker_approved) {
    return 'Altinn system user is approved for preparation. Signing requires ID-porten from a board member or managing director.';
  }
  if (data.id_porten_logged_in) {
    return 'You are signed in with ID-porten and can both prepare and sign the annual accounts directly in Altinn.';
  }
  if (data.id_porten_available) {
    return 'You can submit and sign the annual accounts directly with ID-porten (sign-in happens automatically along the way), or connect an Altinn system user under Settings to prepare first.';
  }
  return 'Neither Altinn system user nor ID-porten is available in this installation.';
}

export function renderAarsregnskapBanners(
  data: AarsregnskapOverview,
  opts: {
    brregSubmittedBanner: HTMLElement;
    missingYearBanner: HTMLElement;
    yearMissing: boolean;
    defaultSuggestedYear: number;
    financialYears: readonly FinancialYearStatus[];
    onJumpYear: (targetYear: number) => void;
  },
): void {
  const { brregSubmittedBanner, missingYearBanner } = opts;
  const lastSubmitted = data.brreg_last_submitted_year;
  if (lastSubmitted != null && data.year <= lastSubmitted) {
    brregSubmittedBanner.replaceChildren();
    const text = document.createElement('p');
    text.className = 'banner-text';
    text.textContent =
      data.year === lastSubmitted
        ? t(
            `Årsregnskapet for ${data.year} er allerede registrert som innsendt hos Brønnøysundregistrene. Du trenger ikke sende det inn på nytt med mindre du skal levere en korrigering.`,
            `The annual accounts for ${data.year} are already registered as submitted with the Brønnøysund Register Centre. You do not need to submit again unless filing a correction.`,
          )
        : t(
            `Årsregnskapet for ${data.year} er allerede registrert hos Brønnøysundregistrene (siste innsendte regnskapsår er ${lastSubmitted}). Du trenger ikke sende dette året inn på nytt med mindre du skal levere en korrigering.`,
            `The annual accounts for ${data.year} are already registered with the Brønnøysund Register Centre (latest submitted financial year is ${lastSubmitted}). You do not need to submit this year again unless filing a correction.`,
          );
    brregSubmittedBanner.append(text);
    show(brregSubmittedBanner, true);
  } else {
    brregSubmittedBanner.replaceChildren();
    show(brregSubmittedBanner, false);
  }

  if (opts.yearMissing) {
    missingYearBanner.replaceChildren();
    const text = document.createElement('p');
    text.className = 'banner-text';
    text.textContent = t(
      `Regnskapsåret ${data.year} er ikke opprettet eller importert i Myntos ennå. Hvis du førte ${data.year} i et annet system, kan du importere saldobalanse eller SAF-T under Tidligere regnskapsprogram.`,
      `Financial year ${data.year} has not been opened or imported in Myntos yet. If you kept your ${data.year} books in another system, you can import a trial balance or SAF-T under Previous accounting program.`,
    );
    const actions = document.createElement('div');
    actions.className = 'banner-actions';

    const importLink = document.createElement('a');
    importLink.className = 'btn btn-ghost btn-small';
    importLink.href = '/tidligere-program/';
    importLink.textContent = t('Tidligere regnskapsprogram', 'Previous accounting program');
    actions.append(importLink);

    if (
      opts.defaultSuggestedYear !== data.year &&
      opts.financialYears.some((fy) => fy.year === opts.defaultSuggestedYear)
    ) {
      const jumpBtn = document.createElement('button');
      jumpBtn.type = 'button';
      jumpBtn.className = 'btn btn-primary btn-small';
      jumpBtn.textContent = t(
        `Gå til ${opts.defaultSuggestedYear}`,
        `Go to ${opts.defaultSuggestedYear}`,
      );
      jumpBtn.addEventListener('click', () => {
        opts.onJumpYear(opts.defaultSuggestedYear);
      });
      actions.append(jumpBtn);
    }

    missingYearBanner.append(text, actions);
    show(missingYearBanner, true);
  } else {
    missingYearBanner.replaceChildren();
    show(missingYearBanner, false);
  }
}

export function renderAarsregnskapFindings(
  data: AarsregnskapOverview,
  opts: {
    yearMissing: boolean;
    onOpenTab: (tab: AarsregnskapWorkspaceTab) => void;
  },
): void {
  const errList = el('#errors');
  const noteList = el('#notes');
  errList.replaceChildren();
  noteList.replaceChildren();
  let errs = 0;
  let notes = 0;
  for (const f of data.findings) {
    const li = document.createElement('li');
    const msgSpan = document.createElement('span');
    msgSpan.className = 'finding-msg';
    msgSpan.textContent = f.message;
    li.append(msgSpan);

    const action = findingActionForAarsregnskap(f.code, data.year, opts.yearMissing);
    if (action !== null) {
      if (action.kind === 'link') {
        const link = document.createElement('a');
        link.className = 'finding-action';
        link.href = action.href;
        link.textContent = `${action.label} →`;
        li.append(link);
      } else {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'finding-action';
        btn.textContent = `${action.label} →`;
        btn.addEventListener('click', () => {
          opts.onOpenTab(action.tab);
          if (action.focusSelector) {
            const target = document.querySelector<HTMLElement>(action.focusSelector);
            if (target && !target.hidden && target.offsetParent !== null) {
              target.scrollIntoView({ behavior: 'smooth', block: 'center' });
              target.focus({ preventScroll: true });
            }
          }
        });
        li.append(btn);
      }
    }

    if (f.severity === 'feil') {
      errList.append(li);
      errs += 1;
    } else {
      noteList.append(li);
      notes += 1;
    }
  }
  show(el('#errors-box'), errs > 0);
  show(el('#notes-box'), notes > 0);
}

/** Download an årsregnskap PDF through `requestBlob()` (tenant wall + MIME safety). */
export function downloadAarsregnskapPdf(
  companyId: number,
  year: number,
  doc: AarsregnskapPdfKind,
  trigger: HTMLElement | null,
  statusEl: HTMLElement | null,
): Promise<void> {
  const fallbackError = t('Klarte ikke å laste ned PDF-filen.', 'Could not download the PDF file.');
  let path: string;
  try {
    path = aarsregnskapPdfPath(companyId, year, doc);
  } catch {
    if (statusEl) setStatus(statusEl, fallbackError);
    return Promise.resolve();
  }
  const filename = aarsregnskapPdfFilename(year, doc);
  return downloadCompanyBlob({
    path,
    filename,
    fallbackFilename: filename,
    fallbackError,
    trigger,
    statusEl,
  });
}

/** Download RR-0002 / RR-0002-U XML through `requestBlob()` (tenant wall + MIME neutralization). */
export function downloadAarsregnskapXml(
  companyId: number,
  year: number,
  part: AarsregnskapXmlPart,
  trigger: HTMLElement | null,
  statusEl: HTMLElement | null,
): Promise<void> {
  const fallbackError = t('Klarte ikke å laste ned XML-filen.', 'Could not download the XML file.');
  let path: string;
  try {
    path = aarsregnskapXmlPath(companyId, year, part);
  } catch {
    if (statusEl) setStatus(statusEl, fallbackError);
    return Promise.resolve();
  }
  const filename = aarsregnskapXmlFilename(year, part);
  return downloadCompanyBlob({
    path,
    filename,
    fallbackFilename: filename,
    fallbackError,
    trigger,
    statusEl,
  });
}

/** Download an archived filing document through `requestBlob()` (tenant wall + MIME neutralization). */
export function downloadAarsregnskapDocument(
  companyId: number,
  filingId: number,
  year: number,
  doc: Pick<AarsregnskapFilingDocument, 'document_type' | 'filename'>,
  trigger: HTMLElement | null,
  statusEl: HTMLElement | null,
): Promise<void> {
  const fallbackError = t('Klarte ikke å laste ned dokumentet.', 'Could not download the document.');
  let path: string;
  try {
    path = aarsregnskapDocumentPath(companyId, filingId, doc.document_type);
  } catch {
    if (statusEl) setStatus(statusEl, fallbackError);
    return Promise.resolve();
  }
  const fallbackFilename = aarsregnskapDocumentFilename(year, doc.document_type);
  const filename = aarsregnskapDocumentFilename(year, doc.document_type, doc.filename);
  return downloadCompanyBlob({
    path,
    filename,
    fallbackFilename,
    fallbackError,
    trigger,
    statusEl,
  });
}
