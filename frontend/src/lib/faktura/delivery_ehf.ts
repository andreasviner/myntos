/**
 * Peppol / EHF activation setup card, sending, resending, pending status refresh, and invoice issuance.
 */
import {
  ApiError,
  checkFaktura,
  getForsendelse,
  issueFaktura,
  sendFaktura,
  type EhfSending,
  type Faktura,
} from '../api';
import { el, setStatus, show } from '../dom';
import { activateCompanyEhf, startConfirmAndActivateEhf } from '../ehf-setup';
import { isoDate } from '../format';
import { t } from '../i18n';
import { defaultSetupMode, type EhfSetupMode } from '../peppol';
import { setActiveCompany } from '../session';
import { setChecked } from './dom';
import {
  localizedActivateBothLabel,
  localizedActivateSendOnlyLabel,
  localizedConfirmAndActivateLabel,
  localizedExternalReceivingConflictHint,
  localizedSendingSentence,
  localizedSetupOutcomeSentence,
} from './labels';
import type { FakturaContext } from './state';

export function selectedSetupMode(_ctx: FakturaContext, receiveInputId: string): EhfSetupMode {
  return el<HTMLInputElement>(receiveInputId).checked ? 'send_and_receive' : 'send_only';
}

export function syncSetupLabels(_ctx: FakturaContext): void {
  const setupReceive = el<HTMLInputElement>('#efaktura-setup-receive');
  const reviewReceive = el<HTMLInputElement>('#review-efaktura-receive');
  el<HTMLButtonElement>('#efaktura-setup-activate').textContent = setupReceive.checked
    ? localizedActivateBothLabel()
    : localizedActivateSendOnlyLabel();
  el<HTMLButtonElement>('#review-efaktura-activate').textContent = reviewReceive.checked
    ? localizedActivateBothLabel()
    : localizedActivateSendOnlyLabel();
  el<HTMLButtonElement>('#efaktura-setup-confirm').textContent =
    localizedConfirmAndActivateLabel();
  el<HTMLButtonElement>('#review-efaktura-confirm').textContent =
    localizedConfirmAndActivateLabel();
}

export function renderSetupCard(ctx: FakturaContext): void {
  el('#efaktura-setup-date').textContent = isoDate(ctx.state.catalogue.e_invoice_mandatory_from);
  const confirmed = ctx.state.peppol?.company_confirmed === true;
  const taken = ctx.state.externalReceiving === 'taken';
  const setupReceive = el<HTMLInputElement>('#efaktura-setup-receive');
  const reviewReceive = el<HTMLInputElement>('#review-efaktura-receive');
  if (!ctx.state.setupReceivingTouched) {
    const wantReceive = defaultSetupMode(ctx.state.externalReceiving) === 'send_and_receive';
    setupReceive.checked = wantReceive;
    reviewReceive.checked = wantReceive;
  }
  const conflictText = taken ? localizedExternalReceivingConflictHint() : '';
  el('#efaktura-setup-conflict').textContent = conflictText;
  el('#review-efaktura-conflict').textContent = conflictText;
  show(el('#efaktura-setup-conflict'), taken);
  show(el('#review-efaktura-conflict'), taken);
  show(el('#efaktura-setup-receive-row'), ctx.state.mayRegister);
  show(el('#review-efaktura-receive-row'), ctx.state.mayRegister);

  const step = el('#efaktura-setup-step');
  if (!confirmed && ctx.state.mayRegister) {
    step.textContent = t(
      'Bekreft selskapet med ID-porten, så aktiverer vi e-faktura (EHF) automatisk i samme steg.',
      'Confirm the company with ID-porten and we will activate e-invoicing (EHF) automatically in the same step.',
    );
  } else if (!confirmed) {
    step.textContent = t(
      'En eier eller administrator må bekrefte selskapet med ID-porten og aktivere e-faktura under Organisasjon → E-faktura før selskapet kan utstede fakturaer til andre bedrifter.',
      'An owner or administrator must confirm the company with ID-porten and activate e-invoicing under Organization → E-invoicing before the company can issue invoices to other businesses.',
    );
  } else if (ctx.state.mayRegister) {
    step.textContent = t(
      'Selskapet er bekreftet i Altinn. Trykk på knappen under for å aktivere e-faktura med en gang.',
      'The company is confirmed in Altinn. Press the button below to activate e-invoicing right away.',
    );
  } else {
    step.textContent = t(
      'En eier eller administrator må aktivere e-faktura under Organisasjon → E-faktura før selskapet kan utstede fakturaer til andre bedrifter.',
      'An owner or administrator must activate e-invoicing under Organization → E-invoicing before the company can issue invoices to other businesses.',
    );
  }
  show(el('#efaktura-setup-confirm'), !confirmed && ctx.state.mayRegister);
  show(el('#efaktura-setup-activate'), confirmed && ctx.state.mayRegister);
  show(el('#efaktura-setup-settings'), false);
  syncSetupLabels(ctx);
}

