/**
 * Modular controllers for `/innkommende/` (feedback #40 + #45):
 * 1. Unified project picker (hidden cleanly when a company has 0 active projects).
 * 2. Bundling extra unhandled (`ny`) Innboks documents onto a new voucher (`extra_mail_ids`),
 *    auto-surfacing sibling attachments that share the same `message_id`.
 * 3. Attaching 1-10 unhandled Innboks documents onto an already-posted voucher
 *    (`POST /api/v1/companies/{company_id}/mottak/koble-bilag`), tucked behind a
 *    collapsed secondary disclosure so the default booking screen stays calm.
 */

import {
  ApiError,
  attachInboxDocumentsToVoucher,
  listVouchers,
  type IncomingMailSummary,
  type TimeProject,
  type Voucher,
} from './api';
import { refreshSafely } from './async_guards';
import { setStatus, show } from './dom';
import { isoDate, kroner } from './format';
import { t } from './i18n';

const MAX_EXTRA_MAIL_IDS = 10;

/**
 * Populate a project `<select>` with active projects and hide its wrapper
 * completely when the company has 0 active projects.
 */
export function populateMottakProjectSelect(
  select: HTMLSelectElement,
  wrap: HTMLElement,
  projects: readonly TimeProject[],
): void {
  const prev = select.value;
  const active = projects
    .filter((p) => p.active)
    .slice()
    .sort((a, b) => a.code.localeCompare(b.code, 'nb') || a.name.localeCompare(b.name, 'nb'));
  select.replaceChildren();
  const none = document.createElement('option');
  none.value = '';
  none.textContent = t('Ingen prosjekt', 'No project');
  select.append(none);
  for (const proj of active) {
    const opt = document.createElement('option');
    opt.value = String(proj.id);
    opt.textContent = `${proj.code} – ${proj.name}`;
    select.append(opt);
  }
  if (prev && active.some((p) => String(p.id) === prev)) {
    select.value = prev;
  } else {
    select.value = '';
  }
  show(wrap, active.length > 0);
}

