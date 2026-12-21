import { describe, expect, it } from 'vitest';

import type { IncomingEhfSummary, IncomingMailSummary } from './api';
import {
  authResultBadge,
  countOtherUnreadItems,
  duplicateReasonLabel,
  extractSenderDomainRule,
  findNextUnreadItem,
  formatByteSize,
  formatSenderDisplay,
  incomingBadge,
  incomingBadgeTitle,
  isBulkImportActive,
  isSenderApproved,
  mergeInboxItems,
  parseDetailTarget,
  parseInboxFilter,
  parseSourceFilter,
  senderPolicyLabel,
  spamDaysRemaining,
  spamExpiryShortLabel,
  trustBadge,
} from './mottak';

function makeEhf(id: number, receivedAt: string): IncomingEhfSummary {
  return {
    id,
    document_type: 'faktura',
    invoice_number: `INV-${id}`,
    issue_date: '2026-11-20',
    due_date: '2026-12-04',
    currency: 'NOK',
    net_amount: '1000.00',
    vat_amount: '250.00',
    gross_amount: '1250.00',
    seller_name: 'Leverandør AS',
    seller_orgnr: '910000004',
    seller_peppol_id: '0192:910000004',
    payment_reference: null,
    seller_bank_account: null,
    status: 'ny',
    voucher_id: null,
    supplier_invoice_id: null,
    has_embedded_pdf: false,
    attachment_count: 0,
    received_at: receivedAt,
    booked_at: null,
    dismissed_at: null,
    suggested_tax_code: '1',
    suggested_party_id: null,
  };
}

function makeMail(id: number, receivedAt: string): IncomingMailSummary {
  return {
    id,
    source_kind: 'epost',
    sender_email: 'faktura@leverandor.no',
    sender_name: 'Leverandør Faktura',
    envelope_from: 'faktura@leverandor.no',
    reply_to: null,
    recipient_address: 'test@myntos.no',
    subject: `Faktura #${id}`,
    spf_result: 'pass',
    dkim_result: 'pass',
    dmarc_result: 'pass',
    sender_trust: 'godkjent',
    security_warnings: [],
    filename: `faktura-${id}.pdf`,
    content_type: 'application/pdf',
    byte_size: 20480,
    hint_gross_amount: null,
    hint_date: null,
    hint_vendor: null,
    hint_invoice_number: null,
    hint_kid: null,
    hint_is_credit_note: false,
    status: 'ny',
    voucher_id: null,
    supplier_invoice_id: null,
    received_at: receivedAt,
    booked_at: null,
    dismissed_at: null,
  };
}

