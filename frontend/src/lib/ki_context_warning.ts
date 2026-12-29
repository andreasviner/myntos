/**
 * Calm, Operate-mode context-usage warning banner (shown when context >= 50% or
 * history was truncated) shared across every Myntos KI surface:
 * `/ki/`, Help Drawer, `/kontohjelp/`, `/analyse/`, and `/` inline KI.
 *
 * Hierarchy: «Start ny samtale» is always the green primary CTA first; optional
 * «Komprimer samtale» (for models supporting compaction) is second; any higher
 * AI level switcher (multi-level select when 2+ higher levels are available, or
 * single «Bytt til …» button / `/planer/` upgrade link) is last. Copy stays
 * concise (1 line desktop, 1-2 lines compact/mobile).
 */

import { ApiError, type KiContextUsage, type KiLevel } from './api';
import { show } from './dom';
import { LANG_EVENT, t } from './i18n';
import { isKiLevel, KI_LEVEL_NAMES, KI_LEVELS } from './kiinput';

export interface KiContextWarningOptions {
  /** Optional wrapper element whose `hidden` state stays synchronized with the banner. */
  slot?: HTMLElement | null;
  /** Compact spacing and concise copy for narrow panels (Help Drawer, `/kontohjelp/`, `/analyse/`). */
  compact?: boolean;
  /** Whether `/planer/` upgrade link may be shown when no higher level is unlocked (default true). */
  allowUpgradeLink?: boolean;
  /** Check whether `level` is already unlocked and available for 1-click switching. */
  isLevelAvailable?: (level: KiLevel) => boolean;
  /** Switch the surface's level picker to `level` in one click. */
  onSwitchLevel?: (level: KiLevel) => void;
  /** Compact older messages in the active thread for models that support compaction. */
  onCompact?: () => Promise<void>;
  /** Reset/start a fresh conversation on this surface. */
  onNewChat?: () => void;
}

export interface KiContextWarningController {
  readonly element: HTMLElement;
  /** Update the banner from the latest backend `context_usage` payload (or hide when null / < 50%). */
  update(usage: KiContextUsage | null | undefined): void;
  /** Re-render current state (e.g. after switching UI language or refreshing company KI status). */
  rerender(): void;
  /** Clear stored usage and dismissal state (call on new chat / thread switch / company switch). */
  reset(): void;
  /** Detach the global language-change listener. */
  destroy(): void;
}

function makeSvgNode<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string>,
): SVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const node =
    typeof document.createElementNS === 'function'
      ? document.createElementNS(ns, tag)
      : (document.createElement(tag) as unknown as SVGElement);
  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, value);
  }
  return node;
}

