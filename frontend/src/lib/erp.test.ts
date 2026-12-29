import { describe, expect, it } from 'vitest';
import type { CrmDeal } from './api_erp';
import {
  capacityTone,
  computeShiftPreviewHours,
  formatShortWeekdayDate,
  formatStockQty,
  groupDealsByStage,
  isActivityOverdue,
  mondayOfIsoWeek,
  shiftIsoWeek,
  stockHealthBadge,
} from './erp';
import {
  parseAssociationMemberDraft,
  parseCrmDealForm,
  parseDonorGiftDraft,
  parseMomskompInputs,
} from './forening_crm_forms';

describe('erp pure helpers', () => {
  it('classifies stock health badges for empty, low-stock, and healthy rows', () => {
    expect(stockHealthBadge({ on_hand_qty: '0.000', below_reorder: true })).toEqual({
      label: 'Tomt på lager',
      tone: 'danger',
    });
    expect(stockHealthBadge({ on_hand_qty: '3.000', below_reorder: true })).toEqual({
      label: 'Lav beholdning',
      tone: 'warn',
    });
    expect(stockHealthBadge({ on_hand_qty: '12.500', below_reorder: false })).toEqual({
      label: 'På lager',
      tone: 'ok',
    });
    expect(formatStockQty('12.500')).toBe('12,5');
    expect(formatStockQty('10.000')).toBe('10');
    expect(formatStockQty('-0.000')).toBe('0');
    expect(formatStockQty('-0.0001')).toBe('0');
    expect(formatStockQty('1.0005')).toBe('1,001');
    expect(formatStockQty('-0.0005')).toBe('-0,001');
    expect(formatStockQty('9.9999')).toBe('10');
    expect(stockHealthBadge({ on_hand_qty: '-0.000', below_reorder: false })).toEqual({
      label: 'Tomt på lager',
      tone: 'danger',
    });
    expect(stockHealthBadge({ on_hand_qty: '-2.500', below_reorder: false })).toEqual({
      label: 'Tomt på lager',
      tone: 'danger',
    });
  });

  it('groups CRM deals into ordered pipeline columns', () => {
    const baseDeal = (id: number, stage: CrmDeal['stage']): CrmDeal => ({
      id,
      company_id: 1,
      party_id: null,
      party_name: null,
      contact_id: null,
      contact_name: null,
      title: `Deal ${id}`,
      stage,
      value_nok: '10000.00',
      probability_percent: 50,
      weighted_value_nok: '5000.00',
      expected_close_date: null,
      quote_id: null,
      quote_number: null,
      owner_user_id: null,
      lost_reason: null,
      notes: null,
      created_at: '2026-03-01T10:00:00Z',
      updated_at: '2026-03-01T10:00:00Z',
    });

    const columns = groupDealsByStage([
      baseDeal(1, 'forhandling'),
      baseDeal(2, 'ny'),
      baseDeal(3, 'vunnet'),
      baseDeal(4, 'ny'),
    ]);
    expect(columns.map((c) => c.stage)).toEqual([
      'ny',
      'kontaktet',
      'tilbud_sendt',
      'forhandling',
      'vunnet',
      'tapt',
    ]);
    expect(columns[0]?.deals.map((d) => d.id)).toEqual([2, 4]);
    expect(columns[3]?.deals.map((d) => d.id)).toEqual([1]);
    expect(columns[4]?.deals.map((d) => d.id)).toEqual([3]);
  });

  it('flags only open past-due CRM activities as overdue', () => {
    expect(isActivityOverdue({ completed: false, due_date: '2026-03-09' }, '2026-03-10')).toBe(true);
    expect(isActivityOverdue({ completed: false, due_date: '2026-03-10' }, '2026-03-10')).toBe(false);
    expect(isActivityOverdue({ completed: true, due_date: '2026-03-01' }, '2026-03-10')).toBe(false);
    expect(isActivityOverdue({ completed: false, due_date: null }, '2026-03-10')).toBe(false);
  });

  it('computes net shift preview hours including overnight shifts', () => {
    expect(computeShiftPreviewHours('08:00', '16:00', 30)).toBe('7.50');
    expect(computeShiftPreviewHours('22:00', '06:00', 30)).toBe('7.50');
    expect(computeShiftPreviewHours('09:00', '13:00', 0)).toBe('4.00');
    expect(computeShiftPreviewHours('08:00', '08:30', 30)).toBeNull();
    expect(computeShiftPreviewHours('bad', '16:00', 0)).toBeNull();
  });

  it('snaps dates to ISO Monday, shifts weeks, and grades capacity utilization', () => {
    expect(mondayOfIsoWeek('2026-03-04')).toBe('2026-03-02'); // Wednesday -> Monday
    expect(mondayOfIsoWeek('2026-03-08')).toBe('2026-03-02'); // Sunday -> Monday
    // DST transition weeks (spring forward 2026-03-29, fall back 2026-10-25), leap year, and year boundary
    expect(mondayOfIsoWeek('2026-03-29')).toBe('2026-03-23');
    expect(shiftIsoWeek('2026-03-23', 1)).toBe('2026-03-30');
    expect(mondayOfIsoWeek('2026-10-25')).toBe('2026-10-19');
    expect(shiftIsoWeek('2026-10-19', 1)).toBe('2026-10-26');
    expect(mondayOfIsoWeek('2026-01-01')).toBe('2025-12-29');
    expect(mondayOfIsoWeek('2024-02-29')).toBe('2024-02-26');
    expect(formatShortWeekdayDate('2026-03-29')).toBe('Søn 29. mar');
    expect(formatShortWeekdayDate('2026-10-25')).toBe('Søn 25. okt');
    expect(mondayOfIsoWeek('2026-02-30')).toBe('2026-02-30');
    expect(shiftIsoWeek('not-a-date', 1)).toBe('not-a-date');
    expect(formatShortWeekdayDate('not-a-date')).toBe('not-a-date');
    expect(shiftIsoWeek('2026-03-02', 1)).toBe('2026-03-09');
    expect(shiftIsoWeek('2026-03-02', -1)).toBe('2026-02-23');
    expect(formatShortWeekdayDate('2026-03-02')).toBe('Man 2. mar');

    expect(capacityTone('120.0', true)).toBe('overbooked');
    expect(capacityTone('92.0', false)).toBe('high');
    expect(capacityTone('70.0', false)).toBe('normal');
    expect(capacityTone('20.0', false)).toBe('low');
  });

  it('rejects missing required fields and negative amounts in forening and CRM form parsers', () => {
    expect(
      parseAssociationMemberDraft({
        fullName: '   ',
        memberNumber: '',
        email: '',
        tierName: 'Ordinær',
        annualDuesRaw: '450',
        joinedOn: '2026-01-01',
      }).ok,
    ).toBe(false);
    expect(
      parseAssociationMemberDraft({
        fullName: 'Ola',
        memberNumber: '',
        email: '',
        tierName: 'Ordinær',
        annualDuesRaw: '-50',
        joinedOn: '2026-01-01',
      }).ok,
    ).toBe(false);

    expect(
      parseDonorGiftDraft({
        donorName: '',
        donorIdMasked: '',
        giftDate: '2026-05-01',
        amountRaw: '500',
        taxDeductible: true,
        notes: '',
      }).ok,
    ).toBe(false);
    expect(
      parseDonorGiftDraft({
        donorName: 'Kari',
        donorIdMasked: '',
        giftDate: '2026-05-01',
        amountRaw: '0,00',
        taxDeductible: true,
        notes: '',
      }).ok,
    ).toBe(false);
    expect(parseMomskompInputs({ deductionsRaw: '-100', overrideRaw: '' }).ok).toBe(false);
    expect(parseMomskompInputs({ deductionsRaw: '0', overrideRaw: '-1' }).ok).toBe(false);

    const emptyTitle = new FormData();
    emptyTitle.set('title', '  ');
    emptyTitle.set('stage', 'ny');
    emptyTitle.set('value_nok', '100');
    expect(parseCrmDealForm(emptyTitle).ok).toBe(false);

    const negDeal = new FormData();
    negDeal.set('title', 'Avtale');
    negDeal.set('stage', 'ny');
    negDeal.set('value_nok', '-10');
    expect(parseCrmDealForm(negDeal).ok).toBe(false);

    const messyDeal = new FormData();
    messyDeal.set('title', 'Avtale');
    messyDeal.set('stage', 'ukjent_fase');
    messyDeal.set('value_nok', '500');
    messyDeal.set('party_id', 'bad');
    messyDeal.set('contact_id', '0');
    messyDeal.set('quote_id', '-5');
    const parsedMessy = parseCrmDealForm(messyDeal);
    expect(parsedMessy.ok).toBe(true);
    if (parsedMessy.ok) {
      expect(parsedMessy.value.stage).toBe('ny');
      expect(parsedMessy.value.party_id).toBeNull();
      expect(parsedMessy.value.contact_id).toBeNull();
      expect(parsedMessy.value.quote_id).toBeNull();
    }
  });
});
