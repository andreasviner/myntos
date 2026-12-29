/**
 * Pure presentation, formatting, validation, and workflow helpers for the
 * /firmakort/ corporate credit card reconciliation page.
 */

import { formatOreBigInt, parseDecimalToOreBigInt, parseOreBigInt } from './amount';
import { ApiError, type Company, type LedgerAccount } from './api';
import {
  bookCardTransaction,
  matchCardTransaction,
  reverseCardTransaction,
  type CardIssuer,
  type CardTransaction,
  type CardTxStatus,
  type CorporateCard,
  type FirmakortSummary,
} from './api_firmakort';
import { refreshAfterWrite } from './async_guards';
import { clearStatus, el, setStatus, show, tableCell as cell } from './dom';
import { formatDecimalInput, kroner } from './format';
import { isEnglish, t, translateText } from './i18n';
import { parseNorwegianAmount } from './number_parse';
import { reverseChargeHint } from './taxcodes';

export const CARD_ISSUER_OPTIONS: ReadonlyArray<{ value: CardIssuer; label: string }> = [
  { value: 'eurocard', label: 'Eurocard' },
  { value: 'mastercard', label: 'Mastercard' },
  { value: 'visa', label: 'Visa' },
  { value: 'pleo', label: 'Pleo' },
  { value: 'mynt', label: 'Mynt' },
  { value: 'annet', label: 'Annet firmakort' },
];

export const CARD_BOOKING_TAX_CODES: ReadonlyArray<{ code: string; label: string }> = [
  { code: '0', label: '0 - Ingen mva (bompenger, mat, utland uten omvendt avgift)' },
  { code: '1', label: '1 - Inngående mva 25 % (ordinære kjøp i Norge)' },
  { code: '13', label: '13 - Inngående mva 12 % (hotell, persontransport)' },
  { code: '11', label: '11 - Inngående mva 15 % (næringsmidler)' },
  { code: '86', label: '86 - Tjenester fra utlandet 25 %, med fradragsrett (SaaS m.m.)' },
  { code: '87', label: '87 - Tjenester fra utlandet 25 %, uten fradragsrett' },
  { code: '88', label: '88 - Tjenester fra utlandet 12 %, med fradragsrett' },
  { code: '89', label: '89 - Tjenester fra utlandet 12 %, uten fradragsrett' },
];

const UNREGISTERED_CARD_TAX_CODES = new Set(['0', '87', '89']);

/** Whether the company was VAT-registered on ``onDate`` (YYYY-MM-DD). */
export function isVatRegisteredOnDate(
  company: {
    orgnr?: string | null;
    vat_registered: boolean;
    vat_registered_from?: string | null;
    vat_registered_until?: string | null;
  },
  onDate: string,
): boolean {
  if (company.orgnr === null) return false;
  if (!company.vat_registered && !company.vat_registered_until) return false;
  if (company.vat_registered_from && onDate < company.vat_registered_from) return false;
  if (company.vat_registered_until && onDate > company.vat_registered_until) return false;
  return company.vat_registered || Boolean(company.vat_registered_until);
}

/** Return the CARD_BOOKING_TAX_CODES allowed for ``company`` on ``onDate``. */
export function allowedCardTaxCodes(
  company: {
    orgnr: string | null;
    vat_registered: boolean;
    vat_registered_from?: string | null;
    vat_registered_until?: string | null;
  },
  onDate: string,
): ReadonlyArray<{ code: string; label: string }> {
  if (isVatRegisteredOnDate(company, onDate)) return CARD_BOOKING_TAX_CODES;
  if (company.orgnr === null) return CARD_BOOKING_TAX_CODES.filter((tc) => tc.code === '0');
  return CARD_BOOKING_TAX_CODES.filter((tc) => UNREGISTERED_CARD_TAX_CODES.has(tc.code));
}

export function issuerLabel(issuer: CardIssuer): string {
  const found = CARD_ISSUER_OPTIONS.find((item) => item.value === issuer);
  return found ? found.label : issuer;
}

