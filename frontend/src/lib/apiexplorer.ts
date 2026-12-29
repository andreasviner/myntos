/**
 * Pure TypeScript engine for the self-hosted Myntos API explorer (/api/).
 *
 * Parses the live OpenAPI 3.1 schema served at `/api/v1/openapi.json`,
 * supports instant multi-facet filtering, resolves `$ref` schemas with cycle
 * protection, synthesizes realistic JSON examples, and generates ready-to-run
 * cURL, TypeScript, and Python snippets with zero external dependencies.
 */

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

export type AccessFilter = 'all' | 'agent' | 'integration' | 'public' | 'browser';

export type SnippetLanguage = 'curl' | 'typescript' | 'python';

export interface OpenApiTagGroup {
  name: string;
  tags: string[];
}

export interface OpenApiParameter {
  name: string;
  in: 'path' | 'query' | 'header' | 'cookie';
  required?: boolean;
  description?: string;
  schema?: Record<string, unknown>;
}

export interface OpenApiResponseInfo {
  status: string;
  description: string;
  contentType: string | null;
  schema: Record<string, unknown> | null;
}

export interface ParsedOperation {
  id: string;
  method: HttpMethod;
  path: string;
  operationId: string;
  summary: string;
  description: string;
  tags: string[];
  keyScope: 'read' | 'write' | 'post' | 'none' | null;
  approvalLabel: string | null;
  isPreview: boolean;
  isSend: boolean;
  needsIdPorten: boolean;
  integrationPurpose: string | null;
  parameters: OpenApiParameter[];
  requestBodyContentType: string | null;
  requestBodyRequired: boolean;
  requestBodySchema: Record<string, unknown> | null;
  responses: OpenApiResponseInfo[];
  supportsIdempotency: boolean;
}

export interface ParsedOpenApi {
  version: string;
  title: string;
  baseUrl: string;
  operations: ParsedOperation[];
  tags: Map<string, string>;
  tagGroups: OpenApiTagGroup[];
  stats: {
    totalOperations: number;
    keyAccessibleCount: number;
    integrationCount: number;
    publicCount: number;
    tagCount: number;
  };
  raw: Record<string, unknown>;
}

export interface OperationFilter {
  query?: string;
  method?: HttpMethod | 'ALL';
  access?: AccessFilter;
  tagGroup?: string;
  tag?: string;
}

export interface ScopeBadge {
  label: string;
  tone: 'ok' | 'info' | 'warn' | 'muted';
}

const VALID_METHODS: readonly HttpMethod[] = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'];

/** Follow a local JSON Pointer (`#/components/...`) inside the OpenAPI document. */
export function resolveJsonRef(
  ref: string,
  rootDoc: Record<string, unknown>,
): Record<string, unknown> | null {
  if (!ref.startsWith('#/')) return null;
  const parts = ref
    .slice(2)
    .split('/')
    .map((segment) => segment.replace(/~1/g, '/').replace(/~0/g, '~'));
  let current: unknown = rootDoc;
  for (const part of parts) {
    if (current === null || typeof current !== 'object') return null;
    current = (current as Record<string, unknown>)[part];
  }
  return current !== null && typeof current === 'object'
    ? (current as Record<string, unknown>)
    : null;
}

function resolveParameter(
  rawParam: unknown,
  rootDoc: Record<string, unknown>,
): OpenApiParameter | null {
  if (rawParam === null || typeof rawParam !== 'object') return null;
  const obj = rawParam as Record<string, unknown>;
  const resolved = typeof obj.$ref === 'string' ? resolveJsonRef(obj.$ref, rootDoc) : obj;
  if (!resolved) return null;
  const name = typeof resolved.name === 'string' ? resolved.name : '';
  const loc = resolved.in;
  if (!name || (loc !== 'path' && loc !== 'query' && loc !== 'header' && loc !== 'cookie')) {
    return null;
  }
  return {
    name,
    in: loc,
    required: Boolean(resolved.required),
    description: typeof resolved.description === 'string' ? resolved.description : undefined,
    schema:
      resolved.schema && typeof resolved.schema === 'object'
        ? (resolved.schema as Record<string, unknown>)
        : undefined,
  };
}

