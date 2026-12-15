/**
 * Recurring invoice templates CRUD, line editor, and single/batch draft generation.
 */
import {
  ApiError,
  createRecurringInvoice,
  deleteRecurringInvoice,
  generateDueRecurringDrafts,
  generateRecurringDraft,
  listRecurringInvoices,
  updateRecurringInvoice,
  type InvoiceLanguage,
  type LinePayload,
  type RecurringInterval,
  type RecurringInvoice,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { parseInvoiceLines, productToInvoiceLine } from '../produkter';
import { DOCUMENT_TEXT_ATTR, documentLanguage } from '../spellcheck';
import { button, cell, focusLineField, value } from './dom';
import { localizedIntervalLabel, localizedLanguageLabel } from './labels';
import type { FakturaContext } from './state';

// --- Faste fakturaer (abonnement) ------------------------------------------------

export function populateRecurringParties(ctx: FakturaContext): void {
  ctx.dom.recurringPartySelect.replaceChildren();
  if (ctx.state.parties.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = t('Ingen registrerte kunder ennå', 'No registered customers yet');
    ctx.dom.recurringPartySelect.append(opt);
    return;
  }
  for (const party of ctx.state.parties) {
    const opt = document.createElement('option');
    opt.value = String(party.id);
    opt.textContent = party.orgnr === null ? party.name : `${party.name} (${party.orgnr})`;
    ctx.dom.recurringPartySelect.append(opt);
  }
}

export function addRecurringLineRow(ctx: FakturaContext, preset?: LinePayload): void {
  const tr = document.createElement('tr');
  if (preset?.income_account_number) {
    tr.dataset.incomeAccount = preset.income_account_number;
  }

  const desc = document.createElement('input');
  desc.type = 'text';
  desc.name = 'description';
  desc.required = true;
  desc.maxLength = 500;
  desc.placeholder = t('Beskrivelse', 'Description');
  desc.setAttribute(DOCUMENT_TEXT_ATTR, '');
  desc.spellcheck = true;
  desc.lang = documentLanguage(value(ctx.dom.recurringForm, 'language'));
  desc.value = preset?.description ?? '';

  const qty = document.createElement('input');
  qty.type = 'text';
  qty.inputMode = 'decimal';
  qty.name = 'quantity';
  qty.value = (preset?.quantity ?? '1').replace('.', ',');

  const unit = document.createElement('select');
  unit.name = 'unit_code';
  for (const entry of ctx.state.catalogue.units) {
    const opt = document.createElement('option');
    opt.value = entry.code;
    opt.textContent = entry.label;
    unit.append(opt);
  }
  unit.value = preset?.unit_code ?? ctx.state.catalogue.default_unit;

  const price = document.createElement('input');
  price.type = 'text';
  price.inputMode = 'decimal';
  price.name = 'unit_price';
  price.placeholder = '0,00';
  price.value = (preset?.unit_price ?? '').replace('.', ',');

  const tax = document.createElement('select');
  tax.name = 'tax_code';
  for (const option of ctx.actions.sellableTaxOptions(preset?.tax_code)) {
    const opt = document.createElement('option');
    opt.value = option.tax_code;
    opt.textContent = option.label;
    tax.append(opt);
  }
  tax.value = preset?.tax_code ?? ctx.actions.defaultTaxCode();

  const disc = document.createElement('input');
  disc.type = 'text';
  disc.inputMode = 'decimal';
  disc.name = 'discount_percent';
  disc.value = (preset?.discount_percent ?? '0').replace('.', ',');

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn-link';
  removeBtn.textContent = t('Fjern', 'Remove');
  removeBtn.addEventListener('click', () => tr.remove());

  const tds = [desc, qty, unit, price, tax, disc, removeBtn].map((node) => {
    const td = document.createElement('td');
    td.append(node);
    return td;
  });
  tr.append(...tds);
  ctx.dom.recurringLinesBody.append(tr);
}

export function readRecurringLines(ctx: FakturaContext) {
  return parseInvoiceLines(
    [...ctx.dom.recurringLinesBody.querySelectorAll<HTMLTableRowElement>('tr')].map((tr) => ({
      description: value(tr, 'description'),
      quantity: value(tr, 'quantity'),
      unit_code: value(tr, 'unit_code') || ctx.state.catalogue.default_unit,
      unit_price: value(tr, 'unit_price'),
      tax_code: value(tr, 'tax_code') || ctx.actions.defaultTaxCode(),
      discount_percent: value(tr, 'discount_percent'),
      income_account_number: tr.dataset.incomeAccount || null,
    })),
  );
}

export function resetRecurringForm(ctx: FakturaContext): void {
  ctx.state.editingRecurringId = null;
  ctx.dom.recurringForm.reset();
  el('#recurring-form-title').textContent = t('Ny fast faktura', 'New recurring invoice');
  ctx.dom.recurringSubmitBtn.textContent = t('Lagre fast faktura', 'Save recurring invoice');
  ctx.dom.recurringCancelBtn.hidden = true;
  const nextInput = ctx.dom.recurringForm.querySelector<HTMLInputElement>('[name="next_issue_date"]');
  if (nextInput) nextInput.value = todayIso();
  const termsInput = ctx.dom.recurringForm.querySelector<HTMLInputElement>('[name="payment_terms_days"]');
  if (termsInput) termsInput.value = String(ctx.state.catalogue.default_payment_term_days);
  ctx.dom.recurringLinesBody.replaceChildren();
  addRecurringLineRow(ctx);
  ctx.widgets.syncRecurringSpellcheck();
  setStatus(ctx.dom.recurringFormStatus, '');
}

export function startEditRecurring(ctx: FakturaContext, tpl: RecurringInvoice): void {
  ctx.state.editingRecurringId = tpl.id;
  el('#recurring-form-title').textContent = t(
    `Rediger fast faktura: ${tpl.title}`,
    `Edit recurring invoice: ${tpl.title}`,
  );
  ctx.dom.recurringSubmitBtn.textContent = t('Oppdater fast faktura', 'Update recurring invoice');
  ctx.dom.recurringCancelBtn.hidden = false;
  const setRec = (name: string, val: string): void => {
    const node = ctx.dom.recurringForm.querySelector<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
    >(`[name="${name}"]`);
    if (node) node.value = val;
  };
  setRec('title', tpl.title);
  setRec('party_id', String(tpl.party_id));
  setRec('interval', tpl.interval);
  setRec('next_issue_date', tpl.next_issue_date);
  setRec('end_date', tpl.end_date ?? '');
  setRec('payment_terms_days', String(tpl.payment_terms_days));
  setRec('language', tpl.language);
  ctx.widgets.syncRecurringSpellcheck();
  setRec('delivery_place', tpl.delivery_place ?? '');
  setRec('buyer_reference', tpl.buyer_reference ?? '');
  setRec('order_reference', tpl.order_reference ?? '');
  setRec('note', tpl.note ?? '');
  ctx.dom.recurringLinesBody.replaceChildren();
  for (const line of tpl.lines) addRecurringLineRow(ctx, line);
  if (tpl.lines.length === 0) addRecurringLineRow(ctx);
  setStatus(ctx.dom.recurringFormStatus, '');
  ctx.dom.recurringForm.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

export function renderRecurring(ctx: FakturaContext): void {
  ctx.dom.recurringBody.replaceChildren();
  const today = todayIso();
  let dueCount = 0;

  for (const tpl of ctx.state.recurringTemplates) {
    const isDue = tpl.active && tpl.next_issue_date <= today;
    if (isDue) dueCount += 1;

    const row = document.createElement('tr');
    if (!tpl.active) row.className = 'rec-inactive';

    const statusTd = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.textContent = !tpl.active
      ? t('Pauset', 'Paused')
      : isDue
        ? t('Forfalt nå', 'Due now')
        : t('Aktiv', 'Active');
    statusTd.append(badge);

    const actTd = document.createElement('td');
    if (ctx.state.mayWrite) {
      const wrap = document.createElement('div');
      wrap.className = 'rec-actions';
      if (tpl.active) {
        wrap.append(
          button(t('Opprett utkast nå', 'Create draft now'), () => {
            void runGenerateSingle(ctx, tpl);
          }),
        );
      }
      wrap.append(
        button(t('Rediger', 'Edit'), () => startEditRecurring(ctx, tpl)),
        button(tpl.active ? t('Pause', 'Pause') : t('Aktiver', 'Activate'), () => {
          void toggleRecurringActive(ctx, tpl);
        }),
        button(t('Slett', 'Delete'), () => {
          void removeRecurring(ctx, tpl);
        }),
      );
      actTd.append(wrap);
    }

    row.append(
      cell(tpl.title),
      cell(tpl.party_name),
      cell(localizedIntervalLabel(tpl.interval)),
      cell(isoDate(tpl.next_issue_date)),
      cell(localizedLanguageLabel(tpl.language)),
      statusTd,
      actTd,
    );
    ctx.dom.recurringBody.append(row);
  }

  const badge = el('#recurring-due-badge');
  badge.textContent = String(dueCount);
  show(badge, dueCount > 0);
  show(el('#recurring-empty'), ctx.state.recurringTemplates.length === 0);
  show(el('#recurring-top-actions'), ctx.state.mayWrite && ctx.state.recurringTemplates.length > 0);
  show(el('#recurring-form-card'), ctx.state.mayWrite);
}

export async function refreshRecurring(ctx: FakturaContext): Promise<void> {
  ctx.state.recurringTemplates = await listRecurringInvoices(ctx.state.company.id);
  renderRecurring(ctx);
}

export async function runGenerateSingle(ctx: FakturaContext, tpl: RecurringInvoice): Promise<void> {
  setStatus(ctx.dom.recurringStatus, t('Oppretter fakturautkast …', 'Creating invoice draft …'), 'ok');
  try {
    const result = await generateRecurringDraft(ctx.state.company.id, tpl.id);
    await Promise.all([ctx.actions.refresh(), refreshRecurring(ctx)]);
    setStatus(
      ctx.dom.recurringStatus,
      t(
        `Opprettet fakturautkast for «${tpl.title}» (${kroner(result.draft.gross_total)}). Gå til fanen Fakturaer for å se over og utstede.`,
        `Created invoice draft for "${tpl.title}" (${kroner(result.draft.gross_total)}). Go to the Invoices tab to review and issue.`,
      ),
      'ok',
    );
  } catch (error: unknown) {
    setStatus(
      ctx.dom.recurringStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke opprette utkast.', 'Could not create draft.'),
    );
  }
}

export async function toggleRecurringActive(ctx: FakturaContext, tpl: RecurringInvoice): Promise<void> {
  try {
    await updateRecurringInvoice(ctx.state.company.id, tpl.id, { active: !tpl.active });
    await refreshRecurring(ctx);
  } catch (error: unknown) {
    setStatus(
      ctx.dom.recurringStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke oppdatere malen.', 'Could not update the template.'),
    );
  }
}

export async function removeRecurring(ctx: FakturaContext, tpl: RecurringInvoice): Promise<void> {
  if (
    !window.confirm(
      t(`Slette den faste fakturaen «${tpl.title}»?`, `Delete recurring invoice "${tpl.title}"?`),
    )
  )
    return;
  try {
    await deleteRecurringInvoice(ctx.state.company.id, tpl.id);
    if (ctx.state.editingRecurringId === tpl.id) resetRecurringForm(ctx);
    await refreshRecurring(ctx);
  } catch (error: unknown) {
    setStatus(
      ctx.dom.recurringStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke slette malen.', 'Could not delete the template.'),
    );
  }
}

export function bindRecurringEvents(ctx: FakturaContext): void {
  el('#recurring-add-line').addEventListener('click', () => addRecurringLineRow(ctx));

  ctx.dom.recurringCancelBtn.addEventListener('click', () => resetRecurringForm(ctx));

  ctx.dom.recurringProductPicker.addEventListener('change', () => {
    const id = Number(ctx.dom.recurringProductPicker.value);
    ctx.dom.recurringProductPicker.value = '';
    const product = ctx.state.activeProducts.find((p) => p.id === id);
    if (!product) return;
    addRecurringLineRow(ctx, productToInvoiceLine(product));
  });

  ctx.dom.recurringGenerateDueBtn.addEventListener('click', () => {
    ctx.dom.recurringGenerateDueBtn.disabled = true;
    setStatus(
      ctx.dom.recurringStatus,
      t('Oppretter forfalte fakturautkast …', 'Creating due invoice drafts …'),
      'ok',
    );
    void generateDueRecurringDrafts(ctx.state.company.id)
      .then(async (results) => {
        await Promise.all([ctx.actions.refresh(), refreshRecurring(ctx)]);
        if (results.length === 0) {
          setStatus(
            ctx.dom.recurringStatus,
            t(
              'Ingen aktive faste fakturaer er forfalt per i dag.',
              'No active recurring invoices are due today.',
            ),
            'ok',
          );
        } else {
          setStatus(
            ctx.dom.recurringStatus,
            t(
              `Opprettet ${results.length} fakturautkast. Åpne fanen Fakturaer for å kontrollere og utstede dem.`,
              results.length === 1
                ? 'Created 1 invoice draft. Open the Invoices tab to review and issue it.'
                : `Created ${results.length} invoice drafts. Open the Invoices tab to review and issue them.`,
            ),
            'ok',
          );
        }
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.dom.recurringStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke opprette forfalte utkast.', 'Could not create due drafts.'),
        );
      })
      .finally(() => {
        ctx.dom.recurringGenerateDueBtn.disabled = false;
      });
  });

  ctx.dom.recurringForm.addEventListener('submit', (event) => {
    event.preventDefault();
    setStatus(ctx.dom.recurringFormStatus, '');
    const partyId = Number(ctx.dom.recurringPartySelect.value);
    if (!partyId) {
      setStatus(
        ctx.dom.recurringFormStatus,
        t(
          'Registrer en kunde først før du oppretter en fast faktura.',
          'Register a customer first before creating a recurring invoice.',
        ),
      );
      return;
    }
    const title = value(ctx.dom.recurringForm, 'title');
    const interval = (value(ctx.dom.recurringForm, 'interval') || 'maanedlig') as RecurringInterval;
    const nextDate = value(ctx.dom.recurringForm, 'next_issue_date');
    const endDate = value(ctx.dom.recurringForm, 'end_date') || null;
    const terms = Number(value(ctx.dom.recurringForm, 'payment_terms_days') || '14');
    const language = (value(ctx.dom.recurringForm, 'language') === 'en' ? 'en' : 'nb') as InvoiceLanguage;
    const deliveryPlace = value(ctx.dom.recurringForm, 'delivery_place') || null;
    const buyerRef = value(ctx.dom.recurringForm, 'buyer_reference') || null;
    const orderRef = value(ctx.dom.recurringForm, 'order_reference') || null;
    const noteText = value(ctx.dom.recurringForm, 'note') || null;
    const parsedRecLines = readRecurringLines(ctx);
    if (!parsedRecLines.ok) {
      setStatus(ctx.dom.recurringFormStatus, parsedRecLines.error.message);
      focusLineField(
        ctx.dom.recurringLinesBody,
        'tr',
        parsedRecLines.error.index,
        parsedRecLines.error.field,
      );
      return;
    }
    const recLines = parsedRecLines.lines;
    if (!title || !nextDate || recLines.length === 0) {
      setStatus(
        ctx.dom.recurringFormStatus,
        t(
          'Fyll inn tittel, neste fakturadato og minst en linje.',
          'Fill in title, next invoice date, and at least one line.',
        ),
      );
      return;
    }

    ctx.dom.recurringSubmitBtn.disabled = true;
    const action =
      ctx.state.editingRecurringId === null
        ? createRecurringInvoice(ctx.state.company.id, {
            party_id: partyId,
            title,
            interval,
            next_issue_date: nextDate,
            end_date: endDate,
            payment_terms_days: terms,
            language,
            delivery_place: deliveryPlace,
            buyer_reference: buyerRef,
            order_reference: orderRef,
            note: noteText,
            lines: recLines,
          })
        : updateRecurringInvoice(ctx.state.company.id, ctx.state.editingRecurringId, {
            party_id: partyId,
            title,
            interval,
            next_issue_date: nextDate,
            end_date: endDate,
            payment_terms_days: terms,
            language,
            delivery_place: deliveryPlace,
            buyer_reference: buyerRef,
            order_reference: orderRef,
            note: noteText,
            lines: recLines,
          });

    void action
      .then(async (saved) => {
        const wasEdit = ctx.state.editingRecurringId !== null;
        resetRecurringForm(ctx);
        await refreshRecurring(ctx);
        setStatus(
          ctx.dom.recurringFormStatus,
          wasEdit
            ? t(
                `Oppdaterte fast faktura «${saved.title}».`,
                `Updated recurring invoice "${saved.title}".`,
              )
            : t(
                `Lagret fast faktura «${saved.title}».`,
                `Saved recurring invoice "${saved.title}".`,
              ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.dom.recurringFormStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Kunne ikke lagre den faste fakturaen.',
                'Could not save the recurring invoice.',
              ),
        );
      })
      .finally(() => {
        ctx.dom.recurringSubmitBtn.disabled = false;
      });
  });
}
