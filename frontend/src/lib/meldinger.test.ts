/**
 * Unit tests for `/meldinger/` presentation helpers (Dialogporten + Krav og betalinger).
 */

import { describe, expect, it } from 'vitest';

import type { DialogSummary, KravItem } from './api';
import { externalLink } from './meldinger_page/dom';
import {
  dialogStatusLabel,
  dialogStatusTone,
  formatAccountNumber,
  formatDialogResource,
  inferCashFlowTypeForKrav,
  isComplete,
  isKravOverdue,
  isPositiveAmount,
  isSafeExternalUrl,
  kravStatusLabel,
  kravStatusTone,
  kravTotalAmount,
  parseOre,
  sumDecimalStrings,
  unreadCount,
} from './meldinger';

function sampleKrav(extra: Partial<KravItem> = {}): KravItem {
  return {
    krav_id: 'krav-1',
    kravtype: 'merverdiavgift',
    beskrivelse: 'Mva 5. termin 2026',
    periode: '2026-T5',
    opprinnelig_belop: '12500.00',
    gjenstaaende_belop: '12500.00',
    renter_belop: '0.00',
    gebyr_belop: '0.00',
    forfallsdato: '2026-12-10',
    kid: '000012345678',
    kontonummer: '76940512036',
    status: 'aapen',
    ...extra,
  };
}

function sampleDialog(extra: Partial<DialogSummary> = {}): DialogSummary {
  return {
    dialog_id: '01913cd4-5f12-783a-9e12-4c77b1f0972d',
    org: 'skd',
    service_resource: 'urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2',
    party: 'urn:altinn:organization:identifier-no:910000004',
    title: 'Skatteoppgjør 2025',
    summary: 'Skatteoppgjøret er klart.',
    sender_name: 'Skatteetaten',
    status: 'New',
    extended_status: null,
    created_at: '2026-11-01T10:00:00Z',
    updated_at: '2026-11-01T10:00:00Z',
    due_at: null,
    has_unopened_content: true,
    is_unread: true,
    from_service_owner_transmissions_count: 1,
    altinn_url: 'https://af.altinn.no/inbox/01913cd4-5f12-783a-9e12-4c77b1f0972d',
    ...extra,
  };
}

describe('Dialogporten helpers', () => {
  it('maps statuses to Bokmal labels and tones', () => {
    expect(dialogStatusLabel('New')).toBe('Ny');
    expect(dialogStatusLabel('RequiresAttention')).toBe('Krever handling');
    expect(dialogStatusLabel('InProgress')).toBe('Pågår');
    expect(dialogStatusLabel('Completed')).toBe('Fullført');
    expect(dialogStatusLabel('CustomStatus')).toBe('CustomStatus');

    expect(dialogStatusTone('RequiresAttention', false)).toBe('attention');
    expect(dialogStatusTone('InProgress', true)).toBe('unread');
    expect(dialogStatusTone('Completed', false)).toBe('done');
    expect(dialogStatusTone('InProgress', false)).toBe('neutral');
  });

  it('counts unread dialogs and maps service resource URNs', () => {
    const items = [
      sampleDialog({ is_unread: true, has_unopened_content: true }),
      sampleDialog({ is_unread: false, has_unopened_content: false }),
      sampleDialog({ is_unread: false, has_unopened_content: true }),
    ];
    expect(unreadCount(items)).toBe(2);

    expect(formatDialogResource('urn:altinn:resource:app_skd_formueinntekt-skattemelding-v2')).toBe(
      'Skattemelding',
    );
    expect(formatDialogResource('urn:altinn:resource:app_skd_mva-melding-innsending-v1')).toBe(
      'Mva-melding',
    );
    expect(formatDialogResource('urn:altinn:resource:ske-innrapportering-aksjonaerregisteroppgave')).toBe(
      'Aksjonærregisteroppgave',
    );
    expect(formatDialogResource('urn:altinn:resource:app_brg_aarsregnskap-vanlig-202406')).toBe(
      'Årsregnskap',
    );
  });

  it('rejects non-https external URLs and guards externalLink against unsafe schemes', () => {
    expect(isSafeExternalUrl('https://af.altinn.no/inbox/123')).toBe(true);
    expect(isSafeExternalUrl('http://af.altinn.no/inbox/123')).toBe(false);
    expect(isSafeExternalUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeExternalUrl('data:text/html,hi')).toBe(false);
    expect(isSafeExternalUrl(null)).toBe(false);
    expect(() => externalLink('javascript:alert(1)', 'Ond')).toThrow(TypeError);
    expect(() => externalLink('http://af.altinn.no/inbox/123', 'Utrygg')).toThrow(TypeError);
  });
});

