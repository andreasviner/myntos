/**
 * Anonymous 30-day KI question log controller for Myntos `/drift/`.
 *
 * Extracted from `pages/drift.astro` so the operator page stays modular while
 * keeping strict `textContent`-only rendering (zero `innerHTML`) and full
 * `nb`/`en` translation coverage.
 */

import {
  ApiError,
  classifyOperatorKiQuestions,
  listOperatorKiQuestions,
  setOperatorKiQuestionStatus,
  type KiQuestionSurface,
  type KiQuestionTriageStatus,
  type OperatorKiQuestion,
  type OperatorKiQuestionsView,
} from './api';
import { createStyledNode as node, el, setStatus, show } from './dom';
import {
  KI_TRIAGE_HANDLED_ORDER,
  KI_TRIAGE_OPEN_ORDER,
  KI_TRIAGE_STATUS_LABELS,
  formatCount,
  isValidKiTriageStatus,
  kiOutcomeLabel,
  kiPaginationSummary,
  kiQuestionsSummary,
  kiSurfaceLabel,
  kiTriageStatusLabel,
  kiTriageStatusTone,
  moment,
} from './drift';
import { isKiAvailable } from './features';
import { t } from './i18n';
import { KI_LEVEL_NAMES } from './kiinput';

const KI_QUESTIONS_PAGE_SIZE = 20;

export interface DriftKiHost {
  getKey: () => string | null;
  failed: (status: HTMLElement, error: unknown, fallback: string) => void;
}

export interface DriftKiController {
  loadCurrent: () => void;
  reset: () => void;
}

function line(label: string, value: string): HTMLParagraphElement {
  const row = node('p', 'row-line');
  row.append(node('span', 'label', `${label}: `), document.createTextNode(value));
  return row;
}

