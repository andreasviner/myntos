/**
 * Year-end unrealized FX revaluation section (`#valutavurdering`, regnskapsloven § 5-9)
 * extracted from `leverandorfaktura.astro` to keep the page modular.
 */

import { isZeroDecimal, parseOreBigInt } from '../amount';
import { ApiError } from '../api';
import {
  postFxRevaluation,
  previewFxRevaluation,
  type FxRevaluationPreview,
} from '../api_valuta_oppgjor';
import { createRequestSequence } from '../async_guards';
import { clearStatus, createNode as node, el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import {
  formatCurrencyAmount,
  formatExchangeRate,
  revaluationKindLabel,
} from '../leverandorfaktura';

/** Build a `/bilag/` URL filtered to a posted FX revaluation voucher (`BILAG` journal). */
export function revaluationVoucherUrl(voucherNo: string, asOfDate?: string | null): string {
  const params = new URLSearchParams({ journal: 'BILAG', sok: voucherNo });
  const yearMatch = /^(\d{4})-/.exec(asOfDate ?? voucherNo);
  if (yearMatch?.[1]) params.set('aar', yearMatch[1]);
  return `/bilag/?${params.toString()}`;
}

export interface RevaluationControllerDeps {
  getCompanyId: () => number;
  mayWrite: () => boolean;
}

export function initRevaluationSection(deps: RevaluationControllerDeps): void {
  const revalStatus = el<HTMLParagraphElement>('#reval-status');
  const revalDateInput = el<HTMLInputElement>('#reval-date');
  const revalPreviewBtn = el<HTMLButtonElement>('#reval-preview-btn');
  const revalPostBtn = el<HTMLButtonElement>('#reval-post-btn');
  const previewSeq = createRequestSequence();
  let lastPreview: FxRevaluationPreview | null = null;
  let postingInFlight = false;

  // Invalidate any displayed preview when the balance sheet date changes so the
  // post button can never submit a stale preview from a previous date.
  const invalidatePreview = (): void => {
    previewSeq.invalidate();
    lastPreview = null;
    show(el('#reval-preview'), false);
    show(el('#reval-post-wrap'), false);
  };
  revalDateInput.addEventListener('change', invalidatePreview);
  revalDateInput.addEventListener('input', invalidatePreview);

  function renderPreview(preview: FxRevaluationPreview): void {
    lastPreview = preview;
    show(el('#reval-preview'), true);

    const ratesLine = el('#reval-rates');
    if (preview.closing_rates.length > 0) {
      const rateParts = preview.closing_rates.map((r) => {
        const src =
          r.source === 'manuell' ? t('manuell', 'manual') : `Norges Bank ${isoDate(r.quoted_on)}`;
        return `1 ${r.currency} = ${formatExchangeRate(r.closing_rate)} NOK (${src})`;
      });
      ratesLine.textContent = t(
        `Sluttkurser per ${isoDate(preview.as_of_date)}: ${rateParts.join(' · ')}`,
        `Closing rates as of ${isoDate(preview.as_of_date)}: ${rateParts.join(' · ')}`,
      );
    } else {
      ratesLine.textContent = t(
        `Ingen utenlandske valutaer med åpne poster per ${isoDate(preview.as_of_date)}.`,
        `No foreign currencies with open items as of ${isoDate(preview.as_of_date)}.`,
      );
    }

    el('#reval-gain').textContent = kroner(preview.total_unrealized_gain);
    el('#reval-loss').textContent = kroner(preview.total_unrealized_loss);
    const netOre = parseOreBigInt(preview.net_fx_effect);
    el('#reval-net').textContent = `${netOre > 0n ? '+' : ''}${kroner(preview.net_fx_effect)}`;

    const warningsBox = el('#reval-warnings');
    if (preview.warnings.length > 0) {
      const ul = node('ul');
      for (const warning of preview.warnings) {
        ul.append(node('li', warning));
      }
      warningsBox.replaceChildren(
        node('strong', t('Merknader før bokføring', 'Notes before posting')),
        ul,
      );
      show(warningsBox, true);
    } else {
      warningsBox.replaceChildren();
      show(warningsBox, false);
    }

    if (preview.items.length === 0) {
      show(el('#reval-empty'), true);
      show(el('#reval-tables'), false);
      show(el('#reval-post-wrap'), false);
      return;
    }

    show(el('#reval-empty'), false);
    show(el('#reval-tables'), true);

    const itemsBody = el('#reval-items-body');
    const itemRows: HTMLElement[] = [];
    for (const item of preview.items) {
      const tr = node('tr');
      const gainOre = parseOreBigInt(item.unrealized_gain);
      const lossOre = parseOreBigInt(item.unrealized_loss);
      const diffCell = node('td', kroner('0.00'), 'num');
      if (gainOre > 0n) {
        diffCell.textContent = `+${kroner(item.unrealized_gain)} (8060)`;
        diffCell.classList.add('fx-gain-text');
      } else if (lossOre > 0n) {
        diffCell.textContent = `-${kroner(item.unrealized_loss)} (8160)`;
        diffCell.classList.add('fx-loss-text');
      }
      const docCell = node('td', `${item.document_number} (${isoDate(item.document_date)})`);
      docCell.setAttribute('data-no-translate', '');
      const partyCell = node('td', item.party_name);
      partyCell.setAttribute('data-no-translate', '');
      tr.append(
        node('td', translateText(revaluationKindLabel(item.kind))),
        docCell,
        partyCell,
        node('td', formatCurrencyAmount(item.open_foreign_amount, item.currency), 'num'),
        node('td', kroner(item.carrying_nok), 'num'),
        node('td', formatExchangeRate(item.closing_rate), 'num'),
        node('td', kroner(item.closing_nok), 'num'),
        diffCell,
      );
      itemRows.push(tr);
    }
    itemsBody.replaceChildren(...itemRows);

    const linesBody = el('#reval-lines-body');
    const lineRows: HTMLElement[] = [];
    if (preview.lines.length === 0) {
      const tr = node('tr');
      const td = node(
        'td',
        t(
          'Ingen urealisert kursdifferanse å bokføre per valgt dato.',
          'No unrealised currency difference to post as of the selected date.',
        ),
        'muted',
      );
      td.colSpan = 5;
      tr.append(td);
      lineRows.push(tr);
    } else {
      for (const line of preview.lines) {
        const tr = node('tr');
        const linePartyCell = node('td', line.party_name ?? '–');
        if (line.party_name) linePartyCell.setAttribute('data-no-translate', '');
        const lineDescCell = node('td', line.description);
        lineDescCell.setAttribute('data-no-translate', '');
        tr.append(
          node('td', `${line.account_number} ${line.account_description}`),
          linePartyCell,
          lineDescCell,
          node('td', !isZeroDecimal(line.debit) ? kroner(line.debit) : '', 'num'),
          node('td', !isZeroDecimal(line.credit) ? kroner(line.credit) : '', 'num'),
        );
        lineRows.push(tr);
      }
    }
    linesBody.replaceChildren(...lineRows);

    el('#reval-sum-debit').textContent = kroner(preview.total_debit);
    el('#reval-sum-credit').textContent = kroner(preview.total_credit);
    show(el('#reval-post-wrap'), deps.mayWrite() && preview.lines.length > 0);
  }

  revalPreviewBtn.addEventListener('click', () => {
    if (postingInFlight) return;
    const asOf = revalDateInput.value;
    if (!asOf) {
      setStatus(
        revalStatus,
        t(
          'Velg en balansedato før du forhåndsviser valutavurderingen.',
          'Select a balance sheet date before previewing the currency revaluation.',
        ),
      );
      return;
    }
    const ticket = previewSeq.next();
    clearStatus(revalStatus);
    show(el('#reval-receipt'), false);
    revalPreviewBtn.disabled = true;
    void previewFxRevaluation(deps.getCompanyId(), asOf)
      .then((preview) => {
        if (!previewSeq.isCurrent(ticket)) return;
        renderPreview(preview);
      })
      .catch((error: unknown) => {
        if (!previewSeq.isCurrent(ticket)) return;
        setStatus(
          revalStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke beregnet valutavurderingen.',
                'Could not calculate the currency revaluation.',
              ),
        );
      })
      .finally(() => {
        if (previewSeq.isCurrent(ticket)) revalPreviewBtn.disabled = false;
      });
  });

  revalPostBtn.addEventListener('click', () => {
    if (postingInFlight || !deps.mayWrite()) return;
    if (lastPreview === null || lastPreview.lines.length === 0) return;
    if (revalDateInput.value !== lastPreview.as_of_date) {
      invalidatePreview();
      return;
    }
    const preview = lastPreview;
    const ok = window.confirm(
      t(
        `Bokføre urealisert valutavurdering per ${isoDate(preview.as_of_date)}?\n\n` +
          `Urealisert valutagevinst (8060): ${kroner(preview.total_unrealized_gain)}\n` +
          `Urealisert valutatap (8160): ${kroner(preview.total_unrealized_loss)}\n` +
          `Sum bilag (debet = kredit): ${kroner(preview.total_debit)}\n\n` +
          'Bilaget bokføres uten mva i journal BILAG og kan reverseres som vanlig bilag ved behov.',
        `Post unrealised FX revaluation as of ${isoDate(preview.as_of_date)}?\n\n` +
          `Unrealised FX gain (8060): ${kroner(preview.total_unrealized_gain)}\n` +
          `Unrealised FX loss (8160): ${kroner(preview.total_unrealized_loss)}\n` +
          `Voucher total (debit = credit): ${kroner(preview.total_debit)}\n\n` +
          'The voucher is posted without VAT in the BILAG journal and can be reversed like a regular voucher if needed.',
      ),
    );
    if (!ok) return;
    previewSeq.invalidate();
    postingInFlight = true;
    revalPostBtn.disabled = true;
    revalPreviewBtn.disabled = true;
    revalDateInput.disabled = true;
    clearStatus(revalStatus);
    const rates: Record<string, string> = {};
    for (const r of preview.closing_rates) {
      rates[r.currency] = r.closing_rate;
    }
    const desc = el<HTMLInputElement>('#reval-desc').value.trim() || null;
    void postFxRevaluation(deps.getCompanyId(), {
      as_of_date: preview.as_of_date,
      rates: Object.keys(rates).length > 0 ? rates : null,
      description: desc,
    })
      .then((booked) => {
        el('#reval-receipt-title').textContent = t(
          `Valutavurdering bokført som bilag ${booked.voucher_no} (${isoDate(booked.as_of_date)})`,
          `Currency revaluation posted as voucher ${booked.voucher_no} (${isoDate(booked.as_of_date)})`,
        );
        el('#reval-receipt-meta').textContent = t(
          `Gevinst 8060: ${kroner(booked.total_unrealized_gain)} · Tap 8160: ${kroner(booked.total_unrealized_loss)} · Sum bilag: ${kroner(booked.total_debit)}`,
          `Gain 8060: ${kroner(booked.total_unrealized_gain)} · Loss 8160: ${kroner(booked.total_unrealized_loss)} · Voucher total: ${kroner(booked.total_debit)}`,
        );
        const link = el<HTMLAnchorElement>('#reval-receipt-link');
        link.href = revaluationVoucherUrl(booked.voucher_no, booked.as_of_date);
        show(el('#reval-receipt'), true);
        show(el('#reval-post-wrap'), false);
        el<HTMLInputElement>('#reval-desc').value = '';
        lastPreview = null;
      })
      .catch((error: unknown) => {
        setStatus(
          revalStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke bokført valutavurderingen.',
                'Could not post the currency revaluation.',
              ),
        );
      })
      .finally(() => {
        postingInFlight = false;
        revalPostBtn.disabled = false;
        revalPreviewBtn.disabled = false;
        revalDateInput.disabled = false;
      });
  });
}
