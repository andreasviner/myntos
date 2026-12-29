/**
 * Focused DOM rendering helpers extracted from `/innkommende/` (Mottatt).
 *
 * Keeps `innkommende.astro` modular while isolating pure presentation of:
 * - EHF detail sheet (meta, lines, allowances, attachments)
 * - Email sender security & approval callout
 * - Duplicate warning banner inside email detail view
 * - Proactive unknown-sender burst banner (`spam_sender_clusters`)
 * - Temporary bulk-import capacity controls inside email settings
 */

import {
  incomingEhfAttachmentUrl,
  type InboundEmailSettings,
  type IncomingEhfDetail,
  type IncomingMailDetail,
  type KiLevel,
  type MailDocumentStatus,
  type PeppolStanding,
  type SenderTrust,
} from './api';
import { el, show } from './dom';
import { formatDecimalDisplay, formatDecimalInput, isoDate, kontonummer, kroner } from './format';
import { t, translateText } from './i18n';
import {
  authResultBadge,
  duplicateReasonLabel,
  extractSenderDomainRule,
  formatByteSize,
  isBulkImportActive,
  isSenderApproved,
  trustBadge,
} from './mottak';
import {
  ACTIVATE_BOTH_LABEL,
  ACTIVATE_SEND_ONLY_LABEL,
  CONFIRM_AND_ENABLE_RECEIVING_LABEL,
  ENABLE_RECEIVING_LABEL,
  externalReceivingConflictHint,
  needsReceivingNudge,
  type ExternalReceivingState,
} from './peppol';
import { unitLabelForCode } from './produkter';
import { isSandboxOrgnr } from './session';

const PUBLIC_WEBMAIL_DOMAINS = new Set([
  '@gmail.com',
  '@googlemail.com',
  '@outlook.com',
  '@hotmail.com',
  '@hotmail.no',
  '@live.com',
  '@live.no',
  '@icloud.com',
  '@me.com',
  '@yahoo.com',
  '@yahoo.no',
  '@proton.me',
  '@protonmail.com',
  '@online.no',
]);

export function formatMoney(amount: string, currency: string): string {
  if (currency === 'NOK') return kroner(amount);
  return `${formatDecimalInput(amount, { group: true, minFractionDigitsIfNonInteger: 2 })} ${currency}`;
}

function formatDateTimeLocal(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return isoDate(iso.slice(0, 10));
  const localYmd = `${parsed.getFullYear()}-${String(parsed.getMonth() + 1).padStart(2, '0')}-${String(parsed.getDate()).padStart(2, '0')}`;
  const datePart = isoDate(localYmd);
  const hh = String(parsed.getHours()).padStart(2, '0');
  const mm = String(parsed.getMinutes()).padStart(2, '0');
  return t(`${datePart} kl. ${hh}:${mm}`, `${datePart} at ${hh}:${mm}`);
}

export function updateDetailTopbar(
  source: 'ehf' | 'epost' | 'opplasting',
  status: MailDocumentStatus,
  title: string,
  subtitle: string,
  statusLabel: string,
): void {
  const sourceBadge = el('#fs-source-badge');
  sourceBadge.dataset.source = source;
  sourceBadge.textContent =
    source === 'ehf'
      ? 'EHF'
      : source === 'opplasting'
        ? t('Opplastet', 'Uploaded')
        : t('E-post', 'Email');

  const statusBadge = el('#fs-status-badge');
  statusBadge.dataset.status = status;
  statusBadge.textContent = translateText(statusLabel);
  show(statusBadge, true);

  el('#fs-title').textContent = title;
  el('#fs-subtitle').textContent = subtitle;
}

