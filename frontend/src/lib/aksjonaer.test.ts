import { describe, expect, it, vi } from 'vitest';

import {
  RF1086_RESOURCE,
  addMoneyOre,
  allocateProportionalMoney,
  allocateSharesEvenly,
  computeExactLineAmount,
  confirmSentence,
  equalMoneyStrings,
  establishedYearFrom,
  eventTypeLabel,
  filingStatusLabel,
  formatOreDecimal,
  formatOwnershipPercent,
  formatParValue,
  initialSelectedSystemUserResources,
  isSupportedOrgForm,
  isSystemUserPending,
  needsRegisterRefresh,
  nextAutoFetchStep,
  recommendedSystemUserResources,
  registerClassPrefill,
  registerPrefillFacts,
  registerStiftelsePrefill,
  remainingOpeningShares,
  resolveSelectedResources,
  resolveSystemUserCheck,
  rf1086OnlyResources,
  shareholderIdentifier,
  skatteetatenPrefillState,
  submissionStep,
  systemUserSentence,
  unmatchedBookedDividends,
  unmatchedRoleCandidates,
} from './aksjonaer';
import {
  createBlobDownloadManager,
  scrubAllAksjonaerPii,
  scrubEventFormPii,
  scrubEventLinesPii,
  scrubHolderFormPii,
} from './aksjonaer_page/pii_hygiene';
import { rf1086SubmitOutcome } from './aksjonaer_page/render_submission';
import type { RegisterPrefill, SystemUserStatus } from './api';

describe('shareholderIdentifier', () => {
  it('shows masked fnr for persons and spaced orgnr for companies', () => {
    expect(
      shareholderIdentifier({
        kind: 'person',
        national_id_masked: '268293 *****',
        orgnr: null,
        foreign_id: null,
        country_code: 'NO',
      }),
    ).toBe('268293 *****');

    expect(
      shareholderIdentifier({
        kind: 'selskap',
        national_id_masked: null,
        orgnr: '910000012',
        foreign_id: null,
        country_code: 'NO',
      }),
    ).toBe('910 000 012');

    expect(
      shareholderIdentifier({
        kind: 'utenlandsk',
        national_id_masked: null,
        orgnr: null,
        foreign_id: 'UTL123456789',
        country_code: 'SE',
      }),
    ).toBe('UTL123456789 (SE)');
  });
});

describe('submissionStep', () => {
  it('gates read-only, blocking findings, configuration, and Altinn systembruker in order', () => {
    expect(
      submissionStep(
        { blocked: false, submission_available: true, systembruker_approved: true },
        false,
      ),
    ).toBe('read_only');
    expect(
      submissionStep(
        { blocked: true, submission_available: true, systembruker_approved: true },
        true,
      ),
    ).toBe('blocked');
    expect(
      submissionStep(
        { blocked: false, submission_available: false, systembruker_approved: false },
        true,
      ),
    ).toBe('not_configured');
    expect(
      submissionStep(
        { blocked: false, submission_available: true, systembruker_approved: false },
        true,
      ),
    ).toBe('needs_systembruker');
    expect(
      submissionStep(
        { blocked: false, submission_available: true, systembruker_approved: true },
        true,
      ),
    ).toBe('ready');
  });
});

describe('confirmSentence and labels', () => {
  it('names company, orgnr, year, share class, and underskjema count', () => {
    const text = confirmSentence({
      companyName: 'Fjord Tech AS',
      orgnr: '910000004',
      year: 2026,
      shareClassName: 'Ordinære aksjer',
      shareholderCount: 2,
    });
    expect(text).toContain('Fjord Tech AS');
    expect(text).toContain('910000004');
    expect(text).toContain('2026');
    expect(text).toContain('2 underskjemaer');
  });

  it('uses singular for one shareholder', () => {
    expect(
      confirmSentence({
        companyName: 'Solo AS',
        orgnr: '910000004',
        year: 2026,
        shareClassName: 'Ordinære aksjer',
        shareholderCount: 1,
      }),
    ).toContain('1 underskjema)');
  });

  it('provides bokmål labels for event types and filing statuses', () => {
    expect(eventTypeLabel('nyemisjon')).toBe('Nyemisjon');
    expect(filingStatusLabel('bekreftet')).toContain('Bekreftet');
  });
});

