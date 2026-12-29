import { afterEach, describe, expect, it, vi } from 'vitest';
import worker, { type Env } from './index';

function makeStream(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      controller.close();
    },
  });
}

async function expectedHmac(
  secret: string,
  timestamp: string,
  to: string,
  from: string,
  rawBody: Uint8Array,
): Promise<string> {
  const enc = new TextEncoder();
  const prefix = enc.encode(`${timestamp}\n${to.toLowerCase()}\n${from.toLowerCase()}\n`);
  const combined = new Uint8Array(prefix.byteLength + rawBody.byteLength);
  combined.set(prefix, 0);
  combined.set(rawBody, prefix.byteLength);
  const key = await crypto.subtle.importKey(
    'raw',
    enc.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const sig = await crypto.subtle.sign('HMAC', key, combined);
  const hex = Array.from(new Uint8Array(sig))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
  return `sha256=${hex}`;
}

function makeMessage(overrides: {
  from?: string;
  to?: string;
  raw?: ReadableStream<Uint8Array>;
  rawSize?: number;
  bodyText?: string;
}) {
  const bytes = new TextEncoder().encode(overrides.bodyText ?? 'Subject: Faktura 1001\r\n\r\nHei');
  const setReject = vi.fn();
  return {
    from: overrides.from ?? 'supplier@example.no',
    to: overrides.to ?? 'firma@myntos.no',
    headers: new Headers(),
    raw: overrides.raw ?? makeStream([bytes]),
    rawSize: overrides.rawSize ?? bytes.byteLength,
    setReject,
    bytes,
  };
}

const BASE_ENV: Env = {
  WEBHOOK_URL: 'https://api.myntos.no/api/v1/webhooks/inbound-email',
  INBOUND_EMAIL_WEBHOOK_SECRET: 'test-secret-key-32-bytes-minimum-value',
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('myntos-inbound-email worker', () => {
  it('throws when required env secrets are missing so Cloudflare retries instead of dropping mail', async () => {
    const msg = makeMessage({});
    await expect(
      worker.email(msg, { WEBHOOK_URL: BASE_ENV.WEBHOOK_URL, INBOUND_EMAIL_WEBHOOK_SECRET: '' }),
    ).rejects.toThrow(/missing WEBHOOK_URL or INBOUND_EMAIL_WEBHOOK_SECRET/);
    expect(msg.setReject).not.toHaveBeenCalled();
  });

  it('rejects non-HTTPS or credential-bearing WEBHOOK_URL to prevent cleartext transmission', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    for (const badUrl of [
      'http://api.myntos.no/api/v1/webhooks/inbound-email',
      'https://user:pass@api.myntos.no/api/v1/webhooks/inbound-email',
      'not-a-url',
    ]) {
      const msg = makeMessage({});
      await expect(
        worker.email(msg, { ...BASE_ENV, WEBHOOK_URL: badUrl }),
      ).rejects.toThrow(/WEBHOOK_URL must use https/);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('trims trailing whitespace exposed by the 512-char envelope cap so HMAC matches Fetch headers', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const msg = makeMessage({
      from: `${'a'.repeat(510)}   tail@example.no`,
      to: `${'b'.repeat(511)} tail@myntos.no`,
    });

    await worker.email(msg, BASE_ENV);

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = init.headers as Record<string, string>;
    expect(headers['X-Myntos-Envelope-From']).toBe('a'.repeat(510));
    expect(headers['X-Myntos-Envelope-To']).toBe('b'.repeat(511));
    const expectedSig = await expectedHmac(
      BASE_ENV.INBOUND_EMAIL_WEBHOOK_SECRET,
      headers['X-Myntos-Timestamp'],
      headers['X-Myntos-Envelope-To'],
      headers['X-Myntos-Envelope-From'],
      msg.bytes,
    );
    expect(headers['X-Myntos-Signature']).toBe(expectedSig);
  });

  it('caps oversized envelope header values before signing and forwarding', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const longFrom = `${'a'.repeat(700)}@example.no`;
    const longTo = `${'b'.repeat(700)}@myntos.no`;
    const msg = makeMessage({ from: longFrom, to: longTo });

    await worker.email(msg, BASE_ENV);

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = init.headers as Record<string, string>;
    expect(headers['X-Myntos-Envelope-From'].length).toBe(512);
    expect(headers['X-Myntos-Envelope-To'].length).toBe(512);
    const expectedSig = await expectedHmac(
      BASE_ENV.INBOUND_EMAIL_WEBHOOK_SECRET,
      headers['X-Myntos-Timestamp'],
      headers['X-Myntos-Envelope-To'],
      headers['X-Myntos-Envelope-From'],
      msg.bytes,
    );
    expect(headers['X-Myntos-Signature']).toBe(expectedSig);
  });

  it('rejects messages whose declared rawSize exceeds 25 MiB without fetching', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const msg = makeMessage({ rawSize: 25 * 1024 * 1024 + 1 });

    await worker.email(msg, BASE_ENV);

    expect(msg.setReject).toHaveBeenCalledWith(expect.stringContaining('25 MB'));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rejects messages whose actual streamed body exceeds 25 MiB even when rawSize lied', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const chunk = new Uint8Array(10 * 1024 * 1024);
    const msg = makeMessage({
      rawSize: 100,
      raw: makeStream([chunk, chunk, new Uint8Array(6 * 1024 * 1024)]),
    });

    await worker.email(msg, BASE_ENV);

    expect(msg.setReject).toHaveBeenCalledWith(expect.stringContaining('25 MB'));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('signs raw body + sanitized lowercase envelope headers with HMAC-SHA256 and forwards', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const fetchMock = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    const rawBody = new TextEncoder().encode('From: a@b.no\r\nSubject: Invoice\r\n\r\nBody');
    const msg = makeMessage({
      from: '  Avsender\r\nøæå@Example.NO  ',
      to: 'Firma\n@MYNTOS.NO ',
      raw: makeStream([rawBody.subarray(0, 10), rawBody.subarray(10)]),
      rawSize: rawBody.byteLength,
    });

    await worker.email(msg, BASE_ENV);

    expect(msg.setReject).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(BASE_ENV.WEBHOOK_URL);
    expect(init.method).toBe('POST');
    expect(init.redirect).toBe('error');

    const headers = init.headers as Record<string, string>;
    expect(headers['Content-Type']).toBe('message/rfc822');
    expect(headers['X-Myntos-Envelope-From']).toBe('Avsender@Example.NO');
    expect(headers['X-Myntos-Envelope-To']).toBe('Firma@MYNTOS.NO');

    const expectedSig = await expectedHmac(
      BASE_ENV.INBOUND_EMAIL_WEBHOOK_SECRET,
      headers['X-Myntos-Timestamp'],
      'Firma@MYNTOS.NO',
      'Avsender@Example.NO',
      rawBody,
    );
    expect(headers['X-Myntos-Signature']).toBe(expectedSig);
    expect(new Uint8Array(init.body as Uint8Array)).toEqual(rawBody);
  });

  it('throws on retryable client statuses (401/429) and 5xx so Cloudflare retries', async () => {
    for (const status of [401, 403, 404, 405, 408, 429, 500, 502, 503]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('err', { status })));
      const msg = makeMessage({});
      await expect(worker.email(msg, BASE_ENV)).rejects.toThrow(`returned ${status}`);
      expect(msg.setReject).not.toHaveBeenCalled();
    }
  });

  it('trims surrounding whitespace on WEBHOOK_URL and secret to match backend HMAC verification', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const msg = makeMessage({});

    await worker.email(msg, {
      WEBHOOK_URL: `  ${BASE_ENV.WEBHOOK_URL}\n`,
      INBOUND_EMAIL_WEBHOOK_SECRET: `  ${BASE_ENV.INBOUND_EMAIL_WEBHOOK_SECRET}\n`,
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(BASE_ENV.WEBHOOK_URL);
    const headers = init.headers as Record<string, string>;
    const expectedSig = await expectedHmac(
      BASE_ENV.INBOUND_EMAIL_WEBHOOK_SECRET,
      headers['X-Myntos-Timestamp'],
      headers['X-Myntos-Envelope-To'],
      headers['X-Myntos-Envelope-From'],
      msg.bytes,
    );
    expect(headers['X-Myntos-Signature']).toBe(expectedSig);
  });

  it('logs without bouncing or throwing on permanent 400/413/422 payload rejections', async () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    for (const status of [400, 413, 422]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('bad', { status })));
      const msg = makeMessage({});
      await expect(worker.email(msg, BASE_ENV)).resolves.toBeUndefined();
      expect(msg.setReject).not.toHaveBeenCalled();
    }
    expect(errSpy).toHaveBeenCalledTimes(3);
  });
});
