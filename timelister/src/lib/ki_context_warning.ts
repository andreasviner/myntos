/**
 * Calm context-usage warning banner (>= 50% context used) and compaction
 * divider helper for private employee KI chat on `timelister.myntos.no`.
 *
 * Hierarchy: «Start ny samtale» is always the green primary CTA first; optional
 * «Komprimer samtale» (for models supporting compaction) is second; any
 * unlocked company-enabled higher level switcher (multi-level select when 2+
 * higher levels are available, or single «Bytt til …» button) is third.
 * Employee portals NEVER show billing or `/planer/` links.
 */

import { ApiError, type KiLevel } from './api';
import { isEnglish, t, translateText } from './i18n';

const KI_LEVELS: readonly KiLevel[] = ['free', 'medium', 'thinking', 'ultra'];

export interface KiContextUsage {
  used_tokens: number;
  limit_tokens: number;
  model_context_tokens: number | null;
  percent_used: number;
  warning: boolean;
  severity: 'ok' | 'warn' | 'high';
  history_turns_included: number;
  history_turns_total: number;
  history_truncated: boolean;
  level: KiLevel;
  can_upgrade_level: boolean;
  next_level: KiLevel | null;
  estimated: boolean;
  supports_compaction?: boolean;
  can_compact?: boolean;
}

export interface EmployeeContextWarningOptions {
  slot: HTMLElement;
  getLevelLabel: (level: KiLevel) => string;
  isLevelAvailable: (level: KiLevel) => boolean;
  onSwitchLevel: (level: KiLevel) => void;
  onCompact?: () => Promise<void>;
  onNewChat: () => void;
}

export interface EmployeeContextWarningController {
  update(usage: KiContextUsage | null | undefined): void;
  rerender(): void;
  reset(): void;
}

