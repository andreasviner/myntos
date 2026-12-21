/**
 * The wall in `request()`: no page may ask for, or display, another company.
 *
 * Every call to the API goes through that one function, which is what makes
 * this a wall rather than a habit. The backend has two test files whose whole
 * job is the *access* boundary (a company the caller may not reach, and a
 * sibling company they may); this is the other failure, where the API answers
 * correctly and the page puts the answer under the wrong name.
 *
 * `fetch` is stubbed rather than mocked at the module level: the point is to
 * prove that a refused request never reaches the network at all.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { beforeEach, describe, expect, it, vi } from 'vitest';

function fakeStorage(initial: Record<string, string> = {}) {
  const items = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
    key: (index: number) => [...items.keys()][index] ?? null,
    get length() {
      return items.size;
    },
  };
}

/** The stored record for a company the page is about. */
function storedCompany(id: number, name = 'DIALGA AS') {
  return { 'myntos.company': JSON.stringify({ id, name, verified: true }) };
}

/**
 * A fresh `lib/api.ts` over the given storage, plus the `fetch` it saw.
 *
 * Fresh because `lib/tenant.ts` decides which company the page is about once
 * per page load, and every test here is about a different page.
 */
async function load(stored: Record<string, string>, answer: unknown = {}) {
  const fetchMock = vi.fn(
    async () =>
      new Response(JSON.stringify(answer), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
  );
  vi.stubGlobal('window', { localStorage: fakeStorage(stored) });
  vi.stubGlobal('fetch', fetchMock);
  vi.resetModules();
  return { api: await import('./api'), fetchMock };
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

describe('asking for the wrong company', () => {
  it('is refused before the request is sent', async () => {
    // What a page holding a stale Company object across a switch would do.
    const { api, fetchMock } = await load(storedCompany(12));

    await expect(api.getSummary(99)).rejects.toBeInstanceOf(api.WrongCompanyError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('is refused as an ApiError, so every page already shows the message', async () => {
    // Pages branch on `error instanceof ApiError ? error.message : <fallback>`.
    // A plain Error here would land in the fallback and say "noe gikk galt".
    const { api } = await load(storedCompany(12));

    const error = await api.getSummary(99).catch((reason: unknown) => reason);
    expect(error).toBeInstanceOf(api.ApiError);
    expect((error as InstanceType<typeof api.ApiError>).code).toBe('wrong-company');
    expect((error as Error).message).toContain('annet selskap');
  });

  it('lets the company the page is about through', async () => {
    const { api, fetchMock } = await load(storedCompany(12), { financial_year: 2026 });

    await expect(api.getSummary(12)).resolves.toMatchObject({ financial_year: 2026 });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('leaves account-wide endpoints alone', async () => {
    // /auth/me and /companies are how the choice gets settled in the first
    // place. Walling them would deadlock the first page load of a session.
    const { api, fetchMock } = await load(storedCompany(12), []);

    await expect(api.listCompanies()).resolves.toEqual([]);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('allows anything while no company has been chosen', async () => {
    // A fresh browser has nothing for the request to contradict, and the first
    // company-scoped call of a session is made on the way to settling which
    // company that is.
    const { api, fetchMock } = await load({}, { financial_year: 2026 });

    await expect(api.getSummary(12)).resolves.toBeTruthy();
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});

describe('an answer about the wrong company', () => {
  it('is refused rather than rendered', async () => {
    // This half has never caught anything. It is here so that it goes on
    // looking without anybody having to remember it.
    const { api } = await load(storedCompany(12), { id: 5, company_id: 99 });

    await expect(api.getSummary(12)).rejects.toBeInstanceOf(api.WrongCompanyError);
  });

  it('is refused when one row of a list belongs elsewhere', async () => {
    const rows = [
      { id: 1, company_id: 12 },
      { id: 2, company_id: 99 },
    ];
    const { api } = await load(storedCompany(12), rows);

    await expect(api.listCashFlow(12)).rejects.toBeInstanceOf(api.WrongCompanyError);
  });

  it('accepts an answer that names the company it was asked about', async () => {
    const rows = [
      { id: 1, company_id: 12 },
      { id: 2, company_id: 12 },
    ];
    const { api } = await load(storedCompany(12), rows);

    await expect(api.listCashFlow(12)).resolves.toHaveLength(2);
  });
});

describe('watching a bilag being read', () => {
  /** A `fetch` that answers with the given server-sent frames, in the given chunks. */
  async function streaming(chunks: string[]) {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        const encoder = new TextEncoder();
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    });
    const fetchMock = vi.fn(
      async () =>
        new Response(body, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    return { api: await import('./api'), fetchMock };
  }

  const FRAMES = [
    'event: dokumenter\ndata: [{"filename":"faktura.pdf","content_type":"application/pdf","chars":704}]\n\n',
    'event: beskrivelse\ndata: {"tekst":"Kjøp av"}\n\n',
    'event: beskrivelse\ndata: {"tekst":" ett batteri."}\n\n',
    'event: forslag\ndata: {"company_id":12,"description":"Faktura 1075, Kjøp av ett batteri."}\n\n',
  ];

  it('reports the pieces as they arrive and resolves with the proposal', async () => {
    const { api } = await streaming(FRAMES);
    const pieces: string[] = [];
    const documents: unknown[] = [];

    const suggestion = await api.interpretDocumentStreaming(12, [], undefined, {
      onDescription: (piece) => void pieces.push(piece),
      onDocuments: (read) => void documents.push(...read),
    });

    expect(pieces).toEqual(['Kjøp av', ' ett batteri.']);
    expect(documents).toHaveLength(1);
    expect(suggestion.description).toBe('Faktura 1075, Kjøp av ett batteri.');
  });

  it('does not care where the network split the bytes', async () => {
    // A frame arrives in two reads, and two frames arrive in one. Both happen,
    // and a parser that assumed one frame per chunk would drop text on the
    // floor, which on screen is a sentence missing its middle.
    const whole = FRAMES.join('');
    const { api } = await streaming([whole.slice(0, 90), whole.slice(90, 260), whole.slice(260)]);
    const pieces: string[] = [];

    const suggestion = await api.interpretDocumentStreaming(12, [], undefined, {
      onDescription: (piece) => void pieces.push(piece),
    });

    expect(pieces.join('')).toBe('Kjøp av ett batteri.');
    expect(suggestion.description).toBe('Faktura 1075, Kjøp av ett batteri.');
  });

  it('delivers live status frames with step counts as they arrive', async () => {
    const { api } = await streaming([
      'event: dokumenter\ndata: [{"filename":"a.png","content_type":"image/png","chars":10}]\n\n',
      'event: status\ndata: {"fase":"analyserer_bilder","melding":"Analyserer bilde 1/3 …","steg":0,"totalt":3}\n\n',
      'event: status\ndata: {"fase":"analyserer_bilder","melding":"Analyserer bilde 2/3 …","steg":1,"totalt":3}\n\n',
      'event: forslag\ndata: {"description":"OK"}\n\n',
    ]);
    const statuses: Array<{ fase: string; melding: string; steg?: number; totalt?: number }> = [];

    const suggestion = await api.interpretDocumentStreaming(12, [], undefined, {
      onStatus: (status) => void statuses.push(status),
    });

    expect(statuses).toEqual([
      { fase: 'analyserer_bilder', melding: 'Analyserer bilde 1/3 …', steg: 0, totalt: 3 },
      { fase: 'analyserer_bilder', melding: 'Analyserer bilde 2/3 …', steg: 1, totalt: 3 },
    ]);
    expect(suggestion.description).toBe('OK');
  });

  it('refuses a stream that carries another company’s proposal', async () => {
    // The same wall as every other call. A streamed answer is still an answer.
    const { api } = await streaming([
      'event: forslag\ndata: {"company_id":99,"description":"noe"}\n\n',
    ]);

    await expect(api.interpretDocumentStreaming(12, [], undefined)).rejects.toBeInstanceOf(
      api.ApiError,
    );
  });

  it('turns a mid-stream failure into the message it carried', async () => {
    // The status line said 200 before anything went wrong, so the failure can
    // only arrive as a frame, and it still has to reach the user as an ApiError.
    const { api } = await streaming([
      'event: dokumenter\ndata: []\n\n',
      'event: feil\ndata: {"melding":"Vi fikk ikke lest bilaget."}\n\n',
    ]);

    const error = await api
      .interpretDocumentStreaming(12, [], undefined)
      .catch((reason: unknown) => reason);
    expect(error).toBeInstanceOf(api.ApiError);
    expect((error as Error).message).toContain('ikke lest');
  });

  it('says so when the stream ends without a proposal', async () => {
    // A dropped connection. Half a painted form is worse than a sentence
    // saying the reading was cut short.
    const { api } = await streaming(['event: beskrivelse\ndata: {"tekst":"Kjøp"}\n\n']);

    await expect(api.interpretDocumentStreaming(12, [], undefined)).rejects.toThrow(/avbrutt/);
  });
});

describe('a thumbnail', () => {
  // An <img src> would be a request this wall never sees, which is why the
  // thumbnail is fetched through it instead.
  it('of another company is refused before the request is sent', async () => {
    const { api, fetchMock } = await load(storedCompany(12));

    await expect(api.fetchThumbnail(99, 5)).rejects.toBeInstanceOf(api.WrongCompanyError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('that does not exist is null, so the page falls back to the badge', async () => {
    const { api, fetchMock } = await load(storedCompany(12));
    fetchMock.mockResolvedValueOnce(new Response('{}', { status: 404 }));

    await expect(api.fetchThumbnail(12, 5)).resolves.toBeNull();
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('rejects non-raster Content-Types like SVG or HTML and accepts JPEG/PNG/WebP', async () => {
    const { api, fetchMock } = await load(storedCompany(12));
    fetchMock
      .mockResolvedValueOnce(
        new Response('<svg onload="alert(1)"/>', {
          status: 200,
          headers: { 'Content-Type': 'image/svg+xml' },
        }),
      )
      .mockResolvedValueOnce(
        new Response('<html>bad</html>', {
          status: 200,
          headers: { 'Content-Type': 'text/html' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(new Uint8Array([0xff, 0xd8]), {
          status: 200,
          headers: { 'Content-Type': 'image/jpeg; charset=binary' },
        }),
      );

    await expect(api.fetchThumbnail(12, 5)).resolves.toBeNull();
    await expect(api.fetchThumbnail(12, 5)).resolves.toBeNull();
    const ok = await api.fetchThumbnail(12, 5);
    expect(ok).not.toBeNull();
    expect(ok?.type).toBe('image/jpeg');
  });
});

describe('an invoice PDF shown in the page', () => {
  it('of another company is refused before the request is sent', async () => {
    const { api, fetchMock } = await load(storedCompany(12));

    await expect(api.fetchFakturaPdf(99, 5)).rejects.toBeInstanceOf(api.WrongCompanyError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('is handed over when the answer is a PDF', async () => {
    const { api, fetchMock } = await load(storedCompany(12));
    fetchMock.mockResolvedValueOnce(
      new Response('%PDF-1.7', { status: 200, headers: { 'Content-Type': 'application/pdf' } }),
    );

    const blob = await api.fetchFakturaPdf(12, 5);
    expect(blob).not.toBeNull();
    expect(await blob?.text()).toBe('%PDF-1.7');
  });

  it('is null when the answer is anything else, so it is never framed on our origin', async () => {
    // An object URL takes the page's origin. An HTML page framed through one
    // would run as myntos.no, whatever answered with it.
    const { api, fetchMock } = await load(storedCompany(12));
    fetchMock.mockResolvedValueOnce(
      new Response('<script>alert(1)</script>', {
        status: 200,
        headers: { 'Content-Type': 'text/html' },
      }),
    );

    await expect(api.fetchFakturaPdf(12, 5)).resolves.toBeNull();
  });

  it('enforces company wall and PDF content type on fetchKiChatDocumentPdf', async () => {
    const { api, fetchMock } = await load(storedCompany(12));

    await expect(api.fetchKiChatDocumentPdf(99, 4, 7)).rejects.toBeInstanceOf(
      api.WrongCompanyError,
    );
    expect(fetchMock).not.toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce(
      new Response('<html>oops</html>', {
        status: 200,
        headers: { 'Content-Type': 'text/html' },
      }),
    );
    await expect(api.fetchKiChatDocumentPdf(12, 4, 7)).resolves.toBeNull();

    fetchMock.mockResolvedValueOnce(
      new Response('%PDF-1.4', {
        status: 200,
        headers: { 'Content-Type': 'application/pdf' },
      }),
    );
    const blob = await api.fetchKiChatDocumentPdf(12, 4, 7);
    expect(blob).not.toBeNull();
    expect(await blob?.text()).toBe('%PDF-1.4');
  });

  it('enforces company wall and safe non-scriptable content types on fetchDocumentBlob', async () => {
    const { api, fetchMock } = await load(storedCompany(12));

    await expect(api.fetchDocumentBlob(99, 7)).rejects.toBeInstanceOf(api.WrongCompanyError);
    expect(fetchMock).not.toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce(
      new Response('<html>oops</html>', {
        status: 200,
        headers: { 'Content-Type': 'text/html' },
      }),
    );
    await expect(api.fetchDocumentBlob(12, 7)).resolves.toBeNull();

    fetchMock.mockResolvedValueOnce(
      new Response('<svg onload="alert(1)"/>', {
        status: 200,
        headers: { 'Content-Type': 'image/svg+xml' },
      }),
    );
    await expect(api.fetchDocumentBlob(12, 7)).resolves.toBeNull();

    fetchMock.mockResolvedValueOnce(
      new Response('%PDF-1.7', {
        status: 200,
        headers: { 'Content-Type': 'application/pdf' },
      }),
    );
    const pdfBlob = await api.fetchDocumentBlob(12, 7);
    expect(pdfBlob).not.toBeNull();
    expect(await pdfBlob?.text()).toBe('%PDF-1.7');

    fetchMock.mockResolvedValueOnce(
      new Response('PNGDATA', {
        status: 200,
        headers: { 'Content-Type': 'image/png' },
      }),
    );
    const imgBlob = await api.fetchDocumentBlob(12, 8);
    expect(imgBlob).not.toBeNull();
    expect(await imgBlob?.text()).toBe('PNGDATA');
  });
});

describe('starting a federated flow', () => {
  it('says what the flow is for only when it is not an ordinary login', async () => {
    // A BankID nobody has linked is refused at login and held at signup, so
    // the sign-up page losing its intent would turn every BankID signup into
    // "no account is linked to this BankID".
    const { api } = await load({});
    const login = new URL(api.providerStartUrl('bankid', '/'));
    expect(login.pathname).toBe('/api/v1/auth/bankid/start');
    expect(login.searchParams.get('redirect_to')).toBe('/');
    expect(login.searchParams.has('intent')).toBe(false);
    expect(login.searchParams.get('lang')).toBe('nb');

    const signup = new URL(api.providerStartUrl('bankid', '/invitasjon/?token=a&b=c', 'signup'));
    expect(signup.searchParams.get('intent')).toBe('signup');
    expect(signup.searchParams.get('redirect_to')).toBe('/invitasjon/?token=a&b=c');
    expect(signup.searchParams.get('lang')).toBe('nb');

    // Linking is for Google and Microsoft. BankID is switched to with
    // startBankidLink, which the backend wants the password for.
    const link = new URL(api.providerStartUrl('google', '/konto/', 'link'));
    expect(link.searchParams.get('intent')).toBe('link');
    expect(link.searchParams.get('lang')).toBe('nb');

    const { api: enApi } = await load({ 'myntos.lang': 'en' });
    const enLogin = new URL(enApi.providerStartUrl('bankid', '/'));
    expect(enLogin.searchParams.get('lang')).toBe('en');
    const enSignup = new URL(enApi.providerStartUrl('google', '/registrer/', 'signup'));
    expect(enSignup.searchParams.get('intent')).toBe('signup');
    expect(enSignup.searchParams.get('lang')).toBe('en');
  });

  it('starts the switch to BankID as a POST carrying the password, outside every company', async () => {
    // A GET could be put in front of a signed-in browser by any page, and the
    // switch takes the password and every other way in away.
    const { api, fetchMock } = await load(storedCompany(12), {
      authorization_url: 'https://myntos.idura.broker/oauth2/authorize?state=s',
    });
    const answer = await api.startBankidLink('hemmelig', '/konto/?byttet=bankid');
    expect(answer.authorization_url).toContain('idura.broker');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url.endsWith('/api/v1/auth/bankid/link')).toBe(true);
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({
      password: 'hemmelig',
      redirect_to: '/konto/?byttet=bankid',
    });
  });

  it('asks for the switch to e-mail without naming an address', async () => {
    // The link goes to the address on the account and no other, so the page
    // has nothing to send but the request.
    const { api, fetchMock } = await load(storedCompany(12), { sent: true, email: 'k@x.no' });
    await api.requestSwitchToEmail();
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url.endsWith('/api/v1/account/switch-to-email')).toBe(true);
    expect(init.method).toBe('POST');
    expect(init.body ?? null).toBeNull();

    await api.confirmSwitchToEmail('abc', 'et-langt-passord');
    const [confirmUrl, confirmInit] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(confirmUrl.endsWith('/api/v1/auth/switch-to-email/confirm')).toBe(true);
    expect(JSON.parse(String(confirmInit.body))).toEqual({
      token: 'abc',
      new_password: 'et-langt-passord',
    });
  });

  it('removes a sign-in by provider, outside every company', async () => {
    // The person's own ways in belong to no company, so the wall has nothing
    // to compare and must not refuse the request while a company is open.
    const { api, fetchMock } = await load(storedCompany(12));
    await api.unlinkAccountIdentity('bankid');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url.endsWith('/api/v1/account/identities/bankid')).toBe(true);
    expect(init.method).toBe('DELETE');
  });
});

describe('JSON request headers on Peppol and Mottatt mutations', () => {
  it('sends Content-Type: application/json for setPeppolReceiving and bookIncomingEhf', async () => {
    const { api, fetchMock } = await load(storedCompany(12), {
      available: true,
      company_confirmed: true,
      registered: true,
      verified: true,
      can_send: true,
      can_receive: true,
    });

    await api.setPeppolReceiving(12, true);
    const [url1, init1] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url1.endsWith('/api/v1/companies/12/peppol/mottak')).toBe(true);
    expect(init1.method).toBe('PUT');
    expect((init1.headers as Record<string, string>)['Content-Type']).toBe('application/json');
    expect(JSON.parse(String(init1.body))).toEqual({ enabled: true });

    await api.bookIncomingEhf(12, 7, { type_code: 'datakostnad' });
    const [url2, init2] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(url2.endsWith('/api/v1/companies/12/peppol/innkommende/7/bokfor')).toBe(true);
    expect(init2.method).toBe('POST');
    expect((init2.headers as Record<string, string>)['Content-Type']).toBe('application/json');
    expect(JSON.parse(String(init2.body))).toEqual({ type_code: 'datakostnad' });
  });

  it('sends Content-Type: application/json for routeKiIntent', async () => {
    // Calling request() with body: JSON.stringify(...) without Content-Type makes
    // fetch send text/plain, which FastAPI rejects with 422 model_attributes_type
    // ("Input should be a valid dictionary or object to extract fields from").
    const { api, fetchMock } = await load(storedCompany(12), {
      kind: 'ki_chat',
      href: '/ki/',
      label: 'KI-chat',
      summary: 'Åpner KI-chat',
      ki_used: true,
      prompt: 'hva er det dyreste jeg har kjøpt?',
      tilbud: null,
      kontantstrom: null,
      manuelt_bilag: null,
    });

    await api.routeKiIntent(12, 'hva er det dyreste jeg har kjøpt?', 'thinking');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url.endsWith('/api/v1/companies/12/ki/ruter')).toBe(true);
    expect(init.method).toBe('POST');
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('application/json');
    expect(JSON.parse(String(init.body))).toEqual({
      text: 'hva er det dyreste jeg har kjøpt?',
      level: 'thinking',
    });
  });

  it('never sends body: JSON.stringify(...) in api*.ts without Content-Type: application/json', () => {
    // Guard against repeating the Peppol / routeKiIntent mistake: every JSON
    // payload helper should go through json() or set Content-Type explicitly.
    const libDir = dirname(fileURLToPath(import.meta.url));
    const apiFiles = readdirSync(libDir).filter(
      (name) => (name === 'api.ts' || name.startsWith('api_')) && !name.endsWith('.test.ts'),
    );
    expect(apiFiles.length).toBeGreaterThan(0);

    for (const filename of apiFiles) {
      const source = readFileSync(join(libDir, filename), 'utf8');
      const lines = source.split('\n');
      for (let i = 0; i < lines.length; i++) {
        if (!/body\s*:\s*JSON\.stringify\(/.test(lines[i]!)) continue;
        const window = lines.slice(Math.max(0, i - 6), i + 1).join('\n');
        expect(
          window,
          `${filename}:${i + 1} sends body: JSON.stringify(...) without Content-Type: application/json; use json() instead`,
        ).toContain('application/json');
      }
    }
  });

  it('fetches unhandled Mottatt counts under the active company', async () => {
    const { api, fetchMock } = await load(storedCompany(12), { total: 3, ehf: 2, epost: 1 });
    const counts = await api.getIncomingCounts(12);
    expect(counts).toEqual({ total: 3, ehf: 2, epost: 1 });
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url.endsWith('/api/v1/companies/12/mottak/antall')).toBe(true);
  });
});

describe('repatriation export and section 7-5 download URLs', () => {
  it('builds company-scoped paths for the complete ZIP and section 7-5 letter', async () => {
    const { api } = await load(storedCompany(12));
    expect(api.fullExportUrl(12).endsWith('/api/v1/companies/12/eksport/komplett')).toBe(true);
    expect(api.section75Url(12).endsWith('/api/v1/companies/12/eksport/paragraf-7-5?format=pdf')).toBe(
      true,
    );
    expect(
      api.section75Url(12, 'txt').endsWith('/api/v1/companies/12/eksport/paragraf-7-5?format=txt'),
    ).toBe(true);
  });
});

describe('KI chat SSE streaming with charts', () => {
  it('delivers delta, diagram, and ferdig events with Analyse charts', async () => {
    const chart = {
      id: 'chat-live-0-kostnader_per_maned',
      view: 'kolonner',
      title: 'Kostnader per måned',
      caption: null,
      unit: 'kr',
      x: { kind: 'maned', labels: ['2026-01'] },
      series: [{ key: 'kostnader', label: '2026', role: 'hoved', values: ['5000.00'] }],
      slices: null,
      total: '5000.00',
      dataset: { name: 'kostnader_per_maned', params: { fra: '2026-01-01', til: '2026-01-31' } },
    };
    const doneTurn = {
      thread: {
        id: 4,
        title: 'Kostnader',
        message_count: 2,
        preview: 'Her er grafen.',
        created_at: '2026-11-28T10:00:00Z',
        updated_at: '2026-11-28T10:00:01Z',
      },
      user_message: {
        id: 10,
        role: 'user',
        content: 'Vis graf',
        level: null,
        requested_level: 'free',
        notices: [],
        charts: [],
        created_at: '2026-11-28T10:00:00Z',
      },
      assistant_message: {
        id: 11,
        role: 'assistant',
        content: 'Her er grafen.',
        level: 'free',
        requested_level: 'free',
        notices: [],
        charts: [chart],
        created_at: '2026-11-28T10:00:01Z',
      },
      ki_level: 'free',
      notices: [],
    };
    const sse = [
      `event: delta\ndata: ${JSON.stringify({ tekst: 'Her er grafen.' })}\n\n`,
      `event: diagram\ndata: ${JSON.stringify(chart)}\n\n`,
      `event: ferdig\ndata: ${JSON.stringify(doneTurn)}\n\n`,
    ].join('');

    const fetchMock = vi.fn(
      async () =>
        new Response(sse, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const api = await import('./api');

    const deltas: string[] = [];
    const charts: unknown[] = [];
    const turn = await api.streamKiChatMessage(12, 4, 'Vis graf', 'free', {
      currentPage: '/faktura/',
      surface: 'help',
      onDelta: (piece) => deltas.push(piece),
      onChart: (received) => charts.push(received),
    });

    expect(deltas).toEqual(['Her er grafen.']);
    expect(charts).toEqual([chart]);
    expect(turn.assistant_message.charts).toEqual([chart]);
    const sentInit = (fetchMock.mock.calls[0] as unknown[] | undefined)?.[1] as
      | RequestInit
      | undefined;
    expect(JSON.parse(String(sentInit?.body ?? '{}'))).toEqual({
      content: 'Vis graf',
      level: 'free',
      current_page: '/faktura/',
      surface: 'help',
    });
  });

  it('dispatches dokument frames on streamKiChatMessage', async () => {
    const doc = {
      document_id: 9,
      title: 'Økonomisk oppsummering',
      subtitle: '2026',
      filename: 'okonomisk-oppsummering.pdf',
      display_mode: 'forhandsvisning' as const,
      doc_kind: 'dokument' as const,
      page_count: 1,
      byte_size: 2048,
    };
    const sse = [
      `event: delta\ndata: ${JSON.stringify({ tekst: 'Her er PDF-en.' })}\n\n`,
      `event: dokument\ndata: ${JSON.stringify({ ...doc, document_id: null })}\n\n`,
      `event: ferdig\ndata: ${JSON.stringify({
        thread: {
          id: 4,
          title: 'PDF',
          message_count: 2,
          preview: 'Her er PDF-en.',
          created_at: '2026-12-07T12:00:00Z',
          updated_at: '2026-12-07T12:00:01Z',
        },
        user_message: {
          id: 1,
          role: 'user',
          content: 'Lag PDF',
          level: null,
          requested_level: 'free',
          notices: [],
          charts: [],
          documents: [],
          created_at: '2026-12-07T12:00:00Z',
        },
        assistant_message: {
          id: 2,
          role: 'assistant',
          content: 'Her er PDF-en.',
          level: 'free',
          requested_level: 'free',
          notices: [],
          charts: [],
          documents: [doc],
          created_at: '2026-12-07T12:00:01Z',
        },
        ki_level: 'free',
        notices: [],
      })}\n\n`,
    ].join('');
    const fetchMock = vi.fn(
      async () =>
        new Response(sse, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const api = await import('./api');

    const docs: unknown[] = [];
    const turn = await api.streamKiChatMessage(12, 4, 'Lag PDF', 'free', {
      onDocument: (d) => docs.push(d),
    });

    expect(docs).toEqual([{ ...doc, document_id: null }]);
    expect(turn.assistant_message.documents).toEqual([doc]);
  });

  it('dispatches status and tenker frames on streamKiChatMessage and streamRouteKiIntent', async () => {
    const sse = [
      `event: status\ndata: ${JSON.stringify({ fase: 'tenker', leser_regnskapet: false })}\n\n`,
      `event: tenker\ndata: ${JSON.stringify({ tekst: 'Sjekker frist for RF-1086.' })}\n\n`,
      `event: delta\ndata: ${JSON.stringify({ tekst: 'Fristen er 31. januar.' })}\n\n`,
      `event: ferdig\ndata: ${JSON.stringify({
        kind: 'inline_answer',
        href: '/frister/',
        label: 'Frister',
        summary: 'Svar klart.',
        ki_used: true,
        prompt: 'når er aksjonær oppgave fristen?',
        answer: 'Fristen er 31. januar.',
        thinking: 'Sjekker frist for RF-1086.',
        reads_books: false,
        links: [],
        ki_level: 'thinking',
        notices: [],
        tilbud: null,
        kontantstrom: null,
        manuelt_bilag: null,
      })}\n\n`,
    ].join('');

    const fetchMock = vi.fn(
      async () =>
        new Response(sse, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const api = await import('./api');

    const phases: string[] = [];
    const thoughts: string[] = [];
    const deltas: string[] = [];
    const decision = await api.streamRouteKiIntent(12, 'når er aksjonær oppgave fristen?', 'thinking', {
      onStatus: (s) => phases.push(s.fase),
      onThinking: (piece) => thoughts.push(piece),
      onDelta: (piece) => deltas.push(piece),
    });

    expect(phases).toEqual(['tenker']);
    expect(thoughts).toEqual(['Sjekker frist for RF-1086.']);
    expect(deltas).toEqual(['Fristen er 31. januar.']);
    expect(decision.reads_books).toBe(false);
    expect(decision.thinking).toBe('Sjekker frist for RF-1086.');
    expect(decision.answer).toBe('Fristen er 31. januar.');

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url.endsWith('/api/v1/companies/12/ki/ruter/strom')).toBe(true);
    expect(JSON.parse(String(init.body))).toEqual({
      text: 'når er aksjonær oppgave fristen?',
      level: 'thinking',
    });
  });

  it('dispatches nullstill reset events on streamKiChatMessage and streamRouteKiIntent', async () => {
    const sse = [
      `event: delta\ndata: ${JSON.stringify({ tekst: 'Jeg skal sjekke …' })}\n\n`,
      `event: nullstill\ndata: {}\n\n`,
      `event: status\ndata: ${JSON.stringify({ fase: 'tenker', leser_regnskapet: false, detalj: 'Slår opp i Myntos-hjelp …' })}\n\n`,
      `event: delta\ndata: ${JSON.stringify({ tekst: 'Endelig svar.' })}\n\n`,
      `event: ferdig\ndata: ${JSON.stringify({
        thread: {
          id: 4,
          title: 'Oppstartsår',
          message_count: 2,
          preview: 'Endelig svar.',
          created_at: '2026-04-12T10:00:00Z',
          updated_at: '2026-04-12T10:00:05Z',
        },
        user_message: {
          id: 10,
          role: 'user',
          content: 'hvordan endrer jeg oppstartsår?',
          level: null,
          requested_level: 'free',
          notices: [],
          charts: [],
          created_at: '2026-04-12T10:00:00Z',
        },
        assistant_message: {
          id: 11,
          role: 'assistant',
          content: 'Endelig svar.',
          level: 'free',
          requested_level: 'free',
          notices: [],
          charts: [],
          created_at: '2026-04-12T10:00:05Z',
        },
        ki_level: 'free',
        notices: [],
      })}\n\n`,
    ].join('');

    const fetchMock = vi.fn(
      async () =>
        new Response(sse, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const api = await import('./api');

    let streamed = '';
    let resets = 0;
    const details: Array<string | null | undefined> = [];
    await api.streamKiChatMessage(12, 4, 'hvordan endrer jeg oppstartsår?', 'free', {
      onDelta: (piece) => {
        streamed += piece;
      },
      onReset: () => {
        resets += 1;
        streamed = '';
      },
      onStatus: (status) => {
        details.push(status.detalj);
      },
    });

    expect(resets).toBe(1);
    expect(streamed).toBe('Endelig svar.');
    expect(details).toEqual(['Slår opp i Myntos-hjelp …']);
  });

  it('forwards previous_question/previous_answer and parses skill status detail on streamRouteKiIntent', async () => {
    const sse = [
      `event: status\ndata: ${JSON.stringify({
        fase: 'leser_regnskapet',
        leser_regnskapet: true,
        detalj: 'Henter frister og mva-status …',
        ferdigheter: ['frister'],
      })}\n\n`,
      `event: ferdig\ndata: ${JSON.stringify({
        kind: 'faktura_fyll',
        href: '/faktura/',
        label: 'Faktura',
        summary: 'Åpner fakturaskjemaet og fyller inn.',
        ki_used: false,
        prompt: 'Nordlys AS, 10 timer rådgivning à 1200 kr',
        answer: null,
        thinking: null,
        reads_books: false,
        links: [],
        ki_level: null,
        notices: [],
        tilbud: null,
        kontantstrom: null,
        manuelt_bilag: null,
      })}\n\n`,
    ].join('');

    const fetchMock = vi.fn(
      async () =>
        new Response(sse, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const api = await import('./api');

    const details: Array<string | null | undefined> = [];
    const skills: Array<string[] | undefined> = [];
    const decision = await api.streamRouteKiIntent(
      12,
      'Nordlys AS, 10 timer rådgivning à 1200 kr',
      'ultra',
      {
        onStatus: (s) => {
          details.push(s.detalj);
          skills.push(s.ferdigheter);
        },
      },
      undefined,
      {
        previous_question: 'Hvordan sender jeg faktura?',
        previous_answer: 'Gå til Ny faktura eller fortell meg hvem du skal sende til.',
      },
    );

    expect(details).toEqual(['Henter frister og mva-status …']);
    expect(skills).toEqual([['frister']]);
    expect(decision.kind).toBe('faktura_fyll');

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      text: 'Nordlys AS, 10 timer rådgivning à 1200 kr',
      level: 'ultra',
      previous_question: 'Hvordan sender jeg faktura?',
      previous_answer: 'Gå til Ny faktura eller fortell meg hvem du skal sende til.',
    });
  });

  it('sends initial_turn payload when createKiChatThread moves an existing front-page Q&A', async () => {
    const { api, fetchMock } = await load(storedCompany(12), {
      id: 77,
      title: 'når er aksjonær oppgave fristen?',
      created_at: '2026-12-02T10:00:00Z',
      updated_at: '2026-12-02T10:00:00Z',
      messages: [],
    });

    const created = await api.createKiChatThread(12, {
      initial_turn: {
        user_content: 'når er aksjonær oppgave fristen?',
        assistant_content: 'Fristen er 31. januar.',
        level: 'free',
        requested_level: 'free',
        thinking: 'RF-1086 har frist 31. januar.',
        notices: [],
      },
    });
    expect(created.id).toBe(77);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url.endsWith('/api/v1/companies/12/ki/samtaler')).toBe(true);
    expect(JSON.parse(String(init.body))).toEqual({
      initial_turn: {
        user_content: 'når er aksjonær oppgave fristen?',
        assistant_content: 'Fristen er 31. januar.',
        level: 'free',
        requested_level: 'free',
        thinking: 'RF-1086 har frist 31. januar.',
        notices: [],
      },
    });
  });

  it('forwards attachments on streamKiChatMessage and streamRouteKiIntent', async () => {
    const sseChat = [
      `event: ferdig\ndata: ${JSON.stringify({
        thread: {
          id: 4,
          title: 'laneavtale.pdf',
          message_count: 2,
          preview: 'Ok',
          created_at: '2026-12-07T20:00:00Z',
          updated_at: '2026-12-07T20:00:00Z',
        },
        user_message: {
          id: 1,
          role: 'user',
          content: 'Sjekk avtalen',
          level: null,
          requested_level: 'free',
          notices: [],
          charts: [],
          attachments: [
            {
              filename: 'laneavtale.pdf',
              content_type: 'application/pdf',
              page_count: 1,
              char_count: 20,
              truncated: false,
            },
          ],
          created_at: '2026-12-07T20:00:00Z',
        },
        assistant_message: {
          id: 2,
          role: 'assistant',
          content: 'Ok',
          level: 'free',
          requested_level: 'free',
          notices: [],
          charts: [],
          created_at: '2026-12-07T20:00:01Z',
        },
        ki_level: 'free',
        notices: [],
      })}\n\n`,
    ].join('');
    const chatFetchMock = vi.fn(
      async () =>
        new Response(sseChat, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', chatFetchMock);
    vi.resetModules();
    const api = await import('./api');
    const att = [
      {
        filename: 'laneavtale.pdf',
        text: 'Lånebeløp 100 000 kr',
        content_type: 'application/pdf',
        page_count: 1,
        truncated: false,
      },
    ];
    const turn = await api.streamKiChatMessage(12, 4, 'Sjekk avtalen', 'free', {
      attachments: att,
    });
    expect(turn.user_message.attachments?.[0]?.filename).toBe('laneavtale.pdf');
    const [, chatInit] = chatFetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(chatInit.body))).toEqual({
      content: 'Sjekk avtalen',
      level: 'free',
      attachments: att,
    });

    const sseRoute = [
      `event: ferdig\ndata: ${JSON.stringify({
        kind: 'inline_answer',
        href: '/ki/',
        label: 'KI-chat',
        summary: 'Svar klart.',
        ki_used: true,
        prompt: 'Se vedlagt fil.',
        answer: 'Lånet er på 100 000 kr.',
        links: [],
        ki_level: 'free',
        notices: [],
        tilbud: null,
        kontantstrom: null,
        manuelt_bilag: null,
      })}\n\n`,
    ].join('');
    const routeFetchMock = vi.fn(
      async () =>
        new Response(sseRoute, {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('fetch', routeFetchMock);
    await api.streamRouteKiIntent(12, '', 'free', {}, undefined, null, att);
    const [, routeInit] = routeFetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(routeInit.body))).toEqual({
      text: '',
      level: 'free',
      attachments: att,
    });
  });

  it('accepts valid JSON null on 200 and 202 responses without reporting invalid_json', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/v1/klientfeil')) return new Response(null, { status: 204 });
      if (url.endsWith('/api/v1/auth/password/forgot')) {
        return new Response('null', {
          status: 202,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.endsWith('/api/v1/companies/12/register')) {
        return new Response('null', {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('<html>proxy</html>', { status: 200 });
    });
    vi.stubGlobal('window', {
      localStorage: fakeStorage(storedCompany(12)),
      location: { origin: 'https://myntos.no', pathname: '/glemt-passord/' },
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    const clienterrors = await import('./clienterrors');
    clienterrors.resetClientErrorReporting();
    clienterrors.setClientErrorReportingEnabled(true);
    const api = await import('./api');

    await expect(api.forgotPassword('kari@example.no')).resolves.toBeNull();
    await expect(api.request('/api/v1/companies/12/register')).resolves.toBeNull();

    const reportsBeforeBad = fetchMock.mock.calls.filter(([u]) =>
      String(u).endsWith('/api/v1/klientfeil'),
    );
    expect(reportsBeforeBad).toHaveLength(0);

    await expect(api.request('/api/v1/auth/providers')).rejects.toMatchObject({
      name: 'ApiError',
      code: 'invalid_json',
    });
    const reportedKinds = fetchMock.mock.calls
      .filter(([u]) => String(u).endsWith('/api/v1/klientfeil'))
      .map(([, init]) => JSON.parse(String((init as RequestInit | undefined)?.body)).kind);
    expect(reportedKinds).toContain('api_invalid_json');
  });
});

describe('Kontohjelp query bounds and fallback behaviour', () => {
  it('preserves multi-sentence questions up to the query cap and truncates oversized inputs', async () => {
    const emptyReply = {
      company_id: null,
      query: '',
      category: 'alle',
      scenarios: [],
      accounts: [],
      glossary: [],
      route_context: null,
      company_context: null,
    };
    const { api, fetchMock } = await load({}, emptyReply);

    const naturalQuestion =
      'Hvordan bokfører jeg kjøp av programvare fra utlandet i et norsk AS når vi allerede er mva-registrert, og hvilken konto og mva-kode skal brukes?';
    expect(naturalQuestion.length).toBeGreaterThan(120);
    await api.getPublicKontohjelp({ q: naturalQuestion, side: '/ki/' });

    const [firstInput] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL];
    const firstUrl = new URL(String(firstInput));
    expect(firstUrl.pathname).toBe('/api/v1/kontohjelp');
    expect(firstUrl.searchParams.get('q')).toBe(naturalQuestion);
    expect(firstUrl.searchParams.get('side')).toBe('/ki/');

    const hugeQuestion = `${'spørsmål om mva og kontoplan '.repeat(35)}slutt`;
    const hugeSide = `/${'a'.repeat(140)}/`;
    await api.getPublicKontohjelp({ q: hugeQuestion, side: hugeSide });

    const [secondInput] = fetchMock.mock.calls[1] as unknown as [RequestInfo | URL];
    const secondUrl = new URL(String(secondInput));
    const sentQ = secondUrl.searchParams.get('q') ?? '';
    expect(sentQ.length).toBeGreaterThan(0);
    expect(sentQ.length).toBeLessThanOrEqual(api.MAX_KONTOHJELP_QUERY_LENGTH);
    expect(secondUrl.searchParams.get('side')).toBe('/');

    // Wordless strings still clamp cleanly to MAX_KONTOHJELP_QUERY_LENGTH.
    expect(api.truncateKontohjelpQuery('x'.repeat(700)).length).toBe(
      api.MAX_KONTOHJELP_QUERY_LENGTH,
    );
  });

  it('does not retry getPublicKontohjelp twice when no company is active, and falls back once when company search fails', async () => {
    const failingPublicFetch = vi.fn(
      async (_input: RequestInfo | URL) => new Response('fail', { status: 503 }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage({}) });
    vi.stubGlobal('document', { documentElement: { dataset: { auth: 'inn' } } });
    vi.stubGlobal('fetch', failingPublicFetch);
    vi.resetModules();

    const { fetchKontohjelp } = await import('./helpdrawer');
    const guestRes = await fetchKontohjelp('mva-oppgjør', '/ki/');
    expect(guestRes).toBeNull();
    const publicCalls = failingPublicFetch.mock.calls.filter(([url]) =>
      String(url).includes('/api/v1/kontohjelp'),
    );
    expect(publicCalls).toHaveLength(1);

    const fallbackReply = {
      company_id: null,
      query: 'mva-oppgjør',
      category: 'alle',
      scenarios: [],
      accounts: [],
      glossary: [],
      route_context: null,
      company_context: null,
    };
    const companyThenPublicFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/v1/companies/12/kontohjelp')) {
        return new Response(JSON.stringify({ detail: 'Utløpt økt' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify(fallbackReply), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('document', { documentElement: { dataset: { auth: 'inn' } } });
    vi.stubGlobal('fetch', companyThenPublicFetch);
    vi.resetModules();

    const { fetchKontohjelp: fetchWithCompany } = await import('./helpdrawer');
    const recovered = await fetchWithCompany('mva-oppgjør', '/ki/');
    expect(recovered).toEqual(fallbackReply);
    const kontohjelpUrls = companyThenPublicFetch.mock.calls
      .map(([url]) => String(url))
      .filter((url) => url.includes('/kontohjelp'));
    expect(kontohjelpUrls).toHaveLength(2);
    expect(kontohjelpUrls[0]).toContain('/api/v1/companies/12/kontohjelp');
    expect(kontohjelpUrls[1]).toContain('/api/v1/kontohjelp');
  });
});

describe('purpose-scoped ID-porten and Altinn systembruker API helpers', () => {
  async function loadTyped(...responses: Response[]) {
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        responses.shift() ?? new Response('{}', { status: 200 }),
    );
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompany(12)) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();
    return { api: await import('./api'), fetchMock };
  }

  it('encodes optional purpose on status and start URL and defaults purposes to []', async () => {
    const { api, fetchMock } = await loadTyped(
      new Response(JSON.stringify({ available: true, logged_in: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const status = await api.getGovernmentLoginStatus('mva');
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/v1/skatt/status?purpose=mva');
    expect(status.purposes).toEqual([]);

    expect(api.governmentLoginStartUrl('/mva/#2026-1', 'mva')).toContain(
      '/api/v1/skatt/idporten/start?redirect_to=%2Fmva%2F%232026-1&purpose=mva&lang=nb',
    );
    expect(api.governmentLoginStartUrl('/godkjenning/')).not.toContain('purpose=');
    expect(new URL(api.governmentLoginStartUrl('/godkjenning/')).searchParams.get('lang')).toBe(
      'nb',
    );

    vi.stubGlobal('window', { localStorage: fakeStorage({ ...storedCompany(12), 'myntos.lang': 'en' }) });
    const enIdpUrl = new URL(api.governmentLoginStartUrl('/mva/#2026-1', 'mva'));
    expect(enIdpUrl.searchParams.get('purpose')).toBe('mva');
    expect(enIdpUrl.searchParams.get('lang')).toBe('en');
  });

  it('appends active UI language to payslipPdfUrl and localizes streaming fallback errors in English', async () => {
    const { api: nbApi } = await load(storedCompany(12));
    const nbPayslip = new URL(nbApi.payslipPdfUrl(12, 5, 99));
    expect(nbPayslip.pathname).toBe('/api/v1/companies/12/lonn/kjoringer/5/lonnsslipp/99/pdf');
    expect(nbPayslip.searchParams.get('lang')).toBe('nb');

    const enStorage = { ...storedCompany(12), 'myntos.lang': 'en' };
    const { api: enApi } = await load(enStorage);
    const enPayslip = new URL(enApi.payslipPdfUrl(12, 5, 99));
    expect(enPayslip.searchParams.get('lang')).toBe('en');

    // Empty body on streaming responses and truncated streams produce English messages when EN is active.
    const nullBodyFetch = vi.fn(async () => ({ ok: true, status: 200, body: null }) as unknown as Response);
    vi.stubGlobal('window', { localStorage: fakeStorage(enStorage) });
    vi.stubGlobal('fetch', nullBodyFetch);
    vi.resetModules();
    const streamApi = await import('./api');

    await expect(streamApi.interpretDocumentStreaming(12, [], undefined)).rejects.toThrow(
      'Could not read the response from the server.',
    );
    await expect(streamApi.streamRouteKiIntent(12, 'test', 'free')).rejects.toThrow(
      'Could not read the response from the server.',
    );
    await expect(streamApi.streamKiChatMessage(12, 4, 'test', 'free')).rejects.toThrow(
      'Could not read the response from the server.',
    );

    const truncatedFetch = vi.fn(
      async () =>
        new Response('event: status\ndata: {"fase":"tenker"}\n\n', {
          status: 200,
          headers: { 'Content-Type': 'text/event-stream' },
        }),
    );
    vi.stubGlobal('fetch', truncatedFetch);

    await expect(streamApi.interpretDocumentStreaming(12, [], undefined)).rejects.toThrow(
      'Reading was interrupted before the suggestion finished.',
    );
    await expect(streamApi.streamRouteKiIntent(12, 'test', 'free')).rejects.toThrow(
      'The response was interrupted before it finished. Please try again.',
    );
    await expect(streamApi.streamKiChatMessage(12, 4, 'test', 'free')).rejects.toThrow(
      'The response was interrupted before it finished. Please try again.',
    );
  });

  it('sends resources and even_if_claimed options for systembruker create and refresh', async () => {
    const reply = {
      company_id: 12,
      available: true,
      approved: false,
      system_id: '938193045_myntos',
      system_user: null,
      resource_labels: {},
      default_resources: [],
      company_verified: false,
    };
    const ok = () =>
      new Response(JSON.stringify(reply), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });

    const { api, fetchMock } = await loadTyped(ok(), ok(), ok(), ok());

    await api.createSystemUserRequest(12, {
      resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
      even_if_claimed: true,
    });
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
      even_if_claimed: true,
    });

    await api.createSystemUserRequest(12, ['ske-frister']);
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toEqual({
      resources: ['ske-frister'],
    });

    await api.refreshSystemUserStatus(12);
    expect(fetchMock.mock.calls[2]?.[1]?.body).toBeUndefined();

    await api.refreshSystemUserStatus(12, { even_if_claimed: true });
    expect(JSON.parse(String(fetchMock.mock.calls[3]?.[1]?.body))).toEqual({
      even_if_claimed: true,
    });
  });

  it('calls releaseUnconfirmedEmail and updateAccountEmail with the expected payloads', async () => {
    const updatedUser = {
      id: 7,
      email: 'ekte@example.no',
      full_name: 'Kari Nordmann',
      email_verified: false,
      email_released: false,
      has_password: false,
      providers: ['bankid'],
    };
    const { api, fetchMock } = await loadTyped(
      new Response(null, { status: 204 }),
      new Response(JSON.stringify(updatedUser), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    await expect(api.releaseUnconfirmedEmail('tok-123')).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0]?.[0]).toContain('/api/v1/auth/email/release');
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe('POST');
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ token: 'tok-123' });

    await expect(api.updateAccountEmail('ekte@example.no')).resolves.toEqual(updatedUser);
    expect(fetchMock.mock.calls[1]?.[0]).toContain('/api/v1/account/email');
    expect(fetchMock.mock.calls[1]?.[1]?.method).toBe('PUT');
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toEqual({
      email: 'ekte@example.no',
    });
  });

  it('sends the selected KI level in multipart FormData for readKiFile when provided', async () => {
    const okPayload = { text: 'Kvittering 199 kr', empty: false, filename: 'k.jpg', char_count: 17 };
    const { api, fetchMock } = await loadTyped(
      new Response(JSON.stringify(okPayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
      new Response(JSON.stringify(okPayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const file = new File(['img'], 'k.jpg', { type: 'image/jpeg' });

    await api.readKiFile(12, file, 'ultra');
    const firstBody = fetchMock.mock.calls[0]?.[1]?.body as FormData;
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/v1/companies/12/ki/les');
    expect(firstBody).toBeInstanceOf(FormData);
    expect(firstBody.get('level')).toBe('ultra');
    expect((firstBody.get('file') as File | null)?.name).toBe('k.jpg');

    await api.readKiFile(12, file);
    const secondBody = fetchMock.mock.calls[1]?.[1]?.body as FormData;
    expect(secondBody.get('level')).toBeNull();
  });

  it('enforces inward company scope on streamAiEndpoint SSE responses', async () => {
    const encoder = new TextEncoder();
    const ssePayload = `event: forslag\ndata: ${JSON.stringify({ company_id: 99, lines: [] })}\n\n`;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(ssePayload));
        controller.close();
      },
    });
    const { api } = await loadTyped(
      new Response(body, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    );

    await expect(api.draftFakturaStreaming(12, 'Konsulenttimer')).rejects.toBeInstanceOf(
      api.WrongCompanyError,
    );
  });
});
