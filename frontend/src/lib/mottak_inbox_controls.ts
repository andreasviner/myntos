/**
 * Inbox-level controls for Mottatt (`/innkommende/`):
 * - Direct receipt/invoice file upload (button + drag-and-drop)
 * - Copy `@myntos.no` inbox address
 * - Collapsible email security, allowlist, automatic KI reading, and 24-hour
 *   bulk import mode settings
 */

import {
  ApiError,
  getIncomingMail,
  setInboundBulkImportMode,
  updateInboundEmailSettings,
  uploadMottakFiles,
  type Company,
  type InboundEmailSettings,
  type IncomingMailDetail,
  type IncomingMailSummary,
  type KiLevel,
  type PeppolStanding,
  type SenderPolicy,
} from './api';
import { refreshFailedNotice, refreshSafely } from './async_guards';
import { clearStatus, el, setStatus, show } from './dom';
import { activateCompanyEhf, startConfirmAndActivateEhf } from './ehf-setup';
import { isoDate, orgnummer } from './format';
import { t, translateText } from './i18n';
import {
  formatByteSize,
  isBulkImportActive,
  senderPolicyLabel,
  trustBadge,
  type UnifiedInboxItem,
} from './mottak';
import { formatMoney } from './mottak_render';
import {
  incomingStatusLabel,
  setupOutcomeSentence,
  type EhfSetupMode,
  type ExternalReceivingState,
} from './peppol';
import { setActiveCompany } from './session';

export interface MottakInboxControlsDeps {
  mailSettingsStatus: HTMLParagraphElement;
  getCompany: () => Company;
  getEmailSettings: () => InboundEmailSettings | null;
  setEmailSettings: (next: InboundEmailSettings) => void;
  getDraftAllowlist: () => string[];
  setDraftAllowlist: (next: string[]) => void;
  drawAllowlistChips: () => void;
  drawChannelCards: () => void;
  refreshList: (append?: boolean) => Promise<void>;
  getSelectedMail: () => IncomingMailDetail | null;
  drawMailDetail: (doc: IncomingMailDetail) => void;
}

