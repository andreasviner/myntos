import { describe, expect, it } from 'vitest';

import type { AmeldingPreview } from '../api';
import {
  AMELDING_DEFAULT_SEND_LABEL,
  AmeldingPreviewState,
  formatAmeldingSendLabel,
} from './preview_state';

function makePreview(year: number, month: number, submittable = true): AmeldingPreview {
  return {
    year,
    month,
    period: `${year}-${String(month).padStart(2, '0')}`,
    opplysningspliktig_orgnr: '938193045',
    virksomhet_orgnr: '938193046',
    submittable,
    findings: [],
    total_gross: '50000.00',
    total_forskuddstrekk: '15000.00',
    total_aga: '7050.00',
    expected_forskuddstrekk_due_date: `${year}-${String(month).padStart(2, '0')}-28`,
    expected_aga_due_date: `${year}-01-15`,
    payment_account: '76940524802',
    inntektsmottakere: [],
  } as unknown as AmeldingPreview;
}

const READY_CTX = {
  writable: true,
  systembrukerReady: true,
  markedElsewhere: false,
} as const;

describe('formatAmeldingSendLabel', () => {
  it('names the previewed month and year in Norwegian and English', () => {
    expect(formatAmeldingSendLabel(2026, 12, 'nb')).toBe('Send a-melding for desember 2026');
    expect(formatAmeldingSendLabel(2026, 12, 'en')).toBe('Submit a-melding for December 2026');
    expect(formatAmeldingSendLabel(2027, 1, 'nb')).toBe('Send a-melding for januar 2027');
    expect(formatAmeldingSendLabel(2027, 1, 'en')).toBe('Submit a-melding for January 2027');
    expect(AMELDING_DEFAULT_SEND_LABEL).toBe('Send a-melding til Skatteetaten');
  });
});

describe('AmeldingPreviewState', () => {
  it('clears the preview and disables send immediately when the period changes', () => {
    const state = new AmeldingPreviewState();
    const tokNov = state.beginPreview(2026, 11);
    expect(state.commitPreview(tokNov, makePreview(2026, 11))).toBe(true);
    expect(state.canSubmit(2026, 11, READY_CTX)).toBe(true);
    expect(state.targetForSubmit(2026, 11, READY_CTX)).toEqual({ year: 2026, month: 11 });

    // Even before invalidate() runs, a drifted input selector cannot send.
    expect(state.canSubmit(2026, 12, READY_CTX)).toBe(false);
    expect(state.targetForSubmit(2026, 12, READY_CTX)).toBeNull();

    // Changing the period invalidates the preview completely.
    state.invalidate();
    expect(state.currentPreview()).toBeNull();
    expect(state.canSubmit(2026, 11, READY_CTX)).toBe(false);
    expect(state.canSubmit(2026, 12, READY_CTX)).toBe(false);
    expect(state.targetForSubmit(2026, 12, READY_CTX)).toBeNull();

    // Fresh preview for December re-enables send strictly for December.
    const tokDec = state.beginPreview(2026, 12);
    expect(state.commitPreview(tokDec, makePreview(2026, 12))).toBe(true);
    expect(state.canSubmit(2026, 12, READY_CTX)).toBe(true);
    expect(state.targetForSubmit(2026, 12, READY_CTX)).toEqual({ year: 2026, month: 12 });
  });

  it('discards slow in-flight preview responses after a period change or newer preview', () => {
    const state = new AmeldingPreviewState();
    const slowNov = state.beginPreview(2026, 11);

    // User switches to December before November preview arrives.
    state.invalidate();
    expect(state.isCurrent(slowNov)).toBe(false);
    expect(state.commitPreview(slowNov, makePreview(2026, 11))).toBe(false);
    expect(state.currentPreview()).toBeNull();
    expect(state.canSubmit(2026, 11, READY_CTX)).toBe(false);

    // Overlapping previews: December starts after November.
    const older = state.beginPreview(2026, 10);
    const newer = state.beginPreview(2026, 12);
    expect(state.commitPreview(newer, makePreview(2026, 12))).toBe(true);
    expect(state.commitPreview(older, makePreview(2026, 10))).toBe(false);
    expect(state.currentPreview()?.month).toBe(12);
  });

  it('refuses submit when unsubmittable, marked elsewhere, lacking systembruker, or submitting', () => {
    const state = new AmeldingPreviewState();
    const tok = state.beginPreview(2026, 12);
    state.commitPreview(tok, makePreview(2026, 12, false));
    expect(state.canSubmit(2026, 12, READY_CTX)).toBe(false);

    const tok2 = state.beginPreview(2026, 12);
    state.commitPreview(tok2, makePreview(2026, 12, true));
    expect(state.canSubmit(2026, 12, { ...READY_CTX, writable: false })).toBe(false);
    expect(state.canSubmit(2026, 12, { ...READY_CTX, systembrukerReady: false })).toBe(false);
    expect(state.canSubmit(2026, 12, { ...READY_CTX, markedElsewhere: true })).toBe(false);

    state.setSubmitting(true);
    expect(state.canSubmit(2026, 12, READY_CTX)).toBe(false);
    state.setSubmitting(false);
    expect(state.canSubmit(2026, 12, READY_CTX)).toBe(true);
  });
});
