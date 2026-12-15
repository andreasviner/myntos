import { currentLanguage } from '../i18n';
import { API_BASE_URL, json, request } from './core';
import type { LogoLayout, PdfStyle } from './faktura';

// --- Deleting a company ----------------------------------------------------------
//
// A company with anything entered is not deleted at once: bokføringsloven § 13
// keeps its books for five years after the last financial year, so they are
// locked away until `retain_until` and deleted for good the day after. One with
// nothing entered goes at once. See docs/gdpr.md, «Deleting a company».

export interface ClosurePlan {
  /** `kept`: locked away until `retain_until`. `deleted`: gone at once. */
  outcome: 'kept' | 'deleted';
  retain_until: string | null;
  /** Years with vouchers, oldest first: one SAF-T file each to download first. */
  years: number[];
  members_leaving: number;
  live_keys: number;
  requires_password: boolean;
  recent_login_until: string | null;
}

export const getClosurePlan = (companyId: number): Promise<ClosurePlan> =>
  request<ClosurePlan>(`/api/v1/companies/${companyId}/sletting`);

/**
 * Delete the company. `companyName` is what the person typed to say which books
 * they meant. `password` is sent only when the account has one
 * (`requires_password`); an account that signed up with BankID, Google or
 * Microsoft sends null and must have signed in within the last ten minutes.
 */
export const closeCompany = (
  companyId: number,
  companyName: string,
  password: string | null,
): Promise<{ outcome: ClosurePlan['outcome']; retain_until: string | null }> =>
  json(`/api/v1/companies/${companyId}/sletting`, 'POST', {
    company_name: companyName,
    password,
  });

/**
 * A company the person deleted and still owns, while its books are kept.
 *
 * Outside `/companies/{id}/` on purpose, like the erasure plan: these are books
 * nobody is working in, and none of them is ever the active company.
 */
export interface ClosedCompany {
  id: number;
  orgnr: string | null;
  name: string;
  closed_at: string;
  /** Deleted for good the day after. */
  retain_until: string;
}

export const listClosedCompanies = (): Promise<ClosedCompany[]> =>
  request<ClosedCompany[]>('/api/v1/companies/slettede');

/** Open deleted books again. Answers with the company, ready to be made active. */
export const reopenCompany = (companyId: number): Promise<Company> =>
  json<Company>(`/api/v1/companies/slettede/${companyId}/gjenapne`, 'POST', {});

// --- Companies ------------------------------------------------------------------

export type OcrKidFormat = 'dato_faktura' | 'aar_faktura' | 'faktura' | 'unik';
export type OcrKidModulus = 'mod10' | 'mod11';

export interface BankAccount {
  id: number;
  /** Eleven digits, no separators. `kontonummer()` in `lib/format.ts` groups it. */
  account: string;
  /** What the owner calls it: «Drift», «Skattetrekk». Null when unnamed. */
  label: string | null;
  /** Optional ISO 13616 IBAN for international and foreign-currency invoices. */
  iban?: string | null;
  /** Optional ISO 9362 BIC/SWIFT code. */
  bic?: string | null;
  /**
   * The account an invoice is paid into when it names none itself.
   *
   * Exactly one carries it for as long as the company has any account at all,
   * which is why the list can be read as "the first one is where money goes".
   */
  is_primary: boolean;
  /**
   * Whether this Norwegian bank account has an active Nets OCR/KID agreement.
   * Outgoing invoices default to automatic KID only when this is true.
   */
  ocr_enabled?: boolean;
  /** Automatic KID format ("dato_faktura", "aar_faktura", "faktura", or "unik"). */
  ocr_kid_format?: OcrKidFormat;
  /** Optional fixed total KID digit length (4–25 including check digit; null = variable, or 12 for "unik"). */
  ocr_kid_length?: number | null;
  /** Check-digit modulus agreed with the bank ("mod10" or "mod11"). */
  ocr_kid_modulus?: OcrKidModulus;
}