/** Parse a raw OpenAPI 3.1 JSON document into structured operations and metadata. */
export function parseOpenApiDocument(
  rawDoc: Record<string, unknown>,
  fallbackBaseUrl = 'https://api.myntos.no',
): ParsedOpenApi {
  const info = (rawDoc.info && typeof rawDoc.info === 'object'
    ? rawDoc.info
    : {}) as Record<string, unknown>;
  const servers = Array.isArray(rawDoc.servers) ? rawDoc.servers : [];
  const firstServer =
    servers[0] && typeof servers[0] === 'object'
      ? (servers[0] as Record<string, unknown>).url
      : null;
  const baseUrl =
    typeof firstServer === 'string' && firstServer.trim()
      ? firstServer.replace(/\/+$/, '')
      : fallbackBaseUrl.replace(/\/+$/, '');

  const tags = new Map<string, string>();
  if (Array.isArray(rawDoc.tags)) {
    for (const entry of rawDoc.tags) {
      if (entry && typeof entry === 'object') {
        const t = entry as Record<string, unknown>;
        if (typeof t.name === 'string') {
          tags.set(t.name, typeof t.description === 'string' ? t.description : '');
        }
      }
    }
  }

  const tagGroups: OpenApiTagGroup[] = [];
  const rawGroups = rawDoc['x-tagGroups'];
  if (Array.isArray(rawGroups)) {
    for (const grp of rawGroups) {
      if (grp && typeof grp === 'object') {
        const g = grp as Record<string, unknown>;
        if (typeof g.name === 'string' && Array.isArray(g.tags)) {
          tagGroups.push({
            name: g.name,
            tags: g.tags.filter((item): item is string => typeof item === 'string'),
          });
        }
      }
    }
  }

  const operations: ParsedOperation[] = [];
  const paths =
    rawDoc.paths && typeof rawDoc.paths === 'object'
      ? (rawDoc.paths as Record<string, unknown>)
      : {};

  for (const [path, rawItem] of Object.entries(paths)) {
    if (!rawItem || typeof rawItem !== 'object') continue;
    const item = rawItem as Record<string, unknown>;
    const sharedParams = Array.isArray(item.parameters) ? item.parameters : [];

    for (const method of VALID_METHODS) {
      const rawOp = item[method.toLowerCase()];
      if (!rawOp || typeof rawOp !== 'object') continue;
      const op = rawOp as Record<string, unknown>;

      const rawScope = op['x-myntos-key-scope'];
      const keyScope: ParsedOperation['keyScope'] =
        rawScope === 'read' || rawScope === 'write' || rawScope === 'post' || rawScope === 'none'
          ? rawScope
          : null;

      const opParams = [...sharedParams, ...(Array.isArray(op.parameters) ? op.parameters : [])]
        .map((p) => resolveParameter(p, rawDoc))
        .filter((p): p is OpenApiParameter => p !== null);

      const supportsIdempotency = opParams.some(
        (p) => p.in === 'header' && p.name.toLowerCase() === 'idempotency-key',
      );

      let requestBodyContentType: string | null = null;
      let requestBodyRequired = false;
      let requestBodySchema: Record<string, unknown> | null = null;
      if (op.requestBody && typeof op.requestBody === 'object') {
        const rb = op.requestBody as Record<string, unknown>;
        requestBodyRequired = Boolean(rb.required);
        const content =
          rb.content && typeof rb.content === 'object'
            ? (rb.content as Record<string, unknown>)
            : null;
        if (content) {
          const preferred =
            'application/json' in content ? 'application/json' : Object.keys(content)[0] ?? null;
          if (preferred) {
            requestBodyContentType = preferred;
            const media = content[preferred];
            if (media && typeof media === 'object' && 'schema' in media) {
              const s = (media as Record<string, unknown>).schema;
              if (s && typeof s === 'object') {
                requestBodySchema = s as Record<string, unknown>;
              }
            }
          }
        }
      }

      const responses: OpenApiResponseInfo[] = [];
      if (op.responses && typeof op.responses === 'object') {
        for (const [statusCode, rawResp] of Object.entries(op.responses as Record<string, unknown>)) {
          if (!rawResp || typeof rawResp !== 'object') continue;
          const resp = rawResp as Record<string, unknown>;
          let contentType: string | null = null;
          let schema: Record<string, unknown> | null = null;
          if (resp.content && typeof resp.content === 'object') {
            const c = resp.content as Record<string, unknown>;
            const ct = 'application/json' in c ? 'application/json' : Object.keys(c)[0] ?? null;
            if (ct) {
              contentType = ct;
              const media = c[ct];
              if (media && typeof media === 'object' && 'schema' in media) {
                const s = (media as Record<string, unknown>).schema;
                if (s && typeof s === 'object') {
                  schema = s as Record<string, unknown>;
                }
              }
            }
          }
          responses.push({
            status: statusCode,
            description: typeof resp.description === 'string' ? resp.description : '',
            contentType,
            schema,
          });
        }
      }

      const opTags = Array.isArray(op.tags)
        ? op.tags.filter((t): t is string => typeof t === 'string')
        : [];
      for (const t of opTags) {
        if (!tags.has(t)) tags.set(t, '');
      }

      const operationId =
        typeof op.operationId === 'string' ? op.operationId : `${method.toLowerCase()}_${path}`;

      operations.push({
        id: `${method} ${path}`,
        method,
        path,
        operationId,
        summary: typeof op.summary === 'string' ? op.summary : operationId,
        description: typeof op.description === 'string' ? op.description.trim() : '',
        tags: opTags,
        keyScope,
        approvalLabel:
          typeof op['x-myntos-approval-label'] === 'string'
            ? op['x-myntos-approval-label']
            : null,
        isPreview: op['x-myntos-key-preview'] === true,
        isSend: op['x-myntos-key-send'] === true,
        needsIdPorten: op['x-myntos-key-id-porten'] === true,
        integrationPurpose:
          typeof op['x-myntos-integration'] === 'string' ? op['x-myntos-integration'] : null,
        parameters: opParams,
        requestBodyContentType,
        requestBodyRequired,
        requestBodySchema,
        responses,
        supportsIdempotency,
      });
    }
  }

  let keyAccessibleCount = 0;
  let integrationCount = 0;
  let publicCount = 0;
  for (const op of operations) {
    if (op.keyScope === 'read' || op.keyScope === 'write' || op.keyScope === 'post') {
      keyAccessibleCount += 1;
    } else if (op.keyScope === 'none') {
      publicCount += 1;
    }
    if (op.integrationPurpose !== null) {
      integrationCount += 1;
    }
  }

  return {
    version: typeof info.version === 'string' ? info.version : '1.0',
    title: typeof info.title === 'string' ? info.title : 'Myntos API',
    baseUrl,
    operations,
    tags,
    tagGroups,
    stats: {
      totalOperations: operations.length,
      keyAccessibleCount,
      integrationCount,
      publicCount,
      tagCount: tags.size,
    },
    raw: rawDoc,
  };
}