describe('mottak helpers', () => {
  it('merges EHF and email items sorted newest first and filters by source toggle', () => {
    const ehfs = [makeEhf(1, '2026-11-25T09:00:00Z'), makeEhf(2, '2026-11-25T11:00:00Z')];
    const mails = [makeMail(10, '2026-11-25T10:00:00Z')];

    const all = mergeInboxItems(ehfs, mails, 'alle');
    expect(all.map((item) => item.key)).toEqual(['ehf-2', 'epost-10', 'ehf-1']);

    const onlyEhf = mergeInboxItems(ehfs, mails, 'ehf');
    expect(onlyEhf.map((item) => item.key)).toEqual(['ehf-2', 'ehf-1']);

    const onlyMail = mergeInboxItems(ehfs, mails, 'epost');
    expect(onlyMail.map((item) => item.key)).toEqual(['epost-10']);
  });

  it('maps sender trust levels and auth checks cleanly', () => {
    expect(trustBadge('egen_opplasting')).toEqual({
      label: 'Egen opplasting',
      shortLabel: 'Egen opplasting',
      tone: 'ok',
    });
    expect(trustBadge('egen_bruker').tone).toBe('ok');
    expect(trustBadge('godkjent').label).toBe('Godkjent avsender');
    expect(trustBadge('ukjent').tone).toBe('warn');
    expect(trustBadge('advarsel').tone).toBe('danger');

    expect(authResultBadge('pass')).toEqual({ label: 'OK', tone: 'ok' });
    expect(authResultBadge('fail')).toEqual({ label: 'Feilet', tone: 'danger' });
    expect(authResultBadge(null)).toEqual({ label: 'Ikke sjekket', tone: 'muted' });
  });

  it('formats sender display, domain rules, policy labels, sizes, and source query params', () => {
    expect(
      formatSenderDisplay({ sender_name: 'Telenor', sender_email: 'faktura@telenor.no' }),
    ).toBe('Telenor <faktura@telenor.no>');
    expect(
      formatSenderDisplay({ sender_name: null, sender_email: 'faktura@telenor.no' }),
    ).toBe('faktura@telenor.no');
    expect(extractSenderDomainRule('Faktura@Telenor.NO')).toBe('@telenor.no');
    expect(extractSenderDomainRule('invalid')).toBeNull();
    expect(senderPolicyLabel('alle_med_varsel')).toBe('Alle med avsendervarsel');
    expect(senderPolicyLabel('kun_godkjente')).toBe('Kun godkjente avsendere');
    expect(formatByteSize(512)).toBe('512 B');
    expect(formatByteSize(24576)).toBe('24 KB');
    expect(formatByteSize(1_572_864)).toBe('1,5 MB');
    expect(parseSourceFilter('ehf')).toBe('ehf');
    expect(parseSourceFilter('epost')).toBe('epost');
    expect(parseSourceFilter('noe-annet')).toBe('alle');
  });

  it('formats the Innboks header badge and accessible label', () => {
    expect(incomingBadge(0)).toBe('');
    expect(incomingBadge(-2)).toBe('');
    expect(incomingBadge(Number.NaN)).toBe('');
    expect(incomingBadge(1)).toBe('1');
    expect(incomingBadge(14)).toBe('14');
    expect(incomingBadge(99)).toBe('99');
    expect(incomingBadge(100)).toBe('99+');

    expect(incomingBadgeTitle(0)).toBe('');
    expect(incomingBadgeTitle(1)).toBe('1 ubehandlet faktura i Innboks');
    expect(incomingBadgeTitle(4)).toBe('4 ubehandlede fakturaer i Innboks');
  });

  it('picks the next unread item cleanly across skipping, wrapping, and post-booking states', () => {
    const ehfs = [
      makeEhf(1, '2026-11-25T09:00:00Z'),
      makeEhf(2, '2026-11-25T11:00:00Z'),
    ];
    const mails = [makeMail(10, '2026-11-25T10:00:00Z')];
    const queue = mergeInboxItems(ehfs, mails, 'alle');
    // Order: ['ehf-2', 'epost-10', 'ehf-1']

    // Stepping while current item is still unread advances in order and wraps
    expect(findNextUnreadItem(queue, 'ehf-2')?.key).toBe('epost-10');
    expect(findNextUnreadItem(queue, 'epost-10')?.key).toBe('ehf-1');
    expect(findNextUnreadItem(queue, 'ehf-1')?.key).toBe('ehf-2');
    expect(countOtherUnreadItems(queue, 'epost-10')).toBe(2);

    // Only one unread item and it's already open -> no other unread item
    expect(findNextUnreadItem([queue[0]!], 'ehf-2')).toBeNull();
    expect(countOtherUnreadItems([queue[0]!], 'ehf-2')).toBe(0);

    // After booking/dismissing middle item (index 1 removed), preferredIndex 1 lands on 'ehf-1'
    const afterBookMiddle = [queue[0]!, queue[2]!];
    expect(findNextUnreadItem(afterBookMiddle, 'epost-10', 1)?.key).toBe('ehf-1');
    expect(countOtherUnreadItems(afterBookMiddle, 'epost-10')).toBe(2);

    // After booking/dismissing last item (index 2 removed), wraps to first unread item
    const afterBookLast = [queue[0]!, queue[1]!];
    expect(findNextUnreadItem(afterBookLast, 'ehf-1', 2)?.key).toBe('ehf-2');

    // Empty queue returns null
    expect(findNextUnreadItem([], 'ehf-1', 0)).toBeNull();
    expect(countOtherUnreadItems([], null)).toBe(0);
  });

  it('parses deep-link query params for fullscreen invoice view', () => {
    expect(parseDetailTarget(new URLSearchParams('ehf=42'))).toEqual({ source: 'ehf', id: 42 });
    expect(parseDetailTarget(new URLSearchParams('epost=7&kilde=epost'))).toEqual({
      source: 'epost',
      id: 7,
    });
    expect(parseDetailTarget(new URLSearchParams('ehf=0'))).toBeNull();
    expect(parseDetailTarget(new URLSearchParams('ehf=-3'))).toBeNull();
    expect(parseDetailTarget(new URLSearchParams('ehf=abc'))).toBeNull();
    expect(parseDetailTarget(new URLSearchParams(''))).toBeNull();
  });

  it('checks exact/domain sender approval and computes 30-day spam retention labels', () => {
    const settings = {
      member_emails: ['eier@firma.no'],
      allowed_senders: ['faktura@leverandor.no', '@stripe.com'],
    };
    expect(isSenderApproved('EIER@firma.no', settings)).toBe(true);
    expect(isSenderApproved('faktura@leverandor.no', settings)).toBe(true);
    expect(isSenderApproved('receipts@stripe.com', settings)).toBe(true);
    expect(isSenderApproved('unknown@other.no', settings)).toBe(false);
    expect(isSenderApproved('unknown@other.no', null)).toBe(false);

    expect(parseInboxFilter('spam')).toBe('spam');
    expect(parseInboxFilter('unknown')).toBe('ny');

    const now = new Date('2026-12-16T12:00:00Z');
    expect(spamDaysRemaining('2027-01-15T12:00:00Z', now)).toBe(30);
    expect(spamExpiryShortLabel('2027-01-15T12:00:00Z', now)).toBe('Slettes om 30 dager');
    expect(spamExpiryShortLabel('2026-12-16T18:00:00Z', now)).toBe('Slettes innen 1 dag');
    expect(spamExpiryShortLabel(null, now)).toBe('Slettes automatisk etter 30 dager');
  });

  it('explains duplicate reasons and checks temporary bulk-import windows', () => {
    expect(duplicateReasonLabel('same_file')).toContain('Identisk fil');
    expect(duplicateReasonLabel('same_email_body')).toContain('Samme e-postinnhold');
    expect(duplicateReasonLabel('same_invoice_number')).toContain('fakturanummer');
    expect(duplicateReasonLabel('same_amount_and_date')).toContain('beløp og dato');

    const now = new Date('2026-12-16T12:00:00Z');
    expect(isBulkImportActive('2026-12-17T12:00:00Z', now)).toBe(true);
    expect(isBulkImportActive('2026-12-16T11:59:00Z', now)).toBe(false);
    expect(isBulkImportActive(null, now)).toBe(false);
  });
});