export function updateEfakturaNote(ctx: FakturaContext): void {
  el('#efaktura-note').textContent = t(
    `Fra ${isoDate(ctx.state.catalogue.e_invoice_mandatory_from)} skal salg til andre bokføringspliktige faktureres elektronisk (EHF). Myntos lager EHF-filen for hver utstedte faktura. `,
    `From ${isoDate(ctx.state.catalogue.e_invoice_mandatory_from)}, sales to other businesses with bookkeeping obligations must be invoiced electronically (EHF). Myntos generates the EHF file for every issued invoice. `,
  ) + ctx.actions.efakturaNote(ctx.state.peppol);
}

/**
 * Send an issued document as EHF, after the person has said yes to where it goes.
 *
 * For a document issued earlier and not sent: one that failed, or one issued
 * with «Utsted uten å sende». A confirm() and not a review step: everything
 * there is to check was checked when the invoice was issued, and the EHF going
 * out is that same frozen file. What is left to decide is only whether, and to
 * whom, and an invoice that has gone cannot be called back.
 */
export async function sendEhf(ctx: FakturaContext, item: Faktura, status: HTMLElement): Promise<EhfSending | null> {
  const confirmed = window.confirm(
    t(
      `Sende ${item.document_type === 'kreditnota' ? 'kreditnota' : 'faktura'} ` +
        `${item.document_number} som EHF til ${item.buyer_name} (${item.buyer_orgnr})?\n\n` +
        'Den går rett inn i kundens regnskapssystem og kan ikke kalles tilbake.',
      `Send ${item.document_type === 'kreditnota' ? 'credit note' : 'invoice'} ` +
        `${item.document_number} as EHF to ${item.buyer_name} (${item.buyer_orgnr})?\n\n` +
        "It goes straight into the customer's accounting system and cannot be recalled.",
    ),
  );
  if (!confirmed) return null;
  return transmit(ctx, item, status);
}

/**
 * Send without asking, because the person has already said yes: on the
 * review, or in the confirm() that came before.
 *
 * Never throws. `lead` is what happened before the send (a credit note that
 * was just issued), so that a failed send does not hide it.
 */
export async function transmit(ctx: FakturaContext, 
  item: Faktura,
  status: HTMLElement,
  lead = '',
): Promise<EhfSending | null> {
  setStatus(status, `${lead}${t('Sender e-faktura (EHF) …', 'Sending e-invoice (EHF) …')}`, 'ok');
  let sent: EhfSending | null = null;
  try {
    sent = await sendFaktura(ctx.state.company.id, item.id);
    setStatus(
      status,
      lead + localizedSendingSentence(sent),
      sent.status === 'failed' ? 'error' : 'ok',
    );
  } catch (error: unknown) {
    const why = error instanceof ApiError ? error.message : null;
    setStatus(
      status,
      lead === ''
        ? (why ?? t('Sendingen feilet.', 'Sending failed.'))
        : `${lead}${t(
            `Den ble ikke sendt som EHF${why === null ? '.' : `: ${why}`}`,
            `It was not sent as EHF${why === null ? '.' : `: ${why}`}`,
          )}`,
    );
  }
  // Listed again either way: already_sent means another tab or person got
  // there first, and the list should say so instead of offering the button
  // again. Outside the try, so a list that fails to load is not reported as a
  // send that failed.
  await ctx.actions.refresh().catch(() => undefined);
  return sent;
}

/** Send the document on the done card, and redraw it as the backend now lists it. */
export async function sendFromDone(ctx: FakturaContext, item: Faktura, ask: boolean): Promise<void> {
  el<HTMLButtonElement>('#done-send').disabled = true;
  const status = el('#done-status');
  const sent = ask ? await sendEhf(ctx, item, status) : await transmit(ctx, item, status);
  // Also covers a send another tab got in first; the button comes back only
  // if there is still something to send.
  ctx.state.shown = ctx.state.documents.find((listed) => listed.id === item.id) ?? {
    ...item,
    ehf_sending: sent ?? item.ehf_sending,
  };
  ctx.actions.renderDoneSending(ctx.state.shown);
  // The sending line now says what the status said, and once is enough.
  if (sent !== null) setStatus(status, '');
}

/**
 * Ask once more about every send still waiting for a receipt.
 *
 * Each ask goes to the access point, so it is done after the list is on
 * screen, never before, and the list is drawn again only if something
 * changed. A send that cannot be asked about keeps the status it had.
 */
