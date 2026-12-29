/**
 * The words /godkjenning/ uses for a waiting request.
 *
 * A request shown as something milder than it is would be approved blind, so
 * the heading, the finality and the outcome are asserted rather than trusted.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  approvalHeading,
  canAllowMottakMailFuture,
  canAllowPsd2Future,
  consequence,
  filingPage,
  isFinal,
  needsLogin,
  outcomeBanner,
  outcomeText,
  outcomeTone,
  pageFor,
  requestFields,
  waitingBadge,
} from './approvals';
import {
  appendUniqueApprovals,
  localizedOutcomeBanner,
  localizedPageLabel,
  localizedPagerInfo,
} from './approvals_i18n';
import { LANG_STORAGE_KEY } from './i18n';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('approvalHeading', () => {
  it('names the key and what its route does', () => {
    expect(approvalHeading({ kind: 'request', key_name: 'Claude', label: 'føre en betaling' })).toBe(
      '«Claude» vil føre en betaling',
    );
  });

  it('reads a request to file as a request to the person', () => {
    expect(
      approvalHeading({
        kind: 'filing',
        key_name: 'Regnskapsskript',
        label: 'at du sender mva-meldingen for 3. termin 2026',
      }),
    ).toBe('«Regnskapsskript» ber deg om at du sender mva-meldingen for 3. termin 2026');
  });
});

describe('filingPage', () => {
  it('sends an MVA request to its termin, and to the right melding', () => {
    expect(filingPage({ type: 'mva_melding', aar: 2026, termin: 3, naering: null })).toEqual({
      href: '/mva/#2026-3',
      label: 'Gå til MVA-siden',
    });
    expect(filingPage({ type: 'mva_melding', aar: 2026, termin: 3, naering: 'alminnelig' }).href).toBe(
      '/mva/#alminnelig-2026-3',
    );
  });

  it('sends a skattemelding request to its year', () => {
    expect(filingPage({ type: 'skattemelding', aar: 2025, termin: null, naering: null })).toEqual({
      href: '/skattemelding/#2025',
      label: 'Gå til skattemeldingen',
    });
  });
});

describe('isFinal', () => {
  it('marks what cannot be undone', () => {
    expect(isFinal({ scope: 'post' })).toBe(true);
    expect(isFinal({ scope: 'write' })).toBe(false);
  });
});

describe('consequence', () => {
  const request = { kind: 'request' as const, scope: 'post', sends_out: false, needs_id_porten: false };

  it('says a filing goes to Skatteetaten with the person’s own login', () => {
    expect(consequence({ ...request, sends_out: true, needs_id_porten: true })).toMatch(
      /^Når du godkjenner, sendes dette til Skatteetaten med din egen ID-porten-innlogging/,
    );
  });

  it('says anything else that leaves Myntos cannot be called back', () => {
    expect(consequence({ ...request, sends_out: true })).toMatch(/ut av Myntos.*hentes tilbake/);
  });

  it('explains PSD2 bank-data access on PSD2 requests', () => {
    expect(consequence({ ...request, scope: 'read', is_psd2: true })).toBe(
      'Når du godkjenner, får nøkkelen tilgang til bankopplysninger fra PSD2 (Open Banking) for denne forespørselen.',
    );
    // Outbound PSD2 sends (e.g. consent initiation) keep the outbound warning.
    expect(consequence({ ...request, sends_out: true, is_psd2: true })).toMatch(
      /ut av Myntos.*hentes tilbake/,
    );
  });

  it('explains always-approve sender and bulk-import changes clearly', () => {
    expect(
      consequence({
        ...request,
        scope: 'write',
        always_approve: true,
        path: '/api/v1/companies/7/mottak/godkjente-avsendere',
      }),
    ).toMatch(/godkjennes avsenderen.*Ingen innloggingstilgang/);
    expect(
      consequence({
        ...request,
        scope: 'write',
        always_approve: true,
        path: '/api/v1/companies/7/mottak/masseimport',
      }),
    ).toMatch(/timegrensen.*72 timer/);
    expect(consequence({ ...request, scope: 'write', always_approve: true, path: '/api/v1/companies/7/other' })).toMatch(
      /krever alltid din godkjenning/,
    );
  });

  it('keeps a posting’s warning, and says nothing for what can be changed back', () => {
    expect(consequence(request)).toMatch(/^Dette kan ikke angres/);
    expect(consequence({ ...request, scope: 'write' })).toBeNull();
    expect(consequence({ ...request, kind: 'filing', sends_out: true, needs_id_porten: true })).toBeNull();
  });
});

describe('canAllowPsd2Future', () => {
  const base = {
    kind: 'request' as const,
    is_own: true,
    is_psd2: true,
    sends_out: false,
    key_psd2_read_allowed: false,
  };

  it('offers future PSD2 access only to the key owner on non-send PSD2 requests when not yet allowed', () => {
    expect(canAllowPsd2Future(base)).toBe(true);
    expect(canAllowPsd2Future({ ...base, is_own: false })).toBe(false);
    expect(canAllowPsd2Future({ ...base, is_psd2: false })).toBe(false);
    expect(canAllowPsd2Future({ ...base, sends_out: true })).toBe(false);
    expect(canAllowPsd2Future({ ...base, key_psd2_read_allowed: true })).toBe(false);
    expect(canAllowPsd2Future({ ...base, kind: 'filing' })).toBe(false);
  });
});

describe('needsLogin', () => {
  const filing = { kind: 'request' as const, is_own: true, needs_id_porten: true };
  const out = { available: true, logged_in: false };

  it('offers the login to the person who approves, while they have none', () => {
    expect(needsLogin(filing, out)).toBe(true);
    expect(needsLogin(filing, { ...out, logged_in: true })).toBe(false);
  });

  it('offers nothing where it cannot help', () => {
    expect(needsLogin({ ...filing, is_own: false }, out)).toBe(false);
    expect(needsLogin({ ...filing, needs_id_porten: false }, out)).toBe(false);
    expect(needsLogin(filing, { ...out, available: false })).toBe(false);
  });

  it('requires a matching ID-porten purpose when the approval names one', () => {
    const mvaApproval = { ...filing, id_porten_purpose: 'mva' as const };
    expect(needsLogin(mvaApproval, { available: true, logged_in: true, purposes: ['bekreft'] })).toBe(
      true,
    );
    expect(
      needsLogin(mvaApproval, { available: true, logged_in: true, purposes: ['bekreft', 'mva'] }),
    ).toBe(false);
    expect(needsLogin(mvaApproval, { available: true, logged_in: false, purposes: [] })).toBe(true);
    // Falls back to logged_in when purposes is absent or id_porten_purpose is null.
    expect(needsLogin(mvaApproval, { available: true, logged_in: true })).toBe(false);
    expect(
      needsLogin(
        { ...filing, id_porten_purpose: null },
        { available: true, logged_in: true, purposes: [] },
      ),
    ).toBe(false);
  });
});

describe('pageFor', () => {
  it('finds the page a request touches', () => {
    expect(pageFor('/api/v1/companies/7/cashflow')?.href).toBe('/kontantstrom/');
    expect(pageFor('/api/v1/companies/7/faktura/12/utsted')?.href).toBe('/faktura/');
    expect(pageFor('/api/v1/companies/7/mva/spesifikasjoner')?.href).toBe('/mva-justeringer/');
    expect(pageFor('/api/v1/companies/7/mva/innstillinger')?.href).toBe('/mva/');
    expect(pageFor('/api/v1/companies/7/manuelt-bilag/12/reversering')?.href).toBe('/manuelt-bilag/');
    expect(pageFor('/api/v1/companies/7/anlegg/avskrivning')?.href).toBe('/anlegg/');
    expect(pageFor('/api/v1/companies/7/dimensjoner/3/verdier')?.href).toBe('/avdelinger/');
    expect(pageFor('/api/v1/companies/7/dimensjonsverdier/9')?.href).toBe('/avdelinger/');
    expect(pageFor('/api/v1/companies/7/aksjonaer/send')?.href).toBe('/aksjonaer/');
    expect(pageFor('/api/v1/companies/7/aarsregnskap/klargjor')?.href).toBe('/aarsregnskap/');
    expect(pageFor('/api/v1/companies/7/aarsregnskap/innsendinger/3/signer')?.href).toBe(
      '/aarsregnskap/',
    );
    expect(pageFor('/api/v1/companies/7/betalinger/bankkobling/oversikt')).toEqual({
      href: '/organisasjon/#bankintegrasjon',
      label: 'Bankintegrasjon',
    });
    expect(pageFor('/api/v1/companies/7/mottak/godkjente-avsendere')).toEqual({
      href: '/innkommende/',
      label: 'Innboks',
    });
    expect(pageFor('/api/v1/companies/7/likviditet')).toEqual({
      href: '/likviditet/',
      label: 'Likviditetsprognose',
    });
  });

  it('does not guess at a path it does not know', () => {
    expect(pageFor('/api/v1/companies/7/noe-annet')).toBeNull();
  });
});

describe('requestFields', () => {
  it('lists what was sent and leaves out what is empty', () => {
    expect(
      requestFields({ gross_amount: '1250.00', description: 'Kontor', party_id: null, lines: [1] }),
    ).toEqual([
      ['gross_amount', '1250.00'],
      ['description', 'Kontor'],
      ['lines', '[\n  1\n]'],
    ]);
  });

  it('shows query parameters and non-object JSON payloads so nothing is hidden', () => {
    expect(requestFields(null)).toEqual([]);
    expect(requestFields('tekst')).toEqual([['innhold', 'tekst']]);
    expect(requestFields([1, 2])).toEqual([['innhold', '[\n  1,\n  2\n]']]);
    expect(requestFields(null, 'dry_run=false&mode=strict')).toEqual([
      ['?dry_run', 'false'],
      ['?mode', 'strict'],
    ]);
  });
});

describe('outcomeText', () => {
  it('says plainly that it was done', () => {
    expect(outcomeText({ status: 'done', result: {}, attachments: [] })).toBe('Utført.');
  });

  it('names a receipt that did not reach the archive', () => {
    expect(
      outcomeText({
        status: 'done',
        result: {},
        attachments: [{ filename: 'kvittering.pdf', status: 415, body: null }],
      }),
    ).toContain('«kvittering.pdf» kom ikke i bilagsarkivet');
  });

  it('carries the reason Myntos gave for refusing it', () => {
    expect(
      outcomeText({ status: 'failed', result: { detail: 'året er avsluttet' }, attachments: [] }),
    ).toBe('Myntos avviste det: året er avsluttet');
  });
});

describe('outcomeTone', () => {
  it('marks completed approvals green and refusals or uncertain runs red', () => {
    expect(outcomeTone({ status: 'done' })).toBe('ok');
    expect(outcomeTone({ status: 'failed' })).toBe('error');
    expect(outcomeTone({ status: 'running' })).toBe('error');
  });
});

describe('outcomeBanner', () => {
  const base = {
    kind: 'request' as const,
    key_name: 'Claude',
    label: 'sende skattemeldingen til kontroll hos Skatteetaten',
    path: '/api/v1/companies/7/skattemelding/kontroll',
    attachments: [],
  };

  it('builds a green banner with a link to the page when done', () => {
    expect(outcomeBanner({ ...base, status: 'done', result: {} })).toEqual({
      tone: 'ok',
      heading: '«Claude» vil sende skattemeldingen til kontroll hos Skatteetaten',
      message: 'Utført.',
      link: { href: '/skattemelding/', label: 'Se Skattemelding' },
    });
  });

  it('builds a red banner without a link when Myntos refused the request', () => {
    expect(
      outcomeBanner({
        ...base,
        status: 'failed',
        result: { detail: 'Skjemaet mangler.' },
      }),
    ).toEqual({
      tone: 'error',
      heading: '«Claude» vil sende skattemeldingen til kontroll hos Skatteetaten',
      message: 'Myntos avviste det: Skjemaet mangler.',
      link: null,
    });
  });

  it('mentions ongoing PSD2 access and links to Tilgang when allow-for-future succeeded', () => {
    expect(
      outcomeBanner(
        {
          ...base,
          label: 'se bankoversikt og saldoer fra Open Banking (PSD2)',
          path: '/api/v1/companies/7/betalinger/bankkobling/oversikt',
          status: 'done',
          result: {},
        },
        { enabledPsd2Future: true },
      ),
    ).toEqual({
      tone: 'ok',
      heading: '«Claude» vil se bankoversikt og saldoer fra Open Banking (PSD2)',
      message:
        'Utført. Direkte PSD2-banktilgang er nå slått på for nøkkelen inntil du slår den av under Innstillinger → Tilgang.',
      link: { href: '/organisasjon/#tilgang', label: 'Administrer tilgang' },
    });
  });

  it('mentions ongoing Innboks email reading and links to Tilgang when allow-for-future succeeded', () => {
    expect(
      outcomeBanner(
        {
          ...base,
          label: 'lese e-postbilag og søppelpost i Innboks',
          path: '/api/v1/companies/7/mottak/epost',
          status: 'done',
          result: [],
        },
        { enabledMottakMailFuture: true },
      ),
    ).toEqual({
      tone: 'ok',
      heading: '«Claude» vil lese e-postbilag og søppelpost i Innboks',
      message:
        'Utført. Direkte lesetilgang til e-post i Innboks er nå slått på for nøkkelen inntil du slår den av under Innstillinger → Tilgang.',
      link: { href: '/organisasjon/#tilgang', label: 'Administrer tilgang' },
    });
  });

  it('offers allow-future and untrusted-email consequence for Mottatt mail approvals', () => {
    expect(
      consequence({
        kind: 'request',
        scope: 'read',
        sends_out: false,
        always_approve: false,
        needs_id_porten: false,
        is_psd2: false,
        is_mottak_mail: true,
        path: '/api/v1/companies/7/mottak/epost',
      }),
    ).toContain('upålitelig tekst');
    expect(
      canAllowMottakMailFuture({
        kind: 'request',
        is_own: true,
        is_mottak_mail: true,
        sends_out: false,
        key_mottak_mail_read_allowed: false,
      }),
    ).toBe(true);
    expect(
      canAllowMottakMailFuture({
        kind: 'request',
        is_own: true,
        is_mottak_mail: true,
        sends_out: false,
        key_mottak_mail_read_allowed: true,
      }),
    ).toBe(false);
    expect(
      canAllowMottakMailFuture({
        kind: 'request',
        is_own: false,
        is_mottak_mail: true,
        sends_out: false,
        key_mottak_mail_read_allowed: false,
      }),
    ).toBe(false);
  });

  it('keeps the page link when a run stopped in an uncertain state so the person can check', () => {
    expect(outcomeBanner({ ...base, status: 'running', result: null })).toEqual({
      tone: 'error',
      heading: '«Claude» vil sende skattemeldingen til kontroll hos Skatteetaten',
      message:
        'Den ble startet, men vi vet ikke om den ble fullført. Sjekk regnskapet før du ber om den igjen.',
      link: { href: '/skattemelding/', label: 'Se Skattemelding' },
    });
  });
});

describe('waitingBadge', () => {
  it('is empty when nothing waits, so the badge hides', () => {
    expect(waitingBadge(0)).toBe('');
    expect(waitingBadge(3)).toBe('3');
  });
});

describe('approvals_i18n localization', () => {
  it('translates Mva-registrering and outcome banner in English mode', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(localizedPageLabel('Mva-registrering')).toBe('VAT registration');
    const banner = localizedOutcomeBanner({
      id: 1,
      company_id: 7,
      kind: 'request',
      status: 'done',
      scope: 'post',
      label: 'register for VAT',
      sends_out: false,
      needs_id_porten: false,
      note: null,
      target: [],
      method: 'POST',
      path: '/api/v1/companies/7/mva/registrering',
      query: '',
      body: null,
      form: null,
      files: [],
      filing: null,
      key_id: 1,
      key_name: 'Claude',
      person_name: 'Kari',
      is_own: true,
      created_at: '2026-12-01T10:00:00Z',
      expires_at: '2026-12-15T10:00:00Z',
      decided_at: '2026-12-01T10:01:00Z',
      decision_note: null,
      result_status: 200,
      result: {},
      attachments: [],
      url: '',
    });
    expect(banner).toEqual({
      tone: 'ok',
      heading: '"Claude" wants to register for VAT',
      message: 'Completed.',
      link: { href: '/mva-registrering/', label: 'View VAT registration' },
    });
    // Ensure LANG_STORAGE_KEY import is active and tested cleanly.
    expect(LANG_STORAGE_KEY).toBe('myntos.lang');
  });

  it('deduplicates paged approvals by waiting/decided partition and localizes pager hints', () => {
    const base = {
      company_id: 7,
      kind: 'request' as const,
      scope: 'post',
      label: 'føre en betaling',
      sends_out: false,
      needs_id_porten: false,
      note: null,
      target: [],
      method: 'POST',
      path: '/api/v1/companies/7/cashflow',
      query: '',
      body: null,
      form: null,
      files: [],
      filing: null,
      key_id: 1,
      key_name: 'Claude',
      person_name: 'Kari',
      is_own: true,
      created_at: '2026-12-01T10:00:00Z',
      expires_at: '2026-12-15T10:00:00Z',
      decided_at: null,
      decision_note: null,
      result_status: null,
      result: null,
      attachments: [],
      url: '',
    };
    const waiting = [{ ...base, id: 1, status: 'pending' as const }];
    appendUniqueApprovals(
      waiting,
      [
        { ...base, id: 1, status: 'pending' as const },
        { ...base, id: 2, status: 'pending' as const },
        { ...base, id: 3, status: 'done' as const },
      ],
      true,
    );
    expect(waiting.map((item) => item.id)).toEqual([1, 2]);
    expect(localizedPagerInfo('waiting', 2)).toContain('2 ventende');
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(localizedPagerInfo('decided', 5)).toContain('Showing 5 decided');
  });
});