/** The levels of sharing with Myntos, lowest first. See lib/datasharing.ts. */
export type DataSharingLevel = 'none' | 'usage' | 'anonymised' | 'everything';

export interface Company {
  id: number;
  organization_id: number;
  orgnr: string | null;
  is_private?: boolean;
  name: string;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  currency_code: string;
  /** Decides the "MVA" suffix after the orgnr, and whether VAT may be charged at all. */
  vat_registered: boolean;
  /**
   * The day the registration took effect, ISO date, when later than the start of
   * the books. Entries dated before it get no VAT split. Null means "registered
   * for as long as the books go back".
   */
  vat_registered_from: string | null;
  /**
   * The last day (inclusive) the company was registered in Merverdiavgiftsregisteret
   * when it has deregistered or is deregistering. Entries dated on or before this day
   * retain full VAT codes; entries after it get no VAT split.
   */
  vat_registered_until: string | null;
  /** Decides the "Foretaksregisteret" marking every AS and NUF must carry. */
  in_foretaksregisteret: boolean;
  organisation_form: string | null;
  /**
   * Every account the company is paid into, primary first.
   *
   * A list and not a field: a business with a driftskonto and a
   * skattetrekkskonto has two, and which one an invoice names is a per-invoice
   * choice with `is_primary` as its default. Empty until someone adds one, and
   * an invoice cannot be issued while it is, because there would be nowhere to
   * pay it (see the `seller_bank_account` violation).
   */
  bank_accounts: BankAccount[];
  /**
   * Whether this company's bilag may be shown to a model at all.
   *
   * Per company rather than per user: it is a statement about a set of books,
   * and it has to hold whoever happens to be logged in. Off means no upload to
   * Løynd anywhere in the app, not merely a hidden button.
   */
  ki_enabled: boolean;
  /**
   * Whether keys for agents and integrations may be made for these books.
   *
   * Off until an owner or admin turns it on under Tilgang, after reading what
   * it means. Turning it off stops every key, for good. Changed only through
   * `setAgentAccess`, never through `updateCompany`.
   */
  agent_access_enabled: boolean;
  /**
   * What these books let Myntos use to improve Myntos. `none` until an owner or
   * admin chooses otherwise under Innstillinger; what each level covers is in
   * lib/datasharing.ts. Changed only through `setDataSharing`.
   */
  data_sharing: DataSharingLevel;
  /**
   * Whether somebody has proved through Altinn that they may act for this orgnr.
   *
   * False is the ordinary state for books somebody just typed an orgnr into,
   * and the header says «ubekreftet» rather than hiding anything: bookkeeping
   * is not gated on it, ownership is. `verifyCompany` is what changes it.
   */
  verified: boolean;
  /** When ownership was confirmed. ISO 8601, or null while unconfirmed. */
  verified_at: string | null;
  /** Whether the company has an uploaded logo for PDFs and the company selector. */
  has_logo?: boolean;
  /** Opaque cache-busting tag for the company's logo, or null when unset. */
  logo_version?: string | null;
  /** How the uploaded company logo is arranged with the company name on PDFs. */
  logo_layout?: LogoLayout;
  /** Default visual PDF style for newly created sales invoices. */
  invoice_pdf_style?: PdfStyle;
  /** Unhandled (`ny`) incoming EHF + e-mail invoices waiting in Mottatt. */
  unbooked_incoming_count?: number;
  /**
   * Actionable pending setup step codes (`bankkonto`, `adresse`,
   * `bekreft_selskap`, `efaktura`, `altinn_systembruker`, `bankintegrasjon`)
   * for the top-bar setup badge. Empty for non-admins and completed companies.
   */
  setup_pending_steps?: string[];

