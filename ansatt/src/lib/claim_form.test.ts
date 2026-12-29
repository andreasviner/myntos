import { describe, expect, it } from 'vitest';

import { buildSelfClaimPayload, shouldAutoAttachReceipt } from './claim_form';

describe('ansatt self-service claim form builder', () => {
  it('emits backend ItemKind kjoring (never bilgodtgjorelse) for mileage claims', () => {
    const res = buildSelfClaimPayload({
      claimType: 'reiseregning',
      title: 'Kundemøte Bergen',
      itemKind: 'kjoring',
      occurredOn: '2026-08-14',
      description: 'Oslo til Bergen tur-retur',
      amountRaw: '',
      kmRaw: '1.200,5 km',
      diettType: '',
    });

    expect(res).toEqual({
      ok: true,
      payload: {
        claim_type: 'reiseregning',
        title: 'Kundemøte Bergen',
        items: [
          {
            item_kind: 'kjoring',
            occurred_on: '2026-08-14',
            description: 'Oslo til Bergen tur-retur',
            km: '1200.5',
          },
        ],
      },
    });
  });

  it('builds utlegg and diett payloads and rejects missing required fields', () => {
    const utlegg = buildSelfClaimPayload({
      claimType: 'utlegg',
      title: 'Parkering',
      itemKind: 'utlegg',
      occurredOn: '2026-08-14',
      description: 'P-hus sentrum',
      amountRaw: '1 250,50 kr',
      kmRaw: '',
      diettType: '',
    });
    expect(utlegg).toEqual({
      ok: true,
      payload: {
        claim_type: 'utlegg',
        title: 'Parkering',
        items: [
          {
            item_kind: 'utlegg',
            occurred_on: '2026-08-14',
            description: 'P-hus sentrum',
            gross_amount: '1250.50',
          },
        ],
      },
    });

    const diett = buildSelfClaimPayload({
      claimType: 'reiseregning',
      title: 'Dagstur',
      itemKind: 'diett',
      occurredOn: '2026-08-14',
      description: 'Dagsreise',
      amountRaw: '',
      kmRaw: '',
      diettType: 'dagsreise_6_12',
    });
    expect(diett).toEqual({
      ok: true,
      payload: {
        claim_type: 'reiseregning',
        title: 'Dagstur',
        items: [
          {
            item_kind: 'diett',
            occurred_on: '2026-08-14',
            description: 'Dagsreise',
            diett_type: 'dagsreise_6_12',
            quantity: 1,
          },
        ],
      },
    });

    const badDiett = buildSelfClaimPayload({
      claimType: 'reiseregning',
      title: 'Dagstur',
      itemKind: 'diett',
      occurredOn: '2026-08-14',
      description: 'Dagsreise',
      amountRaw: '',
      kmRaw: '',
      diettType: '   ',
    });
    expect(badDiett).toMatchObject({ ok: false, focusField: 'diett' });

    const badKm = buildSelfClaimPayload({
      claimType: 'reiseregning',
      title: 'Kjøring',
      itemKind: 'kjoring',
      occurredOn: '2026-08-14',
      description: 'Møte',
      amountRaw: '',
      kmRaw: '0',
      diettType: '',
    });
    expect(badKm).toMatchObject({ ok: false, focusField: 'km' });
  });

  it('never attempts receipt auto-attach on unbooked draft claims (prevents guaranteed 409)', () => {
    const file = new File(['%PDF'], 'kvittering.pdf', { type: 'application/pdf' });
    expect(shouldAutoAttachReceipt({ id: 42, can_attach_receipt: false }, file)).toBe(false);
    expect(shouldAutoAttachReceipt({ id: 42, can_attach_receipt: true }, null)).toBe(false);
    expect(shouldAutoAttachReceipt({ id: 0, can_attach_receipt: true }, file)).toBe(false);
    expect(shouldAutoAttachReceipt({ id: 42, can_attach_receipt: true }, file)).toBe(true);
  });
});
