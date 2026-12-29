/**
 * Interactive OpenAPI 3.1 explorer and live error-code catalog controller
 * for `/api/` (extracted from `api.astro` for modularity).
 */

import {
  buildCodeSnippet,
  buildRequestUrl,
  describeSchemaType,
  filterOperations,
  isSameOriginApiUrl,
  parseOpenApiDocument,
  scopeBadges,
  synthesizeExample,
  type AccessFilter,
  type HttpMethod,
  type ParsedOpenApi,
  type ParsedOperation,
  type SnippetLanguage,
} from './apiexplorer';
import { el, setStatus, show } from './dom';
import { applyLanguageHeader, t } from './i18n';

interface PortalConfig {
  apiBase: string;
  openApiUrl: string;
}

interface ErrorCatalogEntry {
  code: string;
  http_status: number;
  description: string;
}

/** Append plain paragraphs with inline `code` spans using DOM nodes only (zero innerHTML). */
function appendRichParagraphs(container: HTMLElement, text: string): void {
  const blocks = text.split(/\n{2,}/).filter((b) => b.trim().length > 0);
  for (const block of blocks) {
    const p = document.createElement('p');
    const parts = block.split(/(``[^`]+``|`[^`]+`)/g);
    for (const part of parts) {
      if (part.startsWith('``') && part.endsWith('``') && part.length > 4) {
        const code = document.createElement('code');
        code.textContent = part.slice(2, -2);
        p.append(code);
      } else if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
        const code = document.createElement('code');
        code.textContent = part.slice(1, -1);
        p.append(code);
      } else {
        p.append(document.createTextNode(part));
      }
    }
    container.append(p);
  }
}

export function initApiPortalPage(): void {
  const configNode = document.getElementById('api-portal-config');
  const rawConfig: PortalConfig = configNode
    ? (JSON.parse(configNode.textContent ?? '{}') as PortalConfig)
    : {
        apiBase: 'https://api.myntos.no',
        openApiUrl: 'https://api.myntos.no/api/v1/openapi.json',
      };
  const resolvedApiBase = rawConfig.apiBase || window.location.origin;
  const config: PortalConfig = {
    apiBase: resolvedApiBase,
    openApiUrl: rawConfig.openApiUrl.startsWith('/')
      ? `${resolvedApiBase}${rawConfig.openApiUrl}`
      : rawConfig.openApiUrl,
  };

  // On self-hosted deployments, rewrite static example endpoints and links
  // inside `/api/` to this instance's live API and site origin so copy-pasted
  // cURL / MCP / SDK commands never point at hosted myntos.no.
  const siteOrigin = window.location.origin.replace(/\/+$/, '');
  if (siteOrigin !== 'https://myntos.no') {
    const openApiAnchor = document.getElementById('api-openapi-link') as HTMLAnchorElement | null;
    if (openApiAnchor) openApiAnchor.href = config.openApiUrl;
    for (const node of document.querySelectorAll<HTMLElement>(
      '.api-page pre code, .api-page code[id], .api-page a[href*="api.myntos.no"]',
    )) {
      if (node instanceof HTMLAnchorElement && node.href.includes('https://api.myntos.no')) {
        node.href = node.href.replaceAll('https://api.myntos.no', config.apiBase);
      }
      const txt = node.textContent;
      if (txt && (txt.includes('https://api.myntos.no') || txt.includes('https://myntos.no/'))) {
        node.textContent = txt
          .replaceAll('https://api.myntos.no', config.apiBase)
          .replaceAll('https://myntos.no/', `${siteOrigin}/`);
      }
    }
  }

  // --- Quickstart tabs and copy buttons ---
  const qsTabs = [...document.querySelectorAll<HTMLButtonElement>('[data-qs-tab]')];
  const activateQsTab = (target: string | undefined, focusTab = false): void => {
    for (const other of qsTabs) {
      const selected = other.dataset.qsTab === target;
      other.setAttribute('aria-selected', String(selected));
      other.tabIndex = selected ? 0 : -1;
      if (selected && focusTab) other.focus();
    }
    document.querySelectorAll<HTMLElement>('[data-qs-panel]').forEach((panel) => {
      show(panel, panel.dataset.qsPanel === target);
    });
  };
  for (const btn of qsTabs) {
    btn.tabIndex = btn.getAttribute('aria-selected') === 'true' ? 0 : -1;
    btn.addEventListener('click', () => activateQsTab(btn.dataset.qsTab));
    btn.addEventListener('keydown', (event) => {
      const index = qsTabs.indexOf(btn);
      if (index === -1) return;
      let nextIndex: number | null = null;
      if (event.key === 'ArrowRight') nextIndex = (index + 1) % qsTabs.length;
      else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + qsTabs.length) % qsTabs.length;
      else if (event.key === 'Home') nextIndex = 0;
      else if (event.key === 'End') nextIndex = qsTabs.length - 1;
      if (nextIndex === null) return;
      event.preventDefault();
      activateQsTab(qsTabs[nextIndex]?.dataset.qsTab, true);
    });
  }

  document.querySelectorAll<HTMLButtonElement>('[data-copy-target]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const sel = btn.dataset.copyTarget;
      const source = sel ? document.querySelector(sel) : null;
      const text = source?.textContent ?? '';
      if (!text || !navigator.clipboard?.writeText) return;
      const orig = btn.dataset.copyOrigLabel ?? btn.textContent ?? '';
      btn.dataset.copyOrigLabel = orig;
      void navigator.clipboard
        .writeText(text)
        .then(() => {
          btn.textContent = t('Kopiert!', 'Copied!');
          window.setTimeout(() => {
            btn.textContent = orig;
          }, 1400);
        })
        .catch(() => undefined);
    });
  });

  // --- Interactive OpenAPI 3.1 explorer ---
  const searchInput = el<HTMLInputElement>('#exp-search');
  const groupSelect = el<HTMLSelectElement>('#exp-group');
  const accessSelect = el<HTMLSelectElement>('#exp-access');
  const methodBar = el<HTMLElement>('#exp-methods');
  const countEl = el<HTMLElement>('#exp-count');
  const tagStrip = el<HTMLElement>('#exp-tags');
  const loadingBox = el<HTMLElement>('#exp-loading');
  const errorEl = el<HTMLElement>('#exp-error');
  const gridEl = el<HTMLElement>('#exp-grid');
  const listEl = el<HTMLElement>('#exp-list');
  const emptyDetail = el<HTMLElement>('#exp-empty-detail');
  const detailBody = el<HTMLElement>('#exp-detail-body');
  const statOps = document.getElementById('stat-ops');
  const statAgentOps = document.getElementById('stat-agent-ops');

  let parsedDoc: ParsedOpenApi | null = null;
  let selectedMethod: HttpMethod | 'ALL' = 'ALL';
  let selectedTag = '';
  let selectedOpId: string | null = null;
  let activeSnippetLang: SnippetLanguage = 'curl';
  // Kept strictly in memory for the current tab, never persisted to storage.
  let memoryBearerToken = '';

  function clearMemoryToken(): void {
    memoryBearerToken = '';
    for (const input of detailBody.querySelectorAll<HTMLInputElement>('input[type="password"]')) {
      input.value = '';
    }
  }

  window.addEventListener('pagehide', clearMemoryToken);

  function renderTags(): void {
    if (!parsedDoc) return;
    tagStrip.replaceChildren();

    const groupName = groupSelect.value;
    const allowedTags =
      groupName === 'ALL'
        ? [...parsedDoc.tags.keys()]
        : (parsedDoc.tagGroups.find((g) => g.name === groupName)?.tags ?? []);

    const allChip = document.createElement('button');
    allChip.type = 'button';
    allChip.className = selectedTag === '' ? 'tag-chip active' : 'tag-chip';
    allChip.textContent = 'Alle tags';
    allChip.addEventListener('click', () => {
      selectedTag = '';
      renderTags();
      renderList();
    });
    tagStrip.append(allChip);

    for (const tag of allowedTags) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = selectedTag === tag ? 'tag-chip active' : 'tag-chip';
      chip.textContent = tag;
      chip.title = parsedDoc.tags.get(tag) ?? '';
      chip.addEventListener('click', () => {
        selectedTag = selectedTag === tag ? '' : tag;
        renderTags();
        renderList();
      });
      tagStrip.append(chip);
    }
  }

  function renderDetail(op: ParsedOperation): void {
    if (!parsedDoc) return;
    const doc = parsedDoc;
    show(emptyDetail, false);
    show(detailBody, true);
    detailBody.replaceChildren();

    const head = document.createElement('div');
    head.className = 'det-head';
    const methodBadge = document.createElement('span');
    methodBadge.className = `m-badge m-${op.method}`;
    methodBadge.textContent = op.method;
    const pathEl = document.createElement('code');
    pathEl.className = 'det-path';
    pathEl.setAttribute('data-no-translate', '');
    pathEl.textContent = op.path;
    head.append(methodBadge, pathEl);
    detailBody.append(head);

    const meta = document.createElement('div');
    meta.className = 'det-meta';
    const oidBadge = document.createElement('span');
    oidBadge.className = 'scope-badge';
    oidBadge.setAttribute('data-no-translate', '');
    oidBadge.textContent = `operationId: ${op.operationId}`;
    meta.append(oidBadge);
    for (const badge of scopeBadges(op)) {
      const span = document.createElement('span');
      span.className =
        badge.tone === 'ok'
          ? 'scope-badge scope-ok'
          : badge.tone === 'warn'
            ? 'scope-badge scope-warn'
            : 'scope-badge';
      span.textContent = badge.label;
      meta.append(span);
    }
    if (op.approvalLabel) {
      const appr = document.createElement('span');
      appr.className = 'scope-badge';
      appr.textContent = `Godkjenningstekst: «${op.approvalLabel}»`;
      meta.append(appr);
    }
    detailBody.append(meta);

    if (op.description) {
      const desc = document.createElement('div');
      desc.className = 'det-desc';
      appendRichParagraphs(desc, op.description);
      detailBody.append(desc);
    }

    // Parameters
    if (op.parameters.length > 0) {
      const block = document.createElement('div');
      block.className = 'det-block';
      const h4 = document.createElement('h4');
      h4.textContent = 'Parametere';
      const table = document.createElement('table');
      table.className = 'param-table';
      const thead = document.createElement('thead');
      const htr = document.createElement('tr');
      for (const col of ['Navn', 'Sted', 'Type', 'Påkrevd']) {
        const th = document.createElement('th');
        th.textContent = col;
        htr.append(th);
      }
      thead.append(htr);
      const tbody = document.createElement('tbody');
      for (const param of op.parameters) {
        const tr = document.createElement('tr');
        const tdName = document.createElement('td');
        const code = document.createElement('code');
        code.textContent = param.name;
        tdName.append(code);
        const tdIn = document.createElement('td');
        tdIn.textContent = param.in;
        const tdType = document.createElement('td');
        tdType.textContent = describeSchemaType(param.schema, doc.raw);
        const tdReq = document.createElement('td');
        tdReq.textContent = param.required ? 'Ja' : 'Valgfri';
        tr.append(tdName, tdIn, tdType, tdReq);
        tbody.append(tr);
      }
      table.append(thead, tbody);
      const wrap = document.createElement('div');
      wrap.className = 'table-scroll';
      wrap.append(table);
      block.append(h4, wrap);
      detailBody.append(block);
    }

    // Code examples (cURL / TypeScript / Python)
    const snippetBlock = document.createElement('div');
    snippetBlock.className = 'det-block';
    const snippetTitle = document.createElement('h4');
    snippetTitle.textContent = 'Eksempelkode';
    const langBar = document.createElement('div');
    langBar.className = 'code-tabs';
    const langTabList = document.createElement('div');
    langTabList.className = 'code-tabs-group';
    langTabList.setAttribute('role', 'tablist');
    langTabList.setAttribute('aria-label', t('Språk for eksempelkode', 'Example code language'));
    const pre = document.createElement('pre');
    const codeNode = document.createElement('code');
    pre.append(codeNode);

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-ghost btn-small';
    copyBtn.textContent = 'Kopier kode';
    copyBtn.addEventListener('click', () => {
      if (!navigator.clipboard?.writeText) return;
      void navigator.clipboard
        .writeText(codeNode.textContent ?? '')
        .then(() => {
          copyBtn.textContent = 'Kopiert!';
          window.setTimeout(() => {
            copyBtn.textContent = 'Kopier kode';
          }, 1200);
        })
        .catch(() => undefined);
    });

    const paintSnippet = (): void => {
      codeNode.textContent = buildCodeSnippet(op, doc.raw, activeSnippetLang, doc.baseUrl);
      langTabList.querySelectorAll<HTMLButtonElement>('button[data-lang]').forEach((b) => {
        const selected = b.dataset.lang === activeSnippetLang;
        b.setAttribute('aria-selected', String(selected));
        b.tabIndex = selected ? 0 : -1;
      });
    };

    const langs: readonly [SnippetLanguage, string][] = [
      ['curl', 'cURL'],
      ['typescript', 'TypeScript'],
      ['python', 'Python'],
    ];
    for (const [lang, label] of langs) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tab-btn';
      b.setAttribute('role', 'tab');
      b.dataset.lang = lang;
      b.textContent = label;
      b.addEventListener('click', () => {
        activeSnippetLang = lang;
        paintSnippet();
      });
      langTabList.append(b);
    }
    langBar.append(langTabList, copyBtn);
    paintSnippet();
    snippetBlock.append(snippetTitle, langBar, pre);
    detailBody.append(snippetBlock);

    // Response codes
    if (op.responses.length > 0) {
      const respBlock = document.createElement('div');
      respBlock.className = 'det-block';
      const h4 = document.createElement('h4');
      h4.textContent = 'Svarkoder';
      const table = document.createElement('table');
      table.className = 'param-table';
      const tbody = document.createElement('tbody');
      for (const resp of op.responses) {
        const tr = document.createElement('tr');
        const tdCode = document.createElement('td');
        const c = document.createElement('code');
        c.textContent = resp.status;
        tdCode.append(c);
        const tdDesc = document.createElement('td');
        tdDesc.textContent = resp.description || resp.contentType || '-';
        const tdType = document.createElement('td');
        tdType.textContent = resp.schema ? describeSchemaType(resp.schema, doc.raw) : '-';
        tr.append(tdCode, tdDesc, tdType);
        tbody.append(tr);
      }
      table.append(tbody);
      const wrap = document.createElement('div');
      wrap.className = 'table-scroll';
      wrap.append(table);
      respBlock.append(h4, wrap);
      detailBody.append(respBlock);
    }

    // Live API tester (in-memory Bearer token, never sends session cookies)
    const tryBlock = document.createElement('div');
    tryBlock.className = 'det-block';
    const tryH4 = document.createElement('h4');
    tryH4.textContent = 'Prøv kallet mot API-et';
    const tryBox = document.createElement('div');
    tryBox.className = 'try-box';

    const tryGrid = document.createElement('div');
    tryGrid.className = 'try-grid';

    const pathInputs = new Map<string, HTMLInputElement>();
    const queryInputs = new Map<string, HTMLInputElement>();

    if (op.keyScope !== 'none') {
      const tokenLabel = document.createElement('label');
      tokenLabel.className = 'try-field';
      const span = document.createElement('span');
      span.textContent = 'Bearer-token (kun i minnet, lagres ikke)';
      const input = document.createElement('input');
      input.type = 'password';
      input.autocomplete = 'new-password';
      input.spellcheck = false;
      input.placeholder = 'myntos_at_… eller myntos_ik_…';
      input.value = memoryBearerToken;
      input.addEventListener('input', () => {
        memoryBearerToken = input.value.trim();
      });
      tokenLabel.append(span, input);
      tryGrid.append(tokenLabel);
    }

    for (const p of op.parameters) {
      if (p.in !== 'path' && p.in !== 'query') continue;
      const lbl = document.createElement('label');
      lbl.className = 'try-field';
      const s = document.createElement('span');
      s.textContent = `${p.name} (${p.in}${p.required ? ', påkrevd' : ''})`;
      const inp = document.createElement('input');
      inp.type = 'text';
      inp.placeholder = p.name === 'aar' ? '2026' : p.in === 'path' ? '1' : '';
      lbl.append(s, inp);
      tryGrid.append(lbl);
      if (p.in === 'path') pathInputs.set(p.name, inp);
      else queryInputs.set(p.name, inp);
    }
    if (tryGrid.childElementCount > 0) {
      tryBox.append(tryGrid);
    }

    let bodyTextarea: HTMLTextAreaElement | null = null;
    if (
      op.requestBodySchema &&
      (!op.requestBodyContentType || op.requestBodyContentType.includes('json'))
    ) {
      const bodyLabel = document.createElement('label');
      bodyLabel.className = 'try-field';
      const s = document.createElement('span');
      s.textContent = 'JSON-kropp';
      bodyTextarea = document.createElement('textarea');
      bodyTextarea.value = JSON.stringify(synthesizeExample(op.requestBodySchema, doc.raw), null, 2);
      bodyLabel.append(s, bodyTextarea);
      tryBox.append(bodyLabel);
    }

    const runRow = document.createElement('div');
    runRow.className = 'det-head';
    const runBtn = document.createElement('button');
    runBtn.type = 'button';
    runBtn.className = 'btn btn-primary btn-small';
    runBtn.textContent = `Send ${op.method}`;
    const confirmWrap = document.createElement('div');
    confirmWrap.className = 'det-head';
    confirmWrap.hidden = true;
    const confirmPrompt = document.createElement('span');
    confirmPrompt.className = 'exp-count';
    confirmPrompt.textContent = t(
      `Sende et ekte ${op.method}-kall til ${op.path}?`,
      `Send a live ${op.method} request to ${op.path}?`,
    );
    const confirmSendBtn = document.createElement('button');
    confirmSendBtn.type = 'button';
    confirmSendBtn.className = 'btn btn-primary btn-small';
    confirmSendBtn.textContent = t('Bekreft og send', 'Confirm and send');
    const confirmCancelBtn = document.createElement('button');
    confirmCancelBtn.type = 'button';
    confirmCancelBtn.className = 'btn btn-ghost btn-small';
    confirmCancelBtn.textContent = t('Avbryt', 'Cancel');
    confirmWrap.append(confirmPrompt, confirmSendBtn, confirmCancelBtn);

    const tryStatus = document.createElement('span');
    tryStatus.className = 'exp-count';
    tryStatus.setAttribute('role', 'status');
    runRow.append(runBtn, confirmWrap, tryStatus);

    const headersBar = document.createElement('div');
    headersBar.className = 'try-headers';
    headersBar.setAttribute('data-no-translate', '');
    headersBar.hidden = true;

    const respPre = document.createElement('pre');
    respPre.setAttribute('data-no-translate', '');
    respPre.hidden = true;

    const executeRequest = async (): Promise<void> => {
      const pVals: Record<string, string> = {};
      pathInputs.forEach((inp, k) => {
        pVals[k] = inp.value;
      });
      const qVals: Record<string, string> = {};
      queryInputs.forEach((inp, k) => {
        qVals[k] = inp.value;
      });
      const targetUrl = buildRequestUrl(config.apiBase, op.path, pVals, qVals);
      if (!isSameOriginApiUrl(targetUrl, config.apiBase)) {
        tryStatus.textContent = t('Ugyldig mål-URL for API-kall.', 'Invalid target URL for API request.');
        show(respPre, false);
        show(headersBar, false);
        return;
      }
      const reqHeaders: Record<string, string> = {};
      if (op.keyScope !== 'none' && memoryBearerToken) {
        reqHeaders.Authorization = `Bearer ${memoryBearerToken}`;
      }
      let reqBody: string | undefined;
      if (bodyTextarea) {
        reqHeaders['Content-Type'] = 'application/json';
        reqBody = bodyTextarea.value;
      }

      runBtn.disabled = true;
      confirmSendBtn.disabled = true;
      confirmCancelBtn.disabled = true;
      tryStatus.textContent = t('Sender …', 'Sending …');
      const started = performance.now();
      try {
        // Explicit `credentials: 'omit'` guarantees self-hosted same-origin
        // deployments never implicitly attach the browser's `myntos_session`
        // cookie when testing endpoints without a Bearer token.
        const res = await fetch(targetUrl, {
          method: op.method,
          credentials: 'omit',
          headers: applyLanguageHeader(reqHeaders),
          body: reqBody,
        });
        const elapsed = Math.round(performance.now() - started);
        tryStatus.textContent = `HTTP ${res.status} · ${elapsed} ms`;

        headersBar.replaceChildren();
        for (const hName of [
          'X-Request-Id',
          'X-RateLimit-Remaining',
          'X-RateLimit-Reset',
          'Idempotency-Replayed',
          'Location',
        ]) {
          const val = res.headers.get(hName);
          if (val) {
            const chip = document.createElement('span');
            chip.className = 'scope-badge';
            chip.textContent = `${hName}: ${val}`;
            headersBar.append(chip);
          }
        }
        show(headersBar, headersBar.childElementCount > 0);

        const rawText = await res.text();
        try {
          respPre.textContent = JSON.stringify(JSON.parse(rawText), null, 2);
        } catch {
          respPre.textContent = rawText || t('(tomt svar)', '(empty response)');
        }
        show(respPre, true);
      } catch (err: unknown) {
        tryStatus.textContent =
          err instanceof Error
            ? t(`Nettverksfeil: ${err.message}`, `Network error: ${err.message}`)
            : t('Kunne ikke nå API-et.', 'Could not reach the API.');
        show(respPre, false);
        show(headersBar, false);
      } finally {
        runBtn.disabled = false;
        confirmSendBtn.disabled = false;
        confirmCancelBtn.disabled = false;
        show(confirmWrap, false);
        show(runBtn, true);
      }
    };

    runBtn.addEventListener('click', () => {
      if (op.method !== 'GET') {
        show(runBtn, false);
        show(confirmWrap, true);
        confirmCancelBtn.focus();
        return;
      }
      void executeRequest();
    });

    confirmCancelBtn.addEventListener('click', () => {
      show(confirmWrap, false);
      show(runBtn, true);
      runBtn.focus();
    });

    confirmSendBtn.addEventListener('click', () => {
      void executeRequest();
    });

    tryBox.append(runRow, headersBar, respPre);
    tryBlock.append(tryH4, tryBox);
    detailBody.append(tryBlock);
  }

  function renderList(): void {
    if (!parsedDoc) return;
    const filtered = filterOperations(parsedDoc, {
      query: searchInput.value,
      method: selectedMethod,
      access: accessSelect.value as AccessFilter,
      tagGroup: groupSelect.value,
      tag: selectedTag,
    });
    countEl.textContent = `Viser ${filtered.length} av ${parsedDoc.stats.totalOperations} endepunkter`;
    listEl.replaceChildren();

    const maxVisible = 200;
    const slice = filtered.slice(0, maxVisible);
    for (const op of slice) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.role = 'option';
      btn.className = op.id === selectedOpId ? 'op-row selected' : 'op-row';
      btn.setAttribute('aria-selected', String(op.id === selectedOpId));

      const mb = document.createElement('span');
      mb.className = `m-badge m-${op.method}`;
      mb.textContent = op.method;

      const right = document.createElement('span');
      const pathSpan = document.createElement('span');
      pathSpan.className = 'op-path';
      pathSpan.setAttribute('data-no-translate', '');
      pathSpan.textContent = op.path;
      const sumSpan = document.createElement('span');
      sumSpan.className = 'op-sum';
      sumSpan.textContent = op.summary;
      right.append(pathSpan, sumSpan);

      btn.append(mb, right);
      btn.addEventListener('click', () => {
        selectedOpId = op.id;
        renderList();
        renderDetail(op);
      });
      listEl.append(btn);
    }

    if (filtered.length > maxVisible) {
      const note = document.createElement('p');
      note.className = 'exp-count';
      note.textContent = `Viser første ${maxVisible} treff. Skriv flere søkeord eller velg et område for å snevre inn.`;
      listEl.append(note);
    }
  }

  methodBar.querySelectorAll<HTMLButtonElement>('[data-method]').forEach((btn) => {
    btn.addEventListener('click', () => {
      selectedMethod = (btn.dataset.method as HttpMethod | 'ALL') ?? 'ALL';
      methodBar.querySelectorAll<HTMLButtonElement>('[data-method]').forEach((other) => {
        other.classList.toggle('active', other === btn);
      });
      renderList();
    });
  });

  searchInput.addEventListener('input', renderList);
  accessSelect.addEventListener('change', renderList);
  groupSelect.addEventListener('change', () => {
    selectedTag = '';
    renderTags();
    renderList();
  });

  async function initExplorer(): Promise<void> {
    try {
      const res = await fetch(config.openApiUrl, { credentials: 'omit' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, unknown>;
      parsedDoc = parseOpenApiDocument(raw, config.apiBase);

      const totalOpsText = String(parsedDoc.stats.totalOperations);
      if (statOps) statOps.textContent = totalOpsText;
      document.querySelectorAll<HTMLElement>('[data-stat-total-ops]').forEach((node) => {
        node.textContent = totalOpsText;
      });
      if (statAgentOps && parsedDoc.stats.keyAccessibleCount > 0) {
        statAgentOps.textContent = `${parsedDoc.stats.keyAccessibleCount} av ${totalOpsText} endepunkter`;
      }
      for (const grp of parsedDoc.tagGroups) {
        const opt = document.createElement('option');
        opt.value = grp.name;
        opt.textContent = grp.name;
        groupSelect.append(opt);
      }

      show(loadingBox, false);
      show(gridEl, true);
      renderTags();
      renderList();

      const firstInteresting =
        parsedDoc.operations.find((op) => op.path === '/api/v1/agent/me') ??
        parsedDoc.operations[0];
      if (firstInteresting) {
        selectedOpId = firstInteresting.id;
        renderList();
        renderDetail(firstInteresting);
      }
    } catch {
      show(loadingBox, false);
      setStatus(
        errorEl,
        `Kunne ikke laste live OpenAPI-spesifikasjon fra ${config.openApiUrl}. Åpne JSON-filen direkte for å lese hele kontrakten.`,
      );
    }
  }

  // --- Error-code catalog ---
  const errSearch = el<HTMLInputElement>('#err-search');
  const errCount = el<HTMLElement>('#err-count');
  const errBody = el<HTMLElement>('#err-body');
  let allErrors: ErrorCatalogEntry[] = [];

  function renderErrors(): void {
    const q = errSearch.value.trim().toLowerCase();
    const filtered = q
      ? allErrors.filter(
          (e) =>
            e.code.toLowerCase().includes(q) ||
            String(e.http_status).includes(q) ||
            e.description.toLowerCase().includes(q),
        )
      : allErrors;
    errCount.textContent = `${filtered.length} av ${allErrors.length} feilkoder`;
    errBody.replaceChildren();
    for (const item of filtered) {
      const tr = document.createElement('tr');
      const tdSt = document.createElement('td');
      const chip = document.createElement('span');
      chip.className = 'status-chip';
      chip.textContent = String(item.http_status);
      tdSt.append(chip);

      const tdCode = document.createElement('td');
      const c = document.createElement('code');
      c.textContent = item.code;
      tdCode.append(c);

      const tdDesc = document.createElement('td');
      tdDesc.textContent = item.description || '-';

      tr.append(tdSt, tdCode, tdDesc);
      errBody.append(tr);
    }
  }

  errSearch.addEventListener('input', renderErrors);

  async function initErrors(): Promise<void> {
    try {
      const res = await fetch(`${config.apiBase}/api/v1/meta/errors`, {
        credentials: 'omit',
        headers: applyLanguageHeader(),
      });
      if (!res.ok) return;
      const data = (await res.json()) as { errors?: ErrorCatalogEntry[] };
      allErrors = Array.isArray(data.errors) ? data.errors : [];
      renderErrors();
    } catch {
      errCount.textContent = 'Feilkodekatalogen hentes live fra GET /api/v1/meta/errors.';
    }
  }

  void initExplorer();
  void initErrors();
}
