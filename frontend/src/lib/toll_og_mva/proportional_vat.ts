/**
 * Tab 2 («Forholdsmessig mva-fradrag», mval. § 8-2) on `/toll-og-mva/`.
 *
 * Account 2400 (accounts payable) must always carry a supplier so the general
 * ledger and the supplier subledger agree. When the user types 2400, this
 * module reveals the same supplier picker and inline «Ny leverandør» flow
 * as Tab 1 (`customs_creditor.ts`), plus a 1-tap switch to 2990 when nobody
 * knows who is owed yet. It never forces or guesses a supplier.
 */

import { formatOreBigInt, parseDecimalToOreBigInt } from '../amount';
import { listParties, type Party } from '../api';
import {
  bookProportionalVat,
  previewProportionalVat,
  type PreviewLine,
  type ProportionalVatPayload,
} from '../api_skatt_ekstra';
import { createRequestSequence } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { kroner } from '../format';
import { t } from '../i18n';
import {
  mountMottakQuickSupplier,
  queryQuickSupplierRefs,
} from '../mottak_quick_supplier';
import { normalizeNorwegianDecimal } from '../number_parse';
import { validateDeductiblePercent } from '../skatt_ekstra';
import { option } from './customs_dom';
import { suppliersByName } from './customs_creditor';
import { errorMessage, type CustomsContext } from './shared';

export const PAYABLES_ACCOUNT = '2400';
export const TEMPORARY_DEBT_ACCOUNT = '2990';

export function requiresSupplierAccount(contraAccount: string, costAccount = ''): boolean {
  return contraAccount.trim() === PAYABLES_ACCOUNT || costAccount.trim() === PAYABLES_ACCOUNT;
}

export function canSwitchContraToTemporaryDebt(contraAccount: string): boolean {
  return contraAccount.trim() === PAYABLES_ACCOUNT;
}

export interface SupplierBoxVisibility {
  showBox: boolean;
  showUse2990: boolean;
  showNewSupplier: boolean;
}

export function supplierBoxVisibility(
  contraAccount: string,
  costAccount: string,
  mayWrite: boolean,
): SupplierBoxVisibility {
  const showBox = requiresSupplierAccount(contraAccount, costAccount);
  return {
    showBox,
    showUse2990: showBox && canSwitchContraToTemporaryDebt(contraAccount),
    showNewSupplier: showBox && mayWrite,
  };
}

export interface ProportionalVatFormValues {
  occurredOn: string;
  grossAmount: string;
  vatRatePercent: string;
  deductiblePercent: string;
  costAccountNumber: string;
  contraAccountNumber: string;
  description: string;
  supplierPartyId: string;
}

export type ProportionalVatBuildResult =
  | { payload: ProportionalVatPayload; error: null; focusSupplier: false }
  | { payload: null; error: string; focusSupplier: boolean };

export function buildProportionalVatPayload(
  values: ProportionalVatFormValues,
): ProportionalVatBuildResult {
  const grossOre = parseDecimalToOreBigInt(values.grossAmount, { emptyAsZero: false });
  if (grossOre === null || grossOre <= 0n) {
    return {
      payload: null,
      error: t('Oppgi et gyldig bruttobeløp i NOK.', 'Enter a valid gross amount in NOK.'),
      focusSupplier: false,
    };
  }
  const gross = formatOreBigInt(grossOre);
  const pctErr = validateDeductiblePercent(values.deductiblePercent);
  if (pctErr !== null) {
    return { payload: null, error: pctErr, focusSupplier: false };
  }
  const cost = values.costAccountNumber.trim() || '6300';
  const contra = values.contraAccountNumber.trim() || '1920';
  const needsSupplier = requiresSupplierAccount(contra, cost);
  let partyId: number | null = null;
  if (needsSupplier) {
    const rawParty = values.supplierPartyId.trim();
    const parsed = /^\d+$/.test(rawParty) ? Number(rawParty) : NaN;
    if (!Number.isSafeInteger(parsed) || parsed < 1) {
      return {
        payload: null,
        error: t(
          'Velg leverandør for konto 2400, eller bruk konto 2990 inntil videre.',
          'Choose a supplier for account 2400, or use account 2990 for now.',
        ),
        focusSupplier: true,
      };
    }
    partyId = parsed;
  }

  const payload: ProportionalVatPayload = {
    occurred_on: values.occurredOn,
    gross_amount: gross,
    vat_rate_percent: values.vatRatePercent || '25',
    deductible_percent: normalizeNorwegianDecimal(values.deductiblePercent, {
      decimals: 2,
      allowThousandsDot: false,
    }),
    cost_account_number: cost,
    contra_account_number: contra,
    description: values.description.trim() || t('Forholdsmessig mva-fradrag', 'Proportional VAT deduction'),
    ...(partyId !== null ? { party_id: partyId } : {}),
  };
  return { payload, error: null, focusSupplier: false };
}

