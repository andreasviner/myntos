/**
 * Local file classification and routing on /tidligere-program/.
 */

import { describe, expect, it } from 'vitest';

import { programBySlug } from './programs';
import { classifyHead, place, routeLabel, type UploadKind } from './uploadkind';

const encode = (text: string): Uint8Array => new TextEncoder().encode(text);

const SAFT = encode(
  '<?xml version="1.0" encoding="UTF-8"?>\n<!-- SAF-T fra Fiken -->\n' +
    '<n1:AuditFile xmlns:n1="urn:StandardAuditFile-Taxation-Financial:NO"><n1:Header>' +
    '<n1:AuditFileVersion>1.30</n1:AuditFileVersion>' +
    '<n1:SoftwareCompanyName> Fiken AS </n1:SoftwareCompanyName></n1:Header>',
);
const VISMA_SAFT = encode(
  '<?xml version="1.0" encoding="UTF-8"?><AuditFile><Header>' +
    '<SoftwareCompanyName>Visma Software AS</SoftwareCompanyName>' +
    '<SoftwareID>Visma eAccounting</SoftwareID></Header>',
);
const PDF = encode('%PDF-1.7\n%âãÏÓ');
const ZIP = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x14, 0x00]);
const CAMT = encode(
  '<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">',
);
const EHF = encode('<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">');
const SIE4 = encode('#FLAGGA 0\r\n#PROGRAM "Fortnox" 1.0\r\n#SIETYP 4\r\n');
const GBAT10 = encode('GBAT10;1;20250115;1;1;2025;1920;0;100,00;\n');
const TRIPLETEX_CSV = encode('Bilagsnummer;Bilagsår;Dato;Kontonummer;Beløp\n1;2026;2026-01-01;1920;100,00\n');

const fiken = programBySlug('fiken');
const tripletex = programBySlug('tripletex');

describe('classifyHead', () => {
  it('reads SAF-T files including SoftwareID from their header', () => {
    expect(classifyHead('saft-gard-2025.xml', SAFT)).toEqual({
      kind: 'saft',
      software: 'Fiken AS',
      softwareId: null,
    });
    expect(classifyHead('visma.xml', VISMA_SAFT)).toEqual({
      kind: 'saft',
      software: 'Visma Software AS',
      softwareId: 'Visma eAccounting',
    });
  });

  it('reads a UTF-16 SAF-T file by its byte order mark', () => {
    const text = '<?xml version="1.0" encoding="UTF-16"?><AuditFile>';
    const bytes = new Uint8Array(2 + text.length * 2);
    bytes.set([0xff, 0xfe]);
    for (let i = 0; i < text.length; i++) bytes[2 + i * 2] = text.charCodeAt(i);
    expect(classifyHead('saft.xml', bytes)).toEqual({
      kind: 'saft',
      software: null,
      softwareId: null,
    });
  });

  it('recognizes PDFs, ZIPs, Excel, SIE4, GBAT10, and Tripletex CSVs', () => {
    expect(classifyHead('Bilag.pdf', PDF)).toEqual({ kind: 'printout' });
    expect(classifyHead('SAF-T Financial_1_1.zip', ZIP)).toEqual({
      kind: 'zip',
      fikenExport: false,
      tripletexDump: false,
    });
    expect(classifyHead('fiken-komplett-gard.zip', ZIP)).toEqual({
      kind: 'zip',
      fikenExport: true,
      tripletexDump: false,
    });
    expect(classifyHead('Årsregnskap (2026) - Åpent.zip', ZIP)).toEqual({
      kind: 'zip',
      fikenExport: false,
      tripletexDump: true,
    });
    expect(classifyHead('kronel-dump-999888777-20260401.zip', ZIP)).toEqual({
      kind: 'zip',
      fikenExport: false,
      tripletexDump: false,
      kronelDump: true,
    });
    expect(classifyHead('myntos-dump-999888777-20260401.zip', ZIP)).toEqual({
      kind: 'zip',
      fikenExport: false,
      tripletexDump: false,
      myntosDump: true,
    });
    expect(classifyHead('fiken-regnskap-gard-2025.xlsx', ZIP)).toEqual({ kind: 'spreadsheet' });
    expect(classifyHead('fortnox.se', SIE4)).toEqual({ kind: 'sie4', software: 'Fortnox' });
    expect(classifyHead('mamut.gbat', GBAT10)).toEqual({ kind: 'gbat10' });
    expect(classifyHead('Kontospesifikasjon.csv', TRIPLETEX_CSV)).toEqual({
      kind: 'csv',
      tripletexCsv: true,
    });
  });

  it('names other XML by its document element and namespace', () => {
    expect(classifyHead('konto.xml', CAMT)).toEqual({
      kind: 'other-xml',
      element: 'Document',
      namespace: 'urn:iso:std:iso:20022:tech:xsd:camt.053.001.02',
    });
    expect(classifyHead('faktura.xml', EHF)).toEqual({
      kind: 'other-xml',
      element: 'Invoice',
      namespace: 'urn:oasis:names:specification:ubl:schema:xsd:Invoice-2',
    });
    expect(classifyHead('notat.txt', encode('Saldobalanse 2025'))).toEqual({ kind: 'unknown' });
    expect(classifyHead('halv.xml', encode('<?xml version="1.0"'))).toEqual({ kind: 'unknown' });
  });
});

