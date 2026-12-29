/**
 * Inline Selskapet field editor and company profile save flow.
 */

import { ApiError, type Company, FIRST_FINANCIAL_YEAR_CHANGE_BLOCKED, FIRST_FINANCIAL_YEAR_CLOSED, FIRST_FINANCIAL_YEAR_ENTRIES_EXIST, FIRST_FINANCIAL_YEAR_OPENING_EXISTS, ORGNR_LOCKED, updateCompany } from '../api';
import { loadCompanies } from '../company';
import { el, setStatus } from '../dom';
import { isoDate, orgnummer } from '../format';
import { t } from '../i18n';
import { isTestCompany } from '../session';
import { digitsOf, formatPlanName, pencil, roleLabel, type OrgContext } from './state';

export function createCompanyFields(ctx: OrgContext) {
  // --- Selskapet ---------------------------------------------------------------
  //
  // The company's own details: shown as details, and edited behind a button.
  // Two of them decide what an invoice is allowed to say (see § 5-1-2), and one
  // of them, kontonummeret, decides whether an invoice can be issued at all: a
  // document with nowhere to pay it is refused by the backend, because an
  // issued invoice can only be corrected with a kreditnota.

  const selskapStatus = el<HTMLParagraphElement>('#selskap-status');

  /**
   * The row that is currently open for editing, or null.
   *
   * One at a time, and by key rather than by element: the list is rebuilt from
   * scratch on every draw, so a held element would be an orphan a moment later.
   */
  let redigerer: string | null = null;

  /**
   * One line of an information list, and how to change it.
   *
   * The page is a page of facts. A field is a fact plus a pencil, and pressing
   * the pencil turns that one line into a small form, not the whole card into
   * a large one. Somebody who came to read reads; somebody who came to correct
   * the kontonummer corrects the kontonummer.
   *
   * `rediger` absent means the register owns the value and we only show it.
   */
  interface Felt {
    nokkel: string;
    navn: string;
    /** Empty string means the row is left out entirely. */
    vis: string;
    tone?: 'vent' | 'av';
    numerisk?: boolean;
    noTranslate?: boolean;
    /** A word in place of the pencil, for a value that is settled. */
    merke?: string;
    /** Builds the inputs, and reads them back into a save. */
    rediger?: {
      felter: {
        navn: string;
        verdi: string;
        bredde?: string;
        plassholder?: string;
        type?: 'text' | 'number' | 'email';
        min?: number;
        max?: number;
        step?: string;
        inputMode?: string;
      }[];
      valg?: { verdi: string; etikett: string }[];
      hjelp?: string;
      lagre: (verdier: string[]) => Promise<void>;
    };
  }

  /** Draw a list of facts into a `<dl>`, with the open row as a form. */
  function tegnFelt(list: HTMLDListElement, felter: Felt[], status: HTMLElement): void {
    list.replaceChildren();
    for (const felt of felter) {
      if (felt.vis === '' && felt.rediger === undefined) continue;
      const term = document.createElement('dt');
      term.textContent = felt.navn;
      const detail = document.createElement('dd');

      if (redigerer === felt.nokkel && felt.rediger !== undefined) {
        detail.append(redigeringsform(felt.rediger, list, felter, status));
      } else {
        const value = document.createElement('span');
        if (felt.tone !== undefined) value.dataset.tone = felt.tone;
        if (felt.numerisk === true) value.dataset.numerisk = 'true';
        if (felt.noTranslate === true) value.dataset.noTranslate = 'true';
        value.textContent = felt.vis;
        detail.append(value);
        if (felt.merke !== undefined) {
          const merke = document.createElement('span');
          merke.className = 'org-felt-merke';
          merke.textContent = felt.merke;
          detail.append(merke);
        } else if (felt.rediger !== undefined) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'org-blyant';
          button.title = `Endre ${felt.navn.toLowerCase()}`;
          button.setAttribute('aria-label', button.title);
          button.append(pencil());
          button.addEventListener('click', () => {
            redigerer = felt.nokkel;
            setStatus(status, '');
            tegnFelt(list, felter, status);
            list.querySelector<HTMLElement>('.org-endre input, .org-endre select')?.focus();
          });
          detail.append(button);
        }
      }
      list.append(term, detail);
    }
  }

  /** The one row that is open: inputs, Lagre, Avbryt. */
  function redigeringsform(
    rediger: NonNullable<Felt['rediger']>,
    list: HTMLDListElement,
    felter: Felt[],
    status: HTMLElement,
  ): HTMLFormElement {
    const form = document.createElement('form');
    form.className = 'org-endre';
    form.noValidate = true;

    const controls: (HTMLInputElement | HTMLSelectElement)[] = [];
    if (rediger.valg !== undefined) {
      const select = document.createElement('select');
      if (rediger.felter[0]?.navn) {
        select.setAttribute('aria-label', rediger.felter[0].navn);
      }
      for (const option of rediger.valg) {
        const node = document.createElement('option');
        node.value = option.verdi;
        node.textContent = option.etikett;
        node.selected = option.verdi === rediger.felter[0]?.verdi;
        select.append(node);
      }
      controls.push(select);
      form.append(select);
    } else {
      for (const spec of rediger.felter) {
        const input = document.createElement('input');
        input.type = spec.type ?? 'text';
        input.value = spec.verdi;
        input.autocomplete = 'off';
        input.setAttribute('aria-label', spec.navn);
        if (spec.plassholder !== undefined) input.placeholder = spec.plassholder;
        if (spec.bredde !== undefined) input.style.flex = spec.bredde;
        if (spec.min !== undefined) input.min = String(spec.min);
        if (spec.max !== undefined) input.max = String(spec.max);
        if (spec.step !== undefined) input.step = spec.step;
        if (spec.inputMode !== undefined) input.inputMode = spec.inputMode;
        controls.push(input);
        form.append(input);
      }
    }

    const save = document.createElement('button');
    save.type = 'submit';
    save.className = 'btn btn-primary btn-small';
    save.textContent = 'Lagre';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.className = 'btn btn-ghost btn-small';
    cancel.textContent = 'Avbryt';
    cancel.addEventListener('click', () => {
      redigerer = null;
      setStatus(status, '');
      tegnFelt(list, felter, status);
    });
    form.append(save, cancel);

    if (rediger.hjelp !== undefined) {
      const help = document.createElement('p');
      help.className = 'field-hint org-endre-hjelp';
      help.textContent = rediger.hjelp;
      form.append(help);
    }

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (save.disabled) return;
      const targetCompanyId = ctx.state.selskap?.id;
      const editingKey = redigerer;
      save.disabled = true;
      setStatus(status, '');
      void rediger
        .lagre(controls.map((control) => control.value.trim()))
        .then(() => {
          if (ctx.state.selskap?.id === targetCompanyId && redigerer === editingKey) {
            redigerer = null;
          }
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id === targetCompanyId) {
            showFeltError(status, error);
          }
        })
        .finally(() => {
          save.disabled = false;
        });
    });
    return form;
  }

  /** Show a validation or API error for an edited company field, with a safe link when actionable. */
  function showFeltError(status: HTMLElement, error: unknown): void {
    if (error instanceof ApiError) {
      setStatus(status, error.message);
      let linkHref: string | null = null;
      let linkText: string | null = null;
      if (error.code === FIRST_FINANCIAL_YEAR_CLOSED) {
        linkHref = '/arsavslutning/';
        linkText = 'Gå til Årsavslutning';
      } else if (error.code === FIRST_FINANCIAL_YEAR_OPENING_EXISTS) {
        const lower = error.message.toLowerCase();
        if (lower.includes('anleggsregister') || lower.includes('fixed asset')) {
          linkHref = '/anlegg/';
          linkText = 'Gå til Anlegg';
        } else {
          linkHref = '/inngaende-balanse/';
          linkText = 'Gå til Inngående balanse';
        }
      }
      if (linkHref !== null && linkText !== null) {
        status.append(document.createTextNode(' '));
        const link = document.createElement('a');
        link.href = linkHref;
        link.textContent = linkText;
        status.append(link);
      }
      return;
    }
    if (error instanceof Error && error.message !== '') {
      setStatus(status, error.message);
      return;
    }
    setStatus(status, 'Ble ikke lagret.');
  }

  /** Save a change to the company, and redraw everything that shows it. */
  async function lagreSelskap(
    company: Company,
    payload: Parameters<typeof updateCompany>[1],
  ): Promise<void> {
    const saved = await updateCompany(company.id, payload);
    const moved = saved.orgnr !== company.orgnr;
    ctx.state.companies = ctx.state.companies.map((item) => (item.id === saved.id ? saved : item));
    if (ctx.state.selskap?.id !== saved.id) return;
    ctx.state.selskap = saved;
    redigerer = null;
    if (moved) {
      // A different orgnr is a different company as far as the register and
      // per-company settings are concerned: reset cached per-company state
      // before showSelskap() runs so Altinn, bank, EHF, and Tilpasning each
      // refresh once without duplicate requests.
      ctx.state.register = null;
      ctx.state.orgSeriesCompanyId = null;
      ctx.state.orgPurreplanCompanyId = null;
      ctx.state.orgLandbrukCompanyId = null;
    }
    ctx.actions.showSelskap();
    setStatus(selskapStatus, 'Lagret.', 'ok');
    if (moved) {
      const cachedGov = ctx.state.governmentStatusCache.get('bekreft') ?? ctx.state.governmentStatusCache.get('');
      const govState = cachedGov ? await cachedGov.catch(() => null) : null;
      if (ctx.state.selskap?.id !== saved.id) return;
      ctx.actions.showVarsel(govState);
      ctx.actions.showRegister();
      await ctx.actions.loadStoredRegister(saved);
    }
  }

  /** What the Selskapet card says, line by line. */
  function selskapFelter(company: Company): Felt[] {
    const may = ctx.mayAdmin();
    const hasOrgnr = company.orgnr !== null;
    const isTest = isTestCompany(company);
    const felter: Felt[] = [
      {
        nokkel: 'name',
        navn: 'Navn',
        vis: company.name,
        noTranslate: true,
        rediger: may
          ? {
              felter: [{ navn: 'Navn', verdi: company.name }],
              hjelp: hasOrgnr
                ? 'Slik navnet står i Enhetsregisteret.'
                : 'Navnet som står som selger på fakturaene.',
              lagre: async ([name]) => {
                const trimmed = (name ?? '').trim();
                if (trimmed === '') {
                  throw new Error('Navn kan ikke være tomt.');
                }
                await lagreSelskap(company, { name: trimmed });
              },
            }
          : undefined,
      },
      {
        nokkel: 'orgnr',
        navn: 'Organisasjonsnummer',
        vis: hasOrgnr ? orgnummer(company.orgnr) : 'Privatperson (uten org.nr.)',
        tone: hasOrgnr ? undefined : 'av',
        numerisk: hasOrgnr,
        // Settled once somebody has confirmed it in Altinn, or when the company
        // is a practice test company with a synthetic 999xxxxxx number.
        merke: isTest
          ? t('Testnummer', 'Test number')
          : company.verified
            ? t('Bekreftet', 'Confirmed')
            : undefined,
        rediger:
          may && !company.verified && !isTest
            ? {
                felter: [{ navn: 'Organisasjonsnummer', verdi: orgnummer(company.orgnr) }],
                hjelp: hasOrgnr
                  ? undefined
                  : 'Legg inn et 9-sifret organisasjonsnummer hvis du har registrert ENK eller AS og vil oppgradere fra privatprofil.',
                lagre: async ([orgnr]) => {
                  const digits = digitsOf(orgnr ?? '');
                  if (digits.length !== 9) {
                    throw new Error('Organisasjonsnummeret må være ni siffer.');
                  }
                  try {
                    await lagreSelskap(company, { orgnr: digits });
                  } catch (error: unknown) {
                    // Somebody confirmed the company in another tab while this
                    // row stood open. Redrawing takes the pencil away, so the
                    // next attempt is not the same refusal again.
                    if (error instanceof ApiError && error.code === ORGNR_LOCKED) {
                      const fresh = await loadCompanies(true).catch(() => null);
                      if (fresh !== null) ctx.state.companies = fresh;
                      if (ctx.state.selskap?.id === company.id) {
                        redigerer = null;
                        ctx.actions.showSelskap();
                      }
                    }
                    throw error;
                  }
                },
              }
            : undefined,
      },
      {
        nokkel: 'adresse',
        navn: 'Adresse',
        vis:
          [company.address_line, [company.postal_code, company.city].filter(Boolean).join(' ')]
            .filter((part) => part !== null && part !== '')
            .join(', ') || 'Ikke oppgitt',
        tone: company.address_line === null ? 'av' : undefined,
        noTranslate: Boolean(company.address_line || company.postal_code || company.city),
        rediger: may
          ? {
              felter: [
                { navn: 'Adresse', verdi: company.address_line ?? '', bredde: '3 1 9rem' },
                { navn: 'Postnummer', verdi: company.postal_code ?? '', bredde: '0 0 5rem' },
                { navn: 'Sted', verdi: company.city ?? '', bredde: '2 1 6rem' },
              ],
              hjelp: hasOrgnr
                ? 'Hentes fra Enhetsregisteret. Står på fakturaen fordi bokføringsforskriften ' +
                  '§ 5-1-2 krever hovedkontorets adresse fra selskaper i Foretaksregisteret.'
                : 'Postadressen din, som vises på fakturaene.',
              lagre: ([line, postal, city]) =>
                lagreSelskap(company, {
                  address_line: line ?? '',
                  postal_code: postal ?? '',
                  city: city ?? '',
                }),
            }
          : undefined,
      },
      {
        nokkel: 'email',
        navn: 'E-post (svaradresse)',
        vis: company.email ?? 'Ikke oppgitt',
        tone: company.email === null ? 'av' : undefined,
        noTranslate: company.email !== null,
        rediger: may
          ? {
              felter: [
                {
                  navn: 'E-post (svaradresse)',
                  verdi: company.email ?? '',
                  type: 'email',
                  plassholder: 'f.eks. post@firma.no',
                  bredde: '1 1 16rem',
                },
              ],
              hjelp:
                'Brukes som svaradresse (Reply-To) når Myntos sender fakturaer og tilbud på ' +
                'e-post, slik at svar fra kundene kommer rett til dere.',
              lagre: ([raw]) => lagreSelskap(company, { email: (raw ?? '').trim() || null }),
            }
          : undefined,
      },
      {
        nokkel: 'vat_registered',
        navn: 'Merverdiavgift',
        vis: hasOrgnr
          ? company.vat_registered
            ? 'Registrert'
            : 'Ikke registrert'
          : 'Ikke tilgjengelig uten org.nr.',
        tone: company.vat_registered ? undefined : 'av',
        rediger:
          may && hasOrgnr
            ? {
                felter: [{ navn: 'Merverdiavgift', verdi: String(company.vat_registered) }],
                valg: [
                  { verdi: 'true', etikett: 'Registrert i Merverdiavgiftsregisteret' },
                  { verdi: 'false', etikett: 'Ikke registrert' },
                ],
                hjelp:
                  'Uten dette kan fakturaene ikke vise merverdiavgift. Å kreve inn mva uten å ' +
                  'være registrert er å kreve inn en avgift på statens vegne uten å ha rett til ' +
                  'det, og pengene skyldes likevel.',
                lagre: ([value]) => lagreSelskap(company, { vat_registered: value === 'true' }),
              }
            : undefined,
      },
      // Registreringen gjelder fra en dato. Et kjøp før den datoen gir ikke
      // fradrag, uansett når det føres inn, og føringene får mva-kode 0 til da.
      // Tomt betyr «for så langt tilbake regnskapet går». Endrer bare nye
      // føringer: det som er bokført, står som det ble bokført.
      {
        nokkel: 'vat_registered_from',
        navn: 'Registrert fra',
        vis: !company.vat_registered
          ? ''
          : company.vat_registered_from !== null
            ? isoDate(company.vat_registered_from)
            : 'Fra regnskapets start',
        rediger:
          may && hasOrgnr && company.vat_registered
            ? {
                felter: [
                  {
                    navn: 'Registrert fra',
                    verdi: company.vat_registered_from ?? '',
                    plassholder: 'ÅÅÅÅ-MM-DD',
                  },
                ],
                hjelp:
                  'Datoen registreringen i Merverdiavgiftsregisteret gjelder fra. Kjøp før den gir ' +
                  'ikke fradrag. La feltet stå tomt hvis selskapet var registrert da regnskapet startet.',
                lagre: ([value]) =>
                  lagreSelskap(company, {
                    vat_registered_from: (value ?? '') === '' ? null : (value ?? null),
                  }),
              }
            : undefined,
      },
      {
        nokkel: 'in_foretaksregisteret',
        navn: 'Foretaksregisteret',
        vis: hasOrgnr
          ? company.in_foretaksregisteret
            ? 'Registrert'
            : 'Ikke registrert'
          : 'Ikke tilgjengelig uten org.nr.',
        tone: company.in_foretaksregisteret ? undefined : 'av',
        rediger:
          may && hasOrgnr
            ? {
                felter: [
                  { navn: 'Foretaksregisteret', verdi: String(company.in_foretaksregisteret) },
                ],
                valg: [
                  { verdi: 'true', etikett: 'Registrert i Foretaksregisteret' },
                  { verdi: 'false', etikett: 'Ikke registrert' },
                ],
                hjelp:
                  'Da skal ordet «Foretaksregisteret» og hovedkontorets adresse stå på hvert ' +
                  'salgsdokument. Alle AS, ASA og NUF er registrert der.',
                lagre: ([value]) =>
                  lagreSelskap(company, { in_foretaksregisteret: value === 'true' }),
              }
            : undefined,
      },
      {
        nokkel: 'first_financial_year',
        navn: 'Første regnskapsår i Myntos',
        vis: company.first_financial_year != null ? String(company.first_financial_year) : '',
        numerisk: true,
        rediger:
          may && company.first_financial_year != null
            ? {
                felter: [
                  {
                    navn: 'Første regnskapsår i Myntos',
                    verdi: String(company.first_financial_year),
                    type: 'number',
                    min: 2000,
                    max: 2100,
                    step: '1',
                    inputMode: 'numeric',
                    bredde: '0 0 7rem',
                  },
                ],
                hjelp:
                  'Første år du fører regnskap i Myntos (ikke stiftelsesåret). Kan endres fritt ' +
                  'når regnskapet er tomt. Med føringer kan året flyttes tidligere når ingen år ' +
                  'er avsluttet og eventuell inngående balanse er trukket tilbake, og fremover ' +
                  'bare forbi tomme år. Standard mva-satser gjelder fra 2022.',
                lagre: async ([raw]) => {
                  const trimmed = (raw ?? '').trim();
                  if (!/^\d{4}$/.test(trimmed)) {
                    throw new Error('Første regnskapsår må være et årstall mellom 2000 og 2100.');
                  }
                  const year = Number(trimmed);
                  if (year < 2000 || year > 2100) {
                    throw new Error('Første regnskapsår må være et årstall mellom 2000 og 2100.');
                  }
                  try {
                    await lagreSelskap(company, { first_financial_year: year });
                  } catch (error: unknown) {
                    // Reload company state on conflict so the row reflects any
                    // concurrent change made in another tab.
                    if (
                      error instanceof ApiError &&
                      (error.code === FIRST_FINANCIAL_YEAR_CLOSED ||
                        error.code === FIRST_FINANCIAL_YEAR_OPENING_EXISTS ||
                        error.code === FIRST_FINANCIAL_YEAR_ENTRIES_EXIST ||
                        error.code === FIRST_FINANCIAL_YEAR_CHANGE_BLOCKED)
                    ) {
                      const fresh = await loadCompanies(true).catch(() => null);
                      if (fresh !== null) {
                        ctx.state.companies = fresh;
                        const refreshed = ctx.state.companies.find((item) => item.id === company.id);
                        if (refreshed !== undefined && ctx.state.selskap?.id === company.id) {
                          ctx.state.selskap = refreshed;
                        }
                      }
                      if (ctx.state.selskap?.id === company.id) {
                        redigerer = null;
                        ctx.actions.showSelskap();
                      }
                    }
                    throw error;
                  }
                },
              }
            : undefined,
      },
      // Abonnementet og rollen sto tidligere på et kort for kontoen, sammen
      // med et kontonavn som så ut som et selskapsnavn. Begge hører hjemme
      // her: et regnskap er det som har en størrelse og en pris, og rollen din
      // er noe du har over disse bøkene og ikke over kontoen. Ingen blyant på
      // noen av dem: det finnes ingenting å selge ennå, og rollen din er det
      // ikke du som setter.
      { nokkel: 'plan', navn: 'Abonnement', vis: formatPlanName(company.plan) },
      { nokkel: 'rolle', navn: 'Din rolle', vis: roleLabel(company.role) },
    ];

    // What the register owns. Shown, never edited here: a refresh would
    // overwrite anything typed, so a pencil would be a promise we do not keep.
    const fraRegisteret: [string, string | null][] = [
      ['Organisasjonsform', company.organisation_form],
      [
        'Næring',
        company.industry_code === null
          ? null
          : `${company.industry_code} ${company.industry_description ?? ''}`.trim(),
      ],
      ['Nettsted', company.website],
      ['Telefon', company.phone],
      ['Underenhet av', company.parent_orgnr === null ? null : orgnummer(company.parent_orgnr)],
    ];
    for (const [navn, verdi] of fraRegisteret) {
      if (verdi === null || verdi === '') continue;
      felter.push({
        nokkel: navn,
        navn,
        vis: verdi,
        noTranslate: navn === 'Nettsted' || navn === 'Telefon' || navn === 'Underenhet av',
      });
    }
    return felter;
  }
  function renderSelskapFields(company: Company): void {
    tegnFelt(el<HTMLDListElement>('#selskap-felt'), selskapFelter(company), selskapStatus);
  }

  return {
    renderSelskapFields,
  };
}
