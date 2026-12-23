/**
 * Scene 7 (mobilapp: Oversikt -> Bilag -> iOS VisionKit skanner -> Side 1 ->
 * ny VoucherPreviewCard) for the public homepage interactive showcase.
 */

import { t } from './i18n';
import {
  byId,
  wait,
  type SceneRunner,
  type ShowcaseCtx,
} from './home_interactive_showcase_helpers';

export function createAppShowcaseScene(ctx: ShowcaseCtx): SceneRunner {
  const phoneDevice = byId<HTMLElement>('his-phone-device');
  const phoneViewHome = byId<HTMLElement>('his-phone-view-home');
  const phoneViewScan = byId<HTMLElement>('his-phone-view-scan');
  const phoneTabHome = byId<HTMLButtonElement>('his-phone-tab-home');
  const phoneTabScan = byId<HTMLButtonElement>('his-phone-tab-scan');
  const phoneCaptureStep = byId<HTMLElement>('his-phone-capture-step');
  const phoneCameraStep = byId<HTMLElement>('his-phone-camera-step');
  const phoneScannedStep = byId<HTMLElement>('his-phone-scanned-step');
  const phoneReviewStep = byId<HTMLElement>('his-phone-review-step');
  const phoneStartScanBtn = byId<HTMLButtonElement>('his-phone-start-scan-btn');
  const phoneBookNowBtn = byId<HTMLButtonElement>('his-phone-book-now-btn');
  const phoneCameraStatus = byId<HTMLElement>('his-phone-camera-status');
  const phoneDocSheet = byId<HTMLElement>('his-phone-doc-sheet');
  const phoneShutterFlash = byId<HTMLElement>('his-phone-shutter-flash');
  const phoneVisionThumb = byId<HTMLElement>('his-phone-vision-thumb');
  const phoneVisionSave = byId<HTMLElement>('his-phone-vision-save');
  const phonePostedNotice = byId<HTMLElement>('his-phone-posted-notice');
  const phoneCompressedCard = byId<HTMLElement>('his-phone-compressed-card');
  const phoneAiLoading = byId<HTMLElement>('his-phone-ai-loading');
  const phoneVoucherForm = byId<HTMLElement>('his-phone-voucher-form');
  const phoneBookBtn = byId<HTMLButtonElement>('his-phone-book-btn');

  const setPhoneScanStep = (step: 'capture' | 'camera' | 'scanned' | 'review'): void => {
    const isCam = step === 'camera';
    phoneDevice?.classList.toggle('is-camera-open', isCam);
    if (phoneCaptureStep !== null) phoneCaptureStep.hidden = step !== 'capture';
    if (phoneCameraStep !== null) phoneCameraStep.hidden = !isCam;
    if (phoneScannedStep !== null) phoneScannedStep.hidden = step !== 'scanned';
    if (phoneReviewStep !== null) phoneReviewStep.hidden = step !== 'review';
  };

  const setPhoneView = (mode: 'home' | 'scan'): void => {
    const isScan = mode === 'scan';
    if (phoneViewHome !== null) phoneViewHome.hidden = isScan;
    if (phoneViewScan !== null) phoneViewScan.hidden = !isScan;
    phoneTabHome?.classList.toggle('is-active', !isScan);
    phoneTabScan?.classList.toggle('is-active', isScan);
    if (!isScan) phoneDevice?.classList.remove('is-camera-open');
  };

  const resetApp = (mode: 'home' | 'camera' | 'review' = 'home'): void => {
    if (phoneBookBtn !== null) {
      phoneBookBtn.textContent = t('✓ Bokfør og arkiver (1 fil)', '✓ Book and archive (1 file)');
      phoneBookBtn.className =
        'his-btn his-btn-primary his-btn-small his-phone-scan-btn his-phone-vp-post-btn';
    }
    if (phonePostedNotice !== null) phonePostedNotice.hidden = true;
    if (phoneCompressedCard !== null) phoneCompressedCard.hidden = false;
    if (phoneAiLoading !== null) phoneAiLoading.hidden = true;
    if (phoneVoucherForm !== null) phoneVoucherForm.hidden = false;
    phoneDocSheet?.classList.remove('is-locked', 'is-scanning');
    phoneShutterFlash?.classList.remove('is-flashing');
    phoneVisionThumb?.classList.remove('is-captured');
    phoneVisionSave?.classList.remove('is-ready');
    if (phoneCameraStatus !== null) {
      phoneCameraStatus.textContent = t('Plasser dokumentet i rammen', 'Place document inside frame');
      phoneCameraStatus.dataset.locked = 'false';
    }
    if (mode === 'camera') {
      setPhoneView('scan');
      setPhoneScanStep('camera');
      phoneDocSheet?.classList.add('is-locked');
      if (phoneCameraStatus !== null) {
        phoneCameraStatus.textContent = t('Holder i ro …', 'Hold still …');
        phoneCameraStatus.dataset.locked = 'true';
      }
    } else if (mode === 'review') {
      setPhoneView('scan');
      setPhoneScanStep('review');
    } else {
      setPhoneView('home');
      setPhoneScanStep('capture');
    }
  };

  const runApp = async (signal: AbortSignal): Promise<void> => {
    resetApp('home');
    await wait(1250, signal);

    await ctx.moveCursorTo(phoneTabScan, signal, 0.5, 0.5);
    await ctx.clickAt(phoneTabScan, signal);
    setPhoneView('scan');
    setPhoneScanStep('capture');
    await wait(950, signal);

    await ctx.moveCursorTo(phoneStartScanBtn, signal, 0.5, 0.5);
    await ctx.clickAt(phoneStartScanBtn, signal);
    ctx.hideCursor();
    setPhoneScanStep('camera');
    await wait(520, signal);

    phoneDocSheet?.classList.add('is-locked', 'is-scanning');
    if (phoneCameraStatus !== null) {
      phoneCameraStatus.textContent = t('Holder i ro …', 'Hold still …');
      phoneCameraStatus.dataset.locked = 'true';
    }
    await wait(950, signal);

    phoneShutterFlash?.classList.add('is-flashing');
    phoneVisionThumb?.classList.add('is-captured');
    phoneVisionSave?.classList.add('is-ready');
    if (phoneCameraStatus !== null) {
      phoneCameraStatus.textContent = t('✓ Dokument skannet', '✓ Document scanned');
    }
    await wait(340, signal);
    phoneShutterFlash?.classList.remove('is-flashing');
    phoneDocSheet?.classList.remove('is-scanning');
    await wait(620, signal);

    setPhoneScanStep('scanned');
    await wait(1050, signal);

    await ctx.moveCursorTo(phoneBookNowBtn, signal, 0.5, 0.5);
    await ctx.clickAt(phoneBookNowBtn, signal);
    ctx.hideCursor();

    setPhoneScanStep('review');
    if (phoneAiLoading !== null) phoneAiLoading.hidden = false;
    if (phoneVoucherForm !== null) phoneVoucherForm.hidden = true;
    await wait(950, signal);

    if (phoneAiLoading !== null) phoneAiLoading.hidden = true;
    if (phoneVoucherForm !== null) phoneVoucherForm.hidden = false;
    await wait(1450, signal);

    await ctx.moveCursorTo(phoneBookBtn, signal, 0.5, 0.5);
    await ctx.clickAt(phoneBookBtn, signal);
    if (phonePostedNotice !== null) phonePostedNotice.hidden = false;
    if (phoneCompressedCard !== null) phoneCompressedCard.hidden = true;
    if (phoneBookBtn !== null) {
      phoneBookBtn.textContent = t('Bokført ✓', 'Booked ✓');
      phoneBookBtn.className =
        'his-btn his-btn-soft his-btn-small his-phone-scan-btn his-phone-vp-post-btn';
    }
    await wait(3800, signal);
  };

  return {
    resetStatic: (step) => {
      if (step === 'camera') resetApp('camera');
      else if (step === 'home') resetApp('home');
      else resetApp('review');
    },
    run: runApp,
  };
}