describe('systemUserSentence', () => {
  const base: SystemUserStatus = {
    company_id: 1,
    available: true,
    approved: false,
    system_id: '938193045_myntos',
    system_user: null,
    resource_labels: {
      'ske-innrapportering-aksjonaerregisteroppgave': 'Aksjonærregisteroppgaven (RF-1086)',
      'app_brg_aarsregnskap-vanlig-202406': 'Årsregnskap til Regnskapsregisteret (RR-0002)',
      'ske-innrapportering-betalinger-selvstendig-naeringsdrivende':
        'Betalinger til selvstendig næringsdrivende (RF-1321)',
    },
    default_resources: [
      'ske-innrapportering-aksjonaerregisteroppgave',
      'app_brg_aarsregnskap-vanlig-202406',
    ],
    company_verified: true,
  };

  it('describes unconfigured, unverified, verified, pending, and approved states', () => {
    expect(systemUserSentence({ ...base, available: false })).toContain('ikke satt opp');
    expect(systemUserSentence(base)).toContain('godkjent systembruker i Altinn');
    expect(systemUserSentence(base, { companyVerified: false })).toBe(
      'For å sende aksjonærregisteroppgaven (RF-1086) og andre oppgaver direkte fra Myntos trenger selskapet en godkjent systembruker i Altinn. Godkjenningen i Altinn bekrefter samtidig selskapet i Myntos, uten separat ID-porten-samtykke.',
    );
    expect(
      systemUserSentence({
        ...base,
        system_user: {
          id: 1,
          system_id: '938193045_myntos',
          status: 'new',
          approved: false,
          resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
          access_packages: [],
          confirm_url: 'https://am.ui.tt02.altinn.no/...',
          requested_at: '2026-11-27T12:00:00Z',
          checked_at: null,
          approved_at: null,
        },
      }),
    ).toContain('ventende forespørsel');
    expect(
      systemUserSentence({
        ...base,
        approved: true,
        system_user: {
          id: 1,
          system_id: '938193045_myntos',
          status: 'accepted',
          approved: true,
          resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
          access_packages: [],
          confirm_url: null,
          requested_at: '2026-11-27T12:00:00Z',
          checked_at: '2026-11-27T12:05:00Z',
          approved_at: '2026-11-27T12:05:00Z',
        },
      }),
    ).toContain('Aksjonærregisteroppgaven (RF-1086)');
  });

  it('computes initial, preset, and normalized resource selections cleanly', () => {
    expect(recommendedSystemUserResources(base)).toEqual([
      RF1086_RESOURCE,
      'app_brg_aarsregnskap-vanlig-202406',
    ]);
    expect(initialSelectedSystemUserResources(base)).toEqual([
      RF1086_RESOURCE,
      'app_brg_aarsregnskap-vanlig-202406',
    ]);
    expect(
      initialSelectedSystemUserResources({
        ...base,
        approved: true,
        system_user: {
          id: 1,
          system_id: '938193045_myntos',
          status: 'accepted',
          approved: true,
          resources: [RF1086_RESOURCE],
          access_packages: [],
          confirm_url: null,
          requested_at: '2026-11-27T12:00:00Z',
          checked_at: '2026-11-27T12:05:00Z',
          approved_at: '2026-11-27T12:05:00Z',
        },
      }),
    ).toEqual([RF1086_RESOURCE]);
    expect(rf1086OnlyResources(base)).toEqual([RF1086_RESOURCE]);
    expect(resolveSelectedResources([], base)).toBeNull();
    // Exact default set omits the override.
    expect(
      resolveSelectedResources(['app_brg_aarsregnskap-vanlig-202406', RF1086_RESOURCE], base),
    ).toBeUndefined();
    // Subset returns ordered list.
    expect(resolveSelectedResources([RF1086_RESOURCE], base)).toEqual([RF1086_RESOURCE]);
    // Expanded set including non-default resource preserves resource_labels order.
    expect(
      resolveSelectedResources(
        ['ske-innrapportering-betalinger-selvstendig-naeringsdrivende', RF1086_RESOURCE],
        base,
      ),
    ).toEqual([RF1086_RESOURCE, 'ske-innrapportering-betalinger-selvstendig-naeringsdrivende']);
  });
});

