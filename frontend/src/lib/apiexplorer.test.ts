import { describe, expect, it } from 'vitest';
import {
  buildCodeSnippet,
  buildRequestUrl,
  describeSchemaType,
  filterOperations,
  isSameOriginApiUrl,
  parseOpenApiDocument,
  scopeBadges,
  synthesizeExample,
} from './apiexplorer';

const SAMPLE_DOC: Record<string, unknown> = {
  openapi: '3.1.0',
  info: { title: 'Myntos API', version: '0.1.0' },
  servers: [{ url: 'https://api.myntos.no' }],
  tags: [
    { name: 'meta', description: 'Liveness and error codes' },
    { name: 'faktura', description: 'Sales invoices' },
    { name: 'webhooks', description: 'Outbound webhooks' },
  ],
  'x-tagGroups': [
    { name: 'Start, Auth & Webhooks', tags: ['meta', 'webhooks'] },
    { name: 'Invoicing & Projects', tags: ['faktura'] },
  ],
  components: {
    parameters: {
      IdempotencyKey: {
        name: 'Idempotency-Key',
        in: 'header',
        required: false,
        schema: { type: 'string' },
      },
    },
    schemas: {
      CreateInvoice: {
        type: 'object',
        required: ['buyer_name', 'total_amount', 'issue_date'],
        properties: {
          buyer_name: { type: 'string' },
          total_amount: { type: 'string' },
          issue_date: { type: 'string', format: 'date' },
          self_ref: { $ref: '#/components/schemas/CreateInvoice' },
        },
      },
    },
  },
  paths: {
    '/api/v1/health': {
      get: {
        operationId: 'meta_health',
        summary: 'Health check',
        description: 'Returns ok.',
        tags: ['meta'],
        'x-myntos-key-scope': 'none',
        responses: {
          '200': {
            description: 'OK',
            content: { 'application/json': { schema: { type: 'object' } } },
          },
        },
      },
    },
    '/api/v1/companies/{company_id}/faktura': {
      post: {
        operationId: 'faktura_create',
        summary: 'Create draft invoice',
        description: 'Starts a new draft.',
        tags: ['faktura'],
        'x-myntos-key-scope': 'write',
        'x-myntos-approval-label': 'lage et utkast til faktura',
        'x-myntos-integration': 'faktura',
        parameters: [
          { name: 'company_id', in: 'path', required: true, schema: { type: 'integer' } },
          { $ref: '#/components/parameters/IdempotencyKey' },
        ],
        requestBody: {
          required: true,
          content: {
            'application/json': {
              schema: { $ref: '#/components/schemas/CreateInvoice' },
            },
          },
        },
        responses: {
          '201': { description: 'Created' },
        },
      },
    },
    '/api/v1/companies/{company_id}/webhooks': {
      get: {
        operationId: 'webhooks_list',
        summary: 'List webhooks',
        description: 'Human-only admin route.',
        tags: ['webhooks'],
        parameters: [
          { name: 'company_id', in: 'path', required: true, schema: { type: 'integer' } },
        ],
        responses: { '200': { description: 'OK' } },
      },
    },
  },
};

describe('parseOpenApiDocument and filterOperations', () => {
  const parsed = parseOpenApiDocument(SAMPLE_DOC);

  it('parses operations, stats, tags, tag groups, and $ref parameters', () => {
    expect(parsed.baseUrl).toBe('https://api.myntos.no');
    expect(parsed.stats).toEqual({
      totalOperations: 3,
      keyAccessibleCount: 1,
      integrationCount: 1,
      publicCount: 1,
      tagCount: 3,
    });
    const postFaktura = parsed.operations.find((op) => op.operationId === 'faktura_create');
    expect(postFaktura).toBeDefined();
    expect(postFaktura?.supportsIdempotency).toBe(true);
    expect(postFaktura?.integrationPurpose).toBe('faktura');
    expect(postFaktura?.approvalLabel).toBe('lage et utkast til faktura');
  });

  it('filters by query, method, access level, tag group, and tag', () => {
    expect(filterOperations(parsed, { query: 'draft' }).map((o) => o.operationId)).toEqual([
      'faktura_create',
    ]);
    expect(filterOperations(parsed, { method: 'GET' }).map((o) => o.operationId)).toEqual([
      'meta_health',
      'webhooks_list',
    ]);
    expect(filterOperations(parsed, { access: 'integration' }).map((o) => o.operationId)).toEqual([
      'faktura_create',
    ]);
    expect(filterOperations(parsed, { access: 'public' }).map((o) => o.operationId)).toEqual([
      'meta_health',
    ]);
    expect(filterOperations(parsed, { access: 'browser' }).map((o) => o.operationId)).toEqual([
      'webhooks_list',
    ]);
    expect(
      filterOperations(parsed, { tagGroup: 'Start, Auth & Webhooks' }).map((o) => o.operationId),
    ).toEqual(['meta_health', 'webhooks_list']);
    expect(filterOperations(parsed, { tag: 'webhooks' }).map((o) => o.operationId)).toEqual([
      'webhooks_list',
    ]);
  });
});

