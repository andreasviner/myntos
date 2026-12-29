/**
 * Tab 3 controller extracted from `massefakturering.astro`: customer portal
 * share links, pakkseddel PDF downloads, EEA document email sending with
 * automatic customer email prefill from `Party.email`, and audit logs.
 */

import { ApiError, type Company, type Faktura, type Party, type QuoteResponse } from './api';
import {
  createShareLink,
  fetchInvoicePakkseddelPdf,
  fetchQuotePakkseddelPdf,
  getEeaEmailStatus,
  listDocumentEmailLogs,
  listShareLinks,
  revokeShareLink,
  sendDocumentEmail,
  type DocumentEmailKind,
  type DocumentEmailLogItem,
  type EeaEmailStatus,
  type ShareDocumentKind,
  type ShareLink,
} from './api_portal';
import { refreshAfterWrite, refreshSafely } from './async_guards';
import { reportUnexpectedError } from './clienterrors';
import { clearStatus, el, setStatus, show } from './dom';
import { kroner } from './format';
import { t } from './i18n';
import { safePortalLinkUrl } from './links';
import { sanitizeDownloadFilename } from './massefakturering_page';
import { formatTimestampNb, readReceiptSummary, shareLinkStatusMeta } from './portal';

export interface PortalTabController {
  populateShareDocumentPicker(): void;
  reloadShareLinksAndLogs(): Promise<void>;
}

/** Resolve the default recipient email for a selected invoice or quote from its linked party. */
export function resolveDefaultEmailForDocument(
  kind: ShareDocumentKind,
  docId: number,
  invoices: readonly Faktura[],
  quotes: readonly QuoteResponse[],
  customers: readonly Party[],
): string {
  const partyId =
    kind === 'faktura'
      ? invoices.find((inv) => inv.id === docId)?.party_id ?? null
      : quotes.find((q) => q.id === docId)?.party_id ?? null;
  if (partyId === null) return '';
  return (customers.find((c) => c.id === partyId)?.email ?? '').trim();
}

function emailDocumentKindLabel(kind: DocumentEmailKind): string {
  switch (kind) {
    case 'faktura':
      return t('Faktura', 'Invoice');
    case 'tilbud':
      return t('Tilbud', 'Quote');
    case 'purring':
      return t('Purring', 'Reminder');
    case 'lonnsslipp':
      return t('Lønnsslipp', 'Payslip');
    case 'frist':
      return t('Frist', 'Deadline');
  }
}