export function txStatusLabel(status: CardTxStatus): string {
  switch (status) {
    case 'uavstemt':
      return 'Uavstemt';
    case 'matchet':
      return 'Matchet';
    case 'bokfort':
      return 'Bokført';
    case 'ignorert':
      return 'Ignorert';
  }
}

export function txStatusTone(status: CardTxStatus): 'ok' | 'warn' | 'muted' | 'danger' {
  switch (status) {
    case 'bokfort':
      return 'ok';
    case 'matchet':
      return 'ok';
    case 'uavstemt':
      return 'warn';
    case 'ignorert':
      return 'muted';
  }
}

/** Normalize user input for the masked last four digits of a corporate card. */
export function cleanLastFour(raw: string): string | null {
  const digits = raw.replace(/\D+/g, '');
  return digits.length === 4 ? digits : null;
}

/** Return masked card suffix like "•••• 4821". */
export function maskCardNumber(lastFour: string): string {
  return `•••• ${lastFour}`;
}

/** True if the transaction is a refund/credit memo (strictly negative NOK amount). */
export function isRefundTransaction(tx: Pick<CardTransaction, 'amount'>): boolean {
  const ore = parseDecimalToOreBigInt(tx.amount);
  return ore !== null && ore < 0n;
}

/** Format optional foreign amount metadata (e.g. "20,00 USD"), or empty string for NOK. */
export function formatForeignMeta(
  tx: Pick<CardTransaction, 'currency' | 'foreign_amount'>,
): string {
  const currency = (tx.currency || '').trim().toUpperCase();
  if (!currency || currency === 'NOK' || !tx.foreign_amount) return '';
  const clean = isEnglish()
    ? tx.foreign_amount.replace(',', '.')
    : tx.foreign_amount.replace('.', ',');
  return `${clean} ${currency}`;
}

/**
 * Validate a corporate card liability account (must be a 4-digit NS 4102 class-2
 * liability account such as `2385`, never a bank account like `1920`).
 */
export function validateLiabilityAccount(raw: string): string | null {
  const cleaned = raw.trim() || '2385';
  return /^2\d{3}$/.test(cleaned) ? cleaned : null;
}

export const FALLBACK_CARD_EXPENSE_ACCOUNTS: ReadonlyArray<{ number: string; description: string }> = [
  { number: '6800', description: 'Kontorrekvisita' },
  { number: '6810', description: 'Datakostnad og programvare' },
  { number: '6900', description: 'Telefon og internett' },
  { number: '7000', description: 'Drivstoff og bilkostnad' },
  { number: '7140', description: 'Reisekostnad' },
  { number: '7320', description: 'Reklame og markedsføring' },
  { number: '7790', description: 'Annen driftskostnad' },
];

/** Filter the company's chart of accounts to active expense/asset accounts allowed for card booking. */
export function filterBookableCardExpenseAccounts(
  accounts: readonly LedgerAccount[],
  liabilityAccount?: string,
): LedgerAccount[] {
  return accounts.filter(
    (a) =>
      a.is_active &&
      (a.account_type === 'kostnad' || a.account_type === 'eiendel') &&
      a.number !== '2700' &&
      a.number !== '2710' &&
      a.number !== liabilityAccount &&
      !a.number.startsWith('83') &&
      !a.number.startsWith('88') &&
      !a.number.startsWith('89'),
  );
}

/** Parse a strictly positive 2-decimal NOK amount for card settlements or FX NOK overrides. */
export function parsePositiveCardNokAmount(raw: string): string | null {
  const parsed = parseNorwegianAmount(raw, { decimals: 2, emptyAsZero: false });
  if (parsed === null || parsed.startsWith('-')) return null;
  const ore = parseDecimalToOreBigInt(parsed);
  if (ore === null || ore <= 0n) return null;
  return formatOreBigInt(ore);
}

export type CardSettlementValidation =
  | {
      ok: true;
      value: {
        cardId: number;
        amount: string;
        settlement_date: string;
        description: string | null;
      };
    }
  | { ok: false; error: string };

