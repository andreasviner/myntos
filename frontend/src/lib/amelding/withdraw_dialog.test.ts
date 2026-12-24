import { describe, expect, it } from 'vitest';

import { buildWithdrawElsewherePayload } from './withdraw_dialog';

describe('A-melding withdraw-elsewhere dialog payload builder', () => {
  it('builds confirm_not_filed_at_skatteetaten payload when user selects not sent', () => {
    expect(buildWithdrawElsewherePayload('not_sent', '')).toEqual({
      ok: true,
      payload: { confirm_not_filed_at_skatteetaten: true },
    });
    expect(buildWithdrawElsewherePayload('not_sent', 'ignored-value')).toEqual({
      ok: true,
      payload: { confirm_not_filed_at_skatteetaten: true },
    });
  });

  it('builds replacement_meldings_id payload when user selects sent with a valid ID', () => {
    expect(buildWithdrawElsewherePayload('sent', '  A02-2026-01_abc.1  ')).toEqual({
      ok: true,
      payload: { replacement_meldings_id: 'A02-2026-01_abc.1' },
    });
  });

  it('requires a meldings-ID when sent is chosen and validates characters', () => {
    const missingNb = buildWithdrawElsewherePayload('sent', '   ', false);
    expect(missingNb.ok).toBe(false);
    if (!missingNb.ok) expect(missingNb.error).toContain('meldings-ID');

    const missingEn = buildWithdrawElsewherePayload('sent', '', true);
    expect(missingEn.ok).toBe(false);
    if (!missingEn.ok) expect(missingEn.error).toContain('meldings-ID');

    const badChars = buildWithdrawElsewherePayload('sent', 'bad id/123', false);
    expect(badChars.ok).toBe(false);
    if (!badChars.ok) expect(badChars.error).toContain('bokstaver');
  });

  it('refuses submission when neither radio option has been chosen', () => {
    const emptyNb = buildWithdrawElsewherePayload('', '', false);
    expect(emptyNb.ok).toBe(false);
    if (!emptyNb.ok) expect(emptyNb.error).toContain('Skatteetaten');

    const emptyEn = buildWithdrawElsewherePayload('', '', true);
    expect(emptyEn.ok).toBe(false);
    if (!emptyEn.ok) expect(emptyEn.error).toContain('Skatteetaten');
  });
});
