import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  attachmentMetaLabel,
  createPendingAttachmentChip,
  defaultAttachmentQuestion,
  fitImageDimensions,
  isDirectVisionImageFile,
  isSupportedKiAttachmentFile,
  isTextAttachmentFile,
  isVoucherAttachmentFile,
  MAX_CHAT_ATTACHMENT_BYTES,
  MAX_DIRECT_IMAGE_EDGE,
  MAX_DIRECT_IMAGE_PIXELS,
  MAX_TEXT_ATTACHMENT_BYTES,
  renderMessageAttachments,
  toAttachmentInputs,
  toAttachmentSummaries,
  toVoucherAttachmentFiles,
  validateKiAttachmentFile,
  type PendingKiAttachment,
} from './kiattachments';

class FakeNode {
  tagName: string;
  className = '';
  textContent = '';
  title = '';
  type = '';
  dataset: Record<string, string> = {};
  attrs: Record<string, string> = {};
  children: FakeNode[] = [];
  listeners: Record<string, Array<(event: unknown) => void>> = {};

  constructor(tagName: string) {
    this.tagName = tagName;
  }

  setAttribute(name: string, value: string): void {
    this.attrs[name] = value;
  }

  append(...nodes: Array<FakeNode | string>): void {
    for (const node of nodes) {
      if (typeof node === 'string') {
        this.textContent += node;
      } else {
        this.children.push(node);
      }
    }
  }

  addEventListener(event: string, fn: (e: unknown) => void): void {
    this.listeners[event] ??= [];
    this.listeners[event].push(fn);
  }
}