export function createDriftKiController(host: DriftKiHost): DriftKiController {
  const kiQuestionsClassify = el<HTMLButtonElement>('#ki-questions-classify');
  const kiQuestionsToggle = el<HTMLButtonElement>('#ki-questions-toggle');
  const kiQuestionsPanel = el<HTMLDivElement>('#ki-questions-panel');
  const kiQuestionsChips = el<HTMLDivElement>('#ki-questions-chips');
  const kiQuestionsTriage = el<HTMLSelectElement>('#ki-questions-triage');
  const kiQuestionsSurface = el<HTMLSelectElement>('#ki-questions-surface');
  const kiQuestionsSearch = el<HTMLInputElement>('#ki-questions-search');
  const kiQuestionsSummaryEl = el<HTMLParagraphElement>('#ki-questions-summary');
  const kiQuestionsStatus = el<HTMLParagraphElement>('#ki-questions-status');
  const kiQuestionsList = el<HTMLUListElement>('#ki-questions');
  const kiPagerTop = el<HTMLDivElement>('#ki-questions-pager-top');
  const kiPagerBottom = el<HTMLDivElement>('#ki-questions-pager-bottom');
  const kiPagerInfoTop = el<HTMLSpanElement>('#ki-questions-pager-info-top');
  const kiPagerInfoBottom = el<HTMLSpanElement>('#ki-questions-pager-info-bottom');
  const kiPageTop = el<HTMLSpanElement>('#ki-questions-page-top');
  const kiPageBottom = el<HTMLSpanElement>('#ki-questions-page-bottom');
  const kiPrevTop = el<HTMLButtonElement>('#ki-questions-prev-top');
  const kiPrevBottom = el<HTMLButtonElement>('#ki-questions-prev-bottom');
  const kiNextTop = el<HTMLButtonElement>('#ki-questions-next-top');
  const kiNextBottom = el<HTMLButtonElement>('#ki-questions-next-bottom');

  let kiQuestionsExpanded = false;
  let kiQuestionsOffset = 0;
  let kiQuestionsTotalMatching = 0;
  let kiQuestionsByStatus: Record<string, number> = {};
  let kiQuestionsTimer: number | null = null;
  let classifyRefreshTimer: number | null = null;
  let summarySeq = 0;
  let listSeq = 0;
  let classifySeq = 0;
  let showHandledKiChips = false;

  function selectedKiTriageStatus(): KiQuestionTriageStatus | 'all' {
    const raw = kiQuestionsTriage.value;
    if (raw === 'all') return 'all';
    const parsed = Number(raw);
    return isValidKiTriageStatus(parsed) ? parsed : 'all';
  }

  function makeKiChip(
    statusCode: KiQuestionTriageStatus,
    active: KiQuestionTriageStatus | 'all',
  ): HTMLButtonElement {
    const count = kiQuestionsByStatus[String(statusCode)] ?? 0;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className =
      kiQuestionsExpanded && active === statusCode ? 'ki-chip is-active' : 'ki-chip';
    btn.append(
      document.createTextNode(kiTriageStatusLabel(statusCode)),
      node('span', 'ki-chip-count', formatCount(count)),
    );
    btn.addEventListener('click', () => {
      kiQuestionsTriage.value = String(statusCode);
      kiQuestionsOffset = 0;
      setKiQuestionsExpanded(true);
    });
    return btn;
  }

  function renderKiTriageChips(): void {
    const active = selectedKiTriageStatus();
    const total30 = Object.values(kiQuestionsByStatus).reduce((sum, n) => sum + n, 0);
    const handledTotal = KI_TRIAGE_HANDLED_ORDER.reduce<number>(
      (sum, code) => sum + (kiQuestionsByStatus[String(code)] ?? 0),
      0,
    );
    const activeIsHandled = active !== 'all' && active >= 20;
    const chips: HTMLButtonElement[] = [];

    const allBtn = document.createElement('button');
    allBtn.type = 'button';
    allBtn.className = kiQuestionsExpanded && active === 'all' ? 'ki-chip is-active' : 'ki-chip';
    allBtn.append(
      document.createTextNode(t('Alle', 'All')),
      node('span', 'ki-chip-count', formatCount(total30)),
    );
    allBtn.addEventListener('click', () => {
      kiQuestionsTriage.value = 'all';
      kiQuestionsOffset = 0;
      setKiQuestionsExpanded(true);
    });
    chips.push(allBtn);

    for (const statusCode of KI_TRIAGE_OPEN_ORDER) {
      chips.push(makeKiChip(statusCode, active));
    }

    if (handledTotal > 0 || activeIsHandled) {
      const expandedHandled = showHandledKiChips || activeIsHandled;
      const toggleHandled = document.createElement('button');
      toggleHandled.type = 'button';
      toggleHandled.className = expandedHandled ? 'ki-chip is-active' : 'ki-chip';
      toggleHandled.setAttribute('aria-expanded', String(expandedHandled));
      toggleHandled.append(
        document.createTextNode(t('Behandlet (+20)', 'Handled (+20)')),
        node('span', 'ki-chip-count', formatCount(handledTotal)),
      );
      toggleHandled.addEventListener('click', () => {
        showHandledKiChips = !expandedHandled;
        renderKiTriageChips();
      });
      chips.push(toggleHandled);

      if (expandedHandled) {
        for (const statusCode of KI_TRIAGE_HANDLED_ORDER) {
          chips.push(makeKiChip(statusCode, active));
        }
      }
    }

    kiQuestionsChips.replaceChildren(...chips);
    show(kiQuestionsChips, true);
  }

  function applyKiSummaryMeta(view: OperatorKiQuestionsView): void {
    kiQuestionsSummaryEl.textContent = kiQuestionsSummary(view);
    show(kiQuestionsSummaryEl, true);
    kiQuestionsByStatus = view.by_triage_status ?? {};
    el('#ki-questions-tally').textContent = `(${formatCount(view.total_30d)})`;
    renderKiTriageChips();
  }

  function syncKiPagination(shownCount: number): void {
    const total = kiQuestionsTotalMatching;
    const totalPages = Math.max(1, Math.ceil(total / KI_QUESTIONS_PAGE_SIZE));
    const currentPage = Math.min(
      totalPages,
      Math.floor(kiQuestionsOffset / KI_QUESTIONS_PAGE_SIZE) + 1,
    );
    const showPager = total > 0;
    const info = kiPaginationSummary(total, kiQuestionsOffset, shownCount);
    const pageText = t(
      `Side ${formatCount(currentPage)} av ${formatCount(totalPages)}`,
      `Page ${formatCount(currentPage)} of ${formatCount(totalPages)}`,
    );
    const disablePrev = kiQuestionsOffset <= 0;
    const disableNext = kiQuestionsOffset + KI_QUESTIONS_PAGE_SIZE >= total;

    kiPagerInfoTop.textContent = info;
    kiPagerInfoBottom.textContent = info;
    kiPageTop.textContent = pageText;
    kiPageBottom.textContent = pageText;
    kiPrevTop.disabled = disablePrev;
    kiPrevBottom.disabled = disablePrev;
    kiNextTop.disabled = disableNext;
    kiNextBottom.disabled = disableNext;
    show(kiPagerTop, showPager);
    show(kiPagerBottom, showPager && shownCount > 5);
  }

  function setKiQuestionsExpanded(expanded: boolean): void {
    kiQuestionsExpanded = expanded;
    kiQuestionsToggle.setAttribute('aria-expanded', String(expanded));
    kiQuestionsToggle.textContent = expanded
      ? t('Skjul KI-spørsmål', 'Hide AI questions')
      : t('Vis KI-spørsmål', 'Show AI questions');
    show(kiQuestionsPanel, expanded);
    renderKiTriageChips();
    if (expanded) {
      loadKiQuestions();
    }
  }

  function kiQuestionRow(item: OperatorKiQuestion): HTMLLIElement {
    const row = document.createElement('li');
    const head = node('div', 'row-head');
    head.append(node('span', 'row-title', `#${item.number} · ${kiSurfaceLabel(item.surface)}`));

    if (item.client === 'app') {
      const clientBadge = node('span', 'badge', t('Mobilapp', 'Mobile app'));
      clientBadge.dataset.triageTone = 'accent';
      head.append(clientBadge);
    }

    const triageBadge = node('span', 'badge', kiTriageStatusLabel(item.triage_status));
    triageBadge.dataset.triageTone = kiTriageStatusTone(item.triage_status);
    head.append(triageBadge);

    const outcome = kiOutcomeLabel(item.outcome);
    if (outcome !== null) {
      head.append(node('span', 'badge', outcome));
    }
    if (item.ki_level !== null) {
      const levelName = (KI_LEVEL_NAMES as Record<string, string>)[item.ki_level] ?? item.ki_level;
      head.append(node('span', 'badge', levelName));
    } else if (!item.ki_used) {
      head.append(node('span', 'badge', t('Uten KI', 'Without AI')));
    }
    for (const skillName of item.skills_used) {
      const badge = node('span', 'badge', `skill: ${skillName}`);
      badge.dataset.tone = 'skill';
      head.append(badge);
    }
    if (item.redacted) {
      head.append(node('span', 'badge', t('Maskert', 'Redacted')));
    }
    if (item.language && item.language !== 'nb') {
      head.append(node('span', 'badge', item.language.toUpperCase()));
    }
    head.append(node('span', 'row-when', moment(item.created_at)));
    row.append(head);

    if (item.triage_note !== null && item.triage_note !== '') {
      const note = node('p', 'ki-triage-note');
      note.append(
        node('span', 'label', t('Vurdering: ', 'Assessment: ')),
        document.createTextNode(item.triage_note),
      );
      row.append(note);
    }

    if (item.previous_messages.length > 0) {
      const details = document.createElement('details');
      details.className = 'ki-history';
      const summary = document.createElement('summary');
      const count = item.previous_messages.length;
      summary.textContent =
        count === 1
          ? t('Tidligere melding i samtalen (1)', 'Previous message in conversation (1)')
          : t(
              `Tidligere meldinger i samtalen (${count})`,
              `Previous messages in conversation (${count})`,
            );
      details.append(summary);

      const list = document.createElement('ol');
      list.className = 'ki-history-list';
      for (const turn of item.previous_messages) {
        const entry = document.createElement('li');
        entry.className = 'ki-history-item';
        entry.dataset.role = turn.role;
        entry.append(
          node(
            'span',
            'ki-history-role',
            turn.role === 'assistant' ? t('Myntos KI', 'Myntos AI') : t('Bruker', 'User'),
          ),
          node('p', 'ki-history-text', turn.text),
        );
        list.append(entry);
      }
      details.append(list);
      row.append(details);
    }

    row.append(node('p', 'quote', item.question));

    if (item.answer !== null && item.answer !== '') {
      const replyBox = node('div', 'ki-answer');
      replyBox.append(
        node(
          'p',
          'ki-answer-label',
          item.ki_used ? t('Svar fra KI', 'AI answer') : t('Resultat uten KI', 'Result without AI'),
        ),
        node('p', 'ki-answer-body', item.answer),
      );
      row.append(replyBox);
    }

    if (item.route_href !== null) {
      row.append(line(t('Side', 'Page'), item.route_href));
    }

    const actions = node('div', 'row-actions');
    const picker = document.createElement('select');
    picker.setAttribute(
      'aria-label',
      t(`Status for KI-spørsmål #${item.number}`, `Status for AI question #${item.number}`),
    );
    const openGroup = document.createElement('optgroup');
    openGroup.label = t('Åpne', 'Open');
    for (const code of KI_TRIAGE_OPEN_ORDER) {
      const opt = document.createElement('option');
      opt.value = String(code);
      opt.textContent = KI_TRIAGE_STATUS_LABELS[code];
      opt.selected = code === item.triage_status;
      openGroup.append(opt);
    }
    const handledGroup = document.createElement('optgroup');
    handledGroup.label = t('Behandlet (+20)', 'Handled (+20)');
    for (const code of KI_TRIAGE_HANDLED_ORDER) {
      const opt = document.createElement('option');
      opt.value = String(code);
      opt.textContent = KI_TRIAGE_STATUS_LABELS[code];
      opt.selected = code === item.triage_status;
      handledGroup.append(opt);
    }
    picker.append(openGroup, handledGroup);
    const rowStatus = node('p', 'status row-status');
    rowStatus.hidden = true;
    picker.addEventListener('change', () => {
      const key = host.getKey();
      if (key === null) return;
      const seq = listSeq;
      const next = Number(picker.value) as KiQuestionTriageStatus;
      picker.disabled = true;
      setStatus(rowStatus, t('Lagrer …', 'Saving …'), 'ok');
      void setOperatorKiQuestionStatus(key, item.number, next)
        .then(() => {
          if (seq !== listSeq || host.getKey() === null) return;
          setStatus(rowStatus, t('Lagret', 'Saved'), 'ok');
          loadKiQuestions();
        })
        .catch((error: unknown) => {
          if (seq !== listSeq || host.getKey() === null) return;
          picker.value = String(item.triage_status);
          host.failed(rowStatus, error, t('Fikk ikke lagret status.', 'Could not save status.'));
        })
        .finally(() => {
          if (seq === listSeq) picker.disabled = false;
        });
    });
    actions.append(picker, rowStatus);
    row.append(actions);
    return row;
  }

  function loadKiQuestionsSummary(): void {
    const key = host.getKey();
    if (key === null || !isKiAvailable()) return;
    const seq = ++summarySeq;
    void listOperatorKiQuestions(key, { include_items: false })
      .then((view) => {
        if (seq !== summarySeq || host.getKey() === null) return;
        setStatus(kiQuestionsStatus, '');
        applyKiSummaryMeta(view);
      })
      .catch((error: unknown) => {
        if (seq !== summarySeq || host.getKey() === null) return;
        if (error instanceof ApiError && error.status === 404) return;
        host.failed(
          kiQuestionsStatus,
          error,
          t('Fikk ikke hentet KI-spørsmålene.', 'Could not load AI questions.'),
        );
      });
  }

  function loadKiQuestions(): void {
    const key = host.getKey();
    if (key === null || !isKiAvailable()) return;
    const seq = ++listSeq;
    const surface = kiQuestionsSurface.value as KiQuestionSurface | 'all';
    const triageStatus = selectedKiTriageStatus();
    const q = kiQuestionsSearch.value.trim();
    void listOperatorKiQuestions(key, {
      surface,
      triage_status: triageStatus,
      q: q === '' ? undefined : q,
      limit: KI_QUESTIONS_PAGE_SIZE,
      offset: kiQuestionsOffset,
      include_items: true,
    })
      .then((view) => {
        if (seq !== listSeq || host.getKey() === null) return;
        setStatus(kiQuestionsStatus, '');
        kiQuestionsTotalMatching = view.total_matching;
        applyKiSummaryMeta(view);
        kiQuestionsList.replaceChildren(...view.items.map(kiQuestionRow));
        syncKiPagination(view.items.length);
        show(el('#ki-questions-empty'), view.items.length === 0);
      })
      .catch((error: unknown) => {
        if (seq !== listSeq || host.getKey() === null) return;
        if (error instanceof ApiError && error.status === 404) return;
        host.failed(
          kiQuestionsStatus,
          error,
          t('Fikk ikke hentet KI-spørsmålene.', 'Could not load AI questions.'),
        );
      });
  }

  function loadCurrent(): void {
    if (!isKiAvailable()) return;
    if (kiQuestionsExpanded) {
      loadKiQuestions();
    } else {
      loadKiQuestionsSummary();
    }
  }

  function reset(): void {
    summarySeq += 1;
    listSeq += 1;
    classifySeq += 1;
    if (kiQuestionsTimer !== null) {
      window.clearTimeout(kiQuestionsTimer);
      kiQuestionsTimer = null;
    }
    if (classifyRefreshTimer !== null) {
      window.clearTimeout(classifyRefreshTimer);
      classifyRefreshTimer = null;
    }
    kiQuestionsExpanded = false;
    kiQuestionsOffset = 0;
    kiQuestionsTotalMatching = 0;
    kiQuestionsByStatus = {};
    showHandledKiChips = false;
    kiQuestionsClassify.disabled = false;
    kiQuestionsToggle.setAttribute('aria-expanded', 'false');
    kiQuestionsToggle.textContent = t('Vis KI-spørsmål', 'Show AI questions');
    show(kiQuestionsPanel, false);
    kiQuestionsSearch.value = '';
    el('#ki-questions-tally').textContent = '';
    kiQuestionsSummaryEl.textContent = '';
    setStatus(kiQuestionsStatus, '');
    kiQuestionsChips.replaceChildren();
    show(kiQuestionsChips, false);
    kiQuestionsList.replaceChildren();
    show(el('#ki-questions-empty'), false);
    kiPagerInfoTop.textContent = '';
    kiPagerInfoBottom.textContent = '';
    kiPageTop.textContent = '';
    kiPageBottom.textContent = '';
    show(kiPagerTop, false);
    show(kiPagerBottom, false);
    show(kiQuestionsSummaryEl, false);
  }

  kiQuestionsClassify.addEventListener('click', () => {
    const key = host.getKey();
    if (key === null || !isKiAvailable()) return;
    const seq = ++classifySeq;
    kiQuestionsClassify.disabled = true;
    setStatus(
      kiQuestionsStatus,
      t(
        'Starter gratis klassifisering med Løynd Lite …',
        'Starting free classification with Løynd Lite …',
      ),
      'ok',
    );
    void classifyOperatorKiQuestions(key, { limit: 200, background: true })
      .then((res) => {
        if (seq !== classifySeq || host.getKey() === null) return;
        if (res.error) {
          setStatus(kiQuestionsStatus, res.error, 'error');
        } else if (res.already_running) {
          setStatus(
            kiQuestionsStatus,
            t(
              `Klassifisering kjører allerede (${formatCount(res.remaining_unprocessed)} ubehandlede gjenstår).`,
              `Classification is already running (${formatCount(res.remaining_unprocessed)} unprocessed remaining).`,
            ),
            'ok',
          );
        } else if (res.started) {
          setStatus(
            kiQuestionsStatus,
            t(
              `Klassifiserer ${formatCount(res.remaining_unprocessed)} ubehandlede i bakgrunnen med ${res.model}. Oppdater om litt for å se resultatet.`,
              `Classifying ${formatCount(res.remaining_unprocessed)} unprocessed items in the background with ${res.model}. Refresh shortly to see results.`,
            ),
            'ok',
          );
          if (classifyRefreshTimer !== null) {
            window.clearTimeout(classifyRefreshTimer);
          }
          classifyRefreshTimer = window.setTimeout(() => {
            classifyRefreshTimer = null;
            if (seq !== classifySeq || host.getKey() === null) return;
            loadCurrent();
          }, 6000);
        } else {
          setStatus(
            kiQuestionsStatus,
            t('Ingen ubehandlede KI-spørsmål å klassifere.', 'No unprocessed AI questions to classify.'),
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        if (seq !== classifySeq || host.getKey() === null) return;
        host.failed(
          kiQuestionsStatus,
          error,
          t('Kunne ikke starte klassifisering.', 'Could not start classification.'),
        );
      })
      .finally(() => {
        if (seq === classifySeq) kiQuestionsClassify.disabled = false;
      });
  });

  kiQuestionsToggle.addEventListener('click', () => {
    setKiQuestionsExpanded(!kiQuestionsExpanded);
  });
  kiQuestionsTriage.addEventListener('change', () => {
    kiQuestionsOffset = 0;
    loadKiQuestions();
  });
  kiQuestionsSurface.addEventListener('change', () => {
    kiQuestionsOffset = 0;
    loadKiQuestions();
  });
  kiQuestionsSearch.addEventListener('input', () => {
    if (kiQuestionsTimer !== null) window.clearTimeout(kiQuestionsTimer);
    kiQuestionsTimer = window.setTimeout(() => {
      kiQuestionsTimer = null;
      kiQuestionsOffset = 0;
      loadKiQuestions();
    }, 250);
  });

  function stepKiPage(delta: number): void {
    const nextOffset = Math.max(0, kiQuestionsOffset + delta * KI_QUESTIONS_PAGE_SIZE);
    if (nextOffset === kiQuestionsOffset) return;
    if (delta > 0 && nextOffset >= kiQuestionsTotalMatching) return;
    kiQuestionsOffset = nextOffset;
    loadKiQuestions();
  }

  kiPrevTop.addEventListener('click', () => stepKiPage(-1));
  kiPrevBottom.addEventListener('click', () => stepKiPage(-1));
  kiNextTop.addEventListener('click', () => stepKiPage(1));
  kiNextBottom.addEventListener('click', () => stepKiPage(1));

  return { loadCurrent, reset };
}
