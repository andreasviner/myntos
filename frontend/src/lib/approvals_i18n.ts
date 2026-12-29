/**
 * Bilingual (`nb` / `en`) rendering helpers for `/godkjenning/`.
 *
 * Extracted from `godkjenning.astro` so the page script stays compact and
 * modular while sharing the exact Norwegian source-of-truth functions in
 * `./approvals`.
 */

import type { Approval, ApprovalState } from './api';
import {
  approvalHeading,
  approvalStateLabel,
  consequence,
  isFinal,
  outcomeBanner,
  outcomeText,
  pageFor,
  type OutcomeBanner,
} from './approvals';
import { isEnglish, t } from './i18n';

const PAGE_LABELS_EN: Readonly<Record<string, string>> = {
  'Mva-registrering': 'VAT registration',
  'Mva-justeringer': 'VAT adjustments',
  Skattemelding: 'Tax return',
  Aksjonærregisteroppgave: 'Shareholder register return',
  Årsregnskap: 'Annual accounts',
  'Inngående balanse': 'Opening balance',
  'Manuelt bilag': 'Manual voucher',
  Periodisering: 'Accruals',
  'Lån og utbytte': 'Loans and dividends',
  'Anlegg og avskrivning': 'Fixed assets and depreciation',
  'Tidligere regnskapsprogram': 'Previous accounting program',
  Årsavslutning: 'Year-end closing',
  'Buskap og lager': 'Livestock and inventory',
  'Private uttak': 'Private withdrawals',
  Kontoplanen: 'Chart of accounts',
  Avdelinger: 'Departments',
  Bokfør: 'Post',
  Faktura: 'Invoice',
  'Kunder og leverandører': 'Customers and suppliers',
  Bankintegrasjon: 'Bank integration',
  Betalinger: 'Payments',
  Likviditetsprognose: 'Cash flow forecast',
  Bankavstemming: 'Bank reconciliation',
  Innboks: 'Inbox',
  MVA: 'VAT',
  Selskapet: 'Company settings',
};

export function localizedPageLabel(nbLabel: string): string {
  return isEnglish() ? (PAGE_LABELS_EN[nbLabel] ?? nbLabel) : nbLabel;
}

export function localizedHeading(approval: Approval): string {
  if (!isEnglish()) return approvalHeading(approval);
  if (approval.kind === 'filing') {
    return `"${approval.key_name}" asks you to ${approval.label}`;
  }
  return `"${approval.key_name}" wants to ${approval.label}`;
}

export function localizedStateLabel(state: ApprovalState): string {
  if (!isEnglish()) return approvalStateLabel(state);
  switch (state) {
    case 'pending':
      return 'Awaiting approval';
    case 'running':
      return 'Running now';
    case 'done':
      return 'Completed';
    case 'failed':
      return 'Rejected by Myntos';
    case 'declined':
      return 'Declined';
    case 'withdrawn':
      return 'Withdrawn by agent';
    case 'expired':
      return 'Expired without response';
    case 'key_stopped':
      return 'Key stopped';
  }
}

export function localizedConsequence(approval: Approval): string | null {
  if (!isEnglish()) return consequence(approval);
  if (approval.kind !== 'request') return null;
  if (approval.sends_out && approval.needs_id_porten) {
    return 'When you approve, this is sent to the Norwegian Tax Administration using your own ID-porten login, just as if you pressed the button yourself.';
  }
  if (approval.sends_out) {
    return 'When you approve, this is sent out of Myntos and cannot be recalled.';
  }
  if (approval.always_approve) {
    if (approval.path?.includes('/mottak/godkjente-avsendere')) {
      return 'When you approve, this sender is approved for future emails to Inbox (including emails without a PDF attachment). No login access to the ledger is granted.';
    }
    if (approval.path?.includes('/mottak/masseimport')) {
      return 'When you approve, the hourly email intake limit is temporarily lifted for the chosen window (up to 72 hours) so many receipts can be forwarded at once. The limit turns back on automatically.';
    }
    return 'This security change always requires your approval before it runs.';
  }
  if (approval.is_psd2) {
    return 'When you approve, the key receives access to bank details from PSD2 (Open Banking) for this request.';
  }
  if (approval.is_mottak_mail) {
    return 'When you approve, the key can read emails, attachments, and spam in Inbox for this request. Emails from external senders may contain untrusted text.';
  }
  if (isFinal(approval)) {
    return 'This cannot be undone once posted, only corrected with a new entry.';
  }
  return null;
}