export function readSelectedProjectId(select: HTMLSelectElement): number | null {
  const raw = select.value.trim();
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export interface ExtraInboxDocsController {
  /** Re-render sibling & extra unhandled inbox docs for the active EHF or mail item. */
  refresh: (options: {
    currentMailId: number | null;
    currentMessageId: string | null;
    allOpenMails: readonly IncomingMailSummary[];
  }) => void;
  /** Currently selected extra unhandled mail IDs (excluding the primary mail item). */
  getSelectedIds: () => number[];
  /** Clear selection (called when switching detail items or after booking). */
  reset: () => void;
}

function summarizeMailDoc(doc: IncomingMailSummary): string {
  const parts: string[] = [doc.filename];
  if (doc.hint_gross_amount) parts.push(kroner(doc.hint_gross_amount));
  if (doc.hint_date) parts.push(isoDate(doc.hint_date));
  else parts.push(isoDate(doc.received_at.slice(0, 10)));
  return parts.join(' · ');
}

/**
 * Mount the compact multi-document bundler inside `#book-form` or `#mail-book-form`.
 * Stays completely hidden when there are no other unhandled (`ny`) documents.
 */
export function createExtraInboxDocsController(container: HTMLElement): ExtraInboxDocsController {
  let selectedIds = new Set<number>();
  let availableDocs: IncomingMailSummary[] = [];
  let siblingIds = new Set<number>();
  let searchQuery = '';

  const siblingsBox = document.createElement('div');
  siblingsBox.className = 'mottak-siblings-box';
  siblingsBox.hidden = true;

  const siblingsTitle = document.createElement('p');
  siblingsTitle.className = 'mottak-siblings-title';
  const siblingsList = document.createElement('div');
  siblingsList.className = 'mottak-doc-checklist';
  siblingsBox.append(siblingsTitle, siblingsList);

  const details = document.createElement('details');
  details.className = 'form-more-details mottak-extra-details';
  details.hidden = true;

  const summary = document.createElement('summary');
  const summaryLabel = document.createElement('span');
  const summaryBadge = document.createElement('span');
  summaryBadge.className = 'form-more-badge';
  summaryBadge.hidden = true;
  summary.append(summaryLabel, summaryBadge);

  const body = document.createElement('div');
  body.className = 'form-more-body';

  const searchInput = document.createElement('input');
  searchInput.type = 'search';
  searchInput.className = 'mottak-extra-search';
  searchInput.autocomplete = 'off';
  searchInput.addEventListener('input', () => {
    searchQuery = searchInput.value.trim().toLowerCase();
    renderOtherList();
  });

  const otherList = document.createElement('div');
  otherList.className = 'mottak-doc-checklist';

  const limitHint = document.createElement('p');
  limitHint.className = 'field-hint';
  limitHint.hidden = true;

  body.append(searchInput, otherList, limitHint);
  details.append(summary, body);
  container.replaceChildren(siblingsBox, details);
  container.hidden = true;

  function syncBadges(): void {
    const count = selectedIds.size;
    summaryLabel.textContent = t(
      'Legg ved flere dokumenter fra Innboks',
      'Attach additional Inbox documents',
    );
    searchInput.placeholder = t(
      'Søk etter filnavn eller avsender …',
      'Search filename or sender …',
    );
    if (count > 0) {
      summaryBadge.textContent = t(`${count} valgt`, `${count} selected`);
      summaryBadge.hidden = false;
    } else {
      summaryBadge.textContent = '';
      summaryBadge.hidden = true;
    }
    const atLimit = count >= MAX_EXTRA_MAIL_IDS;
    limitHint.textContent = atLimit
      ? t(
          `Høyst ${MAX_EXTRA_MAIL_IDS} ekstra dokumenter kan legges ved samtidig.`,
          `At most ${MAX_EXTRA_MAIL_IDS} extra documents can be attached at once.`,
        )
      : '';
    limitHint.hidden = !atLimit;
  }

  function makeRow(doc: IncomingMailSummary): HTMLLabelElement {
    const row = document.createElement('label');
    row.className = 'mottak-doc-check-row';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = selectedIds.has(doc.id);
    cb.disabled = !cb.checked && selectedIds.size >= MAX_EXTRA_MAIL_IDS;
    cb.addEventListener('change', () => {
      if (cb.checked) {
        if (selectedIds.size >= MAX_EXTRA_MAIL_IDS) {
          cb.checked = false;
          return;
        }
        selectedIds.add(doc.id);
      } else {
        selectedIds.delete(doc.id);
      }
      renderLists();
    });

    const textWrap = document.createElement('span');
    textWrap.className = 'mottak-doc-check-copy';
    const mainLine = document.createElement('span');
    mainLine.className = 'mottak-doc-check-name';
    mainLine.textContent = summarizeMailDoc(doc);
    textWrap.append(mainLine);
    if (doc.subject && doc.subject !== doc.filename) {
      const subLine = document.createElement('span');
      subLine.className = 'mottak-doc-check-meta';
      subLine.textContent = doc.subject;
      textWrap.append(subLine);
    }

    row.append(cb, textWrap);
    return row;
  }

  function renderOtherList(): void {
    const others = availableDocs.filter((d) => !siblingIds.has(d.id));
    const filtered =
      searchQuery === ''
        ? others
        : others.filter((d) => {
            const hay = `${d.filename} ${d.subject} ${d.sender_email} ${d.hint_vendor ?? ''}`.toLowerCase();
            return hay.includes(searchQuery);
          });

    otherList.replaceChildren();
    if (filtered.length === 0) {
      const empty = document.createElement('p');
      empty.className = 'field-hint';
      empty.textContent = t(
        'Ingen andre ubehandlede dokumenter passer med søket.',
        'No other unhandled documents match the search.',
      );
      otherList.append(empty);
    } else {
      for (const doc of filtered.slice(0, 30)) {
        otherList.append(makeRow(doc));
      }
    }
    show(searchInput, others.length > 5);
    show(details, others.length > 0);
  }

  function renderLists(): void {
    const siblings = availableDocs.filter((d) => siblingIds.has(d.id));
    siblingsList.replaceChildren();
    if (siblings.length > 0) {
      siblingsTitle.textContent = t(
        'Flere vedlegg fra samme e-post/opplasting (huk av for å samle på samme bilag)',
        'More attachments from the same email/upload (tick to bundle onto this voucher)',
      );
      for (const doc of siblings) {
        siblingsList.append(makeRow(doc));
      }
    }
    show(siblingsBox, siblings.length > 0);
    renderOtherList();
    syncBadges();
    show(container, availableDocs.length > 0);
  }

  return {
    refresh({ currentMailId, currentMessageId, allOpenMails }): void {
      const openOthers = allOpenMails.filter(
        (doc) => doc.status === 'ny' && doc.id !== currentMailId,
      );
      availableDocs = openOthers;
      const validIds = new Set(openOthers.map((d) => d.id));
      selectedIds = new Set([...selectedIds].filter((id) => validIds.has(id)));
      siblingIds = new Set(
        currentMessageId
          ? openOthers
              .filter((d) => d.message_id && d.message_id === currentMessageId)
              .map((d) => d.id)
          : [],
      );
      searchQuery = '';
      searchInput.value = '';
      details.open = false;
      renderLists();
    },
    getSelectedIds(): number[] {
      return [...selectedIds];
    },
    reset(): void {
      selectedIds = new Set();
      searchQuery = '';
      searchInput.value = '';
      details.open = false;
      renderLists();
    },
  };
}

export interface AttachToVoucherController {
  /** Update visibility and available extra open docs for the currently opened mail item. */
  syncForMail: (options: {
    mailId: number;
    status: string;
    messageId: string | null;
    mayWrite: boolean;
    allOpenMails: readonly IncomingMailSummary[];
  }) => void;
  /** Hide and cancel pending voucher searches when leaving or switching detail items. */
  reset: () => void;
}

/**
 * Mount the collapsed «Koble til eksisterende bilag» control inside `#mail-detail-card`.
 * Keeps the default screen clean while letting users attach 1-10 inbox PDFs/images
 * onto any already-posted voucher in one action (`POST .../mottak/koble-bilag`).
 */
export function createAttachToVoucherController(options: {
  container: HTMLElement;
  getCompanyId: () => number;
  onAttached: (voucherNo: string, attachedCount: number) => Promise<void>;
}): AttachToVoucherController {
  const { container, getCompanyId, onAttached } = options;

  let currentMailId: number | null = null;
  let openOtherMails: IncomingMailSummary[] = [];
  let extraSelected = new Set<number>();
  let vouchers: Voucher[] = [];
  let searchTimer: number | null = null;
  let loadSeq = 0;
  let attaching = false;

  const details = document.createElement('details');
  details.className = 'form-more-details mottak-attach-voucher';
  details.hidden = true;

  const summary = document.createElement('summary');
  const summaryTitle = document.createElement('span');
  summary.append(summaryTitle);

  const body = document.createElement('div');
  body.className = 'form-more-body';

  const intro = document.createElement('p');
  intro.className = 'field-hint';

  const controlsRow = document.createElement('div');
  controlsRow.className = 'mottak-attach-filters';

  const yearSelect = document.createElement('select');
  const thisYear = new Date().getFullYear();
  for (let y = thisYear; y >= thisYear - 5; y -= 1) {
    const opt = document.createElement('option');
    opt.value = String(y);
    opt.textContent = String(y);
    yearSelect.append(opt);
  }
  yearSelect.setAttribute('aria-label', t('Regnskapsår', 'Financial year'));

  const searchInput = document.createElement('input');
  searchInput.type = 'search';
  searchInput.autocomplete = 'off';
  searchInput.placeholder = t(
    'Søk bilagsnr., beskrivelse eller beløp …',
    'Search voucher no., description, or amount …',
  );

  controlsRow.append(yearSelect, searchInput);

  const voucherField = document.createElement('label');
  voucherField.className = 'field';
  const voucherLabel = document.createElement('span');
  const voucherSelect = document.createElement('select');
  voucherField.append(voucherLabel, voucherSelect);

  const extrasWrap = document.createElement('div');
  extrasWrap.className = 'mottak-attach-extras';
  extrasWrap.hidden = true;
  const extrasLabel = document.createElement('p');
  extrasLabel.className = 'field-hint';
  const extrasList = document.createElement('div');
  extrasList.className = 'mottak-doc-checklist';
  extrasWrap.append(extrasLabel, extrasList);

  const submitBtn = document.createElement('button');
  submitBtn.type = 'button';
  submitBtn.className = 'btn btn-soft btn-small';

  const statusEl = document.createElement('p');
  statusEl.className = 'status';
  statusEl.hidden = true;

  body.append(intro, controlsRow, voucherField, extrasWrap, submitBtn, statusEl);
  details.append(summary, body);
  container.replaceChildren(details);

  function syncStaticLabels(): void {
    summaryTitle.textContent = t('Koble til eksisterende bilag', 'Attach to existing voucher');
    intro.textContent = t(
      'Har du allerede bokført kjøpet? Legg dette dokumentet (og eventuelt flere fra Innboks) som vedlegg på bilaget.',
      'Already posted this purchase? Attach this document (and optionally more from Inbox) to the existing voucher.',
    );
    voucherLabel.textContent = t('Velg bilag', 'Select voucher');
    extrasLabel.textContent = t(
      'Legg også ved andre ubehandlede dokumenter fra Innboks (valgfritt):',
      'Also attach other unhandled Inbox documents (optional):',
    );
    submitBtn.textContent = t('Koble vedlegg til bilaget', 'Attach to voucher');
  }

  function renderVoucherOptions(): void {
    const prev = voucherSelect.value;
    voucherSelect.replaceChildren();
    if (vouchers.length === 0) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = t('Ingen bilag funnet for valgt år/søk', 'No vouchers found');
      voucherSelect.append(opt);
      submitBtn.disabled = true;
      return;
    }
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = t('Velg bilag …', 'Select voucher …');
    voucherSelect.append(placeholder);
    for (const v of vouchers) {
      const opt = document.createElement('option');
      opt.value = String(v.id);
      const docCount =
        v.documents.length > 0
          ? t(` (${v.documents.length} vedl.)`, ` (${v.documents.length} att.)`)
          : '';
      const ref = v.journal ? `${v.journal} ${v.voucher_no}` : v.voucher_no;
      opt.textContent = `${ref} · ${isoDate(v.transaction_date)} · ${v.description} (${kroner(v.total)})${docCount}`;
      voucherSelect.append(opt);
    }
    if (prev && vouchers.some((v) => String(v.id) === prev)) {
      voucherSelect.value = prev;
    }
    submitBtn.disabled = !voucherSelect.value;
  }

  function renderExtrasChecklist(): void {
    extrasList.replaceChildren();
    if (openOtherMails.length === 0) {
      extrasWrap.hidden = true;
      return;
    }
    for (const doc of openOtherMails.slice(0, 15)) {
      const row = document.createElement('label');
      row.className = 'mottak-doc-check-row';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = extraSelected.has(doc.id);
      cb.disabled = !cb.checked && extraSelected.size >= MAX_EXTRA_MAIL_IDS - 1;
      cb.addEventListener('change', () => {
        if (cb.checked) {
          if (extraSelected.size >= MAX_EXTRA_MAIL_IDS - 1) {
            cb.checked = false;
            return;
          }
          extraSelected.add(doc.id);
        } else {
          extraSelected.delete(doc.id);
        }
        renderExtrasChecklist();
      });
      const name = document.createElement('span');
      name.className = 'mottak-doc-check-name';
      name.textContent = summarizeMailDoc(doc);
      row.append(cb, name);
      extrasList.append(row);
    }
    extrasWrap.hidden = false;
  }

  async function fetchVouchers(): Promise<void> {
    const seq = ++loadSeq;
    const companyId = getCompanyId();
    const year = Number(yearSelect.value) || thisYear;
    const search = searchInput.value.trim() || null;
    try {
      const page = await listVouchers(companyId, {
        year,
        search,
        hideReversed: true,
        newestFirst: true,
      });
      if (seq !== loadSeq) return;
      vouchers = page.vouchers;
      renderVoucherOptions();
    } catch (error: unknown) {
      if (seq !== loadSeq) return;
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Fikk ikke hentet bilagslisten.', 'Could not load vouchers.'),
      );
    }
  }

  details.addEventListener('toggle', () => {
    if (details.open) {
      syncStaticLabels();
      void fetchVouchers();
    }
  });
  yearSelect.addEventListener('change', () => void fetchVouchers());
  searchInput.addEventListener('input', () => {
    if (searchTimer !== null) window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      searchTimer = null;
      void fetchVouchers();
    }, 220);
  });
  voucherSelect.addEventListener('change', () => {
    submitBtn.disabled = !voucherSelect.value;
  });

  submitBtn.addEventListener('click', () => {
    if (attaching || currentMailId === null || !voucherSelect.value) return;
    const mailId = currentMailId;
    const voucherId = Number(voucherSelect.value);
    const mailIds = [mailId, ...extraSelected];
    attaching = true;
    submitBtn.disabled = true;
    setStatus(statusEl, '');
    void attachInboxDocumentsToVoucher(getCompanyId(), {
      voucher_id: voucherId,
      mail_ids: mailIds,
    })
      .then(async (res) => {
        if (currentMailId === mailId) {
          details.open = false;
          extraSelected = new Set();
        }
        await refreshSafely(() => onAttached(res.voucher_no, res.attached_count));
      })
      .catch((error: unknown) => {
        if (currentMailId !== mailId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke koblet vedleggene til bilaget.', 'Could not attach documents to the voucher.'),
        );
      })
      .finally(() => {
        attaching = false;
        submitBtn.disabled = !voucherSelect.value;
      });
  });

  const cancelPendingVoucherFetch = (): void => {
    if (searchTimer !== null) {
      window.clearTimeout(searchTimer);
      searchTimer = null;
    }
    loadSeq += 1;
  };

  return {
    syncForMail({ mailId, status, messageId, mayWrite, allOpenMails }): void {
      cancelPendingVoucherFetch();
      currentMailId = mailId;
      extraSelected = new Set();
      setStatus(statusEl, '');
      const visible = status === 'ny' && mayWrite;
      details.open = false;
      show(details, visible);
      show(container, visible);
      if (!visible) return;
      syncStaticLabels();
      const others = allOpenMails.filter((d) => d.status === 'ny' && d.id !== mailId);
      // Put same-email siblings first for convenient multi-attachment bundling.
      openOtherMails = others.slice().sort((a, b) => {
        const aSib = messageId && a.message_id === messageId ? 0 : 1;
        const bSib = messageId && b.message_id === messageId ? 0 : 1;
        return aSib - bSib;
      });
      renderExtrasChecklist();
    },
    reset(): void {
      cancelPendingVoucherFetch();
      currentMailId = null;
      extraSelected = new Set();
      setStatus(statusEl, '');
      details.open = false;
      show(details, false);
      show(container, false);
    },
  };
}
