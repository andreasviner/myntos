import { isZeroDecimal, parseOreBigInt } from '../amount';
import {
  ApiError,
  postFeriepengerAdjustment,
  previewFeriepengerAdjustment,
  reverseFeriepengerAdjustment,
  updatePayrollSettings,
  type FeriepengerAdjustmentPreview,
  type PayrollSettings,
} from '../api';
import { createRequestSequence } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, osloToday } from '../format';
import { t } from '../i18n';
import {
  BENEFIT_KIND_OPTIONS,
  DEDUCTION_KIND_OPTIONS,
  PAY_CODE_CATEGORY_OPTIONS,
} from '../hr';
import {
  AGA_ZONE_OPTIONS,
  BANK_KID_WARNING,
  FERIEPENGER_RATE_OPTIONS,
  FORSKUDDSTREKK_2026_INFO,
  MONTH_NAMES,
  NAV_REFUND_KIND_OPTIONS,
  defaultPaydayForPeriod,
  formatAgaZone,
  formatPercent,
  otpDecimalToPercent,
  parseOtpPercentInput,
} from '../lonn';
import { isIsoDateString, parseIntInRange, parseYearInput } from './form_validation';
import {
  cell,
  dataCell,
  mayWrite,
  normalizeDecimal,
  refreshSafely,
  signedKroner,
  syncFeriepengerHints,
  type LonnPageContext,
} from './state';

export interface SettingsAndFeriepengerController {
  populateStaticSelects(): void;
  renderSettings(s: PayrollSettings): void;
  loadFeriepengerAdjustmentPreview(quiet?: boolean): Promise<void>;
}

