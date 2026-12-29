/**
 * Which step /skattemelding/ offers, and how it reads what Skatteetaten said.
 *
 * The page is the last look before a filing, so a «Send inn» offered for a
 * check the books have moved past, or a finding with nowhere to go, are the
 * failures worth a test.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  WrongCompanyError,
  downloadSkattemeldingDocument,
  type SkattemeldingFiling,
  type SkattemeldingPost,
  type SkattemeldingValidationJob,
} from './api';
import {
  autoPreValidateAnswer,
  canValidateWithoutIdPorten,
  checkableFrom,
  createSkattemeldingAsyncJobPoller,
  fixLink,
  formatWholeKronerLabel,
  isFiled,
  isTerminalSkattemeldingPollError,
  needsPersonalHandoff,
  nextStep,
  parseKommunenummer,
  parseOwnerShare,
  parseResumedEnkErrand,
  parseSkattemeldingDecimalInput,
  payoutKroner,
  payoutSuggestion,
  pickJumpYear,
  postGroups,
  sendable,
  skattemeldingAnswerToAutoPoll,
  skattemeldingDocumentFilename,
  splitAvvik,
  yearFromHash,
} from './skattemelding';
import { clearActiveCompany, setActiveCompany } from './tenant';

function filing(overrides: Partial<SkattemeldingFiling>): SkattemeldingFiling {
  return {
    id: 1,
    company_id: 7,
    year: 2025,
    status: 'validert',
    validation_status: 'validertOK',
    validated_at: '2026-03-01T10:00:00Z',
    aarsresultat: '7020.00',
    skattemessig_resultat: '9000.00',
    beregnet_skatt: '1980',
    has_auditor: false,
    ytelser_til_aksjonaerer: false,
    findings: [],
    avvik: [],
    veiledninger: [],
    reasons: [],
    matches_books: true,
    altinn_instance_id: null,
    viewer_url: null,
    submitted_at: null,
    submitted_by_name: null,
    outcome: null,
    outcome_text: null,
    feedback_received_at: null,
    error: null,
    documents: [],
    ...overrides,
  };
}

function post(category: string, code: string): SkattemeldingPost {
  return { category, code, name: code, amount: '1.00', subtracted: false, accounts: [code] };
}

describe('nextStep', () => {
  const ready = {
    is_over: true,
    blocked: false,
    submission_available: true,
    er_enk: false,
    systembruker_approved: false,
  };
  const loggedIn = { available: true, logged_in: true };

  it('offers the check whenever the year is ready and submission is configured', () => {
    expect(nextStep(ready, loggedIn, true)).toBe('check');
    // Not logged in yet still offers check: pressing the button goes through ID-porten and resumes.
    expect(nextStep(ready, { available: true, logged_in: false }, true)).toBe('check');
    // Approved AS systembruker allows validation even if ID-porten is unavailable.
    expect(
      nextStep({ ...ready, systembruker_approved: true }, { available: false, logged_in: false }, true),
    ).toBe('check');
  });

  it('says why when it is not', () => {
    expect(nextStep({ ...ready, is_over: false }, loggedIn, true)).toBe('not_over');
    expect(nextStep({ ...ready, blocked: true }, loggedIn, true)).toBe('blocked');
    expect(nextStep(ready, loggedIn, false)).toBe('read_only');
    expect(nextStep({ ...ready, submission_available: false }, loggedIn, true)).toBe('not_configured');
    expect(nextStep(ready, { available: false, logged_in: false }, true)).toBe('not_configured');
    // ENK cannot use systembruker even if the flag is set.
    expect(
      nextStep(
        { ...ready, er_enk: true, systembruker_approved: true },
        { available: false, logged_in: false },
        true,
      ),
    ).toBe('not_configured');
  });

  it('puts a running year before everything else', () => {
    expect(nextStep({ is_over: false, blocked: true, submission_available: false }, loggedIn, false)).toBe(
      'not_over',
    );
  });
});

describe('canValidateWithoutIdPorten and autoPreValidateAnswer', () => {
  const baseYear = {
    er_enk: false,
    systembruker_approved: true,
    submission_available: true,
    is_over: true,
    blocked: false,
    forhaandsfastsetting: false,
    revisor_unknown: false,
    filings: [] as SkattemeldingFiling[],
  };

  it('enables passwordless validation only for AS with approved systembruker', () => {
    expect(canValidateWithoutIdPorten({ er_enk: false, systembruker_approved: true })).toBe(true);
    expect(canValidateWithoutIdPorten({ er_enk: false, systembruker_approved: false })).toBe(false);
    expect(canValidateWithoutIdPorten({ er_enk: true, systembruker_approved: true })).toBe(false);
  });

  it('never guesses ytelser_til_aksjonaerer when unknown', () => {
    expect(autoPreValidateAnswer(baseYear, true, null)).toBeNull();
  });

  it('returns the chosen ytelser answer or reuses a prior filing answer for stale books', () => {
    expect(autoPreValidateAnswer(baseYear, true, false)).toBe(false);
    expect(autoPreValidateAnswer(baseYear, true, true)).toBe(true);
    expect(
      autoPreValidateAnswer(
        { ...baseYear, filings: [filing({ matches_books: false, ytelser_til_aksjonaerer: true })] },
        true,
        null,
      ),
    ).toBe(true);
  });

  it('skips when already filed, up-to-date, blocked, read-only, ENK, or dissolved', () => {
    expect(autoPreValidateAnswer(baseYear, false, false)).toBeNull();
    expect(autoPreValidateAnswer({ ...baseYear, er_enk: true }, true, false)).toBeNull();
    expect(autoPreValidateAnswer({ ...baseYear, systembruker_approved: false }, true, false)).toBeNull();
    expect(autoPreValidateAnswer({ ...baseYear, blocked: true }, true, false)).toBeNull();
    expect(autoPreValidateAnswer({ ...baseYear, is_over: false }, true, false)).toBeNull();
    expect(autoPreValidateAnswer({ ...baseYear, forhaandsfastsetting: true }, true, false)).toBeNull();
    expect(autoPreValidateAnswer({ ...baseYear, revisor_unknown: true }, true, false)).toBeNull();
    expect(
      autoPreValidateAnswer({ ...baseYear, filings: [filing({ status: 'sendt' })] }, true, false),
    ).toBeNull();
    expect(
      autoPreValidateAnswer({ ...baseYear, filings: [filing({ status: 'hos_revisor' })] }, true, false),
    ).toBeNull();
    expect(
      autoPreValidateAnswer({ ...baseYear, filings: [filing({ status: 'mottatt' })] }, true, false),
    ).toBeNull();
    // Up-to-date validert or avvist for the same ytelser answer does not re-trigger.
    expect(
      autoPreValidateAnswer(
        { ...baseYear, filings: [filing({ status: 'validert', matches_books: true, ytelser_til_aksjonaerer: false })] },
        true,
        false,
      ),
    ).toBeNull();
    expect(
      autoPreValidateAnswer(
        { ...baseYear, filings: [filing({ status: 'avvist', matches_books: true, ytelser_til_aksjonaerer: false })] },
        true,
        false,
      ),
    ).toBeNull();
    // Switching ytelser to a different answer DOES trigger pre-validation.
    expect(
      autoPreValidateAnswer(
        { ...baseYear, filings: [filing({ status: 'validert', matches_books: true, ytelser_til_aksjonaerer: false })] },
        true,
        true,
      ),
    ).toBe(true);
  });
});

describe('skattemeldingAnswerToAutoPoll', () => {
  it('polls only when latest filing is sendt and user is logged in with write access', () => {
    const sent = filing({ id: 5, status: 'sendt' });
    const revisor = filing({ id: 6, status: 'hos_revisor' });
    const done = filing({ id: 7, status: 'mottatt' });
    expect(skattemeldingAnswerToAutoPoll([sent], true, true)).toEqual(sent);
    expect(skattemeldingAnswerToAutoPoll([sent], false, true)).toBeNull();
    expect(skattemeldingAnswerToAutoPoll([sent], true, false)).toBeNull();
    expect(skattemeldingAnswerToAutoPoll([revisor], true, true)).toBeNull();
    expect(skattemeldingAnswerToAutoPoll([done, sent], true, true)).toBeNull();
  });
});

describe('sendable', () => {
  it('offers the newest check while the books still say the same', () => {
    expect(sendable([filing({ id: 2 }), filing({ id: 1 })])?.id).toBe(2);
  });

  it('never a check the books have moved past', () => {
    expect(sendable([filing({ matches_books: false })])).toBeNull();
    expect(sendable([filing({ matches_books: null })])).toBeNull();
  });

  it('never one Skatteetaten refused, nor one already sent', () => {
    expect(sendable([filing({ status: 'avvist' })])).toBeNull();
    expect(sendable([filing({ status: 'sendt' })])).toBeNull();
    // An older check is history, even when the newest cannot be sent.
    expect(sendable([filing({ id: 2, status: 'avvist' }), filing({ id: 1 })])).toBeNull();
    expect(sendable([])).toBeNull();
  });
});

describe('isFiled', () => {
  it('counts a filing waiting for the revisor as sent', () => {
    expect(isFiled('hos_revisor')).toBe(true);
    expect(isFiled('mottatt')).toBe(true);
    expect(isFiled('validert')).toBe(false);
    expect(isFiled('feilet')).toBe(false);
  });
});

describe('fixLink', () => {
  it('sends each finding to the page that puts it right', () => {
    expect(fixLink('aret_er_apent')?.href).toBe('/arsavslutning/');
    expect(fixLink('konto_uten_post')?.href).toBe('/kontoplan/');
    expect(fixLink('revisor_ukjent')?.href).toBe('/organisasjon/#selskap');
    expect(fixLink('avskrivning_ikke_fort')?.href).toBe('/anlegg/');
  });

  it('gives a merknad nothing to click', () => {
    expect(fixLink('formue_fra_regnskapet')).toBeNull();
  });
});

describe('postGroups', () => {
  it('follows the form, merging the sections that share a heading', () => {
    const groups = postGroups([
      post('kortsiktigGjeld', '2500'),
      post('annenDriftskostnad', '6300'),
      post('salgsinntekt', '3000'),
      post('varekostnad', '4005'),
      post('balanseverdiForOmloepsmiddel', '1920'),
    ]);
    expect(groups.map((group) => [group.title, group.result, group.posts.map((p) => p.code)])).toEqual([
      ['Driftsinntekter', true, ['3000']],
      ['Driftskostnader', true, ['4005', '6300']],
      ['Omløpsmidler', false, ['1920']],
      ['Kortsiktig gjeld', false, ['2500']],
    ]);
  });
});

describe('splitAvvik', () => {
  it('counts what Skatteetaten filled in and shows the rest', () => {
    const avvik = [
      { stage: 'avvikEtterBeregning', type: 'manglerNaeringsopplysninger', path: null, received: null, computed: '1' },
      { stage: 'avvikEtterBeregning', type: 'manglerSkattemelding', path: null, received: null, computed: '2' },
      { stage: 'avvikVedValidering', type: 'avvikNaeringsopplysninger', path: '/x', received: '1', computed: '2' },
    ];
    const split = splitAvvik(avvik);
    expect(split.derived).toBe(2);
    expect(split.other.map((item) => item.type)).toEqual(['avvikNaeringsopplysninger']);
  });
});

describe('yearFromHash', () => {
  it('reads a bounded year and nothing else', () => {
    expect(yearFromHash('#2025')).toBe(2025);
    expect(yearFromHash('')).toBeNull();
    expect(yearFromHash('#2025-3')).toBeNull();
    expect(yearFromHash('#0000')).toBeNull();
    expect(yearFromHash('#9999')).toBeNull();
  });
});

describe('payoutSuggestion', () => {
  it('shows the books’ figure in whole kroner', () => {
    expect(payoutSuggestion('29500.00')).toBe('29500');
    expect(payoutSuggestion('0.00')).toBe('0');
  });

  it('rounds half up, on the string', () => {
    expect(payoutSuggestion('29500.50')).toBe('29501');
    expect(payoutSuggestion('29500.49')).toBe('29500');
    expect(payoutSuggestion('99999999999999999.5')).toBe('100000000000000000');
  });

  it('suggests nothing it cannot read, normalizes -0.00 to 0, and rejects negative figures', () => {
    expect(payoutSuggestion(null)).toBe('');
    expect(payoutSuggestion('-0.00')).toBe('0');
    expect(payoutSuggestion('-5.00')).toBe('');
    expect(payoutSuggestion('tjue')).toBe('');
  });
});

describe('payoutKroner', () => {
  it('reads whole kroner as written', () => {
    expect(payoutKroner('29500')).toBe(29500);
    expect(payoutKroner('29 500')).toBe(29500);
    expect(payoutKroner('29 500,00')).toBe(29500);
    expect(payoutKroner('0')).toBe(0);
  });

  it('refuses øre and anything else rather than guessing', () => {
    expect(payoutKroner('29500,50')).toBeNull();
    expect(payoutKroner('')).toBeNull();
    expect(payoutKroner('-100')).toBeNull();
    expect(payoutKroner('ca. 30 000')).toBeNull();
  });
});

describe('checkableFrom', () => {
  it('is the day after the last day and returns malformed dates safely without throwing', () => {
    expect(checkableFrom('2026-07-21')).toBe('2026-07-22');
    expect(checkableFrom('2026-12-31')).toBe('2027-01-01');
    expect(checkableFrom('2028-02-28')).toBe('2028-02-29');
    expect(checkableFrom('2026-xx-01')).toBe('2026-xx-01');
    expect(checkableFrom('2026-02-31')).toBe('2026-02-31');
  });
});

describe('ENK helpers', () => {
  it('validates 4-digit kommunenummer or blank', () => {
    expect(parseKommunenummer('')).toBe('');
    expect(parseKommunenummer(' 0301 ')).toBe('0301');
    expect(parseKommunenummer('301')).toBeNull();
    expect(parseKommunenummer('Oslo')).toBeNull();
  });

  it('parses owner share percentage without floats', () => {
    expect(parseOwnerShare('100')).toBe('100');
    expect(parseOwnerShare('100,00 %')).toBe('100.00');
    expect(parseOwnerShare('50,5')).toBe('50.5');
    expect(parseOwnerShare('0')).toBe('0');
    expect(parseOwnerShare('100.01')).toBeNull();
    expect(parseOwnerShare('-10')).toBeNull();
    expect(parseOwnerShare('abc')).toBeNull();
  });

  it('detects when a filed ENK return awaits personal completion on skatteetaten.no', () => {
    expect(
      needsPersonalHandoff({
        status: 'mottatt',
        innsendingstype: 'ikkeKomplett',
        skatteetaten_portal_url: 'https://skatt.skatteetaten.no/web/skattemeldingen/2025',
      }),
    ).toBe(true);
    expect(
      needsPersonalHandoff({
        status: 'sendt',
        innsendingstype: 'ikkeKomplett',
        skatteetaten_portal_url: 'https://skatt.skatteetaten.no/web/skattemeldingen/2025',
      }),
    ).toBe(true);
    expect(
      needsPersonalHandoff({
        status: 'validert',
        innsendingstype: 'ikkeKomplett',
        skatteetaten_portal_url: 'https://skatt.skatteetaten.no/web/skattemeldingen/2025',
      }),
    ).toBe(false);
    expect(
      needsPersonalHandoff({
        status: 'mottatt',
        innsendingstype: 'komplett',
        skatteetaten_portal_url: 'https://skatt.skatteetaten.no/web/skattemeldingen/2025',
      }),
    ).toBe(false);
  });

  it('validates resumed ENK errand data fail-closed', () => {
    expect(
      parseResumedEnkErrand({
        naeringstype: 'jordbruk',
        innsendingstype: 'ikkeKomplett',
        antall_maaneder: 12,
        andel_innehaver: '100',
        kommunenummer: '3403',
        naeringsbeskrivelse: 'Melk',
        revisor: false,
      }),
    ).toEqual({
      naeringstype: 'jordbruk',
      innsendingstype: 'ikkeKomplett',
      antall_maaneder: 12,
      andel_innehaver: '100',
      kommunenummer: '3403',
      naeringsbeskrivelse: 'Melk',
      revisor: false,
    });
    expect(parseResumedEnkErrand({ naeringstype: '' })).toBeNull();
    expect(parseResumedEnkErrand({ naeringstype: 'jordbruk', antall_maaneder: 13 })).toBeNull();
    expect(parseResumedEnkErrand({ naeringstype: 'jordbruk', andel_innehaver: '101' })).toBeNull();
    expect(parseResumedEnkErrand({ naeringstype: 'jordbruk', kommunenummer: '12' })).toBeNull();
  });
});

describe('prior decimal parsing, jump year, and bounded async validation poller', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('normalizes -0 and validates prior decimal inputs without floats', () => {
    expect(parseSkattemeldingDecimalInput('')).toBeNull();
    expect(parseSkattemeldingDecimalInput('-0,00')).toBe('0');
    expect(parseSkattemeldingDecimalInput('42 500,50')).toBe('42500.50');
    expect(parseSkattemeldingDecimalInput('abc')).toBeUndefined();
    expect(pickJumpYear(2024, [2025, 2026], 2026)).toBe(2025);
    expect(pickJumpYear(2027, [2024, 2025], 2026)).toBe(2025);
  });

  it('stops polling after maxPolls while keeping manual retry available', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('window', globalThis);
    const job: SkattemeldingValidationJob = {
      company_id: 7,
      year: 2025,
      job_id: 'job-1',
      status: 'running',
      payload_bytes: 12_000_000,
      poll_url: '/poll',
      filing: null,
      error: null,
    };
    const pollJob = vi.fn().mockResolvedValue(job);
    const onStopped = vi.fn();
    const onRunning = vi.fn();

    const poller = createSkattemeldingAsyncJobPoller({
      mayWrite: () => true,
      getCompanyId: () => 7,
      getActiveYear: () => 2025,
      pollJob,
      onBusyChange: () => {},
      onRunning,
      onCompleted: () => {},
      onFailed: () => {},
      onError: () => {},
      onStopped,
      baseIntervalMs: 1000,
      maxPolls: 2,
    });

    poller.start(job);
    await vi.advanceTimersByTimeAsync(1000);
    await vi.advanceTimersByTimeAsync(1000);
    await vi.advanceTimersByTimeAsync(1000);
    expect(pollJob).toHaveBeenCalledTimes(2);
    expect(onStopped).toHaveBeenCalledTimes(1);
    expect(poller.isActive()).toBe(true);

    // No further automatic polls run once capped.
    await vi.advanceTimersByTimeAsync(10_000);
    expect(pollJob).toHaveBeenCalledTimes(2);

    // Manual triggerNow resets the budget and polls once more.
    poller.triggerNow();
    await vi.advanceTimersByTimeAsync(0);
    expect(pollJob).toHaveBeenCalledTimes(3);
    poller.destroy();
  });

  it('stops immediately on terminal errors and ignores stale responses after year switch', async () => {
    expect(isTerminalSkattemeldingPollError(new WrongCompanyError('wrong', 1, 2))).toBe(true);
    expect(isTerminalSkattemeldingPollError(new ApiError(403, 'forbidden', null))).toBe(true);
    expect(isTerminalSkattemeldingPollError(new ApiError(404, 'not found', null))).toBe(true);
    expect(isTerminalSkattemeldingPollError(new ApiError(503, 'retry', null))).toBe(false);

    vi.useFakeTimers();
    vi.stubGlobal('window', globalThis);
    let activeYear = 2025;
    let resolvePoll!: (v: SkattemeldingValidationJob) => void;
    const pollJob = vi.fn(
      () =>
        new Promise<SkattemeldingValidationJob>((resolve) => {
          resolvePoll = resolve;
        }),
    );
    const onCompleted = vi.fn();

    const poller = createSkattemeldingAsyncJobPoller({
      mayWrite: () => true,
      getCompanyId: () => 7,
      getActiveYear: () => activeYear,
      pollJob,
      onBusyChange: () => {},
      onRunning: () => {},
      onCompleted,
      onFailed: () => {},
      onError: () => {},
      onStopped: () => {},
      baseIntervalMs: 500,
    });

    poller.start({ year: 2025, job_id: 'job-stale' });
    await vi.advanceTimersByTimeAsync(500);
    expect(pollJob).toHaveBeenCalledTimes(1);

    // User switches to 2026 while 2025 poll is still in flight.
    activeYear = 2026;
    poller.stop();
    resolvePoll({
      company_id: 7,
      year: 2025,
      job_id: 'job-stale',
      status: 'completed',
      payload_bytes: 12_000_000,
      poll_url: '/poll',
      filing: null,
      error: null,
    });
    await Promise.resolve();
    expect(onCompleted).not.toHaveBeenCalled();
    poller.destroy();
  });

  it('stops immediately on terminal 403 error without retrying', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('window', globalThis);
    const pollJob = vi.fn().mockRejectedValue(new ApiError(403, 'Ingen tilgang', null));
    const onError = vi.fn();
    const poller = createSkattemeldingAsyncJobPoller({
      mayWrite: () => true,
      getCompanyId: () => 7,
      getActiveYear: () => 2025,
      pollJob,
      onBusyChange: () => {},
      onRunning: () => {},
      onCompleted: () => {},
      onFailed: () => {},
      onError,
      onStopped: () => {},
      baseIntervalMs: 500,
    });

    poller.start({ year: 2025, job_id: 'job-403' });
    await vi.advanceTimersByTimeAsync(500);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(pollJob).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(poller.isActive()).toBe(false);
    poller.destroy();
  });

  it('does not let a superseded poll clear busy state for a newer poll', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('window', globalThis);
    let resolveFirst!: (v: SkattemeldingValidationJob) => void;
    let resolveSecond!: (v: SkattemeldingValidationJob) => void;
    const pollJob = vi
      .fn()
      .mockImplementationOnce(
        () => new Promise<SkattemeldingValidationJob>((resolve) => { resolveFirst = resolve; }),
      )
      .mockImplementationOnce(
        () => new Promise<SkattemeldingValidationJob>((resolve) => { resolveSecond = resolve; }),
      );
    const busyEvents: boolean[] = [];

    const poller = createSkattemeldingAsyncJobPoller({
      mayWrite: () => true,
      getCompanyId: () => 7,
      getActiveYear: () => 2025,
      pollJob,
      onBusyChange: (busy) => busyEvents.push(busy),
      onRunning: () => {},
      onCompleted: () => {},
      onFailed: () => {},
      onError: () => {},
      onStopped: () => {},
      baseIntervalMs: 500,
    });

    const job: SkattemeldingValidationJob = {
      company_id: 7,
      year: 2025,
      job_id: 'job-race',
      status: 'running',
      payload_bytes: 12_000_000,
      poll_url: '/poll',
      filing: null,
      error: null,
    };

    poller.start(job);
    await vi.advanceTimersByTimeAsync(500);
    // Manual retry supersedes the first slow poll.
    poller.triggerNow();
    await Promise.resolve();
    const eventsBeforeFirstResolves = busyEvents.length;

    // First slow poll resolves while second is still running: must not emit busy=false.
    resolveFirst(job);
    await Promise.resolve();
    await Promise.resolve();
    expect(busyEvents.length).toBe(eventsBeforeFirstResolves);

    // Second poll finishes: now busy=false is emitted.
    resolveSecond(job);
    await Promise.resolve();
    await Promise.resolve();
    expect(busyEvents[busyEvents.length - 1]).toBe(false);
    poller.destroy();
  });
});

describe('skattemelding safe blob downloads and whole-krone formatting', () => {
  afterEach(() => {
    clearActiveCompany();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('formats whole kroner cleanly in both Norwegian and English without trailing decimals', () => {
    expect(formatWholeKronerLabel(125000)).not.toMatch(/[.,]00/);
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (key: string) => (key === 'myntos.lang' ? 'en' : null),
      },
    });
    expect(formatWholeKronerLabel(125000)).toBe('NOK\u00a0125,000');
  });

  it('sanitizes filing document download filenames and builds safe fallbacks', () => {
    expect(
      skattemeldingDocumentFilename(
        { id: 7, orgnr: '938193045' },
        { id: 42, year: 2025 },
        'naeringsspesifikasjon',
      ),
    ).toBe('naeringsspesifikasjon-938193045-2025-42.xml');
    expect(
      skattemeldingDocumentFilename(
        { id: 7, orgnr: null },
        { id: 42, year: 2025 },
        'tilbakemelding',
        '../../svar\r\n.xml',
      ),
    ).toBe('_.._svar.xml');
  });

  it('blocks invalid IDs, enforces active-company wall, and neutralizes XML MIME via requestBlob', async () => {
    setActiveCompany({ id: 7, name: 'Test AS', verified: true } as Parameters<
      typeof setActiveCompany
    >[0]);
    const fetchMock = vi.fn(
      async () =>
        new Response('<skattemelding/>', {
          status: 200,
          headers: { 'Content-Type': 'application/xml; charset=utf-8' },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await expect(downloadSkattemeldingDocument(7, 0, 'skattemelding')).rejects.toBeInstanceOf(ApiError);
    await expect(downloadSkattemeldingDocument(99, 5, 'skattemelding')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    expect(fetchMock).not.toHaveBeenCalled();

    const blob = await downloadSkattemeldingDocument(7, 5, 'naeringsspesifikasjon');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(blob.type).toBe('application/octet-stream');
  });
});