describe('isSystemUserPending and resolveSystemUserCheck', () => {
  const pending: SystemUserStatus = {
    company_id: 1,
    available: true,
    approved: false,
    system_id: '938193045_myntos',
    system_user: {
      id: 7,
      system_id: '938193045_myntos',
      status: 'new',
      approved: false,
      resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
      access_packages: [],
      confirm_url: 'https://am.ui.altinn.no/accessmanagement/ui/systemuser/request?id=abc',
      requested_at: '2026-11-28T23:00:00Z',
      checked_at: '2026-11-28T23:00:00Z',
      approved_at: null,
    },
    resource_labels: {},
    default_resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
    company_verified: false,
  };

  const approved: SystemUserStatus = {
    ...pending,
    approved: true,
    system_user: {
      ...pending.system_user!,
      status: 'accepted',
      approved: true,
      approved_at: '2026-11-28T23:02:00Z',
    },
  };

  it('detects pending requests only when available, unapproved, and status is new', () => {
    expect(isSystemUserPending(null)).toBe(false);
    expect(isSystemUserPending({ ...pending, available: false })).toBe(false);
    expect(isSystemUserPending({ ...pending, system_user: null })).toBe(false);
    expect(isSystemUserPending(approved)).toBe(false);
    expect(
      isSystemUserPending({
        ...pending,
        system_user: { ...pending.system_user!, status: 'rejected' },
      }),
    ).toBe(false);
    expect(isSystemUserPending(pending)).toBe(true);
  });

  it('keeps check button primary on tab return when Altinn has not updated yet', () => {
    const outcome = resolveSystemUserCheck({
      answer: pending,
      trigger: 'return',
      previousFocus: 'check',
    });
    expect(outcome.focus).toBe('check');
    expect(outcome.statusTone).toBe('error');
    expect(outcome.statusMessage).toContain('Ikke oppdatert i Altinn ennå');
  });

  it('flips button emphasis back to approve when green check button is pressed and still pending', () => {
    const outcome = resolveSystemUserCheck({
      answer: pending,
      trigger: 'manual',
      previousFocus: 'check',
    });
    expect(outcome.focus).toBe('approve');
    expect(outcome.statusTone).toBe('error');
    expect(outcome.statusMessage).toContain('Ikke godkjent i Altinn ennå');
  });

  it('keeps approve emphasis on manual check from original colors when still pending', () => {
    const outcome = resolveSystemUserCheck({
      answer: pending,
      trigger: 'manual',
      previousFocus: 'approve',
    });
    expect(outcome.focus).toBe('approve');
    expect(outcome.statusTone).toBe('error');
    expect(outcome.statusMessage).toContain('ikke godkjent i Altinn ennå');
  });

  it('confirms approval on return and manual checks, and stays silent on load', () => {
    const onReturn = resolveSystemUserCheck({
      answer: approved,
      trigger: 'return',
      previousFocus: 'check',
    });
    expect(onReturn.focus).toBe('approve');
    expect(onReturn.statusTone).toBe('ok');
    expect(onReturn.statusMessage).toContain('godkjent i Altinn');

    const onLoadApproved = resolveSystemUserCheck({
      answer: approved,
      trigger: 'load',
      previousFocus: 'approve',
    });
    expect(onLoadApproved.statusMessage).toBeNull();

    const onLoadPending = resolveSystemUserCheck({
      answer: pending,
      trigger: 'load',
      previousFocus: 'approve',
    });
    expect(onLoadPending.focus).toBe('approve');
    expect(onLoadPending.statusMessage).toBeNull();
  });

  it('resets emphasis to approve on return if the request was rejected or timed out', () => {
    const rejected: SystemUserStatus = {
      ...pending,
      system_user: { ...pending.system_user!, status: 'rejected' },
    };
    const outcome = resolveSystemUserCheck({
      answer: rejected,
      trigger: 'return',
      previousFocus: 'check',
    });
    expect(outcome.focus).toBe('approve');
    expect(outcome.statusTone).toBe('error');
    expect(outcome.statusMessage).toContain('ikke godkjent');
  });
});