/** Validate monthly corporate card settlement form values without float drift. */
export function validateCardSettlementDraft(input: {
  cardIdRaw: string;
  settlementDate: string;
  amountRaw: string;
  descriptionRaw: string;
}): CardSettlementValidation {
  const cardId = Number(input.cardIdRaw);
  const amount = parsePositiveCardNokAmount(input.amountRaw);
  const settlementDate = input.settlementDate.trim();
  if (!Number.isInteger(cardId) || cardId < 1 || !settlementDate || amount === null) {
    return {
      ok: false,
      error: t(
        'Oppgi firmakort, oppgjørsdato og et gyldig beløp over 0 kr.',
        'Specify corporate card, settlement date, and a valid amount greater than 0 NOK.',
      ),
    };
  }
  return {
    ok: true,
    value: {
      cardId,
      amount,
      settlement_date: settlementDate,
      description: input.descriptionRaw.trim() || null,
    },
  };
}

/** Filter already-loaded card transactions locally by merchant, description, card, holder, or amount. */
export function filterCardTransactionsLocally(
  transactions: readonly CardTransaction[],
  query: string,
): CardTransaction[] {
  const q = query.trim().toLowerCase();
  if (!q) return [...transactions];
  return transactions.filter((tx) =>
    `${tx.merchant} ${tx.description} ${tx.card_name} ${tx.holder_name} ${tx.amount}`
      .toLowerCase()
      .includes(q),
  );
}

/**
 * Return corporate cards eligible for monthly card settlement (2385 / 2xxx):
 * all active cards plus any deactivated card that still carries a non-zero
 * liability balance (so retiring a card never prevents settling its debt).
 */
export function settleableCorporateCards(cards: readonly CorporateCard[]): CorporateCard[] {
  const eligible = cards.filter((c) => c.active || parseOreBigInt(c.liability_balance) !== 0n);
  return eligible.length > 0 ? eligible : [...cards];
}

/** Format one corporate card `<option>` label. */
export function formatCardOptionLabel(
  card: Pick<CorporateCard, 'card_name' | 'last_four' | 'holder_name'> & { active?: boolean },
): string {
  const base = `${card.card_name} (${maskCardNumber(card.last_four)}) – ${card.holder_name}`;
  return card.active === false ? t(`${base} (deaktivert)`, `${base} (deactivated)`) : base;
}

/** Build a link to inspect a posted KORT voucher in /bilag/. */
export function kortVoucherUrl(voucherNo: string): string {
  const yearMatch = /^(\d{4})-/.exec(voucherNo);
  const params = new URLSearchParams({ journal: 'KORT', sok: voucherNo });
  if (yearMatch?.[1]) params.set('aar', yearMatch[1]);
  return `/bilag/?${params.toString()}`;
}

/** Suggest a sensible default Norwegian expense account & VAT code from merchant text. */
export function suggestBookingDefaults(
  tx: Pick<CardTransaction, 'merchant' | 'description' | 'currency'>,
  vatRegistered: boolean,
): { expenseAccount: string; taxCode: string } {
  const hay = `${tx.merchant} ${tx.description}`.toLowerCase();
  const isForeign = (tx.currency || '').trim().toUpperCase() !== 'NOK';

  if (/(openai|github|figma|aws|amazon web|vercel|cloudflare|slack|notion|linear|google cloud|microsoft|adobe|anthropic|dropbox|zoom)/.test(hay)) {
    return {
      expenseAccount: '6810',
      taxCode: vatRegistered ? (isForeign ? '86' : '1') : '0',
    };
  }
  if (/(sas|norwegian|widerøe|vy\b|flytoget|ruter|uber|bolt|taxi|hotell|hotel|scandic|thon|strawberry|comfort|clarion)/.test(hay)) {
    return {
      expenseAccount: '7140',
      taxCode: vatRegistered && !isForeign ? '13' : '0',
    };
  }
  if (/(circle k|uno-x|shell|esso|bompenger|autopass|fremtind|parkering|easypark|apcoa)/.test(hay)) {
    return {
      expenseAccount: '7000',
      taxCode: vatRegistered && !isForeign && !/(bompenger|autopass|fremtind)/.test(hay) ? '1' : '0',
    };
  }
  if (/(telenor|telia|ice|altibox|broadband|mobil|telefon)/.test(hay)) {
    return {
      expenseAccount: '6900',
      taxCode: vatRegistered && !isForeign ? '1' : '0',
    };
  }
  if (/(elkjøp|komplett|clas ohlson|staples|lyreco|ark|kontor)/.test(hay)) {
    return {
      expenseAccount: '6800',
      taxCode: vatRegistered && !isForeign ? '1' : '0',
    };
  }
  return {
    expenseAccount: '7790',
    taxCode: vatRegistered && !isForeign ? '1' : '0',
  };
}

