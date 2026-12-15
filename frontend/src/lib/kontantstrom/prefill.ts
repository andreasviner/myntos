import {
  ApiError,
  INVOICE_PAYMENT_TYPE,
  downloadMvaDocument,
  getMvaFiling,
  listCashFlow,
  type CashFlowEntry,
  type KontantstromPrefill,
  type MvaFiling,
  type Summary,
} from '../api';
import {
  foldCorrections,
  hasDocument,
  resolveEditableEntry,
  type RegisterRow,
} from '../corrections';
import { resolveParty } from '../counterparty';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { consumeKiHandoff } from '../kirouter';
import { canInCompany } from '../session';
import { SOURCE_LABEL, type KontantstromContext } from './state';

export interface PrefillController {
  renderSummary(summary: Summary, rows: RegisterRow[]): void;
  fillFromMva(filingId: number): Promise<void>;
  applyUrlAndHandoffPrefills(
    dateInput: HTMLInputElement,
    refreshVatForDate: (rawDate: string) => Promise<void>,
  ): Promise<void>;
}

export function createPrefill(ctx: KontantstromContext): PrefillController {
  function fillCreditCardSettlement(balance: string): void {
    if (!canInCompany(ctx.company, 'ledger:write')) return;
    ctx.actions.endEdit();
    ctx.actions.closeSplit();
    ctx.actions.clearMarks();
    ctx.actions.clearFile();
    ctx.warningList.replaceChildren();
    ctx.warningList.hidden = true;
    ctx.actions.revealFields();

    const outRadio = ctx.form.querySelector<HTMLInputElement>(
      'input[name="direction"][value="ut"]',
    );
    if (outRadio !== null) {
      outRadio.checked = true;
      ctx.touched.add('direction');
    }
    ctx.actions.fillTypes();
    ctx.actions.fillParties();
    if ([...ctx.typeSelect.options].some((opt) => opt.value === 'kredittkort_oppgjor')) {
      ctx.typeSelect.value = 'kredittkort_oppgjor';
      ctx.actions.applyType();
      ctx.touched.add('type_code');
    }
    ctx.taxSelect.value = '0';
    ctx.touched.add('tax_code');
    ctx.paymentMethodSelect.value = 'bank';
    el<HTMLInputElement>('#date-input').value = todayIso();
    const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
    if (amount !== null) {
      amount.value = balance;
      ctx.touched.add('gross_amount');
    }
    ctx.descriptionBox.value = t('Betaling av kredittkortregning', 'Credit card statement payment');
    ctx.ownDescription = true;
    ctx.touched.add('description');
    ctx.readWith = ctx.descriptionBox.value;
    ctx.actions.syncAiFillButton();
    ctx.actions.syncPaymentMethodGuard();
    ctx.actions.syncPartialVatVisibility();
    ctx.actions.syncFormLabels();
    ctx.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
    amount?.focus({ preventScroll: true });
  }

  el<HTMLButtonElement>('#pay-card-btn').addEventListener('click', () => {
    fillCreditCardSettlement(ctx.lastCreditCardBalance);
  });

  /** Tallene ved siden av skjemaet, og det ene av dem som ber om noe. */
  function renderSummary(summary: Summary, rows: RegisterRow[]): void {
    const count = summary.entry_count;
    el('#side-year').textContent =
      `${count} ${count === 1 ? 'føring' : 'føringer'} i ${summary.financial_year}`;

    el('#fig-cash').textContent = kroner(summary.cash_position);
    ctx.lastCreditCardBalance = summary.credit_card_balance ?? '0.00';
    const cardBalanceNum = Number(ctx.lastCreditCardBalance);
    show(el('#fig-card-row'), cardBalanceNum !== 0);
    if (cardBalanceNum !== 0) {
      el('#fig-card').textContent = kroner(ctx.lastCreditCardBalance);
    }
    show(el('#pay-card-wrap'), cardBalanceNum > 0 && ctx.mayWrite);
    const payrollPayable = summary.payroll_payable ?? '0.00';
    const payrollPayableNum = Number(payrollPayable);
    show(el('#fig-payroll-row'), payrollPayableNum > 0);
    if (payrollPayableNum > 0) {
      el('#fig-payroll').textContent = kroner(payrollPayable);
    }
    show(el('#pay-payroll-wrap'), payrollPayableNum > 0 && ctx.mayWrite);
    el('#fig-in').textContent = kroner(summary.total_in);
    el('#fig-out').textContent = kroner(summary.total_out);

    const net = el('#fig-net');
    net.textContent = kroner(summary.net);
    net.className = Number(summary.net) < 0 ? 'amount-out' : 'amount-in';

    // Positivt betyr å betale. Det som skyldes nå, over alle år: terminer som
    // ikke er sendt, og sendte som ikke er betalt (2700, 2710 og 2740). Lest
    // av bøkene, ikke en mva-melding, og oversikten sier ikke noe annet enn det.
    el('#fig-vat').textContent = kroner(summary.vat_position);
    el('#fig-vat-note').textContent =
      Number(summary.vat_position) >= 0 ? '(anslått å betale)' : '(anslått til gode)';

    // Bokføringsloven § 10 krever at en føring er dokumentert. Ingenting går
    // galt før noen spør, og derfor er dette det ene tallet her som er verdt å
    // telle høyt.
    //
    // Telt over hendelser og ikke over bilag. En retting lager to nye bilag
    // uten PDF på seg, og arkivet er append-only, så kvitteringen blir liggende
    // på den føringen som ble motpostert. Telt per bilag ville hver retting
    // meldt om manglende dokumentasjon for et kjøp som er dokumentert, og det
    // ene tallet som skal bety noe ville blitt støy.
    if (!ctx.actions.isRegisterFiltered()) {
      const missing = rows.filter(
        (row) => !hasDocument(row) && !row.lead.is_reversal && row.lead.reversed_by_id === null,
      ).length;
      const flag = el('#missing-docs');
      flag.textContent =
        missing === 1
          ? ctx.mayWrite
            ? t(
                'En føring mangler bilag. Legg ved PDF-en i registeret under.',
                '1 entry is missing a voucher document. Attach the PDF in the register below.',
              )
            : t('En føring mangler bilag.', '1 entry is missing a voucher document.')
          : ctx.mayWrite
            ? t(
                `${missing} føringer mangler bilag. Legg ved PDF-en i registeret under.`,
                `${missing} entries are missing a voucher document. Attach the PDF in the register below.`,
              )
            : t(
                `${missing} føringer mangler bilag.`,
                `${missing} entries are missing a voucher document.`,
              );
      flag.hidden = missing === 0;
    }
  }

  /**
   * Fyll skjemaet med betalingen av en sendt mva-melding («Før betalingen» på
   * /mva/).
   *
   * Den sendte meldingen sier allerede alt som skal føres: beløpet, kategorien,
   * hvem som får pengene og KID-en, og kvitteringen fra Skatteetaten er bilaget.
   * Beløpet er det som gjenstår (`unpaid`), ikke meldingens tall: etter en
   * korrigering av en betalt melding er det bare forskjellen.
   * Før 2026-11-02 måtte eieren skrive det av selv og laste ned PDF-en for å
   * legge den ved igjen. KI leser ingenting her: det er ingenting å gjette.
   *
   * Feltene som kommer fra meldingen, regnes som rørt, så et bilag fra banken
   * lagt ved etterpå kan foreslå datoen uten å skrive over beløpet. Datoen er
   * dagens: den skal være dagen pengene gikk, og det vet bare personen.
   */
  async function fillFromMva(filingId: number): Promise<void> {
    let filing: MvaFiling;
    try {
      filing = await getMvaFiling(ctx.company.id, filingId);
    } catch (error: unknown) {
      setStatus(
        ctx.formStatus,
        error instanceof ApiError ? error.message : 'Vi fikk ikke hentet mva-meldingen.',
      );
      return;
    }
    if (filing.paid_by !== null) {
      setStatus(
        ctx.formStatus,
        `Betalingen for ${filing.period_label} er allerede ført, som bilag ` +
          `${filing.paid_by.voucher_no} ${isoDate(filing.paid_by.date)}.`,
        'ok',
      );
      return;
    }
    // Null på en melding som ikke er sendt, og på en som en korrigering har
    // erstattet: det er den nyeste meldingen som sier hva som skyldes.
    if (filing.unpaid === null || filing.unpaid === '0.00') {
      setStatus(
        ctx.formStatus,
        `Denne meldingen for ${filing.period_label} har ingen betaling å føre.`,
      );
      return;
    }
    const unpaid = filing.unpaid;
    const refund = unpaid.startsWith('-');

    ctx.actions.clearFile();
    ctx.actions.closeSplit();
    ctx.actions.hidePostedReceipt();
    ctx.actions.revealFields();
    const direction = ctx.form.querySelector<HTMLInputElement>(
      `input[name="direction"][value="${refund ? 'inn' : 'ut'}"]`,
    );
    if (direction !== null) direction.checked = true;
    ctx.actions.fillTypes();
    ctx.actions.fillParties();
    ctx.actions.syncFormLabels();
    ctx.typeSelect.value = refund ? 'mva_tilgode' : 'mva_oppgjor';
    ctx.actions.applyType();
    const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
    // Det som gjenstår etter meldingen, ikke det betalingsinformasjonen sier:
    // det er dette 2740 står med, og det er dette /mva/ kjenner igjen
    // betalingen på.
    if (amount !== null) amount.value = unpaid.replace('-', '');
    el<HTMLInputElement>('#date-input').value = todayIso();
    ctx.descriptionBox.value = refund
      ? `Tilbakebetaling av mva for ${filing.period_label}`
      : `Betaling av mva for ${filing.period_label}` +
        (filing.payment_kid !== null ? `, KID ${filing.payment_kid}` : '');
    ctx.readWith = ctx.descriptionBox.value;
    ctx.ownDescription = true;
    ctx.actions.setPartyText(
      'Skatteetaten',
      resolveParty('Skatteetaten', ctx.parties, ctx.actions.preferredPartyType()),
    );
    for (const name of ['direction', 'type_code', 'tax_code', 'gross_amount', 'party_id']) {
      ctx.touched.add(name);
    }
    for (const name of ['type_code', 'gross_amount', 'description']) {
      ctx.actions.markField(name, 'Fra mva-meldingen');
    }

    const receipt = filing.documents.find((document_) => document_.data_type === 'kvittering');
    let attached = false;
    if (receipt !== undefined) {
      try {
        const blob = await downloadMvaDocument(ctx.company.id, filing.id, 'kvittering');
        ctx.chosen = [new File([blob], receipt.filename, { type: receipt.content_type })];
        ctx.actions.showFiles();
        attached = true;
      } catch {
        // Skjemaet står fylt ut likevel; linjen under sier at PDF-en mangler.
      }
    }
    setStatus(
      ctx.formStatus,
      (attached
        ? t(
            'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag. ',
            'Filled in from the VAT return, with the receipt from Skatteetaten attached. ',
          )
        : t(
            'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved kvitteringen fra banken. ',
            'Filled in from the VAT return. The receipt has not been fetched yet, so attach the bank receipt. ',
          )) +
        (refund
          ? t(
              'Sett datoen til dagen pengene kom inn på kontoen.',
              'Set the date to the day the refund arrived in the bank account.',
            )
          : t(
              'Sett datoen til dagen pengene gikk fra kontoen.',
              'Set the date to the day the payment left the bank account.',
            )),
      'ok',
    );
    ctx.actions.syncAiFillButton();
    ctx.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  async function applyUrlAndHandoffPrefills(
    dateInput: HTMLInputElement,
    refreshVatForDate: (rawDate: string) => Promise<void>,
  ): Promise<void> {
    // «Før betalingen» på /mva/. Fjernes fra adressen, så en ny lasting av
    // siden ikke fyller skjemaet en gang til over det personen har skrevet.
    const params = new URLSearchParams(window.location.search);
    const filingId = Number(params.get('mva'));
    if (params.has('mva')) {
      params.delete('mva');
      const rest = params.toString();
      history.replaceState(
        null,
        '',
        `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`,
      );
    }
    // «Registrer inntekt» og «Registrer betaling» på oversikten. Retningen er
    // personens eget svar, gitt med knappen de valgte, så den merkes som
    // rørt: bilaget leses da i den retningen, og forslaget overstyrer den
    // ikke. Skjemaet forblir uten standard for alle som kommer hit på annet
    // vis (for eksempel via «Betaling» i toppmenyen). Fjernes fra adressen av
    // samme grunn som `mva` over.
    const retning = params.get('retning');
    if (params.has('retning')) {
      params.delete('retning');
      const rest = params.toString();
      history.replaceState(
        null,
        '',
        `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`,
      );
    }
    if (ctx.mayWrite && (retning === 'inn' || retning === 'ut')) {
      const chosenDirection = ctx.form.querySelector<HTMLInputElement>(
        `input[name="direction"][value="${retning}"]`,
      );
      if (chosenDirection !== null) {
        chosenDirection.checked = true;
        ctx.touched.add('direction');
        ctx.actions.fillTypes();
        ctx.actions.fillParties();
        ctx.actions.syncFormLabels();
      }
    }
    if (ctx.mayWrite && Number.isInteger(filingId) && filingId > 0) await fillFromMva(filingId);

    const importParam = params.get('import');
    if (params.has('import')) {
      params.delete('import');
      const rest = params.toString();
      history.replaceState(
        null,
        '',
        `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`,
      );
    }
    if (ctx.mayWrite && importParam === 'excel') {
      ctx.actions.setBulkPanelOpen(true, true);
    }

    // «Før lønnsutbetaling» på /lonn/ eller «Før forskuddstrekk» / «Før arbeidsgiveravgift» på /amelding/.
    const prefillType = params.get('type');
    const prefillAmount = params.get('belop');
    const prefillDate = params.get('dato');
    const prefillText = params.get('tekst');
    const prefillPart = params.get('part');
    if (
      params.has('type') ||
      params.has('belop') ||
      params.has('dato') ||
      params.has('tekst') ||
      params.has('part')
    ) {
      for (const k of ['type', 'belop', 'dato', 'tekst', 'part']) params.delete(k);
      const rest = params.toString();
      history.replaceState(
        null,
        '',
        `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`,
      );
    }
    if (ctx.mayWrite && prefillType) {
      const matchedType = ctx.catalogue.types.find((entry) => entry.code === prefillType);
      if (matchedType !== undefined) {
        ctx.actions.endEdit();
        ctx.actions.closeSplit();
        ctx.actions.clearMarks();
        ctx.actions.revealFields();
        if (prefillDate && /^\d{4}-\d{2}-\d{2}$/.test(prefillDate)) {
          dateInput.value = prefillDate;
          ctx.touched.add('occurred_on');
          await refreshVatForDate(dateInput.value);
        }
        const dirRadio = ctx.form.querySelector<HTMLInputElement>(
          `input[name="direction"][value="${matchedType.direction}"]`,
        );
        if (dirRadio !== null) {
          dirRadio.checked = true;
          ctx.touched.add('direction');
        }
        ctx.actions.fillTypes();
        ctx.actions.fillParties();
        ctx.typeSelect.value = matchedType.code;
        ctx.actions.applyType();
        ctx.touched.add('type_code');
        ctx.touched.add('tax_code');
        const amountInput = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
        if (amountInput !== null && prefillAmount) {
          amountInput.value = prefillAmount;
          ctx.touched.add('gross_amount');
        }
        if (prefillText) {
          ctx.descriptionBox.value = prefillText;
          ctx.ownDescription = true;
          ctx.touched.add('description');
        }
        if (prefillPart) {
          const matchedParty =
            ctx.parties.find((p) => p.name.toLowerCase() === prefillPart.trim().toLowerCase()) ??
            null;
          ctx.actions.setPartyText(matchedParty?.name ?? prefillPart.trim(), matchedParty);
          ctx.touched.add('party_id');
        }
        ctx.actions.syncPaymentMethodGuard();
        ctx.actions.syncPartialVatVisibility();
        ctx.actions.syncFormLabels();
        ctx.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }

    // «Rediger betaling» på /bilag/: åpner betalingen direkte i redigeringsskjemaet.
    const editId = Number(params.get('rediger'));
    const editYear = Number(params.get('aar'));
    if (params.has('rediger') || params.has('aar')) {
      params.delete('rediger');
      params.delete('aar');
      const rest = params.toString();
      history.replaceState(
        null,
        '',
        `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`,
      );
    }
    if (ctx.mayWrite && Number.isInteger(editId) && editId > 0) {
      let target = resolveEditableEntry(ctx.currentRows, editId);
      if (target === null && Number.isInteger(editYear) && editYear >= 2000 && editYear <= 2100) {
        const yearEntries = await listCashFlow(ctx.company.id, {
          financial_year: editYear,
          limit: 500,
        }).catch((): CashFlowEntry[] => []);
        target = resolveEditableEntry(foldCorrections(yearEntries), editId);
      }
      if (target === null) {
        const broader = await listCashFlow(ctx.company.id, 500).catch((): CashFlowEntry[] => []);
        target = resolveEditableEntry(foldCorrections(broader), editId);
      }
      if (target !== null) {
        if (target.type_code === INVOICE_PAYMENT_TYPE) {
          ctx.actions.focusRegisterEntry(target.id);
          setStatus(
            ctx.pageStatus,
            'En innbetaling på faktura kan ikke redigeres her. Bruk «Reverser» på linjen og registrer den riktige betalingen på fakturaen.',
          );
        } else {
          ctx.actions.beginEdit(target);
        }
      }
    }

    const handoff = consumeKiHandoff('kontantstrom_fyll', ctx.company.id);
    if (ctx.mayWrite && handoff !== null) {
      const prefill: KontantstromPrefill = handoff.kontantstrom;
      if (prefill.direction === 'inn' || prefill.direction === 'ut') {
        const dirRadio = ctx.form.querySelector<HTMLInputElement>(
          `input[name="direction"][value="${prefill.direction}"]`,
        );
        if (dirRadio !== null) {
          dirRadio.checked = true;
          ctx.actions.fillTypes();
          ctx.actions.fillParties();
          ctx.actions.syncFormLabels();
        }
      }
      if (prefill.description !== null && prefill.description !== '') {
        ctx.descriptionBox.value = prefill.description;
        ctx.written = prefill.description;
        ctx.readWith = prefill.description;
        ctx.ownDescription = false;
        ctx.actions.markField('description', SOURCE_LABEL.ki, 'ki');
      }
      const hasFields =
        prefill.gross_amount !== null ||
        prefill.type_code !== null ||
        prefill.counterparty_name !== null ||
        prefill.party_id !== null ||
        prefill.occurred_on !== null;
      if (hasFields) {
        ctx.actions.revealFields();
        if (prefill.occurred_on !== null) {
          dateInput.value = prefill.occurred_on;
          ctx.actions.markField('occurred_on', SOURCE_LABEL.ki, 'ki');
          await refreshVatForDate(dateInput.value);
          ctx.actions.fillTypes();
        }
        if (prefill.type_code !== null) {
          const matchedType = ctx.catalogue.types.find((entry) => entry.code === prefill.type_code);
          if (matchedType !== undefined) {
            ctx.typeSelect.value = matchedType.code;
            ctx.actions.applyType();
            ctx.actions.markField('type_code', SOURCE_LABEL.ki, 'ki');
            const allowedCodes = new Set(ctx.catalogue.tax_codes.map((c) => c.code));
            if (prefill.tax_code !== null && allowedCodes.has(prefill.tax_code)) {
              ctx.taxSelect.value = prefill.tax_code;
            }
            ctx.actions.markField('tax_code', SOURCE_LABEL.ki, 'ki');
            ctx.actions.syncPartialVatVisibility();
          }
        }
        if (prefill.gross_amount !== null) {
          const amountInput = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
          if (amountInput !== null) {
            amountInput.value = prefill.gross_amount;
            ctx.actions.markField('gross_amount', SOURCE_LABEL.ki, 'ki');
          }
        }
        if (prefill.party_id !== null) {
          const matchedParty = ctx.parties.find((p) => p.id === prefill.party_id) ?? null;
          ctx.actions.setPartyText(matchedParty?.name ?? prefill.counterparty_name ?? '', matchedParty);
          ctx.actions.markField('party_id', SOURCE_LABEL.ki, 'ki');
        } else if (prefill.counterparty_name !== null) {
          ctx.actions.setPartyText(prefill.counterparty_name, null);
          ctx.actions.markField('party_id', SOURCE_LABEL.ki, 'ki');
        }
        setStatus(
          ctx.formStatus,
          'Fylt ut fra beskrivelsen din. Kontroller feltene og legg gjerne ved bilag før du fører.',
          'ok',
        );
      }
      ctx.actions.syncAiFillButton();
    }
  }

  return {
    renderSummary,
    fillFromMva,
    applyUrlAndHandoffPrefills,
  };
}
