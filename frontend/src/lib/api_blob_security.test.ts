/**
 * Security unit tests for binary/PDF API responses (`requestBlob`,
 * `downloadFakturaMergedPdf`, `fetchRecurringPayloadPreviewPdf`,
 * `fetchSavedRecurringPreviewPdf`) ensuring active MIME types can never
 * become executable same-origin `blob:` URLs and filenames are sanitized.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

function fakeStorage(seed: Record<string, string> = {}): Storage {
  const data = new Map<string, string>(Object.entries(seed));
  return {
    get length() {
      return data.size;
    },
    clear() {
      data.clear();
    },
    getItem(key: string) {
      return data.get(key) ?? null;
    },
    key(index: number) {
      return [...data.keys()][index] ?? null;
    },
    removeItem(key: string) {
      data.delete(key);
    },
    setItem(key: string, value: string) {
      data.set(key, value);
    },
  };
}

function storedCompany(id: number): Record<string, string> {
  return { 'myntos.company': JSON.stringify({ id, name: `Company ${id}`, verified: true }) };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('requestBlob MIME neutralization', () => {
  it('coerces active/scriptable Content-Types to application/octet-stream', async () => {
    const dangerousTypes = [
      'text/html; charset=utf-8',
      'application/xhtml+xml',
      'image/svg+xml',
      'text/javascript',
      'application/javascript',
      'application/xml',
      'text/xml',
    ];
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    for (const contentType of dangerousTypes) {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('<svg onload=alert(1)>', { status: 200, headers: { 'Content-Type': contentType } })),
      );
      vi.resetModules();
      const { requestBlob } = await import('./api/core');
      const blob = await requestBlob('/api/v1/companies/12/export');
      expect(blob.type, `expected octet-stream for ${contentType}`).toBe(
        'application/octet-stream',
      );
    }
  });

  it('preserves safe non-scriptable binary and document MIME types', async () => {
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    for (const [header, expected] of [
      ['Application/PDF; charset=binary', 'application/pdf'],
      ['image/png', 'image/png'],
      ['text/csv; charset=utf-8', 'text/csv'],
    ] as const) {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => new Response('bytes', { status: 200, headers: { 'Content-Type': header } })),
      );
      vi.resetModules();
      const { requestBlob } = await import('./api/core');
      const blob = await requestBlob('/api/v1/companies/12/export');
      expect(blob.type).toBe(expected);
    }
  });
});

describe('downloadFakturaMergedPdf security', () => {
  it('rejects non-PDF responses so HTML proxies can never be wrapped as PDF', async () => {
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('<html>oops</html>', {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          }),
      ),
    );
    vi.resetModules();
    const { downloadFakturaMergedPdf } = await import('./api/faktura_extras');
    await expect(downloadFakturaMergedPdf(12, 99)).rejects.toMatchObject({
      status: 502,
      code: 'invalid_pdf_type',
    });
  });

  it('sanitizes traversal and control characters in Content-Disposition filename and re-wraps PDF blob', async () => {
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('%PDF-1.7', {
            status: 200,
            headers: {
              'Content-Type': 'APPLICATION/PDF; charset=binary',
              'Content-Disposition': "attachment; filename*=UTF-8''..%2F..%2Fevil%0D%0Aname.pdf",
              'X-Merged-Attachments-Count': '2',
            },
          }),
      ),
    );
    vi.resetModules();
    const { downloadFakturaMergedPdf } = await import('./api/faktura_extras');
    const result = await downloadFakturaMergedPdf(12, 99);
    expect(result.blob.type).toBe('application/pdf');
    expect(result.filename).not.toContain('/');
    expect(result.filename).not.toContain('\\');
    expect(result.filename).not.toMatch(/[\u0000-\u001f]/);
    expect(result.filename.startsWith('.')).toBe(false);
    expect(result.mergedCount).toBe(2);
  });
});

describe('recurring preview PDF fetchers', () => {
  it('rejects spoofed MIME prefix like application/pdf+html and normalizes uppercase PDF headers', async () => {
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal(
      'fetch',
      vi.fn()
        .mockResolvedValueOnce(
          new Response('<html>bad</html>', {
            status: 200,
            headers: { 'Content-Type': 'application/pdf+html' },
          }),
        )
        .mockResolvedValueOnce(
          new Response('%PDF-1.7', {
            status: 200,
            headers: { 'Content-Type': 'APPLICATION/PDF; charset=binary' },
          }),
        ),
    );
    vi.resetModules();
    const { fetchSavedRecurringPreviewPdf } = await import('./api/faktura_recurring');

    const bad = await fetchSavedRecurringPreviewPdf(12, 5);
    expect(bad).toBeNull();

    const good = await fetchSavedRecurringPreviewPdf(12, 5);
    expect(good).not.toBeNull();
    expect(good?.type).toBe('application/pdf');
  });
});

describe('CSRF-safe POST route contracts for pain.001 export and ZTL/Peppol refreshes', () => {
  it('uses POST .../eksporter-pain001 for initial export and GET .../pain001.xml for read-only re-download', async () => {
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({
          url: String(input),
          method: init?.method ?? 'GET',
          body: typeof init?.body === 'string' ? init.body : undefined,
        });
        return new Response('<Document/>', {
          status: 200,
          headers: { 'Content-Type': 'application/xml' },
        });
      }),
    );
    vi.resetModules();
    const { downloadPain001Xml, exportPain001Xml } = await import('./api/bank_payments_core');

    await exportPain001Xml(12, 7);
    await downloadPain001Xml(12, 7);

    expect(calls[0]?.url).toMatch(/\/api\/v1\/companies\/12\/betalinger\/remittering\/7\/eksporter-pain001$/);
    expect(calls[0]?.method).toBe('POST');
    expect(calls[0]?.body).toBe('{"confirm_channel_switch":false}');
    expect(calls[1]?.url).toMatch(/\/api\/v1\/companies\/12\/betalinger\/remittering\/7\/pain001\.xml$/);
    expect(calls[1]?.method).toBe('GET');
  });

  it('uses POST .../oppdater for live ZTL and Peppol refreshes and plain GET for DB-only reads', async () => {
    const calls: Array<{ url: string; method: string }> = [];
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), method: init?.method ?? 'GET' });
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
    vi.resetModules();
    const bankApi = await import('./api_bank_payments');
    const fakturaApi = await import('./api/faktura_extras');
    const skattApi = await import('./api/skatt');

    await bankApi.getOpenBankingOnboarding(12, false);
    await bankApi.getOpenBankingOnboarding(12, true);
    await bankApi.getOpenBankingConsent(12, 3, false);
    await bankApi.getOpenBankingConsent(12, 3, true);
    await bankApi.listConnectedBankAccounts(12, false);
    await bankApi.listConnectedBankAccounts(12, true);
    await bankApi.fetchConnectedAccountBalance(12, 9, false);
    await bankApi.fetchConnectedAccountBalance(12, 9, true);
    await bankApi.getPsd2PaymentStatus(12, 4, false);
    await bankApi.getPsd2PaymentStatus(12, 4, true);
    await bankApi.getConnectedAccountEntryDetails(12, 9, 'tx/1', false);
    await bankApi.getConnectedAccountEntryDetails(12, 9, 'tx/1', true);
    await fakturaApi.refreshForsendelse(12, 8);
    await skattApi.pollSkattemeldingValidationJob(12, 2025, 'job/42');

    expect(calls.map((c) => `${c.method} ${c.url.replace(/^https?:\/\/[^/]+/, '')}`)).toEqual([
      'GET /api/v1/companies/12/betalinger/bankkobling/onboarding',
      'POST /api/v1/companies/12/betalinger/bankkobling/onboarding/oppdater',
      'GET /api/v1/companies/12/betalinger/bankkobling/samtykke/3',
      'POST /api/v1/companies/12/betalinger/bankkobling/samtykke/3/oppdater',
      'GET /api/v1/companies/12/betalinger/bankkobling/kontoer',
      'POST /api/v1/companies/12/betalinger/bankkobling/kontoer/oppdater',
      'GET /api/v1/companies/12/betalinger/bankkobling/kontoer/9/saldo',
      'POST /api/v1/companies/12/betalinger/bankkobling/kontoer/9/saldo/oppdater',
      'GET /api/v1/companies/12/betalinger/bankkobling/betalinger/4',
      'POST /api/v1/companies/12/betalinger/bankkobling/betalinger/4/oppdater',
      'GET /api/v1/companies/12/betalinger/bankkobling/kontoer/9/transaksjoner/tx%2F1/detaljer',
      'POST /api/v1/companies/12/betalinger/bankkobling/kontoer/9/transaksjoner/tx%2F1/detaljer/oppdater',
      'POST /api/v1/companies/12/faktura/8/forsendelse/oppdater',
      'POST /api/v1/companies/12/skattemelding/2025/validering-jobb/job%2F42/oppdater',
    ]);
  });
});