/** Wire the Mottatt inbox direct-upload bar and collapsible email settings panel. */
export function wireMottakInboxControls(deps: MottakInboxControlsDeps): void {
  const uploadBar = el('#mottak-upload-bar');
  const uploadInput = el<HTMLInputElement>('#mottak-upload-input');
  const uploadBtn = el<HTMLButtonElement>('#mottak-upload-btn');
  const uploadStatus = el<HTMLParagraphElement>('#mottak-upload-status');

  let uploadInFlight = false;

  const runDirectUpload = async (fileList: FileList | File[]): Promise<void> => {
    if (uploadInFlight) return;
    const files = Array.from(fileList);
    if (files.length === 0) return;
    if (files.length > 10) {
      setStatus(
        uploadStatus,
        t(
          'Du kan laste opp høyst 10 filer samtidig.',
          'You can upload at most 10 files at a time.',
        ),
      );
      return;
    }
    uploadInFlight = true;
    uploadBtn.disabled = true;
    setStatus(
      uploadStatus,
      files.length === 1
        ? t('Laster opp 1 fil …', 'Uploading 1 file …')
        : t(`Laster opp ${files.length} filer …`, `Uploading ${files.length} files …`),
      'ok',
    );
    let uploaded: IncomingMailSummary[];
    try {
      uploaded = await uploadMottakFiles(deps.getCompany().id, files);
      uploadInput.value = '';
    } catch (error: unknown) {
      uploadInFlight = false;
      uploadBtn.disabled = false;
      setStatus(
        uploadStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Fikk ikke lastet opp filene. Kontroller at filene er PDF eller bilde (maks 25 MB per fil).',
              'Could not upload the files. Check that the files are PDF or images (max 25 MB per file).',
            ),
      );
      return;
    }
    uploadInFlight = false;
    uploadBtn.disabled = false;
    setStatus(
      uploadStatus,
      uploaded.length === 1
        ? t(
            'Lastet opp 1 bilag til Innboks. Det er klart for bankavstemming eller bokføring.',
            'Uploaded 1 document to Inbox. It is ready for bank reconciliation or booking.',
          )
        : t(
            `Lastet opp ${uploaded.length} bilag til Innboks. De er klare for bankavstemming eller bokføring.`,
            `Uploaded ${uploaded.length} documents to Inbox. They are ready for bank reconciliation or booking.`,
          ),
      'ok',
    );
    await deps.refreshList(false).catch(() => undefined);
  };

  uploadBtn.addEventListener('click', () => {
    uploadInput.click();
  });
  uploadInput.addEventListener('change', () => {
    if (uploadInput.files && uploadInput.files.length > 0) {
      void runDirectUpload(uploadInput.files);
    }
  });

  let uploadDragDepth = 0;
  uploadBar.addEventListener('dragenter', (event) => {
    event.preventDefault();
    uploadDragDepth += 1;
    uploadBar.dataset.dragging = 'true';
  });
  uploadBar.addEventListener('dragover', (event) => {
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
  });
  uploadBar.addEventListener('dragleave', () => {
    uploadDragDepth = Math.max(0, uploadDragDepth - 1);
    if (uploadDragDepth === 0) delete uploadBar.dataset.dragging;
  });
  uploadBar.addEventListener('drop', (event) => {
    event.preventDefault();
    uploadDragDepth = 0;
    delete uploadBar.dataset.dragging;
    const dropped = event.dataTransfer?.files;
    if (dropped && dropped.length > 0) {
      void runDirectUpload(dropped);
    }
  });

  // Copy @myntos.no address
  const copyBtn = el<HTMLButtonElement>('#copy-address-btn');
  copyBtn.addEventListener('click', () => {
    const addr = deps.getEmailSettings()?.address;
    if (!addr || !navigator.clipboard?.writeText) return;
    void navigator.clipboard
      .writeText(addr)
      .then(() => {
        copyBtn.textContent = t('Kopiert!', 'Copied!');
        window.setTimeout(() => {
          copyBtn.textContent = t('Kopier', 'Copy');
        }, 1800);
      })
      .catch(() => {
        setStatus(
          deps.mailSettingsStatus,
          t(
            'Kunne ikke kopiere automatisk. Marker adressen og kopier den manuelt.',
            'Could not copy automatically. Select the address and copy it manually.',
          ),
        );
      });
  });

  // Collapsible email security settings
  const toggleBtn = el<HTMLButtonElement>('#mail-settings-toggle');
  const settingsPanel = el<HTMLFormElement>('#mail-settings-panel');
  toggleBtn.addEventListener('click', () => {
    const open = settingsPanel.hidden;
    show(settingsPanel, open);
    toggleBtn.setAttribute('aria-expanded', String(open));
  });

  const allowlistInput = el<HTMLInputElement>('#allowlist-input');
  const addAllowlistEntry = (): void => {
    const value = allowlistInput.value.trim().toLowerCase();
    if (!value) return;
    const list = deps.getDraftAllowlist();
    if (!list.includes(value)) {
      deps.setDraftAllowlist([...list, value]);
      deps.drawAllowlistChips();
    }
    allowlistInput.value = '';
  };
  el<HTMLButtonElement>('#allowlist-add-btn').addEventListener('click', addAllowlistEntry);
  allowlistInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      addAllowlistEntry();
    }
  });

  el<HTMLInputElement>('#mail-auto-ki-enabled').addEventListener('change', () => {
    const checked = el<HTMLInputElement>('#mail-auto-ki-enabled').checked;
    show(el('#mail-auto-ki-level-wrap'), checked);
    el<HTMLSelectElement>('#mail-auto-ki-level').disabled =
      !checked || !deps.getCompany().ki_enabled;
  });

  const saveSettingsBtn = el<HTMLButtonElement>('#mail-settings-save');
  let savingSettings = false;
  settingsPanel.addEventListener('submit', (event) => {
    event.preventDefault();
    if (savingSettings) return;
    addAllowlistEntry();
    savingSettings = true;
    saveSettingsBtn.disabled = true;
    clearStatus(deps.mailSettingsStatus);
    const checkedPolicy = document.querySelector<HTMLInputElement>(
      'input[name="sender-policy"]:checked',
    )?.value as SenderPolicy | undefined;
    void updateInboundEmailSettings(deps.getCompany().id, {
      enabled: el<HTMLInputElement>('#mail-enabled').checked,
      sender_policy: checkedPolicy ?? 'alle_med_varsel',
      allowed_senders: deps.getDraftAllowlist(),
      auto_analyze_enabled: el<HTMLInputElement>('#mail-auto-ki-enabled').checked,
      auto_analyze_level: el<HTMLSelectElement>('#mail-auto-ki-level').value as KiLevel,
    })
      .then(async (updated) => {
        deps.setEmailSettings(updated);
        deps.drawChannelCards();
        const savedMsg = t(
          `Lagret (${senderPolicyLabel(updated.sender_policy)}).`,
          `Saved (${translateText(senderPolicyLabel(updated.sender_policy))}).`,
        );
        const ok = await refreshSafely(async () => {
          await deps.refreshList();
          const selectedMail = deps.getSelectedMail();
          if (selectedMail !== null) {
            const targetId = selectedMail.id;
            const refreshed = await getIncomingMail(deps.getCompany().id, targetId);
            if (deps.getSelectedMail()?.id === targetId) {
              deps.drawMailDetail(refreshed);
            }
          }
        });
        setStatus(deps.mailSettingsStatus, ok ? savedMsg : refreshFailedNotice(savedMsg), 'ok');
      })
      .catch((error: unknown) => {
        setStatus(
          deps.mailSettingsStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke lagret innstillingene.', 'Could not save the settings.'),
        );
      })
      .finally(() => {
        savingSettings = false;
        saveSettingsBtn.disabled = false;
      });
  });

  const bulkImportToggleBtn = el<HTMLButtonElement>('#bulk-import-toggle-btn');
  bulkImportToggleBtn.addEventListener('click', () => {
    const currentSettings = deps.getEmailSettings();
    if (currentSettings === null) return;
    const enable = !isBulkImportActive(currentSettings.bulk_import_until);
    bulkImportToggleBtn.disabled = true;
    clearStatus(deps.mailSettingsStatus);
    void setInboundBulkImportMode(deps.getCompany().id, { enabled: enable, hours: 24 })
      .then((res) => {
        deps.setEmailSettings(res.settings);
        deps.drawChannelCards();
        setStatus(
          deps.mailSettingsStatus,
          res.enabled
            ? t(
                'Midlertidig masseimport er slått på i 24 timer (uten timegrense for e-postmottak).',
                'Temporary bulk import is enabled for 24 hours (no hourly limit for email intake).',
              )
            : t(
                'Midlertidig masseimport er slått av. Standard timegrense gjelder igjen.',
                'Temporary bulk import is turned off. The standard hourly limit applies again.',
              ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          deps.mailSettingsStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke oppdatert masseimport.', 'Could not update bulk import mode.'),
        );
      })
      .finally(() => {
        bulkImportToggleBtn.disabled = false;
      });
  });
}

