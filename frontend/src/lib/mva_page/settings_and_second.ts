/**
 * MVA settings card, VAT registration dates, second melding (primærnæring +
 * alminnelig), and melding-tab switcher for `/mva/`.
 *
 * Extracted from `mva.astro` to keep the page module modular and enforce
 * fail-closed `organization:manage` permission checks on every write handler.
 */

import {
  ApiError,
  removeSecondMvaMelding,
  setSecondMvaMelding,
  updateCompany,
  updateMvaSettings,
  type Company,
  type MvaNaering,
  type MvaSettings,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate } from '../format';

export interface MvaSettingsHost {
  getCompany: () => Company;
  setCompany: (updated: Company) => void;
  getYear: () => number;
  getNaering: () => string | null;
  setNaering: (next: string | null) => void;
  mayManage: () => boolean;
  onPeriodReset: () => void;
  onNaeringSwitch: (next: string | null) => void;
  refreshPostWrite: (skipAutoPoll?: boolean) => Promise<void>;
}

export interface MvaSettingsController {
  renderSettings: (settings: MvaSettings) => void;
  renderSecond: (settings: MvaSettings) => void;
  renderNaeringer: (naeringer: MvaNaering[]) => void;
}

function fillSelect(
  select: HTMLSelectElement,
  choices: { value: string; label: string }[],
  value: string,
): void {
  select.replaceChildren(
    ...choices.map((choice) => {
      const option = document.createElement('option');
      option.value = choice.value;
      option.textContent = choice.label;
      return option;
    }),
  );
  select.value = value;
}

