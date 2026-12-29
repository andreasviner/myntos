/**
 * «Who is to be paid?» for duty and freight that is booked with a declaration.
 *
 * A debt needs somebody it is owed to, or the supplier ledger and account 2400 say two
 * different things. The person picks a supplier, adds one, takes Tolletaten in one
 * press, or says they do not know yet. The amount then waits on 2990.
 */

import { createParty, listParties, type Company, type Party } from '../api';
import type { CustomsDeclaration } from '../api_skatt_ekstra';
import { createRequestSequence } from '../async_guards';
import { clearStatus, setStatus } from '../dom';
import { kroner } from '../format';
import { t } from '../i18n';
import {
  mountMottakQuickSupplier,
  normalizeOrgnrDigits,
  queryQuickSupplierRefs,
  type MottakQuickSupplierController,
} from '../mottak_quick_supplier';
import { costsLabel } from './customs_basis';
import {
  button,
  buttonRow,
  inlineForm,
  option,
  paragraph,
  selectField,
  statusLine,
} from './customs_dom';
import { errorMessage } from './shared';

/** As it is registered in Enhetsregisteret. */
export const TOLLETATEN = { name: 'Tolletaten', orgnr: '974761343' } as const;

export function suppliersByName(parties: readonly Party[]): Party[] {
  return parties
    .filter((party) => party.party_type === 'leverandor')
    .sort((a, b) => a.name.localeCompare(b.name, 'nb'));
}

/** Tolletaten among the company's suppliers, however the company registered it. */
export function findTolletaten(suppliers: readonly Party[]): Party | null {
  return (
    suppliers.find((party) => normalizeOrgnrDigits(party.orgnr ?? '') === TOLLETATEN.orgnr) ??
    suppliers.find((party) => party.name.trim().toLowerCase() === TOLLETATEN.name.toLowerCase()) ??
    null
  );
}

/** Book with this supplier, or with `null` when nobody knows yet. Resolves when it is done. */
type Book = (
  pressed: HTMLButtonElement,
  supplierId: number | null,
  status: HTMLElement,
) => Promise<void>;

/** One per page: the supplier list and the «Ny leverandør» panel move to the open question. */
export class CreditorQuestion {
  /** `null` until the list is read. */
  private suppliers: Party[] | null = null;
  private loading: Promise<void> = Promise.resolve();
  private readonly loadSeq = createRequestSequence();
  private busy = false;
  private readonly field: HTMLElement;
  private readonly select: HTMLSelectElement;
  private readonly newSupplier = queryQuickSupplierRefs('toll-');
  private readonly panel: MottakQuickSupplierController;
  private confirm = button('Bokfør', 'soft');

  constructor(private readonly company: () => Company) {
    [this.field, this.select] = selectField('Leverandør');
    this.panel = mountMottakQuickSupplier({
      ...this.newSupplier,
      getCompanyId: () => this.company().id,
      getSuppliers: () => this.suppliers ?? [],
      onCreatedOrMatched: (party) => {
        this.add(party);
        this.fill(party.id);
        this.confirm.focus();
      },
    });
  }

