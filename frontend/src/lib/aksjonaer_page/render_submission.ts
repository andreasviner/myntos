/**
 * RF-1086 submission panel, XML/document safe blob downloads, and filing
 * history renderer for `/aksjonaer/`.
 */

import {
  downloadAksjonaerDocument,
  downloadAksjonaerXml,
  type AksjonaerFiling,
  type AksjonaerYear,
} from '../api';
import { confirmSentence, filingStatusLabel, submissionStep } from '../aksjonaer';
import { el, show } from '../dom';
import { companyFileSlug } from '../format';
import { t } from '../i18n';
import { markNoTranslate, type BlobDownloadManager } from './pii_hygiene';

/** Outcome message & tone for an RF-1086 submission response without overstating unconfirmed status. */
export function rf1086SubmitOutcome(
  filing: Pick<AksjonaerFiling, 'year' | 'status' | 'leveranse_referanse' | 'error'>,
): { message: string; tone: 'ok' | 'error' } {
  if (filing.status === 'bekreftet') {
    const refNb = filing.leveranse_referanse ? ` (referanse ${filing.leveranse_referanse}).` : '.';
    const refEn = filing.leveranse_referanse ? ` (reference ${filing.leveranse_referanse}).` : '.';
    return {
      tone: 'ok',
      message: t(
        `Aksjonærregisteroppgaven for ${filing.year} er bekreftet mottatt av Skatteetaten${refNb}`,
        `The shareholder register return for ${filing.year} has been confirmed received by Skatteetaten${refEn}`,
      ),
    };
  }
  if (filing.status === 'feilet') {
    return {
      tone: 'error',
      message:
        filing.error ??
        t(
          'Innsendingen av aksjonærregisteroppgaven feilet.',
          'Submission of the shareholder register return failed.',
        ),
    };
  }
  const refNb = filing.leveranse_referanse ? ` (referanse ${filing.leveranse_referanse}).` : '.';
  const refEn = filing.leveranse_referanse ? ` (reference ${filing.leveranse_referanse}).` : '.';
  return {
    tone: 'ok',
    message: t(
      `Aksjonærregisteroppgaven for ${filing.year} er sendt til Skatteetaten og venter på bekreftelse${refNb}`,
      `The shareholder register return for ${filing.year} was sent to Skatteetaten and is awaiting confirmation${refEn}`,
    ),
  };
}

function dateTime(value: string): string {
  return new Date(value).toLocaleString('nb-NO', { dateStyle: 'medium', timeStyle: 'short' });
}

export function updateContactSummary(): void {
  const email = el<HTMLInputElement>('#send-email').value.trim();
  const name = el<HTMLInputElement>('#send-name').value.trim();
  const role = el<HTMLInputElement>('#send-role').value.trim();
  const phone = el<HTMLInputElement>('#send-phone').value.trim();
  const parts = [name, email, role, phone].filter(Boolean);
  const summaryEl = el('#send-contact-summary');
  if (parts.length > 0) {
    summaryEl.textContent = `Kontakt til Skatteetaten: ${parts.join(' · ')}`;
    show(summaryEl, true);
  } else {
    show(summaryEl, false);
  }
}

export function updateSendConfirmation(
  view: AksjonaerYear | null,
  sendConfirm: HTMLInputElement,
  sendSubmit: HTMLButtonElement,
  sendInFlight: boolean,
): void {
  if (!view || view.classes.length === 0) return;
  const classSel = el<HTMLSelectElement>('#send-class');
  const chosenId = Number(classSel.value);
  const sc = view.classes.find((c) => c.id === chosenId) ?? view.classes[0];
  if (!sc) return;

  el('#send-confirm-text').textContent = confirmSentence({
    companyName: view.company_name,
    orgnr: view.orgnr ?? '',
    year: view.year,
    shareClassName: `${sc.code} ${sc.name}`,
    shareholderCount: sc.shareholders.length,
  });
  sendSubmit.disabled = sendInFlight || !sendConfirm.checked || sc.blocked;
}

export interface RenderSubmissionDeps {
  companyId: number;
  orgnr: string | null;
  writable: boolean;
  sendInFlight: boolean;
  sendForm: HTMLFormElement;
  sendContactDetails: HTMLDetailsElement;
  sendConfirm: HTMLInputElement;
  sendSubmit: HTMLButtonElement;
  sendStatus: HTMLElement;
  blobDownloader: BlobDownloadManager;
}

