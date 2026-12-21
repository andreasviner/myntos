/**
 * Add/edit form builder for company bank, brokerage (1960), foreign bank (1960),
 * and other deposit accounts under `/organisasjon/#selskap`.
 */
import {
  addBankAccount,
  ApiError,
  type BankAccount,
  type BankAccountKind,
  type Company,
  type OcrKidFormat,
  type OcrKidModulus,
  updateBankAccount,
} from '../api';
import {
  BANK_ACCOUNT_KIND_LABELS,
  COMMON_BANK_CURRENCIES,
  bankAccountKindOf,
  formatAccountReference,
} from '../bank_account_kinds';
import { setStatus, show } from '../dom';
import { formatIban } from '../format';
import { t } from '../i18n';
import {
  buildKidPreview,
  effectiveKidLength,
  hasCustomKidSettings,
  KID_DEFAULT_OPAQUE_LENGTH,
  KID_MAX_LENGTH,
  minKidLengthForFormat,
  normalizeKidFormat,
  normalizeKidModulus,
  ocrBankGuide,
} from '../kid';

export interface BankAccountFormCallbacks {
  kontoStatus: HTMLParagraphElement;
  onSaved: (saved: Company, message: string) => void;
  onCancel: () => void;
}

/**
 * Build the bank / 1960 brokerage account form. `konto === null` adds a new account.
 */