  /**
   * What these books cost, and therefore what they may use.
   *
   * On the company and not on the account: a set of books is the thing that has
   * a size, so a regnskapsfører with twenty clients is twenty subscriptions
   * rather than one, and a private person with one company is not priced as
   * though they might have twenty. Nothing enforces it yet.
   */
  plan: string;
  /**
   * The last day of the books when the company has been dissolved (oppløst),
   * as an ISO date; null while it is in business. Nothing may be posted after
   * it, and its year's skattemelding is a forhåndsfastsetting. Set on
   * /arsavslutning/ (`windUp`).
   */
  wound_up_on?: string | null;
  /**
   * Earliest open financial year in Myntos («Første regnskapsår i Myntos»),
   * or null for zero-books roles without `ledger:read`.
   */
  first_financial_year?: number | null;
  /**
   * What *this* caller may do with *these* books.
   *
   * Access is a row per person per company, so the role travels with the
   * company rather than with the session: the same person can own their own
   * books and merely read a client's. Decide what to offer from `permissions`
   * and never from `role`, for the reason in docs/frontend-conventions.md: the
   * role to permission table belongs to the backend.
   */
  role: string;
  permissions: string[];

  // --- Copied from Enhetsregisteret ---
  // Refreshed by `refreshCompany`, and automatically when a company is created
  // or confirmed. The register is the authority for all of them.
  industry_code: string | null;
  industry_description: string | null;
  website: string | null;
  phone: string | null;
  email: string | null;
  /** Set when this company is a subunit: the main unit it belongs to. */
  parent_orgnr: string | null;
  /** When the register was last read. Null until it has been read once. */
  register_synced_at: string | null;
}

export const listCompanies = (): Promise<Company[]> => request<Company[]>('/api/v1/companies');

export type CompanySetupStepStatus = 'ferdig' | 'pagaar' | 'mangler' | 'krever_plan';

export interface CompanySetupStep {
  code: string;
  title: string;
  description: string;
  completed: boolean;
  status: CompanySetupStepStatus;
  status_note: string | null;
  href: string;
  action_label: string;
  required_permission: string;
  can_complete: boolean;
  info_href?: string | null;
  info_label?: string | null;
}

export interface CompanySetupStatus {
  company_id: number;
  paid_plan_active: boolean;
  paid_plan_label: string | null;
  bank_integration_available: boolean;
  total_count: number;
  completed_count: number;
  remaining_count: number;
  actionable_remaining_count: number;
  all_done: boolean;
  steps: CompanySetupStep[];
}

export const getCompanySetup = (companyId: number): Promise<CompanySetupStatus> =>
  request<CompanySetupStatus>(`/api/v1/companies/${companyId}/oppsett`);

export const createCompany = (payload: {
  organization_id: number;
  orgnr?: string | null;
  is_private?: boolean;
  name: string;
  first_financial_year?: number;
  address_line?: string | null;
  postal_code?: string | null;
  city?: string | null;
  vat_registered?: boolean;
  in_foretaksregisteret?: boolean;
  organisation_form?: string | null;
  bank_account?: string | null;
}): Promise<Company> => json<Company>('/api/v1/companies', 'POST', payload);

/**
 * Correct the company's own details. Every omitted field is left alone.
 *
 * `orgnr` is editable only while the company is unconfirmed, which is what
 * makes a typo in nine digits a correction rather than a rebuild. Once somebody
 * has confirmed ownership in Altinn the number is settled, and a changed one is
 * refused with 409 `company_orgnr_locked`; 409 `duplicate_company` is the other
 * refusal, for a number this organization already keeps books under.
 */
export const updateCompany = (
  companyId: number,
  payload: {
    orgnr?: string | null;
    name?: string;
    address_line?: string | null;
    postal_code?: string | null;
    city?: string | null;
    vat_registered?: boolean;
    /** Null clears it; leaving the key out leaves it alone. */
    vat_registered_from?: string | null;
    /** Null clears it; leaving the key out leaves it alone. */
    vat_registered_until?: string | null;
    in_foretaksregisteret?: boolean;
    organisation_form?: string | null;
    ki_enabled?: boolean;
    /** Earliest financial year in Myntos (2000–2100). */
    first_financial_year?: number;
  },
): Promise<Company> => json<Company>(`/api/v1/companies/${companyId}`, 'PATCH', payload);