export function renderSupplierSelectOptions(
  select: HTMLSelectElement,
  suppliers: ReadonlyArray<{ id: number; name: string; orgnr: string | null }>,
  formatOrgnr: (raw: string) => string,
  selectedId?: number,
): void {
  const wanted = selectedId !== undefined ? String(selectedId) : select.value;
  select.replaceChildren();
  const none = document.createElement('option');
  none.value = '';
  none.textContent = t('Ingen leverandør valgt', 'No supplier selected');
  select.append(none);
  for (const party of suppliers) {
    const option = document.createElement('option');
    option.value = String(party.id);
    option.textContent = party.orgnr ? `${party.name} (${formatOrgnr(party.orgnr)})` : party.name;
    select.append(option);
  }
  if (wanted && suppliers.some((p) => String(p.id) === wanted)) {
    select.value = wanted;
  }
}

/** Populate the left-hand EHF document sheet (metadata, lines, charges, and attachments). */
export function renderEhfDocumentSheet(companyId: number, doc: IncomingEhfDetail): void {
  const meta = el<HTMLDListElement>('#detail-meta');
  meta.replaceChildren();
  const addMeta = (label: string, value: string): void => {
    const wrap = document.createElement('div');
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    wrap.append(dt, dd);
    meta.append(wrap);
  };
  addMeta(t('Fakturadato', 'Invoice date'), doc.issue_date ? isoDate(doc.issue_date) : '–');
  addMeta(t('Forfallsdato', 'Due date'), doc.due_date ? isoDate(doc.due_date) : '–');
  if (doc.delivery_date) addMeta(t('Leveringsdato', 'Delivery date'), isoDate(doc.delivery_date));
  addMeta(t('Fakturanummer', 'Invoice number'), doc.invoice_number);
  if (doc.credited_invoice_number) {
    addMeta(t('Krediterer faktura', 'Credits invoice'), doc.credited_invoice_number);
  }
  if (doc.payment_reference) addMeta('KID', doc.payment_reference);
  if (doc.seller_bank_account) {
    addMeta(t('Kontonummer', 'Account number'), kontonummer(doc.seller_bank_account));
  }
  if (doc.buyer_reference) addMeta(t('Deres referanse', 'Your reference'), doc.buyer_reference);
  if (doc.order_reference) addMeta(t('Ordrenummer', 'Order number'), doc.order_reference);

  const linesBody = el<HTMLTableSectionElement>('#detail-lines');
  linesBody.replaceChildren();
  const allowances = doc.allowances_charges ?? [];
  show(el('#detail-lines-wrap'), doc.lines.length > 0 || allowances.length > 0);
  for (const line of doc.lines) {
    const tr = document.createElement('tr');
    const d = document.createElement('td');
    d.textContent = line.description;
    const q = document.createElement('td');
    q.className = 'num';
    const unitText = unitLabelForCode(line.unit_code);
    const qtyText = formatDecimalDisplay(line.quantity);
    q.textContent = unitText
      ? `${qtyText} ${translateText(unitText)}`
      : qtyText;
    const v = document.createElement('td');
    v.className = 'num';
    v.textContent =
      line.vat_percent !== null ? `${formatDecimalDisplay(line.vat_percent)} %` : '–';
    const a = document.createElement('td');
    a.className = 'num';
    a.textContent = formatMoney(line.net_amount, doc.currency);
    tr.append(d, q, v, a);
    linesBody.append(tr);
  }
  for (const ac of allowances) {
    const tr = document.createElement('tr');
    const d = document.createElement('td');
    const prefix = ac.is_charge ? t('Tillegg', 'Charge') : t('Rabatt', 'Discount');
    d.textContent = ac.reason ? `${prefix}: ${ac.reason}` : prefix;
    const q = document.createElement('td');
    q.className = 'num';
    q.textContent = '–';
    const v = document.createElement('td');
    v.className = 'num';
    v.textContent = ac.vat_percent !== null ? `${formatDecimalDisplay(ac.vat_percent)} %` : '–';
    const a = document.createElement('td');
    a.className = 'num';
    const signed = ac.is_charge ? ac.amount : `-${ac.amount.replace(/^-/, '')}`;
    a.textContent = formatMoney(signed, doc.currency);
    tr.append(d, q, v, a);
    linesBody.append(tr);
  }

  const noteEl = el('#detail-note');
  noteEl.textContent = doc.note ?? '';
  show(noteEl, Boolean(doc.note));

  const attList = el<HTMLUListElement>('#detail-attachments');
  attList.replaceChildren();
  const ehfAttachments = doc.attachments ?? [];
  show(el('#detail-attachments-wrap'), ehfAttachments.length > 0);
  for (const att of ehfAttachments) {
    const li = document.createElement('li');
    const info = document.createElement('div');
    info.className = 'ehf-att-info';
    const head = document.createElement('div');
    head.className = 'ehf-att-head';
    const nameEl = document.createElement('strong');
    nameEl.textContent = att.filename;
    head.append(nameEl);
    if (att.is_invoice_pdf) {
      const pdfBadge = document.createElement('span');
      pdfBadge.className = 'badge';
      pdfBadge.textContent = t('Faktura-PDF', 'Invoice PDF');
      head.append(pdfBadge);
    }
    const metaEl = document.createElement('span');
    metaEl.className = 'ehf-att-meta';
    const metaParts = [formatByteSize(att.size_bytes)];
    if (att.description) metaParts.push(att.description);
    metaEl.textContent = metaParts.join(' · ');
    info.append(head, metaEl);

    const dlLink = document.createElement('a');
    dlLink.className = 'btn btn-ghost btn-small';
    dlLink.href = incomingEhfAttachmentUrl(companyId, doc.id, att.index);
    dlLink.target = '_blank';
    dlLink.rel = 'noopener noreferrer';
    dlLink.textContent = t('Last ned', 'Download');
    li.append(info, dlLink);
    attList.append(li);
  }
}