/** Render unified EHF + email/upload rows into `#incoming-rows`. */
export function renderInboxTableRows(options: {
  rowsBody: HTMLTableSectionElement;
  visible: readonly UnifiedInboxItem[];
  selectedKey: string | null;
  formatSpamCountdown: (spamExpiresAt: string | null | undefined) => string;
  onOpenItem: (item: UnifiedInboxItem) => void;
}): void {
  const { rowsBody, visible, selectedKey, formatSpamCountdown, onOpenItem } = options;
  rowsBody.replaceChildren();

  for (const item of visible) {
    const tr = document.createElement('tr');
    tr.dataset.key = item.key;
    tr.dataset.selected = String(selectedKey === item.key);
    tr.tabIndex = 0;
    const openItem = () => onOpenItem(item);
    tr.addEventListener('click', openItem);
    tr.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        openItem();
      }
    });

    const sourceCell = document.createElement('td');
    sourceCell.className = 'col-nowrap';
    const sourceBadge = document.createElement('span');
    sourceBadge.className = 'badge source-badge';
    if (item.source === 'ehf') {
      sourceBadge.dataset.source = 'ehf';
      sourceBadge.textContent = 'EHF';
    } else if (item.mail.source_kind === 'opplasting') {
      sourceBadge.dataset.source = 'opplasting';
      sourceBadge.textContent = t('Opplastet', 'Uploaded');
    } else {
      sourceBadge.dataset.source = 'epost';
      sourceBadge.textContent = t('E-post', 'Email');
    }
    sourceCell.append(sourceBadge);

    const dateCell = document.createElement('td');
    dateCell.className = 'col-nowrap';
    const mainCell = document.createElement('td');
    const senderCell = document.createElement('td');
    senderCell.className = 'sender-cell';
    const amountCell = document.createElement('td');
    amountCell.className = 'num';
    const statusCell = document.createElement('td');
    statusCell.className = 'col-nowrap';
    const statusWrap = document.createElement('div');
    statusWrap.className = 'status-cell';
    const statusBadge = document.createElement('span');
    statusBadge.className = 'badge';

    if (item.source === 'ehf') {
      const ehf = item.ehf;
      dateCell.textContent = ehf.issue_date
        ? isoDate(ehf.issue_date)
        : isoDate(ehf.received_at.slice(0, 10));
      mainCell.textContent = t(
        `${ehf.seller_name} · nr. ${ehf.invoice_number}`,
        `${ehf.seller_name} · no. ${ehf.invoice_number}`,
      );

      const senderLine = document.createElement('span');
      senderLine.className = 'sender-line muted';
      senderLine.textContent = ehf.seller_orgnr
        ? t(`Org.nr. ${orgnummer(ehf.seller_orgnr)}`, `Org. no. ${orgnummer(ehf.seller_orgnr)}`)
        : ehf.seller_peppol_id;
      senderCell.append(senderLine);

      amountCell.textContent = formatMoney(ehf.gross_amount, ehf.currency);
      statusBadge.dataset.status = ehf.status;
      statusBadge.textContent = translateText(incomingStatusLabel(ehf.status));
      statusWrap.append(statusBadge);
    } else {
      const mail = item.mail;
      dateCell.textContent = isoDate(mail.hint_date ?? mail.received_at.slice(0, 10));
      const baseTitle = mail.subject || mail.filename;
      const titleLine = document.createElement('span');
      titleLine.className = 'main-title-line';
      titleLine.textContent =
        mail.hint_vendor && !baseTitle.toLowerCase().includes(mail.hint_vendor.toLowerCase())
          ? `${mail.hint_vendor} · ${baseTitle}`
          : baseTitle;
      mainCell.append(titleLine);
      if (mail.rendered_from_body) {
        const bodyNote = document.createElement('span');
        bodyNote.className = 'mail-row-body-note';
        bodyNote.textContent = t('Konvertert fra e-posttekst', 'Converted from email body');
        mainCell.append(bodyNote);
      }

      const senderLine = document.createElement('span');
      senderLine.className = 'sender-line';
      senderLine.textContent =
        mail.source_kind === 'opplasting'
          ? mail.sender_name || mail.sender_email
          : mail.sender_email;
      const trust = trustBadge(mail.sender_trust);
      const tBadge = document.createElement('span');
      tBadge.className = 'badge';
      tBadge.dataset.tone = trust.tone;
      tBadge.textContent = translateText(trust.shortLabel);
      senderCell.append(senderLine, tBadge);

      amountCell.textContent = mail.hint_gross_amount
        ? formatMoney(mail.hint_gross_amount, 'NOK')
        : formatByteSize(mail.byte_size);
      statusBadge.dataset.status = mail.status;
      statusBadge.textContent = translateText(incomingStatusLabel(mail.status));
      statusWrap.append(statusBadge);
      if (mail.possible_duplicate_reason && mail.status !== 'avvist') {
        const dupBadge = document.createElement('span');
        dupBadge.className = 'badge';
        dupBadge.dataset.tone = 'warn';
        dupBadge.textContent = t('Mulig duplikat', 'Possible duplicate');
        statusWrap.append(dupBadge);
      }
      if (mail.status === 'spam') {
        const expiryNote = document.createElement('span');
        expiryNote.className = 'spam-expiry-note';
        expiryNote.textContent = formatSpamCountdown(mail.spam_expires_at);
        statusWrap.append(expiryNote);
      }
    }

    statusCell.append(statusWrap);
    tr.append(sourceCell, dateCell, mainCell, senderCell, amountCell, statusCell);
    rowsBody.append(tr);
  }
}