function createBlobLink(
  label: string,
  onClick: (trigger: HTMLAnchorElement) => void,
  noTranslate = false,
): HTMLAnchorElement {
  const a = document.createElement('a');
  a.href = '#';
  a.setAttribute('role', 'button');
  a.textContent = label;
  if (noTranslate) markNoTranslate(a);
  a.addEventListener('click', (event) => {
    event.preventDefault();
    onClick(a);
  });
  return a;
}

function renderFilingItem(f: AksjonaerFiling, deps: RenderSubmissionDeps): HTMLLIElement {
  const li = document.createElement('li');
  const head = document.createElement('div');
  head.className = 'filing-head';
  const title = document.createElement('strong');
  title.textContent = `RF-1086 for ${f.year} · Aksjeklasse ${f.share_class_code} (${f.underskjema_count} underskjemaer)`;
  const badge = document.createElement('span');
  badge.className = 'badge';
  badge.textContent = filingStatusLabel(f.status);
  if (f.status === 'feilet') badge.dataset.tone = 'error';
  head.append(title, badge);
  li.append(head);

  const meta = document.createElement('p');
  meta.className = 'filing-meta';
  const bits = [`Sendt ${dateTime(f.submitted_at)}`];
  if (f.leveranse_referanse) bits.push(`Leveransereferanse: ${f.leveranse_referanse}`);
  if (f.forsendelse_id) bits.push(`Forsendelse: ${f.forsendelse_id}`);
  meta.textContent = bits.join(' · ');
  li.append(meta);

  if (f.error) {
    const err = document.createElement('p');
    err.className = 'filing-meta';
    err.textContent = `Feilmelding: ${f.error}`;
    li.append(err);
  }

  if (deps.writable) {
    const slug = companyFileSlug({ id: deps.companyId, orgnr: deps.orgnr });
    const docsWrap = document.createElement('div');
    docsWrap.className = 'filing-docs';
    if (f.documents.length > 0) {
      for (const doc of f.documents) {
        const fallbackFilename = `RF-1086-${slug}-${f.year}-${f.id}.xml`;
        docsWrap.append(
          createBlobLink(
            doc.filename,
            (trigger) =>
              void deps.blobDownloader.download({
                fetchBlob: () =>
                  downloadAksjonaerDocument(deps.companyId, f.id, doc.document_type),
                filename: doc.filename,
                fallbackFilename,
                trigger,
                statusEl: deps.sendStatus,
                fallbackError: t(
                  'Klarte ikke å laste ned dokumentet.',
                  'Could not download the document.',
                ),
              }),
            true,
          ),
        );
      }
    } else {
      const filename = `RF-1086-hovedskjema-${slug}-${f.year}-${f.share_class_code}-${f.id}.xml`;
      docsWrap.append(
        createBlobLink('Hovedskjema (XML)', (trigger) =>
          void deps.blobDownloader.download({
            fetchBlob: () => downloadAksjonaerDocument(deps.companyId, f.id, 'hovedskjema'),
            filename,
            fallbackFilename: `RF-1086-hovedskjema-${f.year}-${f.id}.xml`,
            trigger,
            statusEl: deps.sendStatus,
            fallbackError: t(
              'Klarte ikke å laste ned hovedskjemaet.',
              'Could not download the main form XML.',
            ),
          }),
        ),
      );
    }
    li.append(docsWrap);
  }
  return li;
}

