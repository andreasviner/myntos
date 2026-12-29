/**
 * DOM controller for the Altinn 3 delegated clients card on `/klienter/`.
 *
 * Extracted from `pages/klienter.astro` to keep the page concise and modular.
 */

import {
  ApiError,
  getGovernmentLoginStatus,
  governmentLoginStartUrl,
  listAltinnClients,
  type AltinnDelegatedClient,
} from './api';
import { reportUnexpectedError } from './clienterrors';
import { el, setStatus, show } from './dom';
import { orgnummer } from './format';
import { t } from './i18n';
import { formatDelegatedAccess, newCompanyUrlFor } from './klienter';
import { lagMerke } from './klienter_merker';
import { callbackErrorMessage } from './providers';
import { redirectToLogin } from './session';

export interface AltinnClientsControllerDeps {
  openClient: (companyId: number, path: string) => Promise<void>;
  canCreateCompanies: () => boolean;
}

export function initAltinnClientsSection(deps: AltinnClientsControllerDeps): {
  setup: (autoFetch: boolean) => Promise<void>;
  showCallbackError: (errorKey: string) => void;
} {
  const altinnLogin = el<HTMLAnchorElement>('#altinn-login');
  const altinnRelogin = el<HTMLAnchorElement>('#altinn-relogin');
  const altinnHent = el<HTMLButtonElement>('#altinn-hent');
  const altinnStatus = el<HTMLParagraphElement>('#altinn-status');
  const altinnIkkeKonfigurert = el<HTMLParagraphElement>('#altinn-ikke-konfigurert');
  const altinnTabellWrap = el<HTMLDivElement>('#altinn-tabell-wrap');
  const altinnRader = el<HTMLTableSectionElement>('#altinn-rader');
  const altinnTom = el<HTMLDivElement>('#altinn-tom');

  function renderClients(clients: AltinnDelegatedClient[]): void {
    altinnRader.replaceChildren();
    if (clients.length === 0) {
      show(altinnTabellWrap, false);
      show(altinnTom, true);
      return;
    }

    show(altinnTom, false);
    show(altinnTabellWrap, true);

    for (const client of clients) {
      const tr = document.createElement('tr');

      const tdKlient = document.createElement('td');
      const navn = document.createElement('span');
      navn.className = 'klient-navn';
      navn.setAttribute('data-no-translate', '');
      navn.textContent = client.name;
      const meta = document.createElement('div');
      meta.className = 'klient-meta';
      const bits = [orgnummer(client.orgnr), client.unit_type].filter(
        (v): v is string => typeof v === 'string' && v !== '',
      );
      meta.textContent = bits.join(' · ');
      tdKlient.append(navn, meta);
      if (client.provider_name !== null) {
        const tilbyder = document.createElement('span');
        tilbyder.className = 'klient-under';
        tilbyder.setAttribute('data-no-translate', '');
        tilbyder.textContent = t(
          `Via ${client.provider_name}`,
          `Via ${client.provider_name}`,
        );
        tdKlient.append(tilbyder);
      }

      const tdTilgang = document.createElement('td');
      const tilgangTekst = formatDelegatedAccess(client);
      const tilgangSpan = document.createElement('span');
      tilgangSpan.className = 'klient-under';
      tilgangSpan.textContent =
        tilgangTekst !== '' ? tilgangTekst : t('Delegert klient', 'Delegated client');
      tdTilgang.append(tilgangSpan);

      const tdStatus = document.createElement('td');
      tdStatus.append(
        client.already_in_myntos
          ? lagMerke(t('Allerede i Myntos', 'Already in Myntos'), 'ok')
          : lagMerke(t('Ikke i Myntos ennå', 'Not in Myntos yet')),
      );

      const tdHandling = document.createElement('td');
      if (client.already_in_myntos && client.company_id !== null) {
        const targetId = client.company_id;
        const apne = document.createElement('button');
        apne.type = 'button';
        apne.className = 'btn btn-ghost btn-small';
        apne.textContent = t('Åpne', 'Open');
        apne.addEventListener('click', () => {
          void deps.openClient(targetId, '/');
        });
        tdHandling.append(apne);
      } else if (deps.canCreateCompanies()) {
        const opprett = document.createElement('a');
        opprett.className = 'btn btn-primary btn-small';
        opprett.href = newCompanyUrlFor(client.orgnr, client.name);
        opprett.textContent = t('Opprett i Myntos', 'Create in Myntos');
        tdHandling.append(opprett);
      } else {
        const info = document.createElement('span');
        info.className = 'klient-under';
        info.textContent = t(
          'Be eier sette opp selskapet',
          'Ask an owner to set up the company',
        );
        tdHandling.append(info);
      }

      tr.append(tdKlient, tdTilgang, tdStatus, tdHandling);
      altinnRader.append(tr);
    }
  }

  async function fetchClients(): Promise<void> {
    altinnHent.disabled = true;
    setStatus(
      altinnStatus,
      t('Henter delegerte klienter fra Altinn …', 'Fetching delegated clients from Altinn …'),
      'ok',
    );
    show(altinnTom, false);
    try {
      const clients = await listAltinnClients();
      setStatus(altinnStatus, '');
      renderClients(clients);
    } catch (error: unknown) {
      show(altinnTabellWrap, false);
      if (error instanceof ApiError) {
        if (error.isUnauthenticated) {
          redirectToLogin();
          return;
        }
        if (error.status === 409) {
          setStatus(
            altinnStatus,
            t(
              'ID-porten-innloggingen er utløpt eller mangler. Logg inn med ID-porten for å hente klienter.',
              'Your ID-porten session has expired or is missing. Sign in with ID-porten to fetch clients.',
            ),
          );
          show(altinnLogin, true);
          show(altinnHent, false);
          show(altinnRelogin, false);
        } else if (error.code === 'client_delegations_scope_missing') {
          setStatus(altinnStatus, error.message);
          show(altinnRelogin, true);
        } else {
          setStatus(altinnStatus, error.message);
        }
      } else {
        setStatus(
          altinnStatus,
          t(
            'Klarte ikke å hente klienter fra Altinn akkurat nå.',
            'Could not fetch clients from Altinn right now.',
          ),
        );
      }
    } finally {
      altinnHent.disabled = false;
    }
  }

  altinnHent.addEventListener('click', () => {
    void fetchClients();
  });

  return {
    showCallbackError(errorKey: string): void {
      setStatus(
        altinnStatus,
        callbackErrorMessage(errorKey) ??
          t('Innloggingen med ID-porten feilet. Prøv igjen.', 'ID-porten sign-in failed. Try again.'),
      );
    },
    async setup(autoFetch: boolean): Promise<void> {
      const startUrl = governmentLoginStartUrl('/klienter/?altinn=1', 'klienter');
      altinnLogin.href = startUrl;
      altinnRelogin.href = startUrl;

      try {
        const status = await getGovernmentLoginStatus('klienter');
        if (!status.available) {
          show(altinnIkkeKonfigurert, true);
          return;
        }
        if (!status.logged_in) {
          show(altinnLogin, true);
          return;
        }
        show(altinnHent, true);
        show(altinnRelogin, true);
        if (autoFetch) {
          await fetchClients();
        }
      } catch (error) {
        reportUnexpectedError(error);
        show(altinnLogin, true);
      }
    },
  };
}
