/**
 * Client controller for `/planer/`: monthly/yearly billing toggle, live KI
 * subscription status, confirmation dialog, and invoice downloads.
 */

import { KI_PLANS, planPrice, type PrintedKiPlan } from '../data/kiplaner';
import {
  ApiError,
  cancelKiSubscription,
  getKiPurchase,
  getKiStatus,
  kiInvoicePdfUrl,
  listKiInvoices,
  setKiSubscription,
  startKiPurchase,
  type Company,
  type KiBillingInterval,
  type KiBillingInvoice,
  type KiStatus,
} from './api';
import { reportUnexpectedError } from './clienterrors';
import { currentCompany, hasBooksAccess, loadCompanies, refreshSetupBadge } from './company';
import { el, maybe, setStatus, show } from './dom';
import { isKiAvailable } from './features';
import { isEnglish, LANG_EVENT, t } from './i18n';
import { formatDay } from './kiinput';
import {
  buyNote,
  deliveryLabel,
  mayBuy,
  mayManageSubscription,
  monthLine,
  nextLine,
  planChangeQuote,
  purchaseOutcome,
  returnedReference,
  STILL_OPEN,
} from './kiplan';
import { isoDateDotted as formatIsoDate } from './format';
import { safeExternalHttpsUrl } from './links';
import { can, loadSession } from './session';

const PLANS_BY_CODE = new Map<string, PrintedKiPlan>(KI_PLANS.map((p) => [p.code, p]));
const EN_PLAN_NAMES: Readonly<Record<string, string>> = {
  'KI Start': 'AI Start',
  'KI Pluss': 'AI Plus',
  'KI Pro': 'AI Pro',
  'KI Ekspert': 'AI Expert',
};

function formatPlanPrice(amount: string, en: boolean): string {
  if (!en) return planPrice(amount);
  const [rawWhole = '0', frac] = amount.replace(/\.00$/, '').split('.');
  const whole = rawWhole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return frac === undefined ? `NOK ${whole}` : `NOK ${whole}.${frac}`;
}

