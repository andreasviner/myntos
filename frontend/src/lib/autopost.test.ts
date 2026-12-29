import { describe, expect, it } from 'vitest';

import { LANG_STORAGE_KEY } from './i18n';
import type { AutopostAuditEntry, ChatActionProposal } from './api_autopost';
import {
  actionConfirmButtonLabel,
  actionOpenLinkLabel,
  actionTypeLabel,
  clearDynamicSelectOptions,
  codingSourceLabel,
  computePreviewLineNet,
  confidencePercent,
  decisionLabel,
  ensureSelectOption,
  extractActionPreviewRows,
  filterAuditEntries,
  manualLineDirectionHint,
  normaliseMoneyInput,
  parseActionHashId,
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

    expect(actionTypeLabel('reverser_bilag')).toBe('Reversering av bilag');
    expect(actionConfirmButtonLabel('reverser_bilag')).toBe('Bekreft og reverser');
    expect(actionOpenLinkLabel('reversering')).toBe('Åpne reverseringsbilag');

    const reversalProposal: ChatActionProposal = {
      action_id: 9,
      action_type: 'reverser_bilag',
      title: 'Reverser bilag 2026-0033',
      summary: 'Oppretter motpostering (reversering) av bilag 2026-0033.',
      requires_confirmation: true,
      preview_total: '89.00',
      warnings: [],
      payload: {
        voucher_id: 5387,
        voucher_number: '2026-0033',
        journal: 'KONTANT',
        occurred_on: '2026-12-08',
        description: 'Kjøp av kaffe hos Starbucks',
        explanation: 'Feilført testbilag',
        lines: [
          {
            account_number: '1920',
            account_description: 'Bankinnskudd',
            debit: '89.00',
            credit: '0.00',
            tax_code: null,
          },
          {
            account_number: '7790',
            account_description: 'Annen driftskostnad',
            debit: '0.00',
            credit: '71.20',
            tax_code: '1',
          },
          {
            account_number: '2710',
            account_description: 'Inngående merverdiavgift',
            debit: '0.00',
            credit: '17.80',
            tax_code: null,
          },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const revRows = extractActionPreviewRows(reversalProposal);
    expect(revRows).toHaveLength(5);
    expect(revRows[0]?.label).toBe('Originalbilag');
    expect(revRows[0]?.amount).toBe('2026-0033');
    expect(revRows[1]?.label).toBe('Begrunnelse');
    expect(revRows[2]?.label).toBe('Konto 1920');
    expect(revRows[2]?.amount).toContain('D ');
    expect(revRows[3]?.detail).toContain('mva 1');
    expect(revRows[3]?.amount).toContain('K ');

    expect(actionTypeLabel('api_utfor')).toBe('Handling');
    expect(actionConfirmButtonLabel('api_utfor')).toBe('Godkjenn og utfør');
    expect(actionOpenLinkLabel('api_handling')).toBe('Åpne side');

    const apiProposal: ChatActionProposal = {
      action_id: 10,
      action_type: 'api_utfor',
      title: 'Endre fakturadato på faktura 2026-0048',
      summary: 'Flytter faktura 2026-0048 til 2026-01-15.',
      requires_confirmation: true,
      preview_total: null,
      warnings: [],
      payload: {
        method: 'POST',
        path: '/api/v1/companies/1/faktura/48/endre-dato',
        summary_rows: [
          { label: 'Opprinnelig faktura', detail: 'Nåværende dato 2026-12-11', value: '2026-0048' },
          { label: 'Ny fakturadato', detail: 'Forfall 2026-01-29', value: '2026-01-15' },
          { label: 'Kreditnota', detail: 'Bokføres 2026-12-11', value: '2026-0049' },
          { label: 'Ny faktura', detail: 'Nytt fakturanummer og ny KID', value: '2026-0050' },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const apiRows = extractActionPreviewRows(apiProposal);
    expect(apiRows).toHaveLength(4);
    expect(apiRows[0]?.label).toBe('Opprinnelig faktura');
    expect(apiRows[0]?.amount).toBe('2026-0048');
    expect(apiRows[3]?.label).toBe('Ny faktura');
    expect(apiRows[3]?.amount).toBe('2026-0050');
    expect(actionOpenLinkLabel('kreditnota')).toBe('Åpne kreditnota');
  });

  it('formats rich invoice draft preview rows and English action labels', () => {
    const richProposal: ChatActionProposal = {
      action_id: 11,
      action_type: 'utkast_faktura',
      title: 'Fakturautkast til Nordhavn Teknologi AS',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: '187500.00',
      warnings: [],
      payload: {
        buyer_name: 'Nordhavn Teknologi AS',
        buyer_orgnr: '910000020',
        buyer_address_line: 'Fjordveien 8',
        buyer_postal_code: '3183',
        buyer_city: 'Horten',
        buyer_reference: 'Kari Nordmann / Studentprosjekt',
        issue_date: '2026-12-16',
        due_date: '2026-12-30',
        delivery_date: '2026-11-24',
        delivery_place: 'Trondheim',
        bank_account: '1506.20.33166 (Sponset)',
        note: 'Sponsoravtale 2027',
        lines: [
          {
            description: 'Hovedsponsor Studentprosjekt',
            quantity: '1',
            unit_price: '150000.00',
            discount_percent: '10',
            tax_code: '3',
          },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const rows = extractActionPreviewRows(richProposal);
    const byLabel = new Map(rows.map((r) => [r.label, r]));
    expect(byLabel.get('Kunde')?.amount).toBe('Nordhavn Teknologi AS');
    expect(byLabel.get('Kunde')?.detail).toContain('910 000 020');
    expect(byLabel.get('Kunde')?.detail).toContain('Fjordveien 8');
    expect(byLabel.get('Kunde')?.detail).toContain('3183 Horten');
    expect(byLabel.get('Faktura og forfall')?.detail).toContain('16. des. 2026');
    expect(byLabel.get('Faktura og forfall')?.amount).toContain('30. des. 2026');
    expect(byLabel.get('Levering')?.amount).toBe('24. nov. 2026');
    expect(byLabel.get('Levering')?.detail).toBe('Trondheim');
    expect(byLabel.get('Referanse')?.detail).toContain('Kari Nordmann / Studentprosjekt');
    expect(byLabel.get('Betales til')?.amount).toBe('1506.20.33166 (Sponset)');
    expect(byLabel.get('Merknad')?.detail).toBe('Sponsoravtale 2027');
    expect(byLabel.get('Hovedsponsor Studentprosjekt')?.detail).toContain('10 % rabatt');

    // Verify English locale rendering for labels and rich invoice preview rows.
    const prevWindow = (globalThis as { window?: unknown }).window;
    try {
      const store = new Map<string, string>([[LANG_STORAGE_KEY, 'en']]);
      (globalThis as { window?: unknown }).window = {
        localStorage: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => store.set(k, v),
          removeItem: (k: string) => store.delete(k),
          clear: () => store.clear(),
          key: () => null,
          length: 1,
        },
      };
      expect(actionTypeLabel('utkast_faktura')).toBe('Invoice draft');
      expect(actionConfirmButtonLabel('api_utfor')).toBe('Approve and execute');
      expect(actionOpenLinkLabel('kreditnota')).toBe('Open credit note');
      const enRows = extractActionPreviewRows(richProposal);
      const enByLabel = new Map(enRows.map((r) => [r.label, r]));
      expect(enByLabel.get('Customer')?.amount).toBe('Nordhavn Teknologi AS');
      expect(enByLabel.get('Dates')?.detail).toContain('Invoice date');
      expect(enByLabel.get('Delivery')?.detail).toBe('Trondheim');
      expect(enByLabel.get('Pay to')?.amount).toBe('1506.20.33166 (Sponset)');
      expect(enByLabel.get('Hovedsponsor Studentprosjekt')?.detail).toContain('10% discount');
    } finally {
      if (prevWindow === undefined) {
        delete (globalThis as { window?: unknown }).window;
      } else {
        (globalThis as { window?: unknown }).window = prevWindow;
      }
    }
  });

  it('shows account names and subtle direction hints on manual voucher cards', () => {
    expect(manualLineDirectionHint('1920', true)).toBe('Inn på bank');
    expect(manualLineDirectionHint('1920', false)).toBe('Ut fra bank');
    expect(manualLineDirectionHint('1900', true)).toBe('Inn i kasse');
    expect(manualLineDirectionHint('2400', true)).toBe('Reduserer gjeld');
    expect(manualLineDirectionHint('2400', false)).toBe('Øker gjeld');
    expect(manualLineDirectionHint('6810', true)).toBe('Øker kostnad');
    expect(manualLineDirectionHint('6810', false)).toBe('Reduserer kostnad');
    expect(manualLineDirectionHint('3000', false)).toBe('Øker inntekt');

    const proposal: ChatActionProposal = {
      action_id: 21,
      action_type: 'utkast_manuelt_bilag',
      title: 'Forslag til manuelt bilag: Betaling til leverandør',
      summary: 'Balansert manuelt bilag per 2026-12-21 på 335,00 kr (2 linjer).',
      requires_confirmation: true,
      preview_total: '335.00',
      warnings: [],
      payload: {
        occurred_on: '2026-12-21',
        description: 'Betaling til leverandør',
        lines: [
          {
            account_number: '1920',
            account_description: 'Bankinnskudd',
            debit: '335.00',
            credit: '0.00',
          },
          {
            account_number: '2400',
            account_description: 'Leverandørgjeld',
            debit: '0.00',
            credit: '335.00',
          },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const rows = extractActionPreviewRows(proposal);
    expect(rows[1]?.label).toBe('1920 Bankinnskudd');
    expect(rows[1]?.detail).toBe('Inn på bank');
    expect(rows[2]?.label).toBe('2400 Leverandørgjeld');
    expect(rows[2]?.detail).toBe('Øker gjeld');
  });

  it('parses KI chat action deep-link hashes strictly', () => {
    expect(parseActionHashId('#bilag-5365', 'bilag')).toBe(5365);
    expect(parseActionHashId('utkast-12', 'utkast')).toBe(12);
    expect(parseActionHashId('#faktura-42', 'faktura')).toBe(42);
    expect(parseActionHashId('#tilbud-4', 'tilbud')).toBe(4);
    expect(parseActionHashId('#bilag-0', 'bilag')).toBeNull();
    expect(parseActionHashId('#bilag-5365', 'utkast')).toBeNull();
    expect(parseActionHashId('#bilag-5365-extra', 'bilag')).toBeNull();
    expect(parseActionHashId('', 'bilag')).toBeNull();
  });

  it('computes exact BigInt preview line totals without float drift, NaN, or 1000x dot scaling', () => {
    expect(computePreviewLineNet('3', '0.10')).toBe('0.30');
    expect(computePreviewLineNet('1', '150000.00', '10')).toBe('135000.00');
    expect(computePreviewLineNet('2,5', '1 200,50', '0')).toBe('3001.25');
    // Canonical 3-decimal backend quantities/prices/discounts must NOT be multiplied by 1000 in Norwegian mode.
    expect(computePreviewLineNet('1.500', '100.00', '0')).toBe('150.00');
    expect(computePreviewLineNet('1.000', '250.00', '1.000')).toBe('247.50');
    expect(computePreviewLineNet('2.500', '1.500', '1.500')).toBe('3.69');
    expect(computePreviewLineNet('bad', '100.00')).toBeNull();

    const threeDecimalProposal: ChatActionProposal = {
      action_id: 98,
      action_type: 'utkast_faktura',
      title: 'Utkast',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: null,
      warnings: [],
      payload: {
        lines: [
          {
            description: 'Konsulenttimer',
            quantity: '1.500',
            unit_price: '100.00',
            discount_percent: '1.000',
            tax_code: '3',
          },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const threeDecRows = extractActionPreviewRows(threeDecimalProposal);
    expect(threeDecRows[0]?.detail).toContain('1 % rabatt');
    expect(threeDecRows[0]?.detail).not.toContain('1000 %');
    expect(threeDecRows[0]?.amount).toContain('148,50');

    const malformedProposal: ChatActionProposal = {
      action_id: 99,
      action_type: 'utkast_faktura',
      title: 'Utkast',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: null,
      warnings: [],
      payload: {
        lines: [{ description: 'Test', quantity: 'ugyldig', unit_price: '100', tax_code: '3' }],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const rows = extractActionPreviewRows(malformedProposal);
    expect(rows[0]?.amount).toBe('');
    expect(rows[0]?.amount).not.toContain('NaN');
  });

  it('preserves and cleans up non-standard options via ensureSelectOption', () => {
    interface FakeOpt {
      value: string;
      textContent: string;
      dataset: Record<string, string>;
      remove: () => void;
    }
    const opts: FakeOpt[] = [
      { value: '1', textContent: '1 · 25 %', dataset: {}, remove: () => {} },
    ];
    const prevDoc = (globalThis as { document?: unknown }).document;
    (globalThis as { document?: unknown }).document = {
      createElement: () => {
        const opt: FakeOpt = {
          value: '',
          textContent: '',
          dataset: {},
          remove() {
            const idx = opts.indexOf(opt);
            if (idx >= 0) opts.splice(idx, 1);
          },
        };
        return opt;
      },
    };
    try {
      const select = {
        value: '1',
        options: opts,
        append(opt: FakeOpt) {
          opts.push(opt);
        },
        querySelectorAll() {
          return opts.filter((o) => o.dataset.dynamicOption === 'true');
        },
      } as unknown as HTMLSelectElement;

      ensureSelectOption(select, '14', 'Kode 14');
      expect(select.value).toBe('14');
      expect(opts).toHaveLength(2);
      expect(opts[1]?.dataset.dynamicOption).toBe('true');

      clearDynamicSelectOptions(select);
      expect(opts).toHaveLength(1);
    } finally {
      if (prevDoc === undefined) delete (globalThis as { document?: unknown }).document;
      else (globalThis as { document?: unknown }).document = prevDoc;
    }
  });
});
