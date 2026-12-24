import type { CashFlowType, CompositeEntry, Direction, Party } from '../api';
import { normaliseAmount } from '../amount';
import { el, show } from '../dom';
import { formatDecimalInput, kroner } from '../format';
import { t } from '../i18n';
import { netOf } from '../lines';
import {
  amountLabelForTaxCode,
  fillTaxSelect,
  isVatOnlyTaxCode,
  narrowTaxSelect,
  taxCodeHint,
  vatOnlyHint,
} from '../taxcodes';
import {
  REVERSAL_GROUP,
  REVERSAL_PREFIX,
  activeDimensions,
  capitalised,
  currentDirection,
  option,
  selectedType,
  supportsPartialVatOverride,
  type KontantstromContext,
  type LineValues,
} from './state';

/** Feltene som bare gjelder én linje, og som skjules mens bilaget er delt opp. */
const SINGLE_ONLY = ['#direction-group', '#type-field', '#amount-field', '#tax-field'];

/** Balansekontoer for reskontrooppgjør (1500/2400): alltid uten mva og låst til egen konto. */
const SUBLEDGER_SETTLEMENT_ACCOUNTS = new Set(['1500', '2400']);

function isSubledgerEntry(entry: CashFlowType | undefined): boolean {
  return entry !== undefined && SUBLEDGER_SETTLEMENT_ACCOUNTS.has(entry.account_number);
}

export interface SplitLinesController {
  syncPaymentMethodGuard(): void;
  syncReverseChargeHint(): void;
  syncPartialVatVisibility(): void;
  fillTypes(): void;
  dimensionSelects(holder: HTMLElement, chosen: readonly number[], suffix?: string): void;
  chosenDimensions(holder: ParentNode): number[];
  openSplit(lines?: LineValues[]): void;
  closeSplit(): void;
  readCompositeLineValues(): LineValues[];
  compositeLines(): CompositeEntry['lines'] | string;
  applyType(): void;
  fillAccounts(entry: CashFlowType | undefined): void;
  movement(): Direction | null;
  preferredPartyType(): Party['party_type'];
}

