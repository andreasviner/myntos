import { describe, expect, it } from 'vitest';
import { banker, formaterBelop, formaterKr, formaterOre, SJEKKET } from '../data/bankpriser';
import { computeBankSummary, matchesBankFilter, sortBanks } from './bankpriser';

describe('bankpriser dataset invariants', () => {
  it('uses unique ids, valid https source links, and consistent kid/ocr flags', () => {
    const ids = new Set<string>();
    for (const b of banker) {
      expect(ids.has(b.id)).toBe(false);
      ids.add(b.id);
      expect(b.kilde.startsWith('https://')).toBe(true);
      if (b.ocr.kilde) {
        expect(b.ocr.kilde.startsWith('https://')).toBe(true);
      }
      expect(b.kid).toBe(b.ocr.stottet);
      expect(b.sjekket).toBe(SJEKKET);
      expect(b.detaljer.length).toBeGreaterThan(0);

      if (b.ocr.stottet) {
        expect(b.ocr.maned).not.toBeNull();
        expect(b.ocr.etablering).not.toBeNull();
        expect(b.ocr.perKid).not.toBeNull();
        expect(b.ocr.detaljer && b.ocr.detaljer.length > 0).toBe(true);
      } else {
        expect(b.ocr.maned).toBeNull();
        expect(b.ocr.perKid).toBeNull();
      }
    }
  });

  it('contains no em dashes or stress accents on en/ett in Norwegian copy', () => {
    const serialized = JSON.stringify(banker);
    expect(serialized).not.toContain('\u2014');
    expect(serialized).not.toMatch(/\b[Éé]n\b|\b[Éé]tt\b/);
  });

  it('formats whole and fractional NOK values consistently', () => {
    expect(formaterKr({ nok: 0 })).toBe('0 kr');
    expect(formaterKr({ nok: null })).toBe('Ikke oppgitt');
    expect(formaterKr({ nok: 1500 })).toBe('1\u00a0500 kr');
    expect(formaterBelop(85)).toBe('85 kr');
    expect(formaterBelop(2.25)).toBe('2,25 kr');
    expect(formaterOre(2)).toBe('2,00 kr');
    expect(formaterOre(2.25)).toBe('2,25 kr');
    expect(formaterOre(0)).toBe('0 kr');
  });
});

describe('bankpriser sorting, filtering, and summary stats', () => {
  it('sorts by API price ascending by default and keeps unsupported banks last in both directions', () => {
    const asc = sortBanks(banker, 'api', 'asc');
    expect(asc[0]?.id).toBe('bn-bank');
    expect(asc[asc.length - 1]?.id).toBe('lunar');

    const desc = sortBanks(banker, 'api', 'desc');
    expect(desc[0]?.id).toBe('danske-bank');
    expect(desc[desc.length - 1]?.id).toBe('lunar');
  });

  it('sorts by OCR price with supported banks first and cheapest monthly/per-KID first', () => {
    const asc = sortBanks(banker, 'ocr', 'asc');
    expect(asc[0]?.id).toBe('folio');
    expect(asc[1]?.id).toBe('cultura');
    expect(asc[asc.length - 1]?.id).toBe('lunar');

    const desc = sortBanks(banker, 'ocr', 'desc');
    expect(desc[0]?.id).toBe('danske-bank');
    expect(desc[desc.length - 1]?.id).toBe('lunar');
  });

  it('filters correctly by KID/OCR and zero setup', () => {
    const onlyKid = banker.filter((b) => matchesBankFilter(b, 'kid'));
    expect(onlyKid.every((b) => b.ocr.stottet)).toBe(true);
    expect(onlyKid.some((b) => b.id === 'lunar')).toBe(false);

    const zeroSetup = banker.filter((b) => matchesBankFilter(b, 'gratis-oppstart'));
    expect(zeroSetup.every((b) => b.oppstart.nok === 0)).toBe(true);
    expect(zeroSetup.length).toBeGreaterThanOrEqual(4);
  });

  it('computes accurate summary ranges from the dataset', () => {
    const stats = computeBankSummary(banker);
    expect(stats.totalCount).toBe(banker.length);
    expect(stats.apiMin).toBe(89);
    expect(stats.apiMax).toBe(550);
    expect(stats.ocrMonthlyMin).toBe(0);
    expect(stats.ocrMonthlyPaidMin).toBe(80);
    expect(stats.ocrMonthlyMax).toBe(130);
    expect(stats.ocrSetupMin).toBe(0);
    expect(stats.ocrSetupPaidMin).toBe(300);
    expect(stats.ocrSetupMax).toBe(1645);
    expect(stats.ocrPerKidMin).toBe(1);
    expect(stats.ocrPerKidMax).toBe(2.75);
    expect(stats.withoutKidBanks.map((b) => b.id)).toEqual(['lunar']);
  });

  it('handles empty bank arrays safely without Infinity or NaN', () => {
    const empty = computeBankSummary([]);
    expect(empty.totalCount).toBe(0);
    expect(empty.apiMin).toBe(0);
    expect(empty.apiMax).toBe(0);
    expect(empty.apiRatioNb).toBe('0');
    expect(empty.ocrMonthlyMin).toBe(0);
    expect(empty.ocrSetupMax).toBe(0);
    expect(empty.withoutKidBanks).toEqual([]);
  });
});