/** Filter parsed operations by search text, method, key access level, tag group, and tag. */
export function filterOperations(
  parsed: ParsedOpenApi,
  filter: OperationFilter,
): ParsedOperation[] {
  const query = (filter.query ?? '').trim().toLowerCase();
  const method = filter.method && filter.method !== 'ALL' ? filter.method : null;
  const access = filter.access ?? 'all';
  const selectedTag = (filter.tag ?? '').trim();

  let groupTags: Set<string> | null = null;
  if (filter.tagGroup && filter.tagGroup !== 'ALL') {
    const found = parsed.tagGroups.find((g) => g.name === filter.tagGroup);
    if (found) groupTags = new Set(found.tags);
  }

  return parsed.operations.filter((op) => {
    if (method && op.method !== method) return false;
    if (access === 'agent' && !['read', 'write', 'post'].includes(op.keyScope ?? '')) return false;
    if (access === 'integration' && op.integrationPurpose === null) return false;
    if (access === 'public' && op.keyScope !== 'none') return false;
    if (access === 'browser' && op.keyScope !== null) return false;
    if (selectedTag && !op.tags.includes(selectedTag)) return false;
    if (groupTags && !op.tags.some((t) => groupTags.has(t))) return false;
    if (query) {
      const haystack =
        `${op.method} ${op.path} ${op.operationId} ${op.summary} ${op.description} ${op.tags.join(' ')} ${op.approvalLabel ?? ''}`.toLowerCase();
      if (!haystack.includes(query)) return false;
    }
    return true;
  });
}

