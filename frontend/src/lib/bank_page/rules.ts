import {
  createBankRule,
  deleteBankRule,
  installStarterBankRules,
  listBankRules,
  updateBankRule,
  type BankRule,
  type BankRuleDirection,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { validateRuleDraft } from '../bank-rules';
import { el, setStatus, show } from '../dom';
import { kroner } from '../format';
import { t, translateText } from '../i18n';
import { narrowTaxSelect } from '../taxcodes';
import {
  findEntryType,
  mayRead,
  mayWrite,
  message,
  node,
  populateGroupedTypeSelect,
  populatePartySelect,
  populateTaxSelectWithDefault,
  readDimensionPickers,
  renderDimensionPickers,
  type BankPageContext,
} from './state';
import {
  isSubledgerSettlementType,
  populateSubledgerPartySelect,
  subledgerTargetForType,
} from './subledger_settlement';

export interface RulesController {
  refreshRules(throwOnError?: boolean): Promise<void>;
  updateRulesSummary(): void;
  rerenderRulesOnLangChange(): void;
}

export function createRulesController(ctx: BankPageContext): RulesController {
  const ruleForm = el<HTMLFormElement>('#rule-form');
  const ruleDirectionEl = el<HTMLSelectElement>('#rule-direction');
  const ruleTypeEl = el<HTMLSelectElement>('#rule-type');
  const ruleTaxEl = el<HTMLSelectElement>('#rule-tax-code');
  const rulePartyEl = el<HTMLSelectElement>('#rule-party');
  const ruleDimsEl = el<HTMLDivElement>('#rule-dimensions');
  let rulesRequestSeq = 0;
  let currentRules: BankRule[] = [];

  function syncRulePartyForType(typeCode: string, keepParty?: string): void {
    const prev = keepParty ?? rulePartyEl.value;
    const target = subledgerTargetForType(typeCode);
    if (target !== null) {
      const balances =
        target.partyType === 'kunde' ? ctx.customerOpenBalances : ctx.supplierOpenBalances;
      populateSubledgerPartySelect(rulePartyEl, ctx.parties, target.partyType, balances);
    } else {
      populatePartySelect(ctx, rulePartyEl, t('Ingen fast motpart', 'No fixed counterparty'));
    }
    if (prev && Array.from(rulePartyEl.options).some((opt) => opt.value === prev)) {
      rulePartyEl.value = prev;
    } else {
      rulePartyEl.value = '';
    }
  }

  function syncRuleTypeAndTax(keepType?: string, keepTax?: string, keepParty?: string): void {
    const dir = ruleDirectionEl.value as BankRuleDirection;
    const currentType = keepType ?? ruleTypeEl.value;
    populateGroupedTypeSelect(ctx, ruleTypeEl, dir);
    if (currentType && Array.from(ruleTypeEl.options).some((opt) => opt.value === currentType)) {
      ruleTypeEl.value = currentType;
    }
    const entry = findEntryType(ctx, ruleTypeEl.value);
    const noVatOnly = isSubledgerSettlementType(ruleTypeEl.value);
    narrowTaxSelect(ruleTaxEl, entry?.books_as ?? null, noVatOnly);
    if (noVatOnly) {
      ruleTaxEl.value = keepTax === '0' ? '0' : '';
    } else if (keepTax !== undefined) {
      ruleTaxEl.value = keepTax;
    }
    syncRulePartyForType(ruleTypeEl.value, keepParty);
  }

  ruleDirectionEl.addEventListener('change', () => syncRuleTypeAndTax());
  ruleTypeEl.addEventListener('change', () => {
    const entry = findEntryType(ctx, ruleTypeEl.value);
    const noVatOnly = isSubledgerSettlementType(ruleTypeEl.value);
    narrowTaxSelect(ruleTaxEl, entry?.books_as ?? null, noVatOnly);
    if (noVatOnly && ruleTaxEl.value !== '' && ruleTaxEl.value !== '0') {
      ruleTaxEl.value = '';
    }
    syncRulePartyForType(ruleTypeEl.value);
  });

  function openRuleForm(rule: BankRule | null): void {
    ctx.rulesDetails.open = true;
    ctx.editingRuleId = rule?.id ?? null;
    setStatus(ctx.ruleFormStatus, '');
    el('#rule-form-title').textContent =
      rule === null
        ? t('Ny bankregel', 'New bank rule')
        : t(`Rediger «${rule.name}»`, `Edit "${rule.name}"`);
    el('#rule-submit').textContent =
      rule === null
        ? t('Lagre bankregel', 'Save bank rule')
        : t('Oppdater bankregel', 'Update bank rule');

    el<HTMLInputElement>('#rule-name').value = rule?.name ?? '';
    el<HTMLInputElement>('#rule-priority').value = String(rule?.priority ?? 100);
    ruleDirectionEl.value = rule?.direction ?? 'ut';
    populateTaxSelectWithDefault(
      ctx,
      ruleTaxEl,
      t(
        'Ingen mva – kode 0 (standard uten kvittering)',
        'No VAT – code 0 (default without receipt)',
      ),
    );
    const initialParty =
      rule?.party_id !== null && rule?.party_id !== undefined ? String(rule.party_id) : '';
    syncRuleTypeAndTax(rule?.type_code, rule?.tax_code ?? '', initialParty);
    el<HTMLInputElement>('#rule-match-text').value = rule?.match_text ?? '';
    el<HTMLInputElement>('#rule-match-counterparty').value = rule?.match_counterparty ?? '';
    el<HTMLInputElement>('#rule-min-amount').value =
      rule?.min_amount !== null && rule?.min_amount !== undefined
        ? rule.min_amount.replace('.', ',')
        : '';
    el<HTMLInputElement>('#rule-max-amount').value =
      rule?.max_amount !== null && rule?.max_amount !== undefined
        ? rule.max_amount.replace('.', ',')
        : '';
    el<HTMLInputElement>('#rule-desc-template').value = rule?.description_template ?? '';
    el<HTMLInputElement>('#rule-active').checked = rule?.active ?? true;
    renderDimensionPickers(ctx, ruleDimsEl, rule?.dimension_value_ids ?? []);

    show(ruleForm, true);
    el<HTMLInputElement>('#rule-name').focus();
  }

  function closeRuleForm(): void {
    ctx.editingRuleId = null;
    show(ruleForm, false);
    setStatus(ctx.ruleFormStatus, '');
  }

  el<HTMLButtonElement>('#rules-new-btn').addEventListener('click', () => {
    if (!ruleForm.hidden && ctx.editingRuleId === null) {
      closeRuleForm();
    } else {
      openRuleForm(null);
    }
  });

  el<HTMLButtonElement>('#rule-cancel').addEventListener('click', () => closeRuleForm());

  el<HTMLButtonElement>('#rules-starter-btn').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#rules-starter-btn');
    if (!ctx.company || !mayWrite(ctx) || btn.disabled) return;
    const companyId = ctx.company.id;
    btn.disabled = true;
    setStatus(ctx.rulesStatus, '');
    installStarterBankRules(companyId)
      .then((result) => {
        if (ctx.company?.id !== companyId) return;
        const createdCount = result.created.length;
        const msg =
          createdCount === 0
            ? t(
                'Alle standardreglene finnes allerede for dette selskapet.',
                'All default rules already exist for this company.',
              )
            : t(
                `La til ${createdCount} standardregler${result.skipped > 0 ? ` (${result.skipped} fantes fra før)` : ''}.`,
                `Added ${createdCount} default rules${result.skipped > 0 ? ` (${result.skipped} already existed)` : ''}.`,
              );
        return refreshAfterWrite(
          () => Promise.all([refreshRules(true), ctx.actions.refreshLines()]),
          ctx.rulesStatus,
          msg,
        );
      })
      .catch((error: unknown) => {
        if (ctx.company?.id !== companyId) return;
        setStatus(
          ctx.rulesStatus,
          message(
            error,
            t('Vi fikk ikke lagt til standardreglene.', 'Could not add default rules.'),
          ),
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  ruleForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const submit = el<HTMLButtonElement>('#rule-submit');
    if (!ctx.company || !mayWrite(ctx) || submit.disabled) return;
    setStatus(ctx.ruleFormStatus, '');
    const name = el<HTMLInputElement>('#rule-name').value.trim();
    const rawPriority = el<HTMLInputElement>('#rule-priority').value.trim();
    const priority = /^\d+$/.test(rawPriority) ? Number.parseInt(rawPriority, 10) : Number.NaN;
    const direction = ruleDirectionEl.value as BankRuleDirection;
    const typeCode = ruleTypeEl.value;
    const matchText = el<HTMLInputElement>('#rule-match-text').value.trim();
    const matchCounterparty = el<HTMLInputElement>('#rule-match-counterparty').value.trim();
    const minRaw = el<HTMLInputElement>('#rule-min-amount').value;
    const maxRaw = el<HTMLInputElement>('#rule-max-amount').value;
    const taxCode = ruleTaxEl.value || null;
    const partyId = rulePartyEl.value === '' ? null : Number(rulePartyEl.value);
    const descTemplate = el<HTMLInputElement>('#rule-desc-template').value.trim() || null;
    const active = el<HTMLInputElement>('#rule-active').checked;
    const dimensionValueIds = readDimensionPickers(ruleDimsEl);

    if (!Number.isInteger(priority) || priority < 0 || priority > 10000) {
      setStatus(
        ctx.ruleFormStatus,
        t(
          'Prioritet må være et heltall mellom 0 og 10 000.',
          'Priority must be an integer between 0 and 10,000.',
        ),
      );
      return;
    }

    const entry = findEntryType(ctx, typeCode);
    const check = validateRuleDraft({
      name,
      matchText,
      matchCounterparty,
      minAmount: minRaw,
      maxAmount: maxRaw,
      typeCode,
      typeDirection: entry?.direction ?? null,
      ruleDirection: direction,
    });
    if (check.error !== null) {
      setStatus(ctx.ruleFormStatus, translateText(check.error));
      return;
    }

    const payload = {
      name,
      priority,
      direction,
      match_text: matchText || null,
      match_counterparty: matchCounterparty || null,
      min_amount: check.minAmount,
      max_amount: check.maxAmount,
      type_code: typeCode,
      tax_code: taxCode,
      party_id: partyId,
      dimension_value_ids: dimensionValueIds,
      description_template: descTemplate,
      active,
    };

    const companyId = ctx.company.id;
    submit.disabled = true;
    const wasNew = ctx.editingRuleId === null;
    const saving = wasNew
      ? createBankRule(companyId, payload)
      : updateBankRule(companyId, ctx.editingRuleId as number, payload);

    saving
      .then((saved) => {
        if (ctx.company?.id !== companyId) return;
        closeRuleForm();
        return refreshAfterWrite(
          () => Promise.all([refreshRules(true), ctx.actions.refreshLines()]),
          ctx.rulesStatus,
          wasNew
            ? t(`Opprettet bankregelen «${saved.name}».`, `Created bank rule "${saved.name}".`)
            : t(`Oppdaterte bankregelen «${saved.name}».`, `Updated bank rule "${saved.name}".`),
        );
      })
      .catch((error: unknown) => {
        if (ctx.company?.id !== companyId) return;
        setStatus(
          ctx.ruleFormStatus,
          message(error, t('Vi fikk ikke lagret bankregelen.', 'Could not save the bank rule.')),
        );
      })
      .finally(() => {
        submit.disabled = false;
      });
  });

  function formatRuleCriteria(rule: BankRule): string {
    const dirLabel =
      rule.direction === 'inn'
        ? t('Inn på konto', 'Into account')
        : rule.direction === 'ut'
          ? t('Ut fra konto', 'Out of account')
          : t('Inn og ut', 'In and out');
    const parts: string[] = [dirLabel];
    if (rule.match_text) {
      parts.push(t(`tekst inneholder «${rule.match_text}»`, `text contains "${rule.match_text}"`));
    }
    if (rule.match_counterparty) {
      parts.push(
        t(
          `motpart inneholder «${rule.match_counterparty}»`,
          `counterparty contains "${rule.match_counterparty}"`,
        ),
      );
    }
    if (rule.min_amount !== null && rule.max_amount !== null) {
      parts.push(
        t(
          `beløp ${kroner(rule.min_amount)} til ${kroner(rule.max_amount)}`,
          `amount ${kroner(rule.min_amount)} to ${kroner(rule.max_amount)}`,
        ),
      );
    } else if (rule.min_amount !== null) {
      parts.push(t(`minst ${kroner(rule.min_amount)}`, `at least ${kroner(rule.min_amount)}`));
    } else if (rule.max_amount !== null) {
      parts.push(t(`høyst ${kroner(rule.max_amount)}`, `at most ${kroner(rule.max_amount)}`));
    }
    return parts.join(' · ');
  }

  function ruleRow(rule: BankRule): HTMLLIElement {
    const item = node('li', undefined, `rule-row${rule.active ? '' : ' rule-row-paused'}`);
    const body = node('div');
    const head = node('div', undefined, 'rule-head');
    head.append(
      node('strong', rule.name),
      node('span', t(`Prioritet ${rule.priority}`, `Priority ${rule.priority}`), 'rule-pill'),
      node(
        'span',
        rule.active ? t('Aktiv', 'Active') : t('Pauset', 'Paused'),
        `rule-pill${rule.active ? ' rule-pill-active' : ''}`,
      ),
    );
    const criteria = formatRuleCriteria(rule);
    const targetLabel = rule.type_label ? translateText(rule.type_label) : rule.type_code;
    const targetParts = [
      t(`Foreslår: ${rule.type_label ?? rule.type_code}`, `Suggests: ${targetLabel}`),
      rule.tax_code
        ? t(`mva-kode ${rule.tax_code}`, `VAT code ${rule.tax_code}`)
        : t('mva-kode 0 (uten mva)', 'VAT code 0 (no VAT)'),
    ];
    if (rule.party_name) targetParts.push(rule.party_name);
    if (rule.description_template) {
      targetParts.push(
        t(`mal «${rule.description_template}»`, `template "${rule.description_template}"`),
      );
    }
    body.append(
      head,
      node('div', criteria, 'muted rule-meta'),
      node('div', targetParts.join(' · '), 'rule-meta'),
    );
    item.append(body);

    if (mayWrite(ctx)) {
      const buttons = node('div', undefined, 'rule-buttons');

      const edit = node('button', t('Rediger', 'Edit'), 'btn btn-ghost btn-small');
      edit.type = 'button';
      edit.addEventListener('click', () => openRuleForm(rule));

      const toggle = node(
        'button',
        rule.active ? t('Paus', 'Pause') : t('Aktiver', 'Activate'),
        'btn btn-ghost btn-small',
      );
      toggle.type = 'button';
      toggle.addEventListener('click', () => {
        if (!mayWrite(ctx) || toggle.disabled || del.disabled) return;
        const companyId = ctx.company.id;
        toggle.disabled = true;
        del.disabled = true;
        const nextActive = !rule.active;
        updateBankRule(companyId, rule.id, { active: nextActive })
          .then(() => {
            if (ctx.company?.id !== companyId) return;
            return refreshAfterWrite(
              () => Promise.all([refreshRules(true), ctx.actions.refreshLines()]),
              ctx.rulesStatus,
              nextActive
                ? t(`Aktiverte bankregelen «${rule.name}».`, `Activated bank rule "${rule.name}".`)
                : t(`Pauset bankregelen «${rule.name}».`, `Paused bank rule "${rule.name}".`),
            );
          })
          .catch((error: unknown) => {
            if (ctx.company?.id !== companyId) return;
            setStatus(
              ctx.rulesStatus,
              message(
                error,
                t('Vi fikk ikke endret bankregelen.', 'Could not update the bank rule.'),
              ),
            );
          })
          .finally(() => {
            toggle.disabled = false;
            del.disabled = false;
          });
      });

      const del = node('button', t('Slett', 'Delete'), 'btn btn-ghost btn-small');
      del.type = 'button';
      del.addEventListener('click', () => {
        if (!mayWrite(ctx) || del.disabled || toggle.disabled) return;
        const confirmed = window.confirm(
          t(
            `Slette bankregelen «${rule.name}»?\n\n` +
              'Bilag som allerede er ført fra denne regelen, blir ikke påvirket.',
            `Delete bank rule "${rule.name}"?\n\n` +
              'Vouchers already posted from this rule will not be affected.',
          ),
        );
        if (!confirmed || !mayWrite(ctx) || del.disabled || toggle.disabled) return;
        const companyId = ctx.company.id;
        del.disabled = true;
        toggle.disabled = true;
        deleteBankRule(companyId, rule.id)
          .then(() => {
            if (ctx.company?.id !== companyId) return;
            if (ctx.editingRuleId === rule.id) closeRuleForm();
            return refreshAfterWrite(
              () => Promise.all([refreshRules(true), ctx.actions.refreshLines()]),
              ctx.rulesStatus,
              t(`Slettet bankregelen «${rule.name}».`, `Deleted bank rule "${rule.name}".`),
            );
          })
          .catch((error: unknown) => {
            if (ctx.company?.id !== companyId) return;
            del.disabled = false;
            toggle.disabled = false;
            setStatus(
              ctx.rulesStatus,
              message(
                error,
                t('Vi fikk ikke slettet bankregelen.', 'Could not delete the bank rule.'),
              ),
            );
          });
      });

      buttons.append(edit, toggle, del);
      item.append(buttons);
    }
    return item;
  }

  function updateRulesSummary(): void {
    const total = ctx.rulesCount;
    const active = ctx.activeRulesCount;
    if (total === 0) {
      ctx.rulesCountPill.textContent = t('0 regler', '0 rules');
      delete ctx.rulesCountPill.dataset.tone;
    } else if (active === total) {
      ctx.rulesCountPill.textContent =
        active === 1
          ? t('1 aktiv regel', '1 active rule')
          : t(`${active} aktive regler`, `${active} active rules`);
      ctx.rulesCountPill.dataset.tone = 'active';
    } else {
      ctx.rulesCountPill.textContent = t(
        `${active} av ${total} aktive`,
        `${active} of ${total} active`,
      );
      if (active > 0) ctx.rulesCountPill.dataset.tone = 'active';
      else delete ctx.rulesCountPill.dataset.tone;
    }
    show(ctx.rulesCountPill, true);
  }

  function rerenderRulesOnLangChange(): void {
    updateRulesSummary();
    if (currentRules.length > 0) {
      el('#rules-list').replaceChildren(...currentRules.map(ruleRow));
    }
  }

  async function refreshRules(throwOnError = false): Promise<void> {
    if (!ctx.company || !mayRead(ctx)) return;
    const companyId = ctx.company.id;
    const seq = ++rulesRequestSeq;
    try {
      const rules = await listBankRules(companyId);
      if (seq !== rulesRequestSeq || ctx.company?.id !== companyId) return;
      currentRules = rules;
      ctx.rulesCount = rules.length;
      ctx.activeRulesCount = rules.filter((r) => r.active).length;
      updateRulesSummary();
      el('#rules-list').replaceChildren(...rules.map(ruleRow));
      show(el('#rules-empty'), rules.length === 0);
    } catch (error: unknown) {
      if (seq !== rulesRequestSeq || ctx.company?.id !== companyId) return;
      if (throwOnError) throw error;
      setStatus(
        ctx.rulesStatus,
        message(error, t('Vi fikk ikke hentet bankreglene.', 'Could not load bank rules.')),
      );
    }
  }

  return { refreshRules, updateRulesSummary, rerenderRulesOnLangChange };
}