function plainSenderSummary(trust: SenderTrust): string {
  switch (trust) {
    case 'egen_opplasting':
      return t('Lastet opp direkte i Myntos.', 'Uploaded directly in Myntos.');
    case 'egen_bruker':
      return t(
        'Bekreftet: sendt fra din egen brukerkonto.',
        'Verified: sent from your own user account.',
      );
    case 'godkjent':
      return t(
        'Bekreftet: sendt fra en godkjent avsender.',
        'Verified: sent from an approved sender.',
      );
    case 'ukjent':
      return t(
        'Ukjent avsender. Sjekk at beløp og kontonummer stemmer før du betaler.',
        'Unknown sender. Verify the amount and bank account number before paying.',
      );
    case 'advarsel':
      return t(
        'Avsenderkontrollen fant avvik. Kontroller innhold og kontonummer nøye før du betaler.',
        'Sender checks found an issue. Verify the document and bank account carefully before paying.',
      );
  }
}

export function kiLevelLabel(level: KiLevel | string | null | undefined): string {
  switch (level) {
    case 'medium':
      return 'Medium';
    case 'thinking':
      return 'Smart';
    case 'ultra':
      return 'Ultra';
    default:
      return 'Lite';
  }
}

/** Populate the compact top sender bar, collapsed technical details, and approve-sender callout. */
export function renderMailSecurityPanel(
  doc: IncomingMailDetail,
  emailSettings: InboundEmailSettings | null,
  mayManage: boolean,
): { isUpload: boolean; alreadyApproved: boolean } {
  const isUpload = doc.source_kind === 'opplasting';
  const trust = trustBadge(doc.sender_trust);
  const secBox = el('#mail-security-box');
  secBox.dataset.tone = trust.tone;
  const badgeEl = el('#mail-trust-badge');
  badgeEl.textContent = translateText(trust.label);
  badgeEl.dataset.tone = trust.tone;

  const primaryEl = el('#mail-sender-primary');
  primaryEl.replaceChildren();
  const displayName = doc.sender_name?.trim() || doc.sender_email;
  const nameSpan = document.createElement('span');
  nameSpan.className = 'sender-name';
  nameSpan.textContent = displayName;
  nameSpan.title = doc.sender_email;
  primaryEl.append(nameSpan);

  const dateEl = el('#mail-meta-date');
  const dateIso = (doc.sent_at ?? doc.received_at).slice(0, 10);
  dateEl.textContent = isoDate(dateIso);

  const summaryEl = el('#mail-sender-summary');
  const needsSummary = doc.sender_trust === 'ukjent' || doc.sender_trust === 'advarsel';
  summaryEl.textContent = needsSummary ? plainSenderSummary(doc.sender_trust) : '';
  show(summaryEl, needsSummary);

  const techDetails = el<HTMLDetailsElement>('#mail-tech-details');
  techDetails.open = false;
  const secMeta = el<HTMLDListElement>('#mail-security-meta');
  secMeta.replaceChildren();
  const addSec = (label: string, value: string, mono = false): void => {
    const wrap = document.createElement('div');
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    if (mono) dd.className = 'tech-mono';
    dd.textContent = value;
    wrap.append(dt, dd);
    secMeta.append(wrap);
  };
  const authRow = el('#mail-auth-row');
  authRow.replaceChildren();
  if (isUpload) {
    show(techDetails, false);
  } else {
    addSec(t('Avsenderadresse', 'Sender address'), doc.sender_email);
    if (doc.sent_at) {
      addSec(t('Sendt', 'Sent'), formatDateTimeLocal(doc.sent_at));
    }
    addSec(t('Mottatt', 'Received'), formatDateTimeLocal(doc.received_at));
    addSec(t('Mottatt på', 'Received at'), doc.recipient_address);
    if (
      doc.envelope_from &&
      doc.envelope_from.trim().toLowerCase() !== doc.sender_email.trim().toLowerCase()
    ) {
      addSec(t('Teknisk avsender (SMTP)', 'Technical sender (SMTP)'), doc.envelope_from);
    }
    if (doc.reply_to) addSec(t('Svaradresse (Reply-To)', 'Reply-To address'), doc.reply_to);
    if (doc.raw_eml_sha256) {
      addSec(t('SHA-256 original (.eml)', 'SHA-256 original (.eml)'), doc.raw_eml_sha256, true);
    }

    const checks: [string, string | null][] = [
      ['SPF', doc.spf_result],
      ['DKIM', doc.dkim_result],
      ['DMARC', doc.dmarc_result],
    ];
    for (const [label, value] of checks) {
      const info = authResultBadge(value);
      const pill = document.createElement('span');
      pill.className = 'badge';
      pill.dataset.tone = info.tone;
      pill.textContent = `${label}: ${translateText(info.label)}`;
      authRow.append(pill);
    }
    show(techDetails, true);
  }

  const warningsEl = el<HTMLUListElement>('#mail-warnings');
  warningsEl.replaceChildren();
  for (const warning of doc.security_warnings) {
    const li = document.createElement('li');
    li.textContent = translateText(warning);
    warningsEl.append(li);
  }
  show(warningsEl, doc.security_warnings.length > 0);

  const alreadyApproved =
    doc.sender_trust === 'egen_bruker' ||
    doc.sender_trust === 'godkjent' ||
    isSenderApproved(doc.sender_email, emailSettings);
  const domainRule = extractSenderDomainRule(doc.sender_email);
  const domainAlreadyApproved =
    domainRule !== null &&
    emailSettings !== null &&
    emailSettings.allowed_senders.some((entry) => entry.trim().toLowerCase() === domainRule);
  const showApprove = !isUpload && mayManage && !alreadyApproved;
  show(el('#mail-approve-row'), showApprove);
  if (showApprove) {
    const isSpam = doc.status === 'spam';
    el('#mail-approve-title').textContent = isSpam
      ? t('Kjenner du igjen avsenderen?', 'Do you recognize this sender?')
      : t('Bekreft avsender for fremtiden', 'Confirm sender for the future');
    el('#mail-approve-copy').textContent = isSpam
      ? t(
          'Godkjenn adressen for å flytte denne e-posten til Innboks og slippe fremtidige kvitteringer rett inn.',
          'Approve this address to move this email to Inbox and let future receipts arrive directly.',
        )
      : t(
          'Avsenderen er ikke godkjent ennå. Godkjenn adressen hvis dette er en ekte leverandør eller egen e-post.',
          'This sender is not approved yet. Approve the address if this is a real supplier or your own email.',
        );
    const approveSenderBtn = el<HTMLButtonElement>('#approve-sender-btn');
    approveSenderBtn.classList.toggle('btn-primary', isSpam);
    approveSenderBtn.classList.toggle('btn-soft', !isSpam);
    approveSenderBtn.textContent = isSpam
      ? t(
          `Godkjenn ${doc.sender_email} og flytt til Innboks`,
          `Approve ${doc.sender_email} and move to Inbox`,
        )
      : t(
          `Godkjenn ${doc.sender_email} for fremtiden`,
          `Approve ${doc.sender_email} for the future`,
        );
    const domainBtn = el<HTMLButtonElement>('#approve-domain-btn');
    if (domainRule !== null && !domainAlreadyApproved && !PUBLIC_WEBMAIL_DOMAINS.has(domainRule)) {
      domainBtn.textContent = t(`Godkjenn hele ${domainRule}`, `Approve entire ${domainRule}`);
      show(domainBtn, true);
    } else {
      show(domainBtn, false);
    }
  }

  return { isUpload, alreadyApproved };
}