export async function refreshPending(ctx: FakturaContext): Promise<void> {
  const pending = ctx.state.documents.filter((item) => item.ehf_sending?.status === 'pending');
  if (pending.length === 0) return;
  let changed = false;
  await Promise.all(
    pending.map(async (item) => {
      try {
        const fresh = await getForsendelse(ctx.state.company.id, item.id);
        if (fresh.status !== item.ehf_sending?.status) changed = true;
        item.ehf_sending = fresh;
      } catch {
        // The stored status is still the last true thing known.
      }
    }),
  );
  if (!changed) return;
  ctx.actions.render(ctx.state.documents);
  if (ctx.state.viewing !== null) {
    const currentDetail = ctx.state.documents.find((item) => item.id === ctx.state.viewing?.id);
    if (currentDetail !== undefined) {
      ctx.state.viewing = currentDetail;
      ctx.actions.renderDetail(currentDetail);
    }
  }
  const current = ctx.state.shown === null ? undefined : ctx.state.documents.find((item) => item.id === ctx.state.shown?.id);
  if (current !== undefined) {
    ctx.state.shown = current;
    ctx.actions.renderDoneSending(current);
  }
}

// No confirm(): the review *is* the confirmation, and it says more than a
// dialog could, including where an EHF goes. What is left is to do it.
export function issue(ctx: FakturaContext, send: boolean): void {
  const draft = ctx.state.editing;
  if (draft === null) return;
  const how = ctx.state.reviewDelivery;
  ctx.dom.issueButton.disabled = true;
  ctx.dom.issueOnlyButton.disabled = true;
  setStatus(el('#review-status'), t('Utsteder …', 'Issuing …'), 'ok');
  void issueFaktura(ctx.state.company.id, draft.id)
    .then(async (issued) => {
      setStatus(el('#review-status'), '');
      await ctx.actions.refresh();
      // Cleared, then the preview refreshed, then the result shown, in that
      // order. The issue moved the series on, so the preview has to be asked
      // again; and resetForm() resets state while renderDone() shows the result.
      ctx.actions.resetForm();
      await Promise.all([ctx.actions.refreshKidPreview(), ctx.actions.refreshNumberSeries()]);
      ctx.actions.activateTab('ny');
      ctx.actions.renderDone(issued, how, send);
      // A second request, after the issue has committed: issuing and booking
      // is one transaction in our database, and handing a file to an access
      // point abroad cannot be part of it. An invoice that could not be sent
      // is still issued, and the done card offers the send again.
      if (send) await sendFromDone(ctx, issued, false);
    })
    .catch(async (error: unknown) => {
      setStatus(
        el('#review-status'),
        error instanceof ApiError
          ? error.message
          : t('Utstedelsen feilet.', 'Issuing failed.'),
      );
      ctx.dom.issueButton.disabled = false;
      ctx.dom.issueOnlyButton.disabled = false;
      // Re-read the checks so what is listed matches what the backend just
      // refused on, rather than what it said a moment earlier.
      try {
        ctx.actions.renderReview(draft, await checkFaktura(ctx.state.company.id, draft.id));
      } catch {
        // The refusal above is the message that matters; a second failure
        // here would only replace it with a less useful one.
      }
    });
}

export async function activateEhfInline(ctx: FakturaContext, 
  button: HTMLButtonElement,
  status: HTMLElement,
  mode: EhfSetupMode,
  confirmFirst: boolean,
  onActivated: (message: string) => Promise<void>,
): Promise<void> {
  button.disabled = true;
  setStatus(
    status,
    confirmFirst
      ? t(
          'Bekrefter selskapet i Altinn og aktiverer e-faktura …',
          'Confirming the company in Altinn and activating e-invoicing …',
        )
      : t('Aktiverer e-faktura …', 'Activating e-invoicing …'),
    'ok',
  );
  try {
    let activation;
    let confirmedNow = false;
    if (confirmFirst) {
      const result = await startConfirmAndActivateEhf(ctx.state.company, mode, '/faktura/', {
        fallbackToSendOnly: true,
        onCompanyConfirmed: (saved) => {
          ctx.state.company = saved;
          setActiveCompany(saved);
          if (ctx.state.peppol !== null) ctx.state.peppol = { ...ctx.state.peppol, company_confirmed: true };
        },
      });
      if (result.status === 'redirecting') return;
      if (result.status === 'cancelled') {
        setStatus(
          status,
          t(
            'Eierskapet ble ikke bekreftet. Du kan prøve igjen eller bekrefte under «Innstillinger for selskapet».',
            'Ownership was not confirmed. You can try again or confirm under "Company settings".',
          ),
        );
        return;
      }
      activation = result.activation!;
      confirmedNow = true;
    } else {
      activation = await activateCompanyEhf(ctx.state.company.id, mode, { fallbackToSendOnly: true });
    }
    ctx.state.peppol = activation.standing;
    ctx.state.consumerOnly = false;
    updateEfakturaNote(ctx);
    renderSetupCard(ctx);
    setStatus(status, '');
    await onActivated(
      localizedSetupOutcomeSentence({
        canReceive: activation.standing.can_receive,
        receivingConflictFallback: activation.receivingConflictFallback,
        confirmedNow,
      }),
    );
  } catch (error: unknown) {
    if (error instanceof ApiError && error.code === 'company_address_missing') {
      show(el('#efaktura-setup-settings'), true);
    }
    if (ctx.state.company.verified && ctx.state.peppol !== null && !ctx.state.peppol.company_confirmed) {
      ctx.state.peppol = { ...ctx.state.peppol, company_confirmed: true };
    }
    renderSetupCard(ctx);
    setStatus(
      status,
      error instanceof ApiError
        ? error.message
        : t(
            'Fikk ikke aktivert e-faktura akkurat nå. Prøv igjen.',
            'Could not activate e-invoicing right now. Please try again.',
          ),
    );
  } finally {
    button.disabled = false;
  }
}

