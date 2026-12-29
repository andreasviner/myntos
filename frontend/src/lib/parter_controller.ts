/**
 * Interactive page controller extracted from `parter.astro`.
 *
 * Manages customer/supplier CRUD (including optional invoice email, customer
 * classification, and reference requirements), Brønnøysund register checks,
 * and attached archive documents.
 */

import {
  ApiError,
  checkPartiesRegisterBatch,
  checkPartyRegister,
  createParty,
  listArchiveDocuments,
  listParties,
  updateParty,
  type ArchiveDocument,
  type Company,
  type InvoiceLanguage,
  type Party,
  type RegisterCheckItem,
} from './api';
import { currentCompany, loadCompanies } from './company';
import { countryDisplayName, populateCountrySelect } from './countries';
import { createRequestSequence, refreshAfterWrite } from './async_guards';
import { el, setStatus, show } from './dom';
import { documentsButtonLabel, documentsFor, replaceFiled } from './dokumentarkiv';
import { buildDocumentPanel } from './dokumentpanel';
import { t } from './i18n';
import {
  customerClassificationBadge,
  customerTypeSelectValue,
  filterParties,
  parseCustomerTypeSelect,
  renderRegisterDetails,
} from './parter_page';
import { canInCompany, loadSession, redirectToLogin } from './session';