export function createPortalTabController(options: {
  getCompany: () => Company | null;
  mayWriteForKind: (kind: ShareDocumentKind) => boolean;
  getIssuedInvoices: () => readonly Faktura[];
  getQuotes: () => readonly QuoteResponse[];
  getCustomers: () => Party[];
  triggerDownload: (blob: Blob, filename: string) => void;
}): PortalTabController {
  const shareKindSelect = el<HTMLSelectElement>('#share-doc-kind');
  const shareDocSelect = el<HTMLSelectElement>('#share-doc-select');
  const emailRecipientInput = el<HTMLInputElement>('#email-recipient');
  const createShareLinkBtn = el<HTMLButtonElement>('#create-share-link-btn');
  const sendEmailBtn = el<HTMLButtonElement>('#send-email-btn');
  const downloadPakkseddelBtn = el<HTMLButtonElement>('#download-pakkseddel-btn');
  const downloadPakkseddelPricedBtn = el<HTMLButtonElement>('#download-pakkseddel-priced-btn');

  let lastAutofilledEmail = '';
  let reloadSeq = 0;
  let downloadingPakkseddel = false;
  let creatingShareLink = false;
  let sendingEmail = false;

  function clearCreatedShareLink(): void {
    el<HTMLInputElement>('#created-link-url').value = '';
    el<HTMLAnchorElement>('#open-link-btn').href = '#';
    show(el('#created-link-box'), false);
  }

  function syncShareWriteButtons(): void {
    const kind = shareKindSelect.value as ShareDocumentKind;
    const writable = options.mayWriteForKind(kind);
    createShareLinkBtn.disabled = !writable || creatingShareLink;
    sendEmailBtn.disabled = !writable || sendingEmail;
  }

  function prefillRecipientForSelectedDocument(): void {
    const currentVal = emailRecipientInput.value.trim();
    if (currentVal !== '' && currentVal !== lastAutofilledEmail) return;
    const kind = shareKindSelect.value as ShareDocumentKind;
    const docId = Number(shareDocSelect.value);
    const defaultEmail = docId
      ? resolveDefaultEmailForDocument(
          kind,
          docId,
          options.getIssuedInvoices(),
          options.getQuotes(),
          options.getCustomers(),
        )
      : '';
    emailRecipientInput.value = defaultEmail;
    lastAutofilledEmail = defaultEmail;
  }

  function populateShareDocumentPicker(): void {
    const kind = shareKindSelect.value as ShareDocumentKind;
    shareDocSelect.replaceChildren();
    if (kind === 'faktura') {
      const issuedInvoices = options.getIssuedInvoices();
      if (issuedInvoices.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = t('Ingen utstedte fakturaer ennå', 'No issued invoices yet');
        shareDocSelect.append(opt);
      } else {
        for (const inv of issuedInvoices) {
          const opt = document.createElement('option');
          opt.value = String(inv.id);
          opt.setAttribute('data-no-translate', '');
          opt.textContent = `${t('Faktura', 'Invoice')} ${inv.document_number ?? inv.id} – ${inv.buyer_name} (${kroner(inv.gross_total)})`;
          shareDocSelect.append(opt);
        }
      }
    } else {
      const quotes = options.getQuotes();
      if (quotes.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = t('Ingen tilbud eller ordrer ennå', 'No quotes or orders yet');
        shareDocSelect.append(opt);
      } else {
        for (const q of quotes) {
          const opt = document.createElement('option');
          opt.value = String(q.id);
          opt.setAttribute('data-no-translate', '');
          opt.textContent = `${q.quote_number} – ${q.buyer_name} (${kroner(q.gross_total)})`;
          shareDocSelect.append(opt);
        }
      }
    }
    clearCreatedShareLink();
    prefillRecipientForSelectedDocument();
    syncShareWriteButtons();
  }

  shareKindSelect.addEventListener('change', populateShareDocumentPicker);
  shareDocSelect.addEventListener('change', () => {
    clearCreatedShareLink();
    prefillRecipientForSelectedDocument();
  });

  function renderEeaStatus(status: EeaEmailStatus): void {
    const badge = el('#eea-status-badge');
    badge.textContent = status.configured
      ? `${t('Aktiv', 'Active')} (${status.provider.toUpperCase()})`
      : t('Utilgjengelig', 'Unavailable');
    badge.dataset.tone = status.configured ? 'ok' : 'warn';
    el('#eea-status-guidance').textContent = status.guidance;
  }

  function renderShareLinks(links: ShareLink[]): void {
    const tbody = el('#links-table-body');
    tbody.replaceChildren();
    show(el('#links-empty'), links.length === 0);
    show(el('#links-table-wrap'), links.length > 0);

    for (const link of links) {
      const tr = document.createElement('tr');
      const tdDoc = document.createElement('td');
      const kindLabel =
        link.document_kind === 'faktura' ? t('Faktura', 'Invoice') : t('Tilbud', 'Quote');
      tdDoc.textContent = `${kindLabel} ${link.document_number ?? link.sales_document_id ?? link.quote_id ?? ''}`;

      const tdBuyer = document.createElement('td');
      tdBuyer.setAttribute('data-no-translate', '');
      tdBuyer.textContent = link.buyer_name ?? '–';

      const tdStatus = document.createElement('td');
      const stMeta = shareLinkStatusMeta(link);
      const badge = document.createElement('span');
      badge.className = 'row-badge';
      badge.dataset.tone = stMeta.tone;
      badge.textContent = stMeta.label;
      tdStatus.append(badge);

      const tdRead = document.createElement('td');
      tdRead.textContent = readReceiptSummary(link);
      if (link.last_viewed_at) {
        const sub = document.createElement('span');
        sub.className = 'cell-sub';
        sub.textContent = `${t('Sist åpnet', 'Last viewed')} ${formatTimestampNb(link.last_viewed_at)}`;
        tdRead.append(sub);
      }

      const tdDecision = document.createElement('td');
      if (link.accepted_at && link.accepted_by_name) {
        const who = document.createElement('span');
        who.setAttribute('data-no-translate', '');
        who.textContent = link.accepted_by_name;
        tdDecision.append(document.createTextNode(`${t('Akseptert av', 'Accepted by')} `), who);
      } else if (link.declined_reason || (link.accepted_by_name && !link.accepted_at)) {
        if (link.accepted_by_name) {
          const who = document.createElement('span');
          who.setAttribute('data-no-translate', '');
          who.textContent = link.accepted_by_name;
          tdDecision.append(
            document.createTextNode(`${t('Avslått', 'Declined')} ${t('av', 'by')} `),
            who,
          );
        } else {
          tdDecision.textContent = t('Avslått', 'Declined');
        }
      } else {
        tdDecision.textContent = '–';
      }

      const tdAct = document.createElement('td');
      const canRevoke =
        options.mayWriteForKind(link.document_kind) || options.mayWriteForKind('faktura');
      if (canRevoke && link.is_active) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-ghost btn-small';
        btn.textContent = t('Trekk tilbake', 'Revoke');
        btn.addEventListener('click', () => {
          const activeCompany = options.getCompany();
          if (!activeCompany || btn.disabled) return;
          btn.disabled = true;
          void revokeShareLink(activeCompany.id, link.id)
            .then(() => {
              clearCreatedShareLink();
              return refreshAfterWrite(
                reloadShareLinksAndLogs,
                el('#share-form-status'),
                t('Kundelenken er trukket tilbake.', 'Share link revoked.'),
              );
            })
            .catch((error: unknown) => {
              reportUnexpectedError(error);
              setStatus(
                el('#share-form-status'),
                error instanceof ApiError
                  ? error.message
                  : t('Kunne ikke trekke tilbake kundelenken.', 'Could not revoke the share link.'),
              );
              btn.disabled = false;
            });
        });
        tdAct.append(btn);
      } else {
        tdAct.textContent = '–';
      }

      tr.append(tdDoc, tdBuyer, tdStatus, tdRead, tdDecision, tdAct);
      tbody.append(tr);
    }
  }

  function renderEmailLogs(logs: DocumentEmailLogItem[]): void {
    const tbody = el('#logs-table-body');
    tbody.replaceChildren();
    show(el('#logs-empty'), logs.length === 0);
    show(el('#logs-table-wrap'), logs.length > 0);
    for (const log of logs) {
      const tr = document.createElement('tr');
      const tdTime = document.createElement('td');
      tdTime.textContent = formatTimestampNb(log.sent_at);
      const tdKind = document.createElement('td');
      tdKind.textContent = emailDocumentKindLabel(log.document_kind);
      const tdTo = document.createElement('td');
      tdTo.setAttribute('data-no-translate', '');
      tdTo.textContent = log.recipient_email;
      const tdSubj = document.createElement('td');
      tdSubj.setAttribute('data-no-translate', '');
      tdSubj.textContent = log.subject;
      const tdSt = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = 'row-badge';
      badge.dataset.tone = log.status === 'sendt' ? 'ok' : 'danger';
      badge.textContent = log.status === 'sendt' ? t('Sendt', 'Sent') : t('Feilet', 'Failed');
      tdSt.append(badge);
      if (log.error_message) {
        const sub = document.createElement('span');
        sub.className = 'cell-sub';
        sub.textContent = log.error_message;
        tdSt.append(sub);
      }
      tr.append(tdTime, tdKind, tdTo, tdSubj, tdSt);
      tbody.append(tr);
    }
  }

  async function reloadShareLinksAndLogs(): Promise<void> {
    const activeCompany = options.getCompany();
    if (!activeCompany) return;
    const seq = ++reloadSeq;
    const companyId = activeCompany.id;
    const [eeaStatus, links, logs] = await Promise.all([
      getEeaEmailStatus(companyId),
      listShareLinks(companyId),
      listDocumentEmailLogs(companyId),
    ]);
    if (seq !== reloadSeq || options.getCompany()?.id !== companyId) return;
    renderEeaStatus(eeaStatus);
    renderShareLinks(links);
    renderEmailLogs(logs);
  }

  createShareLinkBtn.addEventListener('click', () => {
    const activeCompany = options.getCompany();
    const kind = shareKindSelect.value as ShareDocumentKind;
    if (!activeCompany || !options.mayWriteForKind(kind) || creatingShareLink) return;
    const statusNode = el('#share-form-status');
    clearStatus(statusNode);

    const docId = Number(shareDocSelect.value);
    if (!docId) {
      setStatus(
        statusNode,
        t('Velg et dokument å dele først.', 'Choose a document to share first.'),
      );
      return;
    }
    const expiryRaw = el<HTMLInputElement>('#share-expiry-days').value.trim();
    const expiry = expiryRaw === '' ? 30 : Number(expiryRaw);
    if (!Number.isInteger(expiry) || expiry < 1 || expiry > 365) {
      setStatus(
        statusNode,
        t(
          'Gyldighet må være et helt antall dager mellom 1 og 365.',
          'Validity must be a whole number of days between 1 and 365.',
        ),
      );
      return;
    }
    creatingShareLink = true;
    syncShareWriteButtons();
    void createShareLink(activeCompany.id, {
      document_kind: kind,
      sales_document_id: kind === 'faktura' ? docId : null,
      quote_id: kind === 'tilbud' ? docId : null,
      expires_in_days: expiry,
    })
      .then((created) => {
        const safeUrl = safePortalLinkUrl(created.portal_url);
        el<HTMLInputElement>('#created-link-url').value = safeUrl ?? '';
        el<HTMLAnchorElement>('#open-link-btn').href = safeUrl ?? '#';
        show(el('#created-link-box'), safeUrl !== null);
        return refreshAfterWrite(
          reloadShareLinksAndLogs,
          statusNode,
          t('Kundelenken er opprettet.', 'Share link created.'),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke lage kundelenke.', 'Could not create share link.'),
        );
      })
      .finally(() => {
        creatingShareLink = false;
        syncShareWriteButtons();
      });
  });

  el('#copy-link-btn').addEventListener('click', () => {
    const urlInput = el<HTMLInputElement>('#created-link-url');
    const url = urlInput.value;
    if (!url) return;
    if (!navigator.clipboard?.writeText) {
      urlInput.focus();
      urlInput.select();
      setStatus(
        el('#share-form-status'),
        t(
          'Kunne ikke kopiere automatisk. Kopier lenken manuelt.',
          'Could not copy automatically. Copy the link manually.',
        ),
      );
      return;
    }
    void navigator.clipboard.writeText(url).then(
      () =>
        setStatus(
          el('#share-form-status'),
          t('Lenken er kopiert til utklippstavlen.', 'Link copied to clipboard.'),
          'ok',
        ),
      () => {
        urlInput.focus();
        urlInput.select();
        setStatus(
          el('#share-form-status'),
          t(
            'Kunne ikke kopiere automatisk. Kopier lenken manuelt.',
            'Could not copy automatically. Copy the link manually.',
          ),
        );
      },
    );
  });

  async function downloadPakkseddel(includePrices: boolean): Promise<void> {
    const activeCompany = options.getCompany();
    if (!activeCompany || downloadingPakkseddel) return;
    const statusNode = el('#share-form-status');
    clearStatus(statusNode);
    const kind = shareKindSelect.value as ShareDocumentKind;
    const docId = Number(shareDocSelect.value);
    if (!docId) {
      setStatus(
        statusNode,
        t(
          'Velg et dokument for å laste ned pakkseddel.',
          'Choose a document to download a packing slip.',
        ),
      );
      return;
    }
    downloadingPakkseddel = true;
    downloadPakkseddelBtn.disabled = true;
    downloadPakkseddelPricedBtn.disabled = true;
    try {
      const blob =
        kind === 'faktura'
          ? await fetchInvoicePakkseddelPdf(activeCompany.id, docId, includePrices)
          : await fetchQuotePakkseddelPdf(activeCompany.id, docId, includePrices);
      options.triggerDownload(
        blob,
        sanitizeDownloadFilename(`pakkseddel-${kind}-${docId}.pdf`, 'pakkseddel.pdf'),
      );
    } catch (error: unknown) {
      setStatus(
        statusNode,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned pakkseddel.', 'Could not download packing slip.'),
      );
    } finally {
      downloadingPakkseddel = false;
      downloadPakkseddelBtn.disabled = false;
      downloadPakkseddelPricedBtn.disabled = false;
    }
  }

  downloadPakkseddelBtn.addEventListener('click', () => {
    void downloadPakkseddel(false);
  });

  downloadPakkseddelPricedBtn.addEventListener('click', () => {
    void downloadPakkseddel(true);
  });

  el<HTMLFormElement>('#send-email-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const activeCompany = options.getCompany();
    const kind = shareKindSelect.value as ShareDocumentKind;
    if (!activeCompany || !options.mayWriteForKind(kind) || sendingEmail) return;
    const statusNode = el('#email-send-status');
    clearStatus(statusNode);

    const docId = Number(shareDocSelect.value);
    const recipient = emailRecipientInput.value.trim();
    if (!docId) {
      setStatus(statusNode, t('Velg et dokument å sende.', 'Choose a document to send.'));
      return;
    }
    if (!recipient) {
      setStatus(
        statusNode,
        t('Oppgi mottakerens e-postadresse.', 'Enter the recipient email address.'),
      );
      return;
    }

    sendingEmail = true;
    syncShareWriteButtons();
    void sendDocumentEmail(activeCompany.id, {
      document_kind: kind,
      document_ref_id: docId,
      recipient_email: recipient,
      subject: el<HTMLInputElement>('#email-subject').value.trim() || null,
      message: el<HTMLTextAreaElement>('#email-message').value.trim() || null,
      include_pdf: el<HTMLInputElement>('#email-include-pdf').checked,
      include_share_link: el<HTMLInputElement>('#email-include-link').checked,
    })
      .then(async (res) => {
        if (res.log.status === 'sendt') {
          // Mirror backend auto-fill into the in-memory customer list so switching
          // documents immediately reflects the saved address too.
          const partyId =
            kind === 'faktura'
              ? options.getIssuedInvoices().find((inv) => inv.id === docId)?.party_id ?? null
              : options.getQuotes().find((q) => q.id === docId)?.party_id ?? null;
          if (partyId !== null) {
            const matched = options.getCustomers().find((c) => c.id === partyId);
            if (matched !== undefined && !(matched.email ?? '').trim()) {
              matched.email = res.log.recipient_email;
            }
          }
          el<HTMLFormElement>('#send-email-form').reset();
          lastAutofilledEmail = '';
          prefillRecipientForSelectedDocument();
          await refreshAfterWrite(
            reloadShareLinksAndLogs,
            statusNode,
            t(
              `Dokumentet er sendt til ${res.log.recipient_email}.`,
              `Document sent to ${res.log.recipient_email}.`,
            ),
          );
        } else {
          setStatus(
            statusNode,
            t(
              `Utsending feilet: ${res.log.error_message ?? 'ukjent transportfeil'}.`,
              `Sending failed: ${res.log.error_message ?? 'unknown transport error'}.`,
            ),
          );
          await refreshSafely(reloadShareLinksAndLogs);
        }
      })
      .catch((error: unknown) => {
        setStatus(
          statusNode,
          error instanceof ApiError
            ? error.message
            : t(
                'Kunne ikke sende dokumentet på e-post.',
                'Could not send the document by email.',
              ),
        );
      })
      .finally(() => {
        sendingEmail = false;
        syncShareWriteButtons();
      });
  });

  return {
    populateShareDocumentPicker,
    reloadShareLinksAndLogs,
  };
}
