import {
  ApiError,
  deletePayrollRun,
  payslipPdfUrl,
  postPayrollRun,
  reversePayrollRun,
} from '../api';
import type { ExtendedPayrollRun } from '../api_hr';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  buildPayrollPayoutPlan,
  formatAccountNumber,
  formatPeriodLabel,
  openPayrollPayoutCount,
  payrollRunStatusMeta,
} from '../lonn';
import { openPsd2PayDialog } from '../psd2_pay_flow';
import { buildDraftEditorForm } from './draft_editor';
import {
  cell,
  mayManage,
  mayWrite,
  refreshSafely,
  taxAmountCell,
  type LonnPageContext,
} from './state';

export interface RunsController {
  renderRuns(list: ExtendedPayrollRun[]): void;
  renderRunsFromFilter(): void;
  populateRunsYearFilter(runs: ExtendedPayrollRun[]): void;
}

export function createRunsController(ctx: LonnPageContext): RunsController {
  function renderRuns(list: ExtendedPayrollRun[]): void {
    ctx.currentRuns = list;
    const writable = mayWrite(ctx);
    const container = el('#runs-list');
    container.replaceChildren(
      ...list.map((run) => {
        const card = document.createElement('article');
        card.className = 'run-card';

        const head = document.createElement('div');
        head.className = 'run-head';
        const title = document.createElement('strong');
        const flags: string[] = [];
        if (run.is_june_settlement) flags.push('Feriepengeoppgjør');
        if (run.halv_skatt) flags.push('Halv skatt');
        const flagStr = flags.length > 0 ? ` (${flags.join(', ')})` : '';
        title.textContent = `${formatPeriodLabel(run.year, run.month)}${flagStr}`;

        const badgeWrap = document.createElement('div');
        badgeWrap.className = 'run-head-badges';
        const badge = document.createElement('span');
        const st = payrollRunStatusMeta(run.status);
        badge.className = 'badge';
        badge.dataset.tone = st.tone;
        badge.textContent = st.label;
        badgeWrap.append(badge);
        if (run.status === 'bokfort' && run.payment_status?.all_settled) {
          const settledBadge = document.createElement('span');
          settledBadge.className = 'badge';
          settledBadge.dataset.tone = 'positive';
          settledBadge.textContent = t('Betalinger ført', 'Payments recorded');
          badgeWrap.append(settledBadge);
        }

        head.append(title, badgeWrap);
        card.append(head);

        const meta = document.createElement('p');
        meta.className = 'run-meta';
        meta.textContent =
          `Utbetalingsdato: ${isoDate(run.payday)} · ` +
          `Frist forskuddstrekk: ${isoDate(run.forskuddstrekk_due_date)} (konto ${formatAccountNumber(run.skatteetaten_payment_account)}) · ` +
          `Frist AGA: ${isoDate(run.aga_due_date)}`;
        card.append(meta);

        const summary = document.createElement('div');
        summary.className = 'run-summary';
        const travelTotal = (
          Number(run.total_travel_tax_free ?? '0') + Number(run.total_travel_taxable ?? '0')
        ).toFixed(2);
        const items: Array<[string, string]> = [
          ['Bruttolønn', kroner(run.total_gross)],
          ['Forskuddstrekk', kroner(run.total_forskuddstrekk)],
          ['Nettolønn', kroner(run.total_net)],
          ['AGA', kroner(run.total_aga)],
          ['Feriepenger avsatt', kroner(run.total_feriepenger_accrued)],
          ['OTP', kroner(run.total_otp)],
        ];
        if (Number(travelTotal) > 0) {
          items.splice(1, 0, ['Reise / utlegg', kroner(travelTotal)]);
        }
        if (Number(run.total_taxable_benefits ?? '0') > 0) {
          items.splice(1, 0, ['Naturalytelser', kroner(run.total_taxable_benefits ?? '0')]);
        }
        if (Number(run.total_garnishment_deduction ?? '0') > 0) {
          items.splice(3, 0, ['Faste trekk', kroner(run.total_garnishment_deduction ?? '0')]);
        }
        for (const [k, v] of items) {
          const span = document.createElement('span');
          span.textContent = `${k}: ${v}`;
          summary.append(span);
        }
        card.append(summary);

        if (run.travel_claims && run.travel_claims.length > 0) {
          const tcMeta = document.createElement('p');
          tcMeta.className = 'run-meta';
          tcMeta.textContent =
            'Inkluderte reiseregninger: ' +
            run.travel_claims
              .map((c) => `#${c.claim_number} ${c.title} (${kroner(c.total_amount)})`)
              .join(', ');
          card.append(tcMeta);
        }

        if (run.reversal_reason) {
          const revNote = document.createElement('p');
          revNote.className = 'run-meta';
          revNote.textContent = `Reverseringsbegrunnelse: ${run.reversal_reason}`;
          card.append(revNote);
        }

        const scroll = document.createElement('div');
        scroll.className = 'table-scroll';
        const table = document.createElement('table');
        table.className = 'data';
        const thead = document.createElement('thead');
        const htr = document.createElement('tr');
        for (const [label, cls] of [
          ['Ansatt', ''],
          ['Bruttolønn', 'num'],
          ['Forskuddstrekk', 'num'],
          ['Nettolønn', 'num'],
          ['Lønnsslipp', ''],
        ]) {
          const th = document.createElement('th');
          if (cls) th.className = cls;
          th.textContent = label;
          htr.append(th);
        }
        thead.append(htr);
        const tbody = document.createElement('tbody');
        for (const ln of run.lines) {
          const tr = document.createElement('tr');
          tr.append(
            cell(`${ln.employee_name} (${ln.fnr_masked})`),
            cell(kroner(ln.gross_salary), 'num'),
            taxAmountCell(ln.forskuddstrekk, ln.extra_forskuddstrekk),
            cell(kroner(ln.net_pay), 'num'),
          );
          const tdPdf = document.createElement('td');
          if (run.status === 'bokfort') {
            const pdfLink = document.createElement('a');
            pdfLink.className = 'btn btn-ghost btn-small';
            pdfLink.href = payslipPdfUrl(ctx.company.id, run.id, ln.id);
            pdfLink.textContent = 'Lønnsslipp PDF';
            tdPdf.append(pdfLink);
          } else if (run.status === 'reversert') {
            tdPdf.textContent = 'Reversert';
          } else {
            tdPdf.textContent = 'Genereres ved bokføring';
          }
          tr.append(tdPdf);
          tbody.append(tr);
        }
        table.append(thead, tbody);
        scroll.append(table);
        card.append(scroll);

        if (writable && (run.status === 'utkast' || run.status === 'bokfort')) {
          const actions = document.createElement('div');
          actions.className = 'form-actions';
          if (run.status === 'utkast') {
            const draftEditor = buildDraftEditorForm(ctx, run, actions);

            const postBtn = document.createElement('button');
            postBtn.type = 'button';
            postBtn.className = 'btn btn-primary btn-small';
            postBtn.textContent = 'Bokfør lønnskjøring';
            postBtn.addEventListener('click', () => {
              postBtn.disabled = true;
              setStatus(ctx.runsStatus, '');
              void postPayrollRun(ctx.company.id, run.id)
                .then(() => {
                  setStatus(
                    ctx.runsStatus,
                    `Lønnskjøringen for ${formatPeriodLabel(run.year, run.month)} er bokført i journal LONN.`,
                    'ok',
                  );
                  return refreshSafely(ctx);
                })
                .catch((err: unknown) => {
                  setStatus(
                    ctx.runsStatus,
                    err instanceof ApiError
                      ? err.message
                      : 'Klarte ikke å bokføre lønnskjøringen.',
                  );
                })
                .finally(() => {
                  postBtn.disabled = false;
                });
            });

            const editDraftBtn = document.createElement('button');
            editDraftBtn.type = 'button';
            editDraftBtn.className = 'btn btn-ghost btn-small';
            editDraftBtn.textContent = 'Juster utkast';
            editDraftBtn.addEventListener('click', () => {
              draftEditor.clearStatus();
              show(actions, false);
              show(draftEditor.editorForm, true);
              draftEditor.firstBaseInput?.focus();
              draftEditor.firstBaseInput?.select();
            });

            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'btn btn-ghost btn-small';
            delBtn.textContent = 'Slett utkast';
            delBtn.addEventListener('click', () => {
              delBtn.disabled = true;
              setStatus(ctx.runsStatus, '');
              void deletePayrollRun(ctx.company.id, run.id)
                .then(() => ctx.actions.refreshAll())
                .catch((err: unknown) => {
                  setStatus(
                    ctx.runsStatus,
                    err instanceof ApiError ? err.message : 'Klarte ikke å slette utkastet.',
                  );
                })
                .finally(() => {
                  delBtn.disabled = false;
                });
            });
            actions.append(postBtn, editDraftBtn, delBtn);
            card.append(actions, draftEditor.editorForm);
          } else if (run.status === 'bokfort') {
            if (mayManage(ctx) && ctx.psd2Readiness.ready) {
              const payBankBtn = document.createElement('button');
              payBankBtn.type = 'button';
              payBankBtn.className = 'btn btn-primary btn-small';
              payBankBtn.textContent = 'Utbetal lønn via bank (PSD2)';
              payBankBtn.addEventListener('click', () => {
                const payableCount = run.lines.filter((line) => Number(line.net_pay) > 0).length;
                openPsd2PayDialog(
                  {
                    kind: 'payroll_run',
                    companyId: ctx.company.id,
                    runId: run.id,
                    period: formatPeriodLabel(run.year, run.month),
                    payday: run.payday,
                    employeeCount: payableCount || run.lines.length,
                    totalNet: run.total_net,
                    totalForskuddstrekk: run.total_forskuddstrekk,
                  },
                  ctx.psd2Readiness,
                );
              });
              actions.append(payBankBtn);
            }
            const payoutPlan = buildPayrollPayoutPlan(run);
            if (mayWrite(ctx) && payoutPlan.length > 0) {
              const openCount = openPayrollPayoutCount(payoutPlan);
              const recordPaymentsBtn = document.createElement('button');
              recordPaymentsBtn.type = 'button';
              recordPaymentsBtn.className =
                openCount > 0 ? 'btn btn-soft btn-small' : 'btn btn-ghost btn-small';
              recordPaymentsBtn.textContent =
                openCount > 0
                  ? t(
                      `Før betalinger (${openCount} ${openCount === 1 ? 'åpen' : 'åpne'})`,
                      `Record payments (${openCount} open)`,
                    )
                  : t('Vis betalinger', 'View payments');
              recordPaymentsBtn.addEventListener('click', () => {
                ctx.actions.openPayrollPaymentsDialog(run);
              });
              actions.append(recordPaymentsBtn);
            }
            const revBtn = document.createElement('button');
            revBtn.type = 'button';
            revBtn.className = 'btn btn-ghost btn-small';
            revBtn.textContent = 'Reverser lønnskjøring';
            revBtn.addEventListener('click', () => {
              el<HTMLInputElement>('#rev-run-id').value = String(run.id);
              el('#reverse-title').textContent =
                `Reverser lønnskjøring for ${formatPeriodLabel(run.year, run.month)}`;
              el<HTMLInputElement>('#rev-reason').value = '';
              setStatus(ctx.revStatus, '');
              show(ctx.reverseForm, true);
              el<HTMLInputElement>('#rev-reason').focus();
            });
            actions.append(revBtn);
            card.append(actions);
          }
        }

        return card;
      }),
    );
    show(el('#runs-empty'), list.length === 0);
  }

  function renderRunsFromFilter(): void {
    const sel = el<HTMLSelectElement>('#runs-year-filter');
    const chosenYear = sel.value === '' ? null : Number(sel.value);
    const filtered =
      chosenYear === null
        ? ctx.allLoadedRuns
        : ctx.allLoadedRuns.filter((r) => r.year === chosenYear);
    renderRuns(filtered);
  }

  function populateRunsYearFilter(runs: ExtendedPayrollRun[]): void {
    const bar = el('#runs-filter-bar');
    const sel = el<HTMLSelectElement>('#runs-year-filter');
    const years = Array.from(new Set(runs.map((r) => r.year))).sort((a, b) => b - a);
    show(bar, years.length > 1);
    const prev = sel.value;
    sel.replaceChildren(
      new Option(t('Alle år', 'All years'), ''),
      ...years.map((y) => new Option(String(y), String(y))),
    );
    if (prev && years.includes(Number(prev))) {
      sel.value = prev;
    }
  }

  el<HTMLSelectElement>('#runs-year-filter').addEventListener('change', () => {
    renderRunsFromFilter();
  });

  el('#rev-cancel').addEventListener('click', () => show(ctx.reverseForm, false));

  ctx.reverseForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    setStatus(ctx.revStatus, '');
    const runId = Number(el<HTMLInputElement>('#rev-run-id').value);
    const reason = el<HTMLInputElement>('#rev-reason').value.trim();
    if (reason.length < 5) {
      setStatus(
        ctx.revStatus,
        t(
          'Oppgi en skriftlig begrunnelse på minst 5 tegn.',
          'Enter a written reason of at least 5 characters.',
        ),
      );
      return;
    }
    const btn = el<HTMLButtonElement>('#rev-submit');
    btn.disabled = true;
    void reversePayrollRun(ctx.company.id, runId, reason)
      .then(() => {
        show(ctx.reverseForm, false);
        setStatus(
          ctx.runsStatus,
          'Lønnskjøringen er reversert med motbilag i journal LONN.',
          'ok',
        );
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.revStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å reversere lønnskjøringen.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  return {
    renderRuns,
    renderRunsFromFilter,
    populateRunsYearFilter,
  };
}
