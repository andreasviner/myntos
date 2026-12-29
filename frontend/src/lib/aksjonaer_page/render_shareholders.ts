/**
 * Shareholders table & Brønnøysund role-suggestion chips renderer for `/aksjonaer/`.
 *
 * Uses exact BigInt integer-øre sums for multi-class dividends and exact BigInt
 * basis-point rounding for multi-class ownership percentages (zero IEEE-754
 * float drift), and marks untrusted shareholder/candidate names with
 * `data-no-translate`.
 */

import {
  ApiError,
  deleteShareholder,
  type AksjonaerYear,
  type RegisterRoleCandidate,
  type Shareholder,
} from '../api';
import {
  addMoneyOre,
  formatOreDecimal,
  formatOwnershipPercent,
  formatShares,
  shareholderIdentifier,
  unmatchedRoleCandidates,
} from '../aksjonaer';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show, tableCell as cell } from '../dom';
import { kroner } from '../format';
import { t } from '../i18n';
import { markNoTranslate } from './pii_hygiene';

export interface RenderShareholdersDeps {
  companyId: number;
  writable: boolean;
  pageStatus: HTMLElement;
  nextStepHasCta: boolean;
  onOpenHolderForm: (holder?: Shareholder) => void;
  onOpenCandidate: (cand: RegisterRoleCandidate) => void;
  onRefresh: () => Promise<void>;
}