export function bindDeliveryEhfEvents(ctx: FakturaContext): void {
  ctx.dom.issueButton.addEventListener('click', () => issue(ctx, ctx.state.reviewDelivery === 'ehf'));

  ctx.dom.issueOnlyButton.addEventListener('click', () => issue(ctx, false));

  el<HTMLInputElement>('#efaktura-setup-receive').addEventListener('change', (event) => {
    ctx.state.setupReceivingTouched = true;
    el<HTMLInputElement>('#review-efaktura-receive').checked = (
      event.currentTarget as HTMLInputElement
    ).checked;
    syncSetupLabels(ctx);
  });

  el<HTMLInputElement>('#review-efaktura-receive').addEventListener('change', (event) => {
    ctx.state.setupReceivingTouched = true;
    el<HTMLInputElement>('#efaktura-setup-receive').checked = (
      event.currentTarget as HTMLInputElement
    ).checked;
    syncSetupLabels(ctx);
  });

  el<HTMLButtonElement>('#efaktura-setup-confirm').addEventListener('click', (event) => {
    const button = event.currentTarget as HTMLButtonElement;
    void activateEhfInline(ctx, 
      button,
      el('#efaktura-setup-status'),
      selectedSetupMode(ctx, '#efaktura-setup-receive'),
      true,
      async (message) => {
        ctx.actions.resetForm();
        setStatus(ctx.dom.pageStatus, message, 'ok');
      },
    );
  });

  el<HTMLButtonElement>('#efaktura-setup-activate').addEventListener('click', (event) => {
    const button = event.currentTarget as HTMLButtonElement;
    void activateEhfInline(ctx, 
      button,
      el('#efaktura-setup-status'),
      selectedSetupMode(ctx, '#efaktura-setup-receive'),
      false,
      async (message) => {
        ctx.actions.resetForm();
        setStatus(ctx.dom.pageStatus, message, 'ok');
      },
    );
  });

  el<HTMLButtonElement>('#efaktura-setup-consumer').addEventListener('click', () => {
    ctx.state.consumerOnly = true;
    ctx.actions.resetForm();
    setChecked(ctx.dom, 'buyer_is_business', false);
  });

  el<HTMLButtonElement>('#review-efaktura-confirm').addEventListener('click', (event) => {
    const button = event.currentTarget as HTMLButtonElement;
    const draft = ctx.state.editing;
    if (draft === null) return;
    void activateEhfInline(ctx, 
      button,
      el('#review-efaktura-status'),
      selectedSetupMode(ctx, '#review-efaktura-receive'),
      true,
      async (message) => {
        const freshViolations = await checkFaktura(ctx.state.company.id, draft.id);
        ctx.actions.renderReview(draft, freshViolations);
        setStatus(el('#review-status'), message, 'ok');
      },
    );
  });

  el<HTMLButtonElement>('#review-efaktura-activate').addEventListener('click', (event) => {
    const button = event.currentTarget as HTMLButtonElement;
    const draft = ctx.state.editing;
    if (draft === null) return;
    void activateEhfInline(ctx, 
      button,
      el('#review-efaktura-status'),
      selectedSetupMode(ctx, '#review-efaktura-receive'),
      false,
      async (message) => {
        const freshViolations = await checkFaktura(ctx.state.company.id, draft.id);
        ctx.actions.renderReview(draft, freshViolations);
        setStatus(el('#review-status'), message, 'ok');
      },
    );
  });

  el('#done-send').addEventListener('click', () => {
    if (ctx.state.shown !== null) void sendFromDone(ctx, ctx.state.shown, true);
  });

  el('#done-new').addEventListener('click', () => {
    ctx.actions.activateTab('ny');
    ctx.actions.resetForm();
    const target = !el('#efaktura-setup-card').hidden
      ? el('#efaktura-setup-card')
      : el('#form-card');
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });
}