/** Populate the possible-duplicate banner inside email detail view. */
export function renderDuplicateBanner(doc: IncomingMailDetail, mayWrite: boolean): void {
  const banner = el('#mail-duplicate-banner');
  const reason = doc.possible_duplicate_reason ?? null;
  if (reason === null) {
    show(banner, false);
    return;
  }
  const textEl = el('#mail-duplicate-text');
  textEl.textContent = translateText(duplicateReasonLabel(reason));

  const openMailBtn = el<HTMLButtonElement>('#mail-duplicate-open-mail-btn');
  const hasMail = doc.possible_duplicate_of_mail_id != null;
  openMailBtn.dataset.mailId = hasMail ? String(doc.possible_duplicate_of_mail_id) : '';
  show(openMailBtn, hasMail);

  const voucherLink = el<HTMLAnchorElement>('#mail-duplicate-voucher-link');
  show(voucherLink, doc.possible_duplicate_of_voucher_id != null);

  const dismissDupBtn = el<HTMLButtonElement>('#mail-duplicate-dismiss-btn');
  show(dismissDupBtn, doc.status === 'ny' && mayWrite);

  show(banner, true);
}

/** Render the bulk-import capacity controls inside `#mail-settings-panel`. */
export function renderBulkImportControls(emailSettings: InboundEmailSettings): void {
  const hourly = emailSettings.hourly_limit ?? 500;
  const active = isBulkImportActive(emailSettings.bulk_import_until);
  el('#bulk-import-info').textContent = t(
    `Standardgrense: ${hourly} e-poster i timen for bekreftede avsendere (Søppelpost teller ikke mot grensen). For mange bilag samtidig anbefaler vi «Last opp bilag» over eller direkte API-opplasting.`,
    `Default limit: ${hourly} emails per hour for confirmed senders (Spam does not count toward the limit). For many documents at once, we recommend "Upload documents" above or direct API upload.`,
  );
  const badge = el('#bulk-import-badge');
  show(badge, active);
  const detail = el('#bulk-import-detail');
  if (active && emailSettings.bulk_import_until) {
    detail.textContent = t(
      `Timegrensen er midlertidig slått av til ${formatDateTimeLocal(emailSettings.bulk_import_until)}.`,
      `The hourly limit is temporarily disabled until ${formatDateTimeLocal(emailSettings.bulk_import_until)}.`,
    );
    show(detail, true);
  } else {
    show(detail, false);
  }
  const btn = el<HTMLButtonElement>('#bulk-import-toggle-btn');
  btn.dataset.active = String(active);
  btn.textContent = active
    ? t('Slå av masseimport nå', 'Turn off bulk import now')
    : t('Slå på 24 t masseimport (uten timegrense)', 'Enable 24 h bulk import (no hourly limit)');
}

