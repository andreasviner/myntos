/** Safe DOM markdown rendering and help-article presentation helpers. */

import type { HelpArticleButtonItem, HelpArticleMeta } from './types';

/**
 * Resolve a markdown link target to a safe site-relative or http(s) URL.
 * Rejects javascript:, data:, blob:, embedded credentials, control characters,
 * and protocol-relative or backslash-smuggled origins.
 */
export function safeMarkdownHref(href: string): string | null {
  const trimmed = href.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) return null;
    try {
      const base = 'https://myntos.invalid';
      const parsed = new URL(trimmed, base);
      if (parsed.origin !== base) return null;
      return parsed.pathname + parsed.search + parsed.hash;
    } catch {
      return null;
    }
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
    if (!parsed.hostname || parsed.username !== '' || parsed.password !== '') return null;
    if (parsed.hostname.toLowerCase() === 'myntos.no' && !parsed.port) {
      return parsed.pathname + parsed.search + parsed.hash;
    }
    return parsed.protocol + trimmed.slice(parsed.protocol.length);
  } catch {
    return null;
  }
}

/** Append inline markdown tokens (bold, code, links) into `parent` without innerHTML. */
function appendInlineMarkdown(parent: HTMLElement, text: string, doc: Document): void {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parent.append(doc.createTextNode(text.slice(lastIndex, match.index)));
    }
    const token = match[0];
    if (token.startsWith('**') && token.endsWith('**')) {
      const strong = doc.createElement('strong');
      strong.textContent = token.slice(2, -2);
      parent.append(strong);
    } else if (token.startsWith('`') && token.endsWith('`')) {
      const code = doc.createElement('code');
      code.textContent = token.slice(1, -1);
      parent.append(code);
    } else if (token.startsWith('[')) {
      const closeBracket = token.indexOf('](');
      const label = token.slice(1, closeBracket);
      const rawHref = token.slice(closeBracket + 2, -1);
      const href = safeMarkdownHref(rawHref);
      if (href !== null) {
        const link = doc.createElement('a');
        link.href = href;
        link.textContent = label;
        if (/^https?:\/\//i.test(href)) {
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
        parent.append(link);
      } else {
        parent.append(doc.createTextNode(label));
      }
    }
    lastIndex = pattern.lastIndex;
  }
  if (lastIndex < text.length) {
    parent.append(doc.createTextNode(text.slice(lastIndex)));
  }
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const cells = splitTableRow(line);
  return cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell));
}

/**
 * Render help-article markdown safely into DOM nodes (never using `innerHTML`).
 *
 * Handles headings (`#`, `##`, `###`), paragraphs, bullet and numbered lists,
 * pipe tables, bold, inline code and links. Leading `# Title` is rendered as
 * `<h3>` inside a drawer so the host page always keeps exactly one `<h1>`.
 */
