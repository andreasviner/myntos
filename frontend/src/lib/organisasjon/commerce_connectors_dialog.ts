/**
 * Setup, edit, and one-time webhook secret modal controller (`#commerce-dialog`)
 * for third-party webshop, payment, and POS connectors on `/organisasjon/#tilkoblinger`.
 */

import {
  ApiError,
  type CatalogField,
  type CatalogProvider,
  type CommerceConnection,
  type Company,
  createCommerceConnection,
  deleteCommerceConnection,
  rotateCommerceWebhookSecret,
  startCommerceOAuth,
  testCommerceConnection,
  updateCommerceConnection,
} from '../api';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { createCategoryIcon, webhookSamplePayloadJson } from '../koblinger';
import { safeExternalHttpsUrl } from '../links';
import { type OrgContext } from './state';

export interface CommerceDialogDeps {
  ctx: OrgContext;
  statusEl: HTMLParagraphElement;
  reload: (company: Company, force?: boolean) => Promise<void>;
}

/**
 * Capability check for webhook-only custom connectors (e.g. generic signed JSON
 * receivers) without testing any provider's slug name.
 */
export function isWebhookOnlyProvider(
  prov: Pick<CatalogProvider, 'category' | 'auth_modes'>,
): boolean {
  return (
    prov.category === 'webhook' ||
    (prov.auth_modes.includes('webhook') &&
      !prov.auth_modes.includes('api_key') &&
      !prov.auth_modes.includes('oauth2'))
  );
}