/**
 * Add an account the company is paid into.
 *
 * `account` may carry the separators people type (`1506.20.33158`) or a
 * Norwegian IBAN; the backend normalises it and verifies the mod-11 check
 * digit. Two refusals worth telling apart: 422 `invalid_bank_account` for a
 * number that cannot be one, and 409 `duplicate_bank_account` for one this
 * company already holds.
 *
 * The first account added is the primary whatever `is_primary` says: a company
 * with accounts and no default has nowhere for its next invoice to be paid.
 *
 * Answers with the whole company, like the other two below, because promoting
 * an account changes another account's row as well; "the account that changed"
 * was never one row. Hand the answer to `setActiveCompany` the same way an
 * `updateCompany` answer is handled.
 */
export const addBankAccount = (
  companyId: number,
  payload: {
    account: string;
    label?: string | null;
    iban?: string | null;
    bic?: string | null;
    is_primary?: boolean;
    ocr_enabled?: boolean;
    ocr_kid_format?: OcrKidFormat;
    ocr_kid_length?: number | null;
    ocr_kid_modulus?: OcrKidModulus;
  },
): Promise<Company> =>
  json<Company>(`/api/v1/companies/${companyId}/bankkontoer`, 'POST', payload);

/**
 * Correct a number, rename an account, update IBAN/BIC, or make it the one invoices default to.
 *
 * Every omitted field is left alone; an empty `label`, `iban`, or `bic` clears the field.
 * `is_primary: true` promotes this account and demotes whichever held it.
 * `is_primary: false` is refused on the account that currently is primary, with
 * 409 `primary_bank_account_required`: the way to move the marking is to
 * promote the account it should move to.
 */
export const updateBankAccount = (
  companyId: number,
  bankAccountId: number,
  payload: {
    account?: string;
    label?: string | null;
    iban?: string | null;
    bic?: string | null;
    is_primary?: boolean;
    ocr_enabled?: boolean;
    ocr_kid_format?: OcrKidFormat;
    ocr_kid_length?: number | null;
    ocr_kid_modulus?: OcrKidModulus;
  },
): Promise<Company> =>
  json<Company>(`/api/v1/companies/${companyId}/bankkontoer/${bankAccountId}`, 'PATCH', payload);

/**
 * Close an account. Nothing that has already been issued changes.
 *
 * An issued salgsdokument carries its own copy of the number it named, and a
 * draft pointed here falls back to the primary the next time it is saved.
 * Deleting the primary promotes the oldest account that remains.
 */
export const deleteBankAccount = (companyId: number, bankAccountId: number): Promise<Company> =>
  request<Company>(`/api/v1/companies/${companyId}/bankkontoer/${bankAccountId}`, {
    method: 'DELETE',
  });

/**
 * Confirm through Altinn that these books belong to the caller.
 *
 * Requires the ID-porten login, and reads the same list `listAuthorizedParties`
 * does. Three rejections worth branching on, by `code` and status:
 *
 * - **409, no code**: no usable government login. Offer the ID-porten button.
 * - **403 `not_authorized_for_party`**: Altinn does not list this orgnr for
 *   this person. Rights are granted in Altinn, not here.
 * - **409 `company_already_claimed`**: another account confirmed this orgnr
 *   first. Ask the person whether to go on, and call again with `evenIfClaimed`
 *   if they say yes. `confirmOwnership` in `lib/ownership.ts` does both; go
 *   through it rather than calling this directly.
 *
 * `evenIfClaimed` is the person's yes to that question, and is only ever sent
 * after they have been asked.
 */
export const verifyCompany = (companyId: number, evenIfClaimed = false): Promise<Company> =>
  evenIfClaimed
    ? json<Company>(`/api/v1/companies/${companyId}/bekreft`, 'POST', { even_if_claimed: true })
    : request<Company>(`/api/v1/companies/${companyId}/bekreft`, { method: 'POST' });