export function renderMarkdownToFragment(
  markdown: string,
  doc: Document = document,
): DocumentFragment {
  const fragment = doc.createDocumentFragment();
  const lines = markdown.replace(/\r\n/g, '\n').split('\n');
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i] ?? '';
    const line = rawLine.trim();

    if (line === '') {
      i += 1;
      continue;
    }

    // Headings (# -> h3, ## -> h4, ### -> h5 so drawer never adds an h1/h2)
    const heading = /^(#{1,4})\s+(.+)$/.exec(line);
    if (heading !== null) {
      const level = heading[1]?.length ?? 2;
      const tag = level === 1 ? 'h3' : level === 2 ? 'h4' : 'h5';
      const el = doc.createElement(tag);
      el.className = `hjelp-md-h${level}`;
      appendInlineMarkdown(el, heading[2] ?? '', doc);
      fragment.append(el);
      i += 1;
      continue;
    }

    // Pipe table
    if (line.startsWith('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1] ?? '')) {
      const wrap = doc.createElement('div');
      wrap.className = 'hjelp-md-table-wrap';
      const table = doc.createElement('table');
      table.className = 'hjelp-md-table';
      const thead = doc.createElement('thead');
      const headRow = doc.createElement('tr');
      for (const cell of splitTableRow(line)) {
        const th = doc.createElement('th');
        appendInlineMarkdown(th, cell, doc);
        headRow.append(th);
      }
      thead.append(headRow);
      table.append(thead);

      const tbody = doc.createElement('tbody');
      i += 2;
      while (i < lines.length && (lines[i] ?? '').trim().startsWith('|')) {
        const tr = doc.createElement('tr');
        for (const cell of splitTableRow(lines[i] ?? '')) {
          const td = doc.createElement('td');
          appendInlineMarkdown(td, cell, doc);
          tr.append(td);
        }
        tbody.append(tr);
        i += 1;
      }
      table.append(tbody);
      wrap.append(table);
      fragment.append(wrap);
      continue;
    }

    // Unordered list
    if (/^[-*]\s+/.test(line)) {
      const ul = doc.createElement('ul');
      ul.className = 'hjelp-md-list';
      while (i < lines.length && /^[-*]\s+/.test((lines[i] ?? '').trim())) {
        const li = doc.createElement('li');
        appendInlineMarkdown(li, (lines[i] ?? '').trim().replace(/^[-*]\s+/, ''), doc);
        ul.append(li);
        i += 1;
      }
      fragment.append(ul);
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(line)) {
      const ol = doc.createElement('ol');
      ol.className = 'hjelp-md-list';
      while (i < lines.length && /^\d+\.\s+/.test((lines[i] ?? '').trim())) {
        const li = doc.createElement('li');
        let itemText = (lines[i] ?? '').trim().replace(/^\d+\.\s+/, '');
        i += 1;
        // Join indented continuation lines belonging to this list item.
        while (
          i < lines.length &&
          /^\s{2,}\S/.test(lines[i] ?? '') &&
          !/^\s*[-*]\s+/.test(lines[i] ?? '') &&
          !/^\s*\d+\.\s+/.test(lines[i] ?? '')
        ) {
          itemText += ` ${(lines[i] ?? '').trim()}`;
          i += 1;
        }
        appendInlineMarkdown(li, itemText, doc);
        ol.append(li);
      }
      fragment.append(ol);
      continue;
    }

    // Paragraph (join consecutive non-special lines)
    const paraLines: string[] = [line];
    i += 1;
    while (i < lines.length) {
      const next = (lines[i] ?? '').trim();
      if (
        next === '' ||
        next.startsWith('#') ||
        next.startsWith('|') ||
        /^[-*]\s+/.test(next) ||
        /^\d+\.\s+/.test(next)
      ) {
        break;
      }
      paraLines.push(next);
      i += 1;
    }
    const p = doc.createElement('p');
    appendInlineMarkdown(p, paraLines.join(' '), doc);
    fragment.append(p);
  }

  return fragment;
}

/**
 * Combine curated Norwegian route articles (from the backend catalogue) with
 * the build-time embedded articles for the current page, deduplicated by URL
 * so curated Bokmål titles always appear first in the help drawer.
 */
export function mergeDrawerHelpArticles(
  curated: readonly { title: string; path: string }[],
  embedded: readonly HelpArticleMeta[],
): HelpArticleButtonItem[] {
  const seen = new Set<string>();
  const merged: HelpArticleButtonItem[] = [];
  for (const item of curated) {
    const url = item.path.trim();
    const title = item.title.trim();
    if (url === '' || title === '' || seen.has(url)) continue;
    seen.add(url);
    merged.push({ url, title });
  }
  for (const article of embedded) {
    if (seen.has(article.url)) continue;
    seen.add(article.url);
    merged.push({ url: article.url, title: article.title });
  }
  return merged;
}

/**
 * Strip agent-routing clauses («Use when someone asks …») from help-article
 * frontmatter descriptions and trim cleanly to a scannable card snippet so the
 * in-app help drawer stays concise instead of showing raw AI routing prompts.
 */
export function formatArticleSummary(description: string, maxLength = 135): string {
  const cleaned = description
    .replace(/\s+(?:Use|Read|Consult)\s+when\b[\s\S]*$/i, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (cleaned.length <= maxLength) return cleaned;
  const slice = cleaned.slice(0, maxLength - 1);
  const boundary = slice.lastIndexOf(' ');
  const cut = boundary > maxLength * 0.55 ? slice.slice(0, boundary) : slice;
  return `${cut.replace(/[,;:\-–]+$/, '')} …`;
}
