import { describe, expect, it } from 'vitest';

import {
  parseMailBookingMode,
  parseMailPaymentMethod,
  parsePaidByRole,
  privateOutlayHintText,
} from './mottak_booking_mode';
import { resolvePrivateOutlayContra } from './mottak_posting_preview';

describe('mottak_booking_mode helpers', () => {
  it('parses booking mode, payment method, and payer role safely', () => {
    expect(parseMailBookingMode('private_outlay')).toBe('private_outlay');
    expect(parseMailBookingMode('supplier_invoice')).toBe('supplier_invoice');
    expect(parseMailBookingMode('paid')).toBe('paid');
    expect(parseMailBookingMode('unknown')).toBe('paid');

    expect(parseMailPaymentMethod('kredittkort')).toBe('kredittkort');
    expect(parseMailPaymentMethod('kontant')).toBe('kontant');
    expect(parseMailPaymentMethod('bank')).toBe('bank');

    expect(parsePaidByRole('ansatt')).toBe('ansatt');
    expect(parsePaidByRole('eier')).toBe('eier');
  });

  it('resolves private-outlay contra accounts for ENK vs AS', () => {
    expect(resolvePrivateOutlayContra('ENK', 'eier').accountNumber).toBe('2060');
    expect(resolvePrivateOutlayContra('ENK', 'ansatt').accountNumber).toBe('2910');
    expect(resolvePrivateOutlayContra('AS', 'eier').accountNumber).toBe('2915');
    expect(resolvePrivateOutlayContra('AS', 'ansatt').accountNumber).toBe('2910');
    expect(resolvePrivateOutlayContra('AS', null).accountNumber).toBe('2910');

    expect(privateOutlayHintText('ENK', 'eier')).toContain('2060 Privatkonto');
    expect(privateOutlayHintText('AS', 'eier')).toContain('2915 Kortsiktig gjeld til aksjonær');
    expect(privateOutlayHintText('AS', 'ansatt')).toContain('2910 Gjeld til ansatte');
  });
});