export function createSplitLines(ctx: KontantstromContext): SplitLinesController {
  function syncPaymentMethodGuard(): void {
    const disallowsCard =
      ctx.typeSelect.value === 'kredittkort_oppgjor' ||
      ctx.typeSelect.value === 'kundefordring_oppgjor';
    const cardOpt = ctx.paymentMethodSelect.querySelector<HTMLOptionElement>(
      'option[value="kredittkort"]',
    );
    if (cardOpt !== null) {
      cardOpt.disabled = disallowsCard;
      cardOpt.hidden = disallowsCard;
    }
    if (disallowsCard && ctx.paymentMethodSelect.value === 'kredittkort') {
      ctx.paymentMethodSelect.value = 'bank';
    }
  }

  function syncReverseChargeHint(): void {
    const code = ctx.taxSelect.value;
    const hint = taxCodeHint(code);
    ctx.taxReverseHint.textContent = hint ?? '';
    show(ctx.taxReverseHint, hint !== null);
    ctx.amountLabelText.textContent = amountLabelForTaxCode(code);
  }

  function syncPartialVatVisibility(): void {
    const allowed = !ctx.splitting && supportsPartialVatOverride(ctx.catalogue, ctx.taxSelect.value);
    show(ctx.partialVatDetails, allowed);
    ctx.vatAmountInput.disabled = !allowed;
    if (!allowed) {
      ctx.vatAmountInput.value = '';
      ctx.partialVatDetails.open = false;
    }
    syncReverseChargeHint();
  }

  ctx.taxSelect.addEventListener('change', () => {
    syncPartialVatVisibility();
  });

  /**
   * Fill the category list for the direction, reversals in a group of their own.
   *
   * Sixteen refunds against twelve ways of earning money would otherwise bury
   * the ordinary case: someone registering a sale would scroll past "Refusjon:
   * leie av lokaler" to reach it. Only grouped, never hidden, since a refund is
   * exactly as valid a thing for money to be, and the same holds the other way
   * round for the six kreditnotaer on the money-out list.
   *
   * Which family lands here is read off `reverses` rather than off the code,
   * so a reversal added to the catalogue appears in its group without this
   * page being told about it.
   */
  function fillTypes(): void {
    const direction = currentDirection(ctx);
    if (direction === null) {
      // Ingen kategori og ingen mva-kode før retningen er kjent. Lista for
      // «inn» er salg, og den første med sin 25 % var det som sto her før.
      const waiting = option('', 'Velg penger inn eller ut først');
      waiting.disabled = true;
      ctx.typeSelect.replaceChildren(waiting);
      ctx.typeSelect.value = '';
      ctx.taxSelect.value = '';
      narrowTaxSelect(ctx.taxSelect, null);
      ctx.typeNote.textContent = '';
      syncReverseChargeHint();
      ctx.actions.syncRentVatPrompt?.();
      ctx.actions.syncAsWithdrawalHint?.();
      return;
    }
    const entries = ctx.catalogue.types.filter((entry) => entry.direction === direction);
    ctx.typeSelect.replaceChildren();

    const reversals = entries.filter((entry) => entry.reverses !== null);
    for (const entry of entries) {
      if (entry.reverses === null) ctx.typeSelect.append(option(entry.code, entry.label));
    }
    if (reversals.length > 0) {
      const group = document.createElement('optgroup');
      group.label = REVERSAL_GROUP[direction];
      for (const entry of reversals) {
        // The prefix is the group's job now, so the label reads as the thing
        // being reversed rather than repeating "Refusjon:" sixteen times.
        group.append(option(entry.code, capitalised(entry.label.replace(REVERSAL_PREFIX, ''))));
      }
      ctx.typeSelect.append(group);
    }
    // Nothing chosen until something chooses: the bilag, or the user. The first
    // entry used to be selected by default, so the form showed «Varekjøp» and
    // 25 % for the seconds a read took, which looked like the answer.
    const waiting = option('', 'Velg type');
    waiting.disabled = true;
    ctx.typeSelect.prepend(waiting);
    ctx.typeSelect.value = '';
    ctx.taxSelect.value = '';
    narrowTaxSelect(ctx.taxSelect, null);
    ctx.typeNote.textContent = '';
    syncReverseChargeHint();
    ctx.actions.syncRentVatPrompt?.();
    ctx.actions.syncAsWithdrawalHint?.();
  }

  /**
   * Hver linjes typeliste: alle typene, i begge retninger, i fire grupper.
   *
   * Begge retninger fordi linjene i ett oppgjør går hver sin vei: melken er
   * penger inn, trekkene er penger ut. Gruppene er de samme som i lista for én
   * linje, så en type heter det samme og står på samme sted begge steder.
   */
  function fillLineTypes(select: HTMLSelectElement): void {
    const waiting = option('', 'Velg type');
    waiting.disabled = true;
    select.replaceChildren(waiting);
    const groups: [string, CashFlowType[]][] = [
      [
        'Penger inn',
        ctx.catalogue.types.filter((entry) => entry.direction === 'inn' && entry.reverses === null),
      ],
      [
        'Penger ut',
        ctx.catalogue.types.filter((entry) => entry.direction === 'ut' && entry.reverses === null),
      ],
      [
        REVERSAL_GROUP.inn,
        ctx.catalogue.types.filter((entry) => entry.direction === 'inn' && entry.reverses !== null),
      ],
      [
        REVERSAL_GROUP.ut,
        ctx.catalogue.types.filter((entry) => entry.direction === 'ut' && entry.reverses !== null),
      ],
    ];
    for (const [label, entries] of groups) {
      if (entries.length === 0) continue;
      const group = document.createElement('optgroup');
      group.label = label;
      for (const entry of entries) {
        group.append(
          option(
            entry.code,
            entry.reverses === null
              ? entry.label
              : capitalised(entry.label.replace(REVERSAL_PREFIX, '')),
          ),
        );
      }
      select.append(group);
    }
    select.value = '';
  }

  /**
   * Ett valg per dimensjon i `holder`, med `chosen` valgt. En verdi som er
   * deaktivert vises bare når den alt står på føringen som rettes, så personen
   * ser den; backend sier fra hvis den sendes igjen.
   */
  function dimensionSelects(holder: HTMLElement, chosen: readonly number[], suffix = ''): void {
    holder.replaceChildren();
    for (const dimension of activeDimensions(ctx)) {
      const label = document.createElement('label');
      label.className = 'field';
      const text = document.createElement('span');
      text.textContent = dimension.description;
      const select = document.createElement('select');
      select.className = 'dimension-select';
      select.dataset.dimensionId = String(dimension.id);
      select.setAttribute('aria-label', `${dimension.description}${suffix}`);
      select.append(option('', 'Ingen'));
      for (const value of dimension.values) {
        if (!value.is_active && !chosen.includes(value.id)) continue;
        select.append(
          option(
            String(value.id),
            `${value.value} ${value.description}${value.is_active ? '' : ' (deaktivert)'}`,
          ),
        );
      }
      const picked = dimension.values.find((value) => chosen.includes(value.id));
      select.value = picked === undefined ? '' : String(picked.id);
      label.append(text, select);
      holder.append(label);
    }
  }

  /** Verdiene som er valgt i `holder`, som id-er til API-et. */
  function chosenDimensions(holder: ParentNode): number[] {
    return [...holder.querySelectorAll<HTMLSelectElement>('select.dimension-select')]
      .map((select) => Number(select.value))
      .filter((id) => id > 0);
  }

  /** Én linje i et oppdelt bilag: type, beløp inkl. mva, mva-kode, og en vei ut. */
  function addLine(values?: LineValues): HTMLLIElement {
    const item = document.createElement('li');
    item.className = 'line-item';
    const index = ctx.lineList.children.length + 1;

    const typeLabel = document.createElement('label');
    typeLabel.className = 'field line-type';
    const typeText = document.createElement('span');
    typeText.textContent = 'Hva gjaldt linjen?';
    const type = document.createElement('select');
    type.className = 'line-type-select';
    type.setAttribute('aria-label', `Type, linje ${index}`);
    fillLineTypes(type);
    typeLabel.append(typeText, type);

    const amountLabel = document.createElement('label');
    amountLabel.className = 'field';
    const amountText = document.createElement('span');
    amountText.textContent = 'Beløp inkl. mva';
    const amount = document.createElement('input');
    amount.type = 'text';
    amount.inputMode = 'decimal';
    amount.className = 'line-amount';
    amount.placeholder = '0,00';
    amount.setAttribute('aria-label', t(`Beløp, linje ${index}`, `Amount, line ${index}`));
    amountLabel.append(amountText, amount);

    const taxLabel = document.createElement('label');
    taxLabel.className = 'field';
    const taxText = document.createElement('span');
    taxText.textContent = 'Mva-kode';
    const tax = document.createElement('select');
    tax.className = 'line-tax';
    tax.setAttribute('aria-label', t(`Mva-kode, linje ${index}`, `VAT code, line ${index}`));
    fillTaxSelect(tax, ctx.catalogue.tax_codes);
    taxLabel.append(taxText, tax);

    // Konto, som for én linje: bare når typen har et alternativ av samme slag,
    // og da med typens egen konto valgt. Trekket i et slakteoppgjør skal mot
    // 3041, ikke mot melka på 3071 som typen foreslår.
    const accountLabel = document.createElement('label');
    accountLabel.className = 'field line-account';
    accountLabel.hidden = true;
    const accountText = document.createElement('span');
    accountText.textContent = 'Konto';
    const account = document.createElement('select');
    account.className = 'line-account-select';
    account.setAttribute('aria-label', t(`Konto, linje ${index}`, `Account, line ${index}`));
    accountLabel.append(accountText, account);

    const fillLineAccounts = (entry: CashFlowType | undefined): void => {
      account.replaceChildren();
      if (entry === undefined || entry.account_type == null || isSubledgerEntry(entry)) {
        accountLabel.hidden = true;
        return;
      }
      const own = ctx.catalogue.accounts.find(
        (candidate) => candidate.number === entry.account_number,
      );
      account.append(
        option(entry.account_number, `${entry.account_number}${own ? ` ${own.description}` : ''}`),
      );
      const others = ctx.catalogue.accounts.filter(
        (candidate) =>
          candidate.account_type === entry.account_type &&
          candidate.number !== entry.account_number,
      );
      for (const candidate of others) {
        account.append(option(candidate.number, `${candidate.number} ${candidate.description}`));
      }
      account.value = entry.account_number;
      accountLabel.hidden = others.length === 0;
    };

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn-link line-remove';
    remove.textContent = 'Fjern';
    remove.addEventListener('click', () => {
      item.remove();
      updateSum();
      ctx.actions.refreshCompactCard();
    });

    // Typens antakelse, som for én linje: et trekk føres mot salget, en andel
    // er en eiendel. Det er her den som fører, ser hvorfor beløpet havner der.
    const note = document.createElement('p');
    note.className = 'line-note';
    note.hidden = true;

    // Per linje: ett oppgjør kan høre til flere driftsgrener, melka til
    // melkeproduksjonen og kraftfôret kanskje til sauen.
    const dims = document.createElement('div');
    dims.className = 'line-dimensions';
    dimensionSelects(dims, values?.dimension_value_ids ?? [], `, linje ${index}`);
    dims.hidden = dims.childElementCount === 0;

    const syncLineVatUi = (): void => {
      const code = tax.value;
      amountText.textContent = amountLabelForTaxCode(code);
      amount.setAttribute(
        'aria-label',
        isVatOnlyTaxCode(code)
          ? t(`MVA-beløp, linje ${index}`, `VAT amount, line ${index}`)
          : t(`Beløp, linje ${index}`, `Amount, line ${index}`),
      );
      const vatHint = vatOnlyHint(code);
      if (vatHint !== null) {
        note.textContent = vatHint;
        note.hidden = false;
        return;
      }
      const chosen = ctx.catalogue.types.find((entry) => entry.code === type.value);
      note.textContent = chosen?.note ?? '';
      note.hidden = chosen === undefined || note.textContent === '';
    };

    type.addEventListener('change', () => {
      const chosen = ctx.catalogue.types.find((entry) => entry.code === type.value);
      if (chosen !== undefined) tax.value = chosen.default_tax_code;
      narrowTaxSelect(tax, chosen?.books_as ?? null, isSubledgerEntry(chosen));
      // En konto personen valgte for en annen type gjelder ikke denne.
      fillLineAccounts(chosen);
      syncLineVatUi();
      updateSum();
      ctx.actions.refreshCompactCard();
    });
    tax.addEventListener('change', () => {
      syncLineVatUi();
      ctx.actions.refreshCompactCard();
    });
    amount.addEventListener('input', () => {
      updateSum();
      ctx.actions.refreshCompactCard();
    });

    if (values !== undefined) {
      type.value = values.type_code;
      const chosen = ctx.catalogue.types.find((entry) => entry.code === values.type_code);
      amount.value = formatDecimalInput(values.gross_amount, { minFractionDigitsIfNonInteger: 2 });
      const resolvedTax =
        values.tax_code !== null && values.tax_code !== ''
          ? values.tax_code
          : (chosen?.default_tax_code ?? '');
      if (resolvedTax !== '') tax.value = resolvedTax;
      narrowTaxSelect(tax, chosen?.books_as ?? null, isSubledgerEntry(chosen));
      fillLineAccounts(chosen);
      if (
        values.account_number &&
        [...account.options].some((candidate) => candidate.value === values.account_number)
      ) {
        account.value = values.account_number;
        accountLabel.hidden = false;
      }
      // Teksten en linje ble ført med, når den ikke er bilagets egen. Uten eget
      // felt: den er sjelden, og en retting skal ikke miste den bare fordi
      // skjemaet ikke viser den.
      if (values.description) item.dataset.description = values.description;
    }
    syncLineVatUi();

    item.append(typeLabel, amountLabel, taxLabel, remove, accountLabel, dims, note);
    ctx.lineList.append(item);
    return item;
  }

  /** Linjene slik de står i skjemaet, uten å tolke noe. */
  function lineItems(): HTMLLIElement[] {
    return [...ctx.lineList.querySelectorAll<HTMLLIElement>(':scope > li')];
  }

  function readLines(): { amount: string; direction: Direction | null }[] {
    return lineItems().map((item) => {
      const code = item.querySelector<HTMLSelectElement>('select.line-type-select')?.value ?? '';
      const type = ctx.catalogue.types.find((entry) => entry.code === code);
      return {
        amount: item.querySelector<HTMLInputElement>('input.line-amount')?.value ?? '',
        direction: type?.direction ?? null,
      };
    });
  }

  /**
   * Hva linjene går i, mens de skrives: det er tallet som skal stemme med
   * kontoutskriften, og det er bedre å se at det ikke gjør det før bilaget er
   * ført enn etter.
   */
  function updateSum(): void {
    const net = netOf(readLines());
    ctx.actions.syncFormLabels();
    if (net.unreadable.length > 0) {
      ctx.linesSum.textContent =
        `Vi kan ikke lese beløpet på linje ${net.unreadable.map((i) => i + 1).join(', ')}. ` +
        'Skriv det med komma eller punktum foran ørene, som 1 250,50.';
      return;
    }
    if (net.direction === null) {
      ctx.linesSum.textContent = lineItems().some(
        (item) => (item.querySelector<HTMLInputElement>('input.line-amount')?.value ?? '') !== '',
      )
        ? 'Linjene går i null. Et bilag må flytte penger inn eller ut.'
        : '';
      return;
    }
    ctx.linesSum.textContent =
      `Til sammen ${kroner(net.amount)} ${net.direction === 'inn' ? 'inn på' : 'ut fra'} ` +
      'kontoen. Sjekk at det stemmer med det banken viser.';
  }

  /**
   * Over til linjer. Typen, beløpet og mva-koden som alt er valgt, blir første
   * linje, så det bilaget allerede foreslo ikke må skrives inn på nytt, og en
   * tom andre linje står klar.
   */
  function openSplit(lines?: LineValues[]): void {
    ctx.splitting = true;
    ctx.actions.hideCompactCard();
    ctx.lineList.replaceChildren();
    if (lines !== undefined && lines.length > 0) {
      for (const line of lines) addLine(line);
    } else {
      const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
      if (ctx.typeSelect.value !== '') {
        addLine({
          type_code: ctx.typeSelect.value,
          gross_amount: amount?.value ?? '',
          tax_code: ctx.taxSelect.value || null,
          dimension_value_ids: chosenDimensions(ctx.dimensionFields),
        });
      } else {
        addLine();
      }
      addLine();
    }
    setSingleFields(false);
    updateSum();
  }

  /** Tilbake til én linje, med det skjemaet hadde før det ble delt opp. */
  function closeSplit(): void {
    ctx.splitting = false;
    ctx.splitBySuggestion = false;
    ctx.splitByAnswer = false;
    ctx.lineList.replaceChildren();
    ctx.linesSum.textContent = '';
    setSingleFields(true);
    ctx.actions.syncFormLabels();
  }

  /** Les nåværende linjer fra skjemaet som `LineValues` (brukes bl.a. av kompakt visning). */
  function readCompositeLineValues(): LineValues[] {
    return lineItems().map((item) => {
      const typeCode = item.querySelector<HTMLSelectElement>('select.line-type-select')?.value ?? '';
      const rawAmount = item.querySelector<HTMLInputElement>('input.line-amount')?.value ?? '';
      const taxCode = item.querySelector<HTMLSelectElement>('select.line-tax')?.value ?? '';
      const account =
        item.querySelector<HTMLSelectElement>('select.line-account-select')?.value ?? '';
      return {
        type_code: typeCode,
        gross_amount: rawAmount,
        tax_code: taxCode || null,
        account_number: account || null,
        description: item.dataset.description ?? null,
        dimension_value_ids: chosenDimensions(item),
      };
    });
  }

  /**
   * Viser eller skjuler feltene for én linje, og slår dem av mens de er skjult:
   * et skjult felt som er påkrevd, stopper skjemaet uten å vise hvorfor, og et
   * avslått felt kommer ikke med i det som sendes.
   */
  function setSingleFields(visible: boolean): void {
    for (const selector of SINGLE_ONLY) show(el(selector), visible);
    show(ctx.splitRow, visible);
    show(ctx.linesBox, !visible);
    for (const input of ctx.form.querySelectorAll<HTMLInputElement>('input[name="direction"]')) {
      input.disabled = !visible;
    }
    ctx.typeSelect.disabled = !visible;
    ctx.taxSelect.disabled = !visible;
    ctx.accountSelect.disabled = !visible;
    show(ctx.dimensionFields, visible && activeDimensions(ctx).length > 0);
    const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
    if (amount !== null) amount.disabled = !visible;
    // Kontovalget for én linje vises bare når typen har et alternativ; det
    // bestemmer fillAccounts, og den får siste ord når skjemaet går tilbake.
    if (visible) {
      fillAccounts(selectedType(ctx));
    } else {
      show(el('#account-field'), false);
    }
    syncPartialVatVisibility();
    ctx.actions.syncRentVatPrompt?.();
    ctx.modeSwitch.hidden = ctx.editing !== null || !visible;
  }

  /** Linjene som det API-et vil ha dem, eller en setning om hva som mangler. */
  function compositeLines(): CompositeEntry['lines'] | string {
    const items = lineItems();
    if (items.length < 2) return 'Et oppdelt bilag trenger minst to linjer.';
    const lines: CompositeEntry['lines'] = [];
    for (const [index, item] of items.entries()) {
      const type = item.querySelector<HTMLSelectElement>('select.line-type-select')?.value ?? '';
      const raw = item.querySelector<HTMLInputElement>('input.line-amount')?.value ?? '';
      const tax = item.querySelector<HTMLSelectElement>('select.line-tax')?.value ?? '';
      const account =
        item.querySelector<HTMLSelectElement>('select.line-account-select')?.value ?? '';
      const own = ctx.catalogue.types.find((entry) => entry.code === type)?.account_number;
      if (type === '')
        return t(`Velg hva linje ${index + 1} gjaldt.`, `Choose what line ${index + 1} was for.`);
      const amount = normaliseAmount(raw);
      if (amount === null || amount === '0' || amount.startsWith('-') || Number(amount) === 0) {
        return t(
          `Skriv beløpet på linje ${index + 1}, større enn null.`,
          `Enter an amount greater than zero on line ${index + 1}.`,
        );
      }
      lines.push({
        type_code: type,
        gross_amount: amount,
        tax_code: tax || null,
        // Bare når personen valgte en annen konto enn typens egen.
        account_number: account !== '' && account !== own ? account : null,
        description: item.dataset.description ?? null,
        dimension_value_ids: chosenDimensions(item),
      });
    }
    return lines;
  }

  el<HTMLButtonElement>('#split-open').addEventListener('click', () => {
    ctx.splitBySuggestion = false;
    openSplit();
    ctx.lineList.querySelector<HTMLSelectElement>('li:last-child select')?.focus();
  });
  el<HTMLButtonElement>('#split-close').addEventListener('click', () => {
    closeSplit();
  });
  el<HTMLButtonElement>('#line-add').addEventListener('click', () => {
    addLine().querySelector('select')?.focus();
    updateSum();
  });

  /**
   * Hvilken vei pengene gikk: radioknappen for én linje, og det linjene går i
   * for et oppdelt bilag. Et melkeoppgjør er penger inn selv om tre av fire
   * linjer er trekk.
   */
  function movement(): Direction | null {
    return ctx.splitting ? netOf(readLines()).direction : currentDirection(ctx);
  }

  /** Which kind of party the money's direction implies: we pay suppliers. */
  function preferredPartyType(): Party['party_type'] {
    // Before a direction is known, a supplier: most bilag are purchases.
    return movement() === 'inn' ? 'kunde' : 'leverandor';
  }

  /**
   * Show the type's note, preselect the VAT code it assumes, and offer only the
   * codes for its side of the trade. Every way a type gets chosen comes through
   * here: the user, the bilag's proposal, an answer, an entry being corrected.
   */
  function applyType(): void {
    const entry = selectedType(ctx);
    ctx.typeNote.textContent = entry?.note ?? '';
    if (entry !== undefined) ctx.taxSelect.value = entry.default_tax_code;
    narrowTaxSelect(ctx.taxSelect, entry?.books_as ?? null, isSubledgerEntry(entry));
    fillAccounts(entry);
    syncPaymentMethodGuard();
    syncPartialVatVisibility();
    ctx.actions.syncRentVatPrompt?.();
  }

  /**
   * Typens egen konto først, så alle andre aktive kontoer av samme slag i
   * selskapets kontoplan. Bare samme slag: en kostnad flyttet over i balansen er
   * nettopp feilen en type finnes for å hindre, og backend nekter den også.
   */
  function fillAccounts(entry: CashFlowType | undefined): void {
    ctx.accountSelect.replaceChildren();
    if (entry === undefined || entry.account_type == null || isSubledgerEntry(entry)) {
      show(el('#account-field'), false);
      return;
    }
    const own = ctx.catalogue.accounts.find((account) => account.number === entry.account_number);
    ctx.accountSelect.append(
      option(entry.account_number, `${entry.account_number}${own ? ` ${own.description}` : ''}`),
    );
    const others = ctx.catalogue.accounts.filter(
      (account) =>
        account.account_type === entry.account_type && account.number !== entry.account_number,
    );
    for (const account of others) {
      ctx.accountSelect.append(option(account.number, `${account.number} ${account.description}`));
    }
    ctx.accountSelect.value = entry.account_number;
    show(el('#account-field'), others.length > 0);
  }

  return {
    syncPaymentMethodGuard,
    syncReverseChargeHint,
    syncPartialVatVisibility,
    fillTypes,
    dimensionSelects,
    chosenDimensions,
    openSplit,
    closeSplit,
    readCompositeLineValues,
    compositeLines,
    applyType,
    fillAccounts,
    movement,
    preferredPartyType,
  };
}
