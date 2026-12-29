import { describe, expect, it } from 'vitest';

import type {
  AbsenceListResponse,
  NavIntegrationStatus,
  SickLeaveFollowupListResponse,
  VacationBalanceListResponse,
} from './api_fravaer';
import {
  ABSENCE_KIND_OPTIONS,
  INNTEKTSMELDING_YTELSE_OPTIONS,
  NAV_ENDRING_AARSAK_OPTIONS,
  absenceKindLabel,
  absenceStatusMeta,
  canApproveOrReject,
  canCancelAbsence,
  canCreateDraftFromForespoersel,
  canCreateNavRefund,
  canDeleteAbsence,
  formatDays,
  formatDaysUntilDue,
  formatPeriodSplit,
  hasAnyNavInntektsmeldingReady,
  hasNonZeroDecimalDifference,
  inntektsmeldingStatusMeta,
  isManualDraftStatus,
  isNavResourceReadyForYtelse,
  milestoneStatusMeta,
  navApiFamilyLabel,
  navForespoerselStatusMeta,
  navReadyServiceLabels,
  normaliseDecimalInput,
  parseAbsenceNumericFields,
  parseInntektsmeldingNumericFields,
  parseVacationEntitlementFields,
  summarizeFravaerKpis,
  ytelseLabel,
  ytelseToNavApiFamily,
} from './fravaer';
import {
  isNorwegianBusinessDay,
  nextNorwegianBusinessDay,
  previousNorwegianBusinessDay,
} from './norwegian_holidays';

