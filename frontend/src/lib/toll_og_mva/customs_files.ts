/** The two ways of registering a declaration on `/toll-og-mva/`: the form and a file. */

import {
  createCustomsDeclaration,
  importCustomsFile,
  type CustomsImportRow,
  type CustomsMvaCode,
} from '../api_skatt_ekstra';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { kroner, todayIso } from '../format';
import { t } from '../i18n';
import { basisPreview, declarationAmounts, importRowBreakdown, type TypedAmounts } from './customs_basis';
import { errorMessage, importRowBadge, importRowDetail, type CustomsContext } from './shared';

/** Matches backend `MAX_CUSTOMS_ZIP_TOTAL_BYTES` (20 MiB). */
const MAX_CUSTOMS_UPLOAD_BYTES = 20 * 1024 * 1024;

function typedAmounts(form: HTMLFormElement): TypedAmounts {
  const data = new FormData(form);
  const field = (name: string): string => String(data.get(name) ?? '');
  return {
    value: field('customs_value_nok'),
    charges: field('import_charges_nok'),
    freight: field('freight_nok'),
    ownBasis: field('vat_basis_nok'),
  };
}

function showBasisPreview(form: HTMLFormElement): void {
  const preview = el('#toll-basis-preview');
  preview.textContent = basisPreview(typedAmounts(form));
  show(preview, preview.textContent !== '');
}

async function register(
  context: CustomsContext,
  form: HTMLFormElement,
  reload: (throwOnError?: boolean) => Promise<void>,
): Promise<void> {
  const submitButton = el<HTMLButtonElement>('#toll-submit');
  if (!context.mayWrite() || submitButton.disabled) return;
  const statusNode = el('#toll-form-status');
  setStatus(statusNode, '');
  const amounts = declarationAmounts(typedAmounts(form));
  if (!amounts.ok) {
    setStatus(statusNode, amounts.error);
    return;
  }
  const data = new FormData(form);
  submitButton.disabled = true;
  try {
    const created = await createCustomsDeclaration(context.company().id, {
      declaration_number: String(data.get('declaration_number') ?? '').trim(),
      declaration_date: String(data.get('declaration_date') ?? ''),
      supplier_name: String(data.get('supplier_name') ?? '').trim(),
      currency: String(data.get('currency') ?? 'NOK')
        .trim()
        .toUpperCase(),
      mva_code: String(data.get('mva_code') ?? '81') as CustomsMvaCode,
      ...amounts.value,
    });
    form.reset();
    el<HTMLInputElement>('#toll-date').value = todayIso();
    showBasisPreview(form);
    await refreshAfterWrite(
      () => reload(true),
      statusNode,
      `Tolldeklarasjon ${created.declaration_number} registrert (mva ${kroner(created.vat_amount_nok)}).`,
    );
  } catch (err) {
    setStatus(statusNode, errorMessage(err, 'Kunne ikke registrere tolldeklarasjonen.'));
  } finally {
    submitButton.disabled = false;
  }
}

function importRowItem(row: CustomsImportRow): HTMLLIElement {
  const item = document.createElement('li');
  const label = document.createElement('span');
  label.append(document.createTextNode(`Rad ${row.row_number}: `));
  const decl = document.createElement('span');
  if (row.declaration_number) {
    decl.dataset.noTranslate = 'true';
    decl.textContent = row.declaration_number;
  } else {
    decl.textContent = '(mangler nr)';
  }
  label.append(decl);
  item.append(importRowBadge(row), label);

  const usable = row.status === 'preview' || row.status === 'imported';
  if (usable && row.vat_basis_nok !== null && row.vat_amount_nok !== null) {
    const amounts = document.createElement('span');
    amounts.className = 'row-amounts';
    amounts.textContent = t(
      `Mva-grunnlag ${kroner(row.vat_basis_nok)}, mva ${kroner(row.vat_amount_nok)}`,
      `VAT basis ${kroner(row.vat_basis_nok)}, VAT ${kroner(row.vat_amount_nok)}`,
    );
    item.append(amounts);
    const breakdown = importRowBreakdown(row);
    if (breakdown !== '') {
      const parts = document.createElement('span');
      parts.className = 'row-detail';
      parts.textContent = `(${breakdown})`;
      item.append(parts);
    }
  }
  const detail = importRowDetail(row);
  if (detail !== null) item.append(detail);
  return item;
}

