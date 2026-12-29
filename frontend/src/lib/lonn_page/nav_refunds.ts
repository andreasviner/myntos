import {
  ApiError,
  createNavRefund,
  markNavRefundPaid,
  reverseNavRefund,
  type NavRefundKind,
  type NavRefundListResponse,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, osloToday } from '../format';
import { t } from '../i18n';
import { navRefundKindLabel, navRefundStatusMeta } from '../lonn';
import { isIsoDateString, validateNavRefundDraft } from './form_validation';
import { cell, dataCell, mayWrite, refreshSafely, type LonnPageContext } from './state';

export interface NavRefundsController {
  renderNavRefunds(data: NavRefundListResponse): void;
  scrubNavInputs(): void;
}

export function createNavRefundsController(ctx: LonnPageContext): NavRefundsController {
  let savingNav = false;

  function scrubNavInputs(): void {
    for (const id of ['#nav-refund', '#nav-ref', '#nav-note']) {
      el<HTMLInputElement>(id).value = '';
    }
  }

  function renderNavRefunds(data: NavRefundListResponse): void {
    el('#nav-sum-outstanding').textContent = kroner(data.outstanding_receivable);
    el('#nav-sum-received').textContent = kroner(data.received_ytd);
    el('#nav-sum-aga').textContent = kroner(data.total_aga_reduction);

    const writable = mayWrite(ctx);
    const tbody = el('#nav-body');
    tbody.replaceChildren(
      ...data.claims.map((claim) => {
        const tr = document.createElement('tr');
        const st = navRefundStatusMeta(claim.status);
        const statusTd = document.createElement('td');
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.dataset.tone = st.tone;
        badge.textContent = st.label;
        statusTd.append(badge);

        const periodDetail =
          `${navRefundKindLabel(claim.kind)}: ${isoDate(claim.period_from)} til ${isoDate(claim.period_to)}` +
          (claim.paid_date ? ` (utbetalt ${isoDate(claim.paid_date)})` : '') +
          (claim.reference ? ` · Ref. ${claim.reference}` : '');

        tr.append(
          dataCell(`${claim.employee_name} (${claim.fnr_masked})`),
          cell(periodDetail),
          statusTd,
          cell(kroner(claim.total_refund_amount), 'num'),
          cell(kroner(claim.aga_refund_amount), 'num'),
        );

        const actTd = document.createElement('td');
        if (writable && (claim.status === 'bokfort' || claim.status === 'utbetalt')) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';
          let claimBusy = false;
          if (claim.status === 'bokfort') {
            const payBtn = document.createElement('button');
            payBtn.type = 'button';
            payBtn.className = 'btn btn-primary btn-small';
            payBtn.textContent = 'Registrer utbetalt';
            payBtn.addEventListener('click', () => {
              if (claimBusy || !mayWrite(ctx)) return;
              const dateRaw = window.prompt(
                t(
                  'Oppgi utbetalingsdato fra NAV (ÅÅÅÅ-MM-DD):',
                  'Enter payment date from NAV (YYYY-MM-DD):',
                ),
                osloToday(),
              );
              if (!dateRaw) return;
              const paidDate = dateRaw.trim();
              if (!isIsoDateString(paidDate)) {
                setStatus(
                  ctx.navListStatus,
                  t(
                    'Oppgi en gyldig utbetalingsdato på formatet ÅÅÅÅ-MM-DD.',
                    'Enter a valid payment date in YYYY-MM-DD format.',
                  ),
                );
                return;
              }
              claimBusy = true;
              payBtn.disabled = true;
              setStatus(ctx.navListStatus, '');
              void markNavRefundPaid(ctx.company.id, claim.id, {
                paid_date: paidDate,
                payment_account_code: '1920',
              })
                .then(() => {
                  setStatus(
                    ctx.navListStatus,
                    'Mottatt utbetaling fra NAV er bokført (1920 / 1579).',
                    'ok',
                  );
                  return refreshSafely(ctx);
                })
                .catch((err: unknown) => {
                  setStatus(
                    ctx.navListStatus,
                    err instanceof ApiError
                      ? err.message
                      : 'Klarte ikke å bokføre NAV-utbetaling.',
                  );
                })
                .finally(() => {
                  claimBusy = false;
                  payBtn.disabled = false;
                });
            });
            wrap.append(payBtn);
          }

          const revBtn = document.createElement('button');
          revBtn.type = 'button';
          revBtn.className = 'btn btn-ghost btn-small';
          revBtn.textContent = 'Reverser';
          revBtn.addEventListener('click', () => {
            if (claimBusy || !mayWrite(ctx)) return;
            const reason = window.prompt(
              t(
                'Oppgi skriftlig begrunnelse for reversering av NAV-refusjonen (minst 5 tegn):',
                'Enter a written reason for reversing the NAV refund (at least 5 characters):',
              ),
            );
            if (reason === null) return;
            if (reason.trim().length < 5) {
              setStatus(ctx.navListStatus, 'Begrunnelsen må være minst 5 tegn.');
              return;
            }
            claimBusy = true;
            revBtn.disabled = true;
            setStatus(ctx.navListStatus, '');
            void reverseNavRefund(ctx.company.id, claim.id, reason.trim())
              .then(() => {
                setStatus(ctx.navListStatus, 'NAV-refusjonskravet er reversert.', 'ok');
                return refreshSafely(ctx);
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.navListStatus,
                  err instanceof ApiError
                    ? err.message
                    : 'Klarte ikke å reversere NAV-refusjonen.',
                );
              })
              .finally(() => {
                claimBusy = false;
                revBtn.disabled = false;
              });
          });
          wrap.append(revBtn);
          actTd.append(wrap);
        }
        tr.append(actTd);
        return tr;
      }),
    );
    show(el('#nav-wrap'), data.claims.length > 0);
    show(el('#nav-empty'), data.claims.length === 0);
  }

  ctx.navForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingNav || !mayWrite(ctx)) return;
    const btn = el<HTMLButtonElement>('#nav-save-btn');
    setStatus(ctx.navFormStatus, '');
    const draft = validateNavRefundDraft({
      employeeId: el<HTMLSelectElement>('#nav-emp').value,
      kind: el<HTMLSelectElement>('#nav-kind').value as NavRefundKind,
      periodFrom: el<HTMLInputElement>('#nav-from').value,
      periodTo: el<HTMLInputElement>('#nav-to').value,
      bookedDate: el<HTMLInputElement>('#nav-booked').value,
      refundAmount: el<HTMLInputElement>('#nav-refund').value,
      feriepengerRefundAmount: el<HTMLInputElement>('#nav-fp-refund').value,
      reference: el<HTMLInputElement>('#nav-ref').value,
      note: el<HTMLInputElement>('#nav-note').value,
    });
    if (!draft.ok) {
      setStatus(ctx.navFormStatus, draft.error);
      return;
    }
    savingNav = true;
    btn.disabled = true;
    void createNavRefund(ctx.company.id, draft.payload)
      .then((created) => {
        el<HTMLInputElement>('#nav-refund').value = '';
        el<HTMLInputElement>('#nav-fp-refund').value = '0,00';
        el<HTMLInputElement>('#nav-ref').value = '';
        el<HTMLInputElement>('#nav-note').value = '';
        setStatus(
          ctx.navFormStatus,
          `Bokførte NAV-refusjonskrav på ${kroner(created.total_refund_amount)} (redusert AGA ${kroner(created.aga_refund_amount)}).`,
          'ok',
        );
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.navFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å bokføre NAV-refusjonskravet.',
        );
      })
      .finally(() => {
        savingNav = false;
        btn.disabled = false;
      });
  });

  return {
    renderNavRefunds,
    scrubNavInputs,
  };
}