/** Concise Norwegian Bokmål badges describing key access rules on an operation. */
export function scopeBadges(op: ParsedOperation): ScopeBadge[] {
  const badges: ScopeBadge[] = [];
  if (op.keyScope === 'none') {
    badges.push({ label: 'Åpen uten nøkkel', tone: 'ok' });
  } else if (op.keyScope === 'read') {
    badges.push({ label: 'Nøkkel: read', tone: 'ok' });
  } else if (op.keyScope === 'write') {
    badges.push({
      label: op.isPreview ? 'Nøkkel: write (forhåndsvisning)' : 'Nøkkel: write',
      tone: 'info',
    });
  } else if (op.keyScope === 'post') {
    badges.push({
      label: op.isSend ? 'Nøkkel: post (krever godkjenning)' : 'Nøkkel: post',
      tone: 'warn',
    });
  } else {
    badges.push({ label: 'Kun innlogget bruker', tone: 'muted' });
  }

  if (op.integrationPurpose) {
    badges.push({ label: `Integrasjonsnøkkel: ${op.integrationPurpose}`, tone: 'info' });
  }
  if (op.supportsIdempotency) {
    badges.push({ label: 'Idempotency-Key', tone: 'muted' });
  }
  return badges;
}

/** Human-readable type label for a JSON Schema node (resolving `$ref` and `anyOf`). */
export function describeSchemaType(
  rawSchema: Record<string, unknown> | null | undefined,
  rootDoc: Record<string, unknown>,
): string {
  if (!rawSchema) return 'any';
  if (typeof rawSchema.$ref === 'string') {
    return rawSchema.$ref.split('/').pop() ?? 'object';
  }
  if (Array.isArray(rawSchema.anyOf)) {
    const parts = rawSchema.anyOf
      .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
      .map((item) => describeSchemaType(item, rootDoc));
    return [...new Set(parts)].join(' | ');
  }
  if (Array.isArray(rawSchema.enum)) {
    const preview = rawSchema.enum
      .slice(0, 4)
      .map((v) => JSON.stringify(v))
      .join(' | ');
    return rawSchema.enum.length > 4 ? `${preview} | …` : preview;
  }
  if (rawSchema.type === 'array') {
    const items =
      rawSchema.items && typeof rawSchema.items === 'object'
        ? describeSchemaType(rawSchema.items as Record<string, unknown>, rootDoc)
        : 'any';
    return `array<${items}>`;
  }
  if (typeof rawSchema.type === 'string') {
    if (typeof rawSchema.format === 'string') {
      return `${rawSchema.type} (${rawSchema.format})`;
    }
    return rawSchema.type;
  }
  return 'object';
}

function exampleForPrimitive(
  name: string,
  schema: Record<string, unknown>,
): unknown {
  if ('example' in schema) return schema.example;
  if ('default' in schema && schema.default !== null) return schema.default;
  if (Array.isArray(schema.enum) && schema.enum.length > 0) return schema.enum[0];

  const lower = name.toLowerCase();
  const fmt = typeof schema.format === 'string' ? schema.format : '';
  const type = typeof schema.type === 'string' ? schema.type : '';

  if (type === 'boolean') return false;
  if (type === 'integer') {
    if (lower.includes('year') || lower === 'aar') return 2026;
    if (lower.includes('month') || lower === 'maaned') return 11;
    if (lower.includes('limit')) return 50;
    return 1;
  }
  if (type === 'number') return 100;

  if (fmt === 'date') return '2026-11-29';
  if (fmt === 'date-time') return '2026-11-29T12:00:00Z';
  if (fmt === 'email') return 'post@eksempel.no';
  if (fmt === 'uri' || lower.includes('url')) return 'https://eksempel.no/webhook';
  if (lower.includes('orgnr')) return '910000004';
  if (
    lower.includes('amount') ||
    lower.includes('price') ||
    lower.includes('debit') ||
    lower.includes('credit') ||
    lower.includes('total')
  ) {
    return '1250.00';
  }
  if (lower.includes('currency')) return 'NOK';
  if (lower.includes('account_number') || lower === 'konto') return '3000';
  if (lower.includes('tax_code')) return '3';
  if (lower.includes('country')) return 'NO';
  if (lower.includes('language')) return 'nb';
  return 'eksempel';
}