/** The code a 409 from `verifyCompany` carries when somebody confirmed it first. */
export const ALREADY_CLAIMED = 'company_already_claimed';

/** The code a 409 from `updateCompany` carries when the orgnr is settled. */
export const ORGNR_LOCKED = 'company_orgnr_locked';

/** Codes a 409 from `updateCompany` carries when `first_financial_year` cannot move. */
export const FIRST_FINANCIAL_YEAR_CLOSED = 'first_financial_year_closed_year';
export const FIRST_FINANCIAL_YEAR_OPENING_EXISTS = 'first_financial_year_opening_exists';
export const FIRST_FINANCIAL_YEAR_ENTRIES_EXIST = 'first_financial_year_entries_exist';
export const FIRST_FINANCIAL_YEAR_CHANGE_BLOCKED = 'first_financial_year_change_blocked';

// --- Enhetsregisteret --------------------------------------------------------------

/** Registered share capital, for the organisation forms that have one. */
export interface Capital {
  /** A decimal string, never a number: kroner do not survive a float. */
  amount: string;
  currency: string;
  shares: number | null;
}

/**
 * What Brønnøysundregistrene has on file for an organisasjonsnummer.
 *
 * Everything the register holds, not the handful the signup form fills in: the
 * lookup is one request either way, and each field left out is a field somebody
 * types instead.
 */
export interface RegisteredUnit {
  orgnr: string;
  name: string;
  organisation_form: string | null;
  organisation_form_description: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  registered_in_vat_register: boolean;
  /** Decides the "Foretaksregisteret" marking § 5-1-2 requires on every invoice. */
  registered_in_foretaksregisteret: boolean;
  bankrupt: boolean;
  under_liquidation: boolean;
  under_forced_liquidation: boolean;
  municipality: string | null;
  municipality_number: string | null;
  country: string | null;
  /** Only set when it differs from the business address, usually a postboks. */
  postal_address_line: string | null;
  postal_address_postal_code: string | null;
  postal_address_city: string | null;
  /** SN2007. The næringsspesifikasjon asks for the first one. */
  industry_code: string | null;
  industry_description: string | null;
  /** Up to two more, as [code, description] pairs. */
  secondary_industries: [string, string][];
  website: string | null;
  phone: string | null;
  mobile: string | null;
  email: string | null;
  /** ISO dates, as the register gives them. */
  established_on: string | null;
  registered_on: string | null;
  registered_in_foretaksregisteret_on: string | null;
  registered_in_vat_register_on: string | null;
  /** The last annual accounts the register has received, as a year. */
  last_submitted_annual_accounts: string | null;
  /**
   * The day the register deleted the unit, as an ISO date; null for a live one.
   * A deleted unit carries little more than its name and form, and is shown as
   * deleted («slettet») wherever «konkurs» would be.
   */
  deleted_on?: string | null;
  /** Set on a subunit: the main unit it belongs to, and where its roles live. */
  parent_orgnr: string | null;
  in_group: boolean;
  /** Null when nobody has reported one, which is not the same as zero. */
  employees: number | null;
  language: string | null;
  sector_code: string | null;
  sector_description: string | null;
  capital: Capital | null;
  purpose: string[];
  activity: string[];
  /** Names this unit used to have. */
  former_names: string[];
  registered_in_frivillighetsregisteret: boolean;
  registered_in_stiftelsesregisteret: boolean;
  is_subunit: boolean;
}

/**
 * One registered role: a board member, a daglig leder, a revisor.
 *
 * Names only. The register pairs a person with a birth date; that is personal
 * data with no bookkeeping use and the backend drops it.
 */
export interface RegisteredRole {
  /** The rollegruppe: `STYR`, `DAGL`, `REVI`, `REGN`, `INNH`… */
  group: string;
  group_description: string;
  /** The role within it: `LEDE`, `MEDL`, `VARA`… */
  code: string;
  description: string;
  name: string;
  /** Set when the holder is a company, as revisor and regnskapsfører usually are. */
  orgnr: string | null;
  /** "Representant for de ansatte" and the like, when the register says. */
  elected_by: string | null;
}