export function renderShareholdersSection(
  data: AksjonaerYear,
  deps: RenderShareholdersDeps,
): void {
  const { companyId, writable, pageStatus, nextStepHasCta } = deps;
  show(el('#holder-actions'), writable);

  // Hold rolig knappehierarki: primærgrønn når eiere mangler og ingen neste-steg-knapp dominerer.
  const addBtn = el<HTMLButtonElement>('#toggle-holder-form');
  const addIsPrimary = data.shareholders.length === 0 && !nextStepHasCta;
  addBtn.classList.toggle('btn-primary', addIsPrimary);
  addBtn.classList.toggle('btn-soft', !addIsPrimary);

  const candidates =
    writable && data.register_prefill
      ? unmatchedRoleCandidates(data.register_prefill.role_candidates, data.shareholders)
      : [];
  const chipsHost = el('#role-chips');
  chipsHost.replaceChildren(
    ...candidates.map((cand) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'role-chip';
      const nameSpan = document.createElement('span');
      nameSpan.textContent = `+ ${cand.name}`;
      markNoTranslate(nameSpan);
      const roleSpan = document.createElement('span');
      roleSpan.className = 'role-chip-role';
      roleSpan.textContent = `(${cand.role_description})`;
      btn.append(nameSpan, roleSpan);
      btn.addEventListener('click', () => deps.onOpenCandidate(cand));
      return btn;
    }),
  );
  show(el('#role-suggestions'), candidates.length > 0);

  const statsByHolder = new Map<
    number,
    {
      opening: number;
      closing: number;
      divOre: bigint;
      perClass: Array<{ code: string; opening: number; closing: number; pct: string }>;
    }
  >();
  const totalCompanyClosingShares = data.classes.reduce((acc, sc) => acc + sc.closing.shares, 0);
  let anyDividends = false;
  for (const sc of data.classes) {
    for (const h of sc.shareholders) {
      const entry = statsByHolder.get(h.shareholder_id) ?? {
        opening: 0,
        closing: 0,
        divOre: 0n,
        perClass: [],
      };
      entry.opening += h.opening_shares;
      entry.closing += h.closing_shares;
      const nextDivOre = addMoneyOre(entry.divOre, h.dividends_total);
      if (nextDivOre > entry.divOre) anyDividends = true;
      entry.divOre = nextDivOre;
      entry.perClass.push({
        code: sc.code,
        opening: h.opening_shares,
        closing: h.closing_shares,
        pct: h.ownership_percent,
      });
      statsByHolder.set(h.shareholder_id, entry);
    }
  }

  show(el('#holders-div-col'), anyDividends);

  const tbody = el('#holders-body');
  tbody.replaceChildren(
    ...data.shareholders.map((holder) => {
      const tr = document.createElement('tr');
      const st = statsByHolder.get(holder.id);
      let pctText = '0,00 %';
      if (st) {
        if (st.perClass.length === 1) {
          pctText = `${st.perClass[0].pct.replace('.', ',')} %`;
        } else if (totalCompanyClosingShares > 0) {
          const totalPct = formatOwnershipPercent(st.closing, totalCompanyClosingShares);
          const parts = st.perClass
            .map((c) => `${c.code}: ${c.pct.replace('.', ',')} %`)
            .join(', ');
          pctText = `${totalPct} % (${parts})`;
        }
      }

      const nameTd = document.createElement('td');
      const nameSpan = document.createElement('span');
      nameSpan.textContent = holder.name;
      markNoTranslate(nameSpan);
      nameTd.append(nameSpan);
      if (holder.is_own_shares) {
        const ownTag = document.createElement('span');
        ownTag.className = 'holder-meta';
        ownTag.textContent = t('(egne aksjer)', '(own shares)');
        nameTd.append(ownTag);
      }
      if (holder.kind === 'selskap') {
        const tag = document.createElement('span');
        tag.className = 'holder-meta';
        tag.textContent = 'Selskap';
        nameTd.append(tag);
      } else if (holder.kind === 'utenlandsk') {
        const tag = document.createElement('span');
        tag.className = 'holder-meta';
        tag.textContent = 'Utenlandsk';
        nameTd.append(tag);
      }

      const openQty = st?.opening ?? 0;
      const closeQty = st?.closing ?? 0;
      const sharesTxt =
        openQty === closeQty
          ? formatShares(closeQty)
          : `${formatShares(openQty)} → ${formatShares(closeQty)}`;

      tr.append(
        nameTd,
        cell(shareholderIdentifier(holder), 'mono'),
        cell(sharesTxt, 'num'),
        cell(pctText, 'num'),
      );
      if (anyDividends) {
        tr.append(cell(st && st.divOre > 0n ? kroner(formatOreDecimal(st.divOre)) : '–', 'num'));
      }

      const tdAct = document.createElement('td');
      const wrap = document.createElement('span');
      wrap.className = 'table-actions';
      if (writable) {
        const editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'btn btn-ghost btn-small';
        editBtn.textContent = 'Endre';
        editBtn.addEventListener('click', () => deps.onOpenHolderForm(holder));
        wrap.append(editBtn);

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small btn-danger-subtle';
        delBtn.textContent = 'Slett';
        delBtn.addEventListener('click', () => {
          if (delBtn.disabled) return;
          if (
            !window.confirm(
              t(
                `Slette aksjonæren «${holder.name}» fra aksjeeierboken?`,
                `Delete shareholder "${holder.name}" from the shareholder register?`,
              ),
            )
          ) {
            return;
          }
          delBtn.disabled = true;
          setStatus(pageStatus, '');
          void deleteShareholder(companyId, holder.id)
            .then(() =>
              refreshAfterWrite(
                deps.onRefresh,
                pageStatus,
                t('Aksjonæren er slettet.', 'Shareholder deleted.'),
              ),
            )
            .catch((error: unknown) => {
              setStatus(
                pageStatus,
                error instanceof ApiError ? error.message : 'Klarte ikke å slette aksjonæren.',
              );
            })
            .finally(() => {
              delBtn.disabled = false;
            });
        });
        wrap.append(delBtn);
      }
      tdAct.append(wrap);
      tr.append(tdAct);
      return tr;
    }),
  );
  show(el('#holders-wrap'), data.shareholders.length > 0);
  show(el('#holders-empty'), data.shareholders.length === 0);
}
