/**
 * Page controller for `/mva-registrering/`: rolling 12-month threshold tracking,
 * goal settings, Skatteetaten registration + Brreg sync + activation, and
 * atomic etterfakturering av mva (preview + execute).
 *
 * Delegates § 8-6 tilbakegående avgiftsoppgjør to `./mva_registrering_retro`.
 */

import { parseOreBigInt } from './amount';
import {
  ApiError,
  activateMvaRegistration,
  executeEtterfakturering,
  getMvaRegistration,
  previewEtterfakturering,
  refreshCompany,
  updateMvaGoalSettings,
  type Company,
  type EtterfakturaPreview,
  type MvaRegistrationOverview,
} from './api';
import { createRequestSequence } from './async_guards';
import { currentCompany, loadCompanies } from './company';
import { describeMvaGoal } from './dashboard_goals';
import { el, setStatus, show } from './dom';
import { companyOrgnrLabel, isoDate, kroner } from './format';
import { t } from './i18n';
import { safeExternalHttpsUrl } from './links';
import { createMvaRegDiagController } from './mva_registrering_diag';
import { createRetroController } from './mva_registrering_retro';
import { canInCompany, loadSession, redirectToLogin, setActiveCompany } from './session';

const ETTER_TAX_CODES: ReadonlyArray<{ value: string; labelNb: string; labelEn: string }> = [
  { value: '3', labelNb: '25 % (kode 3)', labelEn: '25 % (code 3)' },
  { value: '31', labelNb: '15 % (kode 31)', labelEn: '15 % (code 31)' },
  { value: '33', labelNb: '12 % (kode 33)', labelEn: '12 % (code 33)' },
];

const ETTER_LINE_TAX_CODES: ReadonlyArray<{ value: string; labelNb: string; labelEn: string }> = [
  ...ETTER_TAX_CODES,
  { value: '5', labelNb: '0 % fritatt (kode 5)', labelEn: '0 % zero-rated (code 5)' },
  { value: '52', labelNb: '0 % utførsel (kode 52)', labelEn: '0 % export (code 52)' },
  { value: '6', labelNb: 'Unntatt mva (kode 6)', labelEn: 'VAT-exempt (code 6)' },
];

