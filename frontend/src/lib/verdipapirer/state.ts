/**
 * Shared client state, DOM helpers, and action callbacks for `/verdipapirer/`.
 */
import type {
  AccountTransferItem,
  BrokerAccountBalance,
  Company,
  FormueValuation,
  OwnedSecurity,
  SecuritiesOverview,
} from '../api';
import { formatDecimalInput } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';

export type SecurityDialogMode =
  | 'kjop'
  | 'salg'
  | 'utbytte'
  | 'verdiendring'
  | 'historikk'
  | 'reverser_overforing';

export interface VerdipapirContext {
  company: Company;
  year: number;
  securities: OwnedSecurity[];
  overview: SecuritiesOverview | null;
  valuations: FormueValuation[];
  mayWrite: () => boolean;
  mayManageOrg: () => boolean;
  refresh: (reloadCompany?: boolean) => Promise<void>;
  openSecurityDialog: (mode: Exclude<SecurityDialogMode, 'reverser_overforing'>, sec: OwnedSecurity) => void;
  openTransferReversalDialog: (transfer: AccountTransferItem) => void;
  editSecurity: (sec: OwnedSecurity) => void;
}

export function createInitialFlags(
  getCompany: () => Company | undefined,
): Pick<VerdipapirContext, 'mayWrite' | 'mayManageOrg'> {
  return {
    mayWrite: () => {
      const c = getCompany();
      return c !== undefined && canInCompany(c, 'ledger:write');
    },
    mayManageOrg: () => {
      const c = getCompany();
      return c !== undefined && canInCompany(c, 'organization:manage');
    },
  };
}

/** Mark an element containing untrusted user/company/security names so runtime i18n leaves it verbatim. */
export function markNoTranslate<T extends HTMLElement>(node: T): T {
  node.setAttribute('data-no-translate', '');
  return node;
}

export { tableCell as cell } from '../dom';

export function decimalInput(value: string): string {
  return formatDecimalInput(value);
}

export function verdVoucherHref(voucherNo: string, fallbackDate?: string): string {
  const trimmed = voucherNo.trim();
  const yearMatch = /^(\d{4})-/.exec(trimmed) ?? /^(\d{4})/.exec(fallbackDate ?? '');
  const params = new URLSearchParams();
  if (yearMatch?.[1] !== undefined) params.set('aar', yearMatch[1]);
  params.set('journal', 'VERD');
  params.set('sok', trimmed);
  return `/bilag/?${params.toString()}`;
}

export function glAccountHref(accountNumber: string, year: number): string {
  const params = new URLSearchParams();
  params.set('aar', String(year));
  params.set('konto', accountNumber);
  return `/bilag/?${params.toString()}`;
}

/** Label shown in `<select>` pickers for bank and 1960 brokerage accounts. */
export function brokerSelectLabel(account: BrokerAccountBalance): string {
  const curr = account.currency && account.currency !== 'NOK' ? ` (${account.currency})` : '';
  return `${account.ledger_account_number} · ${account.label}${curr}`;
}

/**
 * Populate a `<select>` with all registered bank/brokerage accounts from the
 * overview (falling back to `1920` if none are returned yet).
 */
export function populatePaymentAccountSelect(
  select: HTMLSelectElement,
  accounts: BrokerAccountBalance[],
  opts: {
    preferred?: string | null;
    includeBlankLabel?: string;
    preferNonDomestic?: boolean;
  } = {},
): void {
  const previous = select.value;
  const sorted = [...accounts].sort((a, b) => {
    if (opts.preferNonDomestic) {
      const aExt = a.account_kind !== 'norsk_bank' ? 0 : 1;
      const bExt = b.account_kind !== 'norsk_bank' ? 0 : 1;
      if (aExt !== bExt) return aExt - bExt;
    }
    return a.ledger_account_number.localeCompare(b.ledger_account_number, 'nb');
  });

  const nodes: HTMLOptionElement[] = [];
  if (opts.includeBlankLabel !== undefined) {
    const blank = document.createElement('option');
    blank.value = '';
    blank.textContent = opts.includeBlankLabel;
    nodes.push(blank);
  }

  if (sorted.length === 0) {
    const fallback = document.createElement('option');
    fallback.value = '1920';
    fallback.textContent = t('1920 · Bankinnskudd', '1920 · Bank deposits');
    nodes.push(fallback);
  } else {
    for (const acc of sorted) {
      const option = document.createElement('option');
      option.value = acc.ledger_account_number;
      option.textContent = brokerSelectLabel(acc);
      markNoTranslate(option);
      nodes.push(option);
    }
  }

  select.replaceChildren(...nodes);
  const candidate = opts.preferred ?? previous;
  if (candidate && nodes.some((opt) => opt.value === candidate)) {
    select.value = candidate;
  } else if (nodes.length > 0) {
    select.value = nodes[0]!.value;
  }
}
