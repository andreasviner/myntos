/**
 * E-invoice (EHF) receiving nudge controller for the signed-in dashboard (`/`).
 *
 * Extracted from `index.astro` to keep the overview script modular and easy to
 * maintain. Supports suppression while the Day-1 First-Action Hub is visible so
 * new companies are never stacked with competing setup banners.
 */

import { ApiError, getPeppol, type Company, type PeppolStanding } from './api';
import { el, maybe, setStatus, show } from './dom';
import {
  activateCompanyEhf,
  checkCompanyExternalReceiving,
  completeConfirmAndActivateEhf,
  startConfirmAndActivateEhf,
} from './ehf-setup';
import { t } from './i18n';
import {
  ACTIVATE_BOTH_LABEL,
  ACTIVATE_SEND_ONLY_LABEL,
  CONFIRM_AND_ACTIVATE_LABEL,
  CONFIRM_AND_ENABLE_RECEIVING_LABEL,
  ENABLE_RECEIVING_LABEL,
  dismissEhfNudge,
  externalReceivingConflictHint,
  isEhfNudgeDismissed,
  needsReceivingNudge,
  setupOutcomeSentence,
  takePendingEhfSetup,
  type EhfSetupMode,
  type ExternalReceivingState,
} from './peppol';
import { canInCompany, isTestCompany } from './session';

export interface DashboardEhfNudgeDeps {
  getActiveCompany: () => Company | null;
  onCompanyConfirmed: (saved: Company) => void;
  getPageStatus: () => HTMLParagraphElement;
}

export interface DashboardEhfNudgeController {
  wire: () => void;
  reset: () => void;
  loadForCompany: (company: Company, callbackErrorMarker: string | null) => void;
  setSuppressed: (suppressed: boolean) => void;
}