function isKiLevel(value: string): value is KiLevel {
  return (KI_LEVELS as readonly string[]).includes(value);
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

function makeChevronDownSvg(className: string): SVGElement {
  const svg = makeSvgNode('svg', {
    class: className,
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

function higherLevelOptionLabel(level: KiLevel, getLevelLabel: (lvl: KiLevel) => string): string {
  switch (level) {
    case 'medium':
      return t('Medium · større kontekst', 'Medium · larger context');
    case 'thinking':
      return t('Smart · tenkende modell', 'Smart · thinking model');
    case 'ultra':
      return t('Ultra · størst kontekst', 'Ultra · largest context');
    default: {
      const raw = getLevelLabel(level);
      return isEnglish() ? translateText(raw) : raw;
    }
  }
}

/**
 * Render a subtle hairline divider with a collapsed `<details>` summary for
 * `role === 'compaction'` messages in the employee chat stream.
 */
export function createEmployeeCompactionDivider(
  content: string,
  renderMarkdown: (text: string) => DocumentFragment,
): HTMLElement {
  const details = document.createElement('details');
  details.className = 'chat-compaction-divider';
  details.dataset.role = 'compaction-divider';

  const summary = document.createElement('summary');
  summary.className = 'chat-compaction-divider__summary';

  const label = document.createElement('span');
  label.className = 'chat-compaction-divider__label';
  label.textContent = t(
    'Samtalen ble komprimert · tidligere meldinger oppsummert for KI',
    'Conversation compacted · earlier messages summarized for AI',
  );
  summary.append(label, makeChevronDownSvg('chat-compaction-divider__chev'));

  const body = document.createElement('div');
  body.className = 'chat-compaction-divider__body';
  const trimmed = content.trim();
  if (trimmed !== '') {
    body.setAttribute('data-no-translate', '');
    body.append(renderMarkdown(trimmed));
  } else {
    const p = document.createElement('p');
    p.textContent = t(
      'Tidligere meldinger ble oppsummert for å frigjøre kontekst.',
      'Earlier messages were summarized to free up context.',
    );
    body.append(p);
  }

  details.append(summary, body);
  return details;
}

export function createEmployeeContextWarning(
  options: EmployeeContextWarningOptions,
): EmployeeContextWarningController {
  const { slot } = options;
  const root = document.createElement('div');
  root.className = 'ki-ctx-warn';
  root.setAttribute('role', 'status');
  root.setAttribute('aria-live', 'polite');
  root.hidden = true;
  slot.replaceChildren(root);
  slot.hidden = true;

  let currentUsage: KiContextUsage | null = null;
  let dismissedSeverity: 'warn' | 'high' | null = null;
  let compacting = false;
  let compactGen = 0;
  let compactError: string | null = null;

  function setVisible(visible: boolean): void {
    root.hidden = !visible;
    slot.hidden = !visible;
  }

  function render(): void {
    const usage = currentUsage;
    if (usage === null || (!usage.warning && usage.percent_used < 50)) {
      setVisible(false);
      return;
    }

    const severity: 'warn' | 'high' =
      usage.severity === 'high' || usage.percent_used >= 80 ? 'high' : 'warn';
    if (dismissedSeverity === 'high' || (dismissedSeverity === 'warn' && severity === 'warn')) {
      setVisible(false);
      return;
    }

    const pct = Math.max(0, Math.min(100, Math.round(usage.percent_used)));
    const currentIdx = KI_LEVELS.indexOf(usage.level);
    const higherLevels =
      usage.can_upgrade_level && currentIdx >= 0
        ? KI_LEVELS.slice(currentIdx + 1).filter((lvl) => options.isLevelAvailable(lvl))
        : [];
    const canSwitchInPlace = higherLevels.length > 0;
    const canCompact =
      options.onCompact !== undefined &&
      (usage.can_compact === true ||
        (usage.can_compact !== false &&
          usage.supports_compaction === true &&
          usage.history_turns_total >= 2));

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

    const msg = document.createElement('p');
    msg.className = 'ki-ctx-warn__msg';
    const fullSpan = document.createElement('span');
    fullSpan.className = 'ki-ctx-warn__msg-full';
    fullSpan.textContent = canSwitchInPlace
      ? t(
          'Mye arbeid for denne KI-en. Start en ny samtale eller bytt nivå.',
          'Heavy load for this AI. Start a new chat or switch level.',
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
    const shortSpan = document.createElement('span');
    shortSpan.className = 'ki-ctx-warn__msg-short';
    shortSpan.textContent = canSwitchInPlace
      ? t(
          'Mye arbeid for KI-en. Start ny samtale eller bytt nivå.',
          'Heavy load for AI. Start new chat or switch level.',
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
    msg.append(fullSpan, shortSpan);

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

    const newChatBtn = document.createElement('button');
    newChatBtn.type = 'button';
    newChatBtn.className = 'ki-ctx-warn__btn ki-ctx-warn__btn--primary';
    newChatBtn.dataset.role = 'context-new-chat';
    newChatBtn.textContent = t('Start ny samtale', 'Start new chat');
    newChatBtn.disabled = compacting;
    newChatBtn.addEventListener('click', () => {
      if (compacting) return;
      options.onNewChat();
    });
    actions.append(newChatBtn);
    disableableControls.push(newChatBtn);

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
        const myGen = ++compactGen;
        compacting = true;
        compactError = null;
        for (const ctrl of disableableControls) {
          ctrl.disabled = true;
        }
        compactBtn.textContent = t('Komprimerer …', 'Compacting …');
        try {
          await options.onCompact();
        } catch (err: unknown) {
          if (myGen !== compactGen) return;
          compactError =
            err instanceof ApiError && err.message.trim() !== ''
              ? err.message
              : t(
                  'Kunne ikke komprimere samtalen akkurat nå. Prøv igjen.',
                  'Could not compact the conversation right now. Please try again.',
                );
        } finally {
          if (myGen !== compactGen) return;
          compacting = false;
          if (currentUsage !== null && (currentUsage.warning || currentUsage.percent_used >= 50)) {
            render();
          }
        }
      });
      actions.append(compactBtn);
      disableableControls.push(compactBtn);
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
        opt.textContent = higherLevelOptionLabel(lvl, options.getLevelLabel);
        select.append(opt);
      }
      select.value = '';

      select.addEventListener('change', () => {
        if (compacting) return;
        const chosen = select.value;
        if (!isKiLevel(chosen) || !higherLevels.includes(chosen)) return;
        options.onSwitchLevel(chosen);
        select.value = '';
      });

      selectWrap.append(select, makeChevronDownSvg('ki-ctx-warn__select-chev'));
      actions.append(selectWrap);
      disableableControls.push(select);
    } else if (higherLevels.length === 1) {
      const targetLevel = higherLevels[0]!;
      const rawName = options.getLevelLabel(targetLevel);
      const nextLabel = isEnglish() ? translateText(rawName) : rawName;
      const switchBtn = document.createElement('button');
      switchBtn.type = 'button';
      switchBtn.className = 'ki-ctx-warn__btn ki-ctx-warn__btn--secondary';
      switchBtn.dataset.role = 'context-switch-level';
      switchBtn.dataset.nextLevel = targetLevel;
      switchBtn.textContent = t(`Bytt til ${nextLabel}`, `Switch to ${nextLabel}`);
      switchBtn.disabled = compacting;
      switchBtn.addEventListener('click', () => {
        if (compacting) return;
        options.onSwitchLevel(targetLevel);
      });
      actions.append(switchBtn);
      disableableControls.push(switchBtn);
    }

    const parts: Node[] = [head, actions];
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

  return {
    update(usage) {
      currentUsage = usage ?? null;
      compactError = null;
      if (currentUsage === null || (!currentUsage.warning && currentUsage.percent_used < 50)) {
        dismissedSeverity = null;
        setVisible(false);
        return;
      }
      render();
    },
    rerender() {
      render();
    },
    reset() {
      compactGen += 1;
      currentUsage = null;
      dismissedSeverity = null;
      compacting = false;
      compactError = null;
      setVisible(false);
    },
  };
}
