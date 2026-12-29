/**
 * Client-side controller for `/nytt-selskap/` supporting three setup modes:
 * 1. `selskap`: real Norwegian business with 9-digit orgnr (Altinn / manual)
 * 2. `privat`: private individual without orgnr
 * 3. `test`: Fiken-style blank practice test company (`is_test = true`, `?modus=test`)
 */

import {
  ApiError,
  createCompany,
  type Company,
  type Membership,
  type Session,
} from '../api';
import { loadCompanies, mountChromeCompanyMenu } from '../company';
import { el, setStatus, show } from '../dom';
import { activateCompanyEhf } from '../ehf-setup';
import { orgnummer } from '../format';
import { t } from '../i18n';
import { confirmOwnership } from '../ownership';
import {
  clearPendingEhfSetup,
  dismissEhfNudge,
  setupOutcomeSentence,
  takePendingEhfSetup,
} from '../peppol';
import { callbackErrorMessage } from '../providers';
import { deletedYear } from '../register';
import {
  canInCompany,
  isSandboxOrgnr,
  isTestCompany,
  loadSession,
  redirectToLogin,
  rememberChrome,
  setActiveCompany,
} from '../session';
import { describeRegisteredUnit, digitsOf, mountAltinnPicker, wireOrgnrLookup } from './altinn';
import { createEhfWizard } from './ehf_step';
import { mountStep3Invitations } from './invitasjon';
import {
  nextTestCompanyName,
  swapSuggestedOrgForm,
  type TestOrgForm,
} from './test_names';

type SetupMode = 'selskap' | 'privat' | 'test';
type Steg = 'selskap' | 'regnskap' | 'ferdig';

const ORDER: Steg[] = ['selskap', 'regnskap', 'ferdig'];
const MINSTE_VISNING_MS = 700;