/** Wire the inline EHF receiving / send-only activation card on `/innkommende/`. */
export function wireEhfReceivingActivation(deps: {
  pageStatus: HTMLParagraphElement;
  getCompany: () => Company;
  setCompany: (company: Company) => void;
  getPeppolStanding: () => PeppolStanding | null;
  setPeppolStanding: (standing: PeppolStanding) => void;
  setExternalReceiving: (state: ExternalReceivingState) => void;
  drawChannelCards: () => void;
}): void {
  const ehfReceivingEnableBtn = el<HTMLButtonElement>('#ehf-receiving-enable');
  const ehfReceivingSendOnlyBtn = el<HTMLButtonElement>('#ehf-receiving-send-only');
  const ehfReceivingStatus = el<HTMLParagraphElement>('#ehf-receiving-status');
  const ehfReceivingAddress = el<HTMLAnchorElement>('#ehf-receiving-address');

  let activating = false;
  const setButtonsDisabled = (disabled: boolean): void => {
    ehfReceivingEnableBtn.disabled = disabled;
    ehfReceivingSendOnlyBtn.disabled = disabled;
  };

  const runReceivingActivation = (mode: EhfSetupMode): void => {
    if (activating) return;
    const company = deps.getCompany();
    const standing = deps.getPeppolStanding();
    const needsConfirm = standing?.company_confirmed !== true;
    activating = true;
    let redirecting = false;
    setButtonsDisabled(true);
    show(ehfReceivingAddress, false);
    setStatus(
      ehfReceivingStatus,
      needsConfirm
        ? t(
            'Bekrefter selskapet i Altinn og aktiverer e-faktura …',
            'Confirming company in Altinn and enabling e-invoicing …',
          )
        : t('Aktiverer e-faktura …', 'Enabling e-invoicing …'),
      'ok',
    );
    const execute = async (): Promise<void> => {
      const fallbackToSendOnly = mode === 'send_and_receive' && standing?.can_send !== true;
      if (needsConfirm) {
        const result = await startConfirmAndActivateEhf(company, mode, '/innkommende/', {
          fallbackToSendOnly,
          onCompanyConfirmed: (saved) => {
            deps.setCompany(saved);
            setActiveCompany(saved);
            const cur = deps.getPeppolStanding();
            if (cur !== null) {
              deps.setPeppolStanding({ ...cur, company_confirmed: true });
            }
          },
        });
        if (result.status === 'redirecting') {
          redirecting = true;
          return;
        }
        if (result.status === 'cancelled') {
          setStatus(
            ehfReceivingStatus,
            t(
              'Eierskapet ble ikke bekreftet. Du kan prøve igjen eller bekrefte under «Innstillinger for selskapet».',
              'Ownership was not confirmed. You can try again or confirm under "Company settings".',
            ),
          );
          return;
        }
        const activation = result.activation!;
        deps.setPeppolStanding(activation.standing);
        if (activation.receivingConflictFallback) deps.setExternalReceiving('taken');
        deps.drawChannelCards();
        setStatus(
          deps.pageStatus,
          translateText(
            setupOutcomeSentence({
              canReceive: activation.standing.can_receive,
              receivingConflictFallback: activation.receivingConflictFallback,
              confirmedNow: true,
            }),
          ),
          'ok',
        );
        return;
      }
      const activation = await activateCompanyEhf(company.id, mode, { fallbackToSendOnly });
      deps.setPeppolStanding(activation.standing);
      if (activation.receivingConflictFallback) deps.setExternalReceiving('taken');
      deps.drawChannelCards();
      setStatus(
        deps.pageStatus,
        translateText(
          setupOutcomeSentence({
            canReceive: activation.standing.can_receive,
            receivingConflictFallback: activation.receivingConflictFallback,
            confirmedNow: false,
          }),
        ),
        'ok',
      );
    };
    void execute()
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.code === 'company_address_missing') {
          show(ehfReceivingAddress, true);
        }
        deps.drawChannelCards();
        setStatus(
          ehfReceivingStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Fikk ikke aktivert mottak av e-faktura akkurat nå. Prøv igjen.',
                'Could not enable e-invoice receiving right now. Please try again.',
              ),
        );
      })
      .finally(() => {
        if (!redirecting) {
          activating = false;
          setButtonsDisabled(false);
        }
      });
  };

  ehfReceivingEnableBtn.addEventListener('click', () => {
    runReceivingActivation('send_and_receive');
  });
  ehfReceivingSendOnlyBtn.addEventListener('click', () => {
    runReceivingActivation('send_only');
  });
}