function formatAmount(value: string): string {
  const num = Number(value);
  if (isEnglish()) {
    if (!Number.isFinite(num)) return `NOK ${value}`;
    const abs = new Intl.NumberFormat('en-GB', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(Math.abs(num));
    return num < 0 ? `−NOK ${abs}` : `NOK ${abs}`;
  }
  if (!Number.isFinite(num)) return `${value} kr`;
  return `${new Intl.NumberFormat('nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num)} kr`;
}

function formatOrgnr(orgnr: string): string {
  const digits = orgnr.replace(/\s+/g, '');
  return digits.length === 9
    ? `${digits.slice(0, 3)} ${digits.slice(3, 6)} ${digits.slice(6)}`
    : orgnr;
}

const pause = (ms: number): Promise<void> =>
  new Promise((resolve) => window.setTimeout(resolve, ms));

export async function mountPlanerPage(): Promise<void> {
  const planStatus = el<HTMLParagraphElement>('#plan-status');
  const chooseButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-choose]')];
  const intervalButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-billing-interval]')];
  const cancelBtn = el<HTMLButtonElement>('#plan-cancel');

  const confirmDialog = el<HTMLDialogElement>('#plan-confirm-dialog');
  const confirmForm = el<HTMLFormElement>('#plan-confirm-form');
  const confirmCloseBtn = el<HTMLButtonElement>('#plan-confirm-close');
  const confirmCancelBtn = el<HTMLButtonElement>('#plan-confirm-cancel');
  const confirmAccept = el<HTMLInputElement>('#plan-confirm-accept');
  const confirmSubmit = el<HTMLButtonElement>('#plan-confirm-submit');
  const confirmStatus = el<HTMLParagraphElement>('#plan-confirm-status');
  const confirmEmailWrap = el<HTMLLabelElement>('#plan-confirm-email-wrap');
  const confirmEmailInput = el<HTMLInputElement>('#plan-confirm-email-input');

  let activeKiStatus: KiStatus | null = null;
  let activeCompany: Company | null = null;
  let activeInvoices: KiBillingInvoice[] = [];
  let pendingPlanCode: string | null = null;
  let defaultBillingEmail = '';
  let selectedInterval: KiBillingInterval = 'monthly';
  let userPickedInterval = false;

  function renderCardPrices(): void {
    const isYearly = selectedInterval === 'yearly';
    for (const btn of intervalButtons) {
      const btnInterval = btn.dataset.billingInterval === 'yearly' ? 'yearly' : 'monthly';
      btn.setAttribute('aria-pressed', btnInterval === selectedInterval ? 'true' : 'false');
    }
    const barNote = maybe('#billing-bar-note');
    if (barNote !== null) {
      barNote.textContent = isYearly
        ? t(
            'Årsfaktura for 12 måneder til pris av 11 (1 måned gratis). Ingen automatisk binding utover betalt år.',
            'One yearly invoice for 12 months at the price of 11 (1 month free). Cancel anytime before renewal.',
          )
        : t(
            'Månedlig faktura uten bindingstid. Bytt til årsbetaling når du vil for 1 måned gratis.',
            'Monthly invoice with no lock-in. Switch to yearly anytime for 1 month free.',
          );
    }

    const en = isEnglish();
    for (const card of document.querySelectorAll<HTMLElement>('[data-plan-card]')) {
      const code = card.dataset.planCard ?? '';
      const plan = PLANS_BY_CODE.get(code);
      if (plan === undefined) continue;
      const amountEl = card.querySelector<HTMLElement>('[data-plan-amount]');
      const unitEl = card.querySelector<HTMLElement>('[data-plan-unit]');
      const inclEl = card.querySelector<HTMLElement>('[data-plan-incl]');
      const saveEl = card.querySelector<HTMLElement>('[data-plan-savings]');
      const exclAmt = isYearly ? plan.yearlyPriceExclVat : plan.priceExclVat;
      const inclAmt = isYearly ? plan.yearlyPriceInclVat : plan.priceInclVat;
      if (amountEl !== null) {
        amountEl.textContent = formatPlanPrice(exclAmt, en);
      }
      if (unitEl !== null) {
        unitEl.textContent = isYearly ? t('/ år eks. mva', '/ yr excl. VAT') : t('/ md eks. mva', '/ mo excl. VAT');
      }
      if (inclEl !== null) {
        inclEl.textContent = t(
          `${formatPlanPrice(inclAmt, false)} inkl. mva`,
          `${formatPlanPrice(inclAmt, true)} incl. VAT`,
        );
      }
      if (saveEl !== null) {
        saveEl.textContent = t(
          `Spar ${formatPlanPrice(plan.yearlySavingsExclVat, false)} i året (1 mnd gratis)`,
          `Save ${formatPlanPrice(plan.yearlySavingsExclVat, true)} per year (1 month free)`,
        );
        show(saveEl, isYearly);
      }
    }
  }

  function drawInvoices(companyId: number, invoices: KiBillingInvoice[]): void {
    const box = el('#plan-invoices');
    const tbody = el('#plan-invoices-body');
    tbody.replaceChildren();
    show(box, invoices.length > 0);
    for (const inv of invoices) {
      const tr = document.createElement('tr');
      const cells: string[] = [
        inv.invoice_number ?? `#${inv.id}`,
        `${inv.plan_name} (${formatIsoDate(inv.period_start)}–${formatIsoDate(inv.period_end)})`,
        formatAmount(inv.amount_incl_vat),
        formatIsoDate(inv.due_date),
        deliveryLabel(inv),
      ];
      for (const value of cells) {
        const td = document.createElement('td');
        td.textContent = value;
        tr.append(td);
      }
      const actionTd = document.createElement('td');
      if (inv.has_pdf) {
        const link = document.createElement('a');
        link.href = kiInvoicePdfUrl(companyId, inv.id);
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.className = 'btn btn-ghost btn-small';
        link.textContent = t('Last ned PDF', 'Download PDF');
        actionTd.append(link);
      }
      tr.append(actionTd);
      tbody.append(tr);
    }
  }

  function drawPlans(company: Company, ki: KiStatus): void {
    activeKiStatus = ki;
    activeCompany = company;
    if (!userPickedInterval && ki.subscription?.billing_interval === 'yearly') {
      selectedInterval = 'yearly';
    }
    renderCardPrices();

    el('#plan-month').textContent = monthLine(ki);
    const meter = el<HTMLMeterElement>('#plan-meter');
    if (ki.weekly !== null) {
      const pct = Number.isFinite(ki.weekly.remaining_percent) ? ki.weekly.remaining_percent : 0;
      meter.max = 100;
      meter.value = Math.max(0, Math.min(100, pct));
      meter.setAttribute('aria-label', t('Kvote igjen denne uken i prosent', 'Remaining weekly quota in percent'));
      show(meter, true);
    } else if (ki.current !== null) {
      const pct = Number.isFinite(ki.current.remaining_percent) ? ki.current.remaining_percent : 0;
      meter.max = 100;
      meter.value = Math.max(0, Math.min(100, pct));
      meter.setAttribute('aria-label', t('Kvote igjen denne måneden i prosent', 'Remaining monthly quota in percent'));
      show(meter, true);
    } else {
      show(meter, false);
    }

    const next = nextLine(ki);
    el('#plan-next').textContent = next ?? '';
    show(el('#plan-next'), next !== null);
    el('#plan-note').textContent = buyNote(ki, company.name);
    show(el('#plan-company'), true);

    const activeCode = ki.subscription?.plan ?? null;
    const activeInterval: KiBillingInterval =
      ki.subscription?.billing_interval === 'yearly' ? 'yearly' : 'monthly';
    const hasPaidPlan =
      (ki.subscription !== null &&
        (ki.subscription.status === 'active' || ki.subscription.status === 'canceling')) ||
      ki.current !== null ||
      ki.is_billing_company === true;
    show(el('#plan-bank-next'), hasPaidPlan);

    const canSub = mayManageSubscription(ki);
    const canAny = mayBuy(ki);
    const canCancel = canSub && ki.subscription !== null && !ki.subscription.cancel_at_period_end;

    if (ki.subscription?.billing_email) {
      defaultBillingEmail = ki.subscription.billing_email;
    }
    show(el('#plan-manage'), canCancel);
    show(cancelBtn, canCancel);

    for (const card of document.querySelectorAll<HTMLElement>('[data-plan-card]')) {
      const code = card.dataset.planCard ?? '';
      const plan = PLANS_BY_CODE.get(code);
      const isCurrentPlan = activeCode === code;
      const isExactCurrent = isCurrentPlan && activeInterval === selectedInterval;
      card.dataset.active = isExactCurrent ? 'true' : 'false';
      const badge = card.querySelector<HTMLElement>(`[data-plan-badge="${code}"]`);
      if (badge !== null) {
        badge.textContent =
          isCurrentPlan && ki.subscription?.cancel_at_period_end
            ? t('Avsluttes', 'Cancelling')
            : isCurrentPlan && activeInterval === 'yearly'
              ? t('Aktiv (årlig)', 'Active (yearly)')
              : t('Aktiv', 'Active');
        show(badge, isCurrentPlan);
      }

      const quote = plan !== undefined && canSub ? planChangeQuote(plan, ki, selectedInterval) : null;
      const diffBadge = card.querySelector<HTMLElement>(`[data-plan-diff-badge="${code}"]`);
      if (diffBadge !== null) {
        const showBadge = quote !== null && quote.cardDeltaBadge !== null && !isExactCurrent;
        diffBadge.textContent = showBadge ? (quote.cardDeltaBadge ?? '') : '';
        diffBadge.dataset.direction = quote?.kind === 'downgrade' ? 'downgrade' : 'upgrade';
        show(diffBadge, showBadge);
      }
      const diffNote = card.querySelector<HTMLElement>(`[data-plan-diff-note="${code}"]`);
      if (diffNote !== null) {
        const showNote = quote !== null && quote.cardDeltaNote !== null;
        diffNote.textContent = showNote ? (quote.cardDeltaNote ?? '') : '';
        diffNote.dataset.direction = quote?.kind === 'downgrade' ? 'downgrade' : 'upgrade';
        show(diffNote, showNote);
      }
    }

    for (const button of chooseButtons) {
      const code = button.dataset.choose ?? '';
      const plan = PLANS_BY_CODE.get(code);
      const isExactCurrent = activeCode === code && activeInterval === selectedInterval;
      if (canSub && plan !== undefined) {
        if (isExactCurrent && !ki.subscription?.cancel_at_period_end) {
          show(button, false);
        } else {
          const quote = planChangeQuote(plan, ki, selectedInterval);
          button.textContent = quote.buttonLabel;
          show(button, true);
        }
      } else if (canAny) {
        // Read canonical plan name from KI_PLANS rather than translated DOM text.
        const planName = plan?.name ?? code;
        const enName = Object.hasOwn(EN_PLAN_NAMES, planName) ? EN_PLAN_NAMES[planName] : planName;
        button.textContent = t(`Kjøp ${planName}`, `Buy ${enName}`);
        show(button, true);
      } else {
        show(button, false);
      }
    }
  }

  function openConfirmDialog(company: Company, ki: KiStatus, plan: PrintedKiPlan): void {
    const quote = planChangeQuote(plan, ki, selectedInterval);
    pendingPlanCode = plan.code;
    const isYearly = selectedInterval === 'yearly';

    el('#plan-confirm-title').textContent = quote.dialogTitle;
    const lead = el('#plan-confirm-lead');
    lead.textContent = quote.isBillingCompany
      ? t(
          'Eget faktureringsselskap: ingen faktura eller EHF sendes.',
          'Internal billing company: no invoice or EHF will be sent.',
        )
      : '';
    show(lead, quote.isBillingCompany);

    el('#plan-confirm-buyer').textContent = company.orgnr
      ? `${company.name} (org.nr. ${formatOrgnr(company.orgnr)})`
      : company.name;
    el('#plan-confirm-plan').textContent = plan.includesUltra
      ? `${plan.name}: ${plan.quotaLabel} (${isYearly ? t('årsplan, inkluderer Ultra', 'yearly plan, includes Ultra') : t('inkluderer Ultra', 'includes Ultra')})`
      : `${plan.name}: ${plan.quotaLabel}${isYearly ? t(' (årsplan)', ' (yearly plan)') : ''}`;
    el('#plan-confirm-now').textContent = quote.dueNowLine;
    el('#plan-confirm-monthly').textContent = quote.monthlyLine;
    el('#plan-confirm-terms').textContent = quote.isBillingCompany
      ? t(
          'Ingen bindingstid. Avsluttes når som helst uten fakturering.',
          'No lock-in. Cancel at any time with no billing.',
        )
      : isYearly
        ? t(
            'Årlig forskuddsfaktura (12 måneder til pris av 11, EHF/PDF, 14 dagers forfall) fra Lindeman Technologies AS (org.nr. 938 193 045 MVA). Kan avsluttes når som helst før neste årsfornyelse; påbegynt årsperiode refunderes ikke.',
            'Annual advance invoice (12 months for the price of 11, EHF/PDF, 14-day due date) from Lindeman Technologies AS (org. no. 938 193 045 MVA). Cancel anytime before next annual renewal; started annual periods are non-refundable.',
          )
        : t(
            'Månedlig forskuddsfaktura (EHF/PDF, 14 dagers forfall) fra Lindeman Technologies AS (org.nr. 938 193 045 MVA). Ingen bindingstid; oppsigelse gjelder fra neste periode, og påbegynt periode refunderes ikke.',
            'Monthly advance invoice (EHF/PDF, 14-day payment terms) from Lindeman Technologies AS (org. no. 938 193 045 MVA). No lock-in; cancellation takes effect from the next period, and started periods are non-refundable.',
          );
    el('#plan-confirm-company-inline').textContent = company.name;

    show(confirmEmailWrap, !quote.isBillingCompany);
    confirmEmailInput.value = ki.subscription?.billing_email || defaultBillingEmail;

    confirmAccept.checked = false;
    confirmSubmit.disabled = true;
    confirmSubmit.textContent = quote.confirmButtonLabel;
    show(confirmStatus, false);
    confirmDialog.showModal();
  }

  async function refreshPlans(company: Company): Promise<void> {
    if (!isKiAvailable() || !hasBooksAccess(company)) {
      show(el('#plan-company'), false);
      return;
    }
    try {
      const [ki, invoices] = await Promise.all([
        getKiStatus(company.id),
        listKiInvoices(company.id).catch((error: unknown) => {
          reportUnexpectedError(error);
          return [] as KiBillingInvoice[];
        }),
      ]);
      activeInvoices = invoices;
      drawPlans(company, ki);
      drawInvoices(company.id, invoices);
    } catch (error) {
      reportUnexpectedError(error);
      show(el('#plan-company'), false);
    }
  }

  async function settleReturn(company: Company, reference: string): Promise<void> {
    window.history.replaceState(null, '', window.location.pathname);
    for (let attempt = 0; attempt < 6; attempt += 1) {
      try {
        const outcome = purchaseOutcome(await getKiPurchase(company.id, reference));
        setStatus(planStatus, outcome.text, outcome.tone);
        if (outcome.settled) return;
      } catch (error) {
        setStatus(
          planStatus,
          error instanceof ApiError && error.status === 404
            ? `Fant ingen betaling for ${company.name} med den lenken. Kjøpte du for et annet selskap, bytt til det i toppen av siden.`
            : 'Fikk ikke sjekket betalingen. Last siden på nytt om litt.',
        );
        return;
      }
      await pause(2000);
    }
    setStatus(planStatus, STILL_OPEN, 'ok');
  }

  // Toggle works even when signed out so visitors can compare monthly vs yearly prices.
  for (const btn of intervalButtons) {
    btn.addEventListener('click', () => {
      selectedInterval = btn.dataset.billingInterval === 'yearly' ? 'yearly' : 'monthly';
      userPickedInterval = true;
      renderCardPrices();
      if (activeCompany !== null && activeKiStatus !== null) {
        drawPlans(activeCompany, activeKiStatus);
      }
    });
  }
  document.addEventListener(LANG_EVENT, () => {
    renderCardPrices();
    if (activeCompany !== null && activeKiStatus !== null) {
      drawPlans(activeCompany, activeKiStatus);
      drawInvoices(activeCompany.id, activeInvoices);
    }
  });
  renderCardPrices();

  const session = await loadSession();
  if (session === null) return;
  if (defaultBillingEmail === '' && session.user.email) {
    defaultBillingEmail = session.user.email;
  }

  const companies = await loadCompanies();
  const company = currentCompany(companies);
  if (company === undefined) {
    const mayAdd = session.memberships.some((m) =>
      can(session, m.organization_id, 'organization:manage'),
    );
    show(el('#plan-add-company-wrap'), mayAdd);
    show(el('#plan-no-company'), true);
    return;
  }
  if (!hasBooksAccess(company)) {
    show(el('#plan-no-books'), true);
    return;
  }

  confirmAccept.addEventListener('change', () => {
    confirmSubmit.disabled = !confirmAccept.checked;
  });

  confirmCloseBtn.addEventListener('click', () => confirmDialog.close());
  confirmCancelBtn.addEventListener('click', () => confirmDialog.close());
  confirmDialog.addEventListener('click', (event) => {
    if (event.target === confirmDialog) confirmDialog.close();
  });
  confirmDialog.addEventListener('close', () => {
    pendingPlanCode = null;
    confirmAccept.checked = false;
    confirmSubmit.disabled = true;
    show(confirmStatus, false);
  });

  confirmForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (pendingPlanCode === null || activeCompany === null || activeKiStatus === null) return;
    if (!confirmAccept.checked) {
      setStatus(
        confirmStatus,
        t(
          'Du må krysse av for at du bekrefter fullmakt og godtar vilkårene før du bestiller.',
          'You must tick the box confirming authority and accepting the terms before ordering.',
        ),
      );
      return;
    }

    const planCode = pendingPlanCode;
    const targetCompany = activeCompany;
    const email = confirmEmailInput.value.trim() || null;
    if (email !== null) {
      defaultBillingEmail = email;
    }

    confirmSubmit.disabled = true;
    confirmCancelBtn.disabled = true;
    for (const other of chooseButtons) other.disabled = true;
    cancelBtn.disabled = true;
    setStatus(
      confirmStatus,
      t('Bekrefter og aktiverer KI-plan …', 'Confirming and activating AI plan …'),
      'ok',
    );

    try {
      const result = await setKiSubscription(
        targetCompany.id,
        planCode,
        email,
        true,
        selectedInterval,
      );
      confirmDialog.close();
      const invNote =
        result.invoice !== null
          ? ` Faktura nr. ${result.invoice.invoice_number ?? result.invoice.id} er opprettet (${deliveryLabel(result.invoice).replace(/^[A-ZÆØÅ]/, (c) => c.toLowerCase())}).`
          : activeKiStatus.is_billing_company === true
            ? ' Eget faktureringsselskap: ingen faktura eller EHF sendt.'
            : ' Ny ukekvote gjelder med en gang.';
      setStatus(
        planStatus,
        `${result.subscription.plan_name} er aktiv for ${targetCompany.name}.${invNote}`,
        'ok',
      );
      await refreshPlans(targetCompany);
      void loadCompanies(true)
        .then((fresh) => {
          const updated = fresh.find((item) => item.id === targetCompany.id);
          if (updated !== undefined) refreshSetupBadge(updated);
        })
        .catch(() => undefined);
    } catch (error) {
      const errorMsg =
        error instanceof ApiError && error.status === 403
          ? `Bare eieren av ${targetCompany.name} kan endre KI-plan.`
          : error instanceof ApiError
            ? `Kunne ikke oppdatere planen: ${error.message}`
            : 'Kunne ikke oppdatere planen. Prøv igjen.';
      setStatus(confirmDialog.open ? confirmStatus : planStatus, errorMsg);
      confirmSubmit.disabled = !confirmAccept.checked;
    } finally {
      confirmCancelBtn.disabled = false;
      for (const other of chooseButtons) other.disabled = false;
      cancelBtn.disabled = false;
    }
  });

  for (const button of chooseButtons) {
    button.addEventListener('click', async () => {
      const code = button.dataset.choose;
      if (code === undefined || activeKiStatus === null) return;

      if (activeKiStatus.subscription_available) {
        const plan = PLANS_BY_CODE.get(code);
        if (plan !== undefined) {
          openConfirmDialog(company, activeKiStatus, plan);
        }
        return;
      }

      for (const other of chooseButtons) other.disabled = true;
      cancelBtn.disabled = true;
      try {
        setStatus(planStatus, 'Sender deg til Mollie for å betale …', 'ok');
        const { checkout_url } = await startKiPurchase(company.id, code);
        const safeCheckoutUrl = safeExternalHttpsUrl(checkout_url);
        if (safeCheckoutUrl === null) {
          setStatus(planStatus, 'Ugyldig betalingslenke fra betalingstjenesten.');
          return;
        }
        window.location.assign(safeCheckoutUrl);
        return;
      } catch (error) {
        setStatus(
          planStatus,
          error instanceof ApiError && error.status === 403
            ? `Bare eieren av ${company.name} kan endre KI-plan.`
            : error instanceof ApiError
              ? `Kunne ikke oppdatere planen: ${error.message}`
              : 'Kunne ikke oppdatere planen. Prøv igjen.',
        );
      } finally {
        for (const other of chooseButtons) other.disabled = false;
        cancelBtn.disabled = false;
      }
    });
  }

  cancelBtn.addEventListener('click', async () => {
    if (
      !window.confirm(
        t(
          `Avslutte KI-abonnementet for ${company.name}? Planen fortsetter ut inneværende periode, og det sendes ingen ny faktura etter det.`,
          `Cancel the AI subscription for ${company.name}? The plan will continue until the end of the current billing period, and no further invoice will be sent after that.`,
        ),
      )
    ) {
      return;
    }
    cancelBtn.disabled = true;
    for (const other of chooseButtons) other.disabled = true;
    try {
      const sub = await cancelKiSubscription(company.id);
      setStatus(
        planStatus,
        `Abonnementet er sagt opp og avsluttes ${formatDay(sub.current_period_end)}. Ingen ny faktura blir sendt.`,
        'ok',
      );
      await refreshPlans(company);
    } catch (error) {
      setStatus(
        planStatus,
        error instanceof ApiError
          ? `Kunne ikke avslutte abonnementet: ${error.message}`
          : 'Kunne ikke avslutte abonnementet. Prøv igjen.',
      );
    } finally {
      cancelBtn.disabled = false;
      for (const other of chooseButtons) other.disabled = false;
    }
  });

  const reference = returnedReference(window.location.search);
  if (reference !== null && isKiAvailable()) await settleReturn(company, reference);
  await refreshPlans(company);
}