/** Render proactive unknown-sender burst banner when 3+ emails sit in Søppelpost from one sender. */
export function renderSpamClusterBanner(
  emailSettings: InboundEmailSettings | null,
  options: {
    mayManage: boolean;
    isSpamView: boolean;
    onApproveSender: (sender: string, triggerBtn: HTMLButtonElement) => void;
    onShowSpam: () => void;
  },
): void {
  const banner = el('#spam-cluster-banner');
  const clusters = emailSettings?.spam_sender_clusters ?? [];
  const visible = options.mayManage && !options.isSpamView && clusters.length > 0;
  show(banner, visible);
  if (!visible) return;

  const list = el<HTMLUListElement>('#spam-cluster-list');
  list.replaceChildren();
  for (const cluster of clusters.slice(0, 3)) {
    const li = document.createElement('li');
    li.className = 'spam-cluster-item';

    const copy = document.createElement('span');
    copy.className = 'spam-cluster-copy';
    const senderCode = document.createElement('strong');
    senderCode.textContent = cluster.sender_email;
    const suffix = document.createTextNode(
      t(
        ` har ${cluster.count} e-poster i Søppelpost`,
        ` has ${cluster.count} emails in Spam`,
      ),
    );
    copy.append(senderCode, suffix);

    const actions = document.createElement('div');
    actions.className = 'spam-cluster-actions';
    const approveBtn = document.createElement('button');
    approveBtn.type = 'button';
    approveBtn.className = 'btn btn-primary btn-small';
    approveBtn.textContent = t(
      'Godkjenn avsender og flytt alle til Innboks',
      'Approve sender and move all to Inbox',
    );
    approveBtn.addEventListener('click', () => {
      options.onApproveSender(cluster.sender_email, approveBtn);
    });

    const viewBtn = document.createElement('button');
    viewBtn.type = 'button';
    viewBtn.className = 'btn btn-ghost btn-small';
    viewBtn.textContent = t('Vis Søppelpost', 'View Spam');
    viewBtn.addEventListener('click', options.onShowSpam);

    actions.append(approveBtn, viewBtn);
    li.append(copy, actions);
    list.append(li);
  }
}