function buildInlineField(labelText: string, control: HTMLElement): HTMLLabelElement {
  const lbl = document.createElement('label');
  lbl.className = 'field';
  const span = document.createElement('span');
  span.textContent = labelText;
  lbl.append(span, control);
  return lbl;
}

function panelErrMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** Paint company-wide corporate card KPI tiles and per-cardholder breakdown table. */
export function renderFirmakortSummary(summary: FirmakortSummary): void {
  const tiles: Array<[string, string, string]> = [
    [
      t('Uavstemte transaksjoner', 'Unreconciled transactions'),
      String(summary.unreconciled_count),
      kroner(summary.unreconciled_amount),
    ],
    [
      t('Mangler kvittering', 'Missing receipt'),
      String(summary.missing_receipt_count),
      kroner(summary.missing_receipt_amount),
    ],
    [
      t('Bokførte / matchede', 'Posted / matched'),
      `${summary.booked_count} / ${summary.matched_count}`,
      t(
        `${summary.active_cards} av ${summary.total_cards} kort aktive`,
        `${summary.active_cards} of ${summary.total_cards} cards active`,
      ),
    ],
    [
      t('Samlet kortgjeld (hovedbok)', 'Total card liability (GL)'),
      kroner(summary.total_liability_balance),
      summary.liability_accounts.map((a) => `${a.account_number}: ${kroner(a.balance)}`).join(' · ') ||
        t('Konto 2385', 'Account 2385'),
    ],
  ];

  el('#summary-kpis').replaceChildren(
    ...tiles.map(([label, value, sub]) => {
      const div = document.createElement('div');
      div.className = 'kpi-tile';
      const l = document.createElement('span');
      l.className = 'kpi-label';
      l.textContent = label;
      const v = document.createElement('span');
      v.className = 'kpi-value';
      v.textContent = value;
      const subEl = document.createElement('span');
      subEl.className = 'kpi-sub';
      subEl.textContent = sub;
      div.append(l, v, subEl);
      return div;
    }),
  );

  show(el('#cardholders-wrap'), summary.cardholders.length > 0);
  el('#cardholders-body').replaceChildren(
    ...summary.cardholders.map((ch) => {
      const tr = document.createElement('tr');
      const cardCell = cell(`${ch.card_name} (${maskCardNumber(ch.last_four)})`);
      cardCell.setAttribute('data-no-translate', '');
      const holderCell = cell(ch.holder_name);
      holderCell.setAttribute('data-no-translate', '');
      tr.append(
        cardCell,
        holderCell,
        cell(ch.liability_account),
        cell(`${ch.unreconciled_count} (${kroner(ch.unreconciled_amount)})`, true),
        cell(`${ch.missing_receipt_count} (${kroner(ch.missing_receipt_amount)})`, true),
        cell(kroner(ch.liability_balance), true),
      );
      return tr;
    }),
  );
}

export interface CardTxPanelDeps {
  company: Company;
  expenseAccounts: readonly LedgerAccount[];
  mayWrite: () => boolean;
  txStatus: HTMLElement;
  refreshAll: () => Promise<void>;
  onBusyChange?: (busy: boolean) => void;
}