  /** The question for one declaration. `cancel` is the button that closes the line. */
  content(item: CustomsDeclaration, cancel: HTMLButtonElement, book: Book): HTMLElement[] {
    this.panel.reset();
    const status = statusLine();
    const confirm = button('Bokfør', 'soft');
    confirm.type = 'submit';
    this.confirm = confirm;
    const form = inlineForm(this.field, confirm, this.newSupplier.toggleBtn);
    const customs = button(TOLLETATEN.name, 'soft');
    const unknown = button('Vet ikke ennå', 'soft');

    this.select.onchange = () => clearStatus(status);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (this.busy || confirm.disabled) return;
      const rawSupplier = this.select.value.trim();
      const supplierId = /^\d+$/.test(rawSupplier) ? Number(rawSupplier) : NaN;
      if (!Number.isSafeInteger(supplierId) || supplierId < 1) {
        setStatus(
          status,
          t(
            'Velg hvem som skal ha betalt, eller trykk «Vet ikke ennå».',
            'Choose who is owed, or press “Do not know yet”.',
          ),
        );
        this.select.focus();
        return;
      }
      void book(confirm, supplierId, status);
    });
    customs.addEventListener('click', () => void this.bookOnCustoms(customs, book, status));
    unknown.addEventListener('click', () => {
      if (this.busy) return;
      void book(unknown, null, status);
    });

    this.suppliers = null;
    this.loading = this.load(status);
    const costs = `${kroner(item.freight_duty_nok)} i ${costsLabel(item)}`;
    const costsEn = `${kroner(item.freight_duty_nok)} in ${costsLabel(item)}`;
    return [
      paragraph(
        'toll-ask-title',
        t(`Hvem skal ha betalt ${costs}?`, `Who is owed the ${costsEn}?`),
      ),
      paragraph(
        'field-hint',
        t(
          'Vanligvis er det speditøren som sendte fakturaen. Betaler du toll rett til staten, er det Tolletaten. Svaret bokfører deklarasjonen.',
          'It is normally the forwarder who sent the invoice. If you pay duty straight to the state, it is Norwegian Customs. Your answer posts the declaration.',
        ),
      ),
      form,
      this.newSupplier.panel,
      buttonRow(customs, unknown, cancel),
      paragraph(
        'field-hint',
        t(
          'Velger du «Vet ikke ennå», står beløpet på konto 2990, Annen kortsiktig gjeld, til du reverserer bilaget her og bokfører på nytt med riktig leverandør.',
          'If you choose “Do not know yet”, the amount stays on account 2990, Other short-term liabilities, until you reverse the voucher here and post it again with the right supplier.',
        ),
      ),
      status,
    ];
  }

  private add(party: Party): void {
    const others = (this.suppliers ?? []).filter((known) => known.id !== party.id);
    this.suppliers = suppliersByName([...others, party]);
  }

  private fill(selected: number | null): void {
    const suppliers = this.suppliers ?? [];
    this.select.replaceChildren(
      option('', suppliers.length === 0 ? 'Ingen leverandører ennå' : 'Velg leverandør'),
      ...suppliers.map((party) => option(String(party.id), party.name)),
    );
    this.select.value = selected === null ? '' : String(selected);
  }

  private async load(status: HTMLElement): Promise<void> {
    const ticket = this.loadSeq.next();
    this.select.replaceChildren(option('', 'Henter leverandører …'));
    try {
      const loaded = suppliersByName(await listParties(this.company().id));
      if (!this.loadSeq.isCurrent(ticket)) return;
      this.suppliers = loaded;
    } catch (err) {
      if (!this.loadSeq.isCurrent(ticket)) return;
      setStatus(status, errorMessage(err, 'Kunne ikke hente leverandørene.'));
    }
    if (!this.loadSeq.isCurrent(ticket)) return;
    this.fill(null);
  }

  /** Tolletaten as a supplier, registered the first time it is needed. */
  private async bookOnCustoms(
    pressed: HTMLButtonElement,
    book: Book,
    status: HTMLElement,
  ): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    const controls = [
      ...((pressed.closest('.toll-ask') ?? pressed.parentElement)?.querySelectorAll<
        HTMLButtonElement | HTMLSelectElement | HTMLInputElement
      >('button, select, input') ?? [pressed]),
    ];
    for (const control of controls) control.disabled = true;
    try {
      // Without the list there is no telling whether Tolletaten is on it already.
      await this.loading;
      if (this.suppliers === null) await this.load(status);
      if (this.suppliers === null) return;
      let party = findTolletaten(this.suppliers);
      if (party === null) {
        party = await createParty(this.company().id, {
          party_type: 'leverandor',
          ...TOLLETATEN,
          country: 'NO',
        });
        this.add(party);
        this.fill(null);
      }
      await book(pressed, party.id, status);
    } catch (err) {
      setStatus(status, errorMessage(err, 'Kunne ikke registrere Tolletaten som leverandør.'));
    } finally {
      this.busy = false;
      for (const control of controls) control.disabled = false;
    }
  }
}