async function runCustomsImport(
  context: CustomsContext,
  dryRun: boolean,
  reload: (throwOnError?: boolean) => Promise<void>,
): Promise<void> {
  const previewButton = el<HTMLButtonElement>('#toll-import-preview');
  const importButton = el<HTMLButtonElement>('#toll-import-submit');
  if (!context.mayWrite() || previewButton.disabled || importButton.disabled) return;
  const fileInput = el<HTMLInputElement>('#toll-import-file');
  const statusNode = el('#toll-import-status');
  const resultBox = el('#toll-import-result');
  setStatus(statusNode, '');
  const file = fileInput.files?.[0];
  if (!file) {
    setStatus(statusNode, 'Velg en XML-, CSV- eller ZIP-fil først.');
    return;
  }
  if (file.size === 0) {
    setStatus(statusNode, t('Filen er tom.', 'The file is empty.'));
    return;
  }
  if (file.size > MAX_CUSTOMS_UPLOAD_BYTES) {
    setStatus(
      statusNode,
      t(
        'Filen er større enn 20 MB og kan ikke lastes opp.',
        'The file exceeds 20 MB and cannot be uploaded.',
      ),
    );
    return;
  }
  previewButton.disabled = true;
  importButton.disabled = true;
  if (dryRun) {
    previewButton.textContent = 'Forhåndsviser …';
  } else {
    importButton.textContent = 'Importerer …';
  }
  let shouldReload = false;
  try {
    const code = el<HTMLSelectElement>('#toll-import-code').value as CustomsMvaCode;
    const res = await importCustomsFile(context.company().id, file, {
      defaultMvaCode: code,
      dryRun,
    });
    const message = dryRun
      ? `Forhåndsvisning (${res.source_format.toUpperCase()}): ${res.total_rows} rader, ${res.skipped_count} hoppet over, ${res.error_count} feil.`
      : `Importerte ${res.imported_count} tolldeklarasjoner (${res.skipped_count} hoppet over, ${res.error_count} feil).`;
    setStatus(statusNode, message, res.error_count === 0 ? 'ok' : 'error');
    const list = document.createElement('ul');
    list.className = 'import-row-list';
    list.replaceChildren(...res.rows.slice(0, 20).map(importRowItem));
    resultBox.replaceChildren(list);
    show(resultBox, res.rows.length > 0);
    shouldReload = !dryRun && res.imported_count > 0;
  } catch (err) {
    setStatus(statusNode, errorMessage(err, 'Kunne ikke lese Tolletaten-filen.'));
  } finally {
    previewButton.textContent = 'Forhåndsvis fil';
    importButton.textContent = 'Importer deklarasjoner';
    previewButton.disabled = false;
    importButton.disabled = false;
  }
  // Apart from the import itself, so a table that will not load never overwrites its receipt.
  if (shouldReload) await reload();
}

/** Wire up both cards. `reload` refreshes the declaration table after a write. */
export function initCustomsFiles(
  context: CustomsContext,
  reload: (throwOnError?: boolean) => Promise<void>,
): void {
  const form = el<HTMLFormElement>('#toll-form');
  form.addEventListener('input', () => showBasisPreview(form));
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    void register(context, form, reload);
  });
  el('#toll-import-preview').addEventListener(
    'click',
    () => void runCustomsImport(context, true, reload),
  );
  el<HTMLFormElement>('#toll-import-form').addEventListener('submit', (event) => {
    event.preventDefault();
    void runCustomsImport(context, false, reload);
  });
}
