/**
 * Homescreen MVA registration goal card («Mål: Bli mva-registrert»).
 *
 * Pure formatting helpers are exported for unit tests; DOM rendering updates
 * `#mva-goal-card` cleanly without mutating translated static copy in place.
 */

import { isZeroDecimal } from './amount';
import {
  ApiError,
  getMvaRegistration,
  updateMvaGoalSettings,
  type Company,
  type MvaRegistrationOverview,
  type MvaRegistrationStatus,
} from './api';
import { el, maybe, setStatus, show } from './dom';
import { isoDate, kroner } from './format';
import { t } from './i18n';
import { canInCompany } from './session';

export interface MvaGoalPresentation {
  badgeText: string;
  tone: 'accent' | 'warn';
  subtitle: string;
  ctaLabel: string;
  barPercent: number;
  summaryRight: string;
  draftNotice: string | null;
}

export function statusTone(status: MvaRegistrationStatus): 'accent' | 'warn' {
  return status === 'naermer_seg' || status === 'passert' ? 'warn' : 'accent';
}

export function describeMvaGoal(data: MvaRegistrationOverview): MvaGoalPresentation {
  const rawPercent = Number.isFinite(data.progress_percent) ? data.progress_percent : 0;
  const barPercent = Math.max(0, Math.min(100, rawPercent));
  const tone = statusTone(data.status);

  let badgeText: string;
  let subtitle: string;
  let ctaLabel: string;
  let summaryRight: string;

  if (data.status === 'registrert') {
    badgeText = t('Mva-registrert', 'VAT-registered');
    const pendingParts: string[] = [];
    if (data.etterfakturering_candidates.length > 0) {
      const n = data.etterfakturering_candidates.length;
      pendingParts.push(
        t(
          `${n} ${n === 1 ? 'faktura' : 'fakturaer'} klar for etterfakturering`,
          `${n} ${n === 1 ? 'invoice' : 'invoices'} ready for supplemental VAT invoicing`,
        ),
      );
    }
    if (isZeroDecimal(data.total_claimed_vat) && data.retroactive_candidates.length > 0) {
      const n = data.retroactive_candidates.length;
      pendingParts.push(
        t(
          `${n} kjøp kan inngå i tilbakegående avgiftsoppgjør (anslått ${kroner(data.estimated_recoverable_vat)})`,
          `${n} purchases eligible for retroactive VAT deduction (est. ${kroner(data.estimated_recoverable_vat)})`,
        ),
      );
    }
    subtitle =
      pendingParts.length > 0
        ? pendingParts.join(' · ')
        : t(
            'Selskapet er registrert i Merverdiavgiftsregisteret.',
            'The company is registered in Merverdiavgiftsregisteret.',
          );
    ctaLabel = t('Fullfør overgangen →', 'Finish transition →');
    summaryRight =
      data.vat_registered_from !== null
        ? t(
            `Registrert fra ${isoDate(data.vat_registered_from)}`,
            `Registered from ${isoDate(data.vat_registered_from)}`,
          )
        : t('100 % fullført', '100 % complete');
  } else if (data.status === 'passert') {
    badgeText = t('Grense passert', 'Threshold passed');
    subtitle =
      data.crossed_on !== null
        ? t(
            `Passert ${isoDate(data.crossed_on)}. Søk mva-registrering hos Skatteetaten og følg stegene for etterfakturering og tilbakegående oppgjør.`,
            `Passed on ${isoDate(data.crossed_on)}. Apply for VAT registration at Skatteetaten and follow the steps for supplemental VAT invoicing and § 8-6 deduction.`,
          )
        : t(
            'Avgiftspliktig omsetning siste 12 måneder har passert grensen. Søk mva-registrering hos Skatteetaten.',
            'Rolling 12-month taxable turnover has passed the threshold. Apply for VAT registration at Skatteetaten.',
          );
    ctaLabel = t('Start mva-registrering →', 'Start VAT registration →');
    summaryRight = t('Klar for registrering', 'Ready to register');
  } else if (data.status === 'naermer_seg') {
    badgeText = t('Nærmer seg', 'Approaching');
    subtitle = t(
      'Du nærmer deg mva-grensen siste 12 måneder. Forbered registrering og sjekk hva som skjer ved kryssingsfakturaen.',
      'You are approaching the rolling 12-month VAT threshold. Prepare registration and check what happens on the crossing invoice.',
    );
    ctaLabel = t('Åpne mva-veiviser →', 'Open VAT wizard →');
    summaryRight = t(
      `${kroner(data.remaining_amount)} igjen`,
      `${kroner(data.remaining_amount)} remaining`,
    );
  } else {
    badgeText = t('På vei mot grensen', 'Tracking progress');
    subtitle = t(
      'Avgiftspliktig omsetning de siste 12 månedene sammenlignet med registreringsgrensen.',
      'Taxable turnover over the last 12 months compared to the VAT registration threshold.',
    );
    ctaLabel = t('Se mva-veiviser →', 'Open VAT wizard →');
    summaryRight = t(
      `${kroner(data.remaining_amount)} igjen`,
      `${kroner(data.remaining_amount)} remaining`,
    );
  }

  let draftNotice: string | null = null;
  if (!data.vat_registered && data.draft_would_cross && data.status !== 'passert') {
    draftNotice = t(
      `Med ${data.draft_invoices_count} ${data.draft_invoices_count === 1 ? 'åpent fakturautkast' : 'åpne fakturautkast'} (${kroner(data.draft_invoices_total)}) passerer du grensen (${kroner(data.projected_with_drafts)}).`,
      `Including ${data.draft_invoices_count} open invoice ${data.draft_invoices_count === 1 ? 'draft' : 'drafts'} (${kroner(data.draft_invoices_total)}) pushes turnover past the threshold (${kroner(data.projected_with_drafts)}).`,
    );
  }

  return {
    badgeText,
    tone,
    subtitle,
    ctaLabel,
    barPercent,
    summaryRight,
    draftNotice,
  };
}

