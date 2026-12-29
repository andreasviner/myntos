/**
 * Step 2 & Step 3 EHF (Peppol) setup controller for `/nytt-selskap/`.
 * Extracted out of `nytt-selskap.astro` to keep page code modular.
 */

import { ApiError, getPeppolAvailability, type Company, type RegisteredUnit } from '../api';
import { el, setStatus, show } from '../dom';
import {
  activateCompanyEhf,
  checkCompanyExternalReceiving,
  completeConfirmAndActivateEhf,
  startConfirmAndActivateEhf,
} from '../ehf-setup';
import { t } from '../i18n';
import {
  ACTIVATE_BOTH_LABEL,
  ACTIVATE_SEND_ONLY_LABEL,
  CONFIRM_AND_ACTIVATE_LABEL,
  ENABLE_RECEIVING_LABEL,
  defaultSetupMode,
  dismissEhfNudge,
  externalReceivingConflictHint,
  externalReceivingState,
  setupOutcomeSentence,
  type EhfSetupMode,
  type ExternalReceivingState,
  type PendingEhfSetup,
} from '../peppol';
import { deletedYear } from '../register';
import { canInCompany, isSandboxOrgnr } from '../session';
import { digitsOf } from './altinn';

export type Step3EhfKind = 'hidden' | 'confirm_and_activate' | 'activate' | 'enable_receiving';

export interface EhfWizardDeps {
  selskapForm: HTMLFormElement;
  getRegistered: () => RegisteredUnit | null;
  getFromAltinn: () => string | null;
  getFromAltinnDeleted: () => string | null;
  getCreatedCompany: () => Company | null;
  onCompanyConfirmed: (saved: Company) => void;
  onAvailabilityChanged: () => void;
}

export interface EhfWizardController {
  isAvailable: () => boolean;
  hideStep2: () => void;
  checkStep2: (orgnr: string, deleted: boolean) => void;
  readStep2Choice: () => {
    shown: boolean;
    wantEhf: boolean;
    mode: EhfSetupMode;
    elma: ExternalReceivingState;
  };
  resetStep3ForNewCompany: (elma: ExternalReceivingState) => void;
  showStep3Card: (
    kind: Step3EhfKind,
    options?: {
      elma?: ExternalReceivingState;
      wantReceiving?: boolean;
      statusMessage?: string;
      showAddressLink?: boolean;
    },
  ) => void;
  probeStep3ExternalReceiving: (company: Company) => void;
  completePendingReturn: (target: Company, pending: PendingEhfSetup) => Promise<void>;
  probeAvailabilityInBackground: () => void;
}

