import { afterEach, describe, expect, it, vi } from 'vitest';

describe('selfhost_urls', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it('keeps hosted myntos.no docs byte-for-byte unchanged', async () => {
    vi.stubEnv('SITE', 'https://myntos.no');
    vi.stubEnv('PUBLIC_API_BASE_URL', 'https://api.myntos.no');
    const { rewriteSelfHostDocUrls } = await import('./selfhost_urls');
    const sample = 'API: https://api.myntos.no/api/v1 Web: https://myntos.no/llms.txt';
    expect(rewriteSelfHostDocUrls(sample)).toBe(sample);
  });

  it('rewrites hosted URLs to single-origin self-hosted site when PUBLIC_API_BASE_URL is empty', async () => {
    vi.stubEnv('SITE', 'https://regnskap.example.no');
    vi.stubEnv('PUBLIC_API_BASE_URL', '');
    const { rewriteSelfHostDocUrls } = await import('./selfhost_urls');
    const sample =
      'API: https://api.myntos.no/api/v1/agent/token Web: https://myntos.no/llms.txt Repo: https://github.com/andreasviner/myntos';
    expect(rewriteSelfHostDocUrls(sample)).toBe(
      'API: https://regnskap.example.no/api/v1/agent/token Web: https://regnskap.example.no/llms.txt Repo: https://github.com/andreasviner/myntos',
    );
  });

  it('rewrites API URLs separately for split-origin self-hosting', async () => {
    vi.stubEnv('SITE', 'https://regnskap.example.no');
    vi.stubEnv('PUBLIC_API_BASE_URL', 'https://api.example.no');
    const { rewriteSelfHostDocUrls } = await import('./selfhost_urls');
    const sample = 'API: https://api.myntos.no/api/v1/mcp Docs: https://myntos.no/api/';
    expect(rewriteSelfHostDocUrls(sample)).toBe(
      'API: https://api.example.no/api/v1/mcp Docs: https://regnskap.example.no/api/',
    );
  });
});