describe('schema inspection, examples, and snippets', () => {
  const parsed = parseOpenApiDocument(SAMPLE_DOC);
  const postFaktura = parsed.operations.find((op) => op.operationId === 'faktura_create')!;

  it('synthesizes realistic examples without looping on circular $refs', () => {
    const example = synthesizeExample(postFaktura.requestBodySchema, parsed.raw) as Record<
      string,
      unknown
    >;
    expect(example.buyer_name).toBe('eksempel');
    expect(example.total_amount).toBe('1250.00');
    expect(example.issue_date).toBe('2026-11-29');
    expect(example.self_ref).toEqual({});
  });

  it('describes schema types cleanly', () => {
    expect(describeSchemaType({ $ref: '#/components/schemas/CreateInvoice' }, parsed.raw)).toBe(
      'CreateInvoice',
    );
    expect(
      describeSchemaType({ anyOf: [{ type: 'string', format: 'date' }, { type: 'null' }] }, parsed.raw),
    ).toBe('string (date) | null');
    expect(describeSchemaType({ type: 'array', items: { type: 'integer' } }, parsed.raw)).toBe(
      'array<integer>',
    );
  });

  it('builds valid URLs with path and query substitution', () => {
    expect(
      buildRequestUrl(
        'https://api.myntos.no/',
        '/api/v1/companies/{company_id}/bilag',
        { company_id: '42' },
        { aar: '2026', sok: 'husleie', empty: '   ' },
      ),
    ).toBe('https://api.myntos.no/api/v1/companies/42/bilag?aar=2026&sok=husleie');
  });

  it('prevents dot-segment path traversal and verifies same-origin API URLs', () => {
    const dotUrl = buildRequestUrl(
      'https://api.myntos.no',
      '/api/v1/companies/{company_id}/bilag',
      { company_id: '..' },
      {},
    );
    expect(dotUrl).toBe('https://api.myntos.no/api/v1/companies/1/bilag');
    expect(new URL(dotUrl).pathname).toBe('/api/v1/companies/1/bilag');

    const encodedDotUrl = buildRequestUrl(
      'https://api.myntos.no',
      '/api/v1/companies/{company_id}/bilag',
      { company_id: '%2e%2e' },
      {},
    );
    expect(new URL(encodedDotUrl).pathname).toBe('/api/v1/companies/1/bilag');

    const normalized = buildRequestUrl('https://api.myntos.no', '//evil.example/x', {}, {});
    expect(normalized).toBe('https://api.myntos.no/evil.example/x');

    expect(isSameOriginApiUrl('https://api.myntos.no/api/v1/agent/me', 'https://api.myntos.no')).toBe(true);
    expect(isSameOriginApiUrl('https://evil.example/api/v1/agent/me', 'https://api.myntos.no')).toBe(false);
    expect(isSameOriginApiUrl('javascript:alert(1)', 'https://api.myntos.no')).toBe(false);
  });

  it('generates cURL, TypeScript, and Python snippets including auth and Idempotency-Key', () => {
    const curl = buildCodeSnippet(postFaktura, parsed.raw, 'curl');
    expect(curl).toContain('curl -X POST "https://api.myntos.no/api/v1/companies/1/faktura"');
    expect(curl).toContain('Authorization: Bearer myntos_at_');
    expect(curl).toContain('Idempotency-Key:');
    expect(curl).toContain('Myntos-Note:');
    expect(curl).toContain('"total_amount": "1250.00"');

    const ts = buildCodeSnippet(postFaktura, parsed.raw, 'typescript');
    expect(ts).toContain("method: 'POST'");
    expect(ts).toContain('JSON.stringify');

    const py = buildCodeSnippet(postFaktura, parsed.raw, 'python');
    expect(py).toContain('import httpx');
    expect(py).toContain('"POST"');
  });

  it('escapes single quotes in cURL JSON body snippets so shell quoting stays intact', () => {
    const quotedOp = {
      ...postFaktura,
      requestBodySchema: {
        type: 'object',
        required: ['note'],
        properties: {
          note: { type: 'string', example: "O'Brien's invoice" },
        },
      },
    };
    const curl = buildCodeSnippet(quotedOp, parsed.raw, 'curl');
    expect(curl).toContain(`"note": "O'\\''Brien'\\''s invoice"`);
  });

  it('emits Python booleans and None without corrupting string values containing true, false, or null', () => {
    const literalOp = {
      ...postFaktura,
      requestBodySchema: {
        type: 'object',
        required: ['enabled', 'archived', 'external_ref', 'note'],
        properties: {
          enabled: { type: 'boolean', example: true },
          archived: { type: 'boolean', example: false },
          external_ref: { type: 'string', example: null },
          note: { type: 'string', example: 'Set true or false when null' },
        },
      },
    };
    const py = buildCodeSnippet(literalOp, parsed.raw, 'python');
    expect(py).toContain('"enabled": True');
    expect(py).toContain('"archived": False');
    expect(py).toContain('"external_ref": None');
    expect(py).toContain('"note": "Set true or false when null"');
  });

  it('produces clear Bokmål scope badges', () => {
    expect(scopeBadges(postFaktura).map((b) => b.label)).toEqual([
      'Nøkkel: write',
      'Integrasjonsnøkkel: faktura',
      'Idempotency-Key',
    ]);
  });
});
