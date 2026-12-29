/**
 * Pure data preparation, exact BigInt øre selection math, and receipt rendering
 * for the two-stage Batch Invoice Issue & Send `<dialog>`.
 */

import { formatOreBigInt } from '../amount';
import {
  ApiError,
  getFaktura,
  getPeppolRecipient,
  WrongCompanyError,
  type Company,
  type EhfSending,
  type Faktura,
} from '../api';
import { createDownloadButton, downloadFakturaPdf } from '../faktura/downloads';
import { loadInlineInvoiceEnv } from '../faktura/inline_invoice_payload';
import { formatMoney } from '../faktura/labels';
import { t } from '../i18n';
import { delivery, type Delivery } from '../peppol';
import { isTestCompany } from '../session';
import { parseCanonicalDecimalToOreBigInt } from './proposal_math';

export interface BatchIssueDraftRef {
  draftId: number;
  fallbackBuyerName?: string;
  fallbackGrossTotal?: string | null;
  fallbackCurrency?: string;
}

export interface BatchIssuePreparedItem {
  draftId: number;
  draft: Faktura | null;
  delivery: Delivery;
  ready: boolean;
  alreadyIssued: boolean;
  blockingReasons: string[];
  loadError: string | null;
  buyerName: string;
  buyerOrgnr: string | null;
  dueDate: string | null;
  grossTotal: string;
  currencyCode: string;
}

export interface BatchIssueItemResult {
  draftId: number;
  ok: boolean;
  issued: Faktura | null;
  delivery: Delivery;
  sending: EhfSending | null;
  sentEhf: boolean;
  sendError: string | null;
  issueError: string | null;
}

export interface BatchSelectionSummary {
  selectedCount: number;
  totalCount: number;
  selectedEhfCount: number;
  totalFormatted: string | null;
}

/** Exact BigInt øre sum & selection counts across checked ready invoices. */
export function computeSelectedBatchSummary(
  items: readonly BatchIssuePreparedItem[],
  selectedIds: ReadonlySet<number>,
): BatchSelectionSummary {
  const byCurrency = new Map<string, bigint>();
  let selectedCount = 0;
  let selectedEhfCount = 0;

  for (const item of items) {
    if (!item.ready || !selectedIds.has(item.draftId)) continue;
    selectedCount += 1;
    if (item.delivery === 'ehf') selectedEhfCount += 1;
    const ore = parseCanonicalDecimalToOreBigInt(item.grossTotal);
    if (ore !== null) {
      const code = (item.currencyCode || 'NOK').toUpperCase();
      byCurrency.set(code, (byCurrency.get(code) ?? 0n) + ore);
    }
  }

  const totalFormatted =
    byCurrency.size > 0
      ? [...byCurrency.entries()]
          .map(([code, sumOre]) => formatMoney(formatOreBigInt(sumOre), code))
          .join(' + ')
      : null;

  return {
    selectedCount,
    totalCount: items.length,
    selectedEhfCount,
    totalFormatted,
  };
}

/**
 * Fetch live draft compliance and Peppol/EHF capability for every saved draft
 * in the batch before showing the confirmation checklist.
 */