function installFakeDom(lang: 'nb' | 'en' = 'nb'): void {
  vi.stubGlobal('document', {
    documentElement: { dataset: { lang } },
    createElement: (tag: string) => new FakeNode(tag),
    createElementNS: (_ns: string, tag: string) => new FakeNode(tag),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('kiattachments helpers', () => {
  it('recognises supported PDF, image, and plain-text attachment formats', () => {
    expect(isSupportedKiAttachmentFile({ name: 'avtale.pdf', type: 'application/pdf' })).toBe(true);
    expect(isSupportedKiAttachmentFile({ name: 'kvittering.heic', type: '' })).toBe(true);
    expect(isSupportedKiAttachmentFile({ name: 'rapport.csv', type: 'text/csv' })).toBe(true);
    expect(isSupportedKiAttachmentFile({ name: 'notat.md', type: '' })).toBe(true);
    expect(isSupportedKiAttachmentFile({ name: 'data.json', type: 'application/json' })).toBe(true);
    expect(isSupportedKiAttachmentFile({ name: 'program.exe', type: 'application/octet-stream' })).toBe(
      false,
    );
    expect(isSupportedKiAttachmentFile({ name: 'vector.svg', type: 'image/svg+xml' })).toBe(false);
    expect(isSupportedKiAttachmentFile({ name: 'page.html', type: 'text/html' })).toBe(false);
    expect(isSupportedKiAttachmentFile({ name: 'app.js', type: 'text/javascript' })).toBe(false);
    expect(isSupportedKiAttachmentFile({ name: 'style.css', type: 'text/css' })).toBe(false);
    expect(isTextAttachmentFile({ name: 'page.html', type: 'text/html' })).toBe(false);
    expect(isVoucherAttachmentFile({ name: 'vector.svg', type: 'image/svg+xml' })).toBe(false);
    expect(isTextAttachmentFile({ name: 'export.csv', type: '' })).toBe(true);
    expect(isTextAttachmentFile({ name: 'export.csv', type: 'application/vnd.ms-excel' })).toBe(true);
    expect(isTextAttachmentFile({ name: 'export.csv', type: 'text/csv; charset=utf-8' })).toBe(true);
    expect(isTextAttachmentFile({ name: 'avtale.pdf', type: 'application/pdf' })).toBe(false);
    // Reject spoofed active MIME types even when the filename has a safe extension.
    expect(isSupportedKiAttachmentFile({ name: 'receipt.png', type: 'image/svg+xml' })).toBe(false);
    expect(isSupportedKiAttachmentFile({ name: 'notes.txt', type: 'text/html' })).toBe(false);
    expect(isSupportedKiAttachmentFile({ name: 'invoice.pdf', type: 'text/javascript' })).toBe(false);
    expect(isTextAttachmentFile({ name: 'notes.txt', type: 'text/html' })).toBe(false);
    expect(isVoucherAttachmentFile({ name: 'receipt.png', type: 'image/svg+xml' })).toBe(false);
    expect(isDirectVisionImageFile({ name: 'receipt.png', type: 'image/svg+xml' })).toBe(false);
    expect(validateKiAttachmentFile({ name: 'receipt.png', type: 'image/svg+xml', size: 100 })).toContain(
      'støttes ikke',
    );
    // OS/browser generic octet-stream fallback still works for HEIC and Markdown.
    expect(isSupportedKiAttachmentFile({ name: 'photo.heic', type: 'application/octet-stream' })).toBe(true);
    expect(isSupportedKiAttachmentFile({ name: 'notes.md', type: 'application/octet-stream' })).toBe(true);
    expect(isVoucherAttachmentFile({ name: 'photo.heic', type: 'application/octet-stream' })).toBe(true);
  });

  it('validates file types and size budgets consistently across context and inline inputs', () => {
    expect(
      validateKiAttachmentFile({ name: 'kvittering.pdf', type: 'application/pdf', size: 1024 }),
    ).toBeNull();
    expect(
      validateKiAttachmentFile({ name: 'rapport.csv', type: 'text/csv', size: 1024 }),
    ).toBeNull();
    expect(
      validateKiAttachmentFile({ name: 'page.html', type: 'text/html', size: 100 }),
    ).toContain('støttes ikke');
    expect(
      validateKiAttachmentFile({
        name: 'stor.csv',
        type: 'text/csv',
        size: MAX_TEXT_ATTACHMENT_BYTES + 1,
      }),
    ).toContain('2 MB');
    expect(
      validateKiAttachmentFile({
        name: 'stor.pdf',
        type: 'application/pdf',
        size: MAX_CHAT_ATTACHMENT_BYTES + 1,
      }),
    ).toContain('25 MB');
  });

  it('formats Norwegian and English attachment metadata and default questions', () => {
    expect(attachmentMetaLabel({ pageCount: 1 })).toBe('1 side');
    expect(attachmentMetaLabel({ pageCount: 4, truncated: true })).toBe('4 sider · avkortet');
    expect(defaultAttachmentQuestion(1)).toBe('Se vedlagt fil.');
    expect(defaultAttachmentQuestion(3)).toBe('Se vedlagte filer.');

    installFakeDom('en');
    expect(attachmentMetaLabel({ pageCount: 1 })).toBe('1 page');
    expect(attachmentMetaLabel({ pageCount: 4, truncated: true })).toBe('4 pages · trimmed');
    expect(defaultAttachmentQuestion(1)).toBe('Review the attached file.');
    expect(defaultAttachmentQuestion(2)).toBe('Review the attached files.');
  });

  it('projects only ready non-empty pending attachments to inputs and summaries', () => {
    const items: PendingKiAttachment[] = [
      {
        id: 'att-1',
        filename: 'laneavtale.pdf',
        contentType: 'application/pdf',
        pageCount: 2,
        text: 'Låneavtale på 100 000 kr',
        charCount: 24,
        truncated: false,
        status: 'ready',
      },
      {
        id: 'att-2',
        filename: 'leser.pdf',
        contentType: 'application/pdf',
        pageCount: null,
        text: '',
        charCount: 0,
        truncated: false,
        status: 'reading',
      },
      {
        id: 'att-3',
        filename: 'feilet.png',
        contentType: 'image/png',
        pageCount: null,
        text: '',
        charCount: 0,
        truncated: false,
        status: 'error',
        error: 'Kunne ikke leses',
      },
    ];

    expect(toAttachmentInputs(items)).toEqual([
      {
        filename: 'laneavtale.pdf',
        text: 'Låneavtale på 100 000 kr',
        content_type: 'application/pdf',
        page_count: 2,
        truncated: false,
      },
    ]);
    expect(toAttachmentSummaries(items)).toEqual([
      {
        filename: 'laneavtale.pdf',
        content_type: 'application/pdf',
        page_count: 2,
        char_count: 24,
        truncated: false,
      },
    ]);
  });

  it('builds removable composer chips and read-only message attachment pills without innerHTML', () => {
    installFakeDom('nb');
    const removed: string[] = [];
    const chip = createPendingAttachmentChip(
      {
        id: 'att-9',
        filename: '<script>avtale.pdf</script>',
        contentType: 'application/pdf',
        pageCount: 3,
        text: 'Innhold',
        charCount: 7,
        truncated: false,
        status: 'ready',
      },
      (id) => removed.push(id),
    ) as unknown as FakeNode;

    expect(chip.dataset.status).toBe('ready');
    const nameEl = chip.children.find((node) => node.className === 'ki-att-name');
    expect(nameEl?.textContent).toBe('<script>avtale.pdf</script>');
    const metaEl = chip.children.find((node) => node.className === 'ki-att-meta');
    expect(metaEl?.textContent).toBe('3 sider');
    const removeBtn = chip.children.find((node) => node.className === 'ki-att-remove');
    expect(removeBtn).toBeDefined();
    removeBtn?.listeners.click?.[0]?.({
      preventDefault: () => undefined,
      stopPropagation: () => undefined,
    });
    expect(removed).toEqual(['att-9']);

    expect(renderMessageAttachments([])).toBeNull();
    const list = renderMessageAttachments([
      {
        filename: 'avtale.pdf',
        content_type: 'application/pdf',
        page_count: 2,
        char_count: 1200,
        truncated: false,
      },
    ]) as unknown as FakeNode;
    expect(list.className).toBe('ki-msg-attachments');
    expect(list.children).toHaveLength(1);
    expect(list.children[0]?.children.some((c) => c.className === 'ki-att-remove')).toBe(false);
  });

  it('filters ready PDF and raster image files for automatic voucher attachment', () => {
    expect(isVoucherAttachmentFile({ name: 'laneavtale.pdf', type: 'application/pdf' })).toBe(true);
    expect(isVoucherAttachmentFile({ name: 'kvittering.jpg', type: 'image/jpeg' })).toBe(true);
    expect(isVoucherAttachmentFile({ name: 'bilde.heic', type: '' })).toBe(true);
    expect(isVoucherAttachmentFile({ name: 'logo.svg', type: 'image/svg+xml' })).toBe(false);
    expect(isVoucherAttachmentFile({ name: 'notat.txt', type: 'text/plain' })).toBe(false);
    expect(isVoucherAttachmentFile({ name: 'eksport.csv', type: 'text/csv' })).toBe(false);

    const pdfFile = new File(['%PDF-1.4'], 'laneavtale.pdf', { type: 'application/pdf' });
    const pngFile = new File(['png'], 'kvittering.png', { type: 'image/png' });
    const txtFile = new File(['hello'], 'notat.txt', { type: 'text/plain' });
    const items: PendingKiAttachment[] = [
      {
        id: 'att-1',
        filename: 'laneavtale.pdf',
        contentType: 'application/pdf',
        pageCount: 1,
        text: 'Låneavtale',
        charCount: 10,
        truncated: false,
        status: 'ready',
        file: pdfFile,
      },
      {
        id: 'att-2',
        filename: 'notat.txt',
        contentType: 'text/plain',
        pageCount: null,
        text: 'hello',
        charCount: 5,
        truncated: false,
        status: 'ready',
        file: txtFile,
      },
      {
        id: 'att-3',
        filename: 'kvittering.png',
        contentType: 'image/png',
        pageCount: null,
        text: '',
        charCount: 0,
        truncated: false,
        status: 'reading',
        file: pngFile,
      },
    ];

    expect(toVoucherAttachmentFiles(items)).toEqual([pdfFile]);
  });

  it('identifies browser-decodable raster images for direct vision and keeps HEIC on /ki/les', () => {
    expect(isDirectVisionImageFile({ name: 'skjermbilde.png', type: 'image/png' })).toBe(true);
    expect(isDirectVisionImageFile({ name: 'kvittering.jpg', type: 'image/jpeg' })).toBe(true);
    expect(isDirectVisionImageFile({ name: 'bilde.webp', type: '' })).toBe(true);
    expect(isDirectVisionImageFile({ name: 'anim.gif', type: 'image/gif' })).toBe(true);
    expect(isDirectVisionImageFile({ name: 'iphone.heic', type: 'image/heic' })).toBe(false);
    expect(isDirectVisionImageFile({ name: 'iphone.heic', type: '' })).toBe(false);
    expect(isDirectVisionImageFile({ name: 'faktura.pdf', type: 'application/pdf' })).toBe(false);
    expect(isDirectVisionImageFile({ name: 'data.csv', type: 'text/csv' })).toBe(false);
  });

  it('fits image dimensions within the pixel and edge budgets without upscaling', () => {
    expect(fitImageDimensions(1024, 704)).toEqual({ width: 1024, height: 704 });

    const retina = fitImageDimensions(2560, 1600);
    expect(retina.width * retina.height).toBeLessThanOrEqual(MAX_DIRECT_IMAGE_PIXELS + 5000);
    expect(Math.abs(retina.width / retina.height - 2560 / 1600)).toBeLessThan(0.01);

    const tallReceipt = fitImageDimensions(800, 3200);
    expect(tallReceipt.height).toBeLessThanOrEqual(MAX_DIRECT_IMAGE_EDGE);
    expect(tallReceipt.width).toBeGreaterThanOrEqual(590);
  });

  it('includes ready direct-vision image attachments with image_data_uri and renders thumbnails safely', () => {
    installFakeDom('nb');
    const dataUri = 'data:image/jpeg;base64,/9j/4AAQSkZJRg==';
    const items: PendingKiAttachment[] = [
      {
        id: 'att-img',
        filename: 'skjermbilde-1.png',
        contentType: 'image/jpeg',
        pageCount: null,
        text: '',
        charCount: 0,
        truncated: false,
        status: 'ready',
        imageDataUri: dataUri,
        previewUrl: dataUri,
      },
    ];

    expect(toAttachmentInputs(items)).toEqual([
      {
        filename: 'skjermbilde-1.png',
        text: '',
        content_type: 'image/jpeg',
        page_count: null,
        truncated: false,
        image_data_uri: dataUri,
      },
    ]);
    expect(toAttachmentSummaries(items)).toEqual([
      {
        filename: 'skjermbilde-1.png',
        content_type: 'image/jpeg',
        page_count: null,
        char_count: 0,
        truncated: false,
      },
    ]);

    const chip = createPendingAttachmentChip(items[0]!, () => undefined) as unknown as FakeNode;
    const thumb = chip.children.find((node) => node.className === 'ki-att-thumb');
    expect(thumb).toBeDefined();
    expect((thumb as unknown as { src?: string }).src).toBe(dataUri);
  });
});