export function createDashboardEhfNudge(
  deps: DashboardEhfNudgeDeps,
): DashboardEhfNudgeController {
  let peppol: PeppolStanding | null = null;
  let externalReceiving: ExternalReceivingState = 'unknown';
  let suppressed = false;
  let loadToken = 0;
  let inFlight = false;
  let completingPending = false;

  function draw(company: Company | null): void {
    const card = el('#ehf-nudge');
    if (company === null || suppressed || completingPending) {
      show(card, false);
      return;
    }
    const visible =
      needsReceivingNudge(peppol, {
        isSandbox: isTestCompany(company),
        canManage: canInCompany(company, 'organization:manage'),
      }) && !isEhfNudgeDismissed(company.id);
    show(card, visible);
    if (!visible || peppol === null) return;

    const taken = externalReceiving === 'taken';
    const confirmed = peppol.company_confirmed;
    const canSend = peppol.can_send;

    el('#ehf-nudge-title').textContent = canSend
      ? t('Slå på mottak av e-faktura (EHF)', 'Turn on e-invoice (EHF) receiving')
      : t(
          'Gjør selskapet klart for e-faktura (EHF) i 2027',
          'Get your company ready for e-invoicing (EHF) in 2027',
        );
    el('#ehf-nudge-text').textContent = canSend
      ? t(
          'Sending av e-faktura er på, men mottak er fortsatt av. Slå på mottak nå, så kommer leverandørfakturaer rett inn under Innboks.',
          'Sending e-invoices is enabled, but receiving is still off. Turn on receiving now so supplier invoices arrive straight in Inbox.',
        )
      : t(
          'Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura (EHF). Slå på både sending og mottak nå, så kommer leverandørfakturaer rett inn i Myntos.',
          'From 1 January 2027, invoices to other businesses must be sent as e-invoices (EHF). Turn on both sending and receiving now so supplier invoices arrive straight in Myntos.',
        );
    el('#ehf-nudge-conflict').textContent = taken ? externalReceivingConflictHint() : '';
    show(el('#ehf-nudge-conflict'), taken);

    const activateBtn = el<HTMLButtonElement>('#ehf-nudge-activate');
    if (!confirmed) {
      activateBtn.textContent = canSend
        ? CONFIRM_AND_ENABLE_RECEIVING_LABEL
        : CONFIRM_AND_ACTIVATE_LABEL;
    } else {
      activateBtn.textContent = canSend ? ENABLE_RECEIVING_LABEL : ACTIVATE_BOTH_LABEL;
    }
    const sendOnlyBtn = el<HTMLButtonElement>('#ehf-nudge-send-only');
    sendOnlyBtn.textContent = ACTIVATE_SEND_ONLY_LABEL;
    show(sendOnlyBtn, !canSend && taken);
  }

  function wire(): void {
    const activateBtn = el<HTMLButtonElement>('#ehf-nudge-activate');
    const sendOnlyBtn = el<HTMLButtonElement>('#ehf-nudge-send-only');
    const dismissBtn = el<HTMLButtonElement>('#ehf-nudge-dismiss');
    const nudgeStatus = el<HTMLParagraphElement>('#ehf-nudge-status');
    const addressLink = el<HTMLAnchorElement>('#ehf-nudge-address');

    const runAction = (mode: EhfSetupMode): void => {
      if (inFlight || completingPending) return;
      const company = deps.getActiveCompany();
      if (
        company === null ||
        peppol === null ||
        company.orgnr === null ||
        isTestCompany(company) ||
        !canInCompany(company, 'organization:manage')
      ) {
        return;
      }
      const targetCompanyId = company.id;
      const token = loadToken;
      const needsConfirm = !peppol.company_confirmed;
      const fallbackToSendOnly = mode === 'send_and_receive' && !peppol.can_send;
      let redirecting = false;
      inFlight = true;
      activateBtn.disabled = true;
      sendOnlyBtn.disabled = true;
      show(addressLink, false);
      setStatus(
        nudgeStatus,
        needsConfirm
          ? t(
              'Bekrefter selskapet i Altinn og aktiverer e-faktura …',
              'Confirming company in Altinn and activating e-invoicing …',
            )
          : t('Aktiverer e-faktura …', 'Activating e-invoicing …'),
        'ok',
      );
      const isCurrent = (): boolean =>
        token === loadToken && deps.getActiveCompany()?.id === targetCompanyId;
      const execute = async (): Promise<void> => {
        if (needsConfirm) {
          const result = await startConfirmAndActivateEhf(company, mode, '/', {
            fallbackToSendOnly,
            onCompanyConfirmed: (saved) => {
              if (!isCurrent()) return;
              deps.onCompanyConfirmed(saved);
              if (peppol !== null) peppol = { ...peppol, company_confirmed: true };
            },
          });
          if (result.status === 'redirecting') {
            redirecting = true;
            return;
          }
          if (!isCurrent()) return;
          if (result.status === 'cancelled') {
            setStatus(
              nudgeStatus,
              t(
                'Eierskapet ble ikke bekreftet. Du kan prøve igjen eller bekrefte under «Innstillinger for selskapet».',
                'Ownership was not confirmed. You can try again or confirm under "Company settings".',
              ),
            );
            return;
          }
          const activation = result.activation!;
          peppol = activation.standing;
          if (activation.receivingConflictFallback) externalReceiving = 'taken';
          draw(deps.getActiveCompany() ?? company);
          setStatus(
            deps.getPageStatus(),
            setupOutcomeSentence({
              canReceive: activation.standing.can_receive,
              receivingConflictFallback: activation.receivingConflictFallback,
              confirmedNow: true,
            }),
            'ok',
          );
          return;
        }
        const activation = await activateCompanyEhf(targetCompanyId, mode, { fallbackToSendOnly });
        if (!isCurrent()) return;
        peppol = activation.standing;
        if (activation.receivingConflictFallback) externalReceiving = 'taken';
        draw(deps.getActiveCompany() ?? company);
        setStatus(
          deps.getPageStatus(),
          setupOutcomeSentence({
            canReceive: activation.standing.can_receive,
            receivingConflictFallback: activation.receivingConflictFallback,
            confirmedNow: false,
          }),
          'ok',
        );
      };
      void execute()
        .catch((error: unknown) => {
          if (!isCurrent()) return;
          if (error instanceof ApiError && error.code === 'company_address_missing') {
            show(addressLink, true);
          }
          draw(deps.getActiveCompany() ?? company);
          setStatus(
            nudgeStatus,
            error instanceof ApiError
              ? error.message
              : t(
                  'Fikk ikke aktivert e-faktura akkurat nå. Prøv igjen.',
                  'Could not activate e-invoicing right now. Please try again.',
                ),
          );
        })
        .finally(() => {
          if (token !== loadToken) return;
          inFlight = false;
          if (!redirecting) {
            activateBtn.disabled = false;
            sendOnlyBtn.disabled = false;
          }
        });
    };

    activateBtn.addEventListener('click', () => runAction('send_and_receive'));
    sendOnlyBtn.addEventListener('click', () => runAction('send_only'));
    dismissBtn.addEventListener('click', () => {
      const company = deps.getActiveCompany();
      if (company !== null) dismissEhfNudge(company.id);
      show(el('#ehf-nudge'), false);
    });
  }

  function reset(): void {
    loadToken += 1;
    peppol = null;
    externalReceiving = 'unknown';
    inFlight = false;
    completingPending = false;
    const activateBtn = maybe<HTMLButtonElement>('#ehf-nudge-activate');
    if (activateBtn !== null) activateBtn.disabled = false;
    const sendOnlyBtn = maybe<HTMLButtonElement>('#ehf-nudge-send-only');
    if (sendOnlyBtn !== null) sendOnlyBtn.disabled = false;
    setStatus(el<HTMLParagraphElement>('#ehf-nudge-status'), '');
    show(el('#ehf-nudge-address'), false);
    show(el('#ehf-nudge'), false);
  }

  function loadForCompany(company: Company, callbackErrorMarker: string | null): void {
    reset();
    if (
      company.orgnr === null ||
      isTestCompany(company) ||
      !canInCompany(company, 'organization:manage')
    ) {
      return;
    }
    const targetCompanyId = company.id;
    const token = loadToken;
    const isCurrent = (): boolean =>
      token === loadToken && deps.getActiveCompany()?.id === targetCompanyId;
    const pendingEhf =
      callbackErrorMarker === null ? takePendingEhfSetup('/', targetCompanyId) : null;

    void getPeppol(targetCompanyId)
      .then(async (standing) => {
        if (!isCurrent()) return;
        peppol = standing;
        if (pendingEhf !== null && standing.available && !standing.can_receive) {
          completingPending = true;
          try {
            const active = deps.getActiveCompany() ?? company;
            const result = await completeConfirmAndActivateEhf(active, pendingEhf.mode, {
              fallbackToSendOnly: pendingEhf.mode === 'send_and_receive' && !standing.can_send,
              onCompanyConfirmed: (saved) => {
                if (!isCurrent()) return;
                deps.onCompanyConfirmed(saved);
                if (peppol !== null) peppol = { ...peppol, company_confirmed: true };
              },
            });
            if (!isCurrent()) return;
            if (result.status === 'done' && result.activation !== undefined) {
              peppol = result.activation.standing;
              if (result.activation.receivingConflictFallback) externalReceiving = 'taken';
              setStatus(
                deps.getPageStatus(),
                setupOutcomeSentence({
                  canReceive: result.activation.standing.can_receive,
                  receivingConflictFallback: result.activation.receivingConflictFallback,
                  confirmedNow: !company.verified,
                }),
                'ok',
              );
            } else if (result.status === 'cancelled') {
              setStatus(
                deps.getPageStatus(),
                t(
                  'Eierskapet ble ikke bekreftet. Du kan prøve igjen når du vil aktivere e-faktura.',
                  'Ownership was not confirmed. You can try again whenever you want to activate e-invoicing.',
                ),
              );
            }
          } catch (ehfError: unknown) {
            if (!isCurrent()) return;
            if (deps.getActiveCompany()?.verified && peppol !== null) {
              peppol = { ...peppol, company_confirmed: true };
            }
            setStatus(
              deps.getPageStatus(),
              ehfError instanceof ApiError
                ? ehfError.message
                : t(
                    'Fikk ikke aktivert e-faktura. Prøv igjen.',
                    'Could not activate e-invoicing. Please try again.',
                  ),
            );
          } finally {
            if (token === loadToken) completingPending = false;
          }
        }
        if (!isCurrent()) return;
        draw(deps.getActiveCompany() ?? company);
        if (
          needsReceivingNudge(peppol, { isSandbox: false, canManage: true }) &&
          !isEhfNudgeDismissed(targetCompanyId)
        ) {
          void checkCompanyExternalReceiving(targetCompanyId, company.orgnr).then((detected) => {
            if (!isCurrent()) return;
            externalReceiving = detected;
            draw(deps.getActiveCompany());
          });
        }
      })
      .catch(() => undefined);
  }

  return {
    wire,
    reset,
    loadForCompany,
    setSuppressed: (nextSuppressed: boolean) => {
      suppressed = nextSuppressed;
      draw(deps.getActiveCompany());
    },
  };
}
