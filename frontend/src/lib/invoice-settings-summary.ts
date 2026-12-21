/**
 * Shared summary-pill formatters for company invoicing settings used in the
 * collapsed-by-default accordion rows on both `/faktura/#innstillinger` and
 * `/organisasjon/#tilpasning`.
 *
 * Keeping one pure implementation guarantees identical status pills across
 * both surfaces and lets Vitest assert every edge case directly.
 */

import type { Company, InvoiceNumberSeries } from './api';
import { bankAccountKindOf, invoiceEligibleBankAccounts } from './bank_account_kinds';
import { t } from './i18n';
import { effectiveKidLength, normalizeKidFormat, normalizeKidModulus } from './kid';
import {
  emailLogoLayoutLabel,
  logoLayoutLabel,
  normalizeEmailLogoLayout,
  normalizeLogoLayout,
} from './logolayout';
import { normalizePdfStyle, pdfStyleLabel } from './pdfstyle';

export interface SettingsSummaryBadge {
  text: string;
  active: boolean;
}

/** Apply a formatted summary badge to a pill element by id. */
export function applySettingsSummaryBadge(id: string, badge: SettingsSummaryBadge): void {
  const node = document.getElementById(id);
  if (node === null) return;
  node.textContent = badge.text;
  if (badge.active) node.dataset.tone = 'active';
  else delete node.dataset.tone;
}

/** Summary pill for «Fakturanummerering» (e.g. «Neste: 2026-0001»). */
export function invoiceSeriesSummaryBadge(
  series: Pick<InvoiceNumberSeries, 'next_document_number'> | null,
): SettingsSummaryBadge {
  if (series === null) {
    return { text: '–', active: false };
  }
  return {
    text: t(`Neste: ${series.next_document_number}`, `Next: ${series.next_document_number}`),
    active: false,
  };
}

/** Summary pill for «KID og OCR på faktura» across the company's bank accounts. */
export function invoiceKidSummaryBadge(
  company: Pick<Company, 'bank_accounts'>,
): SettingsSummaryBadge {
  const accounts = invoiceEligibleBankAccounts(company.bank_accounts);
  if (accounts.length === 0) {
    return { text: t('Ingen bankkonto', 'No bank account'), active: false };
  }
  const domestic = accounts.filter((konto) => bankAccountKindOf(konto) === 'norsk_bank');
  if (domestic.length === 0) {
    return { text: t('OCR av', 'OCR off'), active: false };
  }
  const primary = domestic.find((konto) => konto.is_primary) ?? domestic[0]!;
  if (primary.ocr_enabled) {
    const fmt = normalizeKidFormat(primary.ocr_kid_format);
    const effLen = effectiveKidLength(fmt, primary.ocr_kid_length);
    const modLabel = normalizeKidModulus(primary.ocr_kid_modulus) === 'mod11' ? 'MOD11' : 'MOD10';
    const text =
      effLen !== null
        ? t(`OCR aktiv · ${effLen} siffer · ${modLabel}`, `OCR active · ${effLen} digits · ${modLabel}`)
        : t(`OCR aktiv · ${modLabel}`, `OCR active · ${modLabel}`);
    return { text, active: true };
  }
  const activeCount = accounts.filter((konto) => konto.ocr_enabled).length;
  if (activeCount > 0) {
    return {
      text:
        activeCount === 1
          ? t('OCR aktiv på 1 konto', 'OCR active on 1 account')
          : t(`OCR aktiv på ${activeCount} kontoer`, `OCR active on ${activeCount} accounts`),
      active: true,
    };
  }
  return { text: t('OCR av', 'OCR off'), active: false };
}

/** Summary pill for «Firmalogo». */
export function invoiceLogoSummaryBadge(
  company: Pick<Company, 'has_logo'>,
): SettingsSummaryBadge {
  if (!company.has_logo) {
    return { text: t('Ingen logo', 'No logo'), active: false };
  }
  return { text: t('Lastet opp', 'Uploaded'), active: true };
}

/** Summary pill for «Utseende på faktura-PDF» (style plus PDF header logo placement when uploaded). */
export function invoiceStyleSummaryBadge(
  company: Pick<Company, 'has_logo' | 'invoice_pdf_style' | 'logo_layout'>,
): SettingsSummaryBadge {
  const style = normalizePdfStyle(company.invoice_pdf_style);
  const styleText = pdfStyleLabel(style);
  if (!company.has_logo) {
    return { text: styleText, active: style !== 'standard' };
  }
  const layout = normalizeLogoLayout(company.logo_layout);
  const layoutText = logoLayoutLabel(layout);
  return {
    text: `${styleText} · ${layoutText}`,
    active: style !== 'standard' || layout !== 'side_by_side',
  };
}

/** Summary pill for «Utseende på e-post» (email theme plus email logo placement when uploaded). */
export function invoiceEmailStyleSummaryBadge(
  company: Pick<
    Company,
    'has_logo' | 'invoice_pdf_style' | 'invoice_email_style' | 'logo_layout' | 'email_logo_layout'
  >,
): SettingsSummaryBadge {
  const style = normalizePdfStyle(company.invoice_email_style ?? company.invoice_pdf_style);
  const styleText = pdfStyleLabel(style);
  if (!company.has_logo) {
    return { text: styleText, active: style !== 'standard' };
  }
  const layout = normalizeEmailLogoLayout(company.email_logo_layout ?? company.logo_layout);
  const layoutText = emailLogoLayoutLabel(layout);
  return {
    text: `${styleText} · ${layoutText}`,
    active: style !== 'standard' || layout !== 'side_by_side',
  };
}
