/**
 * Pure helpers for the /ki/ chat page: starter suggestions, safe DOM markdown
 * rendering (zero innerHTML, safe against untrusted voucher text), chart period
 * labels, and time formatting.
 */

import type { Chart } from './api';
import { isoDate } from './format';
import { currentLocale, t } from './i18n';
import { safeInternalPath } from './links';

export const CHAT_SUGGESTIONS: readonly string[] = [
  'Kan du vise en graf over inntekter og kostnader per måned i år?',
  'Hva er de største kostnadene våre så langt i år?',
  'Hvilke fakturaer er ubetalte eller forfalt nå?',
  'Når er neste mva- eller skattefrist, og hva gjenstår?',
];

export type InlineToken =
  | { kind: 'text'; value: string }
  | { kind: 'strong'; value: string }
  | { kind: 'em'; value: string }
  | { kind: 'code'; value: string }
  | { kind: 'link'; label: string; href: string };

/**
 * Allowlist for markdown links in AI replies: only site-relative Myntos app
 * paths (for example `/frister/`, `/mva/`, `/organisasjon/#selskap`) and
 * same-origin `https://myntos.no/<path>` app URLs normalized to relative paths.
 * Rejects `/llms/...` and `.md` agent doc paths, external URLs, protocol-relative
 * URLs (`//evil.example`), `javascript:` / `data:` schemes, backslashes, and
 * control characters.
 */
