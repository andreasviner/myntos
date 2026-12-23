/**
 * Account deletion (GDPR erasure with password + 2FA confirmation) and closed
 * companies reopening (`#slett`, `#slettede`) extracted from `/konto/`.
 */

import {
  ApiError,
  eraseAccount,
  getErasurePlan,
  listClosedCompanies,
  providerStartUrl,
  reopenCompany,
  type ClosedCompany,
  type ErasurePlan,
  type Session,
} from '../api';
import { dayInWords } from '../closure';
import { loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { orgnummer } from '../format';
import { clearClientSessionState, setActiveCompany } from '../session';

const PROVIDERS: Record<string, string> = {
  google: 'Google',
  microsoft: 'Microsoft',
  bankid: 'BankID',
};

const FATE_TEXT: Record<string, string> = {
  leaves: 'Tilgangen din fjernes. Regnskapet blir hos de andre eierne.',
  deleted: 'Ingenting er ført, og ingen andre er med. Slettes sammen med kontoen.',
  closed:
    'Slettet og låst til oppbevaringstiden er ute. Etter at kontoen er slettet, kan ingen åpne det igjen.',
  blocks_members: 'Du er eneste eier, og andre har tilgang. Gjør en av dem til eier først.',
  blocks_books:
    'Du er eneste eier, og regnskapet skal oppbevares i fem år. Inviter den som skal ta over som eier, eller slett selskapet.',
};

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** True when account deletion requires a 2FA (TOTP or recovery) code. */
export function requiresErasureTotp(
  plan: Pick<ErasurePlan, 'requires_totp'>,
  userTotpEnabled?: boolean,
): boolean {
  return Boolean(plan.requires_totp ?? userTotpEnabled);
}

/** True when a passwordless account has a recent enough login for deletion. */
export function isRecentLoginValid(
  plan: Pick<ErasurePlan, 'recent_login_until'>,
  nowMs: number = Date.now(),
): boolean {
  return plan.recent_login_until !== null && new Date(plan.recent_login_until).getTime() > nowMs;
}

/** True when all required confirmation inputs are complete for account deletion. */
export function canConfirmErasure(input: {
  plan: ErasurePlan | null;
  userTotpEnabled?: boolean;
  understood: boolean;
  password: string;
  totpCode: string;
  nowMs?: number;
}): boolean {
  const { plan } = input;
  if (plan === null || plan.blocked || !input.understood) return false;
  const primaryOk = plan.requires_password
    ? input.password !== ''
    : isRecentLoginValid(plan, input.nowMs);
  if (!primaryOk) return false;
  if (requiresErasureTotp(plan, input.userTotpEnabled) && input.totpCode.trim() === '') {
    return false;
  }
  return true;
}

/** Build the `(password, totpCode)` arguments sent to `POST /api/v1/account/erasure`. */
export function buildErasureCredentials(
  plan: Pick<ErasurePlan, 'requires_password' | 'requires_totp'>,
  userTotpEnabled: boolean | undefined,
  password: string,
  totpCode: string,
): { password: string | null; totpCode: string | null } {
  return {
    password: plan.requires_password ? password : null,
    totpCode: requiresErasureTotp(plan, userTotpEnabled) ? totpCode.trim() || null : null,
  };
}

export interface KontoErasureController {
  refreshPlan(): Promise<void>;
  refreshClosed(): Promise<void>;
  syncProof(): void;
}

export function mountKontoErasure(options: {
  getSession: () => Session;
  dateFormatter: Intl.DateTimeFormat;
  pageStatus: HTMLParagraphElement;
}): KontoErasureController {
  const eraseStatus = el<HTMLParagraphElement>('#slett-status');
  const eraseStep = el<HTMLFormElement>('#slett-steg');
  const eraseStart = el<HTMLButtonElement>('#slett-start');
  const eraseConfirm = el<HTMLButtonElement>('#slett-bekreft');
  const understood = el<HTMLInputElement>('#forstar');
  const passwordInput = el<HTMLInputElement>('input[name="password"]');
  const totpField = el<HTMLLabelElement>('#slett-totp-felt');
  const totpInput = el<HTMLInputElement>('#slett-totp');
  const closedStatus = el<HTMLParagraphElement>('#slettede-status');

  let plan: ErasurePlan | null = null;

  /** Bytter til selskapet og går dit eierskapet gis videre, eller dit det slettes. */
  async function openCompany(companyId: number, where = '/organisasjon/#tilgang'): Promise<void> {
    const companies = await loadCompanies();
    const company = companies.find((candidate) => candidate.id === companyId);
    if (company === undefined) return;
    setActiveCompany(company);
    window.location.href = where;
  }

  function companyRow(outcome: ErasurePlan['companies'][number]): HTMLLIElement {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = outcome.company_name;
    const fate = document.createElement('span');
    fate.className = 'utfall tider';
    fate.textContent = FATE_TEXT[outcome.fate] ?? '';
    const blocks = outcome.fate === 'blocks_members' || outcome.fate === 'blocks_books';
    if (blocks) fate.dataset.tone = 'error';
    text.append(name, fate);
    item.append(text);
    if (blocks) {
      const actions = document.createElement('div');
      actions.className = 'handlinger';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-ghost btn-small';
      button.textContent = 'Gå til medlemmene';
      button.addEventListener('click', () => {
        void openCompany(outcome.company_id).catch((error: unknown) => {
          setStatus(options.pageStatus, errorMessage(error, 'Vi fikk ikke åpnet selskapet.'));
        });
      });
      actions.append(button);
      if (outcome.fate === 'blocks_books') {
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'btn btn-ghost btn-small';
        remove.textContent = 'Slett selskapet …';
        remove.addEventListener('click', () => {
          void openCompany(outcome.company_id, '/slett-selskap/').catch((error: unknown) => {
            setStatus(options.pageStatus, errorMessage(error, 'Vi fikk ikke åpnet selskapet.'));
          });
        });
        actions.append(remove);
      }
      item.append(actions);
    }
    return item;
  }

  function closedRow(closed: ClosedCompany): HTMLLIElement {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = closed.name;
    const when = document.createElement('span');
    when.className = 'tider';
    const closedIdPart = closed.orgnr
      ? `Org.nr. ${orgnummer(closed.orgnr)}`
      : 'Privatperson (uten org.nr.)';
    when.textContent =
      `${closedIdPart}. Slettet ${options.dateFormatter.format(new Date(closed.closed_at))}, ` +
      `oppbevares til ${dayInWords(closed.retain_until)}.`;
    text.append(name, when);
    const reopen = document.createElement('button');
    reopen.type = 'button';
    reopen.className = 'btn btn-ghost btn-small';
    reopen.textContent = 'Åpne igjen';
    reopen.addEventListener('click', () => {
      reopen.disabled = true;
      reopen.textContent = 'Åpner …';
      void reopenCompany(closed.id)
        .then((company) => {
          setActiveCompany(company);
          window.location.href = '/';
        })
        .catch((error: unknown) => {
          setStatus(closedStatus, errorMessage(error, 'Vi fikk ikke åpnet selskapet igjen.'));
          reopen.disabled = false;
          reopen.textContent = 'Åpne igjen';
        });
    });
    item.append(text, reopen);
    return item;
  }

  async function refreshClosed(): Promise<void> {
    try {
      const closed = await listClosedCompanies();
      el('#slettede-liste').replaceChildren(...closed.map(closedRow));
      show(el('#slettede'), closed.length > 0);
    } catch (error: unknown) {
      show(el('#slettede'), true);
      setStatus(closedStatus, errorMessage(error, 'Vi fikk ikke hentet de slettede selskapene.'));
    }
  }

  function updateConfirm(): void {
    eraseConfirm.disabled = !canConfirmErasure({
      plan,
      userTotpEnabled: options.getSession().user.totp_enabled,
      understood: understood.checked,
      password: passwordInput.value,
      totpCode: totpInput.value,
    });
  }

  function renderProof(current: ErasurePlan): void {
    const user = options.getSession().user;
    show(el('#passord-felt'), current.requires_password);
    const needsTotp = requiresErasureTotp(current, user.totp_enabled);
    show(totpField, needsTotp);
    if (!needsTotp) totpInput.value = '';
    const needsLogin = !current.requires_password && !isRecentLoginValid(current);
    show(el('#ny-innlogging'), !current.requires_password);
    el('#ny-innlogging-tekst').textContent = needsLogin
      ? 'Kontoen din har ikke passord. Logg inn på nytt for å vise at det er du, og slett kontoen innen ti minutter etterpå.'
      : 'Du logget inn nylig, så det holder som bekreftelse.';
    const providers = el('#leverandorer');
    providers.replaceChildren(
      ...(needsLogin ? user.providers : []).map((code) => {
        const link = document.createElement('a');
        link.className = 'btn btn-ghost btn-small';
        link.href = providerStartUrl(code, '/konto/#slett');
        link.textContent = `Logg inn på nytt med ${PROVIDERS[code] ?? code}`;
        return link;
      }),
    );
    updateConfirm();
  }

  function syncProof(): void {
    if (plan !== null) renderProof(plan);
  }

  function renderPlan(current: ErasurePlan): void {
    plan = current;
    const list = el<HTMLUListElement>('#selskaper');
    list.replaceChildren(...current.companies.map(companyRow));
    show(list, current.companies.length > 0);
    show(el('#sperre'), current.blocked);
    show(eraseStart, !current.blocked && eraseStep.hidden);
    if (current.blocked) show(eraseStep, false);
    renderProof(current);
  }

  async function refreshPlan(): Promise<void> {
    try {
      renderPlan(await getErasurePlan());
    } catch (error: unknown) {
      setStatus(
        options.pageStatus,
        errorMessage(error, 'Vi fikk ikke hentet hva som skjer med regnskapene dine.'),
      );
    } finally {
      el('#plan-laster').hidden = true;
    }
  }

  function leave(): void {
    clearClientSessionState();
    for (const id of [
      '#konto-tabs',
      '#panel-sikkerhet',
      '#panel-enheter',
      '#panel-slett',
      '#epost-kort',
      '#innloggingsmater',
      '#sprak-kort',
      '#mottak-pref-kort',
      '#tofaktor',
      '#passnokler',
      '#innlogginger',
      '#mobilenheter',
      '#slettede',
      '#slett',
      '#page-status',
    ]) {
      show(el(id), false);
    }
    show(el('#slettet'), true);
  }

  eraseStart.addEventListener('click', () => {
    show(eraseStep, true);
    show(eraseStart, false);
    if (plan?.requires_password) passwordInput.focus();
    else if (plan !== null && requiresErasureTotp(plan, options.getSession().user.totp_enabled)) {
      totpInput.focus();
    }
  });

  el('#slett-avbryt').addEventListener('click', () => {
    eraseStep.reset();
    setStatus(eraseStatus, '');
    show(eraseStep, false);
    show(eraseStart, plan !== null && !plan.blocked);
    updateConfirm();
  });

  understood.addEventListener('change', updateConfirm);
  passwordInput.addEventListener('input', updateConfirm);
  totpInput.addEventListener('input', updateConfirm);

  eraseStep.addEventListener('submit', (event) => {
    event.preventDefault();
    if (eraseConfirm.disabled || plan === null) return;
    const creds = buildErasureCredentials(
      plan,
      options.getSession().user.totp_enabled,
      passwordInput.value,
      totpInput.value,
    );
    eraseConfirm.disabled = true;
    setStatus(eraseStatus, '');
    void eraseAccount(creds.password, creds.totpCode)
      .then(leave)
      .catch((error: unknown) => {
        setStatus(eraseStatus, errorMessage(error, 'Vi fikk ikke slettet kontoen.'));
        if (error instanceof ApiError && error.code === 'erasure_blocked') void refreshPlan();
        updateConfirm();
      });
  });

  return { refreshPlan, refreshClosed, syncProof };
}
