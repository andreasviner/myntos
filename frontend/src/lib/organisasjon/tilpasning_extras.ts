/**
 * Invoice numbering series, automatic reminder plan (purreplan), and landbruk add-on settings.
 */

import { ApiError, type Company, getInvoiceNumberSeries, getLandbruk, type InvoiceNumberFormat, type InvoiceYearSeparator, type Landbruk, setLandbruk, updateInvoiceNumberSeries } from '../api';
import { getAutoPurringPlan, updateAutoPurringPlan } from '../api_portal';
import { clearStatus, el, setStatus, show } from '../dom';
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
import { buildKidPreview, normalizeKidFormat } from '../kid';
import { validateAutoPurringDays } from '../portal';
import { canInCompany } from '../session';
import { type OrgContext } from './state';

export function createTilpasningExtras(ctx: OrgContext) {
  // --- Fakturanummerering i Tilpasning ---

  const orgSeriesStatus = el<HTMLParagraphElement>('#org-series-status');
  const orgSeriesPreview = el<HTMLDivElement>('#org-series-preview');
  const orgSeriesPreviewNumber = el<HTMLElement>('#org-series-preview-number');
  const orgSeriesPreviewKid = el<HTMLElement>('#org-series-preview-kid');
  const orgSeriesForm = el<HTMLFormElement>('#org-series-form');
  const orgSeriesFmtYear = el<HTMLInputElement>('#org-series-fmt-year');
  const orgSeriesFmtSeq = el<HTMLInputElement>('#org-series-fmt-seq');
  const orgSeriesExampleYear = el<HTMLElement>('#org-series-example-year');
  const orgSeriesExampleSeq = el<HTMLElement>('#org-series-example-seq');
  const orgSeriesPrefixInput = el<HTMLInputElement>('#org-series-prefix-input');
  const orgSeriesPrefixHint = el<HTMLSpanElement>('#org-series-prefix-hint');
  const orgSeriesDigitsSelect = el<HTMLSelectElement>('#org-series-digits-select');
  const orgSeriesSeparatorField = el<HTMLElement>('#org-series-separator-field');
  const orgSeriesSeparatorSelect = el<HTMLSelectElement>('#org-series-separator-select');
  const orgSeriesNextLabel = el<HTMLElement>('#org-series-next-label');
  const orgSeriesNextInput = el<HTMLInputElement>('#org-series-next-input');
  const orgSeriesNextHint = el<HTMLParagraphElement>('#org-series-next-hint');
  const orgSeriesActions = el<HTMLDivElement>('#org-series-actions');
  const orgSeriesSubmit = el<HTMLButtonElement>('#org-series-submit');
  let orgSeriesLoadSeq = 0;

  function selectedOrgSeriesFormat(): InvoiceNumberFormat {
    return orgSeriesFmtSeq.checked ? 'sequential' : 'year_sequence';
  }

  function selectedOrgSeriesSeparator(): InvoiceYearSeparator {
    return orgSeriesSeparatorSelect.value === '' ? '' : '-';
  }

  function populateOrgSeriesDigitsOptions(
    fmt: InvoiceNumberFormat,
    year: number,
    sep: InvoiceYearSeparator,
    desiredDigits: number,
    prefix = '',
  ): void {
    const allowed = fmt === 'year_sequence' ? YEAR_DIGIT_OPTIONS : SEQUENTIAL_DIGIT_OPTIONS;
    orgSeriesDigitsSelect.replaceChildren();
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
      orgSeriesDigitsSelect.append(opt);
    }
    const valid = allowed.includes(desiredDigits as never)
      ? desiredDigits
      : fmt === 'year_sequence'
        ? 4
        : 1;
    orgSeriesDigitsSelect.value = String(valid);
  }

  function syncOrgSeparatorLabels(year: number, digits: number, prefix = ''): void {
    const hyphenOpt =
      orgSeriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value="-"]');
    const noneOpt = orgSeriesSeparatorSelect.querySelector<HTMLOptionElement>('option[value=""]');
    if (hyphenOpt !== null) {
      const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '-', prefix });
      hyphenOpt.textContent = t(`Bindestrek (${ex})`, `Hyphen (${ex})`);
    }
    if (noneOpt !== null) {
      const ex = formatInvoicePreview('year_sequence', 1, year, { digits, separator: '', prefix });
      noneOpt.textContent = t(`Ingen skilletegn (${ex})`, `No separator (${ex})`);
    }
  }

  function renderOrgSeriesPreviewAndBounds(syncControlsFromServer: boolean): void {
    if (ctx.state.orgCurrentSeries === null) {
      show(orgSeriesPreview, false);
      return;
    }
    const writable = ctx.mayWrite();
    const fmt = selectedOrgSeriesFormat();
    const year = ctx.state.orgCurrentSeries.current_year;
    const bounds = modeBounds(ctx.state.orgCurrentSeries, fmt);
    const serverPrefix = normalizeDocumentPrefix(ctx.state.orgCurrentSeries.prefix);
    const canChangePrefix = ctx.state.orgCurrentSeries.can_change_prefix !== false;

    if (syncControlsFromServer) {
      orgSeriesPrefixInput.value = serverPrefix;
      orgSeriesSeparatorSelect.value = ctx.state.orgCurrentSeries.year_separator === '' ? '' : '-';
      populateOrgSeriesDigitsOptions(
        fmt,
        year,
        selectedOrgSeriesSeparator(),
        bounds.digits,
        serverPrefix,
      );
      orgSeriesNextInput.value = String(bounds.nextNumber);
    } else {
      const currentDigits = Number(orgSeriesDigitsSelect.value) || bounds.digits;
      const livePrefix = canChangePrefix
        ? normalizeDocumentPrefix(orgSeriesPrefixInput.value)
        : serverPrefix;
      populateOrgSeriesDigitsOptions(
        fmt,
        year,
        selectedOrgSeriesSeparator(),
        currentDigits,
        livePrefix,
      );
    }

    const activePrefix = canChangePrefix
      ? normalizeDocumentPrefix(orgSeriesPrefixInput.value)
      : serverPrefix;
    const activeDigits = Number(orgSeriesDigitsSelect.value) || bounds.digits;
    const activeSep = selectedOrgSeriesSeparator();
    syncOrgSeparatorLabels(
      year,
      fmt === 'year_sequence' ? activeDigits : ctx.state.orgCurrentSeries.year_digits,
      activePrefix,
    );

    orgSeriesExampleYear.textContent = formatInvoicePreview('year_sequence', 1, year, {
      digits: fmt === 'year_sequence' ? activeDigits : ctx.state.orgCurrentSeries.year_digits,
      separator: fmt === 'year_sequence' ? activeSep : ctx.state.orgCurrentSeries.year_separator,
      prefix: activePrefix,
    });
    const seqPreviewDigits =
      fmt === 'sequential' ? activeDigits : ctx.state.orgCurrentSeries.sequential_digits;
    orgSeriesExampleSeq.textContent =
      seqPreviewDigits > 1 || activePrefix !== ''
        ? `${formatInvoicePreview('sequential', 1, year, { digits: seqPreviewDigits, prefix: activePrefix })}, ${formatInvoicePreview('sequential', 2, year, { digits: seqPreviewDigits, prefix: activePrefix })} …`
        : '1, 2, 3 …';

    show(orgSeriesSeparatorField, fmt === 'year_sequence');
    orgSeriesNextLabel.textContent =
      fmt === 'year_sequence'
        ? t(`Neste løpenummer i ${year}`, `Next sequence number in ${year}`)
        : t('Neste fakturanummer', 'Next invoice number');
    orgSeriesNextInput.min = String(bounds.minimumNextNumber);
    orgSeriesPrefixInput.disabled = !writable || !canChangePrefix;
    orgSeriesPrefixHint.textContent = canChangePrefix
      ? t(
          '1–8 bokstaver eller tall, valgfritt bindestrek til slutt (f.eks. INV- eller FAK-). Kan ikke endres etter første utstedte faktura.',
          '1–8 letters or digits, optional trailing hyphen (e.g. INV- or FAK-). Locked once the first invoice is issued.',
        )
      : t(
          'Prefikset er låst fordi det allerede er utstedt minst ett dokument (bokføringsforskriften § 5-1-3).',
          'Prefix is locked because at least one document has already been issued (Bookkeeping Regulation § 5-1-3).',
        );
    orgSeriesNextInput.disabled = !writable;
    orgSeriesFmtYear.disabled = !writable;
    orgSeriesFmtSeq.disabled = !writable;
    orgSeriesDigitsSelect.disabled = !writable;
    orgSeriesSeparatorSelect.disabled = !writable;
    show(orgSeriesActions, writable);

    const formatOpts = { digits: activeDigits, separator: activeSep, prefix: activePrefix };
    const parsed = Number(orgSeriesNextInput.value.trim());
    const previewSeq =
      Number.isInteger(parsed) && parsed >= bounds.minimumNextNumber ? parsed : bounds.nextNumber;
    const formattedNext = formatInvoicePreview(fmt, previewSeq, year, formatOpts);
    orgSeriesPreviewNumber.textContent = formattedNext;
    const unchanged =
      fmt === ctx.state.orgCurrentSeries.number_format &&
      activePrefix === serverPrefix &&
      previewSeq === ctx.state.orgCurrentSeries.next_number &&
      activeDigits === ctx.state.orgCurrentSeries.sequence_digits &&
      (fmt === 'sequential' || activeSep === ctx.state.orgCurrentSeries.year_separator);
    const primaryAccount =
      ctx.state.selskap?.bank_accounts.find((konto) => konto.is_primary) ??
      ctx.state.selskap?.bank_accounts[0];
    const kidFormat = normalizeKidFormat(primaryAccount?.ocr_kid_format);
    const liveKid = unchanged
      ? ctx.state.orgCurrentSeries.next_payment_reference
      : buildKidPreview(formattedNext, {
          format: kidFormat,
          length: primaryAccount?.ocr_kid_length ?? null,
          modulus: primaryAccount?.ocr_kid_modulus ?? 'mod10',
          prefix: activePrefix,
        });
    orgSeriesPreviewKid.textContent =
      kidFormat === 'unik'
        ? t(`${liveKid} (eksempel, unik per faktura)`, `${liveKid} (sample, unique per invoice)`)
        : liveKid;
    show(orgSeriesPreview, true);
    ctx.actions.paintTilpasningSummarySeries(ctx.state.orgCurrentSeries);

    if (bounds.highestIssued !== null) {
      const highestText = formatInvoicePreview(fmt, bounds.highestIssued, year, formatOpts);
      orgSeriesNextHint.textContent =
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
      orgSeriesNextHint.textContent =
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

  async function loadOrgNumberSeries(company: Company, force = false): Promise<void> {
    if (!canInCompany(company, 'ledger:read')) {
      orgSeriesLoadSeq += 1;
      ctx.state.orgSeriesCompanyId = null;
      ctx.state.orgCurrentSeries = null;
      show(orgSeriesPreview, false);
      show(orgSeriesActions, false);
      ctx.actions.paintTilpasningSummarySeries(null);
      return;
    }
    if (!force && ctx.state.orgSeriesCompanyId === company.id && ctx.state.orgCurrentSeries !== null) {
      renderOrgSeriesPreviewAndBounds(false);
      return;
    }
    const seq = ++orgSeriesLoadSeq;
    const targetCompanyId = company.id;
    try {
      const fetched = await getInvoiceNumberSeries(targetCompanyId);
      if (seq !== orgSeriesLoadSeq || ctx.state.selskap?.id !== targetCompanyId) return;
      ctx.state.orgSeriesCompanyId = targetCompanyId;
      ctx.state.orgCurrentSeries = fetched;
      orgSeriesFmtYear.checked = fetched.number_format === 'year_sequence';
      orgSeriesFmtSeq.checked = fetched.number_format === 'sequential';
      renderOrgSeriesPreviewAndBounds(true);
      ctx.state.orgKidController?.setNextDocumentNumber(
        fetched.next_document_number,
        fetched.prefix ?? '',
      );
    } catch {
      if (seq !== orgSeriesLoadSeq || ctx.state.selskap?.id !== targetCompanyId) return;
      ctx.state.orgCurrentSeries = null;
      show(orgSeriesPreview, false);
      ctx.actions.paintTilpasningSummarySeries(null);
    }
  }

  function wireOrgNumberSeries(): void {
    orgSeriesFmtYear.addEventListener('change', () => {
      clearStatus(orgSeriesStatus);
      renderOrgSeriesPreviewAndBounds(true);
    });
    orgSeriesFmtSeq.addEventListener('change', () => {
      clearStatus(orgSeriesStatus);
      renderOrgSeriesPreviewAndBounds(true);
    });
    orgSeriesDigitsSelect.addEventListener('change', () => {
      clearStatus(orgSeriesStatus);
      renderOrgSeriesPreviewAndBounds(false);
    });
    orgSeriesSeparatorSelect.addEventListener('change', () => {
      clearStatus(orgSeriesStatus);
      renderOrgSeriesPreviewAndBounds(false);
    });
    orgSeriesPrefixInput.addEventListener('input', () => {
      clearStatus(orgSeriesStatus);
      renderOrgSeriesPreviewAndBounds(false);
    });
    orgSeriesNextInput.addEventListener('input', () => {
      renderOrgSeriesPreviewAndBounds(false);
    });

    orgSeriesForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (orgSeriesSubmit.disabled || ctx.state.selskap === null || !ctx.mayWrite() || ctx.state.orgCurrentSeries === null) return;
      clearStatus(orgSeriesStatus);
      const fmt = selectedOrgSeriesFormat();
      const bounds = modeBounds(ctx.state.orgCurrentSeries, fmt);
      const activeDigits = Number(orgSeriesDigitsSelect.value) || bounds.digits;
      const activeSep = selectedOrgSeriesSeparator();
      const canChangePrefix = ctx.state.orgCurrentSeries.can_change_prefix !== false;
      let validatedPrefix: string | undefined = undefined;
      if (canChangePrefix) {
        const checkedPrefix = validateSeriesPrefix(orgSeriesPrefixInput.value);
        if (!checkedPrefix.ok) {
          setStatus(orgSeriesStatus, checkedPrefix.message);
          orgSeriesPrefixInput.focus();
          return;
        }
        validatedPrefix = checkedPrefix.value;
      }
      const checked = validateSeriesInput(
        orgSeriesNextInput.value,
        bounds.minimumNextNumber,
        fmt,
        ctx.state.orgCurrentSeries.current_year,
        {
          digits: activeDigits,
          separator: activeSep,
          prefix: validatedPrefix ?? normalizeDocumentPrefix(ctx.state.orgCurrentSeries.prefix),
        },
      );
      if (!checked.ok) {
        setStatus(orgSeriesStatus, checked.message);
        orgSeriesNextInput.focus();
        return;
      }
      const defaultLabel =
        orgSeriesSubmit.textContent ?? t('Lagre fakturanummerering', 'Save invoice numbering');
      orgSeriesSubmit.disabled = true;
      orgSeriesSubmit.textContent = t('Lagrer …', 'Saving …');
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
      const companyId = ctx.state.selskap.id;
      void updateInvoiceNumberSeries(companyId, payload)
        .then((updated) => {
          if (ctx.state.selskap?.id !== companyId) return;
          ctx.state.orgCurrentSeries = updated;
          orgSeriesFmtYear.checked = updated.number_format === 'year_sequence';
          orgSeriesFmtSeq.checked = updated.number_format === 'sequential';
          renderOrgSeriesPreviewAndBounds(true);
          ctx.state.orgKidController?.setNextDocumentNumber(
            updated.next_document_number,
            updated.prefix ?? '',
          );
          setStatus(
            orgSeriesStatus,
            t(
              `Fakturanummereringen er oppdatert. Neste dokument får nummer ${updated.next_document_number}.`,
              `Invoice numbering updated. The next document will be numbered ${updated.next_document_number}.`,
            ),
            'ok',
          );
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== companyId) return;
          setStatus(
            orgSeriesStatus,
            error instanceof ApiError
              ? error.message
              : t(
                  'Kunne ikke oppdatere fakturanummereringen.',
                  'Could not update invoice numbering.',
                ),
          );
        })
        .finally(() => {
          orgSeriesSubmit.textContent = defaultLabel;
          orgSeriesSubmit.disabled = false;
        });
    });
  }

  // --- Automatisk purreplan i Tilpasning ---

  const orgPurreplanStatus = el<HTMLParagraphElement>('#org-purreplan-status');
  const orgPurreplanForm = el<HTMLFormElement>('#org-purreplan-form');
  const orgPlanEnabled = el<HTMLInputElement>('#org-plan-enabled');
  const orgPlanReminderDays = el<HTMLInputElement>('#org-plan-reminder-days');
  const orgPlanPurringDays = el<HTMLInputElement>('#org-plan-purring-days');
  const orgPlanInkassoDays = el<HTMLInputElement>('#org-plan-inkasso-days');
  const orgPlanInterest = el<HTMLInputElement>('#org-plan-interest');
  const orgPlanAutoEmail = el<HTMLInputElement>('#org-plan-auto-email');
  const orgPurreplanActions = el<HTMLDivElement>('#org-purreplan-actions');
  const orgSavePurreplanBtn = el<HTMLButtonElement>('#org-save-purreplan-btn');
  let orgPurreplanLoadSeq = 0;

  function syncOrgPurreplanWritable(): void {
    const writable = ctx.mayWrite();
    orgPlanEnabled.disabled = !writable;
    orgPlanReminderDays.disabled = !writable;
    orgPlanPurringDays.disabled = !writable;
    orgPlanInkassoDays.disabled = !writable;
    orgPlanInterest.disabled = !writable;
    orgPlanAutoEmail.disabled = !writable;
    show(orgPurreplanActions, writable);
  }

  async function loadOrgPurreplan(company: Company, force = false): Promise<void> {
    syncOrgPurreplanWritable();
    if (!canInCompany(company, 'ledger:read')) {
      orgPurreplanLoadSeq += 1;
      ctx.state.orgPurreplanCompanyId = null;
      return;
    }
    if (!force && ctx.state.orgPurreplanCompanyId === company.id) return;
    const seq = ++orgPurreplanLoadSeq;
    const targetCompanyId = company.id;
    try {
      const plan = await getAutoPurringPlan(targetCompanyId);
      if (seq !== orgPurreplanLoadSeq || ctx.state.selskap?.id !== targetCompanyId) return;
      ctx.state.orgPurreplanCompanyId = targetCompanyId;
      orgPlanEnabled.checked = plan.enabled;
      orgPlanReminderDays.value = String(plan.reminder_days_after_due);
      orgPlanPurringDays.value = String(plan.purring_days_after_due);
      orgPlanInkassoDays.value = String(plan.inkassovarsel_days_after_due);
      orgPlanInterest.checked = plan.include_default_interest;
      orgPlanAutoEmail.checked = plan.auto_email_via_eea;
      syncOrgPurreplanWritable();
      ctx.actions.paintTilpasningSummaryPurreplan(plan);
    } catch (error: unknown) {
      if (seq !== orgPurreplanLoadSeq || ctx.state.selskap?.id !== targetCompanyId) return;
      setStatus(
        orgPurreplanStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke hente purreplanen.', 'Could not load the reminder schedule.'),
      );
    }
  }

  function wireOrgPurreplan(): void {
    orgPurreplanForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (orgSavePurreplanBtn.disabled || ctx.state.selskap === null || !ctx.mayWrite()) return;
      clearStatus(orgPurreplanStatus);

      const reminderDays = Number(orgPlanReminderDays.value);
      const purringDays = Number(orgPlanPurringDays.value);
      const inkassovarselDays = Number(orgPlanInkassoDays.value);
      const err = validateAutoPurringDays({ reminderDays, purringDays, inkassovarselDays });
      if (err) {
        setStatus(orgPurreplanStatus, err);
        return;
      }

      const companyId = ctx.state.selskap.id;
      orgSavePurreplanBtn.disabled = true;
      void updateAutoPurringPlan(companyId, {
        enabled: orgPlanEnabled.checked,
        reminder_days_after_due: reminderDays,
        purring_days_after_due: purringDays,
        inkassovarsel_days_after_due: inkassovarselDays,
        include_default_interest: orgPlanInterest.checked,
        auto_email_via_eea: orgPlanAutoEmail.checked,
      })
        .then((saved) => {
          if (ctx.state.selskap?.id !== companyId) return;
          orgPlanEnabled.checked = saved.enabled;
          orgPlanReminderDays.value = String(saved.reminder_days_after_due);
          orgPlanPurringDays.value = String(saved.purring_days_after_due);
          orgPlanInkassoDays.value = String(saved.inkassovarsel_days_after_due);
          orgPlanInterest.checked = saved.include_default_interest;
          orgPlanAutoEmail.checked = saved.auto_email_via_eea;
          ctx.actions.paintTilpasningSummaryPurreplan(saved);
          setStatus(
            orgPurreplanStatus,
            t('Purreplanen er lagret.', 'Reminder schedule saved.'),
            'ok',
          );
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== companyId) return;
          setStatus(
            orgPurreplanStatus,
            error instanceof ApiError
              ? error.message
              : t('Kunne ikke lagre purreplanen.', 'Could not save the reminder schedule.'),
          );
        })
        .finally(() => {
          orgSavePurreplanBtn.disabled = false;
        });
    });
  }

  // --- Landbruk i Tilpasning ---
  let orgLandbrukLoadSeq = 0;
  let orgLandbrukBusy = false;

  function orgLandbrukStateText(state: Landbruk): string {
    const code = state.industry_code ?? t('ingen', 'none');
    if (state.enabled && state.source === 'naeringskode') {
      return t(
        `Slått på, fordi selskapet er registrert med næringskode ${code}, som er jord- eller skogbruk.`,
        `Enabled because the company is registered with industry code ${code} (agriculture or forestry).`,
      );
    }
    if (state.enabled) return t('Slått på.', 'Enabled.');
    if (state.source === 'valgt') return t('Slått av.', 'Disabled.');
    return t(
      'Av. Selskapet er ikke registrert med næringskode for jordbruk (01) eller skogbruk (02).',
      'Off. The company is not registered with an agriculture (01) or forestry (02) industry code.',
    );
  }

  function showOrgLandbruk(state: Landbruk): void {
    el('#org-landbruk-state').textContent = orgLandbrukStateText(state);
    ctx.actions.setTilpasningSummary(
      'tilpasning-summary-landbruk',
      state.enabled ? t('På', 'On') : t('Av', 'Off'),
      state.enabled,
    );
    show(el('#org-landbruk-links'), state.enabled);
    const may = canInCompany(ctx.state.selskap, 'ledger:chart');
    show(el('#org-landbruk-actions'), may);
    if (!may) return;
    const onBtn = el<HTMLButtonElement>('#org-landbruk-on');
    onBtn.textContent =
      state.enabled && state.missing_accounts.length > 0
        ? t('Legg til landbrukskontoene', 'Add farming accounts')
        : t('Slå på landbruk', 'Enable farming');
    show(onBtn, !state.enabled || state.missing_accounts.length > 0);
    show(el('#org-landbruk-off'), state.enabled);
    show(el('#org-landbruk-auto'), state.source === 'valgt');
  }

  function orgLandbrukResultText(state: Landbruk): string {
    const parts = [
      state.enabled
        ? t('Landbruk er slått på.', 'Farming is enabled.')
        : t('Landbruk er slått av.', 'Farming is disabled.'),
    ];
    if (state.added_accounts.length > 0) {
      parts.push(
        t(
          `${state.added_accounts.length} kontoer er lagt til i kontoplanen.`,
          `${state.added_accounts.length} accounts were added to the chart of accounts.`,
        ),
      );
    }
    if (state.kept_accounts.length > 0) {
      const list = state.kept_accounts.join(', ');
      parts.push(
        state.kept_accounts.length === 1
          ? t(
              `Konto ${list} fantes fra før med et annet navn og er ikke endret. Landbrukstypene som bruker det nummeret, fører dit.`,
              `Account ${list} already existed with a different name and was kept unchanged. Farming types using that number post there.`,
            )
          : t(
              `Kontoene ${list} fantes fra før med et annet navn og er ikke endret. Landbrukstypene som bruker de numrene, fører dit.`,
              `Accounts ${list} already existed with different names and were kept unchanged. Farming types using those numbers post there.`,
            ),
      );
    }
    if (!state.enabled) {
      parts.push(
        t(
          'Kontoene står der fortsatt; deaktiver dem i kontoplanen hvis de er i veien.',
          'The accounts remain in the chart of accounts; deactivate them there if they get in the way.',
        ),
      );
    }
    return parts.join(' ');
  }

  async function loadOrgLandbruk(company: Company, force = false): Promise<void> {
    if (company.orgnr === null || !canInCompany(company, 'ledger:read')) {
      orgLandbrukLoadSeq += 1;
      ctx.state.orgLandbrukCompanyId = null;
      show(el('#org-landbruk-actions'), false);
      show(el('#org-landbruk-links'), false);
      return;
    }
    if (!force && ctx.state.orgLandbrukCompanyId === company.id) return;
    const seq = ++orgLandbrukLoadSeq;
    const targetCompanyId = company.id;
    try {
      const state = await getLandbruk(targetCompanyId);
      if (seq !== orgLandbrukLoadSeq || ctx.state.selskap?.id !== targetCompanyId) return;
      ctx.state.orgLandbrukCompanyId = targetCompanyId;
      showOrgLandbruk(state);
    } catch {
      if (seq !== orgLandbrukLoadSeq || ctx.state.selskap?.id !== targetCompanyId) return;
      el('#org-landbruk-state').textContent = t(
        'Kunne ikke hente status for landbruk.',
        'Could not load farming status.',
      );
    }
  }

  async function switchOrgLandbruk(enabled: boolean | null): Promise<void> {
    if (orgLandbrukBusy || ctx.state.selskap === null || !canInCompany(ctx.state.selskap, 'ledger:chart')) return;
    orgLandbrukBusy = true;
    const buttons = [
      ...document.querySelectorAll<HTMLButtonElement>('#org-landbruk-actions button'),
    ];
    for (const button of buttons) button.disabled = true;
    clearStatus(el('#org-landbruk-status'));
    const companyId = ctx.state.selskap.id;
    try {
      const state = await setLandbruk(companyId, enabled);
      if (ctx.state.selskap?.id !== companyId) return;
      showOrgLandbruk(state);
      setStatus(el('#org-landbruk-status'), orgLandbrukResultText(state), 'ok');
    } catch (error: unknown) {
      if (ctx.state.selskap?.id !== companyId) return;
      setStatus(
        el('#org-landbruk-status'),
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke endret landbruk.', 'Could not update farming settings.'),
      );
    } finally {
      orgLandbrukBusy = false;
      for (const button of buttons) button.disabled = false;
    }
  }

  function wireOrgLandbruk(): void {
    el('#org-landbruk-on').addEventListener('click', () => void switchOrgLandbruk(true));
    el('#org-landbruk-off').addEventListener('click', () => void switchOrgLandbruk(false));
    el('#org-landbruk-auto').addEventListener('click', () => void switchOrgLandbruk(null));
  }

  async function loadTilpasningExtras(company: Company, force = false): Promise<void> {
    await Promise.all([
      loadOrgNumberSeries(company, force),
      loadOrgPurreplan(company, force),
      loadOrgLandbruk(company, force),
    ]);
  }

  return {
    loadOrgNumberSeries,
    wireOrgNumberSeries,
    wireOrgPurreplan,
    wireOrgLandbruk,
    loadTilpasningExtras,
  };
}