export function shouldShowMvaGoalCard(data: MvaRegistrationOverview): boolean {
  return data.show_on_home && !data.vat_registered && data.status !== 'ikke_aktuelt';
}

export function renderMvaGoalCard(company: Company, data: MvaRegistrationOverview): void {
  const card = maybe<HTMLElement>('#mva-goal-card');
  if (card === null) return;

  if (!shouldShowMvaGoalCard(data)) {
    show(card, false);
    return;
  }

  const view = describeMvaGoal(data);
  card.dataset.tone = view.tone;

  const badge = el<HTMLSpanElement>('#mva-goal-badge');
  badge.textContent = view.badgeText;
  badge.dataset.tone = view.tone;

  el<HTMLParagraphElement>('#mva-goal-subtitle').textContent = view.subtitle;
  el<HTMLSpanElement>('#mva-goal-amount').textContent = kroner(data.rolling_12m_turnover);
  el<HTMLSpanElement>('#mva-goal-threshold').textContent = t(
    `av ${kroner(data.threshold_amount)}`,
    `of ${kroner(data.threshold_amount)}`,
  );
  const displayPercent = Number.isFinite(data.progress_percent) ? data.progress_percent : 0;
  el<HTMLSpanElement>('#mva-goal-percent').textContent = `${displayPercent} %`;
  el<HTMLSpanElement>('#mva-goal-right').textContent = view.summaryRight;

  const bar = el<HTMLDivElement>('#mva-goal-bar');
  bar.setAttribute('aria-valuenow', String(view.barPercent));
  const fill = el<HTMLDivElement>('#mva-goal-bar-fill');
  fill.style.width = `${view.barPercent}%`;

  const draftEl = el<HTMLParagraphElement>('#mva-goal-draft-note');
  if (view.draftNotice !== null) {
    draftEl.textContent = view.draftNotice;
    show(draftEl, true);
  } else {
    draftEl.textContent = '';
    show(draftEl, false);
  }

  const cta = el<HTMLAnchorElement>('#mva-goal-cta');
  cta.textContent = view.ctaLabel;

  const hideBtn = el<HTMLButtonElement>('#mva-goal-hide');
  show(hideBtn, canInCompany(company, 'organization:manage'));

  setStatus(el<HTMLParagraphElement>('#mva-goal-status'), '');
  show(card, true);
}

export function wireMvaGoalCard(getActiveCompany: () => Company | null): void {
  const hideBtn = maybe<HTMLButtonElement>('#mva-goal-hide');
  if (hideBtn === null) return;
  hideBtn.addEventListener('click', () => {
    const company = getActiveCompany();
    if (company === null || !canInCompany(company, 'organization:manage')) return;
    const targetId = company.id;
    const statusEl = el<HTMLParagraphElement>('#mva-goal-status');
    hideBtn.disabled = true;
    setStatus(statusEl, '');
    void updateMvaGoalSettings(targetId, { goal_hidden: true })
      .then(() => {
        if (getActiveCompany()?.id !== targetId) return;
        show(el<HTMLElement>('#mva-goal-card'), false);
      })
      .catch((error: unknown) => {
        if (getActiveCompany()?.id !== targetId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke skjule målet akkurat nå.', 'Could not hide the goal right now.'),
        );
      })
      .finally(() => {
        hideBtn.disabled = false;
      });
  });
}

export function loadDashboardMvaGoal(
  company: Company,
  getActiveCompany: () => Company | null,
): void {
  const card = maybe<HTMLElement>('#mva-goal-card');
  if (card === null) return;
  show(card, false);
  // Registered companies and private individuals never show the "become VAT-registered" goal
  // on the overview, so skip the extra /mva/registrering round-trip completely.
  if (company.is_private === true || company.orgnr === null || company.vat_registered) return;
  const targetId = company.id;
  void getMvaRegistration(targetId)
    .then((data) => {
      const current = getActiveCompany();
      if (current?.id === targetId) {
        renderMvaGoalCard(current, data);
      }
    })
    .catch(() => {
      if (getActiveCompany()?.id === targetId) {
        show(card, false);
      }
    });
}
