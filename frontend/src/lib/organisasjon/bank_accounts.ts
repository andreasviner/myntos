/**
 * Company bank accounts CRUD, primary promotion, and connected PSD2 balance badges.
 */

import { ApiError, type BankAccount, type Company, deleteBankAccount, updateBankAccount } from '../api';
import { type ConnectedBankAccount, listConnectedBankAccounts } from '../api_bank_payments';
import {
  BANK_ACCOUNT_KIND_SHORT,
  bankAccountKindOf,
  effectiveLedgerAccountNumber,
  formatAccountReference,
  isInvoiceEligibleBankAccount,
} from '../bank_account_kinds';
import { el, setStatus, show } from '../dom';
import { formatIban, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { formatOcrSummaryBadge } from '../kid';
import { canInCompany, isTestCompany } from '../session';
import { buildBankAccountForm } from './bank_account_form';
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
    if (ctx.state.selskap?.id !== saved.id) return;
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
      if (button.disabled || !ctx.mayAdmin() || ctx.state.selskap === null) return;
      const companyId = ctx.state.selskap.id;
      button.disabled = true;
      setStatus(kontoStatus, '');
      void handling()
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== companyId) return;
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
    return buildBankAccountForm(company, konto, {
      kontoStatus,
      isActiveCompany: () => ctx.state.selskap?.id === company.id,
      onSaved: (saved, melding) => kontoLagret(saved, melding),
      onCancel: () => {
        redigererKonto = null;
        setStatus(kontoStatus, '');
        if (ctx.state.selskap !== null) showKontoer(ctx.state.selskap);
      },
    });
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
      ctx.actions.jumpToOrgAnchor('#bankintegrasjon', { highlight: true });
    });
    linje.append(lenke);

    rad.append(linje);
  }

  function loadConnectedPsd2Accounts(company: Company, force = false): void {
    if (!force && psd2AccountsCompanyId === company.id) return;
    psd2AccountsCompanyId = company.id;
    psd2AccountsByBankId = new Map();
    if (
      company.bank_accounts.length === 0 ||
      isTestCompany(company) ||
      !canInCompany(company, 'ledger:read')
    ) {
      psd2AccountsLoadSeq += 1;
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
    const kind = bankAccountKindOf(konto);
    const displayRef = formatAccountReference(konto.account, kind);

    const nummer = document.createElement('span');
    nummer.className = 'org-konto-nummer';
    nummer.textContent = displayRef;
    rad.append(nummer);

    if (konto.label !== null) {
      const navn = document.createElement('span');
      navn.className = 'org-konto-navn';
      navn.dataset.noTranslate = 'true';
      navn.textContent = konto.label;
      rad.append(navn);
    }
    if (kind !== 'norsk_bank') {
      const typeMerke = document.createElement('span');
      typeMerke.className = 'org-felt-merke';
      const ccy = konto.currency && konto.currency !== 'NOK' ? ` · ${konto.currency}` : '';
      typeMerke.textContent = `${BANK_ACCOUNT_KIND_SHORT[kind]} (${effectiveLedgerAccountNumber(konto)}${ccy})`;
      rad.append(typeMerke);
    } else if (konto.ledger_account_number && konto.ledger_account_number !== '1920') {
      const glMerke = document.createElement('span');
      glMerke.className = 'org-felt-merke';
      glMerke.textContent = t(
        `Konto ${konto.ledger_account_number}`,
        `Account ${konto.ledger_account_number}`,
      );
      rad.append(glMerke);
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
    if (!konto.is_primary && isInvoiceEligibleBankAccount(konto)) {
      handlinger.append(
        kontoKnapp('Gjør til hovedkonto', async () => {
          kontoLagret(
            await updateBankAccount(company.id, konto.id, { is_primary: true }),
            `${displayRef} er nå hovedkonto.`,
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
            `Fjerne ${displayRef}? Fakturaer som alt er utstedt beholder nummeret sitt.`,
            `Remove ${displayRef}? Invoices that have already been issued keep their number.`,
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
    if (ctx.state.selskap === null || !ctx.mayAdmin()) return;
    redigererKonto = 'ny';
    setStatus(kontoStatus, '');
    showKontoer(ctx.state.selskap);
    el<HTMLInputElement>('.org-endre input', el('#konto-liste')).focus();
  }

  el('#konto-ny').addEventListener('click', nyKonto);

  return {
    showKontoer,
    loadConnectedPsd2Accounts,
    nyKonto,
  };
}