export async function prepareBatchInvoiceItems(
  company: Company,
  drafts: readonly BatchIssueDraftRef[],
): Promise<BatchIssuePreparedItem[]> {
  // Deduplicate by draftId (preserving order) and ignore non-positive IDs so a
  // caller can never trigger double-issuing of the same invoice draft.
  const seenIds = new Set<number>();
  const uniqueDrafts: BatchIssueDraftRef[] = [];
  for (const ref of drafts) {
    if (!Number.isSafeInteger(ref.draftId) || ref.draftId < 1 || seenIds.has(ref.draftId)) continue;
    seenIds.add(ref.draftId);
    uniqueDrafts.push(ref);
  }

  const isTest = isTestCompany(company);
  const [env, settledDrafts] = await Promise.all([
    loadInlineInvoiceEnv(company.id, { force: true }).catch((err: unknown) => {
      if (err instanceof WrongCompanyError) throw err;
      return null;
    }),
    Promise.allSettled(uniqueDrafts.map((ref) => getFaktura(company.id, ref.draftId))),
  ]);

  for (const outcome of settledDrafts) {
    if (outcome.status === 'rejected' && outcome.reason instanceof WrongCompanyError) {
      throw outcome.reason;
    }
  }

  const peppolStanding = env?.peppol ?? null;
  const orgnrsToCheck = new Set<string>();
  settledDrafts.forEach((outcome) => {
    if (outcome.status !== 'fulfilled') return;
    const doc = outcome.value;
    if (doc.status !== 'utkast' || isTest || peppolStanding?.can_send !== true) return;
    const hasBlocking = (doc.violations ?? []).some((v) => v.severity === 'blokkerende');
    if (!hasBlocking && doc.buyer_orgnr) {
      orgnrsToCheck.add(doc.buyer_orgnr);
    }
  });

  const peppolMap = new Map<string, boolean | null>();
  if (orgnrsToCheck.size > 0) {
    const orgList = [...orgnrsToCheck];
    const lookups = await Promise.allSettled(
      orgList.map((orgnr) => getPeppolRecipient(company.id, orgnr)),
    );
    for (const res of lookups) {
      if (res.status === 'rejected' && res.reason instanceof WrongCompanyError) {
        throw res.reason;
      }
    }
    orgList.forEach((orgnr, idx) => {
      const res = lookups[idx];
      peppolMap.set(orgnr, res?.status === 'fulfilled' ? res.value.can_receive : null);
    });
  }

  return uniqueDrafts.map((ref, idx) => {
    const outcome = settledDrafts[idx];
    if (outcome === undefined || outcome.status === 'rejected') {
      const reason =
        outcome?.status === 'rejected' && outcome.reason instanceof ApiError
          ? outcome.reason.message
          : t('Fikk ikke hentet fakturautkastet.', 'Could not load the invoice draft.');
      return {
        draftId: ref.draftId,
        draft: null,
        delivery: 'pdf',
        ready: false,
        alreadyIssued: false,
        blockingReasons: [reason],
        loadError: reason,
        buyerName:
          ref.fallbackBuyerName?.trim() || t(`Utkast #${ref.draftId}`, `Draft #${ref.draftId}`),
        buyerOrgnr: null,
        dueDate: null,
        grossTotal: ref.fallbackGrossTotal ?? '0.00',
        currencyCode: ref.fallbackCurrency ?? 'NOK',
      };
    }

    const doc = outcome.value;
    const alreadyIssued = doc.status === 'utstedt';
    const blockingViolations = (doc.violations ?? []).filter((v) => v.severity === 'blokkerende');
    const receives = doc.buyer_orgnr ? (peppolMap.get(doc.buyer_orgnr) ?? null) : null;
    const how: Delivery = isTest ? 'pdf' : delivery(doc, peppolStanding, receives);
    const blockingReasons: string[] = [];

    if (alreadyIssued) {
      blockingReasons.push(
        doc.document_number
          ? t(
              `Allerede utstedt (faktura ${doc.document_number})`,
              `Already issued (invoice ${doc.document_number})`,
            )
          : t('Allerede utstedt', 'Already issued'),
      );
    } else if (doc.status !== 'utkast') {
      blockingReasons.push(
        t('Dokumentet er ikke lenger et utkast.', 'The document is no longer a draft.'),
      );
    } else {
      for (const v of blockingViolations) {
        blockingReasons.push(v.message);
      }
      if (!isTest && how === 'not-registered') {
        blockingReasons.push(
          t(
            'Aktiver e-faktura (EHF) for selskapet før utstedelse til bedrift.',
            'Activate e-invoicing (EHF) for the company before issuing to a business.',
          ),
        );
      }
    }

    return {
      draftId: doc.id,
      draft: doc,
      delivery: how,
      ready: doc.status === 'utkast' && blockingReasons.length === 0,
      alreadyIssued,
      blockingReasons,
      loadError: null,
      buyerName: doc.buyer_name.trim() || t('Uten kjøper', 'No buyer'),
      buyerOrgnr: doc.buyer_orgnr,
      dueDate: doc.due_date,
      grossTotal: doc.gross_total,
      currencyCode: doc.currency_code || 'NOK',
    };
  });
}

export function deliveryTagInfo(
  item: BatchIssuePreparedItem,
  isTest: boolean,
): { text: string; kind: 'ehf' | 'pdf' | 'test' | 'blocked' | 'issued' } {
  if (item.alreadyIssued) {
    return { text: t('Allerede utstedt', 'Already issued'), kind: 'issued' };
  }
  if (!item.ready) {
    return { text: t('Må rettes først', 'Needs fix first'), kind: 'blocked' };
  }
  if (isTest) {
    return { text: t('Test-PDF', 'Test PDF'), kind: 'test' };
  }
  if (item.delivery === 'ehf') {
    return { text: t('Elektronisk (EHF)', 'Electronic (EHF)'), kind: 'ehf' };
  }
  return { text: t('PDF (sendes selv)', 'PDF (send yourself)'), kind: 'pdf' };
}