/** Open the inline 1-click booking panel for an unreconciled card transaction. */
export function openCardBookPanel(
  host: HTMLDivElement,
  tx: CardTransaction,
  deps: CardTxPanelDeps,
): void {
  const panel = document.createElement('div');
  panel.className = 'inline-panel';
  const regOnTxDate = isVatRegisteredOnDate(deps.company, tx.tx_date);
  const defaults = suggestBookingDefaults(tx, regOnTxDate);

  const accSelect = document.createElement('select');
  const filteredPool = filterBookableCardExpenseAccounts(deps.expenseAccounts, tx.liability_account);
  const pool = filteredPool.length > 0 ? filteredPool : FALLBACK_CARD_EXPENSE_ACCOUNTS;
  for (const acc of pool) {
    const opt = document.createElement('option');
    opt.value = acc.number;
    opt.textContent = `${acc.number} ${translateText(acc.description)}`;
    accSelect.append(opt);
  }
  if (pool.some((a) => a.number === defaults.expenseAccount)) {
    accSelect.value = defaults.expenseAccount;
  }

  const vatSelect = document.createElement('select');
  const vatHint = document.createElement('p');
  vatHint.className = 'card-hint';
  vatHint.hidden = true;
  const syncVatHint = (): void => {
    const hint = reverseChargeHint(vatSelect.value);
    vatHint.textContent = hint ?? '';
    vatHint.hidden = hint === null;
  };
  const dateIn = document.createElement('input');
  dateIn.type = 'date';
  dateIn.value = tx.tx_date;

  const populateVatOptions = (effectiveDate: string, preferred?: string): void => {
    const prev = preferred ?? vatSelect.value;
    const allowed = allowedCardTaxCodes(deps.company, effectiveDate);
    vatSelect.replaceChildren(
      ...allowed.map((tc) => {
        const opt = document.createElement('option');
        opt.value = tc.code;
        opt.textContent = translateText(tc.label);
        return opt;
      }),
    );
    vatSelect.value = allowed.some((tc) => tc.code === prev) ? prev : '0';
    syncVatHint();
  };
  const isForeign = (tx.currency || 'NOK').trim().toUpperCase() !== 'NOK';
  const initialCode =
    !regOnTxDate &&
    deps.company.orgnr !== null &&
    defaults.taxCode === '0' &&
    isForeign &&
    defaults.expenseAccount === '6810'
      ? '87'
      : defaults.taxCode;
  populateVatOptions(tx.tx_date, initialCode);
  vatSelect.addEventListener('change', syncVatHint);
  dateIn.addEventListener('change', () => {
    populateVatOptions(dateIn.value || tx.tx_date);
  });

  const descIn = document.createElement('input');
  descIn.type = 'text';
  descIn.maxLength = 255;
  descIn.value = `${tx.merchant} – ${tx.description}`.slice(0, 255);

  let nokOverrideIn: HTMLInputElement | null = null;
  if (isForeign) {
    nokOverrideIn = document.createElement('input');
    nokOverrideIn.type = 'text';
    nokOverrideIn.inputMode = 'decimal';
    nokOverrideIn.placeholder =
      tx.foreign_amount !== null
        ? formatDecimalInput(tx.amount.replace(/^-/, ''), { minFractionDigitsIfNonInteger: 2 })
        : '0,00';
  }

  const receiptCheck = document.createElement('input');
  receiptCheck.type = 'checkbox';
  receiptCheck.checked = !tx.receipt_missing;
  const receiptLbl = document.createElement('label');
  receiptLbl.className = 'check';
  const receiptSpan = document.createElement('span');
  receiptSpan.textContent = t(
    'Kvittering er mottatt og kontrollert',
    'Receipt received and verified',
  );
  receiptLbl.append(receiptCheck, receiptSpan);

  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'button';
  confirmBtn.className = 'btn btn-primary btn-small';
  confirmBtn.textContent = t('Bekreft bokføring', 'Confirm posting');

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost btn-small';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', () => host.replaceChildren());

  let bookInFlight = false;
  confirmBtn.addEventListener('click', () => {
    if (bookInFlight || !deps.mayWrite()) return;
    let nokOverride: string | null = null;
    if (nokOverrideIn !== null) {
      const rawOverride = nokOverrideIn.value.trim();
      if (rawOverride !== '') {
        nokOverride = parsePositiveCardNokAmount(rawOverride);
        if (nokOverride === null) {
          setStatus(
            deps.txStatus,
            t(
              'Belastet beløp i NOK må være et gyldig beløp over 0 kr.',
              'Billed amount in NOK must be a valid amount greater than 0 NOK.',
            ),
          );
          return;
        }
      } else if (tx.foreign_amount === null) {
        setStatus(
          deps.txStatus,
          t(
            'Oppgi faktisk belastet beløp i NOK før bokføring av transaksjonen i utenlandsk valuta.',
            'Enter the actual billed amount in NOK before posting this foreign-currency transaction.',
          ),
        );
        return;
      }
    }
    bookInFlight = true;
    confirmBtn.disabled = true;
    deps.onBusyChange?.(true);
    clearStatus(deps.txStatus);
    void bookCardTransaction(deps.company.id, tx.id, {
      expense_account: accSelect.value,
      tax_code: vatSelect.value,
      posting_date: dateIn.value || null,
      description: descIn.value.trim() || null,
      receipt_received: receiptCheck.checked,
      ...(nokOverride !== null ? { nok_amount: nokOverride } : {}),
    })
      .then(async (res) => {
        host.replaceChildren();
        await refreshAfterWrite(
          deps.refreshAll,
          deps.txStatus,
          t(
            `Transaksjonen er bokført som bilag ${res.voucher_no} i journal ${res.journal}.`,
            `Transaction posted as voucher ${res.voucher_no} in journal ${res.journal}.`,
          ),
        );
      })
      .catch((err: unknown) => {
        bookInFlight = false;
        confirmBtn.disabled = false;
        deps.onBusyChange?.(false);
        setStatus(
          deps.txStatus,
          panelErrMessage(
            err,
            t('Kunne ikke bokføre korttransaksjonen.', 'Could not post the card transaction.'),
          ),
        );
      });
  });

  const grid = document.createElement('div');
  grid.className = 'form-grid';
  grid.append(
    buildInlineField(t('Kostnads-/eiendelskonto', 'Expense / asset account'), accSelect),
    buildInlineField(t('Mva-kode', 'VAT code'), vatSelect),
    buildInlineField(t('Bokføringsdato', 'Posting date'), dateIn),
    buildInlineField(t('Bilagstekst', 'Voucher description'), descIn),
  );
  if (nokOverrideIn !== null) {
    grid.append(
      buildInlineField(
        tx.foreign_amount === null
          ? t('Belastet beløp i NOK (påkrevd)', 'Billed amount in NOK (required)')
          : t('Faktisk belastet NOK (valgfritt)', 'Actual billed NOK (optional)'),
        nokOverrideIn,
      ),
    );
  }
  const acts = document.createElement('div');
  acts.className = 'actions';
  acts.append(confirmBtn, cancelBtn);
  panel.append(grid, vatHint, receiptLbl, acts);
  host.replaceChildren(panel);
}