/** Render the compact email intake bar and form inputs inside `#mail-settings-panel`. */
export function renderEmailChannelBar(
  emailSettings: InboundEmailSettings,
  options: { mayManage: boolean; kiEnabled: boolean },
): void {
  const hasAddress = emailSettings.address.trim() !== '';
  el('#mail-address').textContent = hasAddress
    ? emailSettings.address
    : t('Ikke satt opp', 'Not configured');
  const copyBtn = document.querySelector<HTMLElement>('#copy-address-btn');
  if (copyBtn !== null) show(copyBtn, hasAddress);
  const mailBadge = el('#mail-channel-badge');
  if (!emailSettings.available) {
    mailBadge.textContent = hasAddress ? t('Reservert', 'Reserved') : t('Av', 'Off');
    mailBadge.dataset.tone = 'muted';
    el('#mail-channel-hint').textContent = hasAddress
      ? t('Ikke aktivert ennå', 'Not enabled yet')
      : t('E-postmottak er ikke satt opp', 'Email intake is not configured');
  } else if (!emailSettings.enabled) {
    mailBadge.textContent = t('Avskrudd', 'Turned off');
    mailBadge.dataset.tone = 'muted';
    el('#mail-channel-hint').textContent = t('Nye e-poster avvises', 'New emails are rejected');
  } else if (emailSettings.sender_policy === 'kun_godkjente') {
    mailBadge.textContent = t('Kun godkjente', 'Approved only');
    mailBadge.dataset.tone = 'ok';
    el('#mail-channel-hint').textContent = t(
      'Send PDF, bilde eller e-postkvittering hit',
      'Send PDF, image, or email receipt here',
    );
  } else {
    mailBadge.textContent = t('Aktiv', 'Active');
    mailBadge.dataset.tone = 'ok';
    el('#mail-channel-hint').textContent = t(
      'Send PDF, bilde eller e-postkvittering hit',
      'Send PDF, image, or email receipt here',
    );
  }
  show(el('#mail-not-configured'), !emailSettings.available);
  show(el('#mail-settings-toggle-wrap'), options.mayManage);

  el<HTMLInputElement>('#mail-enabled').checked = emailSettings.enabled;
  for (const radio of document.querySelectorAll<HTMLInputElement>('input[name="sender-policy"]')) {
    radio.checked = radio.value === emailSettings.sender_policy;
  }
  const memberList = el('#member-emails-list');
  memberList.replaceChildren();
  for (const addr of emailSettings.member_emails) {
    const li = document.createElement('li');
    li.textContent = addr;
    memberList.append(li);
  }
  show(el('#member-emails-block'), emailSettings.member_emails.length > 0);
  renderBulkImportControls(emailSettings);
  renderAutoKiSettingsControls(emailSettings, options.kiEnabled);
}

