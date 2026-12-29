/**
 * Tax-wealth (formuesverdi) table and CRUD form for `/verdipapirer/`.
 */
import {
  ApiError,
  createFormueValuation,
  deleteFormueValuation,
  updateFormueValuation,
  type FormueAssetKind,
  type FormueValuation,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { kroner } from '../format';
import { t } from '../i18n';
import {
  assetKindLabel,
  oreToDecimalString,
  parseDecimalToOre,
  securityTypeLabel,
  validateKommuneNr,
} from '../verdipapirer';
import { cell, decimalInput, markNoTranslate, type VerdipapirContext } from './state';

export function syncAssetKindFields(): void {
  const kind = el<HTMLSelectElement>('#val-kind').value as FormueAssetKind;
  show(el('#val-kommune-wrap'), kind === 'eiendom');
  show(el('#val-gnr-wrap'), kind === 'eiendom');
  show(el('#val-security-wrap'), kind === 'verdipapir');
}

export function resetFormueForm(): void {
  el<HTMLInputElement>('#val-id').value = '';
  el<HTMLFormElement>('#formue-form').reset();
  el<HTMLInputElement>('#val-book').value = '0,00';
  el<HTMLInputElement>('#val-formue').value = '';
  el('#formue-form-summary').textContent = t('Registrer formuesverdi', 'Register wealth valuation');
  el('#val-save').textContent = t('Lagre formuesverdi', 'Save wealth valuation');
  show(el('#val-cancel'), false);
  syncAssetKindFields();
}

export function refreshSecuritySelect(ctx: VerdipapirContext): void {
  const select = el<HTMLSelectElement>('#val-security');
  const prev = select.value;
  const none = document.createElement('option');
  none.value = '';
  none.textContent = t('Ingen', 'None');
  select.replaceChildren(
    none,
    ...ctx.securities.map((sec) => {
      const option = document.createElement('option');
      option.value = String(sec.id);
      option.textContent = `${sec.name} (${securityTypeLabel(sec.security_type)})`;
      markNoTranslate(option);
      return option;
    }),
  );
  if (prev !== '') select.value = prev;
}

function editValuation(val: FormueValuation): void {
  el<HTMLInputElement>('#val-id').value = String(val.id);
  el<HTMLSelectElement>('#val-kind').value = val.asset_kind;
  el<HTMLInputElement>('#val-label').value = val.label;
  el<HTMLSelectElement>('#val-security').value =
    val.security_id === null ? '' : String(val.security_id);
  el<HTMLInputElement>('#val-kommune').value = val.kommune_nr ?? '';
  el<HTMLInputElement>('#val-gnr').value = val.gnr_bnr ?? '';
  el<HTMLInputElement>('#val-book').value = decimalInput(val.book_value);
  el<HTMLInputElement>('#val-formue').value = decimalInput(val.formue_value);
  el<HTMLInputElement>('#val-note').value = val.note ?? '';
  el('#formue-form-summary').textContent = t(`Rediger ${val.label}`, `Edit ${val.label}`);
  el('#val-save').textContent = t('Oppdater formuesverdi', 'Update wealth valuation');
  show(el('#val-cancel'), true);
  syncAssetKindFields();
  el<HTMLDetailsElement>('#formue-details').open = true;
  el('#formue-details').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

export function renderValuations(ctx: VerdipapirContext): void {
  el('#formue-year').textContent = String(ctx.year);
  const tbody = el<HTMLTableSectionElement>('#formue-body');
  const valStatus = el<HTMLParagraphElement>('#val-status');
  const writable = ctx.mayWrite();

  tbody.replaceChildren(
    ...ctx.valuations.map((val) => {
      const tr = document.createElement('tr');
      const place = [val.kommune_nr, val.gnr_bnr].filter(Boolean).join(' / ');
      const actions = document.createElement('td');
      actions.className = 'row-actions';
      if (writable) {
        const editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'btn-link';
        editBtn.textContent = t('Rediger', 'Edit');
        editBtn.addEventListener('click', () => editValuation(val));

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn-link';
        delBtn.textContent = t('Slett', 'Delete');
        delBtn.addEventListener('click', () => {
          if (delBtn.disabled || !ctx.mayWrite()) return;
          if (
            !window.confirm(
              t(
                `Slette formuesverdien «${val.label}»?`,
                `Delete wealth valuation "${val.label}"?`,
              ),
            )
          ) {
            return;
          }
          delBtn.disabled = true;
          void deleteFormueValuation(ctx.company.id, val.id)
            .then(() => {
              if (el<HTMLInputElement>('#val-id').value === String(val.id)) {
                resetFormueForm();
              }
              return refreshAfterWrite(
                () => ctx.refresh(),
                valStatus,
                t('Formuesverdien er slettet.', 'The wealth valuation has been deleted.'),
              );
            })
            .catch((error: unknown) => {
              delBtn.disabled = false;
              setStatus(
                valStatus,
                error instanceof ApiError
                  ? error.message
                  : t('Klarte ikke å slette formuesverdien.', 'Could not delete the wealth valuation.'),
              );
            });
        });
        actions.append(editBtn, delBtn);
      }

      const labelTd = cell(val.label);
      markNoTranslate(labelTd);
      const placeTd = cell(place);
      if (place) markNoTranslate(placeTd);
      tr.append(
        labelTd,
        cell(assetKindLabel(val.asset_kind)),
        placeTd,
        cell(kroner(val.book_value), 'num'),
        cell(kroner(val.formue_value), 'num'),
        actions,
      );
      return tr;
    }),
  );

  show(el('#formue-empty'), ctx.valuations.length === 0);
  show(el('#formue-details'), writable);
}

export function bindFormueForm(ctx: VerdipapirContext): void {
  const valForm = el<HTMLFormElement>('#formue-form');
  const valStatus = el<HTMLParagraphElement>('#val-status');

  el('#val-kind').addEventListener('change', syncAssetKindFields);
  el('#val-security').addEventListener('change', () => {
    const secId = Number(el<HTMLSelectElement>('#val-security').value);
    if (!Number.isInteger(secId) || secId <= 0) return;
    const sec = ctx.securities.find((s) => s.id === secId);
    if (!sec) return;
    const labelInput = el<HTMLInputElement>('#val-label');
    if (labelInput.value.trim() === '') labelInput.value = sec.name;
    const bookInput = el<HTMLInputElement>('#val-book');
    const curBookOre = parseDecimalToOre(bookInput.value);
    if (bookInput.value.trim() === '' || curBookOre === 0n) {
      bookInput.value = decimalInput(sec.book_value ?? sec.acquisition_cost);
    }
  });

  el('#val-cancel').addEventListener('click', () => {
    resetFormueForm();
    setStatus(valStatus, '');
  });

  valForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.mayWrite()) return;
    const saveBtn = el<HTMLButtonElement>('#val-save');
    if (saveBtn.disabled) return;
    setStatus(valStatus, '');
    const kind = el<HTMLSelectElement>('#val-kind').value as FormueAssetKind;
    const label = el<HTMLInputElement>('#val-label').value.trim();
    if (label === '') {
      setStatus(valStatus, t('Oppgi beskrivelse av eiendelen.', 'Enter a description of the asset.'));
      return;
    }
    const kommuneRaw = el<HTMLInputElement>('#val-kommune').value.trim();
    const kommuneErr = kind === 'eiendom' ? validateKommuneNr(kommuneRaw) : null;
    if (kommuneErr !== null) {
      setStatus(valStatus, kommuneErr);
      return;
    }
    const bookOre = parseDecimalToOre(el<HTMLInputElement>('#val-book').value);
    const formueOre = parseDecimalToOre(el<HTMLInputElement>('#val-formue').value);
    if (
      bookOre === null ||
      bookOre < 0n ||
      formueOre === null ||
      formueOre < 0n ||
      el<HTMLInputElement>('#val-formue').value.trim() === ''
    ) {
      setStatus(
        valStatus,
        t(
          'Oppgi gyldige beløp for bokført verdi og skattemessig formuesverdi.',
          'Enter valid amounts for book value and tax wealth value.',
        ),
      );
      return;
    }

    const secIdRaw = el<HTMLSelectElement>('#val-security').value;
    const payload = {
      tax_year: ctx.year,
      asset_kind: kind,
      security_id: kind === 'verdipapir' && secIdRaw !== '' ? Number(secIdRaw) : null,
      label,
      kommune_nr: kind === 'eiendom' && kommuneRaw !== '' ? kommuneRaw : null,
      gnr_bnr: kind === 'eiendom' ? el<HTMLInputElement>('#val-gnr').value.trim() || null : null,
      book_value: oreToDecimalString(bookOre),
      formue_value: oreToDecimalString(formueOre),
      note: el<HTMLInputElement>('#val-note').value.trim() || null,
    };

    const existingId = el<HTMLInputElement>('#val-id').value;
    saveBtn.disabled = true;
    const req =
      existingId === ''
        ? createFormueValuation(ctx.company.id, payload)
        : updateFormueValuation(ctx.company.id, Number(existingId), payload);

    void req
      .then(() => {
        resetFormueForm();
        return refreshAfterWrite(
          () => ctx.refresh(),
          valStatus,
          t('Formuesverdien er lagret.', 'The wealth valuation has been saved.'),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          valStatus,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å lagre formuesverdien.', 'Could not save the wealth valuation.'),
        );
      })
      .finally(() => {
        saveBtn.disabled = false;
      });
  });
}
