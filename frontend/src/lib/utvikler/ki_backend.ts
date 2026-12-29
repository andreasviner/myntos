/**
 * Per-company custom AI backend settings controller for `/utvikler/#ki-backend`.
 *
 * Extracted from `utvikler.astro` to keep the page concise and modular.
 */

import {
  ApiError,
  deleteKiBackend,
  getKiBackend,
  testKiBackend,
  updateKiBackend,
  type Company,
  type KiCustomBackend,
  type KiCustomBackendProvider,
  type UpdateKiCustomBackendPayload,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { t } from '../i18n';
import {
  LOYND_PRESET,
  backendBadge,
  buildShareableJson,
  parseExtraHeadersJson,
  parseJsonObject,
  parseQuickSetupJson,
  previewChatUrl,
} from '../kibackend';
import { canInCompany, redirectToLogin } from '../session';

export interface KiBackendController {
  loadForCompany(company: Company): Promise<void>;
  syncFromHash(): void;
}

export function setupKiBackendCard(): KiBackendController {
  const kiBackendCard = el<HTMLElement>('#ki-backend');
  const badge = el<HTMLElement>('#backend-badge');
  const noAccess = el<HTMLElement>('#backend-no-access');
  const unavailable = el<HTMLElement>('#backend-unavailable');
  const kiOffBox = el<HTMLElement>('#backend-ki-off');
  const backendCollapsed = el<HTMLElement>('#backend-collapsed');
  const backendConfigureBtn = el<HTMLButtonElement>('#backend-configure-btn');
  const backendCollapseBtn = el<HTMLButtonElement>('#backend-collapse-btn');
  const form = el<HTMLFormElement>('#backend-form');
  const formStatus = el<HTMLElement>('#backend-status');

  const loyndTip = el<HTMLElement>('#loynd-tip');
  const baseUrlInput = el<HTMLInputElement>('#base-url');
  const baseUrlPreview = el<HTMLElement>('#base-url-preview');
  const apiKeyInput = el<HTMLInputElement>('#api-key');
  const apiKeySaved = el<HTMLElement>('#api-key-saved');
  const apiKeyHint = el<HTMLElement>('#api-key-hint');
  const clearApiKey = el<HTMLInputElement>('#clear-api-key');

  const mediumModelInput = el<HTMLInputElement>('#medium-model');
  const mediumUrlInput = el<HTMLInputElement>('#medium-base-url');
  const mediumKeyInput = el<HTMLInputElement>('#medium-api-key');
  const mediumKeySaved = el<HTMLElement>('#medium-key-saved');
  const mediumKeyHint = el<HTMLElement>('#medium-key-hint');
  const clearMediumKey = el<HTMLInputElement>('#clear-medium-api-key');

  const smartModelInput = el<HTMLInputElement>('#smart-model');
  const smartUrlInput = el<HTMLInputElement>('#smart-base-url');
  const smartKeyInput = el<HTMLInputElement>('#smart-api-key');
  const smartKeySaved = el<HTMLElement>('#smart-key-saved');
  const smartKeyHint = el<HTMLElement>('#smart-key-hint');
  const clearSmartKey = el<HTMLInputElement>('#clear-smart-api-key');

  const perTierToggle = el<HTMLInputElement>('#per-tier-toggle');
  const perTierSections = [...document.querySelectorAll<HTMLElement>('[data-per-tier-fields]')];

  const freeModelInput = el<HTMLInputElement>('#free-model');
  const freeUrlInput = el<HTMLInputElement>('#free-base-url');
  const freeKeyInput = el<HTMLInputElement>('#free-api-key');
  const freeKeySaved = el<HTMLElement>('#free-key-saved');
  const freeKeyHint = el<HTMLElement>('#free-key-hint');
  const clearFreeKey = el<HTMLInputElement>('#clear-free-api-key');

  const extraBodyInput = el<HTMLTextAreaElement>('#extra-body');
  const extraHeadersInput = el<HTMLTextAreaElement>('#extra-headers');
  const extraHeadersSaved = el<HTMLElement>('#extra-headers-saved');
  const extraHeadersNames = el<HTMLElement>('#extra-headers-names');
  const clearExtraHeaders = el<HTMLInputElement>('#clear-extra-headers');
  const timeoutInput = el<HTMLInputElement>('#timeout-seconds');

  const quickJsonInput = el<HTMLTextAreaElement>('#quick-json');
  const quickJsonStatus = el<HTMLElement>('#quick-json-status');
  const applyQuickJsonBtn = el<HTMLButtonElement>('#apply-quick-json');
  const copyQuickJsonBtn = el<HTMLButtonElement>('#copy-quick-json');

  const enabledInput = el<HTMLInputElement>('#backend-enabled');
  const privacyAckInput = el<HTMLInputElement>('#privacy-ack');
  const saveBtn = el<HTMLButtonElement>('#backend-save');
  const testBtn = el<HTMLButtonElement>('#backend-test');
  const deleteBtn = el<HTMLButtonElement>('#backend-delete');

  const testResultsBox = el<HTMLElement>('#test-results');
  const testList = el<HTMLUListElement>('#test-list');

  let activeCompany: Company | null = null;
  let currentConfig: KiCustomBackend | null = null;
  let canManageBackend = false;
  let backendFormExpanded = false;

  function syncBackendVisibility(): void {
    show(form, canManageBackend && backendFormExpanded);
    show(backendCollapsed, canManageBackend && !backendFormExpanded);
    show(
      backendCollapseBtn,
      canManageBackend && backendFormExpanded && !(currentConfig?.enabled === true),
    );
    backendConfigureBtn.setAttribute('aria-expanded', String(backendFormExpanded));
  }

  backendConfigureBtn.addEventListener('click', () => {
    backendFormExpanded = true;
    syncBackendVisibility();
    baseUrlInput.focus();
  });

  backendCollapseBtn.addEventListener('click', () => {
    backendFormExpanded = false;
    syncBackendVisibility();
    backendConfigureBtn.focus();
  });

  function selectedProvider(): KiCustomBackendProvider {
    const checked = form.querySelector<HTMLInputElement>('input[name="provider"]:checked');
    return checked?.value === 'loynd' ? 'loynd' : 'custom';
  }

  function paintProviderCards(provider: KiCustomBackendProvider): void {
    for (const radio of form.querySelectorAll<HTMLInputElement>('input[name="provider"]')) {
      radio.checked = radio.value === provider;
    }
    for (const card of form.querySelectorAll<HTMLElement>('[data-preset-card]')) {
      card.dataset.selected = card.dataset.presetCard === provider ? 'true' : 'false';
    }
    show(loyndTip, provider === 'loynd');
    baseUrlInput.placeholder =
      provider === 'loynd' ? LOYND_PRESET.base_url : 'https://ki.mittselskap.no';
    apiKeyInput.placeholder =
      provider === 'loynd' ? 'loynd_sk_...' : 'sk-... (valgfritt hvis serveren ikke krever nøkkel)';
  }

  function updateUrlPreview(): void {
    const raw = baseUrlInput.value.trim();
    const effective = raw === '' && selectedProvider() === 'loynd' ? LOYND_PRESET.base_url : raw;
    const resolved = previewChatUrl(effective);
    if (resolved !== null) {
      baseUrlPreview.textContent = `Kaller: ${resolved}`;
      return;
    }
    baseUrlPreview.textContent =
      'Offentlig HTTPS-adresse. Du kan skrive bare domenet eller ta med /v1.';
  }

  function paintPerTierFields(visible: boolean): void {
    perTierToggle.checked = visible;
    for (const block of perTierSections) show(block, visible);
  }

  function paintSavedKey(
    box: HTMLElement,
    hintEl: HTMLElement,
    clearEl: HTMLInputElement,
    hasKey: boolean,
    hint: string | null,
  ): void {
    clearEl.checked = false;
    show(box, hasKey);
    hintEl.textContent = hasKey
      ? `Lagret nøkkel (${hint ?? '••••'}) – la feltet stå tomt for å beholde den.`
      : '';
  }

  function resetSecretToggles(): void {
    for (const button of form.querySelectorAll<HTMLButtonElement>('[data-toggle-secret]')) {
      const targetId = button.dataset.toggleSecret;
      const input = targetId ? document.getElementById(targetId) : null;
      if (input instanceof HTMLInputElement) input.type = 'password';
      button.textContent = t('Vis', 'Show');
      button.setAttribute('aria-pressed', 'false');
    }
  }

  function scrubSecretInputs(): void {
    apiKeyInput.value = '';
    mediumKeyInput.value = '';
    smartKeyInput.value = '';
    freeKeyInput.value = '';
    extraHeadersInput.value = '';
    quickJsonInput.value = '';
    resetSecretToggles();
  }

  window.addEventListener('pagehide', scrubSecretInputs);

  function setActionsBusy(busy: boolean): void {
    saveBtn.disabled = busy;
    testBtn.disabled = busy;
    deleteBtn.disabled = busy;
  }

  function paintConfig(cfg: KiCustomBackend): void {
    currentConfig = cfg;
    const statusBadge = backendBadge(cfg);
    badge.textContent = statusBadge.label;
    badge.dataset.tone = statusBadge.tone;

    show(unavailable, !cfg.available);
    paintProviderCards(cfg.provider);
    baseUrlInput.value = cfg.base_url ?? '';
    apiKeyInput.value = '';
    paintSavedKey(apiKeySaved, apiKeyHint, clearApiKey, cfg.has_api_key, cfg.api_key_hint);

    mediumModelInput.value = cfg.medium_model ?? '';
    mediumUrlInput.value = cfg.medium_base_url ?? '';
    mediumKeyInput.value = '';
    paintSavedKey(
      mediumKeySaved,
      mediumKeyHint,
      clearMediumKey,
      cfg.has_medium_api_key,
      cfg.medium_api_key_hint,
    );

    smartModelInput.value = cfg.smart_model ?? '';
    smartUrlInput.value = cfg.smart_base_url ?? '';
    smartKeyInput.value = '';
    paintSavedKey(
      smartKeySaved,
      smartKeyHint,
      clearSmartKey,
      cfg.has_smart_api_key,
      cfg.smart_api_key_hint,
    );

    const hasPerTierOverrides = Boolean(
      cfg.medium_base_url ||
        cfg.has_medium_api_key ||
        cfg.smart_base_url ||
        cfg.has_smart_api_key,
    );
    paintPerTierFields(hasPerTierOverrides);

    freeModelInput.value = cfg.free_model ?? '';
    freeUrlInput.value = cfg.free_base_url ?? '';
    freeKeyInput.value = '';
    paintSavedKey(
      freeKeySaved,
      freeKeyHint,
      clearFreeKey,
      cfg.has_free_api_key,
      cfg.free_api_key_hint,
    );

    extraBodyInput.value =
      Object.keys(cfg.extra_body).length > 0 ? JSON.stringify(cfg.extra_body, null, 2) : '';
    extraHeadersInput.value = '';
    quickJsonInput.value = '';
    resetSecretToggles();
    clearExtraHeaders.checked = false;
    const hasHeaders = cfg.extra_header_names.length > 0;
    show(extraHeadersSaved, hasHeaders);
    extraHeadersNames.textContent = hasHeaders
      ? `Lagrede headere: ${cfg.extra_header_names.join(', ')}`
      : '';

    timeoutInput.value = cfg.timeout_seconds !== null ? String(cfg.timeout_seconds) : '';
    enabledInput.checked = cfg.enabled;
    privacyAckInput.checked = cfg.privacy_acknowledged_at !== null;
    show(deleteBtn, cfg.configured);
    backendFormExpanded =
      cfg.configured || cfg.enabled || window.location.hash === '#ki-backend';
    syncBackendVisibility();
    updateUrlPreview();
  }

  function buildPayload():
    | { ok: true; payload: UpdateKiCustomBackendPayload }
    | { ok: false; error: string } {
    const extraBodyParsed = parseJsonObject(extraBodyInput.value, 'Ekstra JSON-parametere');
    if (!extraBodyParsed.ok) return extraBodyParsed;

    const extraHeadersParsed = parseExtraHeadersJson(extraHeadersInput.value);
    if (!extraHeadersParsed.ok) return extraHeadersParsed;

    const rawTimeout = timeoutInput.value.trim();
    let timeoutSeconds: number | null = null;
    if (rawTimeout !== '') {
      const num = Number(rawTimeout);
      if (!Number.isInteger(num) || num < 10 || num > 600) {
        return { ok: false, error: 'Tidsgrense må være et heltall mellom 10 og 600 sekunder.' };
      }
      timeoutSeconds = num;
    }

    const usePerTier = perTierToggle.checked;
    return {
      ok: true,
      payload: {
        enabled: enabledInput.checked,
        provider: selectedProvider(),
        base_url: baseUrlInput.value.trim() || null,
        api_key: apiKeyInput.value.trim() || null,
        clear_api_key: clearApiKey.checked,
        medium_model: mediumModelInput.value.trim() || null,
        medium_base_url: usePerTier ? mediumUrlInput.value.trim() || null : null,
        medium_api_key: usePerTier ? mediumKeyInput.value.trim() || null : null,
        clear_medium_api_key: usePerTier
          ? clearMediumKey.checked
          : Boolean(currentConfig?.has_medium_api_key),
        smart_model: smartModelInput.value.trim() || null,
        smart_base_url: usePerTier ? smartUrlInput.value.trim() || null : null,
        smart_api_key: usePerTier ? smartKeyInput.value.trim() || null : null,
        clear_smart_api_key: usePerTier
          ? clearSmartKey.checked
          : Boolean(currentConfig?.has_smart_api_key),
        free_model: freeModelInput.value.trim() || null,
        free_base_url: freeUrlInput.value.trim() || null,
        free_api_key: freeKeyInput.value.trim() || null,
        clear_free_api_key: clearFreeKey.checked,
        extra_body: extraBodyParsed.value,
        extra_headers: extraHeadersParsed.value,
        clear_extra_headers: clearExtraHeaders.checked,
        timeout_seconds: timeoutSeconds,
        privacy_acknowledged: privacyAckInput.checked,
      },
    };
  }

  function paintTestResults(
    results: {
      label: string;
      model: string;
      chat_url: string;
      ok: boolean;
      detail: string;
      answered_model: string | null;
    }[],
  ): void {
    testList.replaceChildren();
    for (const item of results) {
      const li = document.createElement('li');
      li.dataset.ok = item.ok ? 'true' : 'false';

      const head = document.createElement('div');
      head.className = 'test-row-head';
      const title = document.createElement('span');
      title.textContent = `${item.ok ? '✓' : '✕'} ${item.label}: ${item.model}`;
      const status = document.createElement('span');
      status.textContent = item.detail;
      head.append(title, status);

      const meta = document.createElement('div');
      meta.className = 'test-row-meta';
      const answered =
        item.answered_model && item.answered_model !== item.model
          ? ` · svarte som ${item.answered_model}`
          : '';
      meta.textContent = `${item.chat_url}${answered}`;

      li.append(head, meta);
      testList.append(li);
    }
    show(testResultsBox, results.length > 0);
  }

  for (const button of form.querySelectorAll<HTMLButtonElement>('[data-toggle-secret]')) {
    button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', () => {
      const targetId = button.dataset.toggleSecret;
      if (!targetId) return;
      const input = document.getElementById(targetId);
      if (!(input instanceof HTMLInputElement)) return;
      const showing = input.type === 'text';
      input.type = showing ? 'password' : 'text';
      button.textContent = showing ? t('Vis', 'Show') : t('Skjul', 'Hide');
      button.setAttribute('aria-pressed', String(!showing));
    });
  }

  for (const radio of form.querySelectorAll<HTMLInputElement>('input[name="provider"]')) {
    radio.addEventListener('change', () => {
      const provider = selectedProvider();
      paintProviderCards(provider);
      if (provider === 'loynd') {
        if (baseUrlInput.value.trim() === '') baseUrlInput.value = LOYND_PRESET.base_url;
        if (mediumModelInput.value.trim() === '') mediumModelInput.value = LOYND_PRESET.medium_model;
        if (smartModelInput.value.trim() === '') smartModelInput.value = LOYND_PRESET.smart_model;
      }
      updateUrlPreview();
    });
  }

  baseUrlInput.addEventListener('input', updateUrlPreview);

  perTierToggle.addEventListener('change', () => {
    paintPerTierFields(perTierToggle.checked);
  });

  applyQuickJsonBtn.addEventListener('click', () => {
    setStatus(quickJsonStatus, '');
    const parsed = parseQuickSetupJson(quickJsonInput.value);
    if (!parsed.ok) {
      setStatus(quickJsonStatus, parsed.error, 'error');
      return;
    }
    const cfg = parsed.value;
    if (cfg.provider !== undefined) paintProviderCards(cfg.provider);
    if (cfg.base_url !== undefined) baseUrlInput.value = cfg.base_url;
    if (cfg.api_key !== undefined) {
      apiKeyInput.value = cfg.api_key;
      clearApiKey.checked = false;
    }
    if (cfg.medium_model !== undefined) mediumModelInput.value = cfg.medium_model;
    if (cfg.medium_base_url !== undefined) mediumUrlInput.value = cfg.medium_base_url;
    if (cfg.medium_api_key !== undefined) {
      mediumKeyInput.value = cfg.medium_api_key;
      clearMediumKey.checked = false;
    }
    if (cfg.smart_model !== undefined) smartModelInput.value = cfg.smart_model;
    if (cfg.smart_base_url !== undefined) smartUrlInput.value = cfg.smart_base_url;
    if (cfg.smart_api_key !== undefined) {
      smartKeyInput.value = cfg.smart_api_key;
      clearSmartKey.checked = false;
    }
    if (
      cfg.medium_base_url !== undefined ||
      cfg.medium_api_key !== undefined ||
      cfg.smart_base_url !== undefined ||
      cfg.smart_api_key !== undefined
    ) {
      paintPerTierFields(true);
    }
    if (cfg.free_model !== undefined) freeModelInput.value = cfg.free_model;
    if (cfg.free_base_url !== undefined) freeUrlInput.value = cfg.free_base_url;
    if (cfg.free_api_key !== undefined) {
      freeKeyInput.value = cfg.free_api_key;
      clearFreeKey.checked = false;
    }
    if (cfg.extra_body !== undefined) {
      extraBodyInput.value = JSON.stringify(cfg.extra_body, null, 2);
    }
    if (cfg.extra_headers !== undefined) {
      extraHeadersInput.value = JSON.stringify(cfg.extra_headers, null, 2);
      clearExtraHeaders.checked = false;
    }
    if (cfg.timeout_seconds !== undefined) {
      timeoutInput.value = String(cfg.timeout_seconds);
    }
    const hadSecrets =
      cfg.api_key !== undefined ||
      cfg.medium_api_key !== undefined ||
      cfg.smart_api_key !== undefined ||
      cfg.free_api_key !== undefined ||
      cfg.extra_headers !== undefined;
    if (hadSecrets) {
      quickJsonInput.value = '';
    }
    updateUrlPreview();
    setStatus(
      quickJsonStatus,
      hadSecrets
        ? t(
            'Feltene er fylt ut og hemmelige nøkler er fjernet fra JSON-feltet. Se over, test tilkoblingen og trykk «Lagre oppsett».',
            'Fields filled in and secret keys cleared from the JSON box. Review, test the connection, and press "Save setup".',
          )
        : t(
            'Feltene er fylt ut fra JSON. Se over, test tilkoblingen og trykk «Lagre oppsett».',
            'Fields filled in from JSON. Review, test the connection, and press "Save setup".',
          ),
      'ok',
    );
  });

  copyQuickJsonBtn.addEventListener('click', async () => {
    setStatus(quickJsonStatus, '');
    const extraBodyParsed = parseJsonObject(extraBodyInput.value, 'Ekstra JSON-parametere');
    if (!extraBodyParsed.ok) {
      setStatus(quickJsonStatus, extraBodyParsed.error, 'error');
      return;
    }
    const rawTimeout = timeoutInput.value.trim();
    const timeoutVal =
      rawTimeout !== '' && Number.isInteger(Number(rawTimeout)) ? Number(rawTimeout) : null;
    const text = buildShareableJson({
      provider: selectedProvider(),
      base_url: baseUrlInput.value,
      medium_model: mediumModelInput.value,
      medium_base_url: perTierToggle.checked ? mediumUrlInput.value : '',
      smart_model: smartModelInput.value,
      smart_base_url: perTierToggle.checked ? smartUrlInput.value : '',
      free_model: freeModelInput.value,
      free_base_url: freeUrlInput.value,
      extra_body: extraBodyParsed.value,
      timeout_seconds: timeoutVal,
    });
    quickJsonInput.value = text;
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(text);
      setStatus(quickJsonStatus, 'Oppsettet er kopiert som JSON (uten hemmelige nøkler).', 'ok');
    } catch {
      setStatus(
        quickJsonStatus,
        'JSON-oppsettet er lagt i tekstfeltet over – kopier det derfra.',
        'ok',
      );
    }
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (activeCompany === null) return;
    setStatus(formStatus, '');
    const built = buildPayload();
    if (!built.ok) {
      setStatus(formStatus, built.error, 'error');
      return;
    }
    setActionsBusy(true);
    saveBtn.textContent = 'Lagrer …';
    try {
      const saved = await updateKiBackend(activeCompany.id, built.payload);
      paintConfig(saved);
      setStatus(
        formStatus,
        saved.enabled
          ? 'Oppsettet er lagret og aktivert for selskapet.'
          : 'Oppsettet er lagret (egen KI-backend er slått av).',
        'ok',
      );
    } catch (error) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        formStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke lagre oppsettet nå.',
        'error',
      );
    } finally {
      setActionsBusy(false);
      saveBtn.textContent = 'Lagre oppsett';
    }
  });

  testBtn.addEventListener('click', async () => {
    if (activeCompany === null) return;
    setStatus(formStatus, '');
    show(testResultsBox, false);
    const built = buildPayload();
    if (!built.ok) {
      setStatus(formStatus, built.error, 'error');
      return;
    }
    setActionsBusy(true);
    testBtn.textContent = 'Tester tilkobling …';
    try {
      const outcome = await testKiBackend(activeCompany.id, built.payload);
      paintTestResults(outcome.results);
      setStatus(
        formStatus,
        outcome.ok
          ? 'Alle konfigurerte modeller svarte som forventet.'
          : 'Minst en modell feilet i testen. Se detaljene under.',
        outcome.ok ? 'ok' : 'error',
      );
    } catch (error) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        formStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke teste tilkoblingen nå.',
        'error',
      );
    } finally {
      setActionsBusy(false);
      testBtn.textContent = 'Test tilkobling';
    }
  });

  deleteBtn.addEventListener('click', async () => {
    if (activeCompany === null) return;
    const companyId = activeCompany.id;
    const confirmed = window.confirm(
      t(
        `Vil du fjerne egen KI-backend og alle lagrede nøkler for ${activeCompany.name}? Selskapet går tilbake til innebygd Løynd.`,
        `Remove the custom AI backend and all saved keys for ${activeCompany.name}? The company will revert to built-in Løynd.`,
      ),
    );
    if (!confirmed) return;
    setStatus(formStatus, '');
    setActionsBusy(true);
    deleteBtn.textContent = t('Tilbakestiller …', 'Resetting …');
    try {
      await deleteKiBackend(companyId);
      scrubSecretInputs();
      show(testResultsBox, false);
      await refreshAfterWrite(
        async () => {
          paintConfig(await getKiBackend(companyId));
        },
        formStatus,
        t(
          'Egen KI-backend er fjernet. Selskapet bruker nå innebygd Løynd igjen.',
          'Custom AI backend removed. The company now uses built-in Løynd again.',
        ),
      );
    } catch (error) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        formStatus,
        error instanceof ApiError ? error.message : 'Kunne ikke tilbakestille oppsettet nå.',
        'error',
      );
    } finally {
      setActionsBusy(false);
      deleteBtn.textContent = t('Tilbakestill til innebygd Løynd', 'Reset to built-in Løynd');
    }
  });

  return {
    async loadForCompany(company: Company): Promise<void> {
      activeCompany = company;
      const mayManage = canInCompany(company, 'organization:manage');
      canManageBackend = mayManage;
      show(noAccess, !mayManage);
      show(kiOffBox, mayManage && !company.ki_enabled);
      syncBackendVisibility();

      const kiPluginAvailable = isKiAvailable();
      show(kiBackendCard, kiPluginAvailable);

      if (mayManage && kiPluginAvailable) {
        try {
          const cfg = await getKiBackend(company.id);
          paintConfig(cfg);
        } catch (backendError: unknown) {
          if (backendError instanceof ApiError && backendError.status === 404) {
            show(kiBackendCard, false);
          } else {
            throw backendError;
          }
        }
      }
    },
    syncFromHash(): void {
      if (window.location.hash === '#ki-backend' && canManageBackend) {
        backendFormExpanded = true;
        syncBackendVisibility();
      }
    },
  };
}