describe('register prefill helpers', () => {
  const newlyFounded: RegisterPrefill = {
    fetched_at: '2026-12-10T14:00:00Z',
    established_on: '2026-08-24',
    registered_in_foretaksregisteret_on: '2026-09-01',
    share_capital: '30000.00',
    currency: 'NOK',
    shares: 30000,
    par_value: '1.00',
    par_value_exact: true,
    newly_founded_in_year: true,
    role_candidates: [
      {
        name: 'Andreas Edvardsen Lindeman',
        role_code: 'LEDE',
        role_description: 'Styrets leder',
        group: 'STYR',
        orgnr: null,
        kind: 'person',
      },
      {
        name: 'Jacob Fjørstad Hansson',
        role_code: 'MEDL',
        role_description: 'Styremedlem',
        group: 'STYR',
        orgnr: null,
        kind: 'person',
      },
      {
        name: 'Holding AS',
        role_code: 'MEDL',
        role_description: 'Styremedlem',
        group: 'STYR',
        orgnr: '910000012',
        kind: 'selskap',
      },
    ],
  };

  it('formats par value with Norwegian decimals and keeps sub-øre precision', () => {
    expect(formatParValue('1.00')).toBe('1,00 kr');
    expect(formatParValue('0.1875')).toBe('0,1875 kr');
  });

  it('returns stiftelse defaults for newly founded AS and no opening class prefill', () => {
    expect(registerClassPrefill(newlyFounded, 2026)).toBeNull();
    expect(registerStiftelsePrefill(newlyFounded, 2026)).toEqual({
      eventDate: '2026-08-24',
      totalShares: '30000',
      parValueAfter: '1.00',
      totalAmount: '30000.00',
    });
  });

  it('returns opening class prefill for earlier-founded AS with exact NOK par value', () => {
    const established: RegisterPrefill = {
      ...newlyFounded,
      established_on: '2023-05-10',
      shares: 3000,
      par_value: '10.00',
      newly_founded_in_year: false,
    };
    expect(registerStiftelsePrefill(established, 2026)).toBeNull();
    expect(registerClassPrefill(established, 2026)).toEqual({
      openingYear: '2025',
      openingShares: '3000',
      openingParValue: '10.00',
      openingShareCapital: '30000.00',
      openingPaidInCapital: '30000.00',
      openingPaidInPremium: '0.00',
    });
    expect(registerClassPrefill({ ...established, par_value_exact: false }, 2026)).toBeNull();
    expect(registerClassPrefill({ ...established, currency: 'EUR' }, 2026)).toBeNull();
    // Never suggest opening balances for a year on or before the founding year.
    expect(registerClassPrefill({ ...established, newly_founded_in_year: false }, 2022)).toBeNull();
    expect(registerClassPrefill({ ...established, newly_founded_in_year: false }, 2023)).toBeNull();
  });

  it('filters out board candidates already added to the shareholder register', () => {
    const remaining = unmatchedRoleCandidates(newlyFounded.role_candidates, [
      { name: 'andreas edvardsen  lindeman', orgnr: null },
      { name: 'Annet navn', orgnr: '910 000 012' },
    ]);
    expect(remaining.map((c) => c.name)).toEqual(['Jacob Fjørstad Hansson']);
  });

  it('disables Skatteetaten prefill when newly founded or after 409 not found', () => {
    expect(establishedYearFrom('2026-08-24')).toBe(2026);
    expect(establishedYearFrom(null)).toBeNull();

    const sameYear = skatteetatenPrefillState({
      year: 2026,
      registerPrefill: newlyFounded,
    });
    expect(sameYear.disabled).toBe(true);
    expect(sameYear.reason).toContain('stiftet i 2026');

    const beforeFounding = skatteetatenPrefillState({
      year: 2025,
      registerPrefill: { ...newlyFounded, newly_founded_in_year: false },
    });
    expect(beforeFounding.disabled).toBe(true);
    expect(beforeFounding.reason).toContain('stiftet i 2026');

    const nextYear = skatteetatenPrefillState({
      year: 2027,
      registerPrefill: { ...newlyFounded, newly_founded_in_year: false },
    });
    expect(nextYear).toEqual({ disabled: false, reason: null });

    const notFound = skatteetatenPrefillState({
      year: 2027,
      registerPrefill: { ...newlyFounded, newly_founded_in_year: false },
      notFoundForYear: true,
    });
    expect(notFound.disabled).toBe(true);
    expect(notFound.reason).toContain('2027');
  });

  it('formats concise Brønnøysund fact list', () => {
    const facts = registerPrefillFacts(
      newlyFounded,
      (v) => `${v} kr`,
      (iso) => iso,
    );
    expect(facts).toEqual([
      'Aksjekapital 30000.00 kr',
      '30\u00a0000 aksjer',
      'Pålydende 1,00 kr',
      'Stiftet 2026-08-24',
    ]);
  });

  it('plans automatic Brønnøysund and Skatteetaten fetch waterfall safely', () => {
    const baseData = {
      year: 2026,
      organisation_form: 'AS',
      submission_available: true,
      systembruker_approved: false,
      classes: [],
      shareholders: [],
      events: [],
      findings: [],
      register_prefill: null as RegisterPrefill | null,
    };

    // Empty register without Altinn: combine Brønnøysund fetch + auto-create class 01 in one call.
    expect(
      nextAutoFetchStep({
        data: baseData,
        canWrite: true,
        alreadyFetchedRegister: false,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'fetch_register', createShareClass: true });

    // Empty register with approved Altinn: fetch Brønnøysund first (without creating class yet)
    // so we know whether the company is newly founded before calling Skatteetaten.
    expect(
      nextAutoFetchStep({
        data: { ...baseData, systembruker_approved: true },
        canWrite: true,
        alreadyFetchedRegister: false,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'fetch_register', createShareClass: false });

    // Established AS with Altinn approved & Brreg fetched: auto-import from Skatteetaten.
    const established: RegisterPrefill = {
      ...newlyFounded,
      established_on: '2023-05-10',
      newly_founded_in_year: false,
    };
    expect(
      nextAutoFetchStep({
        data: { ...baseData, systembruker_approved: true, register_prefill: established },
        canWrite: true,
        alreadyFetchedRegister: true,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'import_skatteetaten' });

    // If Skatteetaten returned 409 not found: fall back to creating class 01 from Brreg.
    expect(
      nextAutoFetchStep({
        data: { ...baseData, systembruker_approved: true, register_prefill: established },
        canWrite: true,
        alreadyFetchedRegister: true,
        alreadyTriedSkatteetaten: true,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: true,
      }),
    ).toEqual({ kind: 'create_class_from_register' });

    // Newly founded AS with Altinn approved & Brreg fetched: skip Skatteetaten, create class 01.
    expect(
      nextAutoFetchStep({
        data: { ...baseData, systembruker_approved: true, register_prefill: newlyFounded },
        canWrite: true,
        alreadyFetchedRegister: true,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'create_class_from_register' });

    // Never recreate after user explicitly deleted the share class.
    expect(
      nextAutoFetchStep({
        data: { ...baseData, register_prefill: newlyFounded },
        canWrite: true,
        alreadyFetchedRegister: true,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: true,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'none' });

    // Never auto-run for ENK or read-only users.
    expect(isSupportedOrgForm({ organisation_form: 'ENK', findings: [] })).toBe(false);
    expect(
      nextAutoFetchStep({
        data: { ...baseData, organisation_form: 'ENK' },
        canWrite: true,
        alreadyFetchedRegister: false,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'none' });
    expect(
      nextAutoFetchStep({
        data: baseData,
        canWrite: false,
        alreadyFetchedRegister: false,
        alreadyTriedSkatteetaten: false,
        alreadyAutoCreatedClass: false,
        userDeletedClass: false,
        notFoundForYear: false,
      }),
    ).toEqual({ kind: 'none' });

    // Incomplete legacy snapshot triggers refresh.
    expect(
      needsRegisterRefresh({
        ...newlyFounded,
        share_capital: null,
        role_candidates: [],
      }),
    ).toBe(true);
    expect(needsRegisterRefresh(newlyFounded)).toBe(false);
  });

  it('allocates shares, exact amounts, dividends, and remaining opening shares cleanly', () => {
    expect(allocateSharesEvenly(30000, 2)).toEqual([15000, 15000]);
    expect(allocateSharesEvenly(100, 3)).toEqual([34, 33, 33]);
    expect(computeExactLineAmount(15000, '1.00')).toBe('15000.00');
    expect(computeExactLineAmount(160000, '0.1875')).toBe('30000.00');
    expect(computeExactLineAmount(100, '0,335')).toBe('33.50');

    expect(allocateProportionalMoney('100.00', [1, 1, 1])).toEqual(['33.34', '33.33', '33.33']);
    expect(allocateProportionalMoney('50000.00', [60, 40])).toEqual(['30000.00', '20000.00']);

    expect(
      unmatchedBookedDividends(
        [
          {
            id: 1,
            decision_date: '2026-05-15',
            fiscal_year: 2025,
            kind: 'ordinaert',
            total_amount: '50000.00',
            notes: null,
          },
          {
            id: 2,
            decision_date: '2026-09-01',
            fiscal_year: 2025,
            kind: 'tilleggsutbytte',
            total_amount: '10000.00',
            notes: null,
          },
        ],
        [{ event_type: 'utbytte', event_date: '2026-05-15', total_amount: '50000.00' }],
      ).map((d) => d.id),
    ).toEqual([2]);

    expect(
      remainingOpeningShares(
        { id: 7, opening_shares: 3000 },
        [
          { id: 1, opening_holdings: { '7': 1800 } },
          { id: 2, opening_holdings: { '7': 200 } },
        ],
      ),
    ).toBe(1000);

    // Shares already accounted for by earlier-year events (e.g. a 2021 stiftelse)
    // leave 0 unassigned opening shares for a newly added shareholder in 2026.
    expect(
      remainingOpeningShares(
        {
          id: 7,
          opening_shares: 3000,
          opening: {
            shares: 3000,
            par_value: '10.00',
            share_capital: '30000.00',
            paid_in_capital: '30000.00',
            paid_in_premium: '0.00',
          },
          shareholders: [
            { shareholder_id: 1, opening_shares: 1500 } as never,
            { shareholder_id: 2, opening_shares: 1500 } as never,
          ],
        },
        [
          { id: 1, opening_holdings: {} },
          { id: 2, opening_holdings: {} },
        ],
      ),
    ).toBe(0);

    // Viewing a year prior to opening_year (computed opening.shares === 0) suggests 0.
    expect(
      remainingOpeningShares(
        {
          id: 7,
          opening_shares: 3000,
          opening: {
            shares: 0,
            par_value: '0',
            share_capital: '0.00',
            paid_in_capital: '0.00',
            paid_in_premium: '0.00',
          },
          shareholders: [],
        },
        [],
      ),
    ).toBe(0);
  });
});

describe('aksjonaer exact Decimal math, filing outcomes, and PII hygiene', () => {
  it('formats par values without float conversion, normalizing -0 and rejecting Infinity', () => {
    expect(formatParValue('-0.00')).toBe('0,00 kr');
    expect(formatParValue('-0')).toBe('0,00 kr');
    expect(formatParValue('Infinity')).toBe('Infinity kr');
    expect(formatParValue('1000000.123456')).toBe('1\u00a0000\u00a0000,123456 kr');
    expect(computeExactLineAmount(0.5, '10.00')).toBe('');
    expect(computeExactLineAmount(1.5, '10.00')).toBe('');
  });

  it('computes exact BigInt ownership percentages and multi-class dividend sums without float drift', () => {
    expect(formatOwnershipPercent(1, 3)).toBe('33,33');
    expect(formatOwnershipPercent(2, 3)).toBe('66,67');
    expect(formatOwnershipPercent(0, 100)).toBe('0,00');
    expect(formatOwnershipPercent(10, 0)).toBe('0,00');

    // Classic IEEE-754 float trap: 0.10 + 0.20 must sum to exact 0.30.
    let sum = 0n;
    sum = addMoneyOre(sum, '0.10');
    sum = addMoneyOre(sum, '0.20');
    expect(formatOreDecimal(sum)).toBe('0.30');

    expect(equalMoneyStrings('30000', '30000.00')).toBe(true);
    expect(equalMoneyStrings('30000.01', '30000.00')).toBe(false);

    // Canonical API decimals with 3 fractional digits (e.g. "1.500") must NOT be
    // multiplied by 1000 as Norwegian thousands dots.
    expect(equalMoneyStrings('1.500', '1.50')).toBe(true);
    expect(equalMoneyStrings('1.500', '1500.00')).toBe(false);
    expect(formatOreDecimal(addMoneyOre(0n, '1.500'))).toBe('1.50');
    expect(
      unmatchedBookedDividends(
        [
          {
            id: 9,
            decision_date: '2026-05-15',
            fiscal_year: 2025,
            kind: 'ordinaert',
            total_amount: '1.500',
            notes: null,
          },
        ],
        [{ event_type: 'utbytte', event_date: '2026-05-15', total_amount: '1.50' }],
      ),
    ).toEqual([]);
    expect(allocateProportionalMoney('1.500', [1, 1], { allowThousandsDot: false })).toEqual([
      '0.75',
      '0.75',
    ]);
  });

  it('distinguishes confirmed, pending (sendt), and failed RF-1086 filing responses', () => {
    const confirmed = rf1086SubmitOutcome({
      year: 2026,
      status: 'bekreftet',
      leveranse_referanse: 'REF-1',
      error: null,
    });
    expect(confirmed.tone).toBe('ok');
    expect(confirmed.message).toContain('bekreftet mottatt');
    expect(confirmed.message).toContain('REF-1');

    const sent = rf1086SubmitOutcome({
      year: 2026,
      status: 'sendt',
      leveranse_referanse: null,
      error: null,
    });
    expect(sent.tone).toBe('ok');
    expect(sent.message).toContain('venter på bekreftelse');
    expect(sent.message).not.toContain('bekreftet mottatt');

    const failed = rf1086SubmitOutcome({
      year: 2026,
      status: 'feilet',
      leveranse_referanse: null,
      error: 'Avvist av Skatteetaten',
    });
    expect(failed).toEqual({ tone: 'error', message: 'Avvist av Skatteetaten' });
  });

  it('scrubs fødselsnummer and counterparty national IDs from holder and event forms', () => {
    const holderInputs = new Map<string, { value: string; checked?: boolean }>([
      ['#holder-fnr', { value: '01019012345' }],
      ['#holder-orgnr', { value: '910000012' }],
      ['#holder-foreign-id', { value: 'UTL123456789' }],
      ['#holder-name', { value: 'Kari Nordmann' }],
      ['#holder-address', { value: 'Storgata 1' }],
      ['#holder-postal', { value: '0101' }],
      ['#holder-city', { value: 'Oslo' }],
      ['#holder-email', { value: 'kari@example.no' }],
      ['#holder-edit-id', { value: '42' }],
      ['#holder-own', { value: '', checked: true }],
    ]);
    let openingsCleared = false;
    const holderForm = {
      querySelector: (sel: string) =>
        sel === '#holder-openings'
          ? { replaceChildren: () => { openingsCleared = true; } }
          : (holderInputs.get(sel) ?? null),
    } as unknown as HTMLFormElement;

    const cpFnr = { value: '02028054321' };
    const cpOrg = { value: '987654321' };
    let linesCleared = false;
    let eventReset = false;
    const eventForm = {
      querySelectorAll: () => [cpFnr, cpOrg],
      querySelector: (sel: string) =>
        sel === '#ev-lines'
          ? { replaceChildren: () => { linesCleared = true; } }
          : null,
      reset: () => { eventReset = true; },
    } as unknown as HTMLFormElement;

    scrubHolderFormPii(holderForm);
    expect(holderInputs.get('#holder-fnr')?.value).toBe('');
    expect(holderInputs.get('#holder-address')?.value).toBe('');
    expect(holderInputs.get('#holder-own')?.checked).toBe(false);
    expect(openingsCleared).toBe(true);

    scrubEventFormPii(eventForm);
    expect(cpFnr.value).toBe('');
    expect(cpOrg.value).toBe('');
    expect(linesCleared).toBe(true);
    expect(eventReset).toBe(true);

    // Combined pagehide scrub clears both forms together.
    holderInputs.get('#holder-fnr')!.value = '11111111111';
    cpFnr.value = '22222222222';
    scrubAllAksjonaerPii(holderForm, eventForm);
    expect(holderInputs.get('#holder-fnr')?.value).toBe('');
    expect(cpFnr.value).toBe('');

    // Scrubbing an individual row clears counterparty national IDs before removal.
    cpFnr.value = '33333333333';
    cpOrg.value = '910000012';
    scrubEventLinesPii(eventForm);
    expect(cpFnr.value).toBe('');
    expect(cpOrg.value).toBe('');
  });

  it('sanitizes filenames, prevents double-click races, and revokes object URLs on pagehide', async () => {
    const prevCreate = URL.createObjectURL;
    const prevRevoke = URL.revokeObjectURL;
    const prevDoc = (globalThis as { document?: unknown }).document;
    const prevWin = (globalThis as { window?: unknown }).window;
    const revoked: string[] = [];
    const pagehideListeners: Array<() => void> = [];
    let clicked = 0;
    let removed = 0;
    let downloadedName = '';
    URL.createObjectURL = vi.fn(() => 'blob:https://myntos.no/test-1');
    URL.revokeObjectURL = vi.fn((url: string) => {
      revoked.push(url);
    });
    (globalThis as { document?: unknown }).document = {
      createElement: () => ({
        href: '',
        set download(v: string) {
          downloadedName = v;
        },
        rel: '',
        click: () => {
          clicked += 1;
        },
        remove: () => {
          removed += 1;
        },
      }),
      body: {
        append: () => {},
      },
    };
    (globalThis as { window?: unknown }).window = {
      addEventListener: (ev: string, fn: () => void) => {
        if (ev === 'pagehide') pagehideListeners.push(fn);
      },
      removeEventListener: () => {},
      setTimeout: () => 42,
      clearTimeout: () => {},
    };
    const statusEl = { textContent: '', hidden: true, dataset: {} } as unknown as HTMLElement;
    const attrs = new Map<string, string>();
    const trigger = {
      tagName: 'A',
      dataset: {} as Record<string, string>,
      setAttribute: (k: string, v: string) => attrs.set(k, v),
      removeAttribute: (k: string) => attrs.delete(k),
    } as unknown as HTMLElement;

    try {
      const mgr = createBlobDownloadManager(60_000);
      let release!: (blob: Blob) => void;
      const fetchBlob = vi.fn(
        () =>
          new Promise<Blob>((resolve) => {
            release = resolve;
          }),
      );
      const first = mgr.download({
        fetchBlob,
        filename: '../../evil\r\nRF-1086-U.xml',
        fallbackFilename: 'fallback.xml',
        trigger,
        statusEl,
        fallbackError: 'Feil',
      });
      // Concurrent second click on the same trigger is ignored while in flight.
      const second = mgr.download({
        fetchBlob,
        filename: '../../evil\r\nRF-1086-U.xml',
        fallbackFilename: 'fallback.xml',
        trigger,
        statusEl,
        fallbackError: 'Feil',
      });
      expect(fetchBlob).toHaveBeenCalledTimes(1);
      expect(attrs.get('aria-busy')).toBe('true');

      release(new Blob(['<xml/>'], { type: 'application/octet-stream' }));
      await Promise.all([first, second]);

      expect(clicked).toBe(1);
      expect(removed).toBe(1);
      expect(downloadedName).toBe('_.._evilRF-1086-U.xml');
      expect(trigger.dataset.downloading).toBeUndefined();
      expect(attrs.has('aria-busy')).toBe(false);

      // pagehide revokes the object URL once.
      expect(pagehideListeners).toHaveLength(1);
      pagehideListeners[0]();
      pagehideListeners[0]();
      expect(revoked).toEqual(['blob:https://myntos.no/test-1']);
    } finally {
      URL.createObjectURL = prevCreate;
      URL.revokeObjectURL = prevRevoke;
      if (prevDoc === undefined) delete (globalThis as { document?: unknown }).document;
      else (globalThis as { document?: unknown }).document = prevDoc;
      if (prevWin === undefined) delete (globalThis as { window?: unknown }).window;
      else (globalThis as { window?: unknown }).window = prevWin;
    }
  });
});