export function supplierNameById(
  suppliers: readonly Party[] | null,
  partyId: number | null | undefined,
): string | null {
  if (suppliers === null || partyId === null || partyId === undefined) return null;
  return suppliers.find((party) => party.id === partyId)?.name ?? null;
}

export interface ProportionalVatHelpers {
  makeTile: (label: string, value: string) => HTMLElement;
  renderPreviewLines: (tbody: HTMLTableSectionElement, lines: PreviewLine[]) => void;
}

export interface ProportionalVatController {
  syncPermissions: () => void;
  setDefaultDate: (iso: string) => void;
}

export function initProportionalVat(
  ctx: CustomsContext,
  helpers: ProportionalVatHelpers,
): ProportionalVatController {
  const form = el<HTMLFormElement>('#prop-form');
  const dateInput = el<HTMLInputElement>('#prop-date');
  const costInput = el<HTMLInputElement>('#prop-cost');
  const contraInput = el<HTMLInputElement>('#prop-contra');
  const supplierBox = el('#prop-supplier-box');
  const supplierSelect = el<HTMLSelectElement>('#prop-supplier-select');
  const use2990Btn = el<HTMLButtonElement>('#prop-use-2990-btn');
  const use2990Hint = el('#prop-use-2990-hint');
  const statusNode = el('#prop-status');
  const previewBtn = el<HTMLButtonElement>('#prop-preview-btn');
  const reviewCard = el('#prop-review-card');
  const summaryNode = el('#prop-summary');
  const previewLinesBody = el<HTMLTableSectionElement>('#prop-preview-lines');
  const bookActions = el('#prop-book-actions');
  const bookBtn = el<HTMLButtonElement>('#prop-book-btn');

  const quickRefs = queryQuickSupplierRefs('prop-');
  const loadSeq = createRequestSequence();
  const previewSeq = createRequestSequence();

  let suppliers: Party[] | null = null;
  let loadedCompanyId: number | null = null;
  let lastPayload: ProportionalVatPayload | null = null;

  const clearPreview = (): void => {
    previewSeq.invalidate();
    lastPayload = null;
    show(reviewCard, false);
  };

  const fillSuppliers = (selectedId: string): void => {
    const list = suppliers ?? [];
    supplierSelect.replaceChildren(
      option(
        '',
        list.length === 0
          ? t('Ingen leverandører ennå', 'No suppliers yet')
          : t('Velg leverandør', 'Select supplier'),
      ),
      ...list.map((party) => option(String(party.id), party.name)),
    );
    supplierSelect.value =
      selectedId !== '' && list.some((party) => String(party.id) === selectedId)
        ? selectedId
        : '';
  };

  const loadSuppliers = async (force = false): Promise<void> => {
    const companyId = ctx.company().id;
    if (!force && suppliers !== null && loadedCompanyId === companyId) return;
    const ticket = loadSeq.next();
    const prevValue = supplierSelect.value;
    supplierSelect.replaceChildren(option('', t('Henter leverandører …', 'Loading suppliers …')));
    try {
      const loaded = suppliersByName(await listParties(companyId));
      if (!loadSeq.isCurrent(ticket)) return;
      suppliers = loaded;
      loadedCompanyId = companyId;
      fillSuppliers(prevValue);
    } catch (err) {
      if (!loadSeq.isCurrent(ticket)) return;
      setStatus(
        statusNode,
        errorMessage(err, t('Kunne ikke hente leverandørene.', 'Could not load the suppliers.')),
      );
      fillSuppliers('');
    }
  };

  const quickSupplier = mountMottakQuickSupplier({
    ...quickRefs,
    getCompanyId: () => ctx.company().id,
    getSuppliers: () => suppliers ?? [],
    onCreatedOrMatched: (party) => {
      const others = (suppliers ?? []).filter((known) => known.id !== party.id);
      suppliers = suppliersByName([...others, party]);
      loadedCompanyId = ctx.company().id;
      fillSuppliers(String(party.id));
      setStatus(statusNode, '');
      clearPreview();
      previewBtn.focus();
    },
  });

  const syncSupplierBox = (): void => {
    const vis = supplierBoxVisibility(contraInput.value, costInput.value, ctx.mayWrite());
    show(supplierBox, vis.showBox);
    show(use2990Btn, vis.showUse2990);
    show(use2990Hint, vis.showUse2990);
    show(quickRefs.toggleBtn, vis.showNewSupplier);
    if (vis.showBox) {
      void loadSuppliers();
    } else {
      quickSupplier.reset();
      supplierSelect.value = '';
    }
  };

  contraInput.addEventListener('input', () => {
    clearPreview();
    syncSupplierBox();
  });
  contraInput.addEventListener('change', () => {
    clearPreview();
    syncSupplierBox();
  });
  costInput.addEventListener('input', () => {
    clearPreview();
    syncSupplierBox();
  });
  costInput.addEventListener('change', () => {
    clearPreview();
    syncSupplierBox();
  });
  supplierSelect.addEventListener('change', () => {
    setStatus(statusNode, '');
    clearPreview();
  });
  form.addEventListener('input', (event) => {
    if (event.target === contraInput || event.target === costInput) return;
    if (lastPayload !== null) clearPreview();
  });
  form.addEventListener('change', (event) => {
    if (
      event.target === contraInput ||
      event.target === costInput ||
      event.target === supplierSelect
    ) {
      return;
    }
    if (lastPayload !== null) clearPreview();
  });

  use2990Btn.addEventListener('click', () => {
    contraInput.value = TEMPORARY_DEBT_ACCOUNT;
    setStatus(statusNode, '');
    clearPreview();
    syncSupplierBox();
    contraInput.focus();
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    setStatus(statusNode, '');
    const fd = new FormData(form);
    const built = buildProportionalVatPayload({
      occurredOn: String(fd.get('occurred_on') ?? dateInput.value),
      grossAmount: String(fd.get('gross_amount') ?? ''),
      vatRatePercent: String(fd.get('vat_rate_percent') ?? '25'),
      deductiblePercent: String(fd.get('deductible_percent') ?? ''),
      costAccountNumber: costInput.value,
      contraAccountNumber: contraInput.value,
      description: String(fd.get('description') ?? ''),
      supplierPartyId: supplierSelect.value,
    });
    if (built.error !== null) {
      setStatus(statusNode, built.error);
      if (built.focusSupplier) {
        syncSupplierBox();
        supplierSelect.focus();
      }
      return;
    }
    const ticket = previewSeq.next();
    previewBtn.disabled = true;
    try {
      const preview = await previewProportionalVat(ctx.company().id, built.payload);
      if (!previewSeq.isCurrent(ticket)) return;
      lastPayload = built.payload;
      const tiles = [
        helpers.makeTile(
          t('Fradragsberettiget netto', 'Deductible net'),
          kroner(preview.deductible_net),
        ),
        helpers.makeTile(
          t(
            `Fradragsberettiget mva (kode ${preview.input_tax_code})`,
            `Deductible VAT (code ${preview.input_tax_code})`,
          ),
          kroner(preview.deductible_vat),
        ),
        helpers.makeTile(
          t('Ikke fradragsberettiget kostnad', 'Non-deductible expense'),
          kroner(preview.non_deductible_gross),
        ),
        helpers.makeTile(t('Brutto totalt', 'Gross total'), kroner(preview.gross_amount)),
      ];
      const chosenName = supplierNameById(suppliers, built.payload.party_id);
      if (chosenName !== null) {
        tiles.push(helpers.makeTile(t('Leverandør', 'Supplier'), chosenName));
      }
      summaryNode.replaceChildren(...tiles);
      helpers.renderPreviewLines(previewLinesBody, preview.lines);
      show(reviewCard, true);
      show(bookActions, ctx.mayWrite());
    } catch (err) {
      if (!previewSeq.isCurrent(ticket)) return;
      setStatus(
        statusNode,
        errorMessage(
          err,
          t('Kunne ikke beregne forholdsmessig mva.', 'Could not calculate proportional VAT.'),
        ),
      );
    } finally {
      previewBtn.disabled = false;
    }
  });

  bookBtn.addEventListener('click', async () => {
    if (lastPayload === null || !ctx.mayWrite()) return;
    if (
      requiresSupplierAccount(lastPayload.contra_account_number, lastPayload.cost_account_number) &&
      (lastPayload.party_id === null || lastPayload.party_id === undefined)
    ) {
      setStatus(
        statusNode,
        t(
          'Velg leverandør for konto 2400, eller bruk konto 2990 inntil videre.',
          'Choose a supplier for account 2400, or use account 2990 for now.',
        ),
      );
      syncSupplierBox();
      supplierSelect.focus();
      return;
    }
    bookBtn.disabled = true;
    previewBtn.disabled = true;
    try {
      const booked = await bookProportionalVat(ctx.company().id, lastPayload);
      setStatus(
        statusNode,
        t(`Bokført som bilag ${booked.voucher_no}.`, `Posted as voucher ${booked.voucher_no}.`),
        'ok',
      );
      clearPreview();
    } catch (err) {
      setStatus(
        statusNode,
        errorMessage(err, t('Kunne ikke bokføre bilaget.', 'Could not post the voucher.')),
      );
    } finally {
      bookBtn.disabled = false;
      previewBtn.disabled = false;
    }
  });

  return {
    syncPermissions: () => {
      syncSupplierBox();
      show(bookActions, lastPayload !== null && ctx.mayWrite());
    },
    setDefaultDate: (iso: string) => {
      dateInput.value = iso;
    },
  };
}