/** Render the in-place receipt panel listing every processed invoice. */
export function renderBatchIssueReceiptContent(
  company: Company,
  items: readonly BatchIssuePreparedItem[],
  results: readonly BatchIssueItemResult[],
  onDone: () => void,
): HTMLElement {
  const isTest = isTestCompany(company);
  const itemById = new Map(items.map((item) => [item.draftId, item]));
  const okCount = results.filter((r) => r.ok).length;
  const failCount = results.length - okCount;

  const wrap = document.createElement('div');
  wrap.className = 'batch-issue-receipt';
  wrap.dataset.role = 'batch-issue-receipt';

  const body = document.createElement('div');
  body.className = 'batch-issue-dialog__body';

  const lead = document.createElement('p');
  lead.className = 'batch-issue-receipt__lead';
  lead.textContent =
    failCount === 0
      ? t(
          `${okCount} av ${results.length} fakturaer er utstedt og bokført.`,
          `${okCount} of ${results.length} invoices have been issued and posted.`,
        )
      : t(
          `${okCount} av ${results.length} fakturaer ble utstedt. ${failCount} feilet og ble liggende som utkast.`,
          `${okCount} of ${results.length} invoices were issued. ${failCount} failed and remained as drafts.`,
        );

  const ul = document.createElement('ul');
  ul.className = 'batch-issue-receipt__list';

  for (const res of results) {
    const src = itemById.get(res.draftId);
    const li = document.createElement('li');
    li.className = 'batch-issue-receipt__row';
    li.dataset.ok = String(res.ok);

    const top = document.createElement('div');
    top.className = 'batch-issue-item__top';

    const title = document.createElement('span');
    title.className = 'batch-issue-item__buyer';
    title.setAttribute('data-no-translate', '');
    const buyer =
      res.issued?.buyer_name ||
      src?.buyerName ||
      t(`Utkast #${res.draftId}`, `Draft #${res.draftId}`);
    const docNo = res.issued?.document_number;
    title.textContent = docNo ? `${buyer} · ${docNo}` : buyer;

    const amount = document.createElement('span');
    amount.className = 'batch-issue-item__amount';
    amount.textContent = formatMoney(
      res.issued?.gross_total ?? src?.grossTotal ?? '0.00',
      res.issued?.currency_code ?? src?.currencyCode ?? 'NOK',
    );
    top.append(title, amount);

    const status = document.createElement('p');
    status.className = 'batch-issue-receipt__status';
    if (!res.ok) {
      status.dataset.tone = 'error';
      status.textContent = res.issueError ?? t('Kunne ikke utstedes.', 'Could not be issued.');
    } else if (res.sendError !== null) {
      status.dataset.tone = 'warn';
      status.textContent = t(
        `Utstedt, men EHF-sending feilet: ${res.sendError}`,
        `Issued, but EHF sending failed: ${res.sendError}`,
      );
    } else if (res.sentEhf) {
      status.dataset.tone = 'ok';
      status.textContent = t('Utstedt og sendt', 'Issued and sent');
    } else if (isTest) {
      status.dataset.tone = 'ok';
      status.textContent = t('Utstedt (testfaktura)', 'Issued (test invoice)');
    } else {
      status.dataset.tone = 'ok';
      status.textContent = t('Utstedt (PDF)', 'Issued (PDF)');
    }

    li.append(top, status);

    if (res.ok && res.issued !== null) {
      const issuedDoc = res.issued;
      const links = document.createElement('div');
      links.className = 'batch-issue-receipt__links';

      const openLink = document.createElement('a');
      openLink.className = 'btn-link';
      openLink.href = `/faktura/#faktura-${issuedDoc.id}`;
      openLink.textContent = t('Åpne i Faktura', 'Open in Invoices');

      const downloadErr = document.createElement('p');
      downloadErr.className = 'batch-issue-receipt__status';
      downloadErr.dataset.tone = 'error';
      downloadErr.dataset.role = 'batch-receipt-download-error';
      downloadErr.hidden = true;

      const pdfBtn = createDownloadButton(
        t('Last ned PDF', 'Download PDF'),
        'btn-link',
        (btn) => downloadFakturaPdf(company.id, issuedDoc, btn, downloadErr),
      );
      pdfBtn.dataset.role = 'batch-receipt-download-pdf';

      links.append(openLink, pdfBtn);
      li.append(links, downloadErr);
    }

    ul.append(li);
  }

  body.append(lead, ul);

  const footer = document.createElement('footer');
  footer.className = 'batch-issue-dialog__footer';
  const doneBtn = document.createElement('button');
  doneBtn.type = 'button';
  doneBtn.className = 'btn btn-primary';
  doneBtn.dataset.role = 'batch-issue-done';
  doneBtn.textContent = t('Ferdig', 'Done');
  doneBtn.addEventListener('click', onDone);
  footer.append(doneBtn);

  wrap.append(body, footer);
  return wrap;
}