export function mountMvaSettings(host: MvaSettingsHost): MvaSettingsController {
  const settingsStatus = el<HTMLParagraphElement>('#settings-status');
  const periodTypeSelect = el<HTMLSelectElement>('#period-type');
  const categorySelect = el<HTMLSelectElement>('#category');
  const vatFromInput = el<HTMLInputElement>('#vat-registered-from');
  const vatFromClear = el<HTMLButtonElement>('#vat-from-clear');
  const vatUntilInput = el<HTMLInputElement>('#vat-registered-until');
  const vatUntilClear = el<HTMLButtonElement>('#vat-until-clear');
  const secondForm = el<HTMLFormElement>('#second-form');
  const secondStatus = el<HTMLParagraphElement>('#second-status');

  function renderSettings(settings: MvaSettings): void {
    const company = host.getCompany();
    const label = (choices: { value: string; label: string }[], value: string): string =>
      choices.find((choice) => choice.value === value)?.label ?? value;
    fillSelect(periodTypeSelect, settings.period_types, settings.period_type);
    fillSelect(categorySelect, settings.categories, settings.category);
    el('#period-type-text').textContent = label(settings.period_types, settings.period_type);
    el('#category-text').textContent = label(settings.categories, settings.category);
    // Et valg bare når det finnes et: bare en kategori å velge mellom er ikke et spørsmål.
    const manage = host.mayManage();
    show(periodTypeSelect, manage);
    show(el('#period-type-text'), !manage);
    show(categorySelect, manage && settings.categories.length > 1);
    show(el('#category-text'), !(manage && settings.categories.length > 1));
    vatFromInput.value = company.vat_registered_from ?? '';
    show(el('#vat-from-controls'), manage);
    show(vatFromClear, manage && company.vat_registered_from !== null);
    show(el('#vat-from-text'), !manage);
    el('#vat-from-text').textContent =
      company.vat_registered_from === null
        ? 'Fra regnskapets start'
        : isoDate(company.vat_registered_from);
    vatUntilInput.value = company.vat_registered_until ?? '';
    show(el('#vat-until-controls'), manage);
    show(vatUntilClear, manage && company.vat_registered_until !== null);
    show(el('#vat-until-text'), !manage);
    el('#vat-until-text').textContent =
      company.vat_registered_until === null
        ? 'Ingen sluttdato'
        : isoDate(company.vat_registered_until);
  }

  function saveVatFrom(value: string | null): void {
    if (!host.mayManage()) return;
    const company = host.getCompany();
    vatFromInput.disabled = true;
    vatFromClear.disabled = true;
    void updateCompany(company.id, { vat_registered_from: value })
      .then((updated) => {
        host.setCompany(updated);
        return refreshAfterWrite(
          () => host.refreshPostWrite(),
          settingsStatus,
          value === null ? 'Registreringsdato fjernet.' : 'Registreringsdato lagret.',
        );
      })
      .catch((error: unknown) => {
        vatFromInput.value = host.getCompany().vat_registered_from ?? '';
        setStatus(
          settingsStatus,
          error instanceof ApiError ? error.message : 'Vi fikk ikke lagret registreringsdatoen.',
        );
      })
      .finally(() => {
        vatFromInput.disabled = false;
        vatFromClear.disabled = false;
      });
  }

  function saveVatUntil(value: string | null): void {
    if (!host.mayManage()) return;
    const company = host.getCompany();
    vatUntilInput.disabled = true;
    vatUntilClear.disabled = true;
    void updateCompany(company.id, { vat_registered_until: value })
      .then((updated) => {
        host.setCompany(updated);
        return refreshAfterWrite(
          () => host.refreshPostWrite(),
          settingsStatus,
          value === null ? 'Utmeldingsdato fjernet.' : 'Utmeldingsdato lagret.',
        );
      })
      .catch((error: unknown) => {
        vatUntilInput.value = host.getCompany().vat_registered_until ?? '';
        setStatus(
          settingsStatus,
          error instanceof ApiError ? error.message : 'Vi fikk ikke lagret utmeldingsdatoen.',
        );
      })
      .finally(() => {
        vatUntilInput.disabled = false;
        vatUntilClear.disabled = false;
      });
  }

  function saveSettings(payload: { period_type?: string; category?: string }): void {
    if (!host.mayManage()) return;
    periodTypeSelect.disabled = true;
    categorySelect.disabled = true;
    void updateMvaSettings(host.getCompany().id, payload)
      .then(() => {
        host.onPeriodReset();
        return refreshAfterWrite(() => host.refreshPostWrite(), settingsStatus, 'Lagret.');
      })
      .catch((error: unknown) => {
        setStatus(settingsStatus, error instanceof ApiError ? error.message : 'Vi fikk ikke lagret.');
      })
      .finally(() => {
        periodTypeSelect.disabled = false;
        categorySelect.disabled = false;
      });
  }

  function renderSecond(settings: MvaSettings): void {
    const second = settings.second;
    const manage = host.mayManage();
    show(el('#second'), second !== null || (manage && settings.category === 'primaernaering'));
    show(el('#second-current'), second !== null);
    show(el('#second-intro'), second === null);
    show(secondForm, manage);
    show(el('#second-remove'), manage && second !== null);
    const periodLabel = (value: string): string =>
      settings.period_types.find((choice) => choice.value === value)?.label ?? value;
    fillSelect(
      el<HTMLSelectElement>('#second-period-type'),
      settings.period_types,
      second?.period_type ?? 'toMaaneder',
    );
    if (second !== null) {
      el('#second-summary').textContent =
        `${second.label}, ${periodLabel(second.period_type).toLowerCase()}, fra og med ${isoDate(second.valid_from)}.`;
      el('#second-accounts').textContent =
        second.accounts.length === 0
          ? 'Ingen kontoer ennå: alt går i hovedmeldingen til kontoene er valgt.'
          : `Kontoer: ${second.accounts.map((account) => `${account.account_number} ${account.name}`).join(', ')}.`;
      el<HTMLInputElement>('#second-valid-from').value = second.valid_from;
      el<HTMLInputElement>('#second-accounts-input').value = second.accounts
        .map((account) => account.account_number)
        .join(', ');
    } else {
      el<HTMLInputElement>('#second-valid-from').value = `${host.getYear()}-01-01`;
    }
  }

  function renderNaeringer(naeringer: MvaNaering[]): void {
    const tabs = el('#naeringer');
    const current = host.getNaering();
    tabs.replaceChildren(
      ...naeringer.map((choice) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-ghost btn-small';
        button.textContent = choice.label;
        const value = choice.is_main ? null : choice.category;
        button.setAttribute('aria-pressed', String(value === current));
        button.addEventListener('click', () => {
          if (value === host.getNaering()) return;
          host.onNaeringSwitch(value);
        });
        return button;
      }),
    );
    show(tabs, naeringer.length > 1);
  }

  secondForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!host.mayManage()) return;
    const data = new FormData(secondForm);
    const accounts = String(data.get('accounts') ?? '')
      .split(/[\s,;]+/)
      .filter((value) => value !== '');
    const save = el<HTMLButtonElement>('#second-save');
    save.disabled = true;
    setStatus(secondStatus, 'Lagrer …', 'ok');
    void setSecondMvaMelding(host.getCompany().id, {
      period_type: String(data.get('period_type') ?? ''),
      valid_from: String(data.get('valid_from') ?? ''),
      accounts,
    })
      .then(() => refreshAfterWrite(() => host.refreshPostWrite(), secondStatus, 'Lagret.'))
      .catch((error: unknown) => {
        setStatus(secondStatus, error instanceof ApiError ? error.message : 'Vi fikk ikke lagret.');
      })
      .finally(() => {
        save.disabled = false;
      });
  });

  el('#second-remove').addEventListener('click', () => {
    if (!host.mayManage()) return;
    const remove = el<HTMLButtonElement>('#second-remove');
    remove.disabled = true;
    void removeSecondMvaMelding(host.getCompany().id)
      .then(() => {
        host.setNaering(null);
        host.onPeriodReset();
        return refreshAfterWrite(
          () => host.refreshPostWrite(),
          secondStatus,
          'Fjernet. Alt går i hovedmeldingen igjen.',
        );
      })
      .catch((error: unknown) => {
        setStatus(secondStatus, error instanceof ApiError ? error.message : 'Vi fikk ikke fjernet den.');
      })
      .finally(() => {
        remove.disabled = false;
      });
  });

  periodTypeSelect.addEventListener('change', () => saveSettings({ period_type: periodTypeSelect.value }));
  categorySelect.addEventListener('change', () => saveSettings({ category: categorySelect.value }));
  vatFromInput.addEventListener('change', () =>
    saveVatFrom(vatFromInput.value === '' ? null : vatFromInput.value),
  );
  vatFromClear.addEventListener('click', () => saveVatFrom(null));
  vatUntilInput.addEventListener('change', () =>
    saveVatUntil(vatUntilInput.value === '' ? null : vatUntilInput.value),
  );
  vatUntilClear.addEventListener('click', () => saveVatUntil(null));

  return { renderSettings, renderSecond, renderNaeringer };
}
