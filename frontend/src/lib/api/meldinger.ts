import { queryString, request } from './core';

// --- Meldinger (Altinn Dialogporten) og krav og betalinger (Skatteetaten) -----------

export interface KravItem {
  krav_id: string | null;
  kravtype: string;
  beskrivelse: string;
  periode: string | null;
  opprinnelig_belop: string;
  gjenstaaende_belop: string;
  renter_belop: string;
  gebyr_belop: string;
  forfallsdato: string | null;
  kid: string | null;
  kontonummer: string | null;
  status: string;
  /** Registered on someone else than the company, such as a sole proprietor. */
  annen_part?: boolean;
}

export interface BetalingItem {
  betaling_id: string | null;
  retning: 'innbetaling' | 'utbetaling';
  dato: string | null;
  belop: string;
  beskrivelse: string;
  kid: string | null;
  kontonummer: string | null;
  status: string | null;
}

export interface TilgodeItem {
  tilgode_id: string | null;
  beskrivelse: string;
  belop: string;
  periode: string | null;
  status: string | null;
}

/** One part of Skatteetaten's answer that is missing or incomplete. */
export interface KravMangel {
  omraade: 'krav' | 'innbetalinger' | 'utbetalinger';
  aarsak: 'skjermet' | 'teknisk_feil' | 'planlagt_nedetid' | 'uleselig' | 'ikke_hentet';
}

export interface KravOgBetalinger {
  company_id: number;
  tilgjengelig: boolean;
  /** `ufullstendig`: the rows are real, but `mangler` says which parts are not all there. */
  status:
    | 'ok'
    | 'ufullstendig'
    | 'ikke_konfigurert'
    | 'mangler_systembruker'
    | 'ingen_tilgang_pilot'
    | 'utilgjengelig';
  status_melding: string | null;
  pilot_merknad: string;
  systembruker_godkjent: boolean;
  fra_dato: string;
  til_dato: string;
  hentet_tidspunkt: string | null;
  sum_utestaaende: string;
  sum_forfalt: string;
  sum_renter: string;
  sum_tilgode: string;
  sum_innbetalinger: string;
  sum_utbetalinger: string;
  netto_saldo: string;
  krav: KravItem[];
  betalinger: BetalingItem[];
  tilgode: TilgodeItem[];
  mangler?: KravMangel[];
}

export interface DialogGuiAction {
  id: string | null;
  title: string;
  url: string;
  priority: string | null;
  action: string | null;
}

export interface DialogAttachment {
  id: string | null;
  display_name: string;
  url: string | null;
  media_type: string | null;
}

export interface DialogTransmission {
  id: string | null;
  type: string;
  created_at: string | null;
  sender_name: string | null;
  title: string;
  summary: string | null;
  attachments: DialogAttachment[];
}

export interface DialogSummary {
  dialog_id: string;
  org: string;
  service_resource: string;
  party: string;
  title: string;
  summary: string | null;
  sender_name: string;
  status: string;
  extended_status: string | null;
  created_at: string | null;
  updated_at: string | null;
  due_at: string | null;
  has_unopened_content: boolean;
  is_unread: boolean;
  from_service_owner_transmissions_count: number;
  altinn_url: string;
}

export interface DialogerList {
  company_id: number;
  tilgjengelig: boolean;
  status: 'ok' | 'ikke_konfigurert' | 'mangler_systembruker' | 'utilgjengelig';
  status_melding: string | null;
  systembruker_godkjent: boolean;
  altinn_innboks_url: string;
  items: DialogSummary[];
  has_next_page: boolean;
  continuation_token: string | null;
}

export interface DialogDetail extends DialogSummary {
  company_id: number;
  additional_info: string | null;
  transmissions: DialogTransmission[];
  attachments: DialogAttachment[];
  gui_actions: DialogGuiAction[];
}

export const getKravOgBetalinger = (
  companyId: number,
  params?: { fraDato?: string; tilDato?: string },
): Promise<KravOgBetalinger> =>
  request<KravOgBetalinger>(
    `/api/v1/companies/${companyId}/skatt/krav-og-betalinger${queryString({
      fra_dato: params?.fraDato,
      til_dato: params?.tilDato,
    })}`,
  );

export const listAltinnDialoger = (
  companyId: number,
  params?: {
    org?: string;
    status?: string;
    sok?: string;
    limit?: number;
    continuationToken?: string;
  },
): Promise<DialogerList> =>
  request<DialogerList>(
    `/api/v1/companies/${companyId}/altinn/dialoger${queryString({
      org: params?.org,
      status: params?.status,
      sok: params?.sok,
      limit: params?.limit === undefined ? undefined : String(params.limit),
      continuation_token: params?.continuationToken,
    })}`,
  );

export const getAltinnDialog = (companyId: number, dialogId: string): Promise<DialogDetail> =>
  request<DialogDetail>(
    `/api/v1/companies/${companyId}/altinn/dialoger/${encodeURIComponent(dialogId)}`,
  );
