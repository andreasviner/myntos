/**
 * Summary strip, owned securities table, and create/edit security form
 * for `/verdipapirer/`.
 */
import {
  ApiError,
  createSecurity,
  deleteSecurity,
  updateSecurity,
  type OwnedSecurity,
  type OwnedSecurityPatch,
  type SecurityType,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { kroner, orgnummer } from '../format';
import { t } from '../i18n';
import {
  computeFormueSummary,
  computeFritaksmetodenPreview,
  computeSecuritiesBookSummary,
  formatQuantity,
  isFritaksmetodenIneligibleType,
  normalizeNonNegativeQuantity,
  oreToDecimalString,
  parseApiDecimalToOre,
  parseDecimalToOre,
  securityTypeLabel,
  sumBrokerBalancesOre,
  validateOptionalOrgnr,
} from '../verdipapirer';
import { refreshSecuritySelect } from './render_formue';
import { cell, decimalInput, markNoTranslate, type VerdipapirContext } from './state';

function hasPostedTransactions(sec: OwnedSecurity): boolean {
  return (sec.transactions ?? []).some((tx) => tx.transaction_id !== null);
}

export function renderSummary(ctx: VerdipapirContext): void {
  const book = computeSecuritiesBookSummary(ctx.securities);
  const brokerSum = sumBrokerBalancesOre(ctx.overview?.broker_accounts ?? []);
  const yearFm = ctx.overview?.year_fritaksmetoden;
  const fallbackFm = computeFritaksmetodenPreview(ctx.securities);
  const fv = computeFormueSummary(ctx.valuations);

  el('#sum-book-sec').textContent = kroner(book.totalBookValue);
  const adjOre = parseApiDecimalToOre(book.totalAdjustment) ?? 0n;
  el('#sum-cost-hint').textContent =
    adjOre !== 0n
      ? t(`Kostpris: ${kroner(book.totalCost)}`, `Cost basis: ${kroner(book.totalCost)}`)
      : book.activeCount === 1
        ? t('1 aktiv post', '1 active holding')
        : t(`${book.activeCount} aktive poster`, `${book.activeCount} active holdings`);

  el('#sum-broker').textContent = kroner(oreToDecimalString(brokerSum.totalOre));
  el('#sum-broker-hint').textContent =
    brokerSum.count === 0
      ? t('Ingen 1960-konto ennå', 'No 1960 account yet')
      : brokerSum.count === 1
        ? t('1 megler-/utenlandsk konto', '1 brokerage/foreign account')
        : t(
            `${brokerSum.count} megler-/utenlandske kontoer`,
            `${brokerSum.count} brokerage/foreign accounts`,
          );

  const exemptDiv = yearFm ? yearFm.exempt_dividends : fallbackFm.exemptDividends;
  const threePct = yearFm ? yearFm.taxable_three_percent : fallbackFm.taxableThreePercent;
  const exemptGain = yearFm ? yearFm.exempt_realized_gain : fallbackFm.exemptRealizedGain;
  el('#sum-fm-year').textContent = String(ctx.year);
  el('#sum-exempt-div').textContent = kroner(exemptDiv);
  el('#sum-three-pct').textContent = t(
    `3 %-regel: ${kroner(threePct)} · Gevinst: ${kroner(exemptGain)}`,
    `3% rule: ${kroner(threePct)} · Gain: ${kroner(exemptGain)}`,
  );

  el('#sum-year').textContent = String(ctx.year);
  el('#sum-formue').textContent = kroner(fv.totalFormueValue);
  el('#sum-diff').textContent = t(
    `Bokført: ${kroner(fv.totalBookValue)} · Forskjell: ${kroner(fv.difference)}`,
    `Book: ${kroner(fv.totalBookValue)} · Diff: ${kroner(fv.difference)}`,
  );
}

function setLedgerFieldsLocked(locked: boolean): void {
  for (const id of ['#sec-account', '#sec-quantity', '#sec-cost', '#sec-dividends', '#sec-gain']) {
    el<HTMLInputElement>(id).disabled = locked;
  }
  show(el('#sec-ledger-lock-hint'), locked);
}

export function resetSecurityForm(): void {
  el<HTMLInputElement>('#sec-id').value = '';
  el<HTMLFormElement>('#security-form').reset();
  el<HTMLInputElement>('#sec-country').value = 'NO';
  el<HTMLInputElement>('#sec-account').value = '1350';
  el<HTMLInputElement>('#sec-quantity').value = '0';
  el<HTMLInputElement>('#sec-cost').value = '0,00';
  el<HTMLInputElement>('#sec-dividends').value = '0,00';
  el<HTMLInputElement>('#sec-gain').value = '0,00';
  // Rule 12 safe default: never silently opt into sktl. § 2-38 fritaksmetoden.
  el<HTMLInputElement>('#sec-fritak').checked = false;
  setLedgerFieldsLocked(false);
  el('#security-form-summary').textContent = t('Legg til verdipapir', 'Add security');
  el('#sec-save').textContent = t('Lagre verdipapir', 'Save security');
  show(el('#sec-cancel'), false);
}

export function editSecurity(sec: OwnedSecurity): void {
  el<HTMLInputElement>('#sec-id').value = String(sec.id);
  el<HTMLInputElement>('#sec-name').value = sec.name;
  el<HTMLSelectElement>('#sec-type').value = sec.security_type;
  el<HTMLInputElement>('#sec-orgnr').value = sec.orgnr ?? '';
  el<HTMLInputElement>('#sec-isin').value = sec.isin ?? '';
  el<HTMLInputElement>('#sec-country').value = sec.country_code;
  el<HTMLInputElement>('#sec-account').value = sec.account_code;
  el<HTMLSelectElement>('#sec-broker').value = sec.broker_account_number ?? '';
  el<HTMLInputElement>('#sec-quantity').value = formatQuantity(sec.quantity);
  el<HTMLInputElement>('#sec-cost').value = decimalInput(sec.acquisition_cost);
  el<HTMLInputElement>('#sec-dividends').value = decimalInput(sec.dividends_received);
  el<HTMLInputElement>('#sec-gain').value = decimalInput(sec.realized_gain_loss);
  el<HTMLInputElement>('#sec-acquired').value = sec.acquired_on ?? '';
  el<HTMLInputElement>('#sec-disposed').value = sec.disposed_on ?? '';
  el<HTMLInputElement>('#sec-fritak').checked = sec.fritaksmetoden_eligible;
  el<HTMLInputElement>('#sec-note').value = sec.note ?? '';
  setLedgerFieldsLocked(hasPostedTransactions(sec));
  el('#security-form-summary').textContent = t(`Rediger ${sec.name}`, `Edit ${sec.name}`);
  el('#sec-save').textContent = t('Oppdater verdipapir', 'Update security');
  show(el('#sec-cancel'), true);
  el<HTMLDetailsElement>('#security-details').open = true;
  el('#security-details').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

export function renderSecurities(ctx: VerdipapirContext): void {
  const tbody = el<HTMLTableSectionElement>('#securities-body');
  const secStatus = el<HTMLParagraphElement>('#sec-status');
  const writable = ctx.mayWrite();

  tbody.replaceChildren(
    ...ctx.securities.map((sec) => {
      const tr = document.createElement('tr');
      const nameCell = document.createElement('td');
      const strong = document.createElement('strong');
      strong.textContent = sec.name;
      markNoTranslate(strong);
      nameCell.append(strong);

      const subParts: string[] = [];
      if (sec.orgnr) subParts.push(`${t('Org.nr.', 'Org. no.')} ${orgnummer(sec.orgnr)}`);
      if (sec.isin) subParts.push(`ISIN ${sec.isin}`);
      if (sec.broker_account_number) {
        subParts.push(
          t(`Meglerkonto ${sec.broker_account_number}`, `Brokerage ${sec.broker_account_number}`),
        );
      }
      if (subParts.length > 0) {
        const sub = document.createElement('div');
        sub.className = 'muted small-sub';
        sub.textContent = subParts.join(' · ');
        markNoTranslate(sub);
        nameCell.append(sub);
      }

      const bookCell = document.createElement('td');
      bookCell.className = 'num';
      const bookVal = sec.book_value ?? sec.acquisition_cost;
      const bookSpan = document.createElement('span');
      bookSpan.textContent = kroner(bookVal);
      bookCell.append(bookSpan);
      const adjOre = parseApiDecimalToOre(sec.book_value_adjustment ?? '0') ?? 0n;
      if (adjOre !== 0n) {
        const costSub = document.createElement('div');
        costSub.className = 'muted small-sub';
        costSub.textContent = t(
          `Kost: ${kroner(sec.acquisition_cost)}`,
          `Cost: ${kroner(sec.acquisition_cost)}`,
        );
        bookCell.append(costSub);
      }

      const avgCostText =
        sec.average_cost_per_unit !== null && sec.average_cost_per_unit !== undefined
          ? kroner(sec.average_cost_per_unit)
          : '–';

      const txCount = sec.transactions?.length ?? 0;
      const posted = hasPostedTransactions(sec);
      const actions = document.createElement('td');
      actions.className = 'row-actions';

      const mkBtn = (label: string, onClick: () => void, extraClass = 'btn-link'): HTMLButtonElement => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = extraClass;
        btn.textContent = label;
        btn.addEventListener('click', onClick);
        return btn;
      };

      if (writable) {
        actions.append(
          mkBtn(t('Kjøp', 'Buy'), () => ctx.openSecurityDialog('kjop', sec), 'btn-link action-key'),
          mkBtn(t('Salg', 'Sell'), () => ctx.openSecurityDialog('salg', sec), 'btn-link action-key'),
          mkBtn(t('Utbytte', 'Dividend'), () => ctx.openSecurityDialog('utbytte', sec)),
          mkBtn(t('Verdi', 'Value'), () => ctx.openSecurityDialog('verdiendring', sec)),
        );
      }
      if (txCount > 0) {
        actions.append(
          mkBtn(
            t(`Historikk (${txCount})`, `History (${txCount})`),
            () => ctx.openSecurityDialog('historikk', sec),
          ),
        );
      }
      if (writable) {
        actions.append(mkBtn(t('Rediger', 'Edit'), () => ctx.editSecurity(sec)));
        if (!posted) {
          const delBtn = mkBtn(t('Slett', 'Delete'), () => {
            if (delBtn.disabled || !ctx.mayWrite()) return;
            if (
              !window.confirm(
                t(`Slette verdipapiret «${sec.name}»?`, `Delete security "${sec.name}"?`),
              )
            ) {
              return;
            }
            delBtn.disabled = true;
            void deleteSecurity(ctx.company.id, sec.id)
              .then(() => {
                if (el<HTMLInputElement>('#sec-id').value === String(sec.id)) {
                  resetSecurityForm();
                }
                return refreshAfterWrite(
                  () => ctx.refresh(),
                  secStatus,
                  t('Verdipapiret er slettet.', 'The security has been deleted.'),
                );
              })
              .catch((error: unknown) => {
                delBtn.disabled = false;
                setStatus(
                  secStatus,
                  error instanceof ApiError
                    ? error.message
                    : t('Klarte ikke å slette verdipapiret.', 'Could not delete the security.'),
                );
              });
          });
          actions.append(delBtn);
        }
      }

      tr.append(
        nameCell,
        cell(securityTypeLabel(sec.security_type)),
        cell(sec.account_code),
        cell(formatQuantity(sec.quantity), 'num'),
        cell(avgCostText, 'num'),
        bookCell,
        cell(kroner(sec.dividends_received), 'num'),
        cell(kroner(sec.realized_gain_loss), 'num'),
        cell(sec.fritaksmetoden_eligible ? t('Ja', 'Yes') : t('Nei', 'No')),
        actions,
      );
      return tr;
    }),
  );

  show(el('#securities-empty'), ctx.securities.length === 0);
  show(el('#security-details'), writable);
  refreshSecuritySelect(ctx);
}

export function bindSecurityForm(ctx: VerdipapirContext): void {
  const secForm = el<HTMLFormElement>('#security-form');
  const secStatus = el<HTMLParagraphElement>('#sec-status');

  // Never auto-check fritaksmetoden on type change (Rule 12 safe default);
  // clear it if switching to debt types statutorily excluded under sktl. § 2-38.
  el<HTMLSelectElement>('#sec-type').addEventListener('change', () => {
    const chosen = el<HTMLSelectElement>('#sec-type').value as SecurityType;
    if (isFritaksmetodenIneligibleType(chosen)) {
      el<HTMLInputElement>('#sec-fritak').checked = false;
    }
  });

  el('#sec-cancel').addEventListener('click', () => {
    resetSecurityForm();
    setStatus(secStatus, '');
  });

  secForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.mayWrite()) return;
    const saveBtn = el<HTMLButtonElement>('#sec-save');
    if (saveBtn.disabled) return;
    setStatus(secStatus, '');
    const name = el<HTMLInputElement>('#sec-name').value.trim();
    if (name === '') {
      setStatus(secStatus, t('Oppgi navn på verdipapiret.', 'Enter the name of the security.'));
      return;
    }
    const orgnrRaw = el<HTMLInputElement>('#sec-orgnr').value.trim();
    const orgnrErr = validateOptionalOrgnr(orgnrRaw);
    if (orgnrErr !== null) {
      setStatus(secStatus, orgnrErr);
      return;
    }

    const existingId = el<HTMLInputElement>('#sec-id').value;
    const existing =
      existingId !== '' ? ctx.securities.find((s) => String(s.id) === existingId) : undefined;
    const locked = existing !== undefined && hasPostedTransactions(existing);

    let payload: OwnedSecurityPatch;
    if (locked) {
      payload = {
        security_type: el<HTMLSelectElement>('#sec-type').value as SecurityType,
        name,
        orgnr: orgnrRaw === '' ? null : orgnrRaw.replace(/\s+/g, ''),
        isin: el<HTMLInputElement>('#sec-isin').value.trim().toUpperCase() || null,
        country_code: (el<HTMLInputElement>('#sec-country').value.trim() || 'NO').toUpperCase(),
        broker_account_number: el<HTMLSelectElement>('#sec-broker').value || null,
        acquired_on: el<HTMLInputElement>('#sec-acquired').value || null,
        disposed_on: el<HTMLInputElement>('#sec-disposed').value || null,
        fritaksmetoden_eligible: el<HTMLInputElement>('#sec-fritak').checked,
        note: el<HTMLInputElement>('#sec-note').value.trim() || null,
      };
    } else {
      const costOre = parseDecimalToOre(el<HTMLInputElement>('#sec-cost').value);
      const divOre = parseDecimalToOre(el<HTMLInputElement>('#sec-dividends').value);
      const gainOre = parseDecimalToOre(el<HTMLInputElement>('#sec-gain').value);
      const qtyNorm = normalizeNonNegativeQuantity(el<HTMLInputElement>('#sec-quantity').value);
      if (
        costOre === null ||
        costOre < 0n ||
        divOre === null ||
        divOre < 0n ||
        gainOre === null ||
        qtyNorm === null
      ) {
        setStatus(
          secStatus,
          t(
            'Kontroller at antall og beløp er gyldige tall.',
            'Check that quantity and amounts are valid numbers.',
          ),
        );
        return;
      }
      payload = {
        security_type: el<HTMLSelectElement>('#sec-type').value as SecurityType,
        name,
        orgnr: orgnrRaw === '' ? null : orgnrRaw.replace(/\s+/g, ''),
        isin: el<HTMLInputElement>('#sec-isin').value.trim().toUpperCase() || null,
        country_code: (el<HTMLInputElement>('#sec-country').value.trim() || 'NO').toUpperCase(),
        account_code: el<HTMLInputElement>('#sec-account').value.trim() || '1350',
        broker_account_number: el<HTMLSelectElement>('#sec-broker').value || null,
        quantity: qtyNorm,
        acquisition_cost: oreToDecimalString(costOre),
        dividends_received: oreToDecimalString(divOre),
        realized_gain_loss: oreToDecimalString(gainOre),
        acquired_on: el<HTMLInputElement>('#sec-acquired').value || null,
        disposed_on: el<HTMLInputElement>('#sec-disposed').value || null,
        fritaksmetoden_eligible: el<HTMLInputElement>('#sec-fritak').checked,
        note: el<HTMLInputElement>('#sec-note').value.trim() || null,
      };
    }

    saveBtn.disabled = true;
    const req =
      existingId === ''
        ? createSecurity(ctx.company.id, {
            security_type: payload.security_type!,
            name: payload.name!,
            ...payload,
          })
        : updateSecurity(ctx.company.id, Number(existingId), payload);

    void req
      .then(() => {
        resetSecurityForm();
        return refreshAfterWrite(
          () => ctx.refresh(),
          secStatus,
          t('Verdipapiret er lagret.', 'The security has been saved.'),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          secStatus,
          error instanceof ApiError
            ? error.message
            : t('Klarte ikke å lagre verdipapiret.', 'Could not save the security.'),
        );
      })
      .finally(() => {
        saveBtn.disabled = false;
      });
  });
}
