import { describe, expect, it } from 'vitest';

import {
  confirmSentence,
  eventTypeLabel,
  filingStatusLabel,
  isSystemUserPending,
  resolveSystemUserCheck,
  shareholderIdentifier,
  shareholderKindLabel,
  submissionStep,
  systemUserSentence,
} from './aksjonaer';
import type { SystemUserStatus } from './api';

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

  it('provides bokmål labels for kinds, event types, and filing statuses', () => {
    expect(shareholderKindLabel('selskap')).toBe('Selskap');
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
    },
  };

  it('describes unconfigured, pending, and approved states', () => {
    expect(systemUserSentence({ ...base, available: false })).toContain('ikke satt opp');
    expect(systemUserSentence(base)).toContain('godkjent systembruker i Altinn');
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
