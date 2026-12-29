/**
 * The table of registered declarations on `/toll-og-mva/`, with what a person may have
 * to settle about one of them:
 *
 * - how much of a mixed «frakt og toll» amount is duty (the VAT basis is unknown until then),
 * - whether duty and freight are already booked from the forwarder's invoice, and if not,
 *   who is to be paid,
 * - a correction of the basis or the VAT code,
 * - for a booked one, whether it has to be reversed and booked again, and doing that.
 *
 * Each is a line under the declaration it is about.
 */

import {
  bookCustomsDeclaration,
  listCustomsDeclarations,
  reverseCustomsDeclaration,
  setCustomsVatBasis,
  type BookCustomsDeclarationPayload,
  type CustomsDeclaration,
  type CustomsMvaCode,
  type CustomsVatBasisPayload,
} from '../api_skatt_ekstra';
import { createRequestSequence, refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { CUSTOMS_CODE_OPTIONS, customsStatusLabel } from '../skatt_ekstra';
import { basisBreakdown, basisCorrection, costsLabel, isPositive } from './customs_basis';
import { CreditorQuestion } from './customs_creditor';
import {
  amountField,
  button,
  buttonRow,
  fillLine,
  inlineForm,
  lineUnder,
  option,
  paragraph,
  selectField,
  statusLine,
} from './customs_dom';
import { followUpNote } from './customs_followup';
import { noteLine, reversalLine } from './customs_reversal';
import { basisCell, errorMessage, type CustomsContext } from './shared';

class DeclarationTable {
  private readonly body = el<HTMLTableSectionElement>('#toll-rows');
  private readonly status = el('#toll-table-status');
  private readonly creditor: CreditorQuestion;
  private readonly loadSeq = createRequestSequence();
  /** The one line a press has opened, and the button that did. */
  private open: { opener: HTMLButtonElement; line: HTMLTableRowElement } | null = null;

  constructor(private readonly context: CustomsContext) {
    this.creditor = new CreditorQuestion(context.company);
  }

  /** Bound, because it is handed to the cards that write new declarations. */
  readonly load = async (throwOnError = false): Promise<void> => {
    if (!throwOnError) setStatus(this.status, '');
    await this.refresh(throwOnError);
  };

  private readonly refresh = async (throwOnError = false): Promise<void> => {
    const ticket = this.loadSeq.next();
    try {
      const items = await listCustomsDeclarations(this.context.company().id, {
        year: this.context.year(),
      });
      if (!this.loadSeq.isCurrent(ticket)) return;
      show(el('#toll-empty'), items.length === 0);
      this.open = null;
      this.body.replaceChildren(...items.flatMap((item) => this.rowsFor(item)));
    } catch (err) {
      if (!this.loadSeq.isCurrent(ticket)) return;
      if (throwOnError) throw err;
      setStatus(this.status, errorMessage(err, 'Kunne ikke hente tolldeklarasjoner.'));
    }
  };

  private rowsFor(item: CustomsDeclaration): HTMLTableRowElement[] {
    const row = document.createElement('tr');
    const unclear = item.vat_basis_source === 'uavklart';
    for (const text of [
      item.declaration_number,
      isoDate(item.declaration_date),
      item.supplier_name,
      item.mva_code,
    ]) {
      const cell = document.createElement('td');
      cell.textContent = text;
      row.append(cell);
    }
    row.append(
      basisCell(item.vat_basis_nok, basisBreakdown(item)),
      // The API's VAT on an unknown basis is on the value alone, and would read as an answer.
      basisCell(unclear ? null : item.vat_amount_nok, ''),
    );

    const statusCell = document.createElement('td');
    const badge = document.createElement('span');
    if (unclear) {
      badge.className = 'badge badge-warn';
      badge.textContent = 'Mangler svar';
    } else {
      badge.className = item.status === 'bokfort' ? 'badge badge-ok' : 'badge';
      badge.textContent = customsStatusLabel(item.status);
    }
    statusCell.append(badge);
    row.append(statusCell);

    const actions = document.createElement('td');
    row.append(actions);
    if (item.status === 'bokfort') return [row, ...this.bookedLines(item, actions)];
    if (!this.context.mayWrite()) {
      actions.textContent = '–';
      return [row];
    }
    if (unclear) {
      actions.textContent = 'Svar under';
      return [row, this.dutyQuestion(item)];
    }

    const book = button('Bokfør innførselsmva', 'ghost');
    const change = button('Endre grunnlag', 'ghost');
    actions.append(buttonRow(book, change));
    book.addEventListener('click', () => {
      if (isPositive(item.freight_duty_nok)) {
        this.toggle(book, () => this.costQuestion(item, book));
      } else {
        void this.book(item, book, {}, this.status);
      }
    });
    change.addEventListener('click', () => this.toggle(change, () => this.correction(item, change)));
    return [row];
  }

  /** The voucher and «Reverser», which sits in the note when there is one. */
  private bookedLines(item: CustomsDeclaration, actions: HTMLElement): HTMLTableRowElement[] {
    const voucher = document.createElement('span');
    voucher.textContent = `Bilag #${item.transaction_pk}`;
    actions.append(voucher);
    const note = followUpNote(item);
    if (!this.context.mayWrite()) return note === null ? [] : [noteLine(item, note, null)];
    const reverse = button('Reverser', note === null ? 'ghost' : 'soft');
    reverse.addEventListener('click', () => {
      this.toggle(reverse, () =>
        reversalLine(item, this.cancel(reverse), (reason, pressed, status) =>
          this.reverse(item, reason, pressed, status),
        ),
      );
    });
    if (note !== null) return [noteLine(item, note, reverse)];
    actions.replaceChildren(buttonRow(voucher, reverse));
    return [];
  }

  /** Open a line under the row `opener` is in, or close it when it is the one open. */
  private toggle(opener: HTMLButtonElement, build: () => HTMLTableRowElement): void {
    const wasOpen = this.open?.opener === opener;
    this.close();
    if (wasOpen) return;
    const line = build();
    opener.closest('tr')?.after(line);
    opener.setAttribute('aria-expanded', 'true');
    opener.setAttribute('aria-controls', line.id);
    this.open = { opener, line };
    line.querySelector<HTMLElement>('button, select, input')?.focus();
  }

  private close(): void {
    if (this.open === null) return;
    this.open.line.remove();
    this.open.opener.removeAttribute('aria-expanded');
    this.open.opener.removeAttribute('aria-controls');
    this.open = null;
  }

  private cancel(opener: HTMLButtonElement): HTMLButtonElement {
    const node = button('Avbryt', 'ghost');
    node.addEventListener('click', () => {
      this.close();
      opener.focus();
    });
    return node;
  }

  /** «How much of it is duty?» Three answers in one press, or an amount. */
  private dutyQuestion(item: CustomsDeclaration): HTMLTableRowElement {
    const total = kroner(item.freight_duty_nok);
    const all = button('Alt er toll og avgifter', 'soft');
    const none = button('Alt er frakt', 'soft');
    const whole = button('Verdien er allerede hele grunnlaget', 'soft');
    const [field, input] = amountField('Bare noe av det er toll og avgifter (NOK)', '', '');
    const save = button('Lagre beløpet', 'ghost');
    save.type = 'submit';
    const form = inlineForm(field, save);
    const status = statusLine();
    const controls = [all, none, whole, save];

    all.addEventListener('click', () => {
      void this.answer(item, { import_charges_nok: item.freight_duty_nok }, controls, status);
    });
    none.addEventListener('click', () => {
      void this.answer(item, { import_charges_nok: '0' }, controls, status);
    });
    whole.addEventListener('click', () => {
      void this.answer(item, { vat_basis_nok: item.customs_value_nok }, controls, status);
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const typed = basisCorrection(item, {
        code: item.mva_code,
        charges: input.value,
        ownBasis: '',
      });
      if (!typed.ok) {
        setStatus(status, typed.error);
        return;
      }
      void this.answer(item, typed.value, controls, status);
    });

    return lineUnder(item, [
      paragraph(
        'toll-ask-title',
        t(
          `Hvor mye av ${total} i frakt og toll er toll og andre avgifter?`,
          `How much of the ${total} in freight and duty is duty and other charges?`,
        ),
      ),
      paragraph(
        'field-hint',
        t(
          `Toll og avgifter skal med i mva-grunnlaget sammen med verdien på ${kroner(item.customs_value_nok)}. Frakt skal ikke. Du finner tallet i rubrikk 47 i deklarasjonen.`,
          `Duty and charges belong in the VAT basis together with the value of ${kroner(item.customs_value_nok)}. Freight does not. The amount is in box 47 of the declaration.`,
        ),
      ),
      buttonRow(all, none, whole),
      form,
      status,
    ]);
  }

  /** «Is it on an invoice already?» Asked because booking it here too doubles the cost. */
  private costQuestion(item: CustomsDeclaration, opener: HTMLButtonElement): HTMLTableRowElement {
    const already = button('Ja, bokfør bare mva', 'soft');
    const here = button('Nei, før kostnaden også', 'soft');
    const status = statusLine();
    const costs = `${kroner(item.freight_duty_nok)} i ${costsLabel(item)}`;
    const costsEn = `${kroner(item.freight_duty_nok)} in ${costsLabel(item)}`;
    const line = lineUnder(item, [
      paragraph(
        'toll-ask-title',
        t(
          `Er ${costs} allerede ført fra fakturaen til speditøren eller Tolletaten?`,
          `Is ${costsEn} already posted from the invoice from the forwarder or Norwegian Customs?`,
        ),
      ),
      paragraph(
        'field-hint',
        t(
          'Svarer du nei, føres beløpet som kostnad, og du får spørsmål om hvem som skal ha betalt. Innførselsmva blir den samme uansett.',
          'If you answer no, the amount is posted as a cost, and you are asked who is owed. The import VAT is the same either way.',
        ),
      ),
      buttonRow(already, here, this.cancel(opener)),
      status,
    ]);
    already.addEventListener('click', () => {
      void this.book(item, already, { book_freight_duty: false }, status);
    });
    here.addEventListener('click', () => {
      fillLine(
        line,
        this.creditor.content(item, this.cancel(opener), (pressed, supplier, answered) =>
          this.book(
            item,
            pressed,
            supplier === null ? {} : { supplier_party_id: supplier },
            answered,
          ),
        ),
      );
      line.querySelector('select')?.focus();
    });
    return line;
  }

  private correction(item: CustomsDeclaration, opener: HTMLButtonElement): HTMLTableRowElement {
    const form = document.createElement('form');
    form.noValidate = true;
    const [codeField, code] = selectField('Mva-kode');
    code.append(...CUSTOMS_CODE_OPTIONS.map((choice) => option(choice.code, choice.label)));
    code.value = item.mva_code;
    const [chargesField, charges] = amountField(
      'Toll og andre avgifter (NOK)',
      item.import_charges_nok === null ? '' : formatDecimalInput(item.import_charges_nok),
      t(
        `Legges til verdien på ${kroner(item.customs_value_nok)}.`,
        `Added to the value of ${kroner(item.customs_value_nok)}.`,
      ),
    );
    const [ownField, own] = amountField(
      'Eget mva-grunnlag (NOK)',
      item.vat_basis_source === 'oppgitt' && item.vat_basis_nok !== null
        ? formatDecimalInput(item.vat_basis_nok)
        : '',
      'La feltet stå tomt for å bruke verdi pluss toll og avgifter.',
    );
    const fields = document.createElement('div');
    fields.className = 'field-row';
    fields.append(codeField, chargesField, ownField);
    const save = button('Lagre grunnlag', 'soft');
    save.type = 'submit';
    const status = statusLine();
    form.append(fields, buttonRow(save, this.cancel(opener)), status);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const typed = basisCorrection(item, {
        code: code.value as CustomsMvaCode,
        charges: charges.value,
        ownBasis: own.value,
      });
      if (!typed.ok) {
        setStatus(status, typed.error);
        return;
      }
      void this.answer(item, typed.value, [save], status);
    });
    return lineUnder(item, [form]);
  }

  private async answer(
    item: CustomsDeclaration,
    payload: CustomsVatBasisPayload,
    controls: HTMLButtonElement[],
    status: HTMLElement,
  ): Promise<void> {
    if (!this.context.mayWrite()) return;
    setStatus(status, '');
    for (const control of controls) control.disabled = true;
    try {
      const saved = await setCustomsVatBasis(this.context.company().id, item.id, payload);
      const basis = kroner(saved.vat_basis_nok ?? saved.customs_value_nok);
      const vat = kroner(saved.vat_amount_nok);
      await refreshAfterWrite(
        () => this.refresh(true),
        this.status,
        t(
          `Mva-grunnlaget for ${saved.declaration_number} er ${basis}, og innførselsmva er ${vat}.`,
          `The VAT basis for ${saved.declaration_number} is ${basis}, and the import VAT is ${vat}.`,
        ),
      );
    } catch (err) {
      setStatus(status, errorMessage(err, 'Kunne ikke lagre mva-grunnlaget.'));
      for (const control of controls) control.disabled = false;
    }
  }

  private async book(
    item: CustomsDeclaration,
    pressed: HTMLButtonElement,
    payload: BookCustomsDeclarationPayload,
    status: HTMLElement,
  ): Promise<void> {
    if (!this.context.mayWrite()) return;
    await this.write(pressed, 'Bokfører …', status, 'Kunne ikke bokføre tolldeklarasjonen.', async () => {
      const res = await bookCustomsDeclaration(this.context.company().id, item.id, payload);
      return `Deklarasjon ${item.declaration_number} bokført som bilag ${res.voucher_no}.`;
    });
  }

  private async reverse(
    item: CustomsDeclaration,
    reason: string,
    pressed: HTMLButtonElement,
    status: HTMLElement,
  ): Promise<void> {
    if (!this.context.mayWrite()) return;
    await this.write(pressed, 'Reverserer …', status, 'Kunne ikke reversere bilaget.', async () => {
      const res = await reverseCustomsDeclaration(this.context.company().id, item.id, reason);
      return t(
        `Deklarasjon ${item.declaration_number} er reversert med bilag ${res.reversal_voucher_no}. Du kan endre mva-grunnlaget og bokføre den på nytt.`,
        `Declaration ${item.declaration_number} is reversed by voucher ${res.reversal_voucher_no}. You can change the VAT basis and post it again.`,
      );
    });
  }

  /** Send a posting with the line it was pressed in locked, and say how it went. */
  private async write(
    pressed: HTMLButtonElement,
    busy: string,
    status: HTMLElement,
    failed: string,
    send: () => Promise<string>,
  ): Promise<void> {
    const label = pressed.textContent ?? '';
    const controls = [
      ...((pressed.closest('.toll-ask') ?? pressed.parentElement)?.querySelectorAll<
        HTMLButtonElement | HTMLSelectElement | HTMLInputElement
      >('button, select, input') ?? []),
    ];
    setStatus(status, '');
    for (const control of controls) control.disabled = true;
    pressed.textContent = busy;
    try {
      const done = await send();
      await refreshAfterWrite(() => this.refresh(true), this.status, done);
    } catch (err) {
      setStatus(status, errorMessage(err, failed));
    } finally {
      // Also after a success: the supplier list moves on to the next question.
      for (const control of controls) control.disabled = false;
      pressed.textContent = label;
    }
  }
}

/** The table's loader, for the page and for the cards that register declarations. */
export function initCustomsTable(
  context: CustomsContext,
): (throwOnError?: boolean) => Promise<void> {
  return new DeclarationTable(context).load;
}