describe('place', () => {
  const saft: UploadKind = { kind: 'saft', software: 'Fiken AS', softwareId: null };

  it('keeps a SAF-T file where it was dropped, and names the program it came from', () => {
    const placed = place('2025.xml', saft, 'saft', tripletex);
    expect(placed.box).toBe('saft');
    expect(placed.note).toBeNull();
    expect(placed.program?.slug).toBe('fiken');
    expect(place('2025.xml', saft, 'saft', fiken).program).toBeNull();
  });

  it('identifies Visma eAccounting from SoftwareID and Fortnox from SIE4', () => {
    expect(
      place(
        'visma.xml',
        { kind: 'saft', software: 'Visma Software AS', softwareId: 'Visma eAccounting' },
        'saft',
        null,
      ).program?.slug,
    ).toBe('visma-eaccounting');
    expect(place('export.se', { kind: 'sie4', software: 'Fortnox' }, 'saft', null).program?.slug).toBe(
      'fortnox',
    );
  });

  it('routes Tripletex CSV dumps and spreadsheets to the ledger upload', () => {
    const ttx = place(
      'Årsregnskap (2026) - Åpent.zip',
      { kind: 'zip', fikenExport: false, tripletexDump: true },
      'saft',
      null,
    );
    expect(ttx.box).toBe('saft');
    expect(ttx.program?.slug).toBe('tripletex');

    const xlsx = place('hovedbok.xlsx', { kind: 'spreadsheet' }, 'saft', null);
    expect(xlsx.box).toBe('saft');

    const kronel = place(
      'kronel-dump-999888777-20260401.zip',
      { kind: 'zip', fikenExport: false, tripletexDump: false, kronelDump: true },
      'saft',
      null,
    );
    expect(kronel.box).toBe('saft');
    expect(kronel.program?.slug).toBe('kronel');

    const myntos = place(
      'myntos-dump-999888777-20260401.zip',
      { kind: 'zip', fikenExport: false, tripletexDump: false, myntosDump: true },
      'saft',
      null,
    );
    expect(myntos.box).toBe('saft');
    expect(myntos.program?.slug).toBe('myntos-dump');
  });

  it('moves a ledger file dropped on the printout to the ledger upload', () => {
    const placed = place('2025.xml', saft, 'printout', tripletex);
    expect(placed.box).toBe('saft');
    expect(placed.note).toContain('lagt til regnskapsfilene over');
  });

  it('moves a printout dropped on the ledger box to Tripletex’s card, choosing Tripletex', () => {
    const placed = place('Bilag.pdf', { kind: 'printout' }, 'saft', null);
    expect(placed.box).toBe('printout');
    expect(placed.note).toContain('«Vedlegg fra Tripletex»');
    expect(placed.program?.slug).toBe('tripletex');
  });

  it('leaves a PDF out for a program whose printout Myntos does not read', () => {
    const placed = place('kvittering.pdf', { kind: 'printout' }, 'saft', fiken);
    expect(placed.box).toBeNull();
    expect(placed.note).toContain('ZIP-arkiv');
  });

  it('explains camt, EHF, and unknown files clearly', () => {
    const camt: UploadKind = {
      kind: 'other-xml',
      element: 'Document',
      namespace: 'urn:iso:std:iso:20022:tech:xsd:camt.053.001.02',
    };
    expect(place('konto.xml', camt, 'saft', null).note).toContain('kontoutskrift');
    const ehf: UploadKind = { kind: 'other-xml', element: 'Invoice', namespace: '' };
    expect(place('f.xml', ehf, 'saft', null).note).toContain('EHF-faktura');
    expect(place('x.bin', { kind: 'unknown' }, 'printout', null).note).toContain('ikke en PDF');
    expect(place('x.bin', { kind: 'unknown' }, 'saft', null).box).toBeNull();
  });

  it('formats Norwegian route badges', () => {
    expect(routeLabel('ledger_import')).toBe('Regnskap');
    expect(routeLabel('bilag_zip')).toBe('Bilagsarkiv');
    expect(routeLabel('saldobalanse')).toBe('Saldobalanse');
    expect(routeLabel('parties')).toBe('Kunder / leverandører');
    expect(routeLabel('products')).toBe('Produkter');
  });
});