/** Open the inline match-to-existing-voucher panel for a card transaction. */
export function openCardMatchPanel(
  host: HTMLDivElement,
  tx: CardTransaction,
  deps: Pick<CardTxPanelDeps, 'company' | 'mayWrite' | 'txStatus' | 'refreshAll' | 'onBusyChange'>,
): void {
  const panel = document.createElement('div');
  panel.className = 'inline-panel';

  const voucherIn = document.createElement('input');
  voucherIn.type = 'number';
  voucherIn.min = '1';
  voucherIn.placeholder = t('Bilags-ID fra bilagsregisteret', 'Voucher ID from voucher register');

  const receiptCheck = document.createElement('input');
  receiptCheck.type = 'checkbox';
  receiptCheck.checked = true;
  const receiptLbl = document.createElement('label');
  receiptLbl.className = 'check';
  const receiptSpan = document.createElement('span');
  receiptSpan.textContent = t('Marker kvittering som mottatt', 'Mark receipt as received');
  receiptLbl.append(receiptCheck, receiptSpan);

  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'button';
  confirmBtn.className = 'btn btn-primary btn-small';
  confirmBtn.textContent = t('Match mot bilag', 'Match to voucher');

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost btn-small';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', () => host.replaceChildren());

  let matchInFlight = false;
  confirmBtn.addEventListener('click', () => {
    if (matchInFlight || !deps.mayWrite()) return;
    const vid = Number(voucherIn.value);
    if (!Number.isInteger(vid) || vid < 1) {
      setStatus(deps.txStatus, t('Oppgi en gyldig bilags-ID.', 'Enter a valid voucher ID.'));
      return;
    }
    matchInFlight = true;
    confirmBtn.disabled = true;
    deps.onBusyChange?.(true);
    clearStatus(deps.txStatus);
    void matchCardTransaction(deps.company.id, tx.id, {
      voucher_id: vid,
      receipt_received: receiptCheck.checked,
    })
      .then(async () => {
        host.replaceChildren();
        await refreshAfterWrite(
          deps.refreshAll,
          deps.txStatus,
          t(
            'Korttransaksjonen er matchet mot eksisterende bilag.',
            'Card transaction matched to existing voucher.',
          ),
        );
      })
      .catch((err: unknown) => {
        matchInFlight = false;
        confirmBtn.disabled = false;
        deps.onBusyChange?.(false);
        setStatus(
          deps.txStatus,
          panelErrMessage(err, t('Kunne ikke matche mot bilaget.', 'Could not match to voucher.')),
        );
      });
  });

  const acts = document.createElement('div');
  acts.className = 'actions';
  acts.append(confirmBtn, cancelBtn);
  panel.append(buildInlineField(t('Bilags-ID', 'Voucher ID'), voucherIn), receiptLbl, acts);
  host.replaceChildren(panel);
}

