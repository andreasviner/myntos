/**
 * Web scene choreographies (KI, Kvitteringer, MVA-melding, Faktura,
 * Skattemelding, Lønn) for the public homepage interactive showcase.
 */

import { t } from './i18n';
import {
  animateScrollTop,
  byId,
  formatKr,
  parseNbNumber,
  wait,
  type SceneId,
  type SceneRunner,
  type ShowcaseCtx,
} from './home_interactive_showcase_helpers';

type WebSceneId = Exclude<SceneId, 'app'>;

export function createWebShowcaseScenes(ctx: ShowcaseCtx): Record<WebSceneId, SceneRunner> {
  /* --- Scene 1: KI ------------------------------------------------------- */
  const kiMessages = byId<HTMLElement>('his-ki-messages');
  const kiWelcome = byId<HTMLElement>('his-ki-welcome');
  const kiUserMsg = byId<HTMLElement>('his-ki-user-msg');
  const kiUserText = byId<HTMLElement>('his-ki-user-text');
  const kiAssistantBlock = byId<HTMLElement>('his-ki-assistant-block');
  const kiThink = byId<HTMLElement>('his-ki-think');
  const kiThinkLabel = byId<HTMLElement>('his-ki-think-label');
  const kiCompactCard = byId<HTMLElement>('his-ki-compact-card');
  const kiIssueBtn = byId<HTMLButtonElement>('his-ki-issue-btn');
  const kiReceipt = byId<HTMLElement>('his-ki-receipt');
  const kiUserMsg2 = byId<HTMLElement>('his-ki-user-msg-2');
  const kiUserText2 = byId<HTMLElement>('his-ki-user-text-2');
  const kiAssistantBlock2 = byId<HTMLElement>('his-ki-assistant-block-2');
  const kiThink2 = byId<HTMLElement>('his-ki-think-2');
  const kiThinkLabel2 = byId<HTMLElement>('his-ki-think-label-2');
  const kiLedgerReply = byId<HTMLElement>('his-ki-ledger-reply');
  const kiMvaCtaBtn = byId<HTMLButtonElement>('his-ki-mva-cta-btn');
  const kiComposer = byId<HTMLElement>('his-ki-composer');
  const kiPromptInput = byId<HTMLTextAreaElement>('his-ki-prompt-input');
  const kiSendBtn = byId<HTMLButtonElement>('his-ki-send-btn');

  const getKiInvoicePrompt = (): string =>
    t(
      'Send faktura til Bryggen Kjøkkenstudio AS for 18 timer snekkerarbeid à 750 kr',
      'Send an invoice to Bryggen Kjøkkenstudio AS for 18 hours of carpentry at NOK 750',
    );
  const getKiLedgerPrompt = (): string =>
    t(
      'Hvor mye har vi brukt på materialer i år, og hva skylder vi i mva nå?',
      'How much have we spent on materials this year, and what do we owe in VAT now?',
    );
  const scrollKiToBottom = (): void => {
    if (kiMessages !== null) kiMessages.scrollTop = kiMessages.scrollHeight;
  };

  const resetKi = (mode: 'welcome' | 'complete'): void => {
    kiComposer?.classList.remove('is-demo-focus');
    if (kiPromptInput !== null) kiPromptInput.value = '';
    if (mode === 'complete') {
      if (kiWelcome !== null) kiWelcome.hidden = true;
      if (kiUserText !== null) kiUserText.textContent = getKiInvoicePrompt();
      if (kiUserMsg !== null) kiUserMsg.hidden = false;
      if (kiAssistantBlock !== null) kiAssistantBlock.hidden = false;
      if (kiThink !== null) kiThink.dataset.active = 'false';
      if (kiThinkLabel !== null) {
        kiThinkLabel.textContent = t(
          'Fant Bryggen Kjøkkenstudio AS i Enhetsregisteret (mottar EHF)',
          'Found Bryggen Kjøkkenstudio AS in Enhetsregisteret (accepts EHF)',
        );
      }
      if (kiCompactCard !== null) kiCompactCard.hidden = true;
      if (kiReceipt !== null) kiReceipt.hidden = false;
      if (kiUserText2 !== null) kiUserText2.textContent = getKiLedgerPrompt();
      if (kiUserMsg2 !== null) kiUserMsg2.hidden = false;
      if (kiAssistantBlock2 !== null) kiAssistantBlock2.hidden = false;
      if (kiThink2 !== null) kiThink2.dataset.active = 'false';
      if (kiThinkLabel2 !== null) {
        kiThinkLabel2.textContent = t(
          'Hentet fra hovedbok og mva-kontoer for 2026',
          'Fetched from general ledger and VAT accounts for 2026',
        );
      }
      if (kiLedgerReply !== null) kiLedgerReply.hidden = false;
      scrollKiToBottom();
    } else {
      if (kiWelcome !== null) kiWelcome.hidden = false;
      if (kiUserMsg !== null) kiUserMsg.hidden = true;
      if (kiAssistantBlock !== null) kiAssistantBlock.hidden = true;
      if (kiThink !== null) kiThink.dataset.active = 'true';
      if (kiThinkLabel !== null) {
        kiThinkLabel.textContent = t(
          'Slår opp Bryggen Kjøkkenstudio AS i Enhetsregisteret …',
          'Looking up Bryggen Kjøkkenstudio AS in Enhetsregisteret …',
        );
      }
      if (kiCompactCard !== null) kiCompactCard.hidden = true;
      if (kiReceipt !== null) kiReceipt.hidden = true;
      if (kiUserMsg2 !== null) kiUserMsg2.hidden = true;
      if (kiAssistantBlock2 !== null) kiAssistantBlock2.hidden = true;
      if (kiThink2 !== null) kiThink2.dataset.active = 'true';
      if (kiThinkLabel2 !== null) {
        kiThinkLabel2.textContent = t(
          'Leser hovedbok og mva-kontoer for 2026 …',
          'Reading general ledger and VAT accounts for 2026 …',
        );
      }
      if (kiLedgerReply !== null) kiLedgerReply.hidden = true;
      if (kiMessages !== null) kiMessages.scrollTop = 0;
    }
  };

  const runKi = async (signal: AbortSignal): Promise<void> => {
    resetKi('welcome');
    await wait(900, signal);

    const invPrompt = getKiInvoicePrompt();
    await ctx.moveCursorTo(kiPromptInput, signal, 0.32, 0.5);
    await ctx.clickAt(kiPromptInput, signal);
    await ctx.typeSlowly(kiPromptInput, invPrompt, signal, {
      charDelay: 32,
      focusTarget: kiComposer,
    });

    await ctx.moveCursorTo(kiSendBtn, signal, 0.5, 0.5);
    await ctx.clickAt(kiSendBtn, signal);
    if (kiPromptInput !== null) kiPromptInput.value = '';
    if (kiWelcome !== null) kiWelcome.hidden = true;
    if (kiUserText !== null) kiUserText.textContent = invPrompt;
    if (kiUserMsg !== null) kiUserMsg.hidden = false;
    if (kiAssistantBlock !== null) kiAssistantBlock.hidden = false;
    scrollKiToBottom();
    await wait(1250, signal);

    if (kiThink !== null) kiThink.dataset.active = 'false';
    if (kiThinkLabel !== null) {
      kiThinkLabel.textContent = t(
        'Fant Bryggen Kjøkkenstudio AS i Enhetsregisteret (mottar EHF)',
        'Found Bryggen Kjøkkenstudio AS in Enhetsregisteret (accepts EHF)',
      );
    }
    if (kiCompactCard !== null) kiCompactCard.hidden = false;
    scrollKiToBottom();
    await wait(1750, signal);

    await ctx.moveCursorTo(kiIssueBtn, signal, 0.5, 0.5);
    await ctx.clickAt(kiIssueBtn, signal);
    if (kiCompactCard !== null) kiCompactCard.hidden = true;
    if (kiReceipt !== null) kiReceipt.hidden = false;
    scrollKiToBottom();
    await wait(1350, signal);

    const ledgerPrompt = getKiLedgerPrompt();
    await ctx.moveCursorTo(kiPromptInput, signal, 0.32, 0.5);
    await ctx.clickAt(kiPromptInput, signal);
    await ctx.typeSlowly(kiPromptInput, ledgerPrompt, signal, {
      charDelay: 32,
      focusTarget: kiComposer,
    });

    await ctx.moveCursorTo(kiSendBtn, signal, 0.5, 0.5);
    await ctx.clickAt(kiSendBtn, signal);
    if (kiPromptInput !== null) kiPromptInput.value = '';
    if (kiUserText2 !== null) kiUserText2.textContent = ledgerPrompt;
    if (kiUserMsg2 !== null) kiUserMsg2.hidden = false;
    if (kiAssistantBlock2 !== null) kiAssistantBlock2.hidden = false;
    scrollKiToBottom();
    await wait(1300, signal);

    if (kiThink2 !== null) kiThink2.dataset.active = 'false';
    if (kiThinkLabel2 !== null) {
      kiThinkLabel2.textContent = t(
        'Hentet fra hovedbok og mva-kontoer for 2026',
        'Fetched from general ledger and VAT accounts for 2026',
      );
    }
    if (kiLedgerReply !== null) kiLedgerReply.hidden = false;
    scrollKiToBottom();
    await wait(1150, signal);
    await ctx.moveCursorTo(kiMvaCtaBtn, signal, 0.5, 0.5);
    await wait(3150, signal);
  };

  /* --- Scene 2: Kvitteringer -------------------------------------------- */
  const rcptUploadCard = byId<HTMLElement>('his-rcpt-upload-card');
  const rcptDropzoneWrap = byId<HTMLElement>('his-rcpt-dropzone-wrap');
  const rcptDropzoneBtn = byId<HTMLButtonElement>('his-rcpt-dropzone-btn');
  const rcptPicked = byId<HTMLElement>('his-rcpt-picked');
  const rcptThink = byId<HTMLElement>('his-rcpt-think');
  const rcptCompactCard = byId<HTMLElement>('his-rcpt-compact-card');
  const rcptSubmitBtn = byId<HTMLButtonElement>('his-rcpt-submit-btn');
  const rcptPosted = byId<HTMLElement>('his-rcpt-posted');

  const resetReceipt = (showCompact: boolean): void => {
    if (rcptPosted !== null) rcptPosted.hidden = true;
    if (rcptDropzoneWrap !== null) rcptDropzoneWrap.dataset.drag = 'false';
    if (rcptSubmitBtn !== null) {
      rcptSubmitBtn.textContent = t('Bekreft og bokfør', 'Confirm and book');
      rcptSubmitBtn.className = 'his-btn his-btn-primary';
    }
    if (rcptUploadCard !== null) rcptUploadCard.hidden = showCompact;
    if (rcptDropzoneBtn !== null) rcptDropzoneBtn.hidden = false;
    if (rcptPicked !== null) rcptPicked.hidden = true;
    if (rcptThink !== null) rcptThink.hidden = true;
    if (rcptCompactCard !== null) rcptCompactCard.hidden = !showCompact;
  };

  const runReceipt = async (signal: AbortSignal): Promise<void> => {
    resetReceipt(false);
    await wait(1050, signal);

    await ctx.moveCursorTo(rcptDropzoneBtn, signal, 0.5, 0.52);
    if (rcptDropzoneWrap !== null) rcptDropzoneWrap.dataset.drag = 'true';
    await wait(380, signal);
    await ctx.clickAt(rcptDropzoneBtn, signal);

    if (rcptDropzoneWrap !== null) rcptDropzoneWrap.dataset.drag = 'false';
    if (rcptDropzoneBtn !== null) rcptDropzoneBtn.hidden = true;
    if (rcptPicked !== null) rcptPicked.hidden = false;
    if (rcptThink !== null) rcptThink.hidden = false;
    await wait(1400, signal);

    if (rcptUploadCard !== null) rcptUploadCard.hidden = true;
    if (rcptCompactCard !== null) rcptCompactCard.hidden = false;
    await wait(1650, signal);

    await ctx.moveCursorTo(rcptSubmitBtn, signal, 0.5, 0.5);
    await ctx.clickAt(rcptSubmitBtn, signal);
    if (rcptSubmitBtn !== null) {
      rcptSubmitBtn.textContent = t('Bokført ✓', 'Booked ✓');
      rcptSubmitBtn.className = 'his-btn his-btn-soft';
    }
    if (rcptPosted !== null) rcptPosted.hidden = false;
    await wait(3900, signal);
  };

  /* --- Scene 3: MVA-melding --------------------------------------------- */
  const mvaBadge = byId<HTMLElement>('his-mva-badge');
  const mvaRecBadge = byId<HTMLElement>('his-mva-rec-badge');
  const mvaRecNote = byId<HTMLElement>('his-mva-rec-note');
  const mvaSendBtn = byId<HTMLButtonElement>('his-mva-send-btn');
  const mvaFootNote = byId<HTMLElement>('his-mva-foot-note');

  const resetMva = (): void => {
    if (mvaBadge !== null) {
      mvaBadge.textContent = t('Klar', 'Ready');
      mvaBadge.dataset.tone = 'warn';
    }
    if (mvaRecBadge !== null) {
      mvaRecBadge.textContent = t('Ingen avvik funnet', 'No discrepancies found');
      mvaRecBadge.dataset.tone = 'ok';
    }
    if (mvaRecNote !== null) {
      mvaRecNote.textContent = t(
        'Mva-kontoene stemmer på øret mot bokførte bilag for terminen.',
        'VAT accounts match posted vouchers for the term to the exact øre.',
      );
    }
    if (mvaSendBtn !== null) {
      mvaSendBtn.textContent = t('Kontroller og send mva-meldingen', 'Validate and file VAT return');
      mvaSendBtn.className = 'his-btn his-btn-primary';
    }
    if (mvaFootNote !== null) {
      mvaFootNote.textContent = t(
        'Innlevering til Skatteetaten via Altinn',
        'Filing to Skatteetaten via Altinn',
      );
    }
  };

  const runMva = async (signal: AbortSignal): Promise<void> => {
    resetMva();
    await wait(1400, signal);
    await ctx.moveCursorTo(mvaSendBtn, signal, 0.5, 0.5);
    await ctx.clickAt(mvaSendBtn, signal);
    if (mvaSendBtn !== null) {
      mvaSendBtn.textContent = t(
        'Kontrollerer hos Skatteetaten …',
        'Validating with Skatteetaten …',
      );
    }
    await wait(1150, signal);
    if (mvaBadge !== null) {
      mvaBadge.textContent = t('Sendt til Altinn', 'Filed to Altinn');
      mvaBadge.dataset.tone = 'ok';
    }
    if (mvaRecBadge !== null) {
      mvaRecBadge.textContent = t('Godkjent av Skatteetaten', 'Accepted by Skatteetaten');
    }
    if (mvaRecNote !== null) {
      mvaRecNote.textContent = t(
        '5. termin er kontrollert og levert via Altinn (Ref. MVA-2026-5).',
        'Term 5 validated and filed via Altinn (Ref. MVA-2026-5).',
      );
    }
    if (mvaSendBtn !== null) {
      mvaSendBtn.textContent = t('Levert til Altinn ✓', 'Filed to Altinn ✓');
      mvaSendBtn.className = 'his-btn his-btn-soft';
    }
    if (mvaFootNote !== null) {
      mvaFootNote.textContent = t(
        'Oppgjørsbilag på konto 2740 bokføres automatisk',
        'Settlement voucher on account 2740 is booked automatically',
      );
    }
    await wait(4100, signal);
  };

  /* --- Scene 4: Faktura ------------------------------------------------- */
  const invKiCard = byId<HTMLElement>('his-inv-ki-card');
  const invKiComposer = byId<HTMLElement>('his-inv-ki-composer');
  const invKiInput = byId<HTMLTextAreaElement>('his-inv-ki-input');
  const invFillBtn = byId<HTMLButtonElement>('his-inv-fill-btn');
  const invKiThink = byId<HTMLElement>('his-inv-ki-think');
  const invReviewStage = byId<HTMLElement>('his-inv-review-stage');
  const invPreviewBtn = byId<HTMLButtonElement>('his-inv-preview-btn');
  const invIssueBtn = byId<HTMLButtonElement>('his-inv-issue-btn');
  const invReviewCallout = byId<HTMLElement>('his-inv-review-callout');
  const invPdfScroll = byId<HTMLElement>('his-pdf-scroll');
  const invPdfCloseBtn = byId<HTMLButtonElement>('his-pdf-close-btn');

  const getInvKiPrompt = (): string =>
    t(
      'Faktura til Fjordhytta AS for 14 timer montering av kjøkken à 850 kr og 3 200 kr i eikelister. Ref: Kari Bakke',
      'Invoice Fjordhytta AS for 14 hours of kitchen installation at NOK 850 and NOK 3,200 in oak mouldings. Ref: Kari Bakke',
    );

  const resetInvoice = (mode: 'ki' | 'filled' | 'review' | 'pdf'): void => {
    invKiComposer?.classList.remove('is-demo-focus');
    if (invKiThink !== null) invKiThink.hidden = true;
    if (ctx.pdfBackdrop !== null) ctx.pdfBackdrop.hidden = true;
    if (invPdfScroll !== null) invPdfScroll.scrollTop = 0;
    if (invIssueBtn !== null) {
      invIssueBtn.textContent = t('Utsted og send som EHF', 'Issue and send as EHF');
      invIssueBtn.className = 'his-btn his-btn-primary';
    }
    if (invReviewCallout !== null) {
      invReviewCallout.textContent = t(
        'Kontrollert etter norske fakturaregler',
        'Checked against Norwegian invoice rules',
      );
    }
    ctx.syncPdfLanguage();
    if (mode === 'pdf') {
      if (invKiCard !== null) invKiCard.hidden = true;
      if (invReviewStage !== null) invReviewStage.hidden = false;
      if (ctx.pdfBackdrop !== null) ctx.pdfBackdrop.hidden = false;
    } else if (mode === 'review') {
      if (invKiCard !== null) invKiCard.hidden = true;
      if (invReviewStage !== null) invReviewStage.hidden = false;
    } else {
      if (invKiInput !== null) invKiInput.value = mode === 'filled' ? getInvKiPrompt() : '';
      if (invKiCard !== null) invKiCard.hidden = false;
      if (invReviewStage !== null) invReviewStage.hidden = true;
    }
  };

  const runInvoice = async (signal: AbortSignal): Promise<void> => {
    resetInvoice('ki');
    await wait(850, signal);

    await ctx.moveCursorTo(invKiInput, signal, 0.3, 0.42);
    await ctx.clickAt(invKiInput, signal);
    await ctx.typeSlowly(invKiInput, getInvKiPrompt(), signal, {
      charDelay: 28,
      focusTarget: invKiComposer,
    });

    await ctx.moveCursorTo(invFillBtn, signal, 0.5, 0.5);
    await ctx.clickAt(invFillBtn, signal);
    if (invKiThink !== null) invKiThink.hidden = false;
    await wait(1300, signal);

    if (invKiCard !== null) invKiCard.hidden = true;
    if (invReviewStage !== null) invReviewStage.hidden = false;
    await wait(1350, signal);

    await ctx.moveCursorTo(invPreviewBtn, signal, 0.5, 0.5);
    await ctx.clickAt(invPreviewBtn, signal);
    if (invPdfScroll !== null) invPdfScroll.scrollTop = 0;
    if (ctx.pdfBackdrop !== null) ctx.pdfBackdrop.hidden = false;
    await ctx.moveCursorTo(invPdfScroll, signal, 0.62, 0.54);
    await wait(700, signal);

    if (invPdfScroll !== null) {
      const maxScroll = Math.max(0, invPdfScroll.scrollHeight - invPdfScroll.clientHeight);
      await animateScrollTop(invPdfScroll, maxScroll, 1250, signal, ctx.reducedMotion);
      await wait(1050, signal);
      await animateScrollTop(invPdfScroll, 0, 950, signal, ctx.reducedMotion);
      await wait(450, signal);
    } else {
      await wait(1900, signal);
    }

    await ctx.moveCursorTo(invPdfCloseBtn, signal, 0.5, 0.5);
    await ctx.clickAt(invPdfCloseBtn, signal);
    if (ctx.pdfBackdrop !== null) ctx.pdfBackdrop.hidden = true;
    await wait(650, signal);

    await ctx.moveCursorTo(invIssueBtn, signal, 0.5, 0.5);
    await ctx.clickAt(invIssueBtn, signal);
    if (invIssueBtn !== null) {
      invIssueBtn.textContent = t('Utstedt og sendt via EHF ✓', 'Issued and sent via EHF ✓');
      invIssueBtn.className = 'his-btn his-btn-soft';
    }
    if (invReviewCallout !== null) {
      invReviewCallout.textContent = t(
        'Faktura #1043 sendt som Peppol EHF og bokført i regnskapet.',
        'Invoice #1043 sent as Peppol EHF and booked to the ledger.',
      );
    }
    await wait(3600, signal);
  };

  /* --- Scene 5: Skattemelding ------------------------------------------- */
  const skattStatusBadge = byId<HTMLElement>('his-skatt-status-badge');
  const skattRecBadge = byId<HTMLElement>('his-skatt-rec-badge');
  const skattRecNote = byId<HTMLElement>('his-skatt-rec-note');
  const skattSendBtn = byId<HTMLButtonElement>('his-skatt-send-btn');
  const skattFootNote = byId<HTMLElement>('his-skatt-foot-note');

  const showSkattValidated = (): void => {
    if (skattStatusBadge !== null) {
      skattStatusBadge.textContent = t('Kontrollert · 0 feil', 'Validated · 0 errors');
      skattStatusBadge.dataset.tone = 'ok';
    }
    if (skattRecBadge !== null) {
      skattRecBadge.textContent = t('Beregnet skatt: 92 007 kr', 'Calculated tax: NOK 92,007');
    }
    if (skattRecNote !== null) {
      skattRecNote.textContent = t(
        'Automatisk kontrollert hos Skatteetaten via systembruker (22 % selskapsskatt).',
        'Automatically validated with Skatteetaten via system user (22% corporate tax).',
      );
    }
  };

  const resetSkatt = (prefillChecked: boolean): void => {
    if (skattSendBtn !== null) {
      skattSendBtn.textContent = t('Send inn skattemeldingen', 'Submit tax return');
      skattSendBtn.className = 'his-btn his-btn-primary';
    }
    if (skattFootNote !== null) {
      skattFootNote.textContent = t(
        'Du ser alltid beregnet skatt fra Skatteetaten før du sender',
        'You always see calculated tax from Skatteetaten before submitting',
      );
    }
    if (prefillChecked) {
      showSkattValidated();
    } else {
      if (skattStatusBadge !== null) {
        skattStatusBadge.textContent = t('Kontrollerer …', 'Validating …');
        skattStatusBadge.dataset.tone = 'warn';
      }
      if (skattRecBadge !== null) {
        skattRecBadge.textContent = t('Altinn-systembruker', 'Altinn system user');
      }
      if (skattRecNote !== null) {
        skattRecNote.textContent = t(
          'Kontrollerer skattemeldingen automatisk hos Skatteetaten …',
          'Validating the tax return automatically with Skatteetaten …',
        );
      }
    }
  };

  const runSkatt = async (signal: AbortSignal): Promise<void> => {
    resetSkatt(false);
    await wait(1350, signal);
    showSkattValidated();

    await wait(1550, signal);
    await ctx.moveCursorTo(skattSendBtn, signal, 0.5, 0.5);
    await ctx.clickAt(skattSendBtn, signal);
    if (skattStatusBadge !== null) {
      skattStatusBadge.textContent = t('Levert til Altinn', 'Filed to Altinn');
      skattStatusBadge.dataset.tone = 'ok';
    }
    if (skattRecBadge !== null) skattRecBadge.textContent = t('Innsendt', 'Submitted');
    if (skattRecNote !== null) {
      skattRecNote.textContent = t(
        'Skattemelding og næringsspesifikasjon for 2026 er levert til Skatteetaten.',
        'Tax return and business specification for 2026 have been filed to Skatteetaten.',
      );
    }
    if (skattSendBtn !== null) {
      skattSendBtn.textContent = t('Levert til Altinn ✓', 'Filed to Altinn ✓');
      skattSendBtn.className = 'his-btn his-btn-soft';
    }
    if (skattFootNote !== null) {
      skattFootNote.textContent = t(
        'Bekreftet med ID-porten · Kvittering lagres automatisk',
        'Confirmed with ID-porten · Receipt saved automatically',
      );
    }
    await wait(4100, signal);
  };

  /* --- Scene 6: Lønn ---------------------------------------------------- */
  const lonnBonus1 = byId<HTMLInputElement>('his-lonn-bonus-1');
  const lonnBonus2 = byId<HTMLInputElement>('his-lonn-bonus-2');
  const lonnTax1 = byId<HTMLElement>('his-lonn-tax-1');
  const lonnNet1 = byId<HTMLElement>('his-lonn-net-1');
  const lonnTax2 = byId<HTMLElement>('his-lonn-tax-2');
  const lonnNet2 = byId<HTMLElement>('his-lonn-net-2');
  const lonnGross = byId<HTMLElement>('his-lonn-gross');
  const lonnAga = byId<HTMLElement>('his-lonn-aga');
  const lonnNetTotal = byId<HTMLElement>('his-lonn-net-total');
  const lonnPostBtn = byId<HTMLButtonElement>('his-lonn-post-btn');
  const lonnFootNote = byId<HTMLElement>('his-lonn-foot-note');

  const recalcPayroll = (): void => {
    const b1 = parseNbNumber(lonnBonus1?.value);
    const b2 = parseNbNumber(lonnBonus2?.value);
    const tax1 = 17280 + b1 * 0.36;
    const tax2 = 14560 + b2 * 0.36;
    const net1 = 54000 + b1 - tax1;
    const net2 = 50000 + b2 - tax2;
    const gross = 104000 + b1 + b2;

    if (lonnTax1 !== null) lonnTax1.textContent = formatKr(tax1);
    if (lonnNet1 !== null) lonnNet1.textContent = formatKr(net1);
    if (lonnTax2 !== null) lonnTax2.textContent = formatKr(tax2);
    if (lonnNet2 !== null) lonnNet2.textContent = formatKr(net2);
    if (lonnGross !== null) lonnGross.textContent = formatKr(gross);
    if (lonnAga !== null) lonnAga.textContent = formatKr(gross * 0.141);
    if (lonnNetTotal !== null) lonnNetTotal.textContent = formatKr(net1 + net2);
  };

  const resetPayroll = (prefillFinal: boolean): void => {
    if (lonnBonus1 !== null) lonnBonus1.value = '0';
    if (lonnBonus2 !== null) {
      lonnBonus2.value = prefillFinal ? '4 000' : '0';
      lonnBonus2.classList.remove('is-demo-focus');
    }
    if (lonnPostBtn !== null) {
      lonnPostBtn.textContent = t('Bokfør lønnskjøring', 'Book payroll run');
      lonnPostBtn.className = 'his-btn his-btn-primary';
    }
    if (lonnFootNote !== null) {
      lonnFootNote.textContent = t(
        'Bokføres i LONN med lønnsslipper og A-melding',
        'Booked in LONN with payslips and A-melding',
      );
    }
    recalcPayroll();
  };

  const runPayroll = async (signal: AbortSignal): Promise<void> => {
    resetPayroll(false);
    await wait(1200, signal);

    await ctx.moveCursorTo(lonnBonus2, signal, 0.55, 0.52);
    await ctx.clickAt(lonnBonus2, signal);
    await ctx.typeSlowly(lonnBonus2, '4000', signal, { charDelay: 280, onInput: recalcPayroll });

    await wait(1400, signal);
    await ctx.moveCursorTo(lonnPostBtn, signal, 0.5, 0.5);
    await ctx.clickAt(lonnPostBtn, signal);
    if (lonnPostBtn !== null) {
      lonnPostBtn.textContent = t('Bokført i LONN ✓', 'Booked in LONN ✓');
      lonnPostBtn.className = 'his-btn his-btn-soft';
    }
    if (lonnFootNote !== null) {
      lonnFootNote.textContent = t(
        '2 lønnsslipper sendt til Ansattportalen · A-melding klar',
        '2 payslips sent to the Employee portal · A-melding ready',
      );
    }
    await wait(4100, signal);
  };

  return {
    ki: {
      resetStatic: () => resetKi('complete'),
      run: runKi,
    },
    kvitteringer: {
      resetStatic: () => resetReceipt(true),
      run: runReceipt,
    },
    mva: {
      resetStatic: () => resetMva(),
      run: runMva,
    },
    faktura: {
      resetStatic: (step) => {
        if (step === 'pdf') resetInvoice('pdf');
        else if (step === 'ki') resetInvoice('filled');
        else resetInvoice('review');
      },
      run: runInvoice,
    },
    skattemelding: {
      resetStatic: () => resetSkatt(true),
      run: runSkatt,
    },
    lonn: {
      resetStatic: () => resetPayroll(true),
      run: runPayroll,
    },
  };
}