export function renderSubmissionSection(data: AksjonaerYear, deps: RenderSubmissionDeps): void {
  const { writable, sendInFlight, sendForm, sendContactDetails, sendConfirm, sendSubmit } = deps;
  const step = submissionStep(data, writable);
  show(el('#step-read_only'), step === 'read_only');
  show(el('#step-blocked'), step === 'blocked');
  show(el('#step-not_configured'), step === 'not_configured');
  show(el('#step-needs_systembruker'), step === 'needs_systembruker');
  show(sendForm, step === 'ready');

  const pill = el('#send-state-pill');
  const hasConfirmed = data.filings.some((f) => f.status === 'bekreftet');
  if (hasConfirmed) {
    pill.textContent = 'Innsendt';
    pill.dataset.tone = 'ok';
    show(pill, true);
  } else if (step === 'ready') {
    pill.textContent = 'Klar til innsending';
    pill.dataset.tone = 'ok';
    show(pill, true);
  } else if (step === 'blocked') {
    pill.textContent = 'Mangler opplysninger';
    pill.dataset.tone = 'error';
    show(pill, true);
  } else if (step === 'needs_systembruker') {
    pill.textContent = 'Trenger Altinn';
    pill.dataset.tone = 'warn';
    show(pill, true);
  } else {
    show(pill, false);
  }

  if (step === 'ready') {
    const classSel = el<HTMLSelectElement>('#send-class');
    const prevClassId = classSel.value;
    classSel.replaceChildren(
      ...data.classes.map((sc) => {
        const opt = document.createElement('option');
        opt.value = String(sc.id);
        opt.textContent = `${sc.code} ${sc.name} (${sc.shareholders.length} aksjonærer)`;
        return opt;
      }),
    );
    if (prevClassId && data.classes.some((c) => String(c.id) === prevClassId)) {
      classSel.value = prevClassId;
    }
    show(el('#send-class-wrap'), data.classes.length > 1);

    const emailInp = el<HTMLInputElement>('#send-email');
    if (!emailInp.value && data.contact_email_default) emailInp.value = data.contact_email_default;
    const nameInp = el<HTMLInputElement>('#send-name');
    if (!nameInp.value && data.contact_name_default) nameInp.value = data.contact_name_default;
    const roleInp = el<HTMLInputElement>('#send-role');
    if (!roleInp.value && data.contact_role_default) roleInp.value = data.contact_role_default;
    const phoneInp = el<HTMLInputElement>('#send-phone');
    if (!phoneInp.value && data.contact_phone_default) phoneInp.value = data.contact_phone_default;

    sendContactDetails.open = !emailInp.value.trim();
    updateContactSummary();
    if (!sendInFlight) sendConfirm.checked = false;
    updateSendConfirmation(data, sendConfirm, sendSubmit, sendInFlight);
  }

  // Samlet XML-nedlasting via sikker requestBlob (håndhever selskapsvegg og MIME-sikkerhet).
  const xmlFold = el<HTMLDetailsElement>('#xml-downloads-details');
  const xmlList = el('#xml-downloads-list');
  if (writable && data.classes.length > 0) {
    const slug = companyFileSlug({ id: deps.companyId, orgnr: deps.orgnr });
    const links: HTMLAnchorElement[] = [];
    for (const sc of data.classes) {
      const hovedLabel =
        data.classes.length > 1
          ? `Hovedskjema ${sc.code} (XML)`
          : 'Last ned hovedskjema (RF-1086 XML)';
      const hovedFilename = `RF-1086-hovedskjema-${slug}-${data.year}-${sc.code}.xml`;
      links.push(
        createBlobLink(hovedLabel, (trigger) =>
          void deps.blobDownloader.download({
            fetchBlob: () => downloadAksjonaerXml(deps.companyId, data.year, sc.code, 'hovedskjema'),
            filename: hovedFilename,
            fallbackFilename: `RF-1086-hovedskjema-${data.year}.xml`,
            trigger,
            statusEl: deps.sendStatus,
            fallbackError: t(
              'Klarte ikke å laste ned hovedskjema (XML).',
              'Could not download the main form XML.',
            ),
          }),
        ),
      );
      for (const h of sc.shareholders) {
        const underFilename = `RF-1086-U-${slug}-${data.year}-${sc.code}-${h.shareholder_id}.xml`;
        const link = createBlobLink('', (trigger) =>
          void deps.blobDownloader.download({
            fetchBlob: () =>
              downloadAksjonaerXml(
                deps.companyId,
                data.year,
                sc.code,
                'underskjema',
                h.shareholder_id,
              ),
            filename: underFilename,
            fallbackFilename: `RF-1086-U-${data.year}-${h.shareholder_id}.xml`,
            trigger,
            statusEl: deps.sendStatus,
            fallbackError: t(
              'Klarte ikke å laste ned underskjema (XML).',
              'Could not download the shareholder form XML.',
            ),
          }),
        );
        const prefix = document.createElement('span');
        prefix.textContent = t('Underskjema: ', 'Shareholder form: ');
        const nameSpan = document.createElement('span');
        nameSpan.textContent =
          data.classes.length > 1 ? `${h.name} (${sc.code})` : h.name;
        markNoTranslate(nameSpan);
        link.replaceChildren(prefix, nameSpan);
        links.push(link);
      }
    }
    xmlList.replaceChildren(...links);
    show(xmlFold, true);
  } else {
    show(xmlFold, false);
  }

  const latestList = el('#filings');
  const olderFold = el<HTMLDetailsElement>('#older-filings-fold');
  const olderList = el('#older-filings');
  if (data.filings.length > 0) {
    latestList.replaceChildren(renderFilingItem(data.filings[0], deps));
    const older = data.filings.slice(1);
    if (older.length > 0) {
      olderList.replaceChildren(...older.map((f) => renderFilingItem(f, deps)));
      el('#older-filings-summary').textContent = `Tidligere innsendinger (${older.length})`;
      show(olderFold, true);
    } else {
      show(olderFold, false);
    }
    show(el('#history'), true);
  } else {
    show(el('#history'), false);
  }
}
