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
  type DocumentEmailLogItem,
  type EeaEmailStatus,
  type ShareDocumentKind,
  type ShareLink,
} from './api_portal';
import { reportUnexpectedError } from './clienterrors';
import { clearStatus, el, setStatus, show } from './dom';
import { kroner } from './format';
import { t } from './i18n';
import { safePortalLinkUrl } from './links';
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

export function createPortalTabController(options: {
  getCompany: () => Company | null;
  mayWrite: () => boolean;
  getIssuedInvoices: () => readonly Faktura[];
  getQuotes: () => readonly QuoteResponse[];
  getCustomers: () => Party[];
  triggerDownload: (blob: Blob, filename: string) => void;
}): PortalTabController {
  const shareKindSelect = el<HTMLSelectElement>('#share-doc-kind');
  const shareDocSelect = el<HTMLSelectElement>('#share-doc-select');
  const emailRecipientInput = el<HTMLInputElement>('#email-recipient');

  let lastAutofilledEmail = '';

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
          opt.textContent = `${q.quote_number} – ${q.buyer_name} (${kroner(q.gross_total)})`;
          shareDocSelect.append(opt);
        }
      }
    }
    prefillRecipientForSelectedDocument();
  }

  shareKindSelect.addEventListener('change', populateShareDocumentPicker);
  shareDocSelect.addEventListener('change', prefillRecipientForSelectedDocument);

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
    const writable = options.mayWrite();

    for (const link of links) {
      const tr = document.createElement('tr');
      const tdDoc = document.createElement('td');
      const kindLabel =
        link.document_kind === 'faktura' ? t('Faktura', 'Invoice') : t('Tilbud', 'Quote');
      tdDoc.textContent = `${kindLabel} ${link.document_number ?? link.sales_document_id ?? link.quote_id ?? ''}`;

      const tdBuyer = document.createElement('td');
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
        tdDecision.textContent = `${t('Akseptert av', 'Accepted by')} ${link.accepted_by_name}`;
      } else if (link.declined_reason || (link.accepted_by_name && !link.accepted_at)) {
        tdDecision.textContent = `${t('Avslått', 'Declined')}${link.accepted_by_name ? ` ${t('av', 'by')} ${link.accepted_by_name}` : ''}`;
      } else {
        tdDecision.textContent = '–';
      }

      const tdAct = document.createElement('td');
      if (writable && link.is_active) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-ghost btn-small';
        btn.textContent = t('Trekk tilbake', 'Revoke');
        btn.addEventListener('click', () => {
          const activeCompany = options.getCompany();
          if (!activeCompany) return;
          btn.disabled = true;
          void revokeShareLink(activeCompany.id, link.id)
            .then(() => reloadShareLinksAndLogs())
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
      tdKind.textContent = log.document_kind;
      const tdTo = document.createElement('td');
      tdTo.textContent = log.recipient_email;
      const tdSubj = document.createElement('td');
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
    const [eeaStatus, links, logs] = await Promise.all([
      getEeaEmailStatus(activeCompany.id),
      listShareLinks(activeCompany.id),
      listDocumentEmailLogs(activeCompany.id),
    ]);
    renderEeaStatus(eeaStatus);
    renderShareLinks(links);
    renderEmailLogs(logs);
  }

  el('#create-share-link-btn').addEventListener('click', () => {
    const activeCompany = options.getCompany();
    if (!activeCompany || !options.mayWrite()) return;
    const statusNode = el('#share-form-status');
    const btn = el<HTMLButtonElement>('#create-share-link-btn');
    clearStatus(statusNode);

    const kind = shareKindSelect.value as ShareDocumentKind;
    const docId = Number(shareDocSelect.value);
    if (!docId) {
      setStatus(
        statusNode,
        t('Velg et dokument å dele først.', 'Choose a document to share first.'),
      );
      return;
    }
    const expiry = Number(el<HTMLInputElement>('#share-expiry-days').value) || 30;
    btn.disabled = true;
    void createShareLink(activeCompany.id, {
      document_kind: kind,
      sales_document_id: kind === 'faktura' ? docId : null,
      quote_id: kind === 'tilbud' ? docId : null,
      expires_in_days: expiry,
    })
      .then(async (created) => {
        const safeUrl = safePortalLinkUrl(created.portal_url);
        el<HTMLInputElement>('#created-link-url').value = safeUrl ?? '';
        el<HTMLAnchorElement>('#open-link-btn').href = safeUrl ?? '#';
        show(el('#created-link-box'), safeUrl !== null);
        setStatus(statusNode, t('Kundelenken er opprettet.', 'Share link created.'), 'ok');
        await reloadShareLinksAndLogs();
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
        btn.disabled = false;
      });
  });

  el('#copy-link-btn').addEventListener('click', () => {
    const url = el<HTMLInputElement>('#created-link-url').value;
    if (!url || !navigator.clipboard?.writeText) return;
    void navigator.clipboard.writeText(url).then(
      () =>
        setStatus(
          el('#share-form-status'),
          t('Lenken er kopiert til utklippstavlen.', 'Link copied to clipboard.'),
          'ok',
        ),
      () =>
        setStatus(
          el('#share-form-status'),
          t(
            'Kunne ikke kopiere automatisk. Kopier lenken manuelt.',
            'Could not copy automatically. Copy the link manually.',
          ),
        ),
    );
  });

  async function downloadPakkseddel(includePrices: boolean): Promise<void> {
    const activeCompany = options.getCompany();
    if (!activeCompany) return;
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
    try {
      const blob =
        kind === 'faktura'
          ? await fetchInvoicePakkseddelPdf(activeCompany.id, docId, includePrices)
          : await fetchQuotePakkseddelPdf(activeCompany.id, docId, includePrices);
      options.triggerDownload(blob, `pakkseddel-${kind}-${docId}.pdf`);
    } catch (error: unknown) {
      setStatus(
        statusNode,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned pakkseddel.', 'Could not download packing slip.'),
      );
    }
  }

  el('#download-pakkseddel-btn').addEventListener('click', () => {
    void downloadPakkseddel(false);
  });

  el('#download-pakkseddel-priced-btn').addEventListener('click', () => {
    void downloadPakkseddel(true);
  });

  el<HTMLFormElement>('#send-email-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const activeCompany = options.getCompany();
    if (!activeCompany || !options.mayWrite()) return;
    const statusNode = el('#email-send-status');
    const btn = el<HTMLButtonElement>('#send-email-btn');
    clearStatus(statusNode);

    const kind = shareKindSelect.value as ShareDocumentKind;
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

    btn.disabled = true;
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
          setStatus(
            statusNode,
            t(
              `Dokumentet er sendt til ${res.log.recipient_email}.`,
              `Document sent to ${res.log.recipient_email}.`,
            ),
            'ok',
          );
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
        } else {
          setStatus(
            statusNode,
            t(
              `Utsending feilet: ${res.log.error_message ?? 'ukjent transportfeil'}.`,
              `Sending failed: ${res.log.error_message ?? 'unknown transport error'}.`,
            ),
          );
        }
        await reloadShareLinksAndLogs();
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
        btn.disabled = false;
      });
  });

  return {
    populateShareDocumentPicker,
    reloadShareLinksAndLogs,
  };
}