export function createEhfWizard(deps: EhfWizardDeps): EhfWizardController {
  const ehfBlock = el<HTMLFieldSetElement>('#ehf-oppsett');
  const ehfSendCheck = el<HTMLInputElement>('#ehf-aktiver-send');
  const ehfReceiveCheck = el<HTMLInputElement>('#ehf-aktiver-mottak');
  const ehfReceiveRow = el<HTMLLabelElement>('#ehf-aktiver-mottak-rad');
  const ehfConflict = el<HTMLParagraphElement>('#ehf-oppsett-konflikt');
  const ehfNote = el<HTMLParagraphElement>('#ehf-oppsett-merknad');

  const ferdigEhfCard = el<HTMLDivElement>('#ferdig-ehf-kort');
  const ferdigEhfTitle = el<HTMLHeadingElement>('#ferdig-ehf-tittel');
  const ferdigEhfText = el<HTMLParagraphElement>('#ferdig-ehf-tekst');
  const ferdigEhfConflict = el<HTMLParagraphElement>('#ferdig-ehf-konflikt');
  const ferdigEhfReceiveRow = el<HTMLLabelElement>('#ferdig-ehf-mottak-rad');
  const ferdigEhfReceiveCheck = el<HTMLInputElement>('#ferdig-ehf-mottak');
  const ferdigEhfStatus = el<HTMLParagraphElement>('#ferdig-ehf-status');
  const ferdigEhfBtn = el<HTMLButtonElement>('#ferdig-ehf-knapp');
  const ferdigEhfLaterBtn = el<HTMLButtonElement>('#ferdig-ehf-senere');
  const ferdigEhfAddressLink = el<HTMLAnchorElement>('#ferdig-ehf-adresse');

  let peppolAvailable = false;
  let step2CheckedOrgnr: string | null = null;
  let step2ElmaTicket = 0;
  let step2ElmaState: ExternalReceivingState = 'unknown';
  let step2ReceivingTouched = false;

  let step3EhfKind: Step3EhfKind = 'hidden';
  let step3ElmaState: ExternalReceivingState = 'unknown';
  let step3ReceivingTouched = false;

  function drawStep2(orgnr: string, deleted: boolean): void {
    // Only show Step 2 inline EHF checkboxes when the company came from Altinn
    // so ownership confirmation + EHF activation happen in one submit. For manual
    // orgnr entry, EHF is introduced once in Step 3 instead of asking twice.
    const offer =
      peppolAvailable &&
      deps.getFromAltinn() === orgnr &&
      orgnr.length === 9 &&
      !isSandboxOrgnr(orgnr) &&
      !deleted;
    show(ehfBlock, offer);
    if (!offer) return;

    const taken = step2ElmaState === 'taken';
    if (taken) ehfConflict.textContent = externalReceivingConflictHint();
    show(ehfConflict, taken);

    if (!ehfSendCheck.checked) {
      ehfReceiveCheck.checked = false;
      ehfReceiveCheck.disabled = true;
      show(ehfReceiveRow, false);
      ehfNote.textContent = t(
        'Du kan aktivere e-faktura senere under Innstillinger for selskapet → Tilkoblinger → E-faktura.',
        'You can activate e-invoicing later under Company settings → Connections → E-invoicing.',
      );
      show(ehfNote, true);
      return;
    }

    ehfReceiveCheck.disabled = false;
    show(ehfReceiveRow, true);
    if (!step2ReceivingTouched) {
      ehfReceiveCheck.checked = defaultSetupMode(step2ElmaState) === 'send_and_receive';
    }

    ehfNote.textContent = t(
      'Selskapet bekreftes i Altinn og e-faktura aktiveres med en gang. Du kan slå av mottak når som helst under Innstillinger for selskapet → Tilkoblinger → E-faktura.',
      'The company is confirmed in Altinn and e-invoicing is activated right away. You can turn off receiving anytime under Company settings → Connections → E-invoicing.',
    );
    show(ehfNote, true);
  }

  function checkStep2(orgnr: string, deleted: boolean): void {
    if (
      !peppolAvailable ||
      deps.getFromAltinn() !== orgnr ||
      orgnr.length !== 9 ||
      isSandboxOrgnr(orgnr) ||
      deleted
    ) {
      step2ElmaTicket += 1;
      step2CheckedOrgnr = null;
      drawStep2(orgnr, deleted);
      return;
    }
    if (step2CheckedOrgnr === orgnr) {
      drawStep2(orgnr, deleted);
      return;
    }
    step2CheckedOrgnr = orgnr;
    step2ElmaState = 'unknown';
    step2ReceivingTouched = false;
    ehfSendCheck.checked = true;
    ehfReceiveCheck.checked = true;
    drawStep2(orgnr, deleted);

    const ticket = ++step2ElmaTicket;
    void getPeppolAvailability(orgnr)
      .then((res) => {
        if (ticket !== step2ElmaTicket) return;
        peppolAvailable = res.available;
        step2ElmaState = externalReceivingState(res.already_receiving_on_peppol);
        const currentUnit = deps.getRegistered();
        const stillDeleted =
          (currentUnit?.orgnr === orgnr && deletedYear(currentUnit) !== null) ||
          deps.getFromAltinnDeleted() === orgnr;
        drawStep2(orgnr, stillDeleted);
      })
      .catch(() => {
        if (ticket === step2ElmaTicket) step2CheckedOrgnr = null;
      });
  }

  ehfSendCheck.addEventListener('change', () => {
    const data = new FormData(deps.selskapForm);
    const orgnr = digitsOf(String(data.get('orgnr') ?? ''));
    const unit = deps.getRegistered();
    const deleted =
      (unit?.orgnr === orgnr && deletedYear(unit) !== null) ||
      deps.getFromAltinnDeleted() === orgnr;
    if (ehfSendCheck.checked && !step2ReceivingTouched) {
      ehfReceiveCheck.checked = defaultSetupMode(step2ElmaState) === 'send_and_receive';
    }
    drawStep2(orgnr, deleted);
  });

  ehfReceiveCheck.addEventListener('change', () => {
    step2ReceivingTouched = true;
  });

  function syncStep3ButtonLabel(): void {
    if (step3EhfKind === 'enable_receiving') {
      ferdigEhfBtn.textContent = ENABLE_RECEIVING_LABEL;
      return;
    }
    if (step3EhfKind === 'confirm_and_activate') {
      ferdigEhfBtn.textContent = CONFIRM_AND_ACTIVATE_LABEL;
      return;
    }
    ferdigEhfBtn.textContent = ferdigEhfReceiveCheck.checked
      ? ACTIVATE_BOTH_LABEL
      : ACTIVATE_SEND_ONLY_LABEL;
  }

  function showStep3Card(
    kind: Step3EhfKind,
    options: {
      elma?: ExternalReceivingState;
      wantReceiving?: boolean;
      statusMessage?: string;
      showAddressLink?: boolean;
    } = {},
  ): void {
    step3EhfKind = kind;
    if (options.elma !== undefined) step3ElmaState = options.elma;
    show(ferdigEhfCard, kind !== 'hidden');
    if (kind === 'hidden') return;

    const taken = step3ElmaState === 'taken';
    if (taken) ferdigEhfConflict.textContent = externalReceivingConflictHint();
    show(ferdigEhfConflict, taken);
    show(ferdigEhfAddressLink, options.showAddressLink === true);
    setStatus(ferdigEhfStatus, options.statusMessage ?? '');

    if (kind === 'enable_receiving') {
      ferdigEhfTitle.textContent = t(
        'Slå på mottak av e-faktura (EHF)',
        'Turn on e-invoice (EHF) receiving',
      );
      ferdigEhfText.textContent = t(
        'Sending av e-faktura er allerede aktivert. Når mottak er slått av i det forrige regnskapsprogrammet, trykker du her for å motta leverandørfakturaer rett i Myntos.',
        'Sending e-invoices is already activated. Once receiving is disabled in your previous accounting software, click here to receive supplier invoices directly in Myntos.',
      );
      show(ferdigEhfReceiveRow, false);
    } else if (kind === 'confirm_and_activate') {
      ferdigEhfTitle.textContent = t(
        'Bekreft selskapet og aktiver e-faktura (EHF)',
        'Confirm company and activate e-invoicing (EHF)',
      );
      ferdigEhfText.textContent = t(
        'Bekreft eierskapet med ID-porten, så aktiverer vi e-faktura (EHF) i samme steg. Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura, og med mottak på kommer leverandørfakturaer rett inn under Innboks.',
        'Confirm ownership with ID-porten and we will activate e-invoicing (EHF) in the same step. From 1 January 2027, invoices to other businesses must be sent as e-invoices, and with receiving enabled, supplier invoices arrive directly in Inbox.',
      );
      if (options.wantReceiving !== undefined) {
        ferdigEhfReceiveCheck.checked = options.wantReceiving;
      } else if (!step3ReceivingTouched) {
        ferdigEhfReceiveCheck.checked = defaultSetupMode(step3ElmaState) === 'send_and_receive';
      }
      show(ferdigEhfReceiveRow, true);
    } else {
      ferdigEhfTitle.textContent = t('Aktiver e-faktura (EHF)', 'Activate e-invoicing (EHF)');
      ferdigEhfText.textContent = t(
        'Selskapet er bekreftet i Altinn. Trykk under for å aktivere e-faktura (EHF) nå.',
        'The company is confirmed in Altinn. Click below to activate e-invoicing (EHF) now.',
      );
      if (options.wantReceiving !== undefined) {
        ferdigEhfReceiveCheck.checked = options.wantReceiving;
      } else if (!step3ReceivingTouched) {
        ferdigEhfReceiveCheck.checked = defaultSetupMode(step3ElmaState) === 'send_and_receive';
      }
      show(ferdigEhfReceiveRow, true);
    }
    syncStep3ButtonLabel();
  }

  ferdigEhfReceiveCheck.addEventListener('change', () => {
    step3ReceivingTouched = true;
    syncStep3ButtonLabel();
  });

  ferdigEhfBtn.addEventListener('click', () => {
    const company = deps.getCreatedCompany();
    if (
      company === null ||
      !canInCompany(company, 'organization:manage') ||
      ferdigEhfBtn.disabled
    ) {
      return;
    }
    const companyId = company.id;

    const mode: EhfSetupMode =
      step3EhfKind === 'enable_receiving'
        ? 'send_and_receive'
        : ferdigEhfReceiveCheck.checked
          ? 'send_and_receive'
          : 'send_only';
    const wasUnconfirmed = !company.verified;
    let redirecting = false;

    ferdigEhfBtn.disabled = true;
    show(ferdigEhfAddressLink, false);
    setStatus(
      ferdigEhfStatus,
      wasUnconfirmed
        ? t(
            'Bekrefter selskapet i Altinn og aktiverer e-faktura …',
            'Confirming company in Altinn and activating e-invoicing …',
          )
        : t('Aktiverer e-faktura …', 'Activating e-invoicing …'),
      'ok',
    );

    const run = async (): Promise<void> => {
      if (wasUnconfirmed) {
        const result = await startConfirmAndActivateEhf(company, mode, '/nytt-selskap/', {
          fallbackToSendOnly: true,
          onCompanyConfirmed: deps.onCompanyConfirmed,
        });
        if (result.status === 'redirecting') {
          redirecting = true;
          window.addEventListener(
            'pageshow',
            () => {
              ferdigEhfBtn.disabled = false;
              setStatus(ferdigEhfStatus, '');
            },
            { once: true },
          );
          return;
        }
        if (deps.getCreatedCompany()?.id !== companyId) return;
        if (result.status === 'cancelled') {
          setStatus(
            ferdigEhfStatus,
            t(
              'Eierskapet ble ikke bekreftet. Du kan gjøre det nå eller senere under «Innstillinger for selskapet».',
              'Ownership was not confirmed. You can do it now or later under "Company settings".',
            ),
          );
          return;
        }
        const activation = result.activation!;
        setStatus(
          el('#ferdig-status'),
          setupOutcomeSentence({
            canReceive: activation.standing.can_receive,
            receivingConflictFallback: activation.receivingConflictFallback,
            confirmedNow: true,
          }),
          'ok',
        );
        if (activation.standing.can_receive) {
          showStep3Card('hidden');
        } else if (activation.receivingConflictFallback || step3ElmaState === 'taken') {
          showStep3Card('enable_receiving', { elma: 'taken' });
        } else {
          showStep3Card('hidden');
        }
        return;
      }

      const fallbackToSendOnly = step3EhfKind !== 'enable_receiving';
      const activation = await activateCompanyEhf(companyId, mode, { fallbackToSendOnly });
      if (deps.getCreatedCompany()?.id !== companyId) return;
      setStatus(
        el('#ferdig-status'),
        setupOutcomeSentence({
          canReceive: activation.standing.can_receive,
          receivingConflictFallback: activation.receivingConflictFallback,
          confirmedNow: false,
        }),
        'ok',
      );
      if (activation.standing.can_receive) {
        showStep3Card('hidden');
      } else if (activation.receivingConflictFallback) {
        showStep3Card('enable_receiving', { elma: 'taken' });
      } else {
        showStep3Card('hidden');
      }
    };

    void run()
      .catch((error: unknown) => {
        if (deps.getCreatedCompany()?.id !== companyId) return;
        if (error instanceof ApiError && error.code === 'company_address_missing') {
          show(ferdigEhfAddressLink, true);
        }
        if (deps.getCreatedCompany()?.verified && step3EhfKind === 'confirm_and_activate') {
          showStep3Card('activate', {
            wantReceiving: ferdigEhfReceiveCheck.checked,
            showAddressLink: error instanceof ApiError && error.code === 'company_address_missing',
            statusMessage:
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke aktivert e-faktura akkurat nå. Prøv igjen.',
                    'We could not activate e-invoicing right now. Please try again.',
                  ),
          });
          setStatus(
            el('#ferdig-status'),
            t('Eierskapet er bekreftet i Altinn.', 'Ownership is confirmed in Altinn.'),
            'ok',
          );
          return;
        }
        setStatus(
          ferdigEhfStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke fullført oppsettet for e-faktura. Prøv igjen.',
                'We could not complete e-invoicing setup. Please try again.',
              ),
        );
      })
      .finally(() => {
        if (!redirecting) ferdigEhfBtn.disabled = false;
      });
  });

  ferdigEhfLaterBtn.addEventListener('click', () => {
    const company = deps.getCreatedCompany();
    if (company !== null) dismissEhfNudge(company.id);
    showStep3Card('hidden');
  });

  return {
    isAvailable: () => peppolAvailable,
    hideStep2: () => {
      step2ElmaTicket += 1;
      step2CheckedOrgnr = null;
      show(ehfBlock, false);
    },
    checkStep2,
    readStep2Choice: () => ({
      shown: !ehfBlock.hidden,
      wantEhf: !ehfBlock.hidden && ehfSendCheck.checked,
      mode: ehfReceiveCheck.checked ? 'send_and_receive' : 'send_only',
      elma: step2ElmaState,
    }),
    resetStep3ForNewCompany: (elma: ExternalReceivingState) => {
      step3ElmaState = elma;
      step3ReceivingTouched = false;
      showStep3Card('hidden');
    },
    showStep3Card,
    probeStep3ExternalReceiving: (company: Company) => {
      void checkCompanyExternalReceiving(company.id, company.orgnr)
        .then((detected) => {
          if (deps.getCreatedCompany()?.id !== company.id || step3EhfKind !== 'confirm_and_activate') {
            return;
          }
          step3ElmaState = detected;
          if (detected === 'taken') {
            ferdigEhfConflict.textContent = externalReceivingConflictHint();
            show(ferdigEhfConflict, true);
            if (!step3ReceivingTouched && !ferdigEhfBtn.disabled) {
              ferdigEhfReceiveCheck.checked = false;
              syncStep3ButtonLabel();
            }
          }
        })
        .catch(() => undefined);
    },
    completePendingReturn: async (target: Company, pending: PendingEhfSetup) => {
      setStatus(
        el('#ferdig-status'),
        t(
          'Bekrefter selskapet i Altinn og aktiverer e-faktura …',
          'Confirming company in Altinn and activating e-invoicing …',
        ),
        'ok',
      );
      try {
        const result = await completeConfirmAndActivateEhf(target, pending.mode, {
          fallbackToSendOnly: true,
          onCompanyConfirmed: deps.onCompanyConfirmed,
        });
        if (result.status === 'cancelled') {
          setStatus(
            el('#ferdig-status'),
            t(
              'Eierskapet er ikke bekreftet. Det kan gjøres her eller senere under «Innstillinger for selskapet».',
              'Ownership is not confirmed. You can do it here or later under "Company settings".',
            ),
          );
          showStep3Card('confirm_and_activate', {
            wantReceiving: pending.mode === 'send_and_receive',
          });
        } else if (result.activation !== undefined) {
          setStatus(
            el('#ferdig-status'),
            setupOutcomeSentence({
              canReceive: result.activation.standing.can_receive,
              receivingConflictFallback: result.activation.receivingConflictFallback,
              confirmedNow: !target.verified,
            }),
            'ok',
          );
          if (
            !result.activation.standing.can_receive &&
            result.activation.receivingConflictFallback
          ) {
            showStep3Card('enable_receiving', { elma: 'taken' });
          } else {
            showStep3Card('hidden');
          }
        }
      } catch (error: unknown) {
        const confirmedNow = deps.getCreatedCompany()?.verified === true;
        if (confirmedNow) {
          setStatus(
            el('#ferdig-status'),
            t('Eierskapet er bekreftet i Altinn.', 'Ownership is confirmed in Altinn.'),
            'ok',
          );
          showStep3Card('activate', {
            wantReceiving: pending.mode === 'send_and_receive',
            showAddressLink: error instanceof ApiError && error.code === 'company_address_missing',
            statusMessage:
              error instanceof ApiError
                ? error.message
                : t(
                    'E-faktura ble ikke aktivert automatisk. Prøv igjen under.',
                    'E-invoicing was not activated automatically. Please try again below.',
                  ),
          });
        } else {
          setStatus(
            el('#ferdig-status'),
            error instanceof ApiError
              ? t(
                  `Eierskapet ble ikke bekreftet: ${error.message}`,
                  `Ownership was not confirmed: ${error.message}`,
                )
              : t(
                  'Eierskapet ble ikke bekreftet: vi fikk ikke kontakt med Altinn.',
                  'Ownership was not confirmed: we could not reach Altinn.',
                ),
          );
          showStep3Card('confirm_and_activate', {
            wantReceiving: pending.mode === 'send_and_receive',
          });
        }
      }
    },
    probeAvailabilityInBackground: () => {
      void getPeppolAvailability()
        .then((res) => {
          peppolAvailable = res.available;
          deps.onAvailabilityChanged();
        })
        .catch(() => undefined);
    },
  };
}
