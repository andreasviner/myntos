/**
 * Dimension / project picker and badge helpers for supplier invoice lines
 * (`/leverandorfaktura/`).
 *
 * Pure lookup/formatting functions stay DOM-free so Vitest can test them
 * directly; DOM helpers follow `docs/frontend-conventions.md` (only offer
 * selectors when the company actually has active dimensions with active values).
 */

import type { Dimension } from '../api';
import { t } from '../i18n';

/**
 * Filter company dimensions down to active dimensions that have at least one
 * active value eligible for new supplier invoice lines.
 */
export function activeDimensionsForSupplier(dimensions: readonly Dimension[]): Dimension[] {
  return dimensions.filter(
    (dim) => dim.is_active && dim.values.some((value) => value.is_active),
  );
}

/**
 * Build a lookup map from `dimension_value.id` to a concise human label
 * (`<code> <description>`, prefixed with the dimension name when a company uses
 * multiple dimensions so values stay unambiguous).
 */
export function dimensionValueLookup(dimensions: readonly Dimension[]): Map<number, string> {
  const map = new Map<number, string>();
  const includePrefix = dimensions.length > 1;
  for (const dim of dimensions) {
    for (const val of dim.values) {
      const core = val.description ? `${val.value} ${val.description}` : val.value;
      map.set(val.id, includePrefix ? `${dim.description}: ${core}` : core);
    }
  }
  return map;
}

/**
 * Resolve stored `dimension_value_ids` on a booked supplier invoice line to
 * display tags, skipping unknown ids safely.
 */
export function formatLineDimensionTags(
  valueIds: readonly number[] | undefined,
  lookup: ReadonlyMap<number, string>,
): string[] {
  if (!valueIds || valueIds.length === 0) return [];
  const tags: string[] = [];
  for (const id of valueIds) {
    const label = lookup.get(id);
    if (label) tags.push(label);
  }
  return tags;
}

/**
 * Append optional dimension pickers (`Prosjekt`, `Avdeling`, etc.) inside one
 * supplier invoice cost-line row when the company has active dimensions.
 */
export function appendLineDimensionSelects(
  row: HTMLElement,
  dimensions: readonly Dimension[],
): void {
  const active = activeDimensionsForSupplier(dimensions);
  if (active.length === 0) return;

  const holder = document.createElement('div');
  holder.className = 'line-dimensions';

  for (const dim of active) {
    const label = document.createElement('label');
    label.className = 'field line-dim-field';

    const title = document.createElement('span');
    title.textContent = dim.description;

    const select = document.createElement('select');
    select.className = 'line-dim-select';
    select.setAttribute('aria-label', dim.description);

    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = t('Ingen', 'None');
    select.append(noneOpt);

    for (const val of dim.values) {
      if (!val.is_active) continue;
      const opt = document.createElement('option');
      opt.value = String(val.id);
      opt.textContent = val.description ? `${val.value} ${val.description}` : val.value;
      select.append(opt);
    }

    label.append(title, select);
    holder.append(label);
  }

  row.append(holder);
}

/** Read selected `dimension_value_ids` from one cost-line row. */
export function readLineDimensionIds(row: ParentNode): number[] {
  return [...row.querySelectorAll<HTMLSelectElement>('select.line-dim-select')]
    .map((select) => Number(select.value))
    .filter((id) => Number.isInteger(id) && id > 0);
}