/**
 * Whether a registered role holder can open the books.
 *
 * The register gives a name and nothing else, so this is a name match and the
 * value says how much that match is worth:
 *
 * - `bekreftet`: a member whose ID-porten login carries this name. Both names
 *   come from Folkeregisteret, so it is the same person twice.
 * - `trolig`: a member whose *account* name matches. Probably them; nobody
 *   has proved it.
 * - `invitert`: asked, not yet joined.
 * - `ingen`: nobody in the organization goes by this name.
 * - `selskap`: the holder is a revisor or regnskapsfører firm, so the
 *   question does not apply.
 *
 * It grants nothing and enforces nothing. Only `/companies/{id}/register` and
 * `/companies/{id}/hent` fill it in; the bare Enhetsregisteret lookup has no
 * organization to resolve it against and leaves it at `ingen`.
 */
export type RegisterAccess = 'bekreftet' | 'trolig' | 'invitert' | 'ingen' | 'selskap';

/** A registered role, plus what is known about that person's access. */
export interface RegisteredRoleWithAccess extends RegisteredRole {
  access: RegisterAccess;
  /** The organization role they hold, or would hold on accepting. */
  access_role: string | null;
  /** The Myntos-side name, when it is not the register's own spelling. */
  access_name: string | null;
  /** Where a pending invitation went. */
  access_email: string | null;
}

/**
 * Look up a company or party by organisasjonsnummer.
 *
 * Rejects with an `ApiError` whose `code` distinguishes the cases worth telling
 * apart: `invalid_orgnr` (the number cannot be right), `unit_not_found`,
 * `unit_deleted`, and `register_unavailable` (ask again later, or type it in).
 */
export const lookupUnit = (orgnr: string): Promise<RegisteredUnit> =>
  request<RegisteredUnit>(`/api/v1/enhetsregisteret/${encodeURIComponent(orgnr)}`);

/**
 * Search Norwegian registered businesses (hovedenheter) in Enhetsregisteret by
 * name fragment or 9-digit organisasjonsnummer.
 */
export const searchUnits = (query: string, limit = 8): Promise<RegisteredUnit[]> => {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  return request<RegisteredUnit[]>(`/api/v1/enhetsregisteret?${params.toString()}`);
};

/**
 * Everything Enhetsregisteret says about a company, and when it said it.
 *
 * The same shape whether it was just fetched or read back out of storage, so a
 * page renders one exactly as it renders the other.
 */
export interface RegisterAnswer {
  unit: RegisteredUnit;
  roles: RegisteredRoleWithAccess[];
  /** ISO 8601. Shown beside the data: a cached answer has to say how old it is. */
  fetched_at: string;
}

/** A company after a register refresh, and everything the register knows. */
export interface CompanyRefresh extends RegisterAnswer {
  company: Company;
  /** Which stored fields the register moved. Empty when it agreed with all. */
  changed: string[];
}

/**
 * What the register last said, without asking it again.
 *
 * `null` when nothing has been stored yet (a company set up while Brønnøysund
 * was down) or when everything stored describes an orgnr the company no longer
 * has. This is what a page load should use; `refreshCompany` is how you ask for
 * a fresh answer, and it needs the permission that editing the company needs.
 */
export const getCompanyRegister = (companyId: number): Promise<RegisterAnswer | null> =>
  request<RegisterAnswer | null>(`/api/v1/companies/${companyId}/register`);

/**
 * Re-read everything Enhetsregisteret says about this company.
 *
 * Businesses move, cross the VAT threshold and change their næring, and none of
 * those tells Myntos anything; this is how the stored copy catches up. The
 * name is deliberately never overwritten: a name somebody edited on purpose and
 * one that has gone stale are indistinguishable from the server.
 *
 * Also runs by itself when a company is created and when one is confirmed.
 */
