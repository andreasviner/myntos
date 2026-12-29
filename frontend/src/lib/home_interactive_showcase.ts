/**
 * Watch-only animated product showcase («Se Myntos i bruk.») on the public
 * homepage (`/`).
 *
 * Keeps the inner preview canvas strictly `inert`, pauses automatically when
 * scrolled out of view or when the browser tab is hidden (zero background CPU
 * or timers), honors `prefers-reduced-motion`, and stays bilingual via
 * `t(nb, en)` + `LANG_EVENT`.
 */

import { isEnglish, LANG_EVENT, t } from './i18n';
import { createAppShowcaseScene } from './home_interactive_showcase_app_scene';
import {
  byId,
  isSceneId,
  SCENES,
  wait,
  type SceneId,
  type SceneRunner,
  type ShowcaseCtx,
  type TypeSlowlyOptions,
} from './home_interactive_showcase_helpers';
import { createWebShowcaseScenes } from './home_interactive_showcase_scenes';

export function initHomeInteractiveShowcase(): void {
  const section = document.getElementById('se-i-bruk');
  const stage = byId<HTMLElement>('his-stage');
  const canvas = byId<HTMLElement>('his-canvas');
  const indicator = byId<HTMLElement>('his-tab-indicator');
  const captionEl = byId<HTMLElement>('his-scene-caption');
  const urlText = byId<HTMLElement>('his-browser-url-text');
  const cursorEl = byId<HTMLElement>('his-cursor');
  const progressFill = byId<HTMLElement>('his-progress-fill');
  const autoplayBtn = byId<HTMLButtonElement>('his-toggle-autoplay');
  const autoplayDot = byId<HTMLElement>('his-autoplay-dot');
  const autoplayLabel = byId<HTMLElement>('his-autoplay-label');
  const replayBtn = byId<HTMLButtonElement>('his-replay-btn');
  const tabs = [...document.querySelectorAll<HTMLButtonElement>('.his-tab')];

  if (
    section === null ||
    stage === null ||
    canvas === null ||
    indicator === null ||
    captionEl === null ||
    urlText === null ||
    cursorEl === null ||
    progressFill === null ||
    autoplayBtn === null ||
    autoplayDot === null ||
    autoplayLabel === null ||
    replayBtn === null ||
    tabs.length === 0
  ) {
    return;
  }

  canvas.inert = true;
  const pdfBackdrop = byId<HTMLElement>('his-pdf-backdrop');
  if (pdfBackdrop !== null) pdfBackdrop.inert = true;

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const params = new URLSearchParams(window.location.search);
  const staticStep = params.get('his_step');

  let activeSceneId: SceneId = 'ki';
  let autoplay = !reducedMotion && params.get('his_static') !== '1';
  let inViewport = false;
  let currentAbort: AbortController | null = null;
  let progressRaf = 0;

  const syncPdfLanguage = (): void => {
    const pdfImg = byId<HTMLImageElement>('his-pdf-img');
    if (pdfImg === null) return;
    pdfImg.src = isEnglish()
      ? '/images/home-showcase-faktura-utkast-en.png'
      : '/images/home-showcase-faktura-utkast.png';
  };

  const positionIndicator = (tab: HTMLButtonElement | undefined): void => {
    if (tab === undefined) return;
    indicator.style.width = `${tab.offsetWidth}px`;
    indicator.style.transform = `translate3d(${tab.offsetLeft}px, 0, 0)`;
  };

  if (reducedMotion) {
    replayBtn.hidden = true;
    autoplayBtn.hidden = true;
  }

  const updatePlaybackChrome = (): void => {
    const playing = autoplay && !reducedMotion;
    autoplayBtn.setAttribute('aria-pressed', String(playing));
    autoplayDot.dataset.state = playing ? 'playing' : 'paused';
    autoplayLabel.textContent = playing
      ? t('Auto-demo på', 'Auto-demo on')
      : t('Auto-demo pause', 'Auto-demo paused');
    // W3C APG Carousel pattern: silence live region during automatic rotation,
    // announce scene caption changes only when paused / manual.
    captionEl.setAttribute('aria-live', playing ? 'off' : 'polite');
  };

  const hideCursor = (): void => {
    cursorEl.classList.remove('is-visible', 'is-pressing', 'is-rippling');
  };

  const stopPlayback = (): void => {
    if (currentAbort !== null) {
      currentAbort.abort();
      currentAbort = null;
    }
    if (progressRaf !== 0) {
      window.cancelAnimationFrame(progressRaf);
      progressRaf = 0;
    }
    progressFill.style.width = '0%';
    hideCursor();
  };

  const startProgress = (durationMs: number, signal: AbortSignal): void => {
    if (progressRaf !== 0) {
      window.cancelAnimationFrame(progressRaf);
      progressRaf = 0;
    }
    if (!autoplay || reducedMotion || durationMs <= 0) {
      progressFill.style.width = '0%';
      return;
    }
    const start = performance.now();
    const tick = (now: number): void => {
      progressRaf = 0;
      if (signal.aborted) return;
      const ratio = Math.max(0, Math.min(1, (now - start) / durationMs));
      progressFill.style.width = `${(ratio * 100).toFixed(2)}%`;
      if (ratio < 1) progressRaf = window.requestAnimationFrame(tick);
    };
    progressRaf = window.requestAnimationFrame(tick);
  };

  const moveCursorTo = async (
    targetEl: HTMLElement | null,
    signal: AbortSignal,
    offsetRatioX = 0.54,
    offsetRatioY = 0.54,
  ): Promise<void> => {
    if (targetEl === null || reducedMotion) return;
    const stageRect = stage.getBoundingClientRect();
    const rect = targetEl.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const x = Math.round(rect.left - stageRect.left + rect.width * offsetRatioX);
    const y = Math.round(rect.top - stageRect.top + rect.height * offsetRatioY);
    cursorEl.classList.add('is-visible');
    cursorEl.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    await wait(960, signal);
  };

  const clickAt = async (targetEl: HTMLElement | null, signal: AbortSignal): Promise<void> => {
    if (targetEl === null || reducedMotion) return;
    cursorEl.classList.add('is-pressing');
    targetEl.classList.add('is-demo-pressed');
    try {
      await wait(160, signal);
    } finally {
      cursorEl.classList.remove('is-pressing');
      targetEl.classList.remove('is-demo-pressed');
    }
    cursorEl.classList.remove('is-rippling');
    void cursorEl.offsetWidth;
    cursorEl.classList.add('is-rippling');
    await wait(300, signal);
  };

  const typeSlowly = async (
    inputEl: HTMLInputElement | HTMLTextAreaElement | null,
    text: string,
    signal: AbortSignal,
    options: TypeSlowlyOptions = {},
  ): Promise<void> => {
    if (inputEl === null) return;
    const { charDelay = 300, onInput, focusTarget } = options;
    const ringEl = focusTarget ?? inputEl;
    ringEl.classList.add('is-demo-focus');
    try {
      inputEl.value = '';
      onInput?.();
      for (const ch of text) {
        await wait(charDelay, signal);
        inputEl.value += ch;
        onInput?.();
      }
      await wait(420, signal);
    } finally {
      ringEl.classList.remove('is-demo-focus');
    }
  };

  const ctx: ShowcaseCtx = {
    reducedMotion,
    pdfBackdrop,
    syncPdfLanguage,
    hideCursor,
    moveCursorTo,
    clickAt,
    typeSlowly,
  };

  const runners: Record<SceneId, SceneRunner> = {
    ...createWebShowcaseScenes(ctx),
    app: createAppShowcaseScene(ctx),
  };

  const playScene = async (sceneId: SceneId): Promise<void> => {
    stopPlayback();
    const scene = SCENES.find((s) => s.id === sceneId) ?? SCENES[0];
    if (scene === undefined) return;

    if (!autoplay || reducedMotion || !inViewport || document.hidden) {
      runners[scene.id].resetStatic(staticStep);
      return;
    }

    const controller = new AbortController();
    currentAbort = controller;
    const { signal } = controller;
    startProgress(scene.durationMs, signal);

    try {
      await runners[scene.id].run(signal);
      if (currentAbort === controller && progressRaf !== 0) {
        window.cancelAnimationFrame(progressRaf);
        progressRaf = 0;
      }
      if (signal.aborted || !autoplay || !inViewport || document.hidden) return;
      const idx = SCENES.findIndex((s) => s.id === scene.id);
      const next = SCENES[(idx + 1) % SCENES.length];
      if (next !== undefined) selectScene(next.id);
    } catch (err: unknown) {
      if (!(err instanceof DOMException && err.name === 'AbortError')) {
        stopPlayback();
      }
    }
  };

  const selectScene = (sceneId: SceneId): void => {
    const scene = SCENES.find((s) => s.id === sceneId);
    if (scene === undefined) return;
    activeSceneId = scene.id;

    for (const tab of tabs) {
      const selected = tab.dataset.hisScene === scene.id;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected) {
        positionIndicator(tab);
        // Only the tab strip may move. scrollIntoView scrolls every scrollable
        // ancestor, the page included, so selecting the first scene on load
        // pulled each visitor from the hero down to this section.
        const strip = tab.parentElement;
        strip?.scrollTo({
          left: tab.offsetLeft - (strip.clientWidth - tab.offsetWidth) / 2,
          behavior: reducedMotion ? 'auto' : 'smooth',
        });
      }
    }

    for (const item of SCENES) {
      const panel = document.getElementById(`his-panel-${item.id}`);
      if (panel !== null) panel.hidden = item.id !== scene.id;
    }
    if (pdfBackdrop !== null) pdfBackdrop.hidden = true;

    urlText.textContent = scene.url;
    captionEl.textContent = scene.caption();
    updatePlaybackChrome();
    void playScene(scene.id);
  };

  for (const tab of tabs) {
    tab.addEventListener('click', () => {
      const target = tab.dataset.hisScene;
      if (isSceneId(target)) selectScene(target);
    });
    tab.addEventListener('keydown', (event) => {
      const idx = tabs.indexOf(tab);
      let nextIdx: number | null = null;
      if (event.key === 'ArrowRight') nextIdx = (idx + 1) % tabs.length;
      else if (event.key === 'ArrowLeft') nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (event.key === 'Home') nextIdx = 0;
      else if (event.key === 'End') nextIdx = tabs.length - 1;
      if (nextIdx === null) return;
      event.preventDefault();
      const targetTab = tabs[nextIdx];
      if (targetTab === undefined) return;
      targetTab.focus();
      if (isSceneId(targetTab.dataset.hisScene)) selectScene(targetTab.dataset.hisScene);
    });
  }

  replayBtn.addEventListener('click', () => {
    if (reducedMotion) return;
    autoplay = true;
    updatePlaybackChrome();
    void playScene(activeSceneId);
  });

  autoplayBtn.addEventListener('click', () => {
    if (reducedMotion) return;
    autoplay = !autoplay;
    if (!autoplay) stopPlayback();
    updatePlaybackChrome();
    if (autoplay) void playScene(activeSceneId);
  });

  window.addEventListener('resize', () => {
    const activeTab = tabs.find((tab) => tab.dataset.hisScene === activeSceneId);
    positionIndicator(activeTab);
  });

  document.addEventListener(LANG_EVENT, () => {
    syncPdfLanguage();
    const scene = SCENES.find((s) => s.id === activeSceneId);
    if (scene !== undefined) captionEl.textContent = scene.caption();
    updatePlaybackChrome();
    if (autoplay && !reducedMotion && inViewport && !document.hidden) {
      void playScene(activeSceneId);
    } else {
      runners[activeSceneId].resetStatic(staticStep);
    }
    window.requestAnimationFrame(() => {
      const activeTab = tabs.find((tab) => tab.dataset.hisScene === activeSceneId);
      positionIndicator(activeTab);
    });
  });

  if (typeof ResizeObserver !== 'undefined') {
    const tablist = byId<HTMLElement>('his-tablist');
    if (tablist !== null) {
      const tabObserver = new ResizeObserver(() => {
        const activeTab = tabs.find((tab) => tab.dataset.hisScene === activeSceneId);
        positionIndicator(activeTab);
      });
      tabObserver.observe(tablist);
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopPlayback();
    } else if (inViewport && autoplay) {
      void playScene(activeSceneId);
    }
  });

  if (typeof IntersectionObserver !== 'undefined') {
    // The PDF picture is large, and hidden until the demo opens it. Fetch it when
    // the showcase is about a screen away, so it is there in time.
    const near = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        near.disconnect();
        const pdfImg = byId<HTMLImageElement>('his-pdf-img');
        if (pdfImg !== null) pdfImg.loading = 'eager';
      },
      { rootMargin: '1000px 0px' },
    );
    near.observe(section);
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.some((entry) => entry.isIntersecting);
        if (visible === inViewport) return;
        inViewport = visible;
        if (inViewport) {
          const activeTab = tabs.find((tab) => tab.dataset.hisScene === activeSceneId);
          positionIndicator(activeTab);
          void playScene(activeSceneId);
        } else {
          stopPlayback();
        }
      },
      { threshold: 0.15 },
    );
    observer.observe(section);
  } else {
    inViewport = true;
  }

  const requested = params.get('his_scene');
  if (isSceneId(requested)) activeSceneId = requested;

  syncPdfLanguage();
  if (document.fonts && document.fonts.ready) {
    void document.fonts.ready.then(() => {
      const activeTab = tabs.find((tab) => tab.dataset.hisScene === activeSceneId);
      positionIndicator(activeTab);
    });
  }
  selectScene(activeSceneId);
}
