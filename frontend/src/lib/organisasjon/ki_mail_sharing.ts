/**
 * KI availability toggle, KI email inbox integrations (Microsoft OAuth / IMAP), and data sharing.
 */

import { ApiError, type Company, connectImapMailbox, type DataSharingLevel, disconnectKiMailbox, type KiImapPreset, type KiMailbox, type KiMailboxesList, listKiMailboxes, setDataSharing, startMicrosoftMailboxOAuth, testKiMailbox, updateCompany, updateKiMailbox } from '../api';
import { levelOf, currentText as sharingText } from '../datasharing';
import { clearStatus, el, maybe, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { t } from '../i18n';
import { cleanMailboxCallbackUrl, mailboxStatusBadge, mailboxTechnicalSummary, providerLabel, readMailboxCallbackBanner } from '../kimail';
import { safeExternalHttpsUrl } from '../links';
import { canInCompany, isTestCompany } from '../session';
import { type OrgContext } from './state';

export function createKiMailSharing(ctx: OrgContext) {
  // --- KI i Myntos -----------------------------------------------------------------
  //
  // Avkrysset betyr på (standard), umerket betyr av. API-kontrakten (`ki_enabled`)
  // lagres direkte som true/false på selskapet. Selskapets navn hentes direkte
  // fra selskapet lagringen går til.

  const kiToggle = el<HTMLInputElement>('#ki-toggle');
  const kiStatus = el<HTMLParagraphElement>('#ki-status');

  const isKiOn = (company: Company): boolean => company.ki_enabled !== false;

  function showKi(company: Company): void {
    const on = isKiOn(company);
    const may = ctx.mayAdmin();
    kiToggle.checked = on;
    kiToggle.disabled = !may;
    ctx.actions.setTilpasningSummary(
      'tilpasning-summary-ki',
      on ? t('På', 'On') : t('Av', 'Off'),
      on,
    );
    el('#ki-toggle-tekst').textContent = `Bruk KI i Myntos for ${company.name}`;
    el('#ki-om').textContent = on
      ? `KI er på for ${company.name}. Fjerner du avkrysningen, gjelder det hele programmet for dette ` +
        'selskapet: ingen dokumenter eller bilagsopplysninger sendes til Løynd, KI-chat, ' +
        'lesing av bilag og «Dyp KI-analyse» stopper (og det som er lest tidligere brukes ikke), ' +
        'og skjemaene fylles ut av programmets egen lesing av PDF-en. Innstillingen gjelder bare ' +
        'dette selskapet. Bytt selskap i toppen av siden for å endre et annet.'
      : `KI er av for ${company.name}. KI-chat, lesing av bilag og «Dyp KI-analyse» er stoppet, ` +
        'og det som eventuelt ble lest tidligere brukes ikke. Innstillingen gjelder bare dette ' +
        'selskapet. Bytt selskap i toppen av siden for å endre et annet.';
    show(el('#ki-les'), !may);
    const inviteAiLink = maybe('#ki-invite-ai-link');
    if (inviteAiLink !== null) show(inviteAiLink, canInCompany(company, 'ledger:read'));
    setStatus(
      kiStatus,
      on
        ? ''
        : 'KI er av. Bilag sendes ikke til Løynd, KI-chat og bilagslesing er slått av, og skjemaene fylles ut av vår egen lesing.',
      'ok',
    );
    void refreshKiMailboxes();
  }

  // --- Tilkoblet e-post for KI ----------------------------------------------------
  //
  // Bare eiere og administratorer (organization:manage) kan se, teste, pause,
  // koble til eller fjerne tilkoblede e-postbokser. Innstillingene gjelder kun
  // dette selskapet.

  const kiEpostStatus = el<HTMLParagraphElement>('#ki-epost-status');
  const kiEpostListe = el<HTMLUListElement>('#ki-epost-liste');
  const kiEpostTom = el<HTMLParagraphElement>('#ki-epost-tom');
  const kiEpostAntall = el<HTMLSpanElement>('#ki-epost-antall');
  const kiEpostLes = el<HTMLParagraphElement>('#ki-epost-les');
  const kiEpostUtilgjengelig = el<HTMLParagraphElement>('#ki-epost-utilgjengelig');
  const kiEpostKoble = el<HTMLDivElement>('#ki-epost-koble');
  const kiEpostSamtykke = el<HTMLInputElement>('#ki-epost-samtykke');
  const kiEpostMsNavn = el<HTMLInputElement>('#ki-epost-ms-navn');
  const kiEpostMsKnapp = el<HTMLButtonElement>('#ki-epost-ms-knapp');
  const kiEpostMsAv = el<HTMLParagraphElement>('#ki-epost-ms-av');
  const kiEpostImapForm = el<HTMLFormElement>('#ki-epost-imap-form');
  const kiEpostPresetSelect = el<HTMLSelectElement>('#ki-epost-preset');
  const kiEpostPresetNotat = el<HTMLParagraphElement>('#ki-epost-preset-notat');
  const kiEpostAdresse = el<HTMLInputElement>('#ki-epost-adresse');
  const kiEpostHost = el<HTMLInputElement>('#ki-epost-host');
  const kiEpostKryptering = el<HTMLSelectElement>('#ki-epost-kryptering');
  const kiEpostBrukernavn = el<HTMLInputElement>('#ki-epost-brukernavn');
  const kiEpostPassord = el<HTMLInputElement>('#ki-epost-passord');
  const kiEpostNavn = el<HTMLInputElement>('#ki-epost-navn');
  const kiEpostMappe = el<HTMLInputElement>('#ki-epost-mappe');
  const kiEpostImapLagre = el<HTMLButtonElement>('#ki-epost-imap-lagre');

  let kiMailState: KiMailboxesList | null = null;
  let kiMailPresets: KiImapPreset[] = [];
  let kiMailCallbackShown = false;

  function applyImapPreset(presetId: string): void {
    const preset = kiMailPresets.find((item) => item.id === presetId);
    if (!preset) return;
    if (preset.host) {
      kiEpostHost.value = preset.host;
    } else if (preset.id === 'custom') {
      kiEpostHost.value = '';
    }
    kiEpostKryptering.value = preset.use_ssl ? 'ssl' : 'starttls';
    kiEpostPresetNotat.textContent = preset.note;
  }

  function renderImapPresets(presets: KiImapPreset[]): void {
    kiMailPresets = presets;
    const prev = kiEpostPresetSelect.value;
    kiEpostPresetSelect.replaceChildren();
    for (const preset of presets) {
      const opt = document.createElement('option');
      opt.value = preset.id;
      opt.textContent = preset.name;
      kiEpostPresetSelect.appendChild(opt);
    }
    if (prev && presets.some((p) => p.id === prev)) {
      kiEpostPresetSelect.value = prev;
      const selected = presets.find((p) => p.id === prev);
      if (selected) kiEpostPresetNotat.textContent = selected.note;
    } else if (presets.length > 0) {
      kiEpostPresetSelect.value = presets[0].id;
      applyImapPreset(presets[0].id);
    }
  }

  function renderKiMailboxes(data: KiMailboxesList): void {
    kiMailState = data;
    const may = ctx.mayAdmin();
    show(kiEpostLes, !may);
    show(kiEpostUtilgjengelig, may && !data.encryption_available);

    const activeCount = data.mailboxes.filter((m) => m.enabled).length;
    kiEpostAntall.textContent = `${activeCount} av ${data.max_mailboxes} aktive`;
    show(kiEpostAntall, data.mailboxes.length > 0);

    kiEpostListe.replaceChildren();
    for (const mb of data.mailboxes) {
      kiEpostListe.appendChild(renderKiMailboxRow(mb));
    }
    show(kiEpostListe, data.mailboxes.length > 0);
    show(kiEpostTom, may && data.encryption_available && data.mailboxes.length === 0);

    const canAddMore = may && data.encryption_available && data.mailboxes.length < data.max_mailboxes;
    show(kiEpostKoble, canAddMore);
    kiEpostMsKnapp.disabled = !data.microsoft_configured;
    show(kiEpostMsAv, !data.microsoft_configured);
    renderImapPresets(data.imap_presets);
  }

  function renderKiMailboxRow(mb: KiMailbox): HTMLLIElement {
    const li = document.createElement('li');
    li.className = 'org-epost-rad';

    const info = document.createElement('div');
    info.className = 'org-epost-info';

    const titleRow = document.createElement('div');
    titleRow.className = 'org-epost-tittelrad';

    const title = document.createElement('strong');
    title.dataset.noTranslate = 'true';
    title.textContent = mb.label;

    const providerPill = document.createElement('span');
    providerPill.className = 'org-epost-merke';
    providerPill.textContent = providerLabel(mb.provider);

    const statusInfo = mailboxStatusBadge(mb);
    const statusPill = document.createElement('span');
    statusPill.className = 'org-epost-merke';
    statusPill.dataset.tone = statusInfo.tone;
    statusPill.textContent = statusInfo.text;

    titleRow.append(title, providerPill, statusPill);

    const addrLine = document.createElement('span');
    addrLine.className = 'org-epost-meta';
    addrLine.dataset.noTranslate = 'true';
    addrLine.textContent = mb.email_address;

    const techLine = document.createElement('span');
    techLine.className = 'org-epost-meta';
    techLine.dataset.noTranslate = 'true';
    techLine.textContent = mailboxTechnicalSummary(mb);

    info.append(titleRow, addrLine, techLine);

    if (mb.last_error) {
      const errLine = document.createElement('span');
      errLine.className = 'org-epost-feil';
      errLine.textContent = mb.last_error;
      info.append(errLine);
    }

    const actions = document.createElement('div');
    actions.className = 'org-epost-knapper';

    const testBtn = document.createElement('button');
    testBtn.type = 'button';
    testBtn.className = 'btn btn-ghost btn-small';
    testBtn.textContent = 'Test tilkobling';
    testBtn.addEventListener('click', () => {
      if (ctx.state.selskap === null) return;
      testBtn.disabled = true;
      testBtn.textContent = 'Tester …';
      clearStatus(kiEpostStatus);
      void testKiMailbox(ctx.bokene().id, mb.id)
        .then((res) => {
          const countPart =
            res.message_count !== null ? ` (${res.message_count} meldinger i ${res.folder ?? 'Innboks'})` : '';
          setStatus(kiEpostStatus, `${res.detail}${countPart}`, res.ok ? 'ok' : 'error');
          return refreshKiMailboxes();
        })
        .catch((error: unknown) => {
          setStatus(
            kiEpostStatus,
            error instanceof ApiError ? error.message : 'Klarte ikke å teste tilkoblingen.',
          );
        })
        .finally(() => {
          testBtn.disabled = false;
          testBtn.textContent = 'Test tilkobling';
        });
    });

    const toggleBtn = document.createElement('button');
    toggleBtn.type = 'button';
    toggleBtn.className = 'btn btn-ghost btn-small';
    toggleBtn.textContent = mb.enabled ? 'Pause' : 'Aktiver';
    toggleBtn.addEventListener('click', () => {
      if (ctx.state.selskap === null) return;
      toggleBtn.disabled = true;
      clearStatus(kiEpostStatus);
      void updateKiMailbox(ctx.bokene().id, mb.id, { enabled: !mb.enabled })
        .then(() => {
          setStatus(
            kiEpostStatus,
            mb.enabled ? 'Postboksen er satt på pause.' : 'Postboksen er aktivert for Myntos KI.',
            'ok',
          );
          return refreshKiMailboxes();
        })
        .catch((error: unknown) => {
          setStatus(
            kiEpostStatus,
            error instanceof ApiError ? error.message : 'Klarte ikke å oppdatere postboksen.',
          );
        })
        .finally(() => {
          toggleBtn.disabled = false;
        });
    });

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn btn-ghost btn-small';
    removeBtn.textContent = 'Koble fra';
    removeBtn.addEventListener('click', () => {
      if (ctx.state.selskap === null) return;
      if (
        !window.confirm(
          t(
            `Koble fra ${mb.email_address}? Lagrede påloggingsdata slettes umiddelbart fra Myntos.`,
            `Disconnect ${mb.email_address}? Stored login credentials will be deleted immediately from Myntos.`,
          ),
        )
      ) {
        return;
      }
      removeBtn.disabled = true;
      clearStatus(kiEpostStatus);
      void disconnectKiMailbox(ctx.bokene().id, mb.id)
        .then(() => {
          setStatus(kiEpostStatus, `${mb.email_address} er koblet fra.`, 'ok');
          return refreshKiMailboxes();
        })
        .catch((error: unknown) => {
          setStatus(
            kiEpostStatus,
            error instanceof ApiError ? error.message : 'Klarte ikke å koble fra postboksen.',
          );
        })
        .finally(() => {
          removeBtn.disabled = false;
        });
    });

    actions.append(testBtn, toggleBtn, removeBtn);
    li.append(info, actions);
    return li;
  }

  async function refreshKiMailboxes(): Promise<void> {
    if (ctx.state.selskap === null || !isKiAvailable() || isTestCompany(ctx.state.selskap)) return;
    if (!ctx.mayAdmin()) {
      show(kiEpostLes, true);
      show(kiEpostUtilgjengelig, false);
      show(kiEpostListe, false);
      show(kiEpostTom, false);
      show(kiEpostKoble, false);
      show(kiEpostAntall, false);
      return;
    }
    try {
      const data = await listKiMailboxes(ctx.bokene().id);
      renderKiMailboxes(data);
    } catch (error: unknown) {
      if (error instanceof ApiError && error.status === 403) {
        show(kiEpostLes, true);
        show(kiEpostKoble, false);
        return;
      }
      setStatus(
        kiEpostStatus,
        error instanceof ApiError
          ? error.message
          : 'Fikk ikke hentet tilkoblede e-postbokser.',
      );
    }
  }

  function reportKiMailCallback(): void {
    if (kiMailCallbackShown) return;
    const banner = readMailboxCallbackBanner(window.location.search);
    if (!banner) return;
    kiMailCallbackShown = true;
    setStatus(kiEpostStatus, banner.text, banner.tone);
    const cleaned = cleanMailboxCallbackUrl(window.location.href);
    window.history.replaceState(null, '', cleaned);
  }

  function wireKiMailboxes(): void {
    kiEpostPresetSelect.addEventListener('change', () => {
      applyImapPreset(kiEpostPresetSelect.value);
    });

    kiEpostMsKnapp.addEventListener('click', () => {
      if (ctx.state.selskap === null) return;
      if (!kiEpostSamtykke.checked) {
        setStatus(
          kiEpostStatus,
          'Kryss av for bekreftelsen over før du kobler til en e-postboks.',
        );
        return;
      }
      kiEpostMsKnapp.disabled = true;
      const oldLabel = kiEpostMsKnapp.textContent;
      kiEpostMsKnapp.textContent = 'Sender videre til Microsoft …';
      clearStatus(kiEpostStatus);
      void startMicrosoftMailboxOAuth(ctx.bokene().id, {
        label: kiEpostMsNavn.value.trim() || null,
        redirect_to: '/organisasjon/#ki-epost',
        privacy_acknowledged: true,
      })
        .then((res) => {
          const safeAuthorizeUrl = safeExternalHttpsUrl(res.authorize_url);
          if (safeAuthorizeUrl === null) {
            throw new Error('Ugyldig videresendingslenke fra serveren.');
          }
          window.location.assign(safeAuthorizeUrl);
        })
        .catch((error: unknown) => {
          setStatus(
            kiEpostStatus,
            error instanceof ApiError
              ? error.message
              : 'Klarte ikke å starte Microsoft-tilkoblingen.',
          );
          kiEpostMsKnapp.disabled = !(kiMailState?.microsoft_configured ?? false);
          kiEpostMsKnapp.textContent = oldLabel;
        });
    });

    kiEpostImapForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (ctx.state.selskap === null) return;
      if (!kiEpostSamtykke.checked) {
        setStatus(
          kiEpostStatus,
          'Kryss av for bekreftelsen over før du kobler til en e-postboks.',
        );
        return;
      }
      const emailAddress = kiEpostAdresse.value.trim();
      const imapHost = kiEpostHost.value.trim();
      const password = kiEpostPassord.value;
      if (emailAddress === '' || imapHost === '' || password.trim() === '') {
        setStatus(
          kiEpostStatus,
          'Fyll inn e-postadresse, IMAP-tjener og passord før du kobler til.',
        );
        if (emailAddress === '') kiEpostAdresse.focus();
        else if (imapHost === '') kiEpostHost.focus();
        else kiEpostPassord.focus();
        return;
      }
      const useSsl = kiEpostKryptering.value === 'ssl';
      const port = useSsl ? 993 : 143;
      kiEpostImapLagre.disabled = true;
      kiEpostImapLagre.textContent = 'Lagrer …';
      clearStatus(kiEpostStatus);
      void connectImapMailbox(ctx.bokene().id, {
        email_address: emailAddress,
        imap_host: imapHost,
        imap_port: port,
        imap_use_ssl: useSsl,
        imap_username: kiEpostBrukernavn.value.trim(),
        password,
        imap_folder: kiEpostMappe.value.trim() || 'INBOX',
        label: kiEpostNavn.value.trim() || null,
        enabled: true,
        privacy_acknowledged: true,
      })
        .then((created) => {
          kiEpostPassord.value = '';
          kiEpostAdresse.value = '';
          kiEpostBrukernavn.value = '';
          kiEpostNavn.value = '';
          setStatus(
            kiEpostStatus,
            `${created.email_address} er koblet til. Trykk «Test tilkobling» for å bekrefte påloggingen.`,
            'ok',
          );
          return refreshKiMailboxes();
        })
        .catch((error: unknown) => {
          setStatus(
            kiEpostStatus,
            error instanceof ApiError
              ? error.message
              : 'Klarte ikke å lagre IMAP-tilkoblingen.',
          );
        })
        .finally(() => {
          kiEpostImapLagre.disabled = false;
          kiEpostImapLagre.textContent = 'Koble til via IMAP';
        });
    });
  }

  function wireKi(): void {
    kiToggle.addEventListener('change', () => {
      if (ctx.state.selskap === null) return;
      const wanted = kiToggle.checked;
      kiToggle.disabled = true;
      clearStatus(kiStatus);
      void updateCompany(ctx.bokene().id, { ki_enabled: wanted })
        .then((saved) => {
          ctx.nyttSelskap(saved);
          showKi(saved);
        })
        .catch((error: unknown) => {
          kiToggle.checked = !wanted;
          setStatus(
            kiStatus,
            error instanceof ApiError && error.status === 403
              ? 'Bare eiere og administratorer kan slå KI av eller på.'
              : 'Fikk ikke lagret. Prøv igjen.',
          );
        })
        .finally(() => {
          kiToggle.disabled = !ctx.mayAdmin();
        });
    });
  }

  // --- Del data med Myntos ----------------------------------------------------------
  //
  // Valgene lages fra lib/datasharing.ts når siden bygges; her tegnes det
  // selskapet har valgt, og et nytt valg lagres. Ingenting lagres på et valg i
  // listen alene: «Lagre» er beslutningen, og for nivået som deler bilagene
  // slik de er, også avkrysningen over den.

  const delingStatus = el<HTMLParagraphElement>('#datadeling-status');
  const delingValg = el<HTMLSelectElement>('#datadeling-valg');
  const delingForstaar = el<HTMLInputElement>('#datadeling-forstaar');
  const delingLagre = el<HTMLButtonElement>('#datadeling-lagre');
  const delingTakk = el<HTMLSpanElement>('#datadeling-takk');
  let takkTimer: number | undefined;

  function valgtDeling(): DataSharingLevel {
    return levelOf(delingValg.value).value;
  }

  /** Tegn valget fra selskapets eget svar, slik det står nå. */
  function showDatadeling(company: Company): void {
    const current = levelOf(company.data_sharing);
    // Selskapet med navn, hentet fra selskapet lagringen går til, som på /ki/:
    // et valg om hva som forlater regnskapet skal ikke la noen lure på hvilket.
    el('#datadeling-na').textContent = sharingText(company.name, company.data_sharing);
    const may = ctx.mayAdmin();
    delingValg.value = current.value;
    delingValg.disabled = !may;
    delingForstaar.checked = false;
    show(el('#datadeling-les'), !may);
    show(el('#datadeling-knapper'), may);
    syncDatadeling();
  }

  /**
   * Advarselen, avkrysningen og knappen, ut fra hva som er valgt og hva som er lagret.
   *
   * Advarselen står når det øverste nivået er merket, lagret eller ikke, fordi
   * den sier hva som deles. Avkrysningen kreves bare på vei opp dit: den som
   * allerede har valgt det, skal ikke måtte si ja igjen for å la det stå.
   */
  function syncDatadeling(): void {
    const chosen = levelOf(valgtDeling());
    const saved = levelOf(ctx.state.selskap?.data_sharing);
    const opp = chosen.danger && !saved.danger;
    const om = el('#datadeling-om');
    om.textContent = chosen.summary;
    om.toggleAttribute('data-fare', chosen.danger);
    delingValg.toggleAttribute('data-fare', chosen.danger);
    show(el('#datadeling-fare'), chosen.danger);
    show(el('#datadeling-forstaar-rad'), opp);
    delingLagre.disabled =
      !ctx.mayAdmin() || chosen.value === saved.value || (opp && !delingForstaar.checked);
  }

  /**
   * «Takk :)» et øyeblikk, når noen velger å dele bilagene. Bare når en person
   * velger det i listen, aldri når siden tegner et valg som alt er lagret.
   * Velges det igjen før det har forsvunnet, starter det på nytt.
   */
  function takk(): void {
    window.clearTimeout(takkTimer);
    delingTakk.classList.remove('org-takk-vis');
    // Tving en ny layout, ellers starter ikke animasjonen på nytt.
    void delingTakk.offsetWidth;
    delingTakk.hidden = false;
    delingTakk.classList.add('org-takk-vis');
    takkTimer = window.setTimeout(() => {
      delingTakk.hidden = true;
      delingTakk.classList.remove('org-takk-vis');
    }, 1500);
  }

  function wireDatadeling(): void {
    delingValg.addEventListener('change', () => {
      clearStatus(delingStatus);
      syncDatadeling();
      if (levelOf(delingValg.value).danger) takk();
    });
    delingForstaar.addEventListener('change', syncDatadeling);
    delingLagre.addEventListener('click', () => {
      const chosen = valgtDeling();
      delingLagre.disabled = true;
      clearStatus(delingStatus);
      void setDataSharing(ctx.bokene().id, chosen)
        .then((saved) => {
          ctx.nyttSelskap(saved);
          showDatadeling(saved);
          setStatus(delingStatus, `Lagret. ${sharingText(saved.name, saved.data_sharing)}`, 'ok');
        })
        .catch((error: unknown) => {
          // Tilbake til det som er lagret. Et valg som blir stående på et nivå
          // serveren avviste, ville si at selskapet deler noe det ikke gjør.
          showDatadeling(ctx.bokene());
          setStatus(
            delingStatus,
            error instanceof ApiError && error.status === 403
              ? 'Bare eiere og administratorer kan endre hva selskapet deler.'
              : 'Fikk ikke lagret. Prøv igjen.',
          );
        });
    });
  }

  return {
    showKi,
    wireKi,
    reportKiMailCallback,
    wireKiMailboxes,
    showDatadeling,
    wireDatadeling,
  };
}