/** Synthesize a clean, realistic JSON example for any OpenAPI 3.1 schema with cycle protection. */
export function synthesizeExample(
  rawSchema: Record<string, unknown> | null | undefined,
  rootDoc: Record<string, unknown>,
  fieldName = '',
  seenRefs: ReadonlySet<string> = new Set(),
  depth = 0,
): unknown {
  if (!rawSchema || depth > 5) return null;

  if (typeof rawSchema.$ref === 'string') {
    if (seenRefs.has(rawSchema.$ref)) return {};
    const target = resolveJsonRef(rawSchema.$ref, rootDoc);
    if (!target) return {};
    const nextSeen = new Set(seenRefs);
    nextSeen.add(rawSchema.$ref);
    return synthesizeExample(target, rootDoc, fieldName, nextSeen, depth + 1);
  }

  if ('example' in rawSchema) return rawSchema.example;

  if (Array.isArray(rawSchema.anyOf)) {
    const nonNull = rawSchema.anyOf.find(
      (branch): branch is Record<string, unknown> =>
        Boolean(branch && typeof branch === 'object' && (branch as Record<string, unknown>).type !== 'null'),
    );
    return nonNull ? synthesizeExample(nonNull, rootDoc, fieldName, seenRefs, depth + 1) : null;
  }

  if (rawSchema.type === 'array') {
    const items = rawSchema.items;
    if (items && typeof items === 'object') {
      return [
        synthesizeExample(items as Record<string, unknown>, rootDoc, fieldName, seenRefs, depth + 1),
      ];
    }
    return [];
  }

  if (rawSchema.type === 'object' || (rawSchema.properties && typeof rawSchema.properties === 'object')) {
    const props =
      rawSchema.properties && typeof rawSchema.properties === 'object'
        ? (rawSchema.properties as Record<string, unknown>)
        : {};
    const required = new Set(
      Array.isArray(rawSchema.required)
        ? rawSchema.required.filter((item): item is string => typeof item === 'string')
        : [],
    );
    const out: Record<string, unknown> = {};
    let added = 0;
    for (const [key, propSchema] of Object.entries(props)) {
      if (!propSchema || typeof propSchema !== 'object') continue;
      // Show all required fields plus up to 6 optional ones so examples stay readable.
      if (!required.has(key) && added >= 6) continue;
      out[key] = synthesizeExample(
        propSchema as Record<string, unknown>,
        rootDoc,
        key,
        seenRefs,
        depth + 1,
      );
      added += 1;
    }
    return out;
  }

  return exampleForPrimitive(fieldName, rawSchema);
}

/** Substitute `{param}` placeholders and append non-empty query parameters safely. */
function encodeSafePathSegment(raw: string, fallback: string): string {
  const value = raw.trim() || fallback;
  let decoded = value;
  try {
    decoded = decodeURIComponent(value);
  } catch {
    decoded = value;
  }
  // WHATWG URL parsing collapses `.`, `..`, `%2e`, and `%2e%2e` segments, so
  // fall back to the safe default instead of allowing path traversal.
  if (value === '.' || value === '..' || decoded === '.' || decoded === '..') {
    return encodeURIComponent(fallback);
  }
  return encodeURIComponent(value);
}

/** True when `targetUrl` stays on the exact same origin as `baseUrl`. */
export function isSameOriginApiUrl(targetUrl: string, baseUrl: string): boolean {
  try {
    const base = new URL(baseUrl);
    const target = new URL(targetUrl);
    return (
      (target.protocol === 'https:' || target.protocol === 'http:') &&
      target.origin === base.origin
    );
  } catch {
    return false;
  }
}

export function buildRequestUrl(
  baseUrl: string,
  pathTemplate: string,
  pathParams: Readonly<Record<string, string>>,
  queryParams: Readonly<Record<string, string>>,
): string {
  const normalizedPath = `/${pathTemplate.trim().replace(/^\/+/, '')}`;
  const resolvedPath = normalizedPath.replace(/\{([^}]+)\}/g, (_match, rawName: string) => {
    const supplied = (pathParams[rawName] ?? '').trim();
    const fallback = rawName.includes('year') || rawName === 'aar' ? '2026' : '1';
    return encodeSafePathSegment(supplied, fallback);
  });
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(queryParams)) {
    const trimmed = v.trim();
    if (trimmed) search.set(k, trimmed);
  }
  const qs = search.toString();
  const base = baseUrl.replace(/\/+$/, '');
  return qs ? `${base}${resolvedPath}?${qs}` : `${base}${resolvedPath}`;
}

