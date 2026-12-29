/**
 * The Analyse page: who is looking, which question is asked, and which answer
 * is on screen.
 *
 * The address bar holds the question. Everything that changes it goes through
 * `go`, so a link, Back and a reload all give the same answer. The figures come
 * first; what deserves a look and the reports are fetched after them.
 */

import {
  ApiError,
  getAnalysis,
  getAnalysisChoices,
  getAnalysisDatasetChart,
  listFinancialYears,
  searchBooks,
  type AnalysisAnswer,
  type AnalysisChoices,
  type AnalysisFigures,
  type AnalysisSplit,
  type Chart,
  type Company,
} from '../api';
import {
  addressOf,
  filtersFrom,
  filtersUsed,
  isNarrowed,
  knownOnly,
  NO_FILTERS,
  paramsOf,
  questionFrom,
  type Filters,
} from '../analyse_filters';
import { periodHasBooks, mainValues } from '../analyse_months';
import {
  choiceOf,
  datesOf,
  dayText,
  namesPeriod,
  osloToday,
  rememberedPeriod,
  rememberPeriod,
  yearEarlier,
  yearOf,
} from '../analyse_period';
import { auditorNote } from '../analyse_reports';
import { currentCompany, loadCompanies } from '../company';
import { reportUnexpectedError } from '../clienterrors';
import { el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { companyOrgnrLabel } from '../format';
import { LANG_EVENT, t } from '../i18n';
import { mountKiInputs } from '../kiinput';
import { canInCompany, loadSession, redirectToLogin } from '../session';
import { mountAnswer } from './answer';
import { mountAsk } from './ask';
import { mountAttention } from './attention';
import { mountBreakdown } from './breakdown';
import { browserStorage, errorText, h, linkTo, pressable, type PageContext } from './build';
import { mountDelete } from './delete';
import { mountFilterBar } from './filterbar';
import { mountHelper } from './helpers';
import { mountLines } from './lines';
import { mountOverviewCharts } from './overview_charts';
import { mountReading } from './reading';
import { mountReports } from './reports';
import { mountTalk } from './talk';
import { mountTopics, onlyTopic } from './topics';
import { goesStraightToKi, isForKi, LONGEST_SEARCH } from './who_answers';

/** Changes how the browser's history is written for an answer. */
type Step = 'push' | 'replace' | 'none';

export async function startAnalysePage(): Promise<void> {
  if ((await loadSession()) === null) {
    redirectToLogin();
    return;
  }
  if (!isKiAvailable()) {
    show(el('#an-selfhosted'), true);
    show(el('#an-page'), false);
    return;
  }
  try {
    const companies = await loadCompanies();
    if (companies.length === 0) {
      window.location.href = '/';
      return;
    }
    const company = currentCompany(companies);
    if (company === undefined) return;
    el('#an-orgnr').textContent = companyOrgnrLabel(company.orgnr);
    if (!canInCompany(company, 'ledger:read')) {
      stopWith(t('Du har ikke tilgang til å lese regnskapet.', 'You do not have access to read the books.'));
      return;
    }
    run(company);
  } catch (error: unknown) {
    stopWith(errorText(error, t('Vi fikk ikke hentet analysen. Last siden på nytt.', 'We could not get the analysis. Reload the page.')));
  }
}

function stopWith(message: string): void {
  show(el('#an-page'), false);
  setStatus(el('#an-status'), message);
}

function run(company: Company): void {
  const storage = browserStorage();
  const results = el('#an-results');
  const problem = el('#an-problem');
  const kiOff = el('#an-ki-off');

  const ctx: PageContext = {
    companyId: company.id,
    today: osloToday(),
    canWrite: canInCompany(company, 'ledger:write'),
    canManage: canInCompany(company, 'organization:manage'),
    go: (next) => void load(next, 'push'),
    refresh: () => void load(filters, 'none'),
  };

  let filters: Filters = NO_FILTERS;
  let answer: AnalysisAnswer | null = null;
  let choices: AnalysisChoices | null = null;
  let years: number[] = [];
  let kiOn = false;
  let started = false;
  // Only the latest question is drawn: a slow answer to the one before must not paint over it.
  let asked = 0;

  const ask = mountAsk({
    onAsk: (typed) => void answerTyped(typed),
    onTopic: (id) => ctx.go(onlyTopic(filters, id)),
  });
  const bar = mountFilterBar(ctx);
  const view = mountAnswer(ctx);
  const overviewCharts = mountOverviewCharts();
  const breakdown = mountBreakdown(ctx, fetchSplit, (grouping) => {
    filters = { ...filters, fordel_pa: grouping };
    window.history.replaceState(null, '', addressOf(filters));
  });
  const lines = mountLines(async (count) => (await searchBooks(ctx.companyId, withCount(filters, count))).treff);
  const topics = mountTopics(ctx, loadChoices);
  const attention = mountAttention(ctx);
  const reading = mountReading(ctx, {
    onMore: refreshQuietly,
    onEnd: async () => {
      // The first reading is also what gives the books their categories.
      if (choices?.kategorier.length === 0) void loadChoices().catch(reportUnexpectedError);
      await load(filters, 'none');
      return answer;
    },
  });
  const reports = mountReports(ctx, (report) => {
    void helpers.find((helper) => helper.kind === report.type)?.start(report.periode);
  });
  const helpers = (['dyp', 'revisor'] as const).map((kind) =>
    mountHelper(ctx, kind, {
      onReport: (report) => void reports.arrived(report, kind),
      onShow: (report) => void reports.show(report),
      onSpent: () => void refreshKi(),
    }),
  );
  const kiInputs = mountKiInputs(() => ctx.companyId);
  const talk = mountTalk(company, ask, kiInputs);
  mountDelete(ctx, () => kiOn, () => {
    reading.stop();
    for (const helper of helpers) helper.stop();
    reports.clear();
    void attention.load(filters, true);
  });

  function withCount(asking: Filters, count: number): URLSearchParams {
    const params = paramsOf(asking);
    params.set('antall', String(count));
    return params;
  }

  async function fetchSplit(asking: Filters, side: NonNullable<Filters['side']>, grouping: NonNullable<Filters['fordel_pa']>): Promise<AnalysisSplit> {
    return (await searchBooks(ctx.companyId, withCount({ ...asking, side, fordel_pa: grouping }, 0))).fordeling;
  }

  /** The parameters of a typed question. It starts over: what was chosen before does not follow along. */
  function questionParams(question: string): URLSearchParams {
    const params = new URLSearchParams({ sporsmal: question });
    if (!namesPeriod(question)) {
      if (filters.fra !== null && filters.til !== null) {
        params.set('fra', filters.fra);
        params.set('til', filters.til);
      } else if (filters.allTid === true) {
        params.set('all_tid', 'true');
      }
    }
    return params;
  }

  function kiAnswers(): boolean {
    return kiOn && ctx.canWrite;
  }

  /**
   * What was typed in the top AI box. With KI enabled, prompts go directly to
   * the live AI conversation above the input so charts and follow-up turns
   * appear immediately; with KI off (or read-only access), it falls back to
   * searching the ledger figures below.
   */
  async function answerTyped(typed: string): Promise<void> {
    if (kiAnswers()) {
      if (typed === '' && !talk.hasFiles()) {
        el('#an-question').focus();
        return;
      }
      await talk.ask(typed);
      return;
    }
    const given = { length: typed.length, inConversation: talk.isOpen(), hasFiles: talk.hasFiles() };
    if (goesStraightToKi(given)) {
      ask.say(whyNoKi());
      return;
    }
    if (typed === '') {
      el('#an-question').focus();
      return;
    }
    if (typed.length > LONGEST_SEARCH) {
      ask.say(t('Spørsmålet er for langt til å lete etter. Skriv det kortere.', 'The question is too long to search for. Make it shorter.'));
      return;
    }
    ask.composer.sent();
    await load(filters, 'push', typed, false);
  }

  /** Ask, and put the answer on the page. With `orKi`, a question the figures do not answer goes to the KI. */
  async function load(next: Filters, step: Step, question?: string, orKi = false): Promise<void> {
    const mine = ++asked;
    ctx.today = osloToday();
    filters = next;
    if (step === 'push') reading.again();
    ask.setBusy(true);
    ask.say(null);
    if (question === undefined && step === 'push') ask.composer.set('');
    results.setAttribute('aria-busy', 'true');
    show(problem, false);
    let forKi = false;
    try {
      let found: AnalysisAnswer | null = null;
      if (question !== undefined) {
        found = await searchBooks(ctx.companyId, questionParams(question));
        if (mine !== asked) return;
        forKi = orKi && isForKi(found, ctx.today);
        // The figures on the page stand while the KI answers above them.
        if (forKi) return;
        filters = filtersUsed(found, ctx.today);
      }
      const overview = !isNarrowed(filters);
      const query = overviewQuery(filters);
      const [figures, resultChart, given] = await Promise.all([
        overview ? getAnalysis(ctx.companyId, query) : null,
        overview
          ? getAnalysisDatasetChart(ctx.companyId, 'resultat_per_maned', { ...query, visning: 'linje' }).catch(
              () => null,
            )
          : null,
        found ?? searchBooks(ctx.companyId, paramsOf(filters)),
      ]);
      if (mine !== asked) return;
      const address = addressOf(filters);
      if (step === 'push') window.history.pushState(null, '', address);
      if (step === 'replace') window.history.replaceState(null, '', address);
      rememberPeriod(storage, ctx.companyId, choiceOf(filters, ctx.today));
      draw(given, figures, resultChart);
      if (question !== undefined && step === 'push') bringUpAnswer();
      if (question !== undefined && !overview && orKi) offerKi(question);
      if (question !== undefined && overview) {
        ask.say(
          t(
            'Vi kjente ikke igjen noe å lete etter i spørsmålet, så her er alt i perioden. Prøv med et ord, en leverandør eller et prosjekt.',
            'We did not recognise anything to look for in the question, so here is everything in the period. Try a word, a supplier or a project.',
          ),
        );
      }
      if (question !== undefined && !kiAnswers() && given.forstatt.til_ki) ask.say(whyNoKi());
      if (!overview && given.nokkeltall.forrige !== null && given.maneder.length > 1) void addYearBefore(given, mine);
    } catch (error: unknown) {
      if (mine !== asked) return;
      const known = await withoutUnknown(error);
      if (mine !== asked) return;
      if (known !== null) {
        await load(known, 'replace');
        if (asked !== mine + 1) return;
        ask.say(
          t(
            'Noe i lenken finnes ikke i dette regnskapet, så det er tatt bort.',
            'Something in the link is not in these books, so it was left out.',
          ),
        );
        return;
      }
      drawProblem(error);
    } finally {
      if (mine === asked) {
        ask.setBusy(false);
        results.removeAttribute('aria-busy');
        results.removeAttribute('data-first');
        if (forKi && question !== undefined) void talk.ask(question);
      }
    }
    if (mine === asked && !started) {
      started = true;
      void loadTheRest();
    }
  }

  /** On a phone the answer comes below the box, where nobody sees that it came. */
  function bringUpAnswer(): void {
    if (el('#an-answer').getBoundingClientRect().top < window.innerHeight * 0.8) return;
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    el('#an-asked').scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' });
  }

  /** The question was one for the KI, which cannot be asked here. */
  function whyNoKi(): string {
    return kiOn
      ? t(
          'Dette er et spørsmål for KI-en, og den svarer bare dem som kan føre bilag. Her kan du lete i tallene.',
          'This is a question for the AI, which only answers people who can post vouchers. Here you can search the figures.',
        )
      : t(
          'Dette er et spørsmål for KI-en, og den er av for selskapet. Her kan du lete i tallene.',
          'This is a question for the AI, which is off for this company. Here you can search the figures.',
        );
  }

  /** The figures answered, and the KI can say more about the same thing. */
  function offerKi(question: string): void {
    ask.say(
      t('Svaret under er regnet ut fra bilagene.', 'The answer below is worked out from the vouchers.'),
      pressable(t('La KI-en svare også', 'Let the AI answer too'), 'btn-link', () => void talk.ask(question)),
    );
  }

  /**
   * The same answer again, while more is being read behind it. Nothing dims, and
   * nothing is drawn unless the figures changed or while somebody is using them.
   */
  async function refreshQuietly(): Promise<void> {
    const mine = asked;
    try {
      const given = await searchBooks(ctx.companyId, paramsOf(filters));
      if (mine !== asked || results.contains(document.activeElement)) return;
      if (given.antall_treff === answer?.antall_treff && given.dekning?.ikke_lest.bilag === answer.dekning?.ikke_lest.bilag) return;
      draw(given, null);
      if (given.nokkeltall.forrige !== null && given.maneder.length > 1) void addYearBefore(given, mine);
    } catch (error: unknown) {
      // The answer that is there still stands.
      reportUnexpectedError(error);
    }
  }

  /** The filters these books have, after a search refused one of them. Null when that is not what went wrong. */
  async function withoutUnknown(error: unknown): Promise<Filters | null> {
    if (!(error instanceof ApiError) || error.code !== 'invalid_search') return null;
    try {
      await loadChoices();
    } catch (failed: unknown) {
      reportUnexpectedError(failed);
    }
    if (choices === null) return null;
    const known = knownOnly(filters, choices);
    return addressOf(known) === addressOf(filters) ? null : known;
  }

  function overviewQuery({ fra, til, allTid }: Filters): { fra?: string; til?: string; all_tid?: boolean; sammenlign: boolean } {
    if (fra !== null && til !== null) return { fra, til, sammenlign: true };
    return allTid === true ? { all_tid: true, sammenlign: true } : { sammenlign: true };
  }

  function draw(given: AnalysisAnswer, figures: AnalysisFigures | null, resultChart: Chart | null = null): void {
    answer = given;
    kiOn = given.ki !== null;
    const nothingBooked = figures !== null && figures.bokfort_til === null;
    show(el('#an-empty'), nothingBooked);
    show(el('#an-body'), !nothingBooked);
    show(results, true);
    if (nothingBooked) return;

    const noneInPeriod =
      figures !== null && !figures.diagrammer.slice(0, 2).some((chart) => periodHasBooks(mainValues(chart)));
    show(el('#an-period-empty'), noneInPeriod);
    show(el('#an-answer'), !noneInPeriod);
    bar.draw(filters, given.periode, given.forstatt);
    if (noneInPeriod) {
      drawPeriodEmpty(figures.bokfort_til ?? given.periode.til);
      overviewCharts.draw(null, null);
    } else if (figures !== null) {
      view.drawOverview(figures);
      overviewCharts.draw(figures, resultChart);
    } else {
      view.drawAnswer(given, filters);
      overviewCharts.draw(null, null);
    }
    breakdown.draw({ filters, answer: given, figures });
    lines.draw(given, figures !== null);
    topics.offer(filters);
    ask.drawTopics(choices?.temaer ?? [], filters.tema);
    for (const helper of helpers) helper.setPeriod(filters, years);
    drawKi();
    reading.draw(given, figures);
    if (started) void attention.load(filters);
  }

  function drawPeriodEmpty(last: string): void {
    el('#an-period-empty-text').textContent = t(
      `Det siste bilaget er datert ${dayText(last)}.`,
      `The last voucher is dated ${dayText(last)}.`,
    );
    const year = yearOf(last);
    const dates = year === yearOf(ctx.today) ? datesOf('i-ar', ctx.today) : { fra: `${year}-01-01`, til: `${year}-12-31` };
    el('#an-period-empty-actions').replaceChildren(
      pressable(t(`Se ${year}`, `See ${year}`), 'btn btn-soft', () => ctx.go({ ...NO_FILTERS, ...dates })),
    );
  }

  /** The same question a year earlier, for the quieter columns behind the chart. */
  async function addYearBefore(given: AnalysisAnswer, mine: number): Promise<void> {
    const { fra, til } = given.periode;
    try {
      const before = await searchBooks(
        ctx.companyId,
        withCount({ ...filters, fra: yearEarlier(fra), til: yearEarlier(til) }, 0),
      );
      if (mine === asked) breakdown.setYearBefore(before);
    } catch (error: unknown) {
      // The chart stands without it.
      reportUnexpectedError(error);
    }
  }

  /** The books are drawn only when there is an answer; before that, and after an error, the page says so. */
  function drawProblem(error: unknown): void {
    const stale = error instanceof ApiError && error.code === 'invalid_search';
    problem.replaceChildren(
      h(
        'p',
        {},
        stale
          ? t(
              'Lenken peker på noe som ikke finnes i dette selskapets regnskap.',
              "The link points to something that is not in this company's books.",
            )
          : errorText(error, t('Vi fikk ikke hentet tallene.', 'We could not get the figures.')),
      ),
      stale
        ? pressable(t('Vis alt i stedet', 'Show everything instead'), 'btn btn-soft btn-small', () =>
            ctx.go({ ...NO_FILTERS, fra: filters.fra, til: filters.til, allTid: filters.allTid }),
          )
        : pressable(t('Prøv igjen', 'Try again'), 'btn btn-soft btn-small', () => void load(filters, 'none')),
    );
    show(problem, true);
    if (answer === null || stale) show(results, false);
    bar.draw(filters, null, stale ? null : (answer?.forstatt ?? null));
  }

  // --- KI: what is being read, and what is off -----------------------------------------

  function drawKi(): void {
    show(kiOff, !kiOn);
    kiOff.replaceChildren(
      t('KI er av for dette selskapet. Søk, tall og kontroller virker som vanlig. ', 'AI is off for this company. Search, figures and checks work as usual. '),
      ...(ctx.canManage ? [linkTo('/organisasjon/#ki', t('Slå på KI', 'Turn on AI'))] : []),
    );
    show(el('#an-no-write'), kiOn && !ctx.canWrite);
    ask.setKi(kiAnswers());
    for (const helper of helpers) helper.setKi(kiOn, kiInputs);
    reports.setKi(kiOn);
  }

  async function refreshKi(): Promise<void> {
    try {
      await kiInputs.refresh();
      attention.setKiStatus(kiInputs.status());
    } finally {
      drawKi();
    }
  }

  // --- What the figures do not wait for ------------------------------------------------

  async function loadChoices(): Promise<void> {
    choices = await getAnalysisChoices(ctx.companyId);
    bar.setChoices(choices);
    breakdown.setChoices(choices);
    topics.draw(choices.temaer);
    ask.drawTopics(choices.temaer, filters.tema);
  }

  async function loadTheRest(): Promise<void> {
    const books = Promise.all([
      loadChoices(),
      listFinancialYears(ctx.companyId).then((found) => {
        years = found.map((year) => year.year);
        bar.setYears(years);
        for (const helper of helpers) helper.setPeriod(filters, years);
      }),
    ]).catch(reportUnexpectedError);
    const reportsReady = reports.load().then((running) => {
      for (const one of running) helpers.find((helper) => helper.kind === one.type)?.follow(one);
    });
    await refreshKi().catch(reportUnexpectedError);
    await Promise.all([books, reportsReady, attention.load(filters)]);
  }

  // --- Start, Back and language --------------------------------------------------------

  /** The question in the address. A bare address is the period last looked at. */
  function fromAddress(first: boolean): void {
    const { search } = window.location;
    const question = questionFrom(search);
    filters = filtersFrom(search, osloToday());
    if (search === '' && first) filters = { ...NO_FILTERS, ...datesOf(rememberedPeriod(storage, ctx.companyId), ctx.today) };
    ask.composer.set(question ?? '');
    reading.again();
    void load(filters, first ? 'replace' : question === null ? 'none' : 'replace', question ?? undefined);
  }

  window.addEventListener('popstate', () => fromAddress(false));
  document.addEventListener(LANG_EVENT, () => {
    drawNotes();
    void loadChoices().catch(reportUnexpectedError);
    void load(filters, 'none');
    void attention.load(filters, true);
    void reports.load();
  });
  drawNotes();
  fromAddress(true);
}

function drawNotes(): void {
  for (const note of document.querySelectorAll('[data-auditor-note]')) note.textContent = auditorNote();
}