export function safeInternalMarkdownHref(rawHref: string): string | null {
  const trimmed = rawHref.trim();
  if (trimmed === '' || trimmed.includes('\\') || /[\u0000-\u001f\u007f]/.test(trimmed)) {
    return null;
  }
  let candidate: string | null = null;
  if (trimmed.startsWith('/')) {
    candidate = trimmed;
  } else if (/^https?:\/\/myntos\.no(?:\/|$)/i.test(trimmed)) {
    try {
      const parsed = new URL(trimmed);
      if (
        (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') ||
        parsed.hostname.toLowerCase() !== 'myntos.no' ||
        parsed.username !== '' ||
        parsed.password !== ''
      ) {
        return null;
      }
      candidate = `${parsed.pathname}${parsed.search}${parsed.hash}`;
    } catch {
      return null;
    }
  }
  if (candidate === null) return null;
  const safe = safeInternalPath(candidate);
  if (safe === null) return null;

  const rawPathname = safe.split(/[?#]/, 1)[0] ?? '';
  let decodedPathname = rawPathname;
  try {
    decodedPathname = decodeURIComponent(rawPathname);
  } catch {
    return null;
  }
  if (decodedPathname.startsWith('//') || decodedPathname.includes('\\')) {
    return null;
  }
  const rawLower = rawPathname.toLowerCase();
  const decodedLower = decodedPathname.toLowerCase();
  if (
    rawLower.startsWith('/llms/') ||
    rawLower.endsWith('.md') ||
    decodedLower.startsWith('/llms/') ||
    decodedLower.endsWith('.md')
  ) {
    return null;
  }
  return `/${safe.slice(1)}`;
}

function isUnlinkableMyntosDocHref(rawHref: string): boolean {
  const trimmed = rawHref.trim();
  const lower = trimmed.toLowerCase();
  if (
    lower.startsWith('/llms/') ||
    lower.startsWith('https://myntos.no/llms/') ||
    lower.startsWith('http://myntos.no/llms/')
  ) {
    return true;
  }
  if (
    !lower.startsWith('/') &&
    !lower.startsWith('https://myntos.no/') &&
    !lower.startsWith('http://myntos.no/')
  ) {
    return false;
  }
  const pathPart = (trimmed.split(/[?#]/, 1)[0] ?? '').toLowerCase();
  if (pathPart.endsWith('.md')) return true;
  try {
    const decoded = decodeURIComponent(pathPart).toLowerCase();
    return decoded.endsWith('.md') || decoded.includes('/llms/');
  } catch {
    return false;
  }
}

/**
 * Parse inline **bold**, *italic*, `code`, and safe internal `[label](/path/)`
 * spans without HTML parsing. Unmatched markers, arithmetic `*` surrounded by
 * spaces, and external/unsafe URLs stay literal plain text so streaming partial
 * lines stay clean and untrusted text is safe. Hallucinated or copied
 * `/llms/*.md` links unwrap to clean label text so users never see raw broken
 * markdown syntax or land on raw `.md` files.
 */
export function parseInline(text: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  const pushText = (value: string): void => {
    if (value === '') return;
    const prev = tokens[tokens.length - 1];
    if (prev !== undefined && prev.kind === 'text') {
      prev.value += value;
    } else {
      tokens.push({ kind: 'text', value });
    }
  };
  const pattern =
    /(`[^`\n]+?`|\*\*[^*\n]+?\*\*|(?<!\*)\*(?![\s*])(?:[^*\n]|\*\*[^*\n]+?\*\*)+?(?<!\s)\*(?!\*)|\[[^\]\n]+?\]\([^)\s\n]+?\))/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      pushText(text.slice(lastIndex, match.index));
    }
    const raw = match[0];
    if (raw.startsWith('`') && raw.endsWith('`')) {
      tokens.push({ kind: 'code', value: raw.slice(1, -1) });
    } else if (raw.startsWith('**') && raw.endsWith('**')) {
      tokens.push({ kind: 'strong', value: raw.slice(2, -2) });
    } else if (raw.startsWith('*') && raw.endsWith('*') && raw.length >= 3) {
      tokens.push({ kind: 'em', value: raw.slice(1, -1) });
    } else if (raw.startsWith('[') && raw.endsWith(')')) {
      const split = raw.indexOf('](');
      const label = split > 1 ? raw.slice(1, split) : '';
      const rawHref = split > 1 ? raw.slice(split + 2, -1) : '';
      const href = label !== '' ? safeInternalMarkdownHref(rawHref) : null;
      if (href !== null) {
        tokens.push({ kind: 'link', label, href });
      } else if (label !== '' && isUnlinkableMyntosDocHref(rawHref)) {
        pushText(label);
      } else {
        pushText(raw);
      }
    }
    lastIndex = match.index + raw.length;
  }
  if (lastIndex < text.length) {
    pushText(text.slice(lastIndex));
  }
  return tokens;
}

export interface OrderedListItem {
  text: string;
  subitems?: string[];
}

export type Block =
  | { kind: 'heading'; level: 2 | 3 | 4; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'ul'; items: string[] }
  | { kind: 'ol'; start: number; items: OrderedListItem[] }
  | { kind: 'table'; headers: string[]; rows: string[][] };

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '');
  return trimmed.split('|').map((cell) => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes('|')) return false;
  return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(trimmed);
}

/** Parse assistant markdown into simple, safe structural blocks. */
export function parseBlocks(markdown: string): Block[] {
  // Normalize CRLF, lone CR, and Unicode line/paragraph separators so regex `.`
  // matches every line consistently and cannot stall on embedded line breaks.
  const lines = markdown.replace(/\r\n?|\u2028|\u2029/g, '\n').split('\n');
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const raw = lines[i] ?? '';
    const trimmed = raw.trim();
    if (trimmed === '') {
      i += 1;
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (headingMatch !== null) {
      const hashes = headingMatch[1]?.length ?? 3;
      const level: 2 | 3 | 4 = hashes <= 2 ? 2 : hashes === 3 ? 3 : 4;
      blocks.push({ kind: 'heading', level, text: (headingMatch[2] ?? '').trim() });
      i += 1;
      continue;
    }

    // Markdown table (header line + separator line + body rows)
    const nextLine = lines[i + 1] ?? '';
    if (trimmed.includes('|') && isTableSeparator(nextLine)) {
      const headers = splitTableRow(trimmed);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length) {
        const rowLine = (lines[i] ?? '').trim();
        if (rowLine === '' || !rowLine.includes('|')) break;
        rows.push(splitTableRow(rowLine));
        i += 1;
      }
      blocks.push({ kind: 'table', headers, rows });
      continue;
    }

    // Unordered list
    if (/^[-*•]\s+(.+)$/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length) {
        const itemLine = (lines[i] ?? '').trim();
        const itemMatch = /^[-*•]\s+(.+)$/.exec(itemLine);
        if (itemMatch === null) break;
        items.push((itemMatch[1] ?? '').trim());
        i += 1;
      }
      blocks.push({ kind: 'ul', items });
      continue;
    }

    // Ordered list (supports nested indented bullets, continuation lines,
    // loose blank lines between items, and explicit starting numbers).
    const firstOrdered = /^\s*(\d+)\.\s+(.+)$/.exec(raw);
    if (firstOrdered !== null) {
      const start = Math.max(1, Number.parseInt(firstOrdered[1] ?? '1', 10) || 1);
      const items: OrderedListItem[] = [];
      while (i < lines.length) {
        const lineRaw = lines[i] ?? '';
        const itemMatch = /^\s*(\d+)\.\s+(.+)$/.exec(lineRaw);
        if (itemMatch === null) break;
        const textLines: string[] = [(itemMatch[2] ?? '').trim()];
        const subitems: string[] = [];
        i += 1;

        while (i < lines.length) {
          const nextRaw = lines[i] ?? '';
          const nextTrimmed = nextRaw.trim();
          if (nextTrimmed === '') {
            let lookahead = i + 1;
            while (lookahead < lines.length && (lines[lookahead] ?? '').trim() === '') {
              lookahead += 1;
            }
            const afterBlank = lines[lookahead] ?? '';
            if (/^[ \t]+[-*•]\s+/.test(afterBlank)) {
              i = lookahead;
              continue;
            }
            if (/^\s*\d+\.\s+/.test(afterBlank)) {
              i = lookahead;
            }
            break;
          }
          const subBullet = /^[ \t]+[-*•]\s+(.+)$/.exec(nextRaw);
          if (subBullet !== null) {
            subitems.push((subBullet[1] ?? '').trim());
            i += 1;
            continue;
          }
          if (/^\s*\d+\.\s+/.test(nextRaw)) {
            break;
          }
          if (/^[ \t]+\S/.test(nextRaw) && !/^[-*•]\s+/.test(nextTrimmed)) {
            if (subitems.length > 0) {
              subitems[subitems.length - 1] = `${subitems[subitems.length - 1]}\n${nextTrimmed}`;
            } else {
              textLines.push(nextTrimmed);
            }
            i += 1;
            continue;
          }
          break;
        }

        const item: OrderedListItem = { text: textLines.join('\n') };
        if (subitems.length > 0) item.subitems = subitems;
        items.push(item);
      }
      blocks.push({ kind: 'ol', start, items });
      continue;
    }

    // Paragraph (consecutive plain lines until blank or another block)
    const paraLines: string[] = [];
    while (i < lines.length) {
      const cur = (lines[i] ?? '').trim();
      if (
        cur === '' ||
        /^#{1,4}\s+/.test(cur) ||
        /^[-*•]\s+/.test(cur) ||
        /^\d+\.\s+/.test(cur) ||
        (cur.includes('|') && isTableSeparator(lines[i + 1] ?? ''))
      ) {
        break;
      }
      paraLines.push(cur);
      i += 1;
    }
    if (paraLines.length > 0) {
      blocks.push({ kind: 'paragraph', text: paraLines.join('\n') });
    } else {
      // Defensive fallback: always advance at least one line so malformed input can never stall.
      blocks.push({ kind: 'paragraph', text: trimmed });
      i += 1;
    }
  }

  return blocks;
}

function appendInline(parent: HTMLElement, text: string, depth = 0): void {
  const lines = text.split('\n');
  lines.forEach((line, lineIndex) => {
    if (lineIndex > 0) parent.append(document.createElement('br'));
    for (const token of parseInline(line)) {
      if (token.kind === 'strong') {
        const el = document.createElement('strong');
        if (depth < 2) {
          appendInline(el, token.value, depth + 1);
        } else {
          el.textContent = token.value;
        }
        parent.append(el);
      } else if (token.kind === 'em') {
        const el = document.createElement('em');
        if (depth < 2) {
          appendInline(el, token.value, depth + 1);
        } else {
          el.textContent = token.value;
        }
        parent.append(el);
      } else if (token.kind === 'code') {
        const el = document.createElement('code');
        el.textContent = token.value;
        parent.append(el);
      } else if (token.kind === 'link') {
        const safeHref = safeInternalMarkdownHref(token.href);
        if (safeHref !== null && safeHref.startsWith('/') && !safeHref.startsWith('//')) {
          const el = document.createElement('a');
          el.className = 'chat-inline-link';
          // Prefix with a literal `/` after validation so the href can never carry a scheme or host.
          el.href = `/${safeHref.slice(1)}`;
          el.textContent = token.label;
          parent.append(el);
        } else {
          parent.append(document.createTextNode(token.label));
        }
      } else {
        parent.append(document.createTextNode(token.value));
      }
    }
  });
}

/**
 * Render markdown text safely into DOM nodes using `textContent` only.
 * Never sets `innerHTML`, so untrusted invoice or voucher text cannot inject HTML.
 */
export function renderMarkdown(markdown: string): DocumentFragment {
  const fragment = document.createDocumentFragment();
  for (const block of parseBlocks(markdown)) {
    if (block.kind === 'heading') {
      const tag = block.level === 2 ? 'h3' : block.level === 3 ? 'h4' : 'h5';
      const el = document.createElement(tag);
      appendInline(el, block.text);
      fragment.append(el);
    } else if (block.kind === 'paragraph') {
      const p = document.createElement('p');
      appendInline(p, block.text);
      fragment.append(p);
    } else if (block.kind === 'ul') {
      const list = document.createElement('ul');
      for (const item of block.items) {
        const li = document.createElement('li');
        appendInline(li, item);
        list.append(li);
      }
      fragment.append(list);
    } else if (block.kind === 'ol') {
      const list = document.createElement('ol');
      if (block.start !== 1) list.start = block.start;
      for (const item of block.items) {
        const li = document.createElement('li');
        appendInline(li, item.text);
        if (item.subitems !== undefined && item.subitems.length > 0) {
          const sub = document.createElement('ul');
          for (const subitem of item.subitems) {
            const subLi = document.createElement('li');
            appendInline(subLi, subitem);
            sub.append(subLi);
          }
          li.append(sub);
        }
        list.append(li);
      }
      fragment.append(list);
    } else if (block.kind === 'table') {
      const wrap = document.createElement('div');
      wrap.className = 'chat-table-wrap';
      const table = document.createElement('table');
      const thead = document.createElement('thead');
      const headRow = document.createElement('tr');
      for (const header of block.headers) {
        const th = document.createElement('th');
        appendInline(th, header);
        headRow.append(th);
      }
      thead.append(headRow);
      table.append(thead);
      const tbody = document.createElement('tbody');
      for (const row of block.rows) {
        const tr = document.createElement('tr');
        for (const cell of row) {
          const td = document.createElement('td');
          appendInline(td, cell);
          tr.append(td);
        }
        tbody.append(tr);
      }
      table.append(tbody);
      wrap.append(table);
      fragment.append(wrap);
    }
  }
  return fragment;
}

/** Human-readable Norwegian period range for a chart card inside KI chat. */
export function chartPeriodLabel(chart: Chart): string | null {
  const fra = chart.dataset.params.fra;
  const til = chart.dataset.params.til;
  if (typeof fra === 'string' && typeof til === 'string' && fra !== '' && til !== '') {
    return `${isoDate(fra)} ${t('til', 'to')} ${isoDate(til)}`;
  }
  return null;
}

/** Compact date/time label for saved chat threads in the sidebar. */
export function formatThreadTime(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const locale = currentLocale();
  const fmtDay = new Intl.DateTimeFormat(locale, {
    day: 'numeric',
    month: 'short',
    timeZone: 'Europe/Oslo',
  });
  const today = fmtDay.format(now);
  const target = fmtDay.format(date);
  if (today === target) {
    return new Intl.DateTimeFormat(locale, {
      hour: '2-digit',
      minute: '2-digit',
      timeZone: 'Europe/Oslo',
    }).format(date);
  }
  return target;
}
