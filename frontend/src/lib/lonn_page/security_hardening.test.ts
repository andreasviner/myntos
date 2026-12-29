import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  WrongCompanyError,
  fetchAmeldingPreviewXml,
  fetchAmeldingSubmissionXml,
  fetchPayslipPdf,
  fetchSammenstillingPdf,
  type Company,
} from '../api';
import { clearActiveCompany, setActiveCompany } from '../tenant';
import { mayManage, mayManageMembers, mayWrite, signedKroner, type LonnPageContext } from './state';

const HERE = dirname(fileURLToPath(import.meta.url));

describe('payroll and A-melding security & precision invariants', () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    setActiveCompany({
      id: 12,
      name: 'Test AS',
      orgnr: '938193045',
      verified: true,
    } as unknown as Company);
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    clearActiveCompany();
  });

  it('enforces the frontend company-isolation wall before fetching payslip PDFs and A-melding files', async () => {
    const fetchSpy = vi.fn();
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    await expect(fetchPayslipPdf(99, 5, 10)).rejects.toBeInstanceOf(WrongCompanyError);
    await expect(fetchAmeldingPreviewXml(99, 2026, 4)).rejects.toBeInstanceOf(WrongCompanyError);
    await expect(fetchAmeldingSubmissionXml(99, 7)).rejects.toBeInstanceOf(WrongCompanyError);
    await expect(fetchSammenstillingPdf(99, 3, 2026)).rejects.toBeInstanceOf(WrongCompanyError);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('neutralizes scriptable XML MIME types to application/octet-stream while keeping PDFs intact and disables HTTP caching on PII files', async () => {
    const fetchSpy = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/xml')) {
        return new Response('<melding />', {
          status: 200,
          headers: { 'Content-Type': 'application/xml; charset=utf-8' },
        });
      }
      return new Response('%PDF-1.7', {
        status: 200,
        headers: { 'Content-Type': 'application/pdf' },
      });
    });
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    const xmlBlob = await fetchAmeldingPreviewXml(12, 2026, 4);
    expect(xmlBlob.type).toBe('application/octet-stream');

    const subXmlBlob = await fetchAmeldingSubmissionXml(12, 7);
    expect(subXmlBlob.type).toBe('application/octet-stream');

    const pdfBlob = await fetchPayslipPdf(12, 5, 10);
    expect(pdfBlob.type).toBe('application/pdf');

    const samBlob = await fetchSammenstillingPdf(12, 3, 2026);
    expect(samBlob.type).toBe('application/pdf');

    expect(fetchSpy).toHaveBeenCalledTimes(4);
    for (const [, init] of fetchSpy.mock.calls) {
      expect(init?.cache).toBe('no-store');
      expect(init?.credentials).toBe('include');
    }
  });

  it('never renders raw API download URLs in payroll or A-melding UI controllers or templates', () => {
    const filesToCheck = [
      resolve(HERE, 'runs.ts'),
      resolve(HERE, '../amelding/page.ts'),
      resolve(HERE, '../amelding/submissions.ts'),
      resolve(HERE, '../../pages/amelding.astro'),
      resolve(HERE, '../../pages/lonn.astro'),
    ];
    for (const filePath of filesToCheck) {
      const src = readFileSync(filePath, 'utf8');
      expect(src).not.toMatch(
        /\b(?:payslipPdfUrl|ameldingPreviewXmlUrl|ameldingSubmissionXmlUrl|sammenstillingPdfUrl)\b/,
      );
    }
  });

  it('fails closed on payroll permission helpers when company is unset or lacks permissions', () => {
    const unsetCtx = { company: undefined } as unknown as LonnPageContext;
    expect(mayWrite(unsetCtx)).toBe(false);
    expect(mayManage(unsetCtx)).toBe(false);
    expect(mayManageMembers(unsetCtx)).toBe(false);

    const readOnlyCtx = {
      company: { permissions: ['ledger:read'] },
    } as unknown as LonnPageContext;
    expect(mayWrite(readOnlyCtx)).toBe(false);
    expect(mayManage(readOnlyCtx)).toBe(false);
    expect(mayManageMembers(readOnlyCtx)).toBe(false);

    const writerCtx = {
      company: { permissions: ['ledger:read', 'ledger:write'] },
    } as unknown as LonnPageContext;
    expect(mayWrite(writerCtx)).toBe(true);
    expect(mayManage(writerCtx)).toBe(false);
    expect(mayManageMembers(writerCtx)).toBe(false);
  });

  it('formats signed kroner with exact integer øre arithmetic and zero -0.00 artifacts', () => {
    expect(signedKroner('0.00')).not.toMatch(/^[+-]/);
    expect(signedKroner('-0.00')).not.toMatch(/^[+-]/);
    expect(signedKroner('125.50')).toMatch(/^\+/);
    expect(signedKroner('-125.50')).toContain('125');
    expect(signedKroner('-125.50')).not.toMatch(/^\+/);
  });
});
