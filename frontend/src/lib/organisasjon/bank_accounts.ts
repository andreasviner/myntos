/**
 * Company bank accounts CRUD, primary promotion, and connected PSD2 balance badges.
 */

import { addBankAccount, ApiError, type BankAccount, type Company, deleteBankAccount, type OcrKidFormat, type OcrKidModulus, updateBankAccount } from '../api';
import { type ConnectedBankAccount, listConnectedBankAccounts } from '../api_bank_payments';
import { el, setStatus, show } from '../dom';
import { formatIban, isoDate, kontonummer, kroner } from '../format';
import { t } from '../i18n';
import { buildKidPreview, effectiveKidLength, formatOcrSummaryBadge, hasCustomKidSettings, KID_DEFAULT_OPAQUE_LENGTH, KID_MAX_LENGTH, minKidLengthForFormat, normalizeKidFormat, normalizeKidModulus, ocrBankGuide } from '../kid';
import { canInCompany } from '../session';
import { pencil, type OrgContext } from './state';

export function createBankAccounts(ctx: OrgContext) {
  // --- Kontonumrene ------------------------------------------------------------
  //
  // The one collection on a page of facts, and it is a collection because a
  // company is paid into as many accounts as its bank gave it: a driftskonto to
  // invoice against, a skattetrekkskonto that skattebetalingsloven § 5-12
  // requires be kept apart. The marked one is where an invoice goes when it
  // says nothing else, and /faktura/ is where it says something else.

  const kontoStatus = el<HTMLParagraphElement>('#konto-status');

  /**
   * The account row open for editing, `'ny'` for the add form, or null.
   *
   * By id rather than by element, for the same reason `redigerer` is by key:
   * the list is rebuilt from scratch on every draw, so a held element would be
   * an orphan a moment later.
   */
  let redigererKonto: number | 'ny' | null = null;

  /** Adopt a company the account endpoints answered with, and redraw. */
  function kontoLagret(saved: Company, melding: string): void {
    ctx.state.companies = ctx.state.companies.map((item) => (item.id === saved.id ? saved : item));
    ctx.state.selskap = saved;
    redigererKonto = null;
    ctx.state.orgSeriesCompanyId = null;
    ctx.actions.showSelskap();
    setStatus(kontoStatus, melding, 'ok');
  }

  /** A small button in an account row. */
  function kontoKnapp(tekst: string, handling: () => Promise<void>): HTMLButtonElement {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-ghost btn-small';
    button.textContent = tekst;
    button.addEventListener('click', () => {
      button.disabled = true;
      setStatus(kontoStatus, '');
      void handling()
        .catch((error: unknown) => {
          setStatus(kontoStatus, error instanceof ApiError ? error.message : 'Ble ikke lagret.');
        })
        .finally(() => {
          button.disabled = false;
        });
    });
    return button;
  }

  /**
   * The number and the name, as a form. `konto` null means a new account.
   *
   * The account number is asked for grouped the way people read it; the backend
   * strips the separators and checks the mod-11 digit, which is the check that
   * matters: a transposed pair is discovered by a customer whose payment
   * bounced, weeks later, and an issued invoice cannot be corrected.
   */
  function kontoSkjema(company: Company, konto: BankAccount | null): HTMLFormElement {
    const form = document.createElement('form');
    form.className = 'org-endre';
    form.noValidate = true;

    const feltRad = (
      etikett: string,
      input: HTMLInputElement,
    ): HTMLLabelElement => {
      const wrap = document.createElement('label');
      wrap.className = 'org-konto-felt';
      const span = document.createElement('span');
      span.textContent = etikett;
      wrap.append(span, input);
      return wrap;
    };

    const nummer = document.createElement('input');
    nummer.type = 'text';
    nummer.autocomplete = 'off';
    nummer.maxLength = 34;
    nummer.placeholder = '1506.20.33158';
    nummer.setAttribute('aria-label', 'Kontonummer');
    nummer.value = konto === null ? '' : kontonummer(konto.account);

    const navn = document.createElement('input');
    navn.type = 'text';
    navn.autocomplete = 'off';
    navn.maxLength = 64;
    navn.placeholder = 'Navn, for eksempel Drift';
    navn.setAttribute('aria-label', 'Navn på kontoen');
    navn.value = konto?.label ?? '';

    const ibanInput = document.createElement('input');
    ibanInput.type = 'text';
    ibanInput.autocomplete = 'off';
    ibanInput.maxLength = 42;
    ibanInput.placeholder = 'F.eks. NO93 8601 1117 947';
    ibanInput.setAttribute('aria-label', 'IBAN');
    ibanInput.value = konto?.iban ? formatIban(konto.iban) : '';

    const bicInput = document.createElement('input');
    bicInput.type = 'text';
    bicInput.autocomplete = 'off';
    bicInput.maxLength = 16;
    bicInput.placeholder = 'F.eks. DNBANOKK';
    bicInput.setAttribute('aria-label', 'BIC/SWIFT');
    bicInput.value = konto?.bic ?? '';

    const felter = document.createElement('div');
    felter.className = 'org-konto-felter';
    felter.append(
      feltRad('Kontonummer', nummer),
      feltRad('Navn på kontoen (valgfritt)', navn),
      feltRad('IBAN (valgfritt)', ibanInput),
      feltRad('BIC/SWIFT (valgfritt)', bicInput),
    );

    const ocrHead = document.createElement('div');
    ocrHead.className = 'org-konto-ocr-head';

    const ocrLabel = document.createElement('label');
    ocrLabel.className = 'org-konto-ocr';
    const ocrCheck = document.createElement('input');
    ocrCheck.type = 'checkbox';
    ocrCheck.checked = Boolean(konto?.ocr_enabled);
    const ocrSpan = document.createElement('span');
    ocrSpan.textContent = t(
      'Kontoen har OCR-avtale (KID) i banken',
      'Account has an OCR (KID) agreement with the bank',
    );
    ocrLabel.append(ocrCheck, ocrSpan);

    const ocrHelpLink = document.createElement('a');
    ocrHelpLink.className = 'org-konto-ocr-help';
    ocrHelpLink.href = '/kid-og-ocr/';
    ocrHelpLink.target = '_blank';
    ocrHelpLink.rel = 'noopener';
    ocrHelpLink.textContent = t(
      'Slik setter du opp OCR/KID i banken',
      'How to set up OCR/KID with your bank',
    );
    ocrHead.append(ocrLabel, ocrHelpLink);

    // Per-account OCR KID format, fixed/variable length, and modulus (DNB, SpareBank 1, Nets).
    const ocrPanel = document.createElement('div');
    ocrPanel.className = 'org-konto-ocr-panel';

    const formatSelect = document.createElement('select');
    formatSelect.setAttribute('aria-label', t('KID-stil', 'KID style'));
    formatSelect.append(
      new Option(
        t('Unik KID (uten mønster)', 'Unique KID (no pattern)'),
        'unik',
      ),
      new Option(
        t('Dato + fakturanummer (f.eks. 2026121356)', 'Date + invoice number (e.g. 2026121356)'),
        'dato_faktura',
      ),
      new Option(
        t('År + fakturanummer (f.eks. 2026000055)', 'Year + invoice number (e.g. 2026000055)'),
        'aar_faktura',
      ),
      new Option(
        t('Kun fakturanummer (f.eks. 0000000059)', 'Invoice number only (e.g. 0000000059)'),
        'faktura',
      ),
    );
    formatSelect.value = normalizeKidFormat(konto?.ocr_kid_format);

    const lengthSelect = document.createElement('select');
    lengthSelect.setAttribute('aria-label', t('KID-lengde', 'KID length'));

    const modulusSelect = document.createElement('select');
    modulusSelect.setAttribute(
      'aria-label',
      t('Modulus (kontrollsiffer)', 'Modulus (check digit)'),
    );
    modulusSelect.append(
      new Option(t('Modulus 10 (standard)', 'Modulus 10 (standard)'), 'mod10'),
      new Option(t('Modulus 11', 'Modulus 11'), 'mod11'),
    );
    modulusSelect.value = normalizeKidModulus(konto?.ocr_kid_modulus);

    const rebuildLengthOptions = (desiredLength: number | null) => {
      const fmt = normalizeKidFormat(formatSelect.value);
      const minLen = minKidLengthForFormat(fmt);
      lengthSelect.replaceChildren();
      lengthSelect.append(
        new Option(
          fmt === 'unik'
            ? t(
                `Automatisk (fast ${KID_DEFAULT_OPAQUE_LENGTH} siffer)`,
                `Automatic (fixed ${KID_DEFAULT_OPAQUE_LENGTH} digits)`,
              )
            : t('Automatisk (variabel lengde)', 'Automatic (variable length)'),
          '',
        ),
      );
      for (let len = minLen; len <= KID_MAX_LENGTH; len += 1) {
        lengthSelect.append(
          new Option(t(`Fast ${len} siffer`, `Fixed ${len} digits`), String(len)),
        );
      }
      if (desiredLength !== null && desiredLength >= minLen && desiredLength <= KID_MAX_LENGTH) {
        lengthSelect.value = String(desiredLength);
      } else if (desiredLength !== null && desiredLength < minLen) {
        lengthSelect.value = String(
          fmt === 'dato_faktura'
            ? Math.max(minLen, 12)
            : fmt === 'unik'
              ? KID_DEFAULT_OPAQUE_LENGTH
              : minLen,
        );
      } else {
        lengthSelect.value = '';
      }
    };
    rebuildLengthOptions(
      konto === null ? KID_DEFAULT_OPAQUE_LENGTH : (konto.ocr_kid_length ?? null),
    );

    const selectRad = (tekst: string, control: HTMLSelectElement): HTMLLabelElement => {
      const lbl = document.createElement('label');
      lbl.className = 'org-konto-felt';
      const span = document.createElement('span');
      span.textContent = tekst;
      lbl.append(span, control);
      return lbl;
    };

    const ocrGrid = document.createElement('div');
    ocrGrid.className = 'org-konto-ocr-grid';
    ocrGrid.append(
      selectRad(t('KID-stil', 'KID style'), formatSelect),
      selectRad(t('KID-lengde', 'KID length'), lengthSelect),
      selectRad(t('Modulus (kontrollsiffer)', 'Modulus (check digit)'), modulusSelect),
    );

    const ocrPreview = document.createElement('p');
    ocrPreview.className = 'org-konto-ocr-preview';
    const ocrWarn = document.createElement('p');
    ocrWarn.className = 'org-konto-ocr-warn';
    const ocrGuide = document.createElement('p');
    ocrGuide.className = 'org-konto-ocr-guide';

    const currentKidSettings = (): {
      format: OcrKidFormat;
      length: number | null;
      modulus: OcrKidModulus;
    } => {
      const format = normalizeKidFormat(formatSelect.value);
      const rawLen = lengthSelect.value.trim();
      const parsedLen = rawLen === '' ? null : Number.parseInt(rawLen, 10);
      const length = parsedLen !== null && Number.isFinite(parsedLen) ? parsedLen : null;
      const modulus = normalizeKidModulus(modulusSelect.value);
      return { format, length, modulus };
    };

    const syncOcrPanel = () => {
      const cfg = currentKidSettings();
      const showPanel =
        ocrCheck.checked ||
        hasCustomKidSettings({
          ocr_kid_format: cfg.format,
          ocr_kid_length: cfg.length,
          ocr_kid_modulus: cfg.modulus,
        });
      show(ocrPanel, showPanel);
      if (!showPanel) return;
      const sampleDate = new Date().toISOString().slice(0, 10);
      const sample5 = buildKidPreview('5', {
        issueDate: sampleDate,
        format: cfg.format,
        length: cfg.length,
        modulus: cfg.modulus,
      });
      const sample42 = buildKidPreview('42', {
        issueDate: sampleDate,
        format: cfg.format,
        length: cfg.length,
        modulus: cfg.modulus,
      });
      const effLen = effectiveKidLength(cfg.format, cfg.length);
      ocrPreview.textContent =
        cfg.format === 'unik'
          ? t(
              `Eksempler (ny unik KID ved utstedelse): ${sample5} · ${sample42} (${effLen} siffer)`,
              `Samples (new unique KID on issue): ${sample5} · ${sample42} (${effLen} digits)`,
            )
          : effLen !== null
            ? t(
                `Forhåndsvisning: faktura 5 → ${sample5} · faktura 42 → ${sample42} (${effLen} siffer)`,
                `Preview: invoice 5 → ${sample5} · invoice 42 → ${sample42} (${effLen} digits)`,
              )
            : t(
                `Forhåndsvisning: faktura 5 → ${sample5} (${sample5.length} siffer) · faktura 42 → ${sample42} (${sample42.length} siffer)`,
                `Preview: invoice 5 → ${sample5} (${sample5.length} digits) · invoice 42 → ${sample42} (${sample42.length} digits)`,
              );
      const guide = ocrBankGuide(cfg);
      ocrGuide.textContent = guide.hint;
      if (guide.warning !== null) {
        ocrWarn.textContent = guide.warning;
        show(ocrWarn, true);
      } else {
        ocrWarn.textContent = '';
        show(ocrWarn, false);
      }
    };

    ocrCheck.addEventListener('change', syncOcrPanel);
    formatSelect.addEventListener('change', () => {
      const prevLen = currentKidSettings().length;
      rebuildLengthOptions(prevLen);
      syncOcrPanel();
    });
    lengthSelect.addEventListener('change', syncOcrPanel);
    modulusSelect.addEventListener('change', syncOcrPanel);

    ocrPanel.append(ocrGrid, ocrPreview, ocrWarn, ocrGuide);
    syncOcrPanel();

    const lagre = document.createElement('button');
    lagre.type = 'submit';
    lagre.className = 'btn btn-primary btn-small';
    lagre.textContent = konto === null ? 'Legg til' : 'Lagre';

    const avbryt = document.createElement('button');
    avbryt.type = 'button';
    avbryt.className = 'btn btn-ghost btn-small';
    avbryt.textContent = 'Avbryt';
    avbryt.addEventListener('click', () => {
      redigererKonto = null;
      setStatus(kontoStatus, '');
      showKontoer(company);
    });

    const knapper = document.createElement('div');
    knapper.className = 'org-konto-knapper';
    knapper.append(lagre, avbryt);

    const hjelp = document.createElement('p');
    hjelp.className = 'field-hint org-endre-hjelp';
    hjelp.textContent =
      'Elleve siffer. Kontrollsifferet kontrolleres når du lagrer. Navnet er valgfritt og ' +
      'står ikke på fakturaen. IBAN og BIC/SWIFT er valgfritt, men kreves ved fakturering i ' +
      'utenlandsk valuta og vises på faktura og PDF. Slå bare på OCR-avtale (KID) hvis ' +
      'banken har aktivert dette på kontoen; uten avtale avviser kundens bank betalinger med KID.';

    form.append(felter, ocrHead, ocrPanel, knapper, hjelp);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const account = nummer.value.trim();
      if (account === '') {
        setStatus(kontoStatus, 'Skriv inn et kontonummer (11 siffer).');
        nummer.focus();
        return;
      }
      lagre.disabled = true;
      setStatus(kontoStatus, '');
      const kidCfg = currentKidSettings();
      const payload = {
        account,
        label: navn.value.trim(),
        iban: ibanInput.value.trim(),
        bic: bicInput.value.trim(),
        ocr_enabled: ocrCheck.checked,
        ocr_kid_format: kidCfg.format,
        ocr_kid_length: kidCfg.length,
        ocr_kid_modulus: kidCfg.modulus,
      };
      const request =
        konto === null
          ? addBankAccount(company.id, payload)
          : updateBankAccount(company.id, konto.id, payload);
      void request
        .then((saved) => {
          kontoLagret(saved, konto === null ? 'Kontoen er lagt til.' : 'Lagret.');
        })
        .catch((error: unknown) => {
          setStatus(kontoStatus, error instanceof ApiError ? error.message : 'Ble ikke lagret.');
        })
        .finally(() => {
          lagre.disabled = false;
        });
    });
    return form;
  }

  /** Lazy-fetched PSD2 connected accounts indexed by CompanyBankAccount.id for the active company. */
  let psd2AccountsCompanyId: number | null = null;
  let psd2AccountsByBankId = new Map<number, ConnectedBankAccount>();
  let psd2AccountsLoadSeq = 0;

  function psd2AccountRank(acct: ConnectedBankAccount): number {
    if (acct.consent_status === 'aktiv') return 3;
    if (acct.consent_status === 'utlop_snart') return 2;
    if (acct.consent_status === 'utlopt') return 1;
    return 0;
  }

  function formatPsd2BalanceAmount(amount: string, currency: string): string {
    const ccy = currency.trim().toUpperCase();
    if (ccy === '' || ccy === 'NOK') return kroner(amount);
    const num = Number(amount);
    if (!Number.isFinite(num)) return `${amount} ${ccy}`;
    return `${num.toLocaleString('nb-NO', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${ccy}`;
  }

  function appendPsd2KontoInfo(rad: HTMLDivElement, company: Company, konto: BankAccount): void {
    if (psd2AccountsCompanyId !== company.id) return;
    const connected = psd2AccountsByBankId.get(konto.id);
    if (connected === undefined) return;

    const linje = document.createElement('div');
    linje.className = 'org-konto-psd2';

    const merke = document.createElement('span');
    merke.className = 'org-konto-psd2-merke';
    if (connected.consent_status === 'utlopt') {
      merke.dataset.tone = 'fare';
      merke.textContent = 'Bankkobling (PSD2) · utløpt';
    } else if (connected.consent_status === 'utlop_snart') {
      merke.dataset.tone = 'varsel';
      merke.textContent = 'Bankkobling (PSD2) · utløper snart';
    } else {
      merke.textContent = 'Bankkobling (PSD2)';
    }
    linje.append(merke);

    const ccy = connected.balance_currency || connected.currency || 'NOK';
    const saldoDeler: string[] = [];
    if (connected.booked_balance !== null) {
      saldoDeler.push(`Bokført ${formatPsd2BalanceAmount(connected.booked_balance, ccy)}`);
    }
    if (connected.available_balance !== null) {
      saldoDeler.push(`Disponibelt ${formatPsd2BalanceAmount(connected.available_balance, ccy)}`);
    }
    if (saldoDeler.length > 0) {
      const saldoSpan = document.createElement('span');
      saldoSpan.className = 'org-konto-psd2-saldo';
      saldoSpan.textContent = saldoDeler.join(' · ');
      linje.append(saldoSpan);
    }

    if (connected.last_synced_at !== null) {
      const synkSpan = document.createElement('span');
      synkSpan.textContent = `Sist synket ${isoDate(connected.last_synced_at)}`;
      linje.append(synkSpan);
    }

    const lenke = document.createElement('a');
    lenke.className = 'org-konto-psd2-lenke';
    lenke.href = '#bankintegrasjon';
    lenke.textContent = 'Administrer bankintegrasjon';
    lenke.addEventListener('click', (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
        return;
      }
      event.preventDefault();
      ctx.actions.setActiveOrgTab('tilkoblinger', { updateHash: false });
      window.history.replaceState(
        null,
        '',
        `${window.location.pathname}${window.location.search}#bankintegrasjon`,
      );
      ctx.actions.scrollToOrgSubAnchor('#bankintegrasjon');
    });
    linje.append(lenke);

    rad.append(linje);
  }

  function loadConnectedPsd2Accounts(company: Company, force = false): void {
    if (!force && psd2AccountsCompanyId === company.id) return;
    psd2AccountsCompanyId = company.id;
    psd2AccountsByBankId = new Map();
    if (company.bank_accounts.length === 0 || !canInCompany(company, 'ledger:read')) {
      return;
    }
    const seq = ++psd2AccountsLoadSeq;
    const targetCompanyId = company.id;
    void listConnectedBankAccounts(targetCompanyId, false)
      .then((accounts) => {
        if (seq !== psd2AccountsLoadSeq || ctx.state.selskap === null || ctx.state.selskap.id !== targetCompanyId) {
          return;
        }
        const byBankId = new Map<number, ConnectedBankAccount>();
        for (const acct of accounts) {
          if (acct.company_bank_account_id === null) continue;
          if (acct.consent_status === 'tilbakekalt') continue;
          const existing = byBankId.get(acct.company_bank_account_id);
          if (existing === undefined || psd2AccountRank(acct) > psd2AccountRank(existing)) {
            byBankId.set(acct.company_bank_account_id, acct);
          }
        }
        psd2AccountsByBankId = byBankId;
        if (byBankId.size > 0 && redigererKonto === null) {
          showKontoer(ctx.state.selskap);
        }
      })
      .catch(() => {
        // Stille ignorering når PSD2 ikke er konfigurert, utilgjengelig (404/503) eller nettverket feiler.
      });
  }

  /** One account as a line: the number, what it is called, and what it is for. */
  function kontoRad(company: Company, konto: BankAccount): HTMLDivElement {
    const rad = document.createElement('div');
    rad.className = 'org-konto-rad';

    const nummer = document.createElement('span');
    nummer.className = 'org-konto-nummer';
    nummer.textContent = kontonummer(konto.account);
    rad.append(nummer);

    if (konto.label !== null) {
      const navn = document.createElement('span');
      navn.className = 'org-konto-navn';
      navn.textContent = konto.label;
      rad.append(navn);
    }
    if (konto.is_primary) {
      // Merket og ikke bare øverst. Rekkefølgen er et hint; ordet er svaret på
      // hvor fakturaen betales når den ikke sier noe annet.
      const merke = document.createElement('span');
      merke.className = 'org-felt-merke';
      merke.textContent = 'Hovedkonto';
      rad.append(merke);
    }
    if (konto.ocr_enabled) {
      const ocrMerke = document.createElement('span');
      ocrMerke.className = 'org-felt-merke';
      ocrMerke.textContent = formatOcrSummaryBadge(konto);
      rad.append(ocrMerke);
    }

    const intlParts: string[] = [];
    if (konto.iban) intlParts.push(`IBAN ${formatIban(konto.iban)}`);
    if (konto.bic) intlParts.push(`BIC/SWIFT ${konto.bic}`);

    if (!ctx.mayAdmin()) {
      if (intlParts.length > 0) {
        const intl = document.createElement('div');
        intl.className = 'org-konto-intl';
        intl.textContent = intlParts.join(' · ');
        rad.append(intl);
      }
      appendPsd2KontoInfo(rad, company, konto);
      return rad;
    }

    const handlinger = document.createElement('div');
    handlinger.className = 'org-konto-handlinger';
    if (!konto.is_primary) {
      handlinger.append(
        kontoKnapp('Gjør til hovedkonto', async () => {
          kontoLagret(
            await updateBankAccount(company.id, konto.id, { is_primary: true }),
            `${kontonummer(konto.account)} er nå hovedkonto.`,
          );
        }),
      );
    }
    handlinger.append(
      kontoKnapp('Fjern', async () => {
        // Confirm og ikke et eget steg: en fjernet konto kan legges inn igjen,
        // og utstedte fakturaer beholder nummeret de ble utstedt med; det
        // står på dokumentet, ikke i denne listen.
        const svar = window.confirm(
          t(
            `Fjerne ${kontonummer(konto.account)}? Fakturaer som alt er utstedt beholder ` +
              'nummeret sitt.',
            `Remove ${kontonummer(konto.account)}? Invoices that have already been issued keep ` +
              'their number.',
          ),
        );
        if (!svar) return;
        kontoLagret(await deleteBankAccount(company.id, konto.id), 'Kontoen er fjernet.');
      }),
    );

    const blyant = document.createElement('button');
    blyant.type = 'button';
    blyant.className = 'org-blyant';
    blyant.title = 'Endre kontonummeret';
    blyant.setAttribute('aria-label', blyant.title);
    blyant.append(pencil());
    blyant.addEventListener('click', () => {
      redigererKonto = konto.id;
      setStatus(kontoStatus, '');
      showKontoer(company);
      el<HTMLInputElement>('.org-endre input', el('#konto-liste')).focus();
    });
    handlinger.append(blyant);

    rad.append(handlinger);
    if (intlParts.length > 0) {
      const intl = document.createElement('div');
      intl.className = 'org-konto-intl';
      intl.textContent = intlParts.join(' · ');
      rad.append(intl);
    }
    appendPsd2KontoInfo(rad, company, konto);
    return rad;
  }

  /** The whole list, with at most one row open. */
  function showKontoer(company: Company): void {
    show(el('#konto-ny'), ctx.mayAdmin() && redigererKonto !== 'ny');
    const liste = el<HTMLUListElement>('#konto-liste');
    liste.replaceChildren();

    for (const konto of company.bank_accounts) {
      const rad = document.createElement('li');
      rad.append(
        redigererKonto === konto.id ? kontoSkjema(company, konto) : kontoRad(company, konto),
      );
      liste.append(rad);
    }
    if (redigererKonto === 'ny') {
      const ny = document.createElement('li');
      ny.append(kontoSkjema(company, null));
      liste.append(ny);
    } else if (company.bank_accounts.length === 0) {
      // Tomheten er en opplysning og ikke et manglende felt: uten en konto kan
      // ingen faktura utstedes i det hele tatt, og /faktura/ lenker hit for
      // nettopp dette.
      //
      // Og den bærer veien videre selv. «Legg til konto» står oppe ved
      // overskriften, og det er en annen linje enn den man leser: den som kom
      // hit fra /faktura/ fikk vite at ingen faktura kan utstedes, uten noe å
      // trykke på i samme blikk, og lette etter knappen et helt kort unna.
      // Setningen om at det ikke går er ikke et svar på hvor det gjøres.
      //
      // Den som ikke får legge inn noe får vite hvem som får. Å bare si «du kan
      // ikke» er å låse døra uten å si hvem som har nøkkelen, og det er samme
      // svar som eierskapsavsnittet gir lenger nede.
      const tom = document.createElement('li');
      tom.className = 'org-konto-tom';
      tom.textContent = 'Ingen konto lagt inn. Ingen faktura kan utstedes uten. ';
      if (ctx.mayAdmin()) {
        const legg = document.createElement('button');
        legg.type = 'button';
        legg.className = 'btn-link';
        legg.textContent = 'Legg inn kontonummer';
        legg.addEventListener('click', nyKonto);
        tom.append(legg);
      } else {
        tom.append('Be en administrator for dette regnskapet om å legge inn en.');
      }
      liste.append(tom);
    }
  }

  /** Open the add form, and put the cursor in it. */
  function nyKonto(): void {
    redigererKonto = 'ny';
    setStatus(kontoStatus, '');
    if (ctx.state.selskap !== null) showKontoer(ctx.state.selskap);
    el<HTMLInputElement>('.org-endre input', el('#konto-liste')).focus();
  }

  el('#konto-ny').addEventListener('click', nyKonto);

  return {
    showKontoer,
    loadConnectedPsd2Accounts,
    nyKonto,
  };
}