export function buildBankAccountForm(
  company: Company,
  konto: BankAccount | null,
  cb: BankAccountFormCallbacks,
): HTMLFormElement {
  const form = document.createElement('form');
  form.className = 'org-endre org-konto-skjema';
  form.noValidate = true;

  const feltRad = (etikett: string, input: HTMLInputElement): HTMLLabelElement => {
    const wrap = document.createElement('label');
    wrap.className = 'org-konto-felt';
    const label = document.createElement('span');
    label.textContent = etikett;
    wrap.append(label, input);
    return wrap;
  };

  const selectRad = (tekst: string, control: HTMLSelectElement): HTMLLabelElement => {
    const lbl = document.createElement('label');
    lbl.className = 'org-konto-felt';
    const span = document.createElement('span');
    span.textContent = tekst;
    lbl.append(span, control);
    return lbl;
  };

  const kindSelect = document.createElement('select');
  kindSelect.setAttribute('aria-label', t('Kontotype', 'Account type'));
  (Object.keys(BANK_ACCOUNT_KIND_LABELS) as BankAccountKind[]).forEach((k) => {
    const labelText =
      k === 'norsk_bank'
        ? t('Norsk bankkonto (1920)', 'Norwegian bank account (1920)')
        : k === 'aksjemegler'
          ? t('Aksjemegler / investeringskonto (1960)', 'Brokerage / investment account (1960)')
          : k === 'utenlandsk_bank'
            ? t('Utenlandsk bankkonto (1960)', 'Foreign bank account (1960)')
            : t('Annen innskuddskonto (1960)', 'Other deposit account (1960)');
    kindSelect.append(new Option(labelText, k));
  });
  kindSelect.value = konto === null ? 'norsk_bank' : bankAccountKindOf(konto);

  const nummer = document.createElement('input');
  nummer.type = 'text';
  nummer.className = 'org-konto-kode';
  nummer.autocomplete = 'off';
  nummer.spellcheck = false;
  nummer.maxLength = 64;
  nummer.placeholder = '1506.20.33158';
  nummer.setAttribute('aria-label', t('Kontonummer', 'Account number'));
  nummer.value =
    konto === null ? '' : formatAccountReference(konto.account, bankAccountKindOf(konto));

  const navn = document.createElement('input');
  navn.type = 'text';
  navn.autocomplete = 'off';
  navn.maxLength = 120;
  navn.placeholder = t('Navn, for eksempel Drift', 'Name, e.g. Operating');
  navn.setAttribute('aria-label', t('Navn på kontoen', 'Account name'));
  navn.value = konto?.label ?? '';

  const currencySelect = document.createElement('select');
  currencySelect.setAttribute('aria-label', t('Valuta', 'Currency'));
  for (const ccy of COMMON_BANK_CURRENCIES) {
    currencySelect.append(new Option(ccy, ccy));
  }
  currencySelect.value = (konto?.currency ?? 'NOK').toUpperCase();

  const glInput = document.createElement('input');
  glInput.type = 'text';
  glInput.className = 'org-konto-kode';
  glInput.autocomplete = 'off';
  glInput.inputMode = 'numeric';
  glInput.maxLength = 4;
  glInput.placeholder = t('Automatisk (1960+)', 'Automatic (1960+)');
  glInput.setAttribute('aria-label', t('Hovedbokskonto (valgfritt)', 'Ledger account (optional)'));
  glInput.value = konto?.ledger_account_number ?? '';

  const ibanInput = document.createElement('input');
  ibanInput.type = 'text';
  ibanInput.className = 'org-konto-kode';
  ibanInput.autocomplete = 'off';
  ibanInput.spellcheck = false;
  ibanInput.autocapitalize = 'characters';
  ibanInput.maxLength = 42;
  ibanInput.placeholder = 'F.eks. NO93 8601 1117 947';
  ibanInput.setAttribute('aria-label', 'IBAN');
  ibanInput.value = konto?.iban ? formatIban(konto.iban) : '';

  const bicInput = document.createElement('input');
  bicInput.type = 'text';
  bicInput.className = 'org-konto-kode';
  bicInput.autocomplete = 'off';
  bicInput.spellcheck = false;
  bicInput.autocapitalize = 'characters';
  bicInput.maxLength = 16;
  bicInput.placeholder = 'F.eks. DNBANOKK';
  bicInput.setAttribute('aria-label', 'BIC/SWIFT');
  bicInput.value = konto?.bic ?? '';

  const nummerWrap = feltRad(t('Kontonummer', 'Account number'), nummer);
  const navnWrap = feltRad(t('Navn på kontoen (valgfritt)', 'Account name (optional)'), navn);
  const currencyWrap = selectRad(t('Valuta', 'Currency'), currencySelect);
  const glWrap = feltRad(t('Hovedbokskonto (valgfritt)', 'Ledger account (optional)'), glInput);
  const ibanWrap = feltRad(t('IBAN (valgfritt)', 'IBAN (optional)'), ibanInput);
  const bicWrap = feltRad(t('BIC/SWIFT (valgfritt)', 'BIC/SWIFT (optional)'), bicInput);

  const felter = document.createElement('div');
  felter.className = 'org-konto-felter';
  felter.append(
    selectRad(t('Kontotype', 'Account type'), kindSelect),
    nummerWrap,
    navnWrap,
    currencyWrap,
    glWrap,
    ibanWrap,
    bicWrap,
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
  ocrHelpLink.rel = 'noopener noreferrer';
  ocrHelpLink.textContent = t(
    'Slik setter du opp OCR/KID i banken',
    'How to set up OCR/KID with your bank',
  );
  ocrHead.append(ocrLabel, ocrHelpLink);

  const ocrPanel = document.createElement('div');
  ocrPanel.className = 'org-konto-ocr-panel';

  const formatSelect = document.createElement('select');
  formatSelect.setAttribute('aria-label', t('KID-stil', 'KID style'));
  formatSelect.append(
    new Option(t('Unik KID (uten mønster)', 'Unique KID (no pattern)'), 'unik'),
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

  const hjelp = document.createElement('p');
  hjelp.className = 'field-hint org-endre-hjelp';

  const syncKindFields = () => {
    const k = kindSelect.value as BankAccountKind;
    const isNorwegian = k === 'norsk_bank';
    const isForeign = k === 'utenlandsk_bank';
    const isBrokerOrOther = k === 'aksjemegler' || k === 'annet';

    const nummerSpan = nummerWrap.querySelector('span');
    const navnSpan = navnWrap.querySelector('span');
    if (nummerSpan !== null) {
      nummerSpan.textContent = isNorwegian
        ? t('Kontonummer', 'Account number')
        : isForeign
          ? t('IBAN eller kontonummer', 'IBAN or account number')
          : t('Konto- eller depotnummer (valgfritt)', 'Account or depot number (optional)');
    }
    if (navnSpan !== null) {
      navnSpan.textContent = isBrokerOrOther
        ? t('Navn på kontoen', 'Account name')
        : t('Navn på kontoen (valgfritt)', 'Account name (optional)');
    }
    nummer.placeholder = isNorwegian
      ? '1506.20.33158'
      : isForeign
        ? t('SE45 5000 0000 0583 9825 7466', 'SE45 5000 0000 0583 9825 7466')
        : k === 'aksjemegler'
          ? t('F.eks. 12345678 (Nordnet-depot)', 'e.g. 12345678 (depot no.)')
          : t('Valgfri referanse', 'Optional reference');
    navn.placeholder = isNorwegian
      ? t('Navn, for eksempel Drift', 'Name, e.g. Operating')
      : k === 'aksjemegler'
        ? t('F.eks. Nordnet Aksje- og fondskonto', 'e.g. Nordnet Investment Account')
        : isForeign
          ? t('F.eks. Wise EUR eller Revolut', 'e.g. Wise EUR or Revolut')
          : t('F.eks. PayPal eller klientkonto', 'e.g. PayPal or client account');

    show(currencyWrap, !isNorwegian);
    show(glWrap, !isNorwegian);
    show(ibanWrap, isNorwegian || isForeign);
    show(bicWrap, isNorwegian || isForeign);
    show(ocrHead, isNorwegian);
    if (!isNorwegian) {
      ocrCheck.checked = false;
      show(ocrPanel, false);
    } else {
      syncOcrPanel();
    }
    hjelp.textContent = isNorwegian
      ? t(
          'Elleve siffer. Kontrollsifferet kontrolleres når du lagrer. Navnet er valgfritt og ' +
            'står ikke på fakturaen. IBAN og BIC/SWIFT er valgfritt og brukes ved fakturering i ' +
            'utenlandsk valuta eller til utlandet. Slå bare på OCR-avtale (KID) hvis banken har ' +
            'aktivert dette på kontoen.',
          'Eleven digits. The check digit is validated when you save. The name is optional and ' +
            'does not appear on invoices. IBAN and BIC/SWIFT are optional for cross-border or ' +
            'foreign-currency invoices. Only enable OCR (KID) if your bank has activated it.',
        )
      : t(
          'Kontoer som ikke er vanlige norske bankkontoer (for eksempel Nordnet, utenlandske ' +
            'banker eller klientkontoer) opprettes automatisk som underkontoer under 1960 ' +
            '(1960, 1961, …) i kontoplanen og kan brukes direkte ved overføringer og handel på ' +
            'Verdipapirer og formue.',
          'Non-Norwegian bank accounts, brokerage accounts (such as Nordnet), and deposit accounts ' +
            'are automatically created as sub-accounts under 1960 (1960, 1961, ...) in the chart of ' +
            'accounts and can be used directly for transfers and trades on Securities & wealth.',
        );
  };

  kindSelect.addEventListener('change', syncKindFields);
  syncKindFields();

  const lagre = document.createElement('button');
  lagre.type = 'submit';
  lagre.className = 'btn btn-primary btn-small';
  lagre.textContent = konto === null ? t('Legg til', 'Add') : t('Lagre', 'Save');

  const avbryt = document.createElement('button');
  avbryt.type = 'button';
  avbryt.className = 'btn btn-ghost btn-small';
  avbryt.textContent = t('Avbryt', 'Cancel');
  avbryt.addEventListener('click', () => cb.onCancel());

  const knapper = document.createElement('div');
  knapper.className = 'org-konto-knapper';
  knapper.append(lagre, avbryt);

  form.append(felter, ocrHead, ocrPanel, knapper, hjelp);
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const kind = kindSelect.value as BankAccountKind;
    const account = nummer.value.trim();
    const label = navn.value.trim();
    const iban = ibanInput.value.trim();
    if (kind === 'norsk_bank' && account === '') {
      setStatus(
        cb.kontoStatus,
        t('Skriv inn et kontonummer (11 siffer).', 'Enter an 11-digit account number.'),
      );
      nummer.focus();
      return;
    }
    if (kind === 'utenlandsk_bank' && account === '' && iban === '') {
      setStatus(
        cb.kontoStatus,
        t(
          'Oppgi IBAN eller kontonummer for den utenlandske kontoen.',
          'Enter an IBAN or account number for the foreign account.',
        ),
      );
      nummer.focus();
      return;
    }
    if ((kind === 'aksjemegler' || kind === 'annet') && account === '' && label === '') {
      setStatus(
        cb.kontoStatus,
        t(
          'Oppgi navn på kontoen (for eksempel Nordnet) eller kontonummer.',
          'Enter an account name (for example Nordnet) or account reference.',
        ),
      );
      navn.focus();
      return;
    }
    lagre.disabled = true;
    setStatus(cb.kontoStatus, '');
    const kidCfg = currentKidSettings();
    const glNumber = glInput.value.trim();
    const payload = {
      account,
      account_kind: kind,
      label,
      currency: kind === 'norsk_bank' ? 'NOK' : currencySelect.value,
      ...(glNumber !== '' ? { ledger_account_number: glNumber } : {}),
      iban: kind === 'norsk_bank' || kind === 'utenlandsk_bank' ? iban : '',
      bic: kind === 'norsk_bank' || kind === 'utenlandsk_bank' ? bicInput.value.trim() : '',
      ocr_enabled: kind === 'norsk_bank' ? ocrCheck.checked : false,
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
        cb.onSaved(
          saved,
          konto === null ? t('Kontoen er lagt til.', 'Account added.') : t('Lagret.', 'Saved.'),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          cb.kontoStatus,
          error instanceof ApiError ? error.message : t('Ble ikke lagret.', 'Could not save.'),
        );
      })
      .finally(() => {
        lagre.disabled = false;
      });
  });
  return form;
}