export function createCommerceConnectorDialog(deps: CommerceDialogDeps) {
  const { ctx, statusEl, reload } = deps;

  const dialog = el<HTMLDialogElement>('#commerce-dialog');
  const dialogMono = el<HTMLSpanElement>('#commerce-dialog-mono');
  const dialogTitle = el<HTMLHeadingElement>('#commerce-dialog-title');
  const dialogDesc = el<HTMLParagraphElement>('#commerce-dialog-desc');
  const dialogStatus = el<HTMLParagraphElement>('#commerce-dialog-status');
  const dialogClose = el<HTMLButtonElement>('#commerce-dialog-close');
  const dialogForm = el<HTMLFormElement>('#commerce-dialog-form');
  const dialogSteps = el<HTMLDetailsElement>('#commerce-dialog-steps');
  const dialogStepsList = el<HTMLOListElement>('#commerce-dialog-steps-list');
  const oauthBox = el<HTMLDivElement>('#commerce-oauth-box');
  const oauthBtn = el<HTMLButtonElement>('#commerce-oauth-btn');
  const nameInput = el<HTMLInputElement>('#commerce-field-name');
  const dynamicFieldsWrap = el<HTMLDivElement>('#commerce-dynamic-fields');
  const webhookSection = el<HTMLDivElement>('#commerce-webhook-section');
  const webhookExisting = el<HTMLDivElement>('#commerce-webhook-existing');
  const existingUrlInput = el<HTMLInputElement>('#commerce-existing-url');
  const copyExistingUrlBtn = el<HTMLButtonElement>('#commerce-copy-existing-url');
  const webhookPrefixHint = el<HTMLParagraphElement>('#commerce-webhook-prefix-hint');
  const rotateSecretBtn = el<HTMLButtonElement>('#commerce-rotate-secret');
  const webhookCustomWrap = el<HTMLLabelElement>('#commerce-webhook-custom-wrap');
  const webhookSecretInput = el<HTMLInputElement>('#commerce-webhook-secret-input');
  const defaultTaxSelect = el<HTMLSelectElement>('#commerce-default-tax');
  const payoutModeSelect = el<HTMLSelectElement>('#commerce-payout-mode');
  const intervalWrap = el<HTMLLabelElement>('#commerce-interval-wrap');
  const intervalSelect = el<HTMLSelectElement>('#commerce-sync-interval');
  const autoPostCheck = el<HTMLInputElement>('#commerce-auto-post');
  const verifyWrap = el<HTMLLabelElement>('#commerce-verify-wrap');
  const verifyCheck = el<HTMLInputElement>('#commerce-verify-on-create');
  const editTools = el<HTMLDivElement>('#commerce-edit-tools');
  const testBtn = el<HTMLButtonElement>('#commerce-test-btn');
  const pauseBtn = el<HTMLButtonElement>('#commerce-toggle-pause');
  const deleteOpenBtn = el<HTMLButtonElement>('#commerce-delete-open');
  const deleteConfirmBox = el<HTMLDivElement>('#commerce-delete-confirm');
  const deleteSubmitBtn = el<HTMLButtonElement>('#commerce-delete-submit');
  const deleteCancelBtn = el<HTMLButtonElement>('#commerce-delete-cancel');
  const dialogCancelBtn = el<HTMLButtonElement>('#commerce-dialog-cancel');
  const dialogSaveBtn = el<HTMLButtonElement>('#commerce-dialog-save');

  const secretView = el<HTMLDivElement>('#commerce-dialog-secret-view');
  const secretUrlInput = el<HTMLInputElement>('#commerce-secret-url');
  const secretValInput = el<HTMLInputElement>('#commerce-secret-val');
  const copyUrlBtn = el<HTMLButtonElement>('#commerce-copy-url');
  const copySecretBtn = el<HTMLButtonElement>('#commerce-copy-secret');
  const sampleDetails = el<HTMLDetailsElement>('#commerce-sample-details');
  const samplePre = el<HTMLPreElement>('#commerce-sample-json');
  const secretDoneBtn = el<HTMLButtonElement>('#commerce-secret-done');

  let editingProvider: CatalogProvider | null = null;
  let editingConnection: CommerceConnection | null = null;
  let dialogSessionSeq = 0;

  async function copyText(
    value: string,
    btn: HTMLButtonElement,
    resetLabel: () => string,
    fallbackInput?: HTMLInputElement,
  ): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      btn.textContent = t('Kopiert', 'Copied');
      const prevTimer = Number(btn.dataset.copyTimer || 0);
      if (prevTimer) window.clearTimeout(prevTimer);
      btn.dataset.copyTimer = String(
        window.setTimeout(() => {
          btn.textContent = resetLabel();
          delete btn.dataset.copyTimer;
        }, 1600),
      );
    } catch {
      fallbackInput?.select();
    }
  }

  function buildDynamicInput(
    spec: CatalogField,
    section: 'config' | 'cred',
    existingValue: string,
    isEdit: boolean,
  ): HTMLLabelElement {
    const label = document.createElement('label');
    label.className =
      spec.kind === 'url' || spec.key.includes('key') || spec.key.includes('token')
        ? 'field field-wide'
        : 'field';

    const span = document.createElement('span');
    span.textContent = spec.label;
    label.append(span);

    if (spec.kind === 'select') {
      const select = document.createElement('select');
      select.dataset.dynSection = section;
      select.dataset.dynKey = spec.key;
      for (const opt of spec.options) {
        const o = document.createElement('option');
        o.value = opt.value;
        o.textContent = opt.label;
        select.append(o);
      }
      select.value = existingValue || spec.default || spec.options[0]?.value || '';
      label.append(select);
    } else {
      const input = document.createElement('input');
      input.type = spec.kind === 'secret' ? 'password' : spec.kind === 'url' ? 'url' : 'text';
      input.dataset.dynSection = section;
      input.dataset.dynKey = spec.key;
      input.autocomplete = spec.kind === 'secret' ? 'new-password' : 'off';
      input.spellcheck = false;
      input.placeholder =
        isEdit && section === 'cred'
          ? t('La stå tomt for å beholde lagret nøkkel', 'Leave empty to keep stored key')
          : spec.placeholder;
      if (section === 'config' && existingValue) {
        input.value = existingValue;
      }
      if (spec.required && !(isEdit && section === 'cred')) {
        input.required = true;
      }
      label.append(input);
    }

    if (spec.help) {
      const hint = document.createElement('span');
      hint.className = 'field-hint';
      hint.textContent = spec.help;
      label.append(hint);
    }
    return label;
  }

  function open(prov: CatalogProvider, conn: CommerceConnection | null): void {
    if (!ctx.mayAdmin() || ctx.state.selskap === null || dialog.open) return;
    dialogSessionSeq += 1;
    scrubDialogSecrets();
    editingProvider = prov;
    editingConnection = conn;
    const isEdit = conn !== null;

    dialogSaveBtn.disabled = false;
    oauthBtn.disabled = false;
    testBtn.disabled = false;
    rotateSecretBtn.disabled = false;
    pauseBtn.disabled = false;
    deleteSubmitBtn.disabled = false;

    clearStatus(dialogStatus);
    show(secretView, false);
    show(dialogForm, true);
    show(deleteConfirmBox, false);
    existingUrlInput.value = '';
    webhookPrefixHint.textContent = '';

    dialogMono.replaceChildren(createCategoryIcon(prov.category));
    dialogMono.dataset.cat = prov.category;
    dialogTitle.textContent = isEdit
      ? `${t('Innstillinger for', 'Settings for')} ${conn.display_name}`
      : `${t('Koble til', 'Connect')} ${prov.name}`;
    dialogDesc.textContent = prov.description;

    dialogStepsList.replaceChildren();
    for (const step of prov.setup_steps) {
      const li = document.createElement('li');
      li.textContent = step;
      dialogStepsList.append(li);
    }
    show(dialogSteps, prov.setup_steps.length > 0);
    dialogSteps.open = !isEdit;

    show(oauthBox, !isEdit && prov.oauth_available);
    nameInput.value = conn ? conn.display_name : prov.name;

    dynamicFieldsWrap.replaceChildren();
    for (const spec of prov.config_fields) {
      const rawVal = conn?.config?.[spec.key];
      const strVal = rawVal !== undefined && rawVal !== null ? String(rawVal) : '';
      dynamicFieldsWrap.append(buildDynamicInput(spec, 'config', strVal, isEdit));
    }
    for (const spec of prov.credential_fields) {
      dynamicFieldsWrap.append(buildDynamicInput(spec, 'cred', '', isEdit));
    }
    show(
      dynamicFieldsWrap,
      prov.config_fields.length > 0 || prov.credential_fields.length > 0,
    );

    show(webhookSection, prov.supports_webhooks);
    show(webhookExisting, isEdit && Boolean(conn?.webhook_url));
    if (conn?.webhook_url) {
      existingUrlInput.value = conn.webhook_url;
      const prefix = conn.webhook_secret_prefix
        ? conn.webhook_secret_prefix.endsWith('…')
          ? conn.webhook_secret_prefix
          : `${conn.webhook_secret_prefix}…`
        : '';
      webhookPrefixHint.textContent = prefix
        ? `${t('Aktiv signeringshemmelighet starter med:', 'Active signing secret prefix:')} ${prefix}`
        : '';
    }
    webhookSecretInput.value = '';
    show(webhookCustomWrap, !isWebhookOnlyProvider(prov));

    const cfg = conn?.config ?? {};
    defaultTaxSelect.value = typeof cfg.default_tax_code === 'string' ? cfg.default_tax_code : '';
    const defaultClearing =
      cfg.use_clearing_account !== undefined
        ? Boolean(cfg.use_clearing_account)
        : prov.default_event_kind === 'daily_sales';
    payoutModeSelect.value = defaultClearing ? 'clearing' : 'bank';

    show(intervalWrap, prov.supports_polling);
    intervalSelect.value = String(conn ? conn.sync_interval_minutes : 360);
    autoPostCheck.checked = Boolean(conn?.auto_post);

    const hasApiKeyVerify = !isEdit && prov.auth_modes.includes('api_key');
    show(verifyWrap, hasApiKeyVerify);
    verifyCheck.checked = hasApiKeyVerify;

    show(editTools, isEdit);
    if (conn) {
      pauseBtn.textContent =
        conn.status === 'paused' ? t('Aktiver', 'Resume') : t('Pause', 'Pause');
    }
    dialogSaveBtn.textContent = isEdit
      ? t('Lagre endringer', 'Save changes')
      : t('Koble til', 'Connect');

    dialog.showModal();
  }

  function scrubFormCredentials(): void {
    webhookSecretInput.value = '';
    for (const input of dynamicFieldsWrap.querySelectorAll<HTMLInputElement>(
      '[data-dyn-section="cred"]',
    )) {
      input.value = '';
    }
  }

  function showOneTimeSecretView(url: string, secret: string, isGeneric: boolean): void {
    scrubFormCredentials();
    show(dialogForm, false);
    show(secretView, true);
    secretUrlInput.value = url;
    secretValInput.value = secret;
    show(sampleDetails, isGeneric);
    if (isGeneric) {
      samplePre.textContent = webhookSamplePayloadJson();
      sampleDetails.open = true;
    }
  }

  function collectFormFields(): {
    credentials: Record<string, string>;
    config: Record<string, unknown>;
  } {
    const credentials: Record<string, string> = {};
    const config: Record<string, unknown> = {};
    for (const control of dynamicFieldsWrap.querySelectorAll<HTMLInputElement | HTMLSelectElement>(
      '[data-dyn-key]',
    )) {
      const section = control.dataset.dynSection;
      const key = control.dataset.dynKey;
      if (!key) continue;
      const val = control.value.trim();
      if (section === 'cred') {
        if (val) credentials[key] = val;
      } else {
        config[key] = val;
      }
    }
    config.default_tax_code = defaultTaxSelect.value || null;
    const useClearing = payoutModeSelect.value === 'clearing';
    config.use_clearing_account = useClearing;
    const existingPayout =
      typeof editingConnection?.config?.default_payout_account === 'string'
        ? editingConnection.config.default_payout_account.trim()
        : '';
    const keepCustomBank =
      !useClearing && existingPayout !== '' && existingPayout !== '1580';
    config.default_payout_account = useClearing
      ? '1580'
      : keepCustomBank
        ? existingPayout
        : '1920';
    return { credentials, config };
  }

  async function handleSave(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const company = ctx.state.selskap;
    if (!company || !editingProvider || !ctx.mayAdmin() || dialogSaveBtn.disabled) return;
    const companyId = company.id;
    const seq = dialogSessionSeq;
    const provider = editingProvider;
    const connection = editingConnection;
    clearStatus(dialogStatus);
    dialogSaveBtn.disabled = true;

    try {
      const { credentials, config } = collectFormFields();
      const displayName = nameInput.value.trim() || provider.name;
      const whSecret = webhookSecretInput.value.trim() || undefined;
      const interval = provider.supports_polling ? Number(intervalSelect.value) : 0;

      if (connection === null) {
        const res = await createCommerceConnection(companyId, {
          provider: provider.slug,
          display_name: displayName,
          credentials,
          config,
          webhook_secret: whSecret,
          auto_post: autoPostCheck.checked,
          sync_interval_minutes: interval,
          verify_connection: !verifyWrap.hidden && verifyCheck.checked,
        });
        if (ctx.state.selskap?.id !== companyId) return;
        await reload(ctx.state.selskap, true);
        if (ctx.state.selskap?.id !== companyId) return;
        if (res.webhook_secret && res.connection.webhook_url) {
          // Never write a one-time webhook secret into a closed or reused dialog.
          if (seq === dialogSessionSeq && dialog.open) {
            showOneTimeSecretView(
              res.connection.webhook_url,
              res.webhook_secret,
              isWebhookOnlyProvider(provider),
            );
            setStatus(
              dialogStatus,
              res.test_result?.message ?? t('Tilkoblingen er opprettet.', 'Connection created.'),
              'ok',
            );
          }
        } else {
          if (seq === dialogSessionSeq && dialog.open) dialog.close();
          setStatus(
            statusEl,
            res.test_result?.message ??
              t(
                `Koblet til ${res.connection.display_name}.`,
                `Connected ${res.connection.display_name}.`,
              ),
            'ok',
          );
        }
      } else {
        await updateCommerceConnection(companyId, connection.id, {
          display_name: displayName,
          credentials: Object.keys(credentials).length > 0 ? credentials : undefined,
          config,
          webhook_secret: whSecret,
          auto_post: autoPostCheck.checked,
          sync_interval_minutes: interval,
        });
        if (ctx.state.selskap?.id !== companyId) return;
        await reload(ctx.state.selskap, true);
        if (ctx.state.selskap?.id !== companyId) return;
        if (seq === dialogSessionSeq && dialog.open) dialog.close();
        setStatus(
          statusEl,
          t('Innstillingene for tilkoblingen ble lagret.', 'Connection settings saved.'),
          'ok',
        );
      }
    } catch (error: unknown) {
      if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
      setStatus(
        dialogStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke lagre tilkoblingen.', 'Could not save the connection.'),
        'error',
      );
    } finally {
      if (seq === dialogSessionSeq) dialogSaveBtn.disabled = false;
    }
  }

  function scrubDialogSecrets(): void {
    secretValInput.value = '';
    secretUrlInput.value = '';
    existingUrlInput.value = '';
    webhookPrefixHint.textContent = '';
    scrubFormCredentials();
    show(secretView, false);
  }

  function wire(): void {
    dialog.addEventListener('close', () => {
      dialogSessionSeq += 1;
      editingProvider = null;
      editingConnection = null;
      scrubDialogSecrets();
    });
    // Scrub one-time webhook secrets and typed credentials before bfcache if
    // the user navigates away while the modal is open.
    window.addEventListener('pagehide', () => {
      scrubDialogSecrets();
      if (dialog.open) dialog.close();
    });
    dialogClose.addEventListener('click', () => dialog.close());
    dialogCancelBtn.addEventListener('click', () => dialog.close());
    secretDoneBtn.addEventListener('click', () => dialog.close());
    dialogForm.addEventListener('submit', (ev) => void handleSave(ev));

    copyUrlBtn.addEventListener(
      'click',
      () =>
        void copyText(
          secretUrlInput.value,
          copyUrlBtn,
          () => t('Kopier URL', 'Copy URL'),
          secretUrlInput,
        ),
    );
    copySecretBtn.addEventListener(
      'click',
      () =>
        void copyText(
          secretValInput.value,
          copySecretBtn,
          () => t('Kopier hemmelighet', 'Copy secret'),
          secretValInput,
        ),
    );
    copyExistingUrlBtn.addEventListener(
      'click',
      () =>
        void copyText(
          existingUrlInput.value,
          copyExistingUrlBtn,
          () => t('Kopier', 'Copy'),
          existingUrlInput,
        ),
    );

    oauthBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingProvider || !ctx.mayAdmin() || oauthBtn.disabled) return;
      const companyId = company.id;
      const seq = dialogSessionSeq;
      let navigating = false;
      clearStatus(dialogStatus);
      oauthBtn.disabled = true;
      try {
        const { config } = collectFormFields();
        const res = await startCommerceOAuth(companyId, editingProvider.slug, {
          display_name: nameInput.value.trim() || undefined,
          config,
        });
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        const safe = safeExternalHttpsUrl(res.authorize_url);
        if (safe) {
          navigating = true;
          scrubDialogSecrets();
          window.location.assign(safe);
        } else {
          setStatus(
            dialogStatus,
            t(
              'Ugyldig innloggingslenke fra leverandøren.',
              'Invalid login link from the provider.',
            ),
            'error',
          );
        }
      } catch (error: unknown) {
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke starte OAuth-innlogging.', 'Could not start OAuth login.'),
          'error',
        );
      } finally {
        if (!navigating && seq === dialogSessionSeq) oauthBtn.disabled = false;
      }
    });

    testBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection || !ctx.mayAdmin() || testBtn.disabled) return;
      const companyId = company.id;
      const seq = dialogSessionSeq;
      clearStatus(dialogStatus);
      testBtn.disabled = true;
      try {
        const res = await testCommerceConnection(companyId, editingConnection.id);
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        setStatus(dialogStatus, res.message, res.ok ? 'ok' : 'error');
      } catch (error: unknown) {
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Tilkoblingstesten feilet.', 'Connection test failed.'),
          'error',
        );
      } finally {
        if (seq === dialogSessionSeq) testBtn.disabled = false;
      }
    });

    rotateSecretBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection || !editingProvider || !ctx.mayAdmin() || rotateSecretBtn.disabled) {
        return;
      }
      const companyId = company.id;
      const seq = dialogSessionSeq;
      const provider = editingProvider;
      clearStatus(dialogStatus);
      rotateSecretBtn.disabled = true;
      try {
        const res = await rotateCommerceWebhookSecret(companyId, editingConnection.id);
        if (ctx.state.selskap?.id !== companyId) return;
        await reload(ctx.state.selskap, true);
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        if (res.connection.webhook_url && dialog.open) {
          showOneTimeSecretView(
            res.connection.webhook_url,
            res.webhook_secret,
            isWebhookOnlyProvider(provider),
          );
        }
      } catch (error: unknown) {
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke rotere hemmeligheten.', 'Could not rotate secret.'),
          'error',
        );
      } finally {
        if (seq === dialogSessionSeq) rotateSecretBtn.disabled = false;
      }
    });

    pauseBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection || !ctx.mayAdmin() || pauseBtn.disabled) return;
      const companyId = company.id;
      const seq = dialogSessionSeq;
      clearStatus(dialogStatus);
      pauseBtn.disabled = true;
      try {
        const nextStatus = editingConnection.status === 'paused' ? 'active' : 'paused';
        const updated = await updateCommerceConnection(companyId, editingConnection.id, {
          status: nextStatus,
        });
        if (ctx.state.selskap?.id !== companyId) return;
        await reload(ctx.state.selskap, true);
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        editingConnection = updated;
        pauseBtn.textContent =
          updated.status === 'paused' ? t('Aktiver', 'Resume') : t('Pause', 'Pause');
        setStatus(
          dialogStatus,
          updated.status === 'paused'
            ? t('Tilkoblingen er satt på pause.', 'Connection paused.')
            : t('Tilkoblingen er aktivert igjen.', 'Connection resumed.'),
          'ok',
        );
      } catch (error: unknown) {
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke endre status.', 'Could not update status.'),
          'error',
        );
      } finally {
        if (seq === dialogSessionSeq) pauseBtn.disabled = false;
      }
    });

    deleteOpenBtn.addEventListener('click', () => show(deleteConfirmBox, true));
    deleteCancelBtn.addEventListener('click', () => show(deleteConfirmBox, false));
    deleteSubmitBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection || !ctx.mayAdmin() || deleteSubmitBtn.disabled) return;
      const companyId = company.id;
      const seq = dialogSessionSeq;
      deleteSubmitBtn.disabled = true;
      try {
        await deleteCommerceConnection(companyId, editingConnection.id);
        if (ctx.state.selskap?.id !== companyId) return;
        await reload(ctx.state.selskap, true);
        if (ctx.state.selskap?.id !== companyId) return;
        if (seq === dialogSessionSeq && dialog.open) dialog.close();
        setStatus(statusEl, t('Tilkoblingen ble fjernet.', 'Connection removed.'), 'ok');
      } catch (error: unknown) {
        if (seq !== dialogSessionSeq || ctx.state.selskap?.id !== companyId) return;
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke fjerne tilkoblingen.', 'Could not remove connection.'),
          'error',
        );
      } finally {
        if (seq === dialogSessionSeq) deleteSubmitBtn.disabled = false;
      }
    });
  }

  return { open, wire };
}