describe('fravaer pure helpers', () => {
  it('maps all Norwegian absence kinds and statuses', () => {
    expect(ABSENCE_KIND_OPTIONS).toHaveLength(7);
    expect(absenceKindLabel('ferie')).toBe('Ferie');
    expect(absenceKindLabel('sykemelding')).toBe('Sykemelding');
    expect(absenceKindLabel('foreldrepermisjon')).toBe('Foreldrepermisjon');
    expect(absenceKindLabel('ukjent')).toBe('ukjent');

    expect(absenceStatusMeta('godkjent')).toEqual({ label: 'Godkjent', tone: 'positive' });
    expect(absenceStatusMeta('sokt')).toEqual({ label: 'Til godkjenning', tone: 'warning' });
    expect(absenceStatusMeta('avslatt')).toEqual({ label: 'Avslått', tone: 'danger' });
    expect(absenceStatusMeta('kansellert')).toEqual({ label: 'Kansellert', tone: 'neutral' });
  });

  it('maps NAV Inntektsmelding ytelse, status, and follow-up tones', () => {
    expect(INNTEKTSMELDING_YTELSE_OPTIONS).toHaveLength(7);
    expect(ytelseLabel('sykepenger')).toBe('Sykepenger');
    expect(ytelseLabel('svangerskapspenger')).toBe('Svangerskapspenger');
    expect(ytelseLabel('pleiepenger_livets_sluttfase')).toBe('Pleiepenger i livets sluttfase');
    expect(ytelseLabel('opplaeringspenger')).toBe('Opplæringspenger');

    expect(inntektsmeldingStatusMeta('sendt_manuelt')).toEqual({
      label: 'Sendt manuelt',
      tone: 'positive',
    });
    expect(inntektsmeldingStatusMeta('klar')).toEqual({ label: 'Klar', tone: 'warning' });
    expect(inntektsmeldingStatusMeta('sendt_nav')).toEqual({
      label: 'Sendt til NAV',
      tone: 'warning',
    });
    expect(inntektsmeldingStatusMeta('godkjent_nav')).toEqual({
      label: 'Godkjent av NAV',
      tone: 'positive',
    });
    expect(inntektsmeldingStatusMeta('avvist_nav')).toEqual({
      label: 'Avvist av NAV',
      tone: 'danger',
    });
    expect(isManualDraftStatus('utkast')).toBe(true);
    expect(isManualDraftStatus('sendt_nav')).toBe(false);
    expect(isManualDraftStatus('godkjent_nav')).toBe(false);
    expect(isManualDraftStatus('avvist_nav')).toBe(false);

    expect(milestoneStatusMeta('forfalt')).toEqual({ label: 'Forfalt', tone: 'danger' });
    expect(milestoneStatusMeta('snart')).toEqual({ label: 'Innen 7 dager', tone: 'warning' });
    expect(milestoneStatusMeta('kommende')).toEqual({ label: 'Kommende', tone: 'neutral' });
  });

  it('maps NAV LPS forespoersel statuses, API families, endringAarsaker, and readiness', () => {
    expect(navForespoerselStatusMeta('AKTIV')).toEqual({ label: 'Aktiv', tone: 'warning' });
    expect(navForespoerselStatusMeta('BESVART')).toEqual({ label: 'Besvart', tone: 'positive' });
    expect(navForespoerselStatusMeta('FORKASTET')).toEqual({
      label: 'Forkastet',
      tone: 'neutral',
    });
    expect(navForespoerselStatusMeta('UNDER_BEHANDLING')).toEqual({
      label: 'Aktiv',
      tone: 'warning',
    });

    expect(navApiFamilyLabel('sykepenger')).toBe('Sykepenger');
    expect(navApiFamilyLabel('foreldrepenger')).toBe('Foreldrepenger');
    expect(navApiFamilyLabel('sif')).toBe('Sykdom i familien');

    expect(ytelseToNavApiFamily('sykepenger')).toBe('sykepenger');
    expect(ytelseToNavApiFamily('foreldrepenger')).toBe('foreldrepenger');
    expect(ytelseToNavApiFamily('svangerskapspenger')).toBe('foreldrepenger');
    expect(ytelseToNavApiFamily('pleiepenger')).toBe('sif');
    expect(ytelseToNavApiFamily('pleiepenger_livets_sluttfase')).toBe('sif');
    expect(ytelseToNavApiFamily('opplaeringspenger')).toBe('sif');
    expect(ytelseToNavApiFamily('omsorgspenger')).toBe('sif');

    expect(NAV_ENDRING_AARSAK_OPTIONS).toHaveLength(12);

    const readyStatus: NavIntegrationStatus = {
      company_id: 1,
      maskinporten_configured: true,
      environment: 'production',
      company_orgnr: '938193045',
      underenhet_orgnr: '938193099',
      effective_underenhet_orgnr: '938193099',
      has_underenhet_configured: true,
      sykepenger_inntektsmelding_ready: true,
      sykepenger_sykmelding_ready: true,
      foreldrepenger_ready: false,
      sif_ready: true,
      approved_resources: [
        'nav_sykepenger_inntektsmelding',
        'nav_sykepenger_sykmelding',
        'nav_sykdom-i-familien_inntektsmelding',
      ],
      missing_resources: ['nav_foreldrepenger_inntektsmelding'],
      open_forespoersler_count: 1,
      unimported_sykmeldinger_count: 2,
      last_forespoersler_sync_at: null,
      last_sykmeldinger_sync_at: null,
    };

    expect(navReadyServiceLabels(readyStatus)).toEqual([
      'Sykepenger',
      'Sykmeldinger',
      'Sykdom i familien',
    ]);
    expect(hasAnyNavInntektsmeldingReady(readyStatus)).toBe(true);
    expect(isNavResourceReadyForYtelse(readyStatus, 'sykepenger')).toBe(true);
    expect(isNavResourceReadyForYtelse(readyStatus, 'foreldrepenger')).toBe(false);
    expect(isNavResourceReadyForYtelse(readyStatus, 'opplaeringspenger')).toBe(true);
    expect(navReadyServiceLabels({ ...readyStatus, maskinporten_configured: false })).toEqual([]);
    expect(isNavResourceReadyForYtelse(null, 'sykepenger')).toBe(false);

    expect(canCreateDraftFromForespoersel({ status: 'AKTIV', draft_id: null })).toBe(true);
    expect(canCreateDraftFromForespoersel({ status: 'FORKASTET', draft_id: null })).toBe(false);
    expect(
      canCreateDraftFromForespoersel({ status: 'AKTIV', draft_id: 7 }, [
        { id: 7, status: 'utkast' },
      ]),
    ).toBe(false);
    expect(
      canCreateDraftFromForespoersel({ status: 'AKTIV', draft_id: 7 }, [
        { id: 7, status: 'avvist_nav' },
      ]),
    ).toBe(true);

    expect(hasNonZeroDecimalDifference('0.00')).toBe(false);
    expect(hasNonZeroDecimalDifference('-0.00')).toBe(false);
    expect(hasNonZeroDecimalDifference(null)).toBe(false);
    expect(hasNonZeroDecimalDifference('1250.50')).toBe(true);
    expect(hasNonZeroDecimalDifference('-400.00')).toBe(true);
  });

  it('formats days, due offsets, and 16-day employer vs NAV period splits', () => {
    expect(formatDays('1.00')).toBe('1 dag');
    expect(formatDays('25.00')).toBe('25 dager');
    expect(formatDays('3.50')).toBe('3,5 dager');
    expect(formatDays('2.25')).toBe('2,25 dager');
    expect(formatDays('-0.00')).toBe('0 dager');

    expect(formatDaysUntilDue(-5)).toBe('Forfalt for 5 dager siden');
    expect(formatDaysUntilDue(-1)).toBe('Forfalt i går');
    expect(formatDaysUntilDue(0)).toBe('Frist i dag');
    expect(formatDaysUntilDue(1)).toBe('Om 1 dag');
    expect(formatDaysUntilDue(6)).toBe('Om 6 dager');

    expect(formatPeriodSplit(16, 9, 'sykemelding')).toBe('16 d. arbeidsgiver · 9 d. NAV');
    expect(formatPeriodSplit(5, 0, 'egenmelding')).toBe('5 d. arbeidsgiverperiode');
    expect(formatPeriodSplit(0, 60, 'foreldrepermisjon')).toBe('60 d. NAV');
    expect(formatPeriodSplit(0, 0, 'ferie')).toBe('–');
  });

  it('enforces action eligibility rules for approval, NAV refund, cancel, and delete', () => {
    expect(canApproveOrReject({ status: 'sokt' })).toBe(true);
    expect(canApproveOrReject({ status: 'godkjent' })).toBe(false);

    expect(
      canCreateNavRefund({
        status: 'godkjent',
        kind: 'sykemelding',
        nav_period_days: 7,
        nav_refund_claim_id: null,
      }),
    ).toBe(true);
    expect(
      canCreateNavRefund({
        status: 'godkjent',
        kind: 'sykemelding',
        nav_period_days: 0,
        nav_refund_claim_id: null,
      }),
    ).toBe(false);
    expect(
      canCreateNavRefund({
        status: 'godkjent',
        kind: 'sykemelding',
        nav_period_days: 7,
        nav_refund_claim_id: 42,
      }),
    ).toBe(false);
    expect(
      canCreateNavRefund({
        status: 'sokt',
        kind: 'sykemelding',
        nav_period_days: 7,
        nav_refund_claim_id: null,
      }),
    ).toBe(false);

    expect(canDeleteAbsence({ status: 'sokt', nav_refund_claim_id: null })).toBe(true);
    expect(canDeleteAbsence({ status: 'godkjent', nav_refund_claim_id: null })).toBe(false);
    expect(canCancelAbsence({ status: 'godkjent', nav_refund_claim_id: null })).toBe(true);
    expect(canCancelAbsence({ status: 'godkjent', nav_refund_claim_id: 12 })).toBe(false);
  });

  it('summarizes KPI tiles and normalises Norwegian decimal input', () => {
    const balances: VacationBalanceListResponse = {
      company_id: 1,
      year: 2026,
      total_entitled_days: 56,
      total_transferred_days: 4,
      total_used_days: '10.00',
      total_planned_days: '5.00',
      total_remaining_days: '45.00',
      balances: [],
    };
    const absences: AbsenceListResponse = {
      company_id: 1,
      pending_count: 2,
      active_sick_count: 1,
      items: [],
    };
    const followups: SickLeaveFollowupListResponse = {
      company_id: 1,
      as_of: '2026-04-01',
      overdue_milestone_count: 1,
      upcoming_within_7d_count: 2,
      cases: [],
    };

    expect(summarizeFravaerKpis(balances, absences, followups)).toEqual({
      remainingVacationDays: '45 dager',
      pendingApprovalCount: 2,
      activeSickCount: 1,
      urgentFollowupsCount: 3,
    });

    expect(normaliseDecimalInput(' 52 500,50 ')).toBe('52500.50');
    expect(normaliseDecimalInput('45.000')).toBe('45000');
    expect(normaliseDecimalInput('12 500 kr')).toBe('12500');
    expect(normaliseDecimalInput('abc')).toBeNull();
    expect(normaliseDecimalInput('')).toBeNull();

    expect(parseAbsenceNumericFields({ degreeRaw: '', workdaysRaw: '' })).toEqual({
      ok: true,
      degree_percent: '100.00',
      workdays: null,
    });
    expect(parseAbsenceNumericFields({ degreeRaw: 'abc', workdaysRaw: '' }).ok).toBe(false);
    expect(parseAbsenceNumericFields({ degreeRaw: '50', workdaysRaw: 'feil' }).ok).toBe(false);
    expect(parseAbsenceNumericFields({ degreeRaw: '50', workdaysRaw: '1.500' }).ok).toBe(false);
    expect(parseAbsenceNumericFields({ degreeRaw: '50 kr', workdaysRaw: '' }).ok).toBe(false);
    expect(parseAbsenceNumericFields({ degreeRaw: '50', workdaysRaw: '5 kr' }).ok).toBe(false);
    expect(
      parseInntektsmeldingNumericFields({
        overrideIncomeRaw: '55.000 kr',
        refundAmtRaw: '40 000,50',
        natDroppedRaw: '',
      }),
    ).toEqual({
      ok: true,
      overridden_monthly_income: '55000',
      refund_amount_monthly: '40000.50',
      naturalytelser_dropped_monthly: '0.00',
    });
    expect(
      parseInntektsmeldingNumericFields({
        overrideIncomeRaw: 'abc',
        refundAmtRaw: '',
        natDroppedRaw: '0',
      }).ok,
    ).toBe(false);
  });

  it('validates vacation entitlement integer fields and rejects blanks or out-of-range days', () => {
    expect(
      parseVacationEntitlementFields({ statutoryRaw: '25', transferredRaw: '4', extraRaw: '5' }),
    ).toEqual({
      ok: true,
      statutory_days: 25,
      transferred_days: 4,
      extra_days: 5,
    });
    expect(
      parseVacationEntitlementFields({ statutoryRaw: '', transferredRaw: '0', extraRaw: '0' }).ok,
    ).toBe(false);
    expect(
      parseVacationEntitlementFields({ statutoryRaw: '25', transferredRaw: '13', extraRaw: '0' })
        .ok,
    ).toBe(false);
    expect(
      parseVacationEntitlementFields({ statutoryRaw: '25.5', transferredRaw: '0', extraRaw: '0' })
        .ok,
    ).toBe(false);
    expect(
      parseVacationEntitlementFields({ statutoryRaw: '-1', transferredRaw: '0', extraRaw: '0' }).ok,
    ).toBe(false);
  });

  it('handles Norwegian holidays and pre-Gregorian dates without looping', () => {
    expect(isNorwegianBusinessDay('2026-05-17')).toBe(false);
    expect(isNorwegianBusinessDay('2026-04-02')).toBe(false); // Skjærtorsdag 2026
    expect(previousNorwegianBusinessDay('2026-04-05')).toBe('2026-04-01');
    expect(nextNorwegianBusinessDay('2026-04-02')).toBe('2026-04-07');
    expect(previousNorwegianBusinessDay('0000-01-01')).toBe('');
    expect(nextNorwegianBusinessDay('1582-12-31')).toBe('');
    expect(previousNorwegianBusinessDay('not-a-date')).toBe('');
  });
});