export function mountMvaRegistreringPage(): void {
  let company: Company | null = null;
  let overview: MvaRegistrationOverview | null = null;
  let activePreview: {
    documentId: number;
    taxCode: string;
    lineTaxCodes: Record<number, string>;
    preview: EtterfakturaPreview;
  } | null = null;
  const etterPreviewSeq = createRequestSequence();
  let etterExecuting = false;

  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const retro = createRetroController(
    () => company,
    async () => {
      await refresh();
    },
  );
  const diag = createMvaRegDiagController(
    () => company,
    (updated) => {
      if (company === null) return;
      overview = updated;
      renderProgress(company, updated);
      renderActivation(company, updated);
    },
  );

  function renderChecklist(data: MvaRegistrationOverview): void {
    const list = el<HTMLOListElement>('#reg-checklist');
    list.replaceChildren(
      ...data.checklist.map((step, idx) => {
        const li = document.createElement('li');
        li.className = 'check-step';
        if (step.done) li.dataset.state = 'done';
        else if (step.action_needed) li.dataset.state = 'action';

        const num = document.createElement('span');
        num.className = 'check-step-num';
        num.setAttribute('aria-hidden', 'true');
        num.textContent = step.done ? '✓' : String(idx + 1);

        const body = document.createElement('div');
        body.className = 'check-step-body';
        const title = document.createElement('p');
        title.className = 'check-step-title';
        title.textContent = step.title;
        const detail = document.createElement('p');
        detail.className = 'check-step-detail';
        detail.textContent = step.detail;
        body.append(title, detail);

        li.append(num, body);
        return li;
      }),
    );
  }

  function renderProgress(active: Company, data: MvaRegistrationOverview): void {
    const view = describeMvaGoal(data);
    const badge = el<HTMLSpanElement>('#reg-status-badge');
    badge.textContent = view.badgeText;
    badge.dataset.tone = view.tone;

    const progressCard = el<HTMLElement>('#progress-card');
    progressCard.dataset.tone = view.tone;

    el('#reg-turnover').textContent = kroner(data.rolling_12m_turnover);
    el('#reg-threshold').textContent = t(
      `av ${kroner(data.threshold_amount)}`,
      `of ${kroner(data.threshold_amount)}`,
    );
    el('#reg-percent').textContent = `${data.progress_percent} %`;
    el('#reg-right-meta').textContent = view.summaryRight;

    const bar = el('#reg-progress-bar');
    bar.setAttribute('aria-valuenow', String(view.barPercent));
    el<HTMLDivElement>('#reg-progress-fill').style.width = `${view.barPercent}%`;

    el('#reg-window').textContent = t(
      `Rullerende 12 måneder: ${isoDate(data.window_start)} – ${isoDate(data.window_end)}.`,
      `Rolling 12 months: ${isoDate(data.window_start)} – ${isoDate(data.window_end)}.`,
    );

    const crossingEl = el<HTMLParagraphElement>('#reg-crossing-note');
    if (data.crossed_on !== null) {
      crossingEl.textContent =
        data.crossing_invoice_number !== null
          ? t(
              `Grensen ble passert ${isoDate(data.crossed_on)} på faktura ${data.crossing_invoice_number}.`,
              `Threshold crossed on ${isoDate(data.crossed_on)} on invoice ${data.crossing_invoice_number}.`,
            )
          : t(
              `Grensen ble passert ${isoDate(data.crossed_on)}.`,
              `Threshold crossed on ${isoDate(data.crossed_on)}.`,
            );
      show(crossingEl, true);
    } else {
      show(crossingEl, false);
    }

    const draftEl = el<HTMLParagraphElement>('#reg-draft-note');
    if (!data.vat_registered && data.draft_invoices_count > 0) {
      draftEl.textContent = data.draft_would_cross
        ? t(
            `${data.draft_invoices_count} ${data.draft_invoices_count === 1 ? 'åpent utkast' : 'åpne utkast'} (${kroner(data.draft_invoices_total)}) tar omsetningen til ${kroner(data.projected_with_drafts)} og passerer grensen.`,
            `${data.draft_invoices_count} open ${data.draft_invoices_count === 1 ? 'draft' : 'drafts'} (${kroner(data.draft_invoices_total)}) brings turnover to ${kroner(data.projected_with_drafts)}, crossing the threshold.`,
          )
        : t(
            `${data.draft_invoices_count} ${data.draft_invoices_count === 1 ? 'åpent utkast' : 'åpne utkast'} (${kroner(data.draft_invoices_total)}) gir anslått ${kroner(data.projected_with_drafts)} i omsetning.`,
            `${data.draft_invoices_count} open ${data.draft_invoices_count === 1 ? 'draft' : 'drafts'} (${kroner(data.draft_invoices_total)}) projects turnover to ${kroner(data.projected_with_drafts)}.`,
          );
      draftEl.dataset.tone = data.draft_would_cross ? 'warn' : 'neutral';
      show(draftEl, true);
    } else {
      show(draftEl, false);
    }

    const exclEl = el<HTMLParagraphElement>('#reg-excluded-note');
    if (parseOreBigInt(data.excluded_income_12m) > 0n) {
      exclEl.textContent = t(
        `I tillegg er ${kroner(data.excluded_income_12m)} ført på konto 3200–3999 (unntatt/annen inntekt) og ikke talt med i grensen.`,
        `Additionally, ${kroner(data.excluded_income_12m)} is booked to accounts 3200–3999 (exempt/other income) and excluded from the threshold.`,
      );
      show(exclEl, true);
    } else {
      show(exclEl, false);
    }

    const canManage = canInCompany(active, 'organization:manage');
    // Threshold tier and overview-visibility toggles only apply before VAT registration.
    show(el('#goal-settings-bar'), canManage && !data.vat_registered);
    el<HTMLInputElement>('#charitable-toggle').checked = data.charitable_threshold;
    const hideBtn = el<HTMLButtonElement>('#goal-hide-toggle');
    hideBtn.textContent = data.goal_hidden
      ? t('Vis mål på oversikten', 'Show goal on overview')
      : t('Skjul mål', 'Hide goal');

    diag.render(active, data);
    renderChecklist(data);
  }

  function renderActivation(active: Company, data: MvaRegistrationOverview): void {
    const skatteetatenLink = el<HTMLAnchorElement>('#skatteetaten-link');
    const safeSkattUrl = safeExternalHttpsUrl(data.skatteetaten_url);
    if (safeSkattUrl !== null) {
      skatteetatenLink.href = safeSkattUrl;
      show(skatteetatenLink, true);
    } else {
      show(skatteetatenLink, false);
    }
    const canManage = canInCompany(active, 'organization:manage');

    const activeBox = el('#already-registered-box');
    const activateForm = el<HTMLFormElement>('#activate-form');
    const brregBtn = el<HTMLButtonElement>('#brreg-refresh-btn');
    show(brregBtn, canManage);

    if (data.vat_registered) {
      el('#already-registered-text').textContent =
        data.vat_registered_from !== null
          ? t(
              `Selskapet er aktivt mva-registrert fra ${isoDate(data.vat_registered_from)}. Nye fakturaer beregner mva automatisk.`,
              `The company is actively VAT-registered from ${isoDate(data.vat_registered_from)}. New invoices calculate VAT automatically.`,
            )
          : t(
              'Selskapet er aktivt mva-registrert i Myntos.',
              'The company is actively VAT-registered in Myntos.',
            );
      show(activeBox, true);
      show(activateForm, false);
    } else {
      show(activeBox, false);
      show(activateForm, canManage);
      show(el('#activate-readonly-note'), !canManage);
      const fromInput = el<HTMLInputElement>('#activate-from');
      if (fromInput.value === '' && data.suggested_registered_from !== null) {
        fromInput.value = data.suggested_registered_from;
      }
    }
  }

  function renderEtterPreview(preview: EtterfakturaPreview, scrollIntoView = true): void {
    const panel = el('#etter-preview-panel');
    el('#etter-preview-title').textContent = t(
      `Forhåndsvisning for faktura ${preview.original_document_number}`,
      `Preview for invoice ${preview.original_document_number}`,
    );
    el('#etter-preview-docs').textContent = t(
      `Kreditnota ${preview.next_credit_note_number} nulles ut mot opprinnelig faktura, og ny faktura ${preview.next_invoice_number} utstedes med mva.`,
      `Credit note ${preview.next_credit_note_number} cancels the original invoice, and replacement invoice ${preview.next_invoice_number} is issued with VAT.`,
    );
    el('#etter-preview-net').textContent = kroner(preview.new_net_total);
    el('#etter-preview-vat').textContent = kroner(preview.new_vat_total);
    el('#etter-preview-gross').textContent = kroner(preview.new_gross_total);
    el('#etter-preview-paid').textContent = kroner(preview.already_paid_amount);
    el('#etter-preview-remaining').textContent = kroner(preview.remaining_to_pay);

    const linesBody = el<HTMLTableSectionElement>('#etter-preview-lines-body');
    linesBody.replaceChildren();
    for (const line of preview.lines) {
      const tr = document.createElement('tr');

      const descTd = document.createElement('td');
      descTd.textContent = `${line.line_no}. ${line.description}`;

      const codeTd = document.createElement('td');
      const codeSel = document.createElement('select');
      codeSel.setAttribute(
        'aria-label',
        t(`Mva-kode for linje ${line.line_no}`, `VAT code for line ${line.line_no}`),
      );
      for (const opt of ETTER_LINE_TAX_CODES) {
        const o = document.createElement('option');
        o.value = opt.value;
        o.textContent = t(opt.labelNb, opt.labelEn);
        codeSel.append(o);
      }
      if (!ETTER_LINE_TAX_CODES.some((opt) => opt.value === line.tax_code)) {
        const extra = document.createElement('option');
        extra.value = line.tax_code;
        extra.textContent = line.tax_code;
        codeSel.append(extra);
      }
      codeSel.value = line.tax_code;
      codeSel.addEventListener('change', () => {
        if (company === null || activePreview === null || etterExecuting) return;
        if (!canInCompany(company, 'ledger:write')) return;
        const currentDocId = activePreview.documentId;
        const currentTaxCode = activePreview.taxCode;
        const nextLineCodes: Record<number, string> = {
          ...activePreview.lineTaxCodes,
          [line.line_no]: codeSel.value,
        };
        const ticket = etterPreviewSeq.next();
        const execBtn = el<HTMLButtonElement>('#etter-execute-btn');
        codeSel.disabled = true;
        execBtn.disabled = true;
        setStatus(el<HTMLParagraphElement>('#etter-preview-status'), '');
        void previewEtterfakturering(company.id, {
          document_id: currentDocId,
          tax_code: currentTaxCode,
          line_tax_codes: nextLineCodes,
          issue_date: el<HTMLInputElement>('#etter-issue-date').value || null,
          due_date: el<HTMLInputElement>('#etter-due-date').value || null,
        })
          .then((updated) => {
            if (!etterPreviewSeq.isCurrent(ticket)) return;
            if (activePreview === null || activePreview.documentId !== currentDocId) return;
            activePreview = {
              documentId: currentDocId,
              taxCode: currentTaxCode,
              lineTaxCodes: nextLineCodes,
              preview: updated,
            };
            renderEtterPreview(updated, false);
          })
          .catch((err: unknown) => {
            if (!etterPreviewSeq.isCurrent(ticket)) return;
            codeSel.value = line.tax_code;
            execBtn.disabled = !(activePreview?.preview.can_proceed ?? false);
            setStatus(
              el<HTMLParagraphElement>('#etter-preview-status'),
              err instanceof ApiError
                ? err.message
                : t(
                    'Kunne ikke oppdatere forhåndsvisningen.',
                    'Could not refresh the preview.',
                  ),
            );
          })
          .finally(() => {
            codeSel.disabled = false;
          });
      });
      codeTd.append(codeSel);

      const netTd = document.createElement('td');
      netTd.className = 'num';
      netTd.textContent = kroner(line.net_amount);

      const vatTd = document.createElement('td');
      vatTd.className = 'num';
      vatTd.textContent = kroner(line.vat_amount);

      const grossTd = document.createElement('td');
      grossTd.className = 'num';
      grossTd.textContent = kroner(line.gross_amount);

      tr.append(descTd, codeTd, netTd, vatTd, grossTd);
      linesBody.append(tr);
    }
    show(el('#etter-preview-lines-wrap'), preview.lines.length > 0);

    el<HTMLInputElement>('#etter-issue-date').value = preview.issue_date;
    el<HTMLInputElement>('#etter-due-date').value = preview.due_date;
    el<HTMLTextAreaElement>('#etter-note-input').value = preview.note_preview;

    const findingsList = el<HTMLUListElement>('#etter-preview-findings');
    const allFindings = [...preview.blocking, ...preview.warnings];
    findingsList.replaceChildren(
      ...allFindings.map((f) => {
        const li = document.createElement('li');
        li.dataset.severity = f.severity;
        li.textContent = `${f.message} (${f.rule})`;
        return li;
      }),
    );
    show(findingsList, allFindings.length > 0);

    const execBtn = el<HTMLButtonElement>('#etter-execute-btn');
    execBtn.disabled = !preview.can_proceed;
    setStatus(el<HTMLParagraphElement>('#etter-preview-status'), '');
    show(panel, true);
    if (scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  function renderEtterfakturering(active: Company, data: MvaRegistrationOverview): void {
    const canWrite = canInCompany(active, 'ledger:write');
    show(el('#etter-not-registered-note'), !data.vat_registered && data.etterfakturering_candidates.length > 0);

    const tbody = el<HTMLTableSectionElement>('#etter-candidates-body');
    tbody.replaceChildren();

    for (const cand of data.etterfakturering_candidates) {
      const tr = document.createElement('tr');

      const numTd = document.createElement('td');
      const numStrong = document.createElement('strong');
      numStrong.className = 'num';
      numStrong.textContent = cand.document_number;
      numTd.append(numStrong);
      if (cand.is_crossing_invoice) {
        const pill = document.createElement('span');
        pill.className = 'inline-pill';
        pill.textContent = t('Kryssingsfaktura', 'Crossing invoice');
        numTd.append(document.createTextNode(' '), pill);
      }

      const dateTd = document.createElement('td');
      dateTd.className = 'num';
      dateTd.textContent = isoDate(cand.issue_date);

      const buyerTd = document.createElement('td');
      buyerTd.textContent = cand.buyer_name;

      const netTd = document.createElement('td');
      netTd.className = 'num';
      netTd.textContent = kroner(cand.net_amount);

      const paidTd = document.createElement('td');
      paidTd.className = 'num';
      paidTd.textContent = kroner(cand.already_paid);

      const rateTd = document.createElement('td');
      const rateSel = document.createElement('select');
      rateSel.setAttribute('aria-label', t('Utgående mva-sats', 'Output VAT rate'));
      rateSel.disabled = !canWrite || !data.vat_registered;
      for (const opt of ETTER_TAX_CODES) {
        const o = document.createElement('option');
        o.value = opt.value;
        o.textContent = t(opt.labelNb, opt.labelEn);
        rateSel.append(o);
      }
      rateTd.append(rateSel);

      const actTd = document.createElement('td');
      actTd.className = 'num';
      if (canWrite) {
        const prevBtn = document.createElement('button');
        prevBtn.type = 'button';
        prevBtn.className = 'btn btn-ghost btn-small';
        prevBtn.textContent = t('Forhåndsvis etterfakturering', 'Preview supplemental VAT');
        prevBtn.disabled = !data.vat_registered;
        prevBtn.addEventListener('click', () => {
          if (etterExecuting || !canInCompany(active, 'ledger:write')) return;
          const ticket = etterPreviewSeq.next();
          prevBtn.disabled = true;
          el<HTMLButtonElement>('#etter-execute-btn').disabled = true;
          setStatus(el<HTMLParagraphElement>('#etter-status'), '');
          void previewEtterfakturering(active.id, {
            document_id: cand.document_id,
            tax_code: rateSel.value,
          })
            .then((preview) => {
              if (!etterPreviewSeq.isCurrent(ticket)) return;
              const lineTaxCodes: Record<number, string> = {};
              for (const ln of preview.lines) {
                lineTaxCodes[ln.line_no] = ln.tax_code;
              }
              activePreview = {
                documentId: cand.document_id,
                taxCode: rateSel.value,
                lineTaxCodes,
                preview,
              };
              renderEtterPreview(preview);
            })
            .catch((err: unknown) => {
              if (!etterPreviewSeq.isCurrent(ticket)) return;
              setStatus(
                el<HTMLParagraphElement>('#etter-status'),
                err instanceof ApiError
                  ? err.message
                  : t('Kunne ikke forhåndsvise etterfakturering.', 'Could not preview supplemental invoicing.'),
              );
            })
            .finally(() => {
              prevBtn.disabled = !data.vat_registered;
            });
        });
        actTd.append(prevBtn);
      }

      tr.append(numTd, dateTd, buyerTd, netTd, paidTd, rateTd, actTd);
      tbody.append(tr);
    }

    show(el('#etter-candidates-wrap'), data.etterfakturering_candidates.length > 0);
    show(el('#etter-candidates-empty'), data.etterfakturering_candidates.length === 0);

    const compBody = el<HTMLTableSectionElement>('#etter-completed-body');
    compBody.replaceChildren();
    for (const done of data.completed_etterfakturaer) {
      const tr = document.createElement('tr');
      const cells = [
        done.original_document_number ?? '–',
        done.replacement_document_number,
        isoDate(done.issue_date),
        done.buyer_name,
        kroner(done.vat_amount),
        kroner(done.gross_amount),
      ];
      cells.forEach((value, idx) => {
        const td = document.createElement('td');
        if (idx !== 3) td.className = 'num';
        td.textContent = value;
        tr.append(td);
      });
      compBody.append(tr);
    }
    show(el('#etter-completed-section'), data.completed_etterfakturaer.length > 0);
  }

  async function refresh(): Promise<void> {
    if (company === null) return;
    setStatus(pageStatus, '');
    try {
      const data = await getMvaRegistration(company.id);
      overview = data;
      if (data.status === 'ikke_aktuelt') {
        show(el('#private-notice'), true);
        show(el('#content'), false);
        return;
      }
      show(el('#private-notice'), false);
      renderProgress(company, data);
      renderActivation(company, data);
      renderEtterfakturering(company, data);
      retro.render(company, data);
      show(el('#content'), true);
    } catch (error: unknown) {
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke hente mva-registreringsstatus.', 'Could not load VAT registration status.'),
      );
    }
  }

  // --- Event wiring ---------------------------------------------------------------

  el<HTMLInputElement>('#charitable-toggle').addEventListener('change', () => {
    if (company === null || !canInCompany(company, 'organization:manage')) return;
    const toggle = el<HTMLInputElement>('#charitable-toggle');
    const settingsStatus = el<HTMLParagraphElement>('#goal-settings-status');
    toggle.disabled = true;
    setStatus(settingsStatus, '');
    void updateMvaGoalSettings(company.id, { charitable_threshold: toggle.checked })
      .then((updated) => {
        overview = updated;
        if (company !== null) {
          renderProgress(company, updated);
          renderActivation(company, updated);
          renderEtterfakturering(company, updated);
          retro.render(company, updated);
        }
      })
      .catch((err: unknown) => {
        toggle.checked = !toggle.checked;
        setStatus(
          settingsStatus,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke oppdatere grensen.', 'Could not update the threshold.'),
        );
      })
      .finally(() => {
        toggle.disabled = false;
      });
  });

  el<HTMLButtonElement>('#goal-hide-toggle').addEventListener('click', () => {
    if (company === null || overview === null || !canInCompany(company, 'organization:manage')) return;
    const btn = el<HTMLButtonElement>('#goal-hide-toggle');
    const settingsStatus = el<HTMLParagraphElement>('#goal-settings-status');
    const nextHidden = !overview.goal_hidden;
    btn.disabled = true;
    setStatus(settingsStatus, '');
    void updateMvaGoalSettings(company.id, { goal_hidden: nextHidden })
      .then((updated) => {
        overview = updated;
        if (company !== null) renderProgress(company, updated);
        setStatus(
          settingsStatus,
          nextHidden
            ? t(
                'Målkortet er skjult på oversikten. Du kan alltid åpne denne siden eller vise det igjen.',
                'The goal card is hidden on the overview. You can always return here or show it again.',
              )
            : t('Målkortet vises på oversikten igjen.', 'The goal card is shown on the overview again.'),
          'ok',
        );
      })
      .catch((err: unknown) => {
        setStatus(
          settingsStatus,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke oppdatere visningen.', 'Could not update visibility.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  el<HTMLButtonElement>('#brreg-refresh-btn').addEventListener('click', () => {
    if (company === null || !canInCompany(company, 'organization:manage')) return;
    const btn = el<HTMLButtonElement>('#brreg-refresh-btn');
    const actStatus = el<HTMLParagraphElement>('#activate-status');
    btn.disabled = true;
    setStatus(actStatus, '');
    void refreshCompany(company.id)
      .then(async (res) => {
        company = res.company;
        setActiveCompany(res.company);
        if (res.company.vat_registered) {
          setStatus(
            actStatus,
            t(
              'Enhetsregisteret viser at selskapet er mva-registrert. Statusen er oppdatert.',
              'Enhetsregisteret confirms the company is VAT-registered. Status has been updated.',
            ),
            'ok',
          );
        } else {
          setStatus(
            actStatus,
            t(
              'Enhetsregisteret viser ikke mva-registrering ennå. Det tar ofte noen virkedager etter vedtak fra Skatteetaten.',
              'Enhetsregisteret does not show VAT registration yet. It can take a few business days after approval from Skatteetaten.',
            ),
          );
        }
        await refresh();
      })
      .catch((err: unknown) => {
        setStatus(
          actStatus,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke hente data fra Enhetsregisteret.', 'Could not refresh from Enhetsregisteret.'),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  el<HTMLFormElement>('#activate-form').addEventListener('submit', (event) => {
    event.preventDefault();
    if (company === null || !canInCompany(company, 'organization:manage')) return;
    const fromVal = el<HTMLInputElement>('#activate-from').value;
    const periodVal = el<HTMLSelectElement>('#activate-period').value;
    const catVal = el<HTMLSelectElement>('#activate-category').value;
    const actStatus = el<HTMLParagraphElement>('#activate-status');
    const submitBtn = el<HTMLButtonElement>('#activate-submit');
    if (fromVal === '') {
      setStatus(actStatus, t('Velg dato for «Registrert fra».', 'Choose a "Registered from" date.'));
      return;
    }
    submitBtn.disabled = true;
    setStatus(actStatus, '');
    void activateMvaRegistration(company.id, {
      vat_registered_from: fromVal,
      vat_period_type: periodVal,
      vat_category: catVal,
    })
      .then(async (updated) => {
        overview = updated;
        if (company !== null) {
          company = {
            ...company,
            vat_registered: true,
            vat_registered_from: updated.vat_registered_from,
          };
          setActiveCompany(company);
        }
        setStatus(
          actStatus,
          t(
            'Mva-registrering er aktivert. Du kan nå etterfakturere mva og føre tilbakegående avgiftsoppgjør.',
            'VAT registration is active. You can now issue supplemental VAT invoices and book § 8-6 input VAT deductions.',
          ),
          'ok',
        );
        await refresh();
      })
      .catch((err: unknown) => {
        setStatus(
          actStatus,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke aktivere mva-registrering.', 'Could not activate VAT registration.'),
        );
      })
      .finally(() => {
        submitBtn.disabled = false;
      });
  });

  el<HTMLButtonElement>('#etter-cancel-btn').addEventListener('click', () => {
    if (etterExecuting) return;
    etterPreviewSeq.invalidate();
    activePreview = null;
    show(el('#etter-preview-panel'), false);
  });

  el<HTMLButtonElement>('#etter-execute-btn').addEventListener('click', () => {
    if (
      company === null ||
      activePreview === null ||
      etterExecuting ||
      !activePreview.preview.can_proceed ||
      !canInCompany(company, 'ledger:write')
    ) {
      return;
    }
    const btn = el<HTMLButtonElement>('#etter-execute-btn');
    const cancelBtn = el<HTMLButtonElement>('#etter-cancel-btn');
    const prevStatus = el<HTMLParagraphElement>('#etter-preview-status');
    const etterStatus = el<HTMLParagraphElement>('#etter-status');
    etterExecuting = true;
    etterPreviewSeq.invalidate();
    btn.disabled = true;
    cancelBtn.disabled = true;
    setStatus(prevStatus, '');
    void executeEtterfakturering(company.id, {
      document_id: activePreview.documentId,
      tax_code: activePreview.taxCode,
      line_tax_codes: activePreview.lineTaxCodes,
      issue_date: el<HTMLInputElement>('#etter-issue-date').value || null,
      due_date: el<HTMLInputElement>('#etter-due-date').value || null,
      note: el<HTMLTextAreaElement>('#etter-note-input').value.trim() || null,
    })
      .then(async (res) => {
        activePreview = null;
        show(el('#etter-preview-panel'), false);
        const transferredMsg =
          parseOreBigInt(res.transferred_payment_amount) > 0n
            ? t(
                ` Tidligere innbetaling på ${kroner(res.transferred_payment_amount)} ble automatisk overført til den nye fakturaen.`,
                ` Prior payment of ${kroner(res.transferred_payment_amount)} was automatically transferred to the new invoice.`,
              )
            : '';
        setStatus(
          etterStatus,
          t(
            `Utstedte kreditnota ${res.credit_note_number} og ny mva-faktura ${res.replacement_document_number}.${transferredMsg}`,
            `Issued credit note ${res.credit_note_number} and replacement VAT invoice ${res.replacement_document_number}.${transferredMsg}`,
          ),
          'ok',
        );
        await refresh();
      })
      .catch((err: unknown) => {
        setStatus(
          prevStatus,
          err instanceof ApiError
            ? err.message
            : t('Kunne ikke fullføre etterfaktureringen.', 'Could not complete supplemental VAT invoicing.'),
        );
        btn.disabled = !(activePreview?.preview.can_proceed ?? false);
      })
      .finally(() => {
        etterExecuting = false;
        cancelBtn.disabled = false;
      });
  });

  diag.wire();
  retro.wire();

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const current = currentCompany(companies);
      if (current === undefined) return;
      company = current;
      el('#orgnr').textContent = companyOrgnrLabel(company.orgnr);
      await refresh();
    } catch (error: unknown) {
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke hentet selskapet.', 'We could not load the company.'),
      );
    } finally {
      el('#loading').hidden = true;
    }
  });
}