function makeGaugeIconSvg(): SVGElement {
  const svg = makeSvgNode('svg', {
    viewBox: '0 0 20 20',
    width: '16',
    height: '16',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    makeSvgNode('path', {
      d: 'M3.5 13.5a6.5 6.5 0 1 1 13 0',
      stroke: 'currentColor',
      'stroke-width': '1.65',
      'stroke-linecap': 'round',
    }),
    makeSvgNode('path', {
      d: 'M10 13.5l3.1-3.8',
      stroke: 'currentColor',
      'stroke-width': '1.65',
      'stroke-linecap': 'round',
    }),
    makeSvgNode('circle', {
      cx: '10',
      cy: '13.5',
      r: '1.35',
      fill: 'currentColor',
    }),
  );
  return svg;
}

function makeCloseIconSvg(): SVGElement {
  const svg = makeSvgNode('svg', {
    viewBox: '0 0 16 16',
    width: '14',
    height: '14',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    makeSvgNode('path', {
      d: 'M4.25 4.25L11.75 11.75M11.75 4.25L4.25 11.75',
      stroke: 'currentColor',
      'stroke-width': '1.65',
      'stroke-linecap': 'round',
    }),
  );
  return svg;
}

function makeChevronDownSvg(): SVGElement {
  const svg = makeSvgNode('svg', {
    class: 'ki-ctx-warn__select-chev',
    viewBox: '0 0 16 16',
    width: '13',
    height: '13',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    makeSvgNode('path', {
      d: 'M4 6.25l4 4 4-4',
      stroke: 'currentColor',
      'stroke-width': '1.7',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
    }),
  );
  return svg;
}

/** Whether a `KiContextUsage` snapshot should trigger the context warning banner. */
export function shouldShowContextWarning(usage: KiContextUsage | null | undefined): boolean {
  if (usage === null || usage === undefined) return false;
  return usage.warning === true || usage.percent_used >= 50;
}

/** Resolve banner severity (`warn` for 50..79%, `high` for >= 80%). */
export function resolveContextSeverity(usage: KiContextUsage): 'warn' | 'high' {
  if (usage.severity === 'high' || usage.percent_used >= 80) return 'high';
  return 'warn';
}

/**
 * All KI levels strictly above `usage.level` that are unlocked and have
 * remaining quota right now.
 */
export function availableHigherLevels(
  usage: KiContextUsage,
  isLevelAvailable?: (level: KiLevel) => boolean,
): KiLevel[] {
  if (!usage.can_upgrade_level || isLevelAvailable === undefined) return [];
  const currentIdx = KI_LEVELS.indexOf(usage.level);
  if (currentIdx < 0) return [];
  return KI_LEVELS.slice(currentIdx + 1).filter((lvl) => isLevelAvailable(lvl) === true);
}

/** Whether this usage snapshot supports and allows manual conversation compaction. */
export function canCompactContext(usage: KiContextUsage, hasCompactHandler: boolean): boolean {
  if (!hasCompactHandler) return false;
  if (usage.can_compact === true) return true;
  if (usage.can_compact === false) return false;
  return usage.supports_compaction === true && usage.history_turns_total >= 2;
}

/** Descriptive option label for each higher level in the multi-level switcher. */
export function higherLevelOptionLabel(level: KiLevel): string {
  switch (level) {
    case 'medium':
      return t('Medium · større kontekst', 'Medium · larger context');
    case 'thinking':
      return t('Smart · tenkende modell', 'Smart · thinking model');
    case 'ultra':
      return t('Ultra · størst kontekst', 'Ultra · largest context');
    default:
      return KI_LEVEL_NAMES[level] ?? level;
  }
}

export function createKiContextWarning(
  options: KiContextWarningOptions = {},
): KiContextWarningController {
  const allowUpgradeLink = options.allowUpgradeLink ?? true;
  const isCompact = options.compact === true;

  const root = document.createElement('div');
  root.className = isCompact ? 'ki-ctx-warn ki-ctx-warn--compact' : 'ki-ctx-warn';
  root.setAttribute('role', 'status');
  root.setAttribute('aria-live', 'polite');
  root.hidden = true;

  if (options.slot !== null && options.slot !== undefined) {
    options.slot.replaceChildren(root);
    show(options.slot, false);
  }

  let currentUsage: KiContextUsage | null = null;
  let dismissedSeverity: 'warn' | 'high' | null = null;
  let compacting = false;
  let compactError: string | null = null;

  function setVisible(visible: boolean): void {
    show(root, visible);
    if (options.slot !== null && options.slot !== undefined) {
      show(options.slot, visible);
    }
  }

  function render(): void {
    const usage = currentUsage;
    if (!shouldShowContextWarning(usage) || usage === null) {
      setVisible(false);
      return;
    }

    const severity = resolveContextSeverity(usage);
    // Dismissing at `warn` (50..79%) suppresses only `warn`; climbing to `high` (>= 80%)
    // automatically brings the banner back.
    if (dismissedSeverity === 'high' || (dismissedSeverity === 'warn' && severity === 'warn')) {
      setVisible(false);
      return;
    }

    const pct = Math.max(0, Math.min(100, Math.round(usage.percent_used)));
    const higherLevels =
      options.onSwitchLevel !== undefined
        ? availableHigherLevels(usage, options.isLevelAvailable)
        : [];
    const canSwitchInPlace = higherLevels.length > 0;
    const showUpgradeLink = usage.can_upgrade_level && !canSwitchInPlace && allowUpgradeLink;
    const offerUpgradeAdvice = canSwitchInPlace || showUpgradeLink;
    const canCompact = canCompactContext(usage, options.onCompact !== undefined);

    root.dataset.severity = severity;

    const head = document.createElement('div');
    head.className = 'ki-ctx-warn__head';

    const main = document.createElement('div');
    main.className = 'ki-ctx-warn__main';

    const meterGroup = document.createElement('span');
    meterGroup.className = 'ki-ctx-warn__meter-group';

    const iconWrap = document.createElement('span');
    iconWrap.className = 'ki-ctx-warn__icon';
    iconWrap.append(makeGaugeIconSvg());

    const meter = document.createElement('span');
    meter.className = 'ki-ctx-warn__meter';
    meter.dataset.role = 'context-percent';

    const pctText = document.createElement('span');
    pctText.textContent = t(`${pct} %`, `${pct}%`);

    const bar = document.createElement('span');
    bar.className = 'ki-ctx-warn__bar';
    bar.setAttribute('aria-hidden', 'true');

    const barFill = document.createElement('span');
    barFill.className = 'ki-ctx-warn__bar-fill';
    if (barFill.style !== undefined) {
      barFill.style.width = `${pct}%`;
    }
    bar.append(barFill);
    meter.append(pctText, bar);
    meterGroup.append(iconWrap, meter);

    const fullText = offerUpgradeAdvice
      ? t(
          'Mye arbeid for denne KI-en. Start en ny samtale eller oppgrader KI.',
          'Heavy load for this AI. Start a new chat or upgrade AI.',
        )
      : canCompact
        ? t(
            'Mye kontekst i denne samtalen. Start ny samtale eller komprimer.',
            'Lots of context in this chat. Start a new chat or compact it.',
          )
        : t(
            'Mye kontekst i denne samtalen. Start en ny samtale for best resultat.',
            'Lots of context in this chat. Start a new chat for best results.',
          );
    const shortText = offerUpgradeAdvice
      ? t(
          'Mye arbeid for KI-en. Start ny samtale eller oppgrader.',
          'Heavy load for AI. Start new chat or upgrade.',
        )
      : canCompact
        ? t(
            'Mye kontekst brukt. Start ny samtale eller komprimer.',
            'High context used. Start new chat or compact.',
          )
        : t(
            'Mye kontekst brukt. Start en ny samtale.',
            'High context used. Start a new chat.',
          );

    const msg = document.createElement('p');
    msg.className = 'ki-ctx-warn__msg';
    msg.dataset.role = 'context-message';
    if (isCompact) {
      msg.textContent = shortText;
    } else {
      const fullSpan = document.createElement('span');
      fullSpan.className = 'ki-ctx-warn__msg-full';
      fullSpan.textContent = fullText;
      const shortSpan = document.createElement('span');
      shortSpan.className = 'ki-ctx-warn__msg-short';
      shortSpan.textContent = shortText;
      msg.append(fullSpan, shortSpan);
    }

    main.append(meterGroup, msg);

    const dismissBtn = document.createElement('button');
    dismissBtn.type = 'button';
    dismissBtn.className = 'ki-ctx-warn__dismiss';
    dismissBtn.dataset.role = 'context-dismiss';
    const dismissLabel = t('Skjul varsel', 'Dismiss warning');
    dismissBtn.setAttribute('aria-label', dismissLabel);
    dismissBtn.title = dismissLabel;
    dismissBtn.disabled = compacting;
    dismissBtn.append(makeCloseIconSvg());
    dismissBtn.addEventListener('click', () => {
      if (compacting) return;
      dismissedSeverity = severity;
      setVisible(false);
    });

    head.append(main, dismissBtn);

    const actions = document.createElement('div');
    actions.className = 'ki-ctx-warn__actions';
    const disableableControls: Array<HTMLButtonElement | HTMLSelectElement> = [dismissBtn];
    let actionCount = 0;

    if (options.onNewChat !== undefined) {
      const newChatBtn = document.createElement('button');
      newChatBtn.type = 'button';
      newChatBtn.className = 'ki-ctx-warn__btn ki-ctx-warn__btn--primary';
      newChatBtn.dataset.role = 'context-new-chat';
      newChatBtn.textContent = t('Start ny samtale', 'Start new chat');
      newChatBtn.disabled = compacting;
      newChatBtn.addEventListener('click', () => {
        if (compacting) return;
        options.onNewChat?.();
      });
      actions.append(newChatBtn);
      disableableControls.push(newChatBtn);
      actionCount += 1;
    }

    if (canCompact && options.onCompact !== undefined) {
      const compactBtn = document.createElement('button');
      compactBtn.type = 'button';
      compactBtn.className = 'ki-ctx-warn__btn ki-ctx-warn__btn--secondary';
      compactBtn.dataset.role = 'context-compact';
      compactBtn.textContent = compacting
        ? t('Komprimerer …', 'Compacting …')
        : t('Komprimer samtale', 'Compact chat');
      compactBtn.disabled = compacting;
      compactBtn.addEventListener('click', async () => {
        if (compacting || options.onCompact === undefined) return;
        compacting = true;
        compactError = null;
        for (const ctrl of disableableControls) {
          ctrl.disabled = true;
        }
        compactBtn.textContent = t('Komprimerer …', 'Compacting …');
        try {
          await options.onCompact();
        } catch (err: unknown) {
          compactError =
            err instanceof ApiError && err.message.trim() !== ''
              ? err.message
              : t(
                  'Kunne ikke komprimere samtalen akkurat nå. Prøv igjen.',
                  'Could not compact the conversation right now. Please try again.',
                );
        } finally {
          compacting = false;
          if (currentUsage !== null && shouldShowContextWarning(currentUsage)) {
            render();
          }
        }
      });
      actions.append(compactBtn);
      disableableControls.push(compactBtn);
      actionCount += 1;
    }

    if (higherLevels.length >= 2) {
      const selectWrap = document.createElement('span');
      selectWrap.className = 'ki-ctx-warn__select-wrap';

      const select = document.createElement('select');
      select.className = 'ki-ctx-warn__select';
      select.dataset.role = 'context-level-select';
      const selectLabel = t('Bytt KI-nivå', 'Change AI level');
      select.setAttribute('aria-label', selectLabel);
      select.disabled = compacting;

      const placeholderOpt = document.createElement('option');
      placeholderOpt.value = '';
      placeholderOpt.disabled = true;
      placeholderOpt.selected = true;
      placeholderOpt.textContent = selectLabel;
      select.append(placeholderOpt);

      for (const lvl of higherLevels) {
        const opt = document.createElement('option');
        opt.value = lvl;
        opt.textContent = higherLevelOptionLabel(lvl);
        select.append(opt);
      }
      select.value = '';

      select.addEventListener('change', () => {
        const chosen = select.value;
        if (!isKiLevel(chosen) || !higherLevels.includes(chosen)) return;
        options.onSwitchLevel?.(chosen);
        select.value = '';
      });

      selectWrap.append(select, makeChevronDownSvg());
      actions.append(selectWrap);
      disableableControls.push(select);
      actionCount += 1;
    } else if (higherLevels.length === 1) {
      const targetLevel = higherLevels[0]!;
      const nextLabel = KI_LEVEL_NAMES[targetLevel] ?? targetLevel;
      const switchBtn = document.createElement('button');
      switchBtn.type = 'button';
      switchBtn.className = 'ki-ctx-warn__btn ki-ctx-warn__btn--secondary';
      switchBtn.dataset.role = 'context-switch-level';
      switchBtn.dataset.nextLevel = targetLevel;
      switchBtn.textContent = t(`Bytt til ${nextLabel}`, `Switch to ${nextLabel}`);
      switchBtn.disabled = compacting;
      switchBtn.addEventListener('click', () => {
        if (compacting) return;
        options.onSwitchLevel?.(targetLevel);
      });
      actions.append(switchBtn);
      disableableControls.push(switchBtn);
      actionCount += 1;
    } else if (showUpgradeLink) {
      const upgradeLink = document.createElement('a');
      upgradeLink.className = 'ki-ctx-warn__btn ki-ctx-warn__btn--secondary';
      upgradeLink.dataset.role = 'context-upgrade-link';
      upgradeLink.href = '/planer/';
      upgradeLink.textContent = t('Oppgrader KI', 'Upgrade AI');
      actions.append(upgradeLink);
      actionCount += 1;
    }

    const parts: Node[] = [head];
    if (actionCount > 0) parts.push(actions);
    if (compactError !== null) {
      const errEl = document.createElement('p');
      errEl.className = 'ki-ctx-warn__error';
      errEl.dataset.role = 'context-error';
      errEl.setAttribute('role', 'alert');
      errEl.textContent = compactError;
      parts.push(errEl);
    }
    root.replaceChildren(...parts);
    setVisible(true);
  }

  const onLangChange = (): void => {
    if (currentUsage !== null) render();
  };
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener(LANG_EVENT, onLangChange);
  }

  return {
    element: root,
    update(usage: KiContextUsage | null | undefined): void {
      currentUsage = usage ?? null;
      compactError = null;
      if (!shouldShowContextWarning(currentUsage)) {
        dismissedSeverity = null;
        setVisible(false);
        return;
      }
      render();
    },
    rerender(): void {
      render();
    },
    reset(): void {
      currentUsage = null;
      dismissedSeverity = null;
      compacting = false;
      compactError = null;
      setVisible(false);
    },
    destroy(): void {
      if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
        document.removeEventListener(LANG_EVENT, onLangChange);
      }
    },
  };
}