/** Generate copy-ready cURL, TypeScript, or Python code for any operation. */
export function buildCodeSnippet(
  op: ParsedOperation,
  rootDoc: Record<string, unknown>,
  lang: SnippetLanguage,
  baseUrl = 'https://api.myntos.no',
): string {
  const pathDefaults: Record<string, string> = {};
  const queryDefaults: Record<string, string> = {};
  for (const param of op.parameters) {
    if (param.in === 'path') {
      pathDefaults[param.name] =
        param.name === 'aar' || param.name.includes('year') ? '2026' : '1';
    } else if (param.in === 'query' && param.required) {
      queryDefaults[param.name] =
        param.name === 'aar' || param.name.includes('year') ? '2026' : 'eksempel';
    }
  }
  const url = buildRequestUrl(baseUrl, op.path, pathDefaults, queryDefaults);

  const headers: Record<string, string> = {};
  if (op.keyScope === 'read' || op.keyScope === 'write' || op.keyScope === 'post') {
    headers.Authorization = 'Bearer myntos_at_DIN_TILGANGSNOKKEL';
  } else if (op.integrationPurpose) {
    headers.Authorization = 'Bearer myntos_ik_DIN_INTEGRASJONSNOKKEL';
  } else if (op.keyScope === null && !op.path.startsWith('/api/v1/auth/')) {
    headers.Authorization = 'Bearer DIN_SESJONSTOKEN';
  }
  if (op.supportsIdempotency) {
    headers['Idempotency-Key'] = '550e8400-e29b-41d4-a716-446655440000';
  }
  if ((op.keyScope === 'write' || op.keyScope === 'post') && !op.isPreview) {
    headers['Myntos-Note'] = 'Kort forklaring til godkjenning';
  }

  const hasJsonBody =
    op.requestBodySchema !== null &&
    (op.requestBodyContentType === null || op.requestBodyContentType.includes('json'));
  const exampleBody = hasJsonBody
    ? synthesizeExample(op.requestBodySchema, rootDoc)
    : null;
  if (hasJsonBody) {
    headers['Content-Type'] = 'application/json';
  }

  if (lang === 'curl') {
    const lines = [`curl -X ${op.method} "${url}"`];
    for (const [k, v] of Object.entries(headers)) {
      lines.push(`  -H "${k}: ${v}"`);
    }
    if (exampleBody !== null) {
      const escapedBody = JSON.stringify(exampleBody, null, 2).replace(/'/g, "'\\''");
      lines.push(`  -d '${escapedBody}'`);
    }
    return lines.join(' \\\n');
  }

  if (lang === 'typescript') {
    const headerLines = Object.entries(headers)
      .map(([k, v]) => `    '${k}': '${v}',`)
      .join('\n');
    const bodyBlock =
      exampleBody !== null
        ? `\n  body: JSON.stringify(${JSON.stringify(exampleBody, null, 2).replace(/\n/g, '\n  ')}),`
        : '';
    return `const response = await fetch('${url}', {\n  method: '${op.method}',\n  headers: {\n${headerLines}\n  },${bodyBlock}\n});\n\nif (!response.ok) {\n  const err = await response.json();\n  throw new Error(\`\${response.status} \${err.code}: \${err.detail}\`);\n}\n\nconst data = await response.json();\nconsole.log(data);`;
  }

  // Python (httpx)
  const pyHeaders = Object.entries(headers)
    .map(([k, v]) => `    "${k}": "${v}",`)
    .join('\n');
  const pyBody =
    exampleBody !== null ? `\n    json=${toPythonLiteral(exampleBody, 4)},` : '';
  return `import httpx\n\nresponse = httpx.request(\n    "${op.method}",\n    "${url}",\n    headers={\n${pyHeaders}\n    },${pyBody}\n)\nresponse.raise_for_status()\nprint(response.json())`;
}

/** Serialize a JSON-compatible value as a Python literal without corrupting strings. */
function toPythonLiteral(value: unknown, baseIndent: number): string {
  if (value === null || value === undefined) return 'None';
  if (typeof value === 'boolean') return value ? 'True' : 'False';
  if (typeof value === 'number' || typeof value === 'string') return JSON.stringify(value);
  const pad = ' '.repeat(baseIndent);
  const childPad = ' '.repeat(baseIndent + 4);
  if (Array.isArray(value)) {
    if (value.length === 0) return '[]';
    const items = value.map((item) => `${childPad}${toPythonLiteral(item, baseIndent + 4)}`);
    return `[\n${items.join(',\n')}\n${pad}]`;
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return '{}';
    const lines = entries.map(
      ([k, v]) => `${childPad}${JSON.stringify(k)}: ${toPythonLiteral(v, baseIndent + 4)}`,
    );
    return `{\n${lines.join(',\n')}\n${pad}}`;
  }
  return 'None';
}
