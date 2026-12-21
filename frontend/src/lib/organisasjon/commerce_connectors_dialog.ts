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

  async function copyText(value: string, btn: HTMLButtonElement): Promise<void> {
    try {
      await navigator.clipboard.writeText(value);
      const orig = btn.dataset.origLabel ?? btn.textContent ?? '';
      btn.dataset.origLabel = orig;
      btn.textContent = t('Kopiert', 'Copied');
      const prevTimer = Number(btn.dataset.copyTimer || 0);
      if (prevTimer) window.clearTimeout(prevTimer);
      btn.dataset.copyTimer = String(
        window.setTimeout(() => {
          btn.textContent = btn.dataset.origLabel ?? orig;
          delete btn.dataset.copyTimer;
        }, 1600),
      );
    } catch {
      // Clipboard API unavailable in restricted context; input stays selectable.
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
    editingProvider = prov;
    editingConnection = conn;
    const isEdit = conn !== null;

    clearStatus(dialogStatus);
    show(secretView, false);
    show(dialogForm, true);
    show(deleteConfirmBox, false);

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
    show(webhookCustomWrap, prov.slug !== 'generic_webhook');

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

  function showOneTimeSecretView(url: string, secret: string, isGeneric: boolean): void {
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
    if (!company || !editingProvider) return;
    clearStatus(dialogStatus);
    dialogSaveBtn.disabled = true;

    try {
      const { credentials, config } = collectFormFields();
      const displayName = nameInput.value.trim() || editingProvider.name;
      const whSecret = webhookSecretInput.value.trim() || undefined;
      const interval = editingProvider.supports_polling ? Number(intervalSelect.value) : 0;

      if (editingConnection === null) {
        const res = await createCommerceConnection(company.id, {
          provider: editingProvider.slug,
          display_name: displayName,
          credentials,
          config,
          webhook_secret: whSecret,
          auto_post: autoPostCheck.checked,
          sync_interval_minutes: interval,
          verify_connection: !verifyWrap.hidden && verifyCheck.checked,
        });
        await reload(company, true);
        if (res.webhook_secret && res.connection.webhook_url) {
          showOneTimeSecretView(
            res.connection.webhook_url,
            res.webhook_secret,
            editingProvider.slug === 'generic_webhook',
          );
          setStatus(
            dialogStatus,
            res.test_result?.message ?? t('Tilkoblingen er opprettet.', 'Connection created.'),
            'ok',
          );
        } else {
          dialog.close();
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
        await updateCommerceConnection(company.id, editingConnection.id, {
          display_name: displayName,
          credentials: Object.keys(credentials).length > 0 ? credentials : undefined,
          config,
          webhook_secret: whSecret,
          auto_post: autoPostCheck.checked,
          sync_interval_minutes: interval,
        });
        await reload(company, true);
        dialog.close();
        setStatus(
          statusEl,
          t('Innstillingene for tilkoblingen ble lagret.', 'Connection settings saved.'),
          'ok',
        );
      }
    } catch (error: unknown) {
      setStatus(
        dialogStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke lagre tilkoblingen.', 'Could not save the connection.'),
        'error',
      );
    } finally {
      dialogSaveBtn.disabled = false;
    }
  }

  function scrubDialogSecrets(): void {
    secretValInput.value = '';
    secretUrlInput.value = '';
    webhookSecretInput.value = '';
    for (const input of dynamicFieldsWrap.querySelectorAll<HTMLInputElement>(
      '[data-dyn-section="cred"]',
    )) {
      input.value = '';
    }
    show(secretView, false);
  }

  function wire(): void {
    dialog.addEventListener('close', scrubDialogSecrets);
    dialogClose.addEventListener('click', () => dialog.close());
    dialogCancelBtn.addEventListener('click', () => dialog.close());
    secretDoneBtn.addEventListener('click', () => dialog.close());
    dialogForm.addEventListener('submit', (ev) => void handleSave(ev));

    copyUrlBtn.addEventListener('click', () => void copyText(secretUrlInput.value, copyUrlBtn));
    copySecretBtn.addEventListener(
      'click',
      () => void copyText(secretValInput.value, copySecretBtn),
    );
    copyExistingUrlBtn.addEventListener(
      'click',
      () => void copyText(existingUrlInput.value, copyExistingUrlBtn),
    );

    oauthBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingProvider) return;
      clearStatus(dialogStatus);
      oauthBtn.disabled = true;
      try {
        const { config } = collectFormFields();
        const res = await startCommerceOAuth(company.id, editingProvider.slug, {
          display_name: nameInput.value.trim() || undefined,
          config,
        });
        const safe = safeExternalHttpsUrl(res.authorize_url);
        if (safe) {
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
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke starte OAuth-innlogging.', 'Could not start OAuth login.'),
          'error',
        );
      } finally {
        oauthBtn.disabled = false;
      }
    });

    testBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection) return;
      clearStatus(dialogStatus);
      testBtn.disabled = true;
      try {
        const res = await testCommerceConnection(company.id, editingConnection.id);
        setStatus(dialogStatus, res.message, res.ok ? 'ok' : 'error');
      } catch (error: unknown) {
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Tilkoblingstesten feilet.', 'Connection test failed.'),
          'error',
        );
      } finally {
        testBtn.disabled = false;
      }
    });

    rotateSecretBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection || !editingProvider) return;
      clearStatus(dialogStatus);
      rotateSecretBtn.disabled = true;
      try {
        const res = await rotateCommerceWebhookSecret(company.id, editingConnection.id);
        await reload(company, true);
        if (res.connection.webhook_url) {
          showOneTimeSecretView(
            res.connection.webhook_url,
            res.webhook_secret,
            editingProvider.slug === 'generic_webhook',
          );
        }
      } catch (error: unknown) {
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke rotere hemmeligheten.', 'Could not rotate secret.'),
          'error',
        );
      } finally {
        rotateSecretBtn.disabled = false;
      }
    });

    pauseBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection) return;
      clearStatus(dialogStatus);
      pauseBtn.disabled = true;
      try {
        const nextStatus = editingConnection.status === 'paused' ? 'active' : 'paused';
        const updated = await updateCommerceConnection(company.id, editingConnection.id, {
          status: nextStatus,
        });
        editingConnection = updated;
        pauseBtn.textContent =
          updated.status === 'paused' ? t('Aktiver', 'Resume') : t('Pause', 'Pause');
        await reload(company, true);
        setStatus(
          dialogStatus,
          updated.status === 'paused'
            ? t('Tilkoblingen er satt på pause.', 'Connection paused.')
            : t('Tilkoblingen er aktivert igjen.', 'Connection resumed.'),
          'ok',
        );
      } catch (error: unknown) {
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke endre status.', 'Could not update status.'),
          'error',
        );
      } finally {
        pauseBtn.disabled = false;
      }
    });

    deleteOpenBtn.addEventListener('click', () => show(deleteConfirmBox, true));
    deleteCancelBtn.addEventListener('click', () => show(deleteConfirmBox, false));
    deleteSubmitBtn.addEventListener('click', async () => {
      const company = ctx.state.selskap;
      if (!company || !editingConnection) return;
      deleteSubmitBtn.disabled = true;
      try {
        await deleteCommerceConnection(company.id, editingConnection.id);
        await reload(company, true);
        dialog.close();
        setStatus(statusEl, t('Tilkoblingen ble fjernet.', 'Connection removed.'), 'ok');
      } catch (error: unknown) {
        setStatus(
          dialogStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke fjerne tilkoblingen.', 'Could not remove connection.'),
          'error',
        );
      } finally {
        deleteSubmitBtn.disabled = false;
      }
    });
  }

  return { open, wire };
}