describe('Krav og betalinger decimal and status helpers', () => {
  it('adds decimal amounts in integer ore without floating-point drift', () => {
    expect(parseOre('0.10')).toBe(10n);
    expect(parseOre('-42.50')).toBe(-4250n);
    expect(parseOre('-0.00')).toBe(0n);
    expect(parseOre('1.2.3')).toBe(0n);
    // 0.1 + 0.2 in JS float is 0.30000000000000004; BigInt ore is exact.
    expect(sumDecimalStrings(['0.10', '0.20'])).toBe('0.30');
    expect(
      kravTotalAmount(
        sampleKrav({
          gjenstaaende_belop: '12500.10',
          renter_belop: '145.20',
          gebyr_belop: '50.00',
        }),
      ),
    ).toBe('12695.30');
    expect(isPositiveAmount('0.01')).toBe(true);
    expect(isPositiveAmount('0.00')).toBe(false);
  });

  it('identifies open, overdue, partially paid, and paid claims', () => {
    const today = '2026-11-29';
    const open = sampleKrav({ forfallsdato: '2026-12-10' });
    expect(isKravOverdue(open, today)).toBe(false);
    expect(kravStatusLabel(open, today)).toBe('Åpent');
    expect(kravStatusTone(open, today)).toBe('open');

    const overdue = sampleKrav({ forfallsdato: '2026-11-10' });
    expect(isKravOverdue(overdue, today)).toBe(true);
    expect(kravStatusLabel(overdue, today)).toBe('Forfalt');
    expect(kravStatusTone(overdue, today)).toBe('over');

    const partial = sampleKrav({ status: 'delvis_betalt', forfallsdato: '2026-12-10' });
    expect(kravStatusLabel(partial, today)).toBe('Delvis betalt');

    const paid = sampleKrav({ gjenstaaende_belop: '0.00', renter_belop: '0.00', status: 'betalt' });
    expect(kravStatusLabel(paid, today)).toBe('Betalt');
    expect(kravStatusTone(paid, today)).toBe('done');

    const feeOnlyOpen = sampleKrav({
      gjenstaaende_belop: '0.00',
      renter_belop: '0.00',
      gebyr_belop: '500.00',
      forfallsdato: '2026-12-10',
      status: 'aapen',
    });
    expect(kravStatusLabel(feeOnlyOpen, today)).toBe('Åpent');
    expect(kravStatusTone(feeOnlyOpen, today)).toBe('open');
    expect(isKravOverdue(feeOnlyOpen, today)).toBe(false);

    const feeOnlyOverdue = sampleKrav({
      gjenstaaende_belop: '0.00',
      renter_belop: '0.00',
      gebyr_belop: '500.00',
      forfallsdato: '2026-11-01',
      status: 'aapen',
    });
    expect(isKravOverdue(feeOnlyOverdue, today)).toBe(true);
    expect(kravStatusLabel(feeOnlyOverdue, today)).toBe('Forfalt');
    expect(kravStatusTone(feeOnlyOverdue, today)).toBe('over');
  });

  it('formats 11-digit Norwegian bank accounts', () => {
    expect(formatAccountNumber('76940512036')).toBe('7694.05.12036');
    expect(formatAccountNumber(null)).toBe('');
  });
});

describe('An incomplete answer from Skatteetaten', () => {
  it('is complete only when nothing is missing from the parts asked about', () => {
    expect(isComplete({ mangler: [] }, ['krav'])).toBe(true);
    expect(isComplete({}, ['krav', 'innbetalinger', 'utbetalinger'])).toBe(true);

    const shielded = { mangler: [{ omraade: 'krav', aarsak: 'skjermet' }] } as const;
    expect(isComplete({ mangler: [...shielded.mangler] }, ['krav'])).toBe(false);
    expect(isComplete({ mangler: [...shielded.mangler] }, ['innbetalinger'])).toBe(true);
    expect(isComplete({ mangler: [...shielded.mangler] }, ['utbetalinger', 'krav'])).toBe(false);
  });
});

describe('inferCashFlowTypeForKrav', () => {
  it.each([
    ['merverdiavgift', 'Merverdiavgift', 'mva_oppgjor'],
    ['forskuddstrekk', 'Forskuddstrekk', 'forskuddstrekk'],
    ['arbeidsgiveravgift', 'Arbeidsgiveravgift', 'arbeidsgiveravgift_oppgjor'],
    ['forskuddsskatt', 'Forskuddsskatt', 'forskuddsskatt'],
    ['ukjent', 'Value added tax', 'mva_oppgjor'],
    ['ukjent', 'Tax deduction', 'forskuddstrekk'],
    ['ukjent', "Employer's national insurance contributions", 'arbeidsgiveravgift_oppgjor'],
    ['ukjent', 'Advance tax', 'forskuddsskatt'],
    ['restskatt', 'Restskatt 2025', 'skatt_oppgjor'],
  ])('reads %s (%s) as %s', (kravtype, beskrivelse, expected) => {
    expect(inferCashFlowTypeForKrav({ kravtype, beskrivelse })).toBe(expected);
  });
});