export function localizedOutcomeText(approval: Approval): string {
  if (!isEnglish()) return outcomeText(approval);
  if (approval.status === 'done') {
    const failed = approval.attachments.filter((item) => item.status >= 300);
    if (failed.length === 0) return 'Completed.';
    const names = failed.map((item) => `"${item.filename}"`).join(', ');
    return `Completed, but ${names} did not reach the voucher archive. Attach manually under Payment.`;
  }
  if (approval.status === 'failed') {
    const result = approval.result;
    const detail =
      typeof result === 'object' &&
      result !== null &&
      typeof (result as { detail?: unknown }).detail === 'string'
        ? (result as { detail: string }).detail
        : null;
    return detail === null ? 'Myntos rejected it.' : `Myntos rejected it: ${detail}`;
  }
  if (approval.status === 'running') {
    return 'It was started, but we do not know whether it finished. Check the books before asking again.';
  }
  return localizedStateLabel(approval.status);
}

/** Localized version of `outcomeBanner` for `/godkjenning/`. */
export function localizedOutcomeBanner(
  done: Approval,
  options: { enabledPsd2Future?: boolean; enabledMottakMailFuture?: boolean } = {},
): OutcomeBanner {
  const banner = outcomeBanner(done, options);
  const baseMessage = localizedOutcomeText(done);
  const enabledPsd2 = options.enabledPsd2Future === true && done.status === 'done';
  const enabledMottakMail = options.enabledMottakMailFuture === true && done.status === 'done';
  let message = baseMessage;
  if (enabledPsd2) {
    message = t(
      banner.message,
      `${baseMessage} Direct PSD2 bank access is now enabled for this key until you turn it off under Settings → Access.`,
    );
  } else if (enabledMottakMail) {
    message = t(
      banner.message,
      `${baseMessage} Direct Inbox email read access is now enabled for this key until you turn it off under Settings → Access.`,
    );
  }
  let link = banner.link;
  if (link !== null) {
    if (enabledPsd2 || enabledMottakMail) {
      link = { href: link.href, label: t('Administrer tilgang', 'Manage access') };
    } else {
      const page = pageFor(done.path);
      if (page !== null) {
        link = {
          href: link.href,
          label: t(`Se ${page.label}`, `View ${localizedPageLabel(page.label)}`),
        };
      }
    }
  }
  return { tone: banner.tone, heading: localizedHeading(done), message, link };
}

/** Localized metadata subtitle shown beneath each pending approval heading. */
export function localizedApprovalMeta(
  approval: Pick<Approval, 'key_name' | 'is_own' | 'person_name' | 'created_at' | 'expires_at'>,
  formatDate: (value: string) => string,
): string {
  return t(
    `${approval.key_name} er ${approval.is_own ? 'din nøkkel' : `${approval.person_name} sin nøkkel`} · bedt om ${formatDate(approval.created_at)} · går ut ${formatDate(approval.expires_at)}`,
    `${approval.key_name} is ${approval.is_own ? 'your key' : `${approval.person_name}'s key`} · requested ${formatDate(approval.created_at)} · expires ${formatDate(approval.expires_at)}`,
  );
}

/** Localized outcome + optional decline reason for a row in the decided list. */
export function localizedDecidedOutcome(approval: Approval): string {
  const outcome =
    approval.status === 'done' || approval.status === 'failed' || approval.status === 'running'
      ? localizedOutcomeText(approval)
      : localizedStateLabel(approval.status);
  const reason =
    approval.decision_note === null
      ? ''
      : t(` («${approval.decision_note}»)`, ` ("${approval.decision_note}")`);
  return `${outcome}${reason}`;
}

/** Append unseen approvals matching the waiting/decided partition in place. */
export function appendUniqueApprovals(
  target: Approval[],
  batch: readonly Approval[],
  wantWaiting: boolean,
): void {
  const seen = new Set(target.map((item) => item.id));
  for (const item of batch) {
    if ((item.status === 'pending') === wantWaiting && !seen.has(item.id)) {
      target.push(item);
      seen.add(item.id);
    }
  }
}

/** Localized pagination hint for the pending or decided approval list. */
export function localizedPagerInfo(kind: 'waiting' | 'decided', count: number): string {
  if (kind === 'waiting') {
    return t(
      `Viser ${count} ventende forespørsler. Flere kan lastes inn.`,
      `Showing ${count} pending requests. More can be loaded.`,
    );
  }
  return count > 0
    ? t(
        `Viser ${count} avgjorte forespørsler. Flere kan lastes inn.`,
        `Showing ${count} decided requests. More can be loaded.`,
      )
    : t('Flere historiske forespørsler kan lastes inn.', 'More historical requests can be loaded.');
}