/** Render automatic KI reading controls inside `#mail-settings-panel`. */
export function renderAutoKiSettingsControls(
  emailSettings: InboundEmailSettings,
  kiEnabled: boolean,
): void {
  const toggle = el<HTMLInputElement>('#mail-auto-ki-enabled');
  const levelSelect = el<HTMLSelectElement>('#mail-auto-ki-level');
  const levelWrap = el('#mail-auto-ki-level-wrap');
  const hint = el('#mail-auto-ki-hint');

  const enabled = emailSettings.auto_analyze_enabled ?? true;
  const level: KiLevel = emailSettings.auto_analyze_level ?? 'free';
  toggle.checked = enabled;
  levelSelect.value = level;
  toggle.disabled = !kiEnabled;
  levelSelect.disabled = !kiEnabled || !enabled;
  show(levelWrap, enabled);
  hint.textContent = kiEnabled
    ? t(
        'Standard er Løynd Lite (0 kr). Nye e-poster i Innboks analyseres automatisk i bakgrunnen for å finne type, dato, beløp og beskrivelse. Søppelpost analyseres aldri automatisk.',
        'Default is Løynd Lite (0 NOK). New emails in Inbox are analysed automatically in the background to fill category, date, amount, and description. Spam is never analysed automatically.',
      )
    : t(
        'KI er slått av for selskapet. Slå på KI under Innstillinger for å bruke automatisk lesing av mottatte bilag.',
        'AI is turned off for this company. Enable AI under Settings to use automatic reading of incoming documents.',
      );
}

export function renderAllowlistChips(
  entries: readonly string[],
  onRemove: (entry: string) => void,
): void {
  const list = el('#allowlist-chips');
  list.replaceChildren();
  show(el('#allowlist-empty'), entries.length === 0);
  for (const entry of entries) {
    const li = document.createElement('li');
    const span = document.createElement('span');
    span.textContent = entry;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chip-remove';
    btn.setAttribute('aria-label', t(`Fjern ${entry}`, `Remove ${entry}`));
    btn.textContent = '×';
    btn.addEventListener('click', () => onRemove(entry));
    li.append(span, btn);
    list.append(li);
  }
}

