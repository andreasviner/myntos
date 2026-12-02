import { describe, expect, it } from 'vitest';

import type { AutopostAuditEntry, ChatActionProposal } from './api_autopost';
import {
  actionConfirmButtonLabel,
  actionOpenLinkLabel,
  actionTypeLabel,
  codingSourceLabel,
  confidencePercent,
  decisionLabel,
  extractActionPreviewRows,
  filterAuditEntries,
  normaliseMoneyInput,
  percentToConfidenceDecimal,
  ruleMatcherSummary,
  sourceKindLabel,
  validateRuleDraft,
} from './autopost';

describe('autopost helpers', () => {
  it('converts between decimal confidence and clamped percentages', () => {
    expect(confidencePercent('0.920')).toBe(92);
    expect(confidencePercent('0.990')).toBe(99);
    expect(confidencePercent('bad')).toBe(0);

    expect(percentToConfidenceDecimal(92)).toBe('0.920');
    expect(percentToConfidenceDecimal(30)).toBe('0.500');
    expect(percentToConfidenceDecimal(120)).toBe('1.000');
  });

  it('formats Norwegian labels for decisions, coding sources, and channels', () => {
    expect(decisionLabel('bokfort')).toBe('Bokført');
    expect(decisionLabel('holdt_tilbake')).toBe('Holdt tilbake');
    expect(decisionLabel('feilet')).toBe('Feilet');

    expect(codingSourceLabel('regel')).toBe('Leverandørregel');
    expect(codingSourceLabel('ki')).toBe('KI-forslag');
    expect(codingSourceLabel('blandet')).toBe('Regel + KI');
    expect(codingSourceLabel(null)).toBe('Ikke kontert');

    expect(sourceKindLabel('ehf')).toBe('EHF');
    expect(sourceKindLabel('epost')).toBe('E-post');
  });

  it('summarises rule matchers cleanly including EHF line keywords', () => {
    expect(
      ruleMatcherSummary({
        supplier_orgnr: '915933149',
        supplier_name_contains: null,
        line_keyword: 'frakt',
      }),
    ).toBe('Orgnr 915 933 149 · EHF-linje inneholder «frakt»');

    expect(
      ruleMatcherSummary({
        supplier_orgnr: null,
        supplier_name_contains: 'Telenor',
        line_keyword: null,
      }),
    ).toBe('Navn inneholder «Telenor»');
  });

  it('validates rule draft inputs and rejects empty matchers or invalid orgnr', () => {
    expect(
      validateRuleDraft({
        priority: '100',
        supplierOrgnr: '',
        supplierNameContains: '',
        lineKeyword: '',
        accountNumber: '6810',
        taxCode: '1',
        maxAmountNok: '',
      }),
    ).toContain('Oppgi minst');

    expect(
      validateRuleDraft({
        priority: '100',
        supplierOrgnr: '12345',
        supplierNameContains: '',
        lineKeyword: '',
        accountNumber: '6810',
        taxCode: '1',
        maxAmountNok: '',
      }),
    ).toContain('9 sifre');

    expect(
      validateRuleDraft({
        priority: '50',
        supplierOrgnr: '915 933 149',
        supplierNameContains: '',
        lineKeyword: 'lisens',
        accountNumber: '6810',
        taxCode: '1',
        maxAmountNok: '15000,50',
      }),
    ).toBeNull();
  });

  it('normalises Norwegian money strings to dot-decimal strings', () => {
    expect(normaliseMoneyInput('25 000,00')).toBe('25000.00');
    expect(normaliseMoneyInput('1250.5')).toBe('1250.5');
    expect(normaliseMoneyInput('0')).toBeNull();
    expect(normaliseMoneyInput('-10')).toBeNull();
    expect(normaliseMoneyInput('abc')).toBeNull();
  });

  it('filters audit entries by decision, source kind, and search term', () => {
    const entries: AutopostAuditEntry[] = [
      {
        id: 1,
        company_id: 1,
        source_kind: 'ehf',
        source_id: 10,
        supplier_name: 'Telenor Norge AS',
        amount_nok: '1250.00',
        decision: 'bokfort',
        confidence: '0.970',
        coding_source: 'regel',
        reason: 'Bokført automatisk som leverandørfaktura',
        transaction_pk: 55,
        supplier_invoice_id: 12,
        matched_rule_id: 3,
        created_at: '2026-05-01T10:00:00Z',
      },
      {
        id: 2,
        company_id: 1,
        source_kind: 'epost',
        source_id: 11,
        supplier_name: 'Ukjent Leverandør AS',
        amount_nok: '50000.00',
        decision: 'holdt_tilbake',
        confidence: '0.000',
        coding_source: 'regel',
        reason: 'Beløpet overstiger maksgrensen for automatisk bokføring',
        transaction_pk: null,
        supplier_invoice_id: null,
        matched_rule_id: null,
        created_at: '2026-05-02T10:00:00Z',
      },
    ];

    expect(filterAuditEntries(entries, { decision: 'bokfort' })).toHaveLength(1);
    expect(filterAuditEntries(entries, { sourceKind: 'epost' })).toHaveLength(1);
    expect(filterAuditEntries(entries, { search: 'maksgrensen' })).toHaveLength(1);
    expect(filterAuditEntries(entries, { decision: 'feilet' })).toHaveLength(0);
  });

  it('formats KI chat action labels and preview rows for invoice, manual voucher, and cashflow', () => {
    expect(actionTypeLabel('utkast_faktura')).toBe('Fakturautkast');
    expect(actionConfirmButtonLabel('utkast_faktura')).toBe('Bekreft og opprett utkast');
    expect(actionConfirmButtonLabel('utkast_manuelt_bilag')).toBe('Bekreft og bokfør');
    expect(actionOpenLinkLabel('tilbud_utkast')).toBe('Åpne tilbudsutkast');

    const invoiceProposal: ChatActionProposal = {
      action_id: 7,
      action_type: 'utkast_faktura',
      title: 'Fakturautkast til Nordlys AS',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: '15000.00',
      warnings: [],
      payload: {
        buyer_name: 'Nordlys AS',
        due_days: 14,
        lines: [{ description: 'Rådgivning', quantity: '10', unit_price: '1200.00', tax_code: '3' }],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const invRows = extractActionPreviewRows(invoiceProposal);
    expect(invRows).toHaveLength(2);
    expect(invRows[0]?.amount).toBe('Nordlys AS');
    expect(invRows[1]?.label).toBe('Rådgivning');

    const manualProposal: ChatActionProposal = {
      action_id: 8,
      action_type: 'utkast_manuelt_bilag',
      title: 'Omklassifisering',
      summary: 'Manuelt bilag',
      requires_confirmation: true,
      preview_total: '2500.00',
      warnings: [],
      payload: {
        occurred_on: '2026-04-15',
        description: 'Flytt kostnad',
        lines: [
          { account_number: '6810', debit: '2500.00', credit: '0.00', description: 'Programvare' },
          { account_number: '6800', debit: '0.00', credit: '2500.00', description: 'Korreksjon' },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const mvRows = extractActionPreviewRows(manualProposal);
    expect(mvRows).toHaveLength(3);
    expect(mvRows[1]?.label).toBe('Konto 6810');
    expect(mvRows[1]?.amount).toContain('D ');
    expect(mvRows[2]?.amount).toContain('K ');
  });
});