export function createSettingsAndFeriepengerController(
  ctx: LonnPageContext,
): SettingsAndFeriepengerController {
  const fpAdjPreviewSeq = createRequestSequence();
  let savingSettings = false;
  let postingFpAdj = false;
  let reversingFpAdj = false;

  function populateStaticSelects(): void {
    el('#reform-info').textContent = FORSKUDDSTREKK_2026_INFO;
    el('#bank-kid-warning').textContent = BANK_KID_WARNING;

    const zoneSel = el<HTMLSelectElement>('#set-aga-zone');
    zoneSel.replaceChildren(
      ...AGA_ZONE_OPTIONS.map((z) => {
        const opt = document.createElement('option');
        opt.value = z.code;
        opt.textContent = z.label;
        return opt;
      }),
    );

    const shortFeriepengerLabels: Record<string, string> = {
      '0.1020': '10,2 % (4 uker + 1 dag)',
      '0.1200': '12,0 % (5 uker ferie)',
      '0.1250': '12,5 % (60+, 4 uker + 1 dag)',
      '0.1430': '14,3 % (60+, 5 uker ferie)',
      '0.0000': '0 % (ingen feriepenger)',
    };
    const fpLabel = (value: string, fallback: string): string =>
      shortFeriepengerLabels[value] ?? fallback;

    const fpSel = el<HTMLSelectElement>('#set-fp-rate');
    fpSel.replaceChildren(
      ...FERIEPENGER_RATE_OPTIONS.map((r) => {
        const opt = document.createElement('option');
        opt.value = r.value;
        opt.textContent = fpLabel(r.value, r.label);
        return opt;
      }),
    );

    const empFpSel = el<HTMLSelectElement>('#emp-fp-rate');
    const inheritOpt = document.createElement('option');
    inheritOpt.value = '';
    inheritOpt.textContent = 'Bruk selskapets standard';
    empFpSel.replaceChildren(
      inheritOpt,
      ...FERIEPENGER_RATE_OPTIONS.map((r) => {
        const opt = document.createElement('option');
        opt.value = r.value;
        opt.textContent = fpLabel(r.value, r.label);
        return opt;
      }),
    );
    fpSel.addEventListener('change', syncFeriepengerHints);
    empFpSel.addEventListener('change', syncFeriepengerHints);

    const fpAdjRateSel = el<HTMLSelectElement>('#fp-adj-rate');
    const currentRatesOpt = document.createElement('option');
    currentRatesOpt.value = '';
    currentRatesOpt.textContent = 'Gjeldende satser (ansatte og innstillinger)';
    fpAdjRateSel.replaceChildren(
      currentRatesOpt,
      ...FERIEPENGER_RATE_OPTIONS.map((r) => {
        const opt = document.createElement('option');
        opt.value = r.value;
        opt.textContent = fpLabel(r.value, r.label);
        return opt;
      }),
    );

    const today = osloToday();
    const [osloYearStr, osloMonthStr] = today.split('-');
    const osloYear = Number(osloYearStr);
    const osloMonth = Number(osloMonthStr);
    el<HTMLInputElement>('#run-year').value = String(osloYear);
    el<HTMLInputElement>('#tc-year').value = String(osloYear);
    el<HTMLInputElement>('#fp-adj-year').value = String(osloYear);
    el<HTMLInputElement>('#fp-adj-date').value = today;
    const monthSel = el<HTMLSelectElement>('#run-month');
    monthSel.replaceChildren(
      ...MONTH_NAMES.map((name, idx) => {
        const opt = document.createElement('option');
        opt.value = String(idx + 1);
        opt.textContent = `${idx + 1}. ${name}`;
        return opt;
      }),
    );
    monthSel.value = String(osloMonth);

    const navKindSel = el<HTMLSelectElement>('#nav-kind');
    navKindSel.replaceChildren(
      ...NAV_REFUND_KIND_OPTIONS.map((item) => {
        const opt = document.createElement('option');
        opt.value = item.code;
        opt.textContent = `${item.label} (konto ${item.account})`;
        return opt;
      }),
    );
    el<HTMLInputElement>('#nav-from').value = today;
    el<HTMLInputElement>('#nav-to').value = today;
    el<HTMLInputElement>('#ben-start').value = today;
    el<HTMLInputElement>('#ded-start').value = today;

    const benKindSel = el<HTMLSelectElement>('#ben-kind');
    benKindSel.replaceChildren(
      ...BENEFIT_KIND_OPTIONS.map((item) => {
        const opt = document.createElement('option');
        opt.value = item.code;
        opt.textContent = item.label;
        return opt;
      }),
    );

    const dedKindSel = el<HTMLSelectElement>('#ded-kind');
    dedKindSel.replaceChildren(
      ...DEDUCTION_KIND_OPTIONS.map((item) => {
        const opt = document.createElement('option');
        opt.value = item.code;
        opt.textContent = item.label;
        return opt;
      }),
    );

    const pcCatSel = el<HTMLSelectElement>('#pc-category');
    pcCatSel.replaceChildren(
      ...PAY_CODE_CATEGORY_OPTIONS.map((item) => {
        const opt = document.createElement('option');
        opt.value = item.code;
        opt.textContent = item.label;
        return opt;
      }),
    );
    pcCatSel.value = 'styrehonorar';
    ctx.actions.syncPayCodeCategoryDefaults();
    ctx.actions.syncBenefitFields();
  }

  function syncOtpSettingsFields(): void {
    const enabled = el<HTMLInputElement>('#set-otp-enabled').checked;
    show(el('#set-otp-fields'), enabled);
    if (enabled) {
      const rateInput = el<HTMLInputElement>('#set-otp-rate');
      const val = normalizeDecimal(rateInput.value);
      if (!val || Number(val) <= 0) {
        rateInput.value = '2,0';
      }
    }
  }

  function fpAdjFormKey(): string {
    const year = el<HTMLInputElement>('#fp-adj-year').value.trim();
    const rate = el<HTMLSelectElement>('#fp-adj-rate').value;
    const entryDate = el<HTMLInputElement>('#fp-adj-date').value.trim();
    return `${year}|${rate}|${entryDate}`;
  }

  function syncFpAdjApplyOption(): void {
    const hasExplicitRate = el<HTMLSelectElement>('#fp-adj-rate').value !== '';
    show(el('#fp-adj-apply-wrap'), hasExplicitRate && Boolean(ctx.company && mayWrite(ctx)));
  }

  function syncFpAdjPostButton(): void {
    const postBtn = el<HTMLButtonElement>('#fp-adj-post-btn');
    const validForCurrent =
      ctx.lastFpAdjPreview !== null &&
      ctx.lastFpAdjPreview.can_post &&
      ctx.lastFpAdjPreviewKey === fpAdjFormKey();
    show(postBtn, Boolean(ctx.company && mayWrite(ctx) && validForCurrent));
  }

  function renderSettings(s: PayrollSettings): void {
    ctx.currentSettings = s;
    el('#aga-rate-badge').textContent =
      `${formatAgaZone(s.aga_zone)} · Sats ${formatPercent(s.aga_rate)}`;
    el<HTMLInputElement>('#set-underenhet').value = s.underenhet_orgnr ?? '';
    el<HTMLSelectElement>('#set-aga-zone').value = s.aga_zone;
    el<HTMLSelectElement>('#set-aga-rule').value = s.aga_beregningsregel;
    el<HTMLSelectElement>('#set-fp-rate').value = s.default_feriepenger_rate;
    syncFeriepengerHints();
    const hasOtp = !isZeroDecimal(s.otp_rate, { emptyIsZero: true }) && !s.otp_rate.startsWith('-');
    el<HTMLInputElement>('#set-otp-enabled').checked = hasOtp;
    el<HTMLInputElement>('#set-otp-rate').value = hasOtp
      ? otpDecimalToPercent(s.otp_rate).replace('.', ',')
      : '2,0';
    el<HTMLInputElement>('#set-payday-day').value = String(s.default_payday_day);
    el<HTMLInputElement>('#set-otp-name').value = s.otp_provider_name ?? '';
    el<HTMLInputElement>('#set-otp-orgnr').value = s.otp_provider_orgnr ?? '';
    el<HTMLInputElement>('#set-manual-tax-col').checked = Boolean(s.show_manual_tax_withholding);
    syncOtpSettingsFields();

    const paydayInput = el<HTMLInputElement>('#run-payday');
    if (!paydayInput.value.trim()) {
      const yr = Number(el<HTMLInputElement>('#run-year').value);
      const mo = Number(el<HTMLSelectElement>('#run-month').value);
      const computed = defaultPaydayForPeriod(yr, mo, s.default_payday_day);
      if (computed) paydayInput.value = computed;
    }

    const writable = mayWrite(ctx);
    const missingUnderenhet = !(s.underenhet_orgnr && s.underenhet_orgnr.trim().length > 0);
    show(el('#underenhet-notice'), missingUnderenhet);
    show(el('#settings-actions'), writable);
    show(el('#emp-actions'), writable);
    show(el('#run-form'), writable);
    show(ctx.navForm, writable);
    show(el('#toggle-benefit-form'), writable);
    show(el('#toggle-deduction-form'), writable);
    show(el('#toggle-paycode-form'), writable);
    show(el('#pii-warning'), !s.pii_configured);
    const canFetchSkattekort = writable && s.systembruker_skattekort_klar;
    show(el('#fetch-skattekort-btn'), canFetchSkattekort);
    show(el('#skattekort-year-wrap'), canFetchSkattekort);
    show(
      el('#skattekort-sysuser-hint'),
      writable && s.skattekort_available && !s.systembruker_skattekort_klar,
    );
    for (const input of ctx.settingsForm.querySelectorAll<HTMLInputElement | HTMLSelectElement>(
      'input, select',
    )) {
      input.disabled = !writable;
    }
    syncFpAdjApplyOption();
    syncFpAdjPostButton();
  }

  function renderFeriepengerAdjustmentPreview(prev: FeriepengerAdjustmentPreview): void {
    ctx.lastFpAdjPreview = prev;
    ctx.lastFpAdjPreviewKey = fpAdjFormKey();
    show(el('#fp-adj-preview-box'), true);

    const warnList = el<HTMLUListElement>('#fp-adj-warnings');
    warnList.replaceChildren();
    if (prev.warnings.length > 0) {
      for (const w of prev.warnings) {
        const li = document.createElement('li');
        li.textContent = w;
        warnList.append(li);
      }
      show(warnList, true);
    } else {
      show(warnList, false);
    }

    const summary = el<HTMLDivElement>('#fp-adj-summary');
    summary.replaceChildren();
    const fpDeltaOre = parseOreBigInt(prev.total_feriepenger_delta);
    const agaDeltaOre = parseOreBigInt(prev.total_aga_feriepenger_delta);
    const stats: Array<{ label: string; value: string; cls?: string }> = [
      { label: 'Avsatt hittil i år', value: kroner(prev.total_booked_feriepenger) },
      { label: 'Ny avsetning', value: kroner(prev.total_target_feriepenger) },
      {
        label: 'Justering feriepenger',
        value: signedKroner(prev.total_feriepenger_delta),
        cls:
          fpDeltaOre > 0n
            ? 'fp-adj-delta-pos'
            : fpDeltaOre < 0n
              ? 'fp-adj-delta-neg'
              : undefined,
      },
      {
        label: 'Justering AGA på feriepenger',
        value: signedKroner(prev.total_aga_feriepenger_delta),
        cls:
          agaDeltaOre > 0n
            ? 'fp-adj-delta-pos'
            : agaDeltaOre < 0n
              ? 'fp-adj-delta-neg'
              : undefined,
      },
    ];
    for (const s of stats) {
      const box = document.createElement('div');
      box.className = 'fp-adj-stat';
      const lbl = document.createElement('span');
      lbl.className = 'fp-adj-stat-label';
      lbl.textContent = s.label;
      const val = document.createElement('span');
      val.className = `fp-adj-stat-value${s.cls ? ` ${s.cls}` : ''}`;
      val.textContent = s.value;
      box.append(lbl, val);
      summary.append(box);
    }

    const tbody = el<HTMLTableSectionElement>('#fp-adj-lines-body');
    tbody.replaceChildren();
    for (const ln of prev.lines) {
      const tr = document.createElement('tr');
      const deltaTd = cell(signedKroner(ln.feriepenger_delta), 'num');
      const lineDeltaOre = parseOreBigInt(ln.feriepenger_delta);
      if (lineDeltaOre > 0n) deltaTd.classList.add('fp-adj-delta-pos');
      else if (lineDeltaOre < 0n) deltaTd.classList.add('fp-adj-delta-neg');
      tr.append(
        dataCell(ln.employee_name),
        cell(kroner(ln.feriepenger_basis_ytd), 'num'),
        cell(kroner(ln.booked_feriepenger), 'num'),
        cell(formatPercent(ln.effective_rate), 'num'),
        cell(kroner(ln.target_feriepenger), 'num'),
        deltaTd,
      );
      tbody.append(tr);
    }
    show(el('#fp-adj-table-wrap'), prev.lines.length > 0);

    const vBody = el<HTMLTableSectionElement>('#fp-adj-voucher-body');
    vBody.replaceChildren();
    for (const vl of prev.voucher_lines) {
      const tr = document.createElement('tr');
      tr.append(
        cell(vl.account_number),
        cell(vl.description),
        cell(parseOreBigInt(vl.debit) > 0n ? kroner(vl.debit) : '', 'num'),
        cell(parseOreBigInt(vl.credit) > 0n ? kroner(vl.credit) : '', 'num'),
      );
      vBody.append(tr);
    }
    show(el('#fp-adj-voucher-details'), prev.voucher_lines.length > 0);

    const hBody = el<HTMLTableSectionElement>('#fp-adj-history-body');
    hBody.replaceChildren();
    for (const item of prev.previous_adjustments) {
      const tr = document.createElement('tr');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.dataset.tone = item.is_reversed ? 'warning' : 'positive';
      badge.textContent = item.is_reversed ? 'Reversert' : 'Bokført';
      const statusTd = document.createElement('td');
      statusTd.append(badge);

      const actionTd = document.createElement('td');
      if (!item.is_reversed && mayWrite(ctx)) {
        const revBtn = document.createElement('button');
        revBtn.type = 'button';
        revBtn.className = 'btn btn-secondary btn-small';
        revBtn.textContent = 'Reverser';
        revBtn.addEventListener('click', () => {
          el<HTMLInputElement>('#fp-adj-rev-tx').value = String(item.transaction_pk);
          el('#fp-adj-rev-label').textContent =
            `Begrunnelse for reversering av bilag ${item.voucher_number}`;
          el<HTMLInputElement>('#fp-adj-rev-reason').value = '';
          setStatus(ctx.fpAdjRevStatus, '');
          show(ctx.fpAdjRevForm, true);
          el<HTMLInputElement>('#fp-adj-rev-reason').focus();
        });
        actionTd.append(revBtn);
      }

      tr.append(
        cell(isoDate(item.entry_date)),
        dataCell(item.voucher_number),
        cell(String(item.employee_count), 'num'),
        cell(signedKroner(item.total_feriepenger_delta), 'num'),
        cell(signedKroner(item.total_aga_feriepenger_delta), 'num'),
        statusTd,
        actionTd,
      );
      hBody.append(tr);
    }
    show(el('#fp-adj-history-wrap'), prev.previous_adjustments.length > 0);
    if (!ctx.fpAdjRevForm.hidden) {
      const targetTx = Number(el<HTMLInputElement>('#fp-adj-rev-tx').value);
      const stillEligible = prev.previous_adjustments.some(
        (item) => item.transaction_pk === targetTx && !item.is_reversed,
      );
      if (!stillEligible) {
        show(ctx.fpAdjRevForm, false);
        el<HTMLInputElement>('#fp-adj-rev-tx').value = '';
        el<HTMLInputElement>('#fp-adj-rev-reason').value = '';
        setStatus(ctx.fpAdjRevStatus, '');
      }
    }

    syncFpAdjApplyOption();
    syncFpAdjPostButton();
  }

  async function loadFeriepengerAdjustmentPreview(quiet = false): Promise<void> {
    if (!ctx.company) return;
    const previewBtn = el<HTMLButtonElement>('#fp-adj-preview-btn');
    const year = parseYearInput(el<HTMLInputElement>('#fp-adj-year').value);
    if (year === null) {
      fpAdjPreviewSeq.invalidate();
      previewBtn.disabled = false;
      if (!quiet) {
        setStatus(
          ctx.fpAdjStatus,
          t(
            'Oppgi et gyldig inntektsår mellom 2020 og 2100.',
            'Enter a valid income year between 2020 and 2100.',
          ),
        );
      }
      return;
    }
    const entryDate = el<HTMLInputElement>('#fp-adj-date').value.trim() || null;
    if (entryDate !== null && !isIsoDateString(entryDate)) {
      fpAdjPreviewSeq.invalidate();
      previewBtn.disabled = false;
      if (!quiet) {
        setStatus(
          ctx.fpAdjStatus,
          t(
            'Oppgi en gyldig bokføringsdato (ÅÅÅÅ-MM-DD).',
            'Enter a valid posting date (YYYY-MM-DD).',
          ),
        );
      }
      return;
    }
    const ticket = fpAdjPreviewSeq.next();
    const rateRaw = el<HTMLSelectElement>('#fp-adj-rate').value;
    previewBtn.disabled = true;
    if (!quiet) setStatus(ctx.fpAdjStatus, '');
    try {
      const prev = await previewFeriepengerAdjustment(ctx.company.id, {
        year,
        entry_date: entryDate,
        target_rate: rateRaw || null,
      });
      if (!fpAdjPreviewSeq.isCurrent(ticket)) return;
      if (!entryDate) {
        el<HTMLInputElement>('#fp-adj-date').value = prev.entry_date;
      }
      renderFeriepengerAdjustmentPreview(prev);
      if (
        !quiet &&
        prev.lines.length > 0 &&
        parseOreBigInt(prev.total_feriepenger_delta) === 0n &&
        parseOreBigInt(prev.total_aga_feriepenger_delta) === 0n &&
        prev.warnings.length === 0
      ) {
        setStatus(
          ctx.fpAdjStatus,
          `Feriepengeavsetningen stemmer allerede med valgt sats for ${prev.year}.`,
          'ok',
        );
      }
    } catch (err: unknown) {
      if (!fpAdjPreviewSeq.isCurrent(ticket)) return;
      ctx.lastFpAdjPreview = null;
      ctx.lastFpAdjPreviewKey = null;
      syncFpAdjPostButton();
      if (!quiet) {
        setStatus(
          ctx.fpAdjStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å forhåndsvise feriepengejustering.',
        );
      }
    } finally {
      if (fpAdjPreviewSeq.isCurrent(ticket)) previewBtn.disabled = false;
    }
  }

  el('#set-otp-enabled').addEventListener('change', syncOtpSettingsFields);

  ctx.settingsForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingSettings || !mayWrite(ctx)) return;
    setStatus(ctx.settingsStatus, '');
    const otpEnabled = el<HTMLInputElement>('#set-otp-enabled').checked;
    let otpRateDecimal = '0.0000';
    if (otpEnabled) {
      const parsedOtp = parseOtpPercentInput(el<HTMLInputElement>('#set-otp-rate').value);
      if (!parsedOtp.ok) {
        setStatus(ctx.settingsStatus, parsedOtp.error);
        return;
      }
      otpRateDecimal = parsedOtp.decimal;
    }
    const paydayDay = parseIntInRange(el<HTMLInputElement>('#set-payday-day').value, 1, 31);
    if (paydayDay === null) {
      setStatus(
        ctx.settingsStatus,
        t(
          'Standard utbetalingsdag må være et helt tall mellom 1 og 31.',
          'Default payday must be a whole number between 1 and 31.',
        ),
      );
      return;
    }
    const prevDefaultFpRate = ctx.currentSettings?.default_feriepenger_rate ?? null;
    const btn = el<HTMLButtonElement>('#settings-save');
    savingSettings = true;
    btn.disabled = true;
    void updatePayrollSettings(ctx.company.id, {
      underenhet_orgnr: el<HTMLInputElement>('#set-underenhet').value.trim() || null,
      aga_zone: el<HTMLSelectElement>('#set-aga-zone').value,
      aga_beregningsregel: el<HTMLSelectElement>('#set-aga-rule').value,
      default_feriepenger_rate: el<HTMLSelectElement>('#set-fp-rate').value,
      otp_rate: otpRateDecimal,
      otp_provider_name: otpEnabled
        ? el<HTMLInputElement>('#set-otp-name').value.trim() || null
        : null,
      otp_provider_orgnr: otpEnabled
        ? el<HTMLInputElement>('#set-otp-orgnr').value.trim() || null
        : null,
      default_payday_day: paydayDay,
      show_manual_tax_withholding: el<HTMLInputElement>('#set-manual-tax-col').checked,
    })
      .then((saved) => {
        renderSettings(saved);
        ctx.actions.renderRunOverridesForPeriod();
        ctx.actions.renderRuns(ctx.currentRuns);
        const rateChanged =
          prevDefaultFpRate !== null && prevDefaultFpRate !== saved.default_feriepenger_rate;
        setStatus(
          ctx.settingsStatus,
          rateChanged
            ? 'Lønnsinnstillingene er lagret. Vil du justere allerede bokførte lønnskjøringer i år? Bruk «Etterberegn feriepenger for året» nedenfor.'
            : 'Lønnsinnstillingene er lagret.',
          'ok',
        );
        if (rateChanged) {
          el<HTMLSelectElement>('#fp-adj-rate').value = '';
          syncFpAdjApplyOption();
          void loadFeriepengerAdjustmentPreview(true);
        }
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.settingsStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre lønnsinnstillingene.',
        );
      })
      .finally(() => {
        savingSettings = false;
        btn.disabled = false;
      });
  });

  el<HTMLSelectElement>('#fp-adj-rate').addEventListener('change', () => {
    syncFpAdjApplyOption();
    syncFpAdjPostButton();
    void loadFeriepengerAdjustmentPreview();
  });

  el<HTMLInputElement>('#fp-adj-year').addEventListener('input', syncFpAdjPostButton);
  el<HTMLInputElement>('#fp-adj-year').addEventListener('change', () => {
    const yr = parseYearInput(el<HTMLInputElement>('#fp-adj-year').value);
    const dateInput = el<HTMLInputElement>('#fp-adj-date');
    if (yr !== null) {
      const today = osloToday();
      dateInput.value = Number(today.slice(0, 4)) === yr ? today : `${yr}-12-31`;
    }
    syncFpAdjPostButton();
    void loadFeriepengerAdjustmentPreview();
  });

  el<HTMLInputElement>('#fp-adj-date').addEventListener('input', syncFpAdjPostButton);
  el<HTMLInputElement>('#fp-adj-date').addEventListener('change', () => {
    syncFpAdjPostButton();
    void loadFeriepengerAdjustmentPreview();
  });

  el('#fp-adj-preview-btn').addEventListener('click', () => {
    void loadFeriepengerAdjustmentPreview();
  });

  ctx.fpAdjForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (postingFpAdj || !ctx.company || !mayWrite(ctx)) return;
    if (!ctx.lastFpAdjPreview?.can_post || ctx.lastFpAdjPreviewKey !== fpAdjFormKey()) {
      void loadFeriepengerAdjustmentPreview();
      return;
    }
    const year = parseYearInput(el<HTMLInputElement>('#fp-adj-year').value);
    if (year === null) {
      setStatus(
        ctx.fpAdjStatus,
        t(
          'Oppgi et gyldig inntektsår mellom 2020 og 2100.',
          'Enter a valid income year between 2020 and 2100.',
        ),
      );
      return;
    }
    const rateRaw = el<HTMLSelectElement>('#fp-adj-rate').value;
    const entryDate = el<HTMLInputElement>('#fp-adj-date').value.trim() || null;
    if (entryDate !== null && !isIsoDateString(entryDate)) {
      setStatus(
        ctx.fpAdjStatus,
        t(
          'Oppgi en gyldig bokføringsdato (ÅÅÅÅ-MM-DD).',
          'Enter a valid posting date (YYYY-MM-DD).',
        ),
      );
      return;
    }
    const note = el<HTMLInputElement>('#fp-adj-note').value.trim() || null;
    const applySettings = rateRaw !== '' && el<HTMLInputElement>('#fp-adj-apply-settings').checked;
    const btn = el<HTMLButtonElement>('#fp-adj-post-btn');
    postingFpAdj = true;
    btn.disabled = true;
    setStatus(ctx.fpAdjStatus, '');
    void postFeriepengerAdjustment(ctx.company.id, {
      year,
      entry_date: entryDate,
      target_rate: rateRaw || null,
      apply_rate_to_settings: applySettings,
      note,
    })
      .then(async (res) => {
        el<HTMLInputElement>('#fp-adj-note').value = '';
        setStatus(
          ctx.fpAdjStatus,
          `Feriepengejustering er bokført som bilag ${res.voucher_number} (${signedKroner(res.total_feriepenger_delta)} feriepenger, ${signedKroner(res.total_aga_feriepenger_delta)} AGA).`,
          'ok',
        );
        if (res.settings_updated) {
          await refreshSafely(ctx);
        }
        await loadFeriepengerAdjustmentPreview(true).catch(() => undefined);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.fpAdjStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å bokføre feriepengejusteringen.',
        );
      })
      .finally(() => {
        postingFpAdj = false;
        btn.disabled = false;
      });
  });

  el('#fp-adj-rev-cancel').addEventListener('click', () => {
    show(ctx.fpAdjRevForm, false);
    setStatus(ctx.fpAdjRevStatus, '');
  });

  ctx.fpAdjRevForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (reversingFpAdj || !ctx.company || !mayWrite(ctx)) return;
    const txPk = Number(el<HTMLInputElement>('#fp-adj-rev-tx').value);
    if (!Number.isInteger(txPk) || txPk <= 0) return;
    const reason = el<HTMLInputElement>('#fp-adj-rev-reason').value.trim();
    if (reason.length < 5) {
      setStatus(ctx.fpAdjRevStatus, 'Oppgi en begrunnelse på minst 5 tegn.');
      return;
    }
    const btn = el<HTMLButtonElement>('#fp-adj-rev-submit');
    reversingFpAdj = true;
    btn.disabled = true;
    setStatus(ctx.fpAdjRevStatus, '');
    void reverseFeriepengerAdjustment(ctx.company.id, txPk, reason)
      .then(async (res) => {
        show(ctx.fpAdjRevForm, false);
        setStatus(
          ctx.fpAdjStatus,
          `Feriepengejusteringen er reversert med bilag ${res.reversal_voucher_number}.`,
          'ok',
        );
        await loadFeriepengerAdjustmentPreview(true).catch(() => undefined);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.fpAdjRevStatus,
          err instanceof ApiError
            ? err.message
            : 'Klarte ikke å reversere feriepengejusteringen.',
        );
      })
      .finally(() => {
        reversingFpAdj = false;
        btn.disabled = false;
      });
  });

  return {
    populateStaticSelects,
    renderSettings,
    loadFeriepengerAdjustmentPreview,
  };
}