/** Render the EHF receiving nudge card and header status badge on `/innkommende/`. */
export function renderEhfChannelStatus(
  peppolStanding: PeppolStanding | null,
  options: {
    companyOrgnr: string | null | undefined;
    mayManage: boolean;
    externalReceiving: ExternalReceivingState;
  },
): void {
  const ehfBadge = el('#ehf-status-badge');
  const ehfLink = el<HTMLAnchorElement>('#ehf-settings-link');
  const ehfFootnote = el('#ehf-footnote');
  const ehfFootnoteText = el('#ehf-footnote-text');
  const ehfFootnoteLink = el('#ehf-footnote-link');
  const receivingCard = el('#ehf-receiving-card');
  const showReceivingCard = needsReceivingNudge(peppolStanding, {
    isSandbox: isSandboxOrgnr(options.companyOrgnr),
    canManage: options.mayManage,
  });
  show(receivingCard, showReceivingCard);

  if (showReceivingCard && peppolStanding !== null) {
    const taken = options.externalReceiving === 'taken';
    const confirmed = peppolStanding.company_confirmed;
    const canSend = peppolStanding.can_send;
    el('#ehf-receiving-title').textContent = canSend
      ? t('Slå på mottak av e-faktura (EHF)', 'Turn on e-invoice (EHF) receiving')
      : t('Aktiver sending og mottak av e-faktura (EHF)', 'Enable e-invoice (EHF) sending and receiving');
    el('#ehf-receiving-text').textContent = canSend
      ? t(
          'Sending av e-faktura er allerede aktivt. Slå på mottak for å få leverandørfakturaer rett inn her under Innboks, klart for 2027.',
          'E-invoice sending is already active. Turn on receiving to get supplier invoices straight into Inbox here, ready for 2027.',
        )
      : t(
          'Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura (EHF). Slå på både sending og mottak nå, så kommer leverandørfakturaer rett inn her.',
          'From 1 January 2027, invoices to other businesses must be sent as e-invoices (EHF). Turn on both sending and receiving now so supplier invoices arrive straight in here.',
        );
    el('#ehf-receiving-conflict').textContent = taken
      ? translateText(externalReceivingConflictHint())
      : '';
    show(el('#ehf-receiving-conflict'), taken);
    const enableBtn = el<HTMLButtonElement>('#ehf-receiving-enable');
    if (!confirmed) {
      enableBtn.textContent = translateText(CONFIRM_AND_ENABLE_RECEIVING_LABEL);
    } else {
      enableBtn.textContent = translateText(canSend ? ENABLE_RECEIVING_LABEL : ACTIVATE_BOTH_LABEL);
    }
    const sendOnlyBtn = el<HTMLButtonElement>('#ehf-receiving-send-only');
    sendOnlyBtn.textContent = translateText(ACTIVATE_SEND_ONLY_LABEL);
    show(sendOnlyBtn, !canSend && taken);
  }

  if (!peppolStanding || !peppolStanding.available) {
    ehfBadge.textContent = t('Av', 'Off');
    ehfBadge.dataset.tone = 'muted';
    show(ehfBadge, true);
    ehfLink.title = t(
      'E-faktura er ikke satt opp i denne installasjonen av Myntos.',
      'E-invoicing is not configured in this Myntos installation.',
    );
    ehfFootnoteText.textContent = t(
      'Mottak av e-faktura er ikke satt opp i denne installasjonen av Myntos.',
      'E-invoice receiving is not configured in this Myntos installation.',
    );
    show(ehfFootnoteLink, false);
    show(ehfFootnote, true);
  } else if (peppolStanding.can_receive) {
    ehfBadge.textContent = t('På', 'On');
    ehfBadge.dataset.tone = 'ok';
    show(ehfBadge, true);
    ehfLink.title = t(
      'Mottak av e-faktura (EHF) er aktivt. Administrer under E-fakturainnstillinger.',
      'E-invoice (EHF) receiving is active. Manage under E-invoice settings.',
    );
    show(ehfFootnote, false);
  } else if (peppolStanding.can_send) {
    ehfBadge.textContent = t('Kun sending', 'Sending only');
    ehfBadge.dataset.tone = 'warn';
    show(ehfBadge, true);
    ehfLink.title = t(
      'Sending av e-faktura er på, mottak er av.',
      'E-invoice sending is on, receiving is off.',
    );
    ehfFootnoteText.textContent = t(
      'Mottak av e-faktura er slått av (kun sending er aktivert).',
      'E-invoice receiving is turned off (only sending is enabled).',
    );
    show(ehfFootnoteLink, true);
    show(ehfFootnote, !showReceivingCard);
  } else {
    ehfBadge.textContent = t('Av', 'Off');
    ehfBadge.dataset.tone = 'muted';
    show(ehfBadge, true);
    ehfLink.title = t(
      'Mottak av e-faktura er ikke slått på ennå.',
      'E-invoice receiving is not turned on yet.',
    );
    ehfFootnoteText.textContent = t(
      'Mottak av e-faktura er ikke slått på ennå.',
      'E-invoice receiving is not turned on yet.',
    );
    show(ehfFootnoteLink, true);
    show(ehfFootnote, !showReceivingCard);
  }
}