export const refreshCompany = (companyId: number): Promise<CompanyRefresh> =>
  request<CompanyRefresh>(`/api/v1/companies/${companyId}/hent`, {
    method: 'POST',
  });

// --- Altinn: the companies the person may report for -------------------------------

/** Whether an ID-porten login exists, and who it belongs to. */
export type IdPortenPurpose =
  | 'identitet'
  | 'bekreft'
  | 'klienter'
  | 'mva'
  | 'skattemelding'
  | 'aarsregnskap';

export interface GovernmentLoginStatus {
  /** False when the deployment has no ID-porten client. Offer nothing then. */
  available: boolean;
  logged_in: boolean;
  /** Live ID-porten purposes currently covered by this user's active token(s). */
  purposes: IdPortenPurpose[];
  /** The person who logged in. A fødselsnummer, so it is shown, never stored. */
  pid: string | null;
  acr: string | null;
  expires_at: string | null;
  /**
   * Whether this account has ever proved who it belongs to.
   *
   * Outlives `logged_in`, which is about an authorization that expires within
   * the hour. "Have you shown us who you are" and "can you file right now" are
   * different questions and the interface asks both.
   */
  linked: boolean;
  /** The name ID-porten gave. Null when the deployment lacks the `profile` scope. */
  linked_name: string | null;
  linked_at: string | null;
}

export const getGovernmentLoginStatus = async (
  purpose?: IdPortenPurpose,
): Promise<GovernmentLoginStatus> => {
  const path = purpose
    ? `/api/v1/skatt/status?purpose=${encodeURIComponent(purpose)}`
    : '/api/v1/skatt/status';
  const status = await request<GovernmentLoginStatus>(path);
  return {
    ...status,
    purposes: Array.isArray(status.purposes) ? status.purposes : [],
  };
};

/**
 * Where to send the browser to log in with ID-porten.
 *
 * A full page navigation, like the federated sign-in above and for the same
 * reason: BankID will not run in a fetch. `redirectTo` is validated
 * server-side as site-relative, so it cannot become an open redirect.
 */
export const governmentLoginStartUrl = (
  redirectTo: string,
  purpose?: IdPortenPurpose,
): string =>
  `${API_BASE_URL}/api/v1/skatt/idporten/start?redirect_to=${encodeURIComponent(redirectTo)}` +
  (purpose ? `&purpose=${encodeURIComponent(purpose)}` : '') +
  `&lang=${currentLanguage()}`;

/** One company Altinn says the logged-in person may report for. */
export interface AuthorizedParty {
  orgnr: string;
  name: string;
  /** Altinn's own key for the party, carried through to a later submission. */
  party_id: number;
  /** "AS", "ENK", "BEDR"… when Altinn knows it. */
  unit_type: string | null;
  /** The main unit, when this is a subunit of one. */
  parent_orgnr: string | null;
  /** Altinn's own role codes: DAGL, REGN, LEDE. Not translated. */
  roles: string[];
  /**
   * Altinn 3 access packages (tilgangspakker), e.g. merverdiavgift or
   * skatt-naering. Replaces Altinn roles in access checks from 2026-12-01, so
   * this may be populated even when `roles` is empty.
   */
  access_packages?: string[];
  /**
   * True when Altinn marks this company as deleted (`isDeleted`). Kept so
   * dissolved companies can still be picked and confirmed for their final tax
   * return (forhåndsfastsetting), while being clearly marked in the picker.
   */
  is_deleted?: boolean;
  /**
   * True when another organization has already confirmed ownership of this
   * orgnr, so confirming it here asks «Er du sikker?» first.
   *
   * Said next to the choice rather than after a failed save. Which organization
   * holds the claim is deliberately not disclosed: the caller is not a member
   * of it, and the way in is to ask them for access.
   */
  claimed: boolean;
}

/**
 * The companies the person may report for, from Altinn's access management.
 *
 * Requires the ID-porten login, and does not spend it. Rejects with 409 when
 * there is none. Check `getGovernmentLoginStatus()` first; the 409 is the
 * answer to a login that expired between the two calls, not the normal path.
 */