/** Open the inline reversal panel for a directly booked card transaction. */
export function openCardReversePanel(
  host: HTMLDivElement,
  tx: CardTransaction,
  deps: Pick<CardTxPanelDeps, 'company' | 'mayWrite' | 'txStatus' | 'refreshAll' | 'onBusyChange'>,
): void {
  const panel = document.createElement('div');
  panel.className = 'inline-panel';

  const reasonIn = document.createElement('textarea');
  reasonIn.rows = 2;
  reasonIn.maxLength = 4000;
  reasonIn.placeholder = t(
    'Begrunnelse for reversering (minst 10 tegn, bokføringsforskriften § 5-12)',
    'Reason for reversal (at least 10 characters, Bookkeeping Regulation § 5-12)',
  );

  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'button';
  confirmBtn.className = 'btn btn-primary btn-small';
  confirmBtn.textContent = t('Bekreft reversering', 'Confirm reversal');

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost btn-small';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', () => host.replaceChildren());

  let revInFlight = false;
  confirmBtn.addEventListener('click', () => {
    if (revInFlight || !deps.mayWrite()) return;
    const reason = reasonIn.value.trim();
    if (reason.length < 10) {
      setStatus(
        deps.txStatus,
        t('Begrunnelsen må være minst 10 tegn.', 'Reason must be at least 10 characters.'),
      );
      return;
    }
    revInFlight = true;
    confirmBtn.disabled = true;
    deps.onBusyChange?.(true);
    clearStatus(deps.txStatus);
    void reverseCardTransaction(deps.company.id, tx.id, reason)
      .then(async (res) => {
        host.replaceChildren();
        await refreshAfterWrite(
          deps.refreshAll,
          deps.txStatus,
          t(
            `Bilaget er reversert (${res.voucher_no}) og transaksjonen er tilbake i uavstemt.`,
            `Voucher reversed (${res.voucher_no}) and transaction returned to unreconciled.`,
          ),
        );
      })
      .catch((err: unknown) => {
        revInFlight = false;
        confirmBtn.disabled = false;
        deps.onBusyChange?.(false);
        setStatus(
          deps.txStatus,
          panelErrMessage(err, t('Kunne ikke reversere bilaget.', 'Could not reverse voucher.')),
        );
      });
  });

  const acts = document.createElement('div');
  acts.className = 'actions';
  acts.append(confirmBtn, cancelBtn);
  panel.append(
    buildInlineField(t('Begrunnelse for reversering', 'Reason for reversal'), reasonIn),
    acts,
  );
  host.replaceChildren(panel);
}