export function mountNyttSelskapPage(): void {
  const sideStatus = el<HTMLParagraphElement>('#side-status');
  const selskapStatus = el<HTMLParagraphElement>('#selskap-status');
  const selskapForm = el<HTMLFormElement>('#selskap-form');
  const privatForm = el<HTMLFormElement>('#privat-form');
  const testForm = el<HTMLFormElement>('#test-form');
  const privatStatus = el<HTMLParagraphElement>('#privat-status');
  const testStatus = el<HTMLParagraphElement>('#test-status');
  const modusSelskapBtn = el<HTMLButtonElement>('#modus-selskap');
  const modusPrivatBtn = el<HTMLButtonElement>('#modus-privat');
  const modusTestBtn = el<HTMLButtonElement>('#modus-test');
  const invitasjonKort = el<HTMLDetailsElement>('#invitasjon-kort');
  const ferdigOversikt = el<HTMLAnchorElement>('#ferdig-oversikt');
  const ferdigImport = el<HTMLAnchorElement>('#ferdig-import');
  const ferdigFaktura = el<HTMLAnchorElement>('#ferdig-faktura');

  const regnskapForm = el<HTMLFormElement>('#regnskap-form');
  const regnskapStatus = el<HTMLParagraphElement>('#regnskap-status');
  const oppretter = el<HTMLDivElement>('#oppretter');
  const byttSelskap = el<HTMLButtonElement>('#bytt-selskap');
  const thisYear = new Date().getFullYear();

  const testNameInput = el<HTMLInputElement>('input[name="test_name"]', testForm);
  const testOrgFormSelect = el<HTMLSelectElement>('select[name="test_org_form"]', testForm);
  const testVatCheck = el<HTMLInputElement>('input[name="test_vat_registered"]', testForm);
  const testSeedCheck = el<HTMLInputElement>('input[name="test_seed_sample_data"]', testForm);
  const testYearInput = el<HTMLInputElement>('input[name="test_first_year"]', testForm);
  const testSuggestBtn = el<HTMLButtonElement>('#test-nytt-forslag');
  const testSubmitBtn = el<HTMLButtonElement>('#test-opprett');

  const regnskapYearInput = el<HTMLInputElement>('input[name="first_financial_year"]', regnskapForm);
  regnskapYearInput.value = String(thisYear);
  testYearInput.value = String(thisYear);

  let activeSession: Session | null = null;
  let membership: Membership | undefined;
  let companies: Company[] = [];
  let mode: SetupMode = 'selskap';
  let altinnAvailable = false;
  let fromAltinn: string | null = null;
  let fromAltinnDeleted: string | null = null;
  let agreedAnyway: string | null = null;
  let autoYearFromDeleted: string | null = null;
  let createdCompany: Company | null = null;
  let creatingCompany = false;

  function configureStep3Actions(company: Company): void {
    const isTest = company.is_test === true;
    const isPrivate = company.is_private === true || company.orgnr === null;
    if (isTest) {
      ferdigOversikt.textContent = t('Åpne testforetaket', 'Open test company');
      ferdigOversikt.className = 'btn btn-primary';
      show(ferdigImport, false);
      ferdigFaktura.textContent = t('Lag en testfaktura', 'Create a test invoice');
      ferdigFaktura.className = 'btn btn-soft';
      show(ferdigFaktura, true);
      invitasjonKort.open = false;
      show(invitasjonKort, false);
      return;
    }
    if (isPrivate) {
      ferdigOversikt.textContent = t('Åpne oversikten', 'Open overview');
      ferdigOversikt.className = 'btn btn-soft';
      show(ferdigImport, false);
      ferdigFaktura.textContent = t('Lag første faktura', 'Create first invoice');
      ferdigFaktura.className = 'btn btn-primary';
      show(ferdigFaktura, true);
      invitasjonKort.open = false;
      show(invitasjonKort, false);
      return;
    }
    ferdigOversikt.textContent = t('Åpne oversikten', 'Open overview');
    ferdigOversikt.className = 'btn btn-primary';
    show(ferdigImport, true);
    ferdigFaktura.textContent = t('Lag første faktura', 'Create first invoice');
    ferdigFaktura.className = 'btn btn-soft';
    show(ferdigFaktura, true);
    invitasjonKort.open = false;
    show(invitasjonKort, canInCompany(company, 'member:manage'));
  }

  function visSteg(steg: Steg): void {
    for (const name of ORDER) show(el(`#steg-${name}`), name === steg);
    const at = ORDER.indexOf(steg);
    for (const [index, name] of ORDER.entries()) {
      const marker = el(`[data-steg="${name}"]`, el('#steg'));
      if (index === at) marker.setAttribute('aria-current', 'step');
      else marker.removeAttribute('aria-current');
      marker.dataset.gjort = String(index < at);
    }
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduced ? 'auto' : 'smooth' });
  }

  function applyConfirmedCompany(saved: Company): void {
    createdCompany = saved;
    companies = companies.map((item) => (item.id === saved.id ? saved : item));
    setActiveCompany(saved);
    if (activeSession !== null) rememberChrome(activeSession, companies.length);
    mountChromeCompanyMenu(companies, saved, activeSession);
  }

  const { registered, choose } = wireOrgnrLookup(selskapForm, () => {
    if (!el('#steg-regnskap').hidden) visValgt();
  });

  const ehf = createEhfWizard({
    selskapForm,
    getRegistered: registered,
    getFromAltinn: () => fromAltinn,
    getFromAltinnDeleted: () => fromAltinnDeleted,
    getCreatedCompany: () => createdCompany,
    onCompanyConfirmed: applyConfirmedCompany,
    onAvailabilityChanged: () => {
      if (!el('#steg-regnskap').hidden) visValgt();
    },
  });

  function ensureTestSuggestion(): void {
    if (testNameInput.value.trim() !== '') return;
    const orgForm = (testOrgFormSelect.value === 'ENK' ? 'ENK' : 'AS') as TestOrgForm;
    testNameInput.value = nextTestCompanyName(
      orgForm,
      companies.map((c) => c.name),
    );
  }

  function setModus(nextMode: SetupMode): void {
    if (creatingCompany) return;
    mode = nextMode;
    modusSelskapBtn.setAttribute('aria-pressed', String(nextMode === 'selskap'));
    modusPrivatBtn.setAttribute('aria-pressed', String(nextMode === 'privat'));
    modusTestBtn.setAttribute('aria-pressed', String(nextMode === 'test'));
    show(el('#altinn'), nextMode === 'selskap' && altinnAvailable);
    show(el('#manuelt-kort'), nextMode === 'selskap');
    show(el('#privat-kort'), nextMode === 'privat');
    show(el('#test-kort'), nextMode === 'test');
    const stepList = el('#steg');
    show(el('[data-steg="regnskap"]', stepList), nextMode !== 'test');
    el('[data-steg="ferdig"] .steg-tall', stepList).textContent = nextMode === 'test' ? '2' : '3';
    setStatus(selskapStatus, '');
    setStatus(privatStatus, '');
    setStatus(testStatus, '');
    if (nextMode === 'test') {
      ensureTestSuggestion();
    }
  }

  modusSelskapBtn.addEventListener('click', () => setModus('selskap'));
  modusPrivatBtn.addEventListener('click', () => setModus('privat'));
  modusTestBtn.addEventListener('click', () => setModus('test'));

  testSuggestBtn.addEventListener('click', () => {
    const orgForm = (testOrgFormSelect.value === 'ENK' ? 'ENK' : 'AS') as TestOrgForm;
    testNameInput.value = nextTestCompanyName(
      orgForm,
      companies.map((c) => c.name),
      testNameInput.value,
    );
    testNameInput.focus();
  });

  testOrgFormSelect.addEventListener('change', () => {
    const orgForm = (testOrgFormSelect.value === 'ENK' ? 'ENK' : 'AS') as TestOrgForm;
    const swapped = swapSuggestedOrgForm(testNameInput.value, orgForm);
    if (swapped !== null) testNameInput.value = swapped;
  });

  function syncDeletedDefaultYear(goneYear: number | null): void {
    if (goneYear !== null) {
      const suggested = String(Math.min(goneYear, thisYear));
      regnskapYearInput.value = suggested;
      autoYearFromDeleted = suggested;
      return;
    }
    if (autoYearFromDeleted !== null && regnskapYearInput.value === autoYearFromDeleted) {
      regnskapYearInput.value = String(thisYear);
    }
    autoYearFromDeleted = null;
  }

  function visValgt(): void {
    if (mode === 'privat') {
      const pdata = new FormData(privatForm);
      const pname = String(pdata.get('private_name') ?? '').trim();
      const addr = String(pdata.get('private_address') ?? '').trim();
      const postnr = String(pdata.get('private_postal_code') ?? '').trim();
      const poststed = String(pdata.get('private_city') ?? '').trim();
      const postLine = [postnr, poststed].filter(Boolean).join(' ');
      const detailParts = [addr, postLine, t('ikke mva-registrert', 'not VAT registered')].filter(
        Boolean,
      );
      el('#valgt-navn').textContent = pname;
      el('#valgt-orgnr').textContent = t(
        'Privatperson (uten org.nr.)',
        'Private individual (no org. no.)',
      );
      el('#valgt-detaljer').textContent = detailParts.join(' · ');
      el('#bytt-selskap').textContent = t('Endre opplysninger', 'Edit details');
      show(el('#valgt-slettet'), false);
      syncDeletedDefaultYear(null);
      ehf.hideStep2();
      return;
    }
    el('#bytt-selskap').textContent = t('Bytt selskap', 'Change company');
    const data = new FormData(selskapForm);
    const orgnr = digitsOf(String(data.get('orgnr') ?? ''));
    el('#valgt-navn').textContent = String(data.get('name') ?? '').trim();
    el('#valgt-orgnr').textContent = orgnummer(orgnr);
    const unit = registered();
    el('#valgt-detaljer').textContent = unit?.orgnr === orgnr ? describeRegisteredUnit(unit) : '';
    const gone = unit?.orgnr === orgnr ? deletedYear(unit) : null;
    const isDeleted = gone !== null || fromAltinnDeleted === orgnr;
    show(el('#valgt-slettet'), isDeleted);
    syncDeletedDefaultYear(gone);
    ehf.checkStep2(orgnr, isDeleted);
  }

  privatForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const pdata = new FormData(privatForm);
    const pname = String(pdata.get('private_name') ?? '').trim();
    const addr = String(pdata.get('private_address') ?? '').trim();
    if (pname === '' || addr === '') {
      setStatus(
        privatStatus,
        t(
          'Fyll inn navn og gateadresse for å fortsette.',
          'Enter your name and street address to continue.',
        ),
      );
      return;
    }
    setStatus(privatStatus, '');
    fromAltinn = null;
    fromAltinnDeleted = null;
    agreedAnyway = null;
    visSteg('regnskap');
    visValgt();
    regnskapYearInput.focus();
  });

  selskapForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const orgnr = digitsOf(el<HTMLInputElement>('input[name="orgnr"]', selskapForm).value);
    const name = el<HTMLInputElement>('input[name="name"]', selskapForm).value.trim();
    if (orgnr.length !== 9) {
      setStatus(
        selskapStatus,
        t('Et organisasjonsnummer er ni siffer.', 'An organisation number has nine digits.'),
      );
      el<HTMLInputElement>('input[name="orgnr"]', selskapForm).focus();
      return;
    }
    if (name === '') {
      setStatus(
        selskapStatus,
        t('Skriv inn navnet på selskapet for å fortsette.', 'Enter the company name to continue.'),
      );
      el<HTMLInputElement>('input[name="name"]', selskapForm).focus();
      return;
    }
    setStatus(selskapStatus, '');
    if (fromAltinn !== orgnr) {
      fromAltinn = null;
      fromAltinnDeleted = null;
      agreedAnyway = null;
    }
    visSteg('regnskap');
    visValgt();
    regnskapYearInput.focus();
  });

  testForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (creatingCompany || testSubmitBtn.disabled || membership === undefined) return;
    const orgForm = (testOrgFormSelect.value === 'ENK' ? 'ENK' : 'AS') as TestOrgForm;
    const chosenName = testNameInput.value.trim() || null;
    const firstYear = Number(testYearInput.value);
    if (!Number.isInteger(firstYear) || firstYear < 2000 || firstYear > 2100) {
      setStatus(
        testStatus,
        t(
          'Velg et gyldig første regnskapsår mellom 2000 og 2100.',
          'Choose a valid first financial year between 2000 and 2100.',
        ),
      );
      testYearInput.focus();
      return;
    }
    const vatRegistered = testVatCheck.checked;
    const seedSampleData = testSeedCheck.checked;

    creatingCompany = true;
    testSubmitBtn.disabled = true;
    setStatus(testStatus, t('Oppretter testforetak …', 'Creating test company …'), 'ok');

    const pause = new Promise((resolve) => setTimeout(resolve, MINSTE_VISNING_MS));
    void Promise.all([
      createCompany({
        organization_id: membership.organization_id,
        is_test: true,
        seed_sample_data: seedSampleData,
        name: chosenName,
        organisation_form: orgForm,
        vat_registered: vatRegistered,
        first_financial_year: firstYear,
      }),
      pause,
    ])
      .then(([company]) => {
        companies = [...companies, company];
        createdCompany = company;
        setActiveCompany(company);
        if (activeSession !== null) rememberChrome(activeSession, companies.length);
        mountChromeCompanyMenu(companies, company, activeSession);
        void loadCompanies(true).catch(() => undefined);

        el('#ferdig-tittel').textContent = t(
          `Testforetaket ${company.name} er klart`,
          `Test company ${company.name} is ready`,
        );
        el('#ferdig-tekst').textContent = seedSampleData
          ? t(
              'Kontoplanen, mva-kodene, en testkonto (1234.56.78903) og ferdige eksempeltall (kunder, leverandør, bilag og fakturautkast) er på plass. Prøv bilag, faktura og rapporter fritt. Fakturaer får ikke fakturanummer, ingenting sendes til Altinn, EHF eller e-post, og du kan slette testforetaket når som helst uten oppbevaringsplikt.',
              'The chart of accounts, VAT codes, a synthetic bank account (1234.56.78903), and sample data (customers, supplier, vouchers, and invoice drafts) are ready. Try bookkeeping, invoices, and reports freely. Invoices get no statutory invoice numbers, nothing is sent to Altinn, EHF, or email, and you can delete the test company anytime with no 5-year retention lock.',
            )
          : t(
              'Kontoplanen, mva-kodene, regnskapsåret og en testkonto (1234.56.78903) er på plass. Prøv bilag, faktura og rapporter fritt. Fakturaer får ikke fakturanummer, ingenting sendes til Altinn, EHF eller e-post, og du kan slette testforetaket når som helst uten oppbevaringsplikt.',
              'The chart of accounts, VAT codes, financial year, and a synthetic bank account (1234.56.78903) are ready. Try bookkeeping, invoices, and reports freely. Invoices get no statutory invoice numbers, nothing is sent to Altinn, EHF, or email, and you can delete the test company anytime with no 5-year retention lock.',
            );
        configureStep3Actions(company);
        ehf.resetStep3ForNewCompany('unknown');
        setStatus(el('#ferdig-status'), '');
        visSteg('ferdig');
        ferdigOversikt.focus();
      })
      .catch((error: unknown) => {
        creatingCompany = false;
        setStatus(
          testStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke opprettet testforetaket akkurat nå.',
                'We could not create the test company right now.',
              ),
        );
      })
      .finally(() => {
        testSubmitBtn.disabled = false;
      });
  });

  el<HTMLButtonElement>('#bytt-selskap').addEventListener('click', () => visSteg('selskap'));
  el<HTMLButtonElement>('#tilbake').addEventListener('click', () => visSteg('selskap'));

  function arbeider(busy: boolean, name = ''): void {
    if (busy) {
      el('#oppretter-tittel').textContent = t(
        `Setter opp regnskapet for ${name} …`,
        `Setting up the books for ${name} …`,
      );
    }
    show(regnskapForm, !busy);
    show(oppretter, busy);
    byttSelskap.disabled = busy;
  }

  function settOpp(firstYear: number, bankAccount: string | null): void {
    if (creatingCompany || membership === undefined) return;
    creatingCompany = true;
    const isPrivate = mode === 'privat';
    const selskap = new FormData(selskapForm);
    const privat = new FormData(privatForm);
    const orgnr = isPrivate ? null : digitsOf(String(selskap.get('orgnr') ?? ''));
    const name = isPrivate
      ? String(privat.get('private_name') ?? '').trim()
      : String(selskap.get('name') ?? '').trim();
    const {
      shown: step2EhfShown,
      wantEhf: step2WantEhf,
      mode: chosenMode,
      elma: knownElma,
    } = ehf.readStep2Choice();
    const wantEhf = !isPrivate && step2WantEhf;
    setStatus(regnskapStatus, '');
    arbeider(true, name);
    const pause = new Promise((resolve) => setTimeout(resolve, MINSTE_VISNING_MS));

    const unit = isPrivate ? null : registered();
    const fromRegister = orgnr !== null && unit?.orgnr === orgnr ? unit : null;
    const provenInAltinn = !isPrivate && orgnr !== null && fromAltinn === orgnr;
    const isDeleted =
      !isPrivate &&
      orgnr !== null &&
      ((fromRegister !== null && deletedYear(fromRegister) !== null) ||
        fromAltinnDeleted === orgnr);

    const payload = isPrivate
      ? {
          organization_id: membership.organization_id,
          orgnr: null,
          is_private: true,
          name,
          first_financial_year: firstYear,
          address_line: String(privat.get('private_address') ?? '').trim() || null,
          postal_code: String(privat.get('private_postal_code') ?? '').trim() || null,
          city: String(privat.get('private_city') ?? '').trim() || null,
          vat_registered: false,
          in_foretaksregisteret: false,
          organisation_form: 'PRIVAT',
          bank_account: bankAccount,
        }
      : {
          organization_id: membership.organization_id,
          orgnr,
          name,
          first_financial_year: firstYear,
          address_line: fromRegister?.address_line ?? null,
          postal_code: fromRegister?.postal_code ?? null,
          city: fromRegister?.city ?? null,
          vat_registered: fromRegister?.registered_in_vat_register ?? false,
          in_foretaksregisteret: fromRegister?.registered_in_foretaksregisteret ?? false,
          organisation_form: fromRegister?.organisation_form ?? null,
          bank_account: bankAccount,
        };

    void Promise.all([createCompany(payload), pause])
      .then(async ([company]) => {
        companies = [...companies, company];
        createdCompany = company;
        setActiveCompany(company);
        if (activeSession !== null) rememberChrome(activeSession, companies.length);
        mountChromeCompanyMenu(companies, company, activeSession);
        void loadCompanies(true).catch(() => undefined);

        if (step2EhfShown && !step2WantEhf) {
          // User explicitly unchecked EHF in Step 2; respect that choice on the overview too.
          dismissEhfNudge(company.id);
        }

        el('#ferdig-tittel').textContent = t(
          `Regnskapet for ${company.name} er satt opp`,
          `The books for ${company.name} are set up`,
        );
        el('#ferdig-tekst').textContent = isPrivate
          ? t(
              'Kontoplanen og regnskapsåret er på plass. Du kan opprette fakturaer uten mva med en gang.',
              'The chart of accounts and financial year are ready. You can create invoices without VAT right away.',
            )
          : t(
              'Kontoplanen, mva-kodene og regnskapsåret er på plass. Du kan begynne å føre med en gang.',
              'The chart of accounts, VAT codes, and financial year are ready. You can start bookkeeping right away.',
            );
        configureStep3Actions(company);
        ehf.resetStep3ForNewCompany(knownElma);
        setStatus(el('#ferdig-status'), '');
        visSteg('ferdig');

        if (isPrivate) {
          ferdigFaktura.focus();
          return;
        }

        if (!provenInAltinn) {
          // Manual orgnr path skipped Step 2 EHF checkboxes, so introduce EHF once here
          // when Peppol is available and the company is active.
          if (
            ehf.isAvailable() &&
            !isDeleted &&
            orgnr !== null &&
            !isSandboxOrgnr(orgnr)
          ) {
            ehf.showStep3Card('confirm_and_activate', {
              elma: 'unknown',
              wantReceiving: true,
            });
            ehf.probeStep3ExternalReceiving(company);
          }
          ferdigOversikt.focus();
          return;
        }

        try {
          const saved = await confirmOwnership(company, { agreed: agreedAnyway === orgnr });
          if (saved === null) {
            setStatus(
              el('#ferdig-status'),
              t(
                'Eierskapet er ikke bekreftet. Det kan gjøres senere under «Innstillinger for selskapet».',
                'Ownership is not confirmed. You can do it later under "Company settings".',
              ),
            );
            if (wantEhf) {
              ehf.showStep3Card('confirm_and_activate', {
                elma: knownElma,
                wantReceiving: chosenMode === 'send_and_receive',
              });
            }
            return;
          }
          applyConfirmedCompany(saved);

          if (!wantEhf) {
            setStatus(
              el('#ferdig-status'),
              t('Eierskapet er bekreftet i Altinn.', 'Ownership is confirmed in Altinn.'),
              'ok',
            );
            ferdigOversikt.focus();
            return;
          }

          setStatus(
            el('#ferdig-status'),
            t(
              'Eierskapet er bekreftet i Altinn. Aktiverer e-faktura …',
              'Ownership is confirmed in Altinn. Activating e-invoicing …',
            ),
            'ok',
          );
          try {
            const activation = await activateCompanyEhf(saved.id, chosenMode, {
              fallbackToSendOnly: true,
            });
            setStatus(
              el('#ferdig-status'),
              setupOutcomeSentence({
                canReceive: activation.standing.can_receive,
                receivingConflictFallback: activation.receivingConflictFallback,
                confirmedNow: true,
              }),
              'ok',
            );
            if (
              !activation.standing.can_receive &&
              (activation.receivingConflictFallback || knownElma === 'taken')
            ) {
              ehf.showStep3Card('enable_receiving', { elma: 'taken' });
            } else {
              ferdigOversikt.focus();
            }
          } catch (ehfError: unknown) {
            setStatus(
              el('#ferdig-status'),
              t('Eierskapet er bekreftet i Altinn.', 'Ownership is confirmed in Altinn.'),
              'ok',
            );
            ehf.showStep3Card('activate', {
              elma: knownElma,
              wantReceiving: chosenMode === 'send_and_receive',
              showAddressLink:
                ehfError instanceof ApiError && ehfError.code === 'company_address_missing',
              statusMessage:
                ehfError instanceof ApiError
                  ? ehfError.message
                  : t(
                      'E-faktura ble ikke aktivert automatisk. Du kan prøve igjen under.',
                      'E-invoicing was not activated automatically. Please try again below.',
                    ),
            });
          }
        } catch (error: unknown) {
          setStatus(
            el('#ferdig-status'),
            error instanceof ApiError
              ? t(
                  `Eierskapet ble ikke bekreftet: ${error.message}`,
                  `Ownership was not confirmed: ${error.message}`,
                )
              : t(
                  'Eierskapet ble ikke bekreftet: vi fikk ikke kontakt med Altinn.',
                  'Ownership was not confirmed: we could not reach Altinn.',
                ),
          );
          if (wantEhf) {
            ehf.showStep3Card('confirm_and_activate', {
              elma: knownElma,
              wantReceiving: chosenMode === 'send_and_receive',
            });
          }
        }
      })
      .catch((error: unknown) => {
        creatingCompany = false;
        arbeider(false);
        setStatus(
          regnskapStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke satt opp regnskapet.', 'We could not set up the books.'),
        );
      });
  }

  regnskapForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const regnskap = new FormData(regnskapForm);
    const firstYear = Number(regnskap.get('first_financial_year'));
    if (!Number.isInteger(firstYear) || firstYear < 2000 || firstYear > 2100) {
      setStatus(
        regnskapStatus,
        t(
          'Velg et gyldig første regnskapsår mellom 2000 og 2100.',
          'Choose a valid first financial year between 2000 and 2100.',
        ),
      );
      el<HTMLInputElement>('input[name="first_financial_year"]', regnskapForm).focus();
      return;
    }
    settOpp(firstYear, String(regnskap.get('bank_account') ?? '').trim() || null);
  });

  // --- Step 3: invite colleagues --------------------------------------------------

  mountStep3Invitations(() => createdCompany);

  // --- Bootstrap ------------------------------------------------------------------

  function meldFraOmInnlogging(): boolean {
    const marker = new URLSearchParams(window.location.search).get('error');
    if (marker === null) return false;
    clearPendingEhfSetup();
    setStatus(
      sideStatus,
      callbackErrorMessage(marker) ??
        t('Innloggingen feilet. Prøv en gang til.', 'Sign-in failed. Please try again.'),
    );
    const url = new URL(window.location.href);
    url.searchParams.delete('error');
    window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
    return true;
  }

  const returnedWithLoginError = meldFraOmInnlogging();

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    activeSession = session;
    const first = session.memberships.find((item) =>
      item.permissions.includes('organization:manage'),
    );
    if (first === undefined) {
      el('#laster').hidden = true;
      setStatus(
        sideStatus,
        t(
          'Du kan ikke sette opp nye regnskap på denne kontoen. Er du invitert inn i et selskap, er det bare det selskapet du har tilgang til.',
          'You cannot set up new books on this account. If you were invited to a company, you only have access to that company.',
        ),
      );
      return;
    }
    membership = first;

    let companiesLoaded = false;
    try {
      companies = await loadCompanies();
      companiesLoaded = true;
    } catch {
      companies = [];
    }

    ehf.probeAvailabilityInBackground();

    const pendingEhf =
      returnedWithLoginError || !companiesLoaded ? null : takePendingEhfSetup('/nytt-selskap/');
    if (pendingEhf !== null) {
      const target = companies.find((item) => item.id === pendingEhf.companyId);
      if (
        target !== undefined &&
        target.orgnr !== null &&
        !isTestCompany(target) &&
        canInCompany(target, 'organization:manage')
      ) {
        createdCompany = target;
        setActiveCompany(target);
        rememberChrome(session, companies.length);
        mountChromeCompanyMenu(companies, target, session);
        el('#laster').hidden = true;
        el('#ferdig-tittel').textContent = t(
          `Regnskapet for ${target.name} er satt opp`,
          `The books for ${target.name} are set up`,
        );
        el('#ferdig-tekst').textContent = t(
          'Kontoplanen, mva-kodene og regnskapsåret er på plass. Du kan begynne å føre med en gang.',
          'The chart of accounts, VAT codes, and financial year are ready. You can start bookkeeping right away.',
        );
        configureStep3Actions(target);
        visSteg('ferdig');
        await ehf.completePendingReturn(target, pendingEhf);
        return;
      }
    }

    el('#laster').hidden = true;
    visSteg('selskap');
    const query = new URLSearchParams(window.location.search);
    const requestedModus = (query.get('modus') ?? '').trim().toLowerCase();
    const prefillOrgnr = digitsOf(query.get('orgnr') ?? '');
    const prefillName = (query.get('navn') ?? '').trim();
    if (requestedModus === 'test') {
      setModus('test');
      if (prefillName !== '') testNameInput.value = prefillName;
    } else if (requestedModus === 'privat' && prefillOrgnr.length !== 9) {
      setModus('privat');
      if (prefillName !== '') {
        el<HTMLInputElement>('input[name="private_name"]', privatForm).value = prefillName;
      }
    } else if (prefillOrgnr.length === 9) {
      choose(prefillOrgnr, prefillName);
    }

    mountAltinnPicker({
      choose,
      getCompanies: () => companies,
      getMembership: () => first,
      isCompanyMode: () => mode === 'selskap',
      onAvailable: () => {
        altinnAvailable = true;
      },
      onPicked: (party, agreed) => {
        fromAltinn = party.orgnr;
        fromAltinnDeleted = party.is_deleted === true ? party.orgnr : null;
        agreedAnyway = agreed ? party.orgnr : null;
        visSteg('regnskap');
        visValgt();
        regnskapYearInput.focus();
      },
    });
  });
}