export const listAuthorizedParties = (): Promise<AuthorizedParty[]> =>
  request<AuthorizedParty[]>('/api/v1/skatt/altinn/authorized-parties');

// --- Members and invitations -----------------------------------------------------

export interface Member {
  user_id: number;
  email: string;
  full_name: string;
  role: string;
  is_self: boolean;
  /**
   * Whether this colleague has proved through ID-porten who they are.
   *
   * The fact travels; the fødselsnummer behind it never leaves the server.
   */
  government_linked: boolean;
  /** The name ID-porten gave, when there is one. */
  government_name: string | null;
  /** ISO 8601, when the link was last renewed by a login. */
  government_verified_at: string | null;
}

export interface Invitation {
  id: number;
  email: string;
  role: string;
  expires_at: string;
  /** Who it was addressed to, when the inviter named somebody. */
  full_name: string | null;
  /** ISO 8601. Null only on responses that predate the field. */
  created_at: string | null;
  /** The colleague who sent it. Null once that account is gone. */
  invited_by: string | null;
  /** Only ever populated on the response that created it, since the token is stored hashed. */
  invite_url: string | null;
  /**
   * Whether the mail service took the invitation.
   *
   * False covers both a deployment with no mail configured and a message the
   * relay refused; either way the invitation exists and the link is the way
   * round it. True is not "arrived": Cloudflare answers before its spam filter
   * runs, which is why the pages show the link whatever this says. Null on the
   * listing, which is not about a fresh invitation and where nobody is waiting
   * to hear.
   */
  email_sent: boolean | null;
}

// Members and invitations belong to one company, not to the account. Inviting
// somebody to help with one client used to hand them every client on the
// account, and the form that did it sat under the account, where nothing said
// so. See docs/company-isolation.md.

export const listMembers = (companyId: number): Promise<Member[]> =>
  request<Member[]>(`/api/v1/companies/${companyId}/members`);

export const listInvitations = (companyId: number): Promise<Invitation[]> =>
  request<Invitation[]>(`/api/v1/companies/${companyId}/invitations`);

/**
 * Invite an address to one company's books, optionally naming the person.
 *
 * The name is a label and never a check: acceptance still requires signing in
 * as the invited address. What it buys is an email that greets somebody and a
 * register role list that can show a board member has been asked.
 */
export const inviteMember = (
  companyId: number,
  email: string,
  role: string,
  fullName?: string | null,
  options?: { employeeId?: number | null; portal?: 'regnskap' | 'timelister' | 'ansatt' | null },
): Promise<Invitation> =>
  json<Invitation>(`/api/v1/companies/${companyId}/invitations`, 'POST', {
    email,
    role,
    full_name: fullName ?? null,
    ...(options?.employeeId !== undefined ? { employee_id: options.employeeId } : {}),
    ...(options?.portal !== undefined && options.portal !== null ? { portal: options.portal } : {}),
  });

/**
 * Send a pending invitation again, with a new link.
 *
 * The previous link stops working, because only the token's hash is stored and
 * there is no way to send the old one twice. The message says so. The row keeps
 * its id, its role and its name, which is the difference from revoking and
 * retyping the address.
 */
export const resendInvitation = (companyId: number, invitationId: number): Promise<Invitation> =>
  json<Invitation>(
    `/api/v1/companies/${companyId}/invitations/${invitationId}/send-again`,
    'POST',
    {},
  );

export const revokeInvitation = (companyId: number, invitationId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/invitations/${invitationId}`, {
    method: 'DELETE',
  });

export const changeMemberRole = (
  companyId: number,
  userId: number,
  role: string,
): Promise<Member> =>
  json<Member>(`/api/v1/companies/${companyId}/members/${userId}`, 'PATCH', { role });

/** Take away someone's access to these books, or give up your own. */
export const removeMember = (companyId: number, userId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/members/${userId}`, {
    method: 'DELETE',
  });