export function mountParterPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const formStatus = el<HTMLParagraphElement>('#form-status');
  const registerStatus = el<HTMLParagraphElement>('#register-status');
  const body = el<HTMLTableSectionElement>('#parties');
  const formCard = el<HTMLDivElement>('#form-card');
  const formTitle = el<HTMLHeadingElement>('#form-title');
  const form = el<HTMLFormElement>('#party-form');
  const submit = el<HTMLButtonElement>('#party-submit');
  const cancelEditBtn = el<HTMLButtonElement>('#party-cancel-edit');
  const editTypeHint = el<HTMLParagraphElement>('#edit-type-hint');
  const partyNameInput = el<HTMLInputElement>('#party-name');
  const partyOrgnrInput = el<HTMLInputElement>('#party-orgnr');
  const partyEmailInput = el<HTMLInputElement>('#party-email');
  const partyAddressInput = el<HTMLInputElement>('#party-address');
  const partyPostalCodeInput = el<HTMLInputElement>('#party-postal-code');
  const partyCityInput = el<HTMLInputElement>('#party-city');
  const partyCountrySelect = el<HTMLSelectElement>('#party-country');
  const partyCustomerTypeWrap = el<HTMLLabelElement>('#party-customer-type-wrap');
  const partyIsBusinessSelect = el<HTMLSelectElement>('#party-is-business');
  const partyInvoiceLangSelect = el<HTMLSelectElement>('#party-invoice-language');
  const invoiceRefBox = el<HTMLDetailsElement>('#party-invoice-ref');
  const partyDefaultRefInput = el<HTMLInputElement>('#party-default-reference');
  const partyDefaultOrderRefInput = el<HTMLInputElement>('#party-default-order-reference');
  const partyRefRequiredInput = el<HTMLInputElement>('#party-reference-required');
  const formMedMva = el<HTMLInputElement>('#form-med-mva');
  const orgnrCheckBtn = el<HTMLButtonElement>('#orgnr-check-btn');
  const orgnrCheckResult = el<HTMLDivElement>('#orgnr-check-result');
  const batchMedMva = el<HTMLInputElement>('#batch-med-mva');
  const batchCheckBtn = el<HTMLButtonElement>('#batch-check-btn');

  let company: Company;
  let currentParties: Party[] = [];
  let editingParty: Party | null = null;
  let visiblePartyCount = 0;
  let batchChecking = false;
  const registerResults = new Map<number, RegisterCheckItem>();
  const orgnrCheckSeq = createRequestSequence();
  const refreshSeq = createRequestSequence();
  // Document archive for the «Dokumenter» toggle on each party. null when
  // unavailable so the button stays hidden instead of showing a misleading empty list.
  let archiveDocs: ArchiveDocument[] | null = null;
  const openDocRows = new Set<number>();

  function mayWriteCustomer(): boolean {
    return (
      canInCompany(company, 'customers:write') || canInCompany(company, 'ledger:write')
    );
  }

  function mayWriteSupplier(): boolean {
    return canInCompany(company, 'ledger:write');
  }

  function mayWriteParty(party: Pick<Party, 'party_type'>): boolean {
    return party.party_type === 'leverandor' ? mayWriteSupplier() : mayWriteCustomer();
  }

  function canReadBooks(): boolean {
    return canInCompany(company, 'ledger:read');
  }

  function syncBatchCheckButton(): void {
    batchCheckBtn.disabled = batchChecking || !canReadBooks() || visiblePartyCount === 0;
  }

  populateCountrySelect(partyCountrySelect, 'NO');

  function formPartyType(): 'kunde' | 'leverandor' {
    return form.querySelector<HTMLInputElement>('input[name="party_type"]:checked')?.value ===
      'leverandor'
      ? 'leverandor'
      : 'kunde';
  }

  function syncInvoiceRefBox(): void {
    const isCustomer = formPartyType() === 'kunde';
    const hasOrgnr = partyOrgnrInput.value.trim() !== '';
    show(invoiceRefBox, isCustomer);
    show(partyCustomerTypeWrap, isCustomer && !hasOrgnr);
  }

  function resetInvoiceRefBox(): void {
    partyIsBusinessSelect.value = '';
    partyDefaultRefInput.value = '';
    partyDefaultOrderRefInput.value = '';
    partyRefRequiredInput.checked = false;
    invoiceRefBox.open = false;
    syncInvoiceRefBox();
  }

  for (const radio of form.querySelectorAll<HTMLInputElement>('input[name="party_type"]')) {
    radio.addEventListener('change', syncInvoiceRefBox);
  }
  partyOrgnrInput.addEventListener('input', syncInvoiceRefBox);

  function cell(value: string, className?: string, noTranslate = false): HTMLTableCellElement {
    const td = document.createElement('td');
    if (className !== undefined) td.className = className;
    if (noTranslate) td.setAttribute('data-no-translate', '');
    td.textContent = value;
    return td;
  }

  function blank(value: FormDataEntryValue | null): string | null {
    const text = String(value ?? '').trim();
    return text === '' ? null : text;
  }

  function addDocumentsToggle(
    party: Party,
    wrap: HTMLElement,
    row: HTMLTableRowElement,
  ): () => void {
    if (archiveDocs === null) return () => undefined;
    const filing = { party_id: party.id };
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-link';
    button.textContent = documentsButtonLabel(documentsFor(archiveDocs, filing).length);
    button.setAttribute('aria-expanded', 'false');

    const detail = document.createElement('tr');
    detail.className = 'detail-row doc-detail-row';
    const td = document.createElement('td');
    td.colSpan = 7;
    detail.append(td);

    const open = (): void => {
      td.replaceChildren(
        buildDocumentPanel({
          companyId: company.id,
          filing,
          documents: documentsFor(archiveDocs ?? [], filing),
          writable: mayWriteSupplier(),
          onChange: (docs) => {
            archiveDocs = replaceFiled(archiveDocs ?? [], filing, docs);
            button.textContent = documentsButtonLabel(docs.length);
          },
        }),
      );
      row.after(detail);
      button.setAttribute('aria-expanded', 'true');
    };

    button.addEventListener('click', () => {
      if (detail.isConnected) {
        openDocRows.delete(party.id);
        detail.remove();
        button.setAttribute('aria-expanded', 'false');
        return;
      }
      openDocRows.add(party.id);
      open();
    });
    wrap.append(button);
    return () => {
      if (openDocRows.has(party.id)) open();
    };
  }

  function render(parties: Party[]): void {
    currentParties = parties;
    const visible = filterParties(
      parties,
      el<HTMLInputElement>('#party-search').value,
      el<HTMLSelectElement>('#party-type-filter').value,
    );
    visiblePartyCount = visible.length;
    const readableBooks = canReadBooks();
    body.replaceChildren();
    for (const party of visible) {
      const row = document.createElement('tr');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent =
        party.party_type === 'kunde' ? t('Kunde', 'Customer') : t('Leverandør', 'Supplier');
      const type = document.createElement('td');
      type.append(badge);
      const classBadge = customerClassificationBadge(party);
      if (classBadge !== null) {
        const cb = document.createElement('span');
        cb.className = 'reg-badge tone-muted';
        cb.style.marginLeft = '0.35rem';
        cb.textContent = classBadge.label;
        cb.title = classBadge.title;
        type.append(cb);
      }
      if (party.invoice_language === 'en') {
        const langBadge = document.createElement('span');
        langBadge.className = 'reg-badge tone-muted';
        langBadge.style.marginLeft = '0.35rem';
        langBadge.textContent = 'EN';
        langBadge.title = t('Standard fakturaspråk: Engelsk', 'Default invoice language: English');
        type.append(langBadge);
      }
      if (party.reference_required === true) {
        const refBadge = document.createElement('span');
        refBadge.className = 'reg-badge tone-muted';
        refBadge.style.marginLeft = '0.35rem';
        refBadge.textContent = t('Krever ref.', 'Ref. required');
        refBadge.title = t(
          'Fakturaen kan ikke utstedes uten «Deres referanse» eller bestillingsnummer',
          'The invoice cannot be issued without "Your reference" or a PO number',
        );
        type.append(refBadge);
      }

      const nameTd = document.createElement('td');
      nameTd.setAttribute('data-no-translate', '');
      nameTd.textContent = party.name;
      if (party.email) {
        const emailSub = document.createElement('span');
        emailSub.className = 'party-email';
        emailSub.textContent = party.email;
        nameTd.append(emailSub);
      }

      const regCell = document.createElement('td');
      regCell.setAttribute('data-books-only', '');
      regCell.hidden = !readableBooks;
      if (readableBooks) {
        const checked = registerResults.get(party.id);
        if (checked !== undefined) {
          renderRegisterDetails(regCell, checked);
        } else if (party.orgnr === null) {
          const none = document.createElement('span');
          none.className = 'reg-badge tone-muted';
          none.textContent = t('Uten orgnr', 'No org. no.');
          regCell.append(none);
        } else {
          regCell.textContent = t('Ikke sjekket', 'Not checked');
        }
      }

      const actions = document.createElement('td');
      const actionsWrap = document.createElement('div');
      actionsWrap.className = 'row-actions';

      if (readableBooks && party.orgnr !== null) {
        const checkBtn = document.createElement('button');
        checkBtn.type = 'button';
        checkBtn.className = 'btn-link';
        checkBtn.textContent = t('Sjekk Brreg', 'Check Brreg');
        checkBtn.addEventListener('click', () => {
          void checkSingleParty(party, checkBtn);
        });
        actionsWrap.append(checkBtn);
      }

      const reopenDocuments = addDocumentsToggle(party, actionsWrap, row);

      if (mayWriteParty(party)) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn-link';
        button.textContent = t('Rediger', 'Edit');
        button.addEventListener('click', () => {
          startEdit(party);
        });
        actionsWrap.append(button);
      }
      actions.append(actionsWrap);

      const postalPlace = [party.postal_code, party.city].filter(Boolean).join(' ');
      const countryCode = (party.country || 'NO').toUpperCase();
      const addressParts = [
        party.address_line,
        postalPlace || null,
        countryCode !== 'NO' ? countryDisplayName(countryCode) : null,
      ].filter(Boolean);

      row.append(
        cell(party.party_id, undefined, true),
        nameTd,
        type,
        cell(party.orgnr ?? '-', undefined, true),
        cell(addressParts.join(', ') || '-', undefined, addressParts.length > 0),
        regCell,
        actions,
      );
      body.append(row);
      reopenDocuments();
    }
    show(el('#parties-empty'), visible.length === 0);
    syncBatchCheckButton();
  }

  el<HTMLInputElement>('#party-search').addEventListener('input', () => {
    render(currentParties);
  });
  el<HTMLSelectElement>('#party-type-filter').addEventListener('change', () => {
    render(currentParties);
  });

  async function checkSingleParty(party: Party, button: HTMLButtonElement): Promise<void> {
    if (!canReadBooks() || button.disabled) return;
    button.disabled = true;
    setStatus(registerStatus, '');
    try {
      const result = await checkPartyRegister(company.id, {
        party_pk: party.id,
        med_mva: batchMedMva.checked && party.party_type === 'leverandor',
      });
      registerResults.set(party.id, result);
      render(currentParties);
    } catch (error: unknown) {
      setStatus(
        registerStatus,
        error instanceof ApiError
          ? error.message
          : t('Registerkontrollen feilet.', 'Registry check failed.'),
      );
    } finally {
      button.disabled = false;
    }
  }

  async function runBatchRegisterCheck(): Promise<void> {
    if (!canReadBooks() || batchChecking) return;
    const visible = filterParties(
      currentParties,
      el<HTMLInputElement>('#party-search').value,
      el<HTMLSelectElement>('#party-type-filter').value,
    );
    const withOrgnr = visible.filter((party) => party.orgnr !== null);
    const targetParties = (withOrgnr.length > 0 ? withOrgnr : visible).slice(0, 50);
    const ids = targetParties.map((party) => party.id);
    if (ids.length === 0) return;
    batchChecking = true;
    syncBatchCheckButton();
    setStatus(registerStatus, '');
    try {
      const response = await checkPartiesRegisterBatch(company.id, ids, batchMedMva.checked);
      for (const item of response.results) {
        if (item.party_pk !== null) {
          registerResults.set(item.party_pk, item);
        }
      }
      render(currentParties);
      if (response.warning_count > 0) {
        setStatus(
          registerStatus,
          t(
            `Registerkontroll fullført for ${response.results.length} parter: ${response.warning_count} varsler funnet.`,
            `Registry check completed for ${response.results.length} parties: ${response.warning_count} warnings found.`,
          ),
        );
      } else if (response.unavailable_count > 0) {
        setStatus(
          registerStatus,
          t(
            `Brønnøysundregistrene var midlertidig utilgjengelig for ${response.unavailable_count} oppslag. Prøv igjen senere.`,
            `Brønnøysund Register Centre was temporarily unavailable for ${response.unavailable_count} lookups. Try again later.`,
          ),
        );
      } else {
        setStatus(
          registerStatus,
          t(
            `Registerkontroll fullført: ingen varsler for ${response.checked_count} kontrollerte organisasjonsnumre.`,
            `Registry check completed: no warnings for ${response.checked_count} checked organisation numbers.`,
          ),
          'ok',
        );
      }
    } catch (error: unknown) {
      setStatus(
        registerStatus,
        error instanceof ApiError
          ? error.message
          : t('Registerkontrollen feilet.', 'Registry check failed.'),
      );
    } finally {
      batchChecking = false;
      syncBatchCheckButton();
    }
  }

  async function checkFormOrgnr(): Promise<void> {
    if (!canReadBooks()) return;
    const rawOrgnr = partyOrgnrInput.value.trim();
    if (rawOrgnr === '') {
      setStatus(
        formStatus,
        t(
          'Skriv inn et 9-sifret organisasjonsnummer først.',
          'Enter a 9-digit organisation number first.',
        ),
      );
      show(orgnrCheckResult, false);
      return;
    }
    setStatus(formStatus, '');
    const ticket = orgnrCheckSeq.next();
    orgnrCheckBtn.disabled = true;
    try {
      const isSupplier =
        new FormData(form).get('party_type') === 'leverandor' || formMedMva.checked;
      const result = await checkPartyRegister(company.id, {
        orgnr: rawOrgnr,
        med_mva: isSupplier && formMedMva.checked,
      });
      if (!orgnrCheckSeq.isCurrent(ticket)) return;
      renderRegisterDetails(orgnrCheckResult, result);
      show(orgnrCheckResult, true);
      if (partyNameInput.value.trim() === '' && result.registered_name !== null) {
        partyNameInput.value = result.registered_name;
      }
    } catch (error: unknown) {
      if (!orgnrCheckSeq.isCurrent(ticket)) return;
      show(orgnrCheckResult, false);
      setStatus(
        formStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Vi fikk ikke sjekket organisasjonsnummeret.',
              'Could not check the organisation number.',
            ),
      );
    } finally {
      if (orgnrCheckSeq.isCurrent(ticket)) {
        orgnrCheckBtn.disabled = false;
      }
    }
  }

  function setTypeRadios(partyType: Party['party_type'], disabled: boolean): void {
    for (const radio of form.querySelectorAll<HTMLInputElement>('input[name="party_type"]')) {
      radio.checked = radio.value === partyType;
      radio.disabled = disabled;
    }
  }

  function startEdit(party: Party): void {
    if (submit.disabled || !mayWriteParty(party)) return;
    orgnrCheckSeq.invalidate();
    orgnrCheckBtn.disabled = false;
    editingParty = party;
    const typeLabel =
      party.party_type === 'kunde' ? t('kunde', 'customer') : t('leverandør', 'supplier');
    formTitle.textContent = t(
      `Rediger ${typeLabel} nr. ${party.party_id}`,
      `Edit ${typeLabel} no. ${party.party_id}`,
    );
    submit.textContent = t('Lagre endringer', 'Save changes');
    show(cancelEditBtn, true);
    show(editTypeHint, true);
    setTypeRadios(party.party_type, true);
    partyNameInput.value = party.name;
    partyOrgnrInput.value = party.orgnr ?? '';
    partyEmailInput.value = party.email ?? '';
    partyAddressInput.value = party.address_line ?? '';
    partyPostalCodeInput.value = party.postal_code ?? '';
    partyCityInput.value = party.city ?? '';
    populateCountrySelect(partyCountrySelect, party.country || 'NO');
    partyIsBusinessSelect.value = customerTypeSelectValue(party.is_business);
    partyInvoiceLangSelect.value = party.invoice_language ?? '';
    partyDefaultRefInput.value = party.default_buyer_reference ?? '';
    partyDefaultOrderRefInput.value = party.default_order_reference ?? '';
    partyRefRequiredInput.checked = party.reference_required === true;
    invoiceRefBox.open =
      partyDefaultRefInput.value !== '' ||
      partyDefaultOrderRefInput.value !== '' ||
      partyRefRequiredInput.checked;
    syncInvoiceRefBox();
    show(orgnrCheckResult, false);
    setStatus(formStatus, '');
    formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
    partyNameInput.focus();
  }

  function exitEditMode(): void {
    orgnrCheckSeq.invalidate();
    orgnrCheckBtn.disabled = false;
    editingParty = null;
    formTitle.textContent = t('Legg til', 'Add');
    submit.textContent = t('Lagre', 'Save');
    show(cancelEditBtn, false);
    show(editTypeHint, false);
    form.reset();
    partyEmailInput.value = '';
    setTypeRadios('kunde', false);
    populateCountrySelect(partyCountrySelect, 'NO');
    partyInvoiceLangSelect.value = '';
    resetInvoiceRefBox();
    show(orgnrCheckResult, false);
  }

  async function refresh(): Promise<void> {
    const ticket = refreshSeq.next();
    const [parties, archive] = await Promise.all([
      listParties(company.id),
      canReadBooks() ? listArchiveDocuments(company.id).catch(() => null) : Promise.resolve(null),
    ]);
    if (!refreshSeq.isCurrent(ticket)) return;
    archiveDocs = archive;
    render(parties);
  }

  cancelEditBtn.addEventListener('click', () => {
    exitEditMode();
    setStatus(formStatus, '');
  });

  orgnrCheckBtn.addEventListener('click', () => {
    void checkFormOrgnr();
  });

  batchCheckBtn.addEventListener('click', () => {
    void runBatchRegisterCheck();
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    if (editingParty !== null ? !mayWriteParty(editingParty) : !mayWriteCustomer()) return;
    const name = partyNameInput.value.trim();
    if (name === '') {
      setStatus(
        formStatus,
        t(
          'Skriv inn navn på kunden eller leverandøren.',
          'Enter the name of the customer or supplier.',
        ),
      );
      partyNameInput.focus();
      return;
    }
    const orgnr = blank(partyOrgnrInput.value);
    const email = blank(partyEmailInput.value);
    const addressLine = blank(partyAddressInput.value);
    const postalCode = blank(partyPostalCodeInput.value);
    const city = blank(partyCityInput.value);
    const country = (partyCountrySelect.value || 'NO').toUpperCase();
    const rawLang = partyInvoiceLangSelect.value;
    const invoiceLanguage: InvoiceLanguage | null =
      rawLang === 'nb' || rawLang === 'en' ? rawLang : null;
    const isCustomer =
      editingParty !== null ? editingParty.party_type === 'kunde' : formPartyType() === 'kunde';
    const referenceSettings = isCustomer
      ? {
          default_buyer_reference: blank(partyDefaultRefInput.value),
          default_order_reference: blank(partyDefaultOrderRefInput.value),
          reference_required: partyRefRequiredInput.checked,
          is_business: parseCustomerTypeSelect(partyIsBusinessSelect.value, orgnr !== null),
        }
      : {};

    submit.disabled = true;
    cancelEditBtn.disabled = true;
    setStatus(formStatus, '');

    if (editingParty !== null) {
      const targetId = editingParty.id;
      void updateParty(company.id, targetId, {
        name,
        orgnr,
        email,
        address_line: addressLine,
        postal_code: postalCode,
        city,
        country,
        invoice_language: invoiceLanguage,
        ...referenceSettings,
      })
        .then((updated) => {
          exitEditMode();
          return refreshAfterWrite(
            refresh,
            formStatus,
            t(
              `${updated.name} (nr. ${updated.party_id}) er oppdatert.`,
              `${updated.name} (no. ${updated.party_id}) has been updated.`,
            ),
          );
        })
        .catch((error: unknown) => {
          setStatus(
            formStatus,
            error instanceof ApiError
              ? error.message
              : t('Endringen feilet.', 'The change failed.'),
          );
        })
        .finally(() => {
          submit.disabled = false;
          cancelEditBtn.disabled = false;
        });
      return;
    }

    const data = new FormData(form);
    void createParty(company.id, {
      party_type:
        mayWriteSupplier() && data.get('party_type') === 'leverandor' ? 'leverandor' : 'kunde',
      name,
      orgnr,
      email,
      address_line: addressLine,
      postal_code: postalCode,
      city,
      country,
      invoice_language: invoiceLanguage,
      ...referenceSettings,
    })
      .then((party) => {
        orgnrCheckSeq.invalidate();
        orgnrCheckBtn.disabled = false;
        form.reset();
        partyEmailInput.value = '';
        populateCountrySelect(partyCountrySelect, 'NO');
        partyInvoiceLangSelect.value = '';
        resetInvoiceRefBox();
        show(orgnrCheckResult, false);
        return refreshAfterWrite(
          refresh,
          formStatus,
          t(
            `${party.name} er lagret som nr. ${party.party_id}.`,
            `${party.name} has been saved as no. ${party.party_id}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          formStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke lagret.', 'Could not save.'),
        );
      })
      .finally(() => {
        submit.disabled = false;
        cancelEditBtn.disabled = false;
      });
  });

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const current = currentCompany(companies);
      if (current === undefined) return;
      company = current;

      el('#company-name').textContent = company.name;
      if (!canReadBooks()) {
        setTypeRadios('kunde', false);
        el<HTMLSelectElement>('#party-type-filter').value = 'kunde';
      }
      show(el('#form-card'), mayWriteCustomer());
      show(el('#readonly'), !mayWriteCustomer());

      await refresh();
      el('#loading').hidden = true;
      el('#content').hidden = false;
    } catch (error: unknown) {
      el('#loading').hidden = true;
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke hentet listen.', 'Could not load the list.'),
      );
    }
  });
}
