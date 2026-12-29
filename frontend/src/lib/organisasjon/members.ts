/**
 * Company members table, government-access badges, invitations list, and invite form.
 */

import { ApiError, changeMemberRole, governmentLoginStartUrl, type Invitation, inviteMember, listInvitations, listMembers, type Member, removeMember, resendInvitation, revokeInvitation } from '../api';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate } from '../format';
import { t } from '../i18n';
import { canInCompany, isTestCompany } from '../session';
import { clearActiveCompany } from '../tenant';
import { ROLES, cell, roleLabel, type OrgContext } from './state';

export function createMembers(ctx: OrgContext) {
  const inviteStatus = el<HTMLParagraphElement>('#invite-status');
  // Here was a <select> for switching account. Gone with the account itself:
  // see the note where showOrganization used to be, further down.
  const memberBody = el<HTMLTableSectionElement>('#members');
  const invitationBody = el<HTMLTableSectionElement>('#invitations');

  // --- Tilgang til regnskapet ----------------------------------------------------

  // Here lived showOrganization, deltNavn and navnHjelp: the Organisasjonen
  // card, its name with a pencil, and the warning for a name the account shared
  // with one of its own companies.
  //
  // All three are gone with the card. The account is not something a person
  // looks at any more: its members, its invitations and its subscription are
  // the company's (`selskapFelter` above, and the Tilgang section below), and
  // its *name* was the thing that made this page read like a leak. An account
  // is routinely called after the first company set up under it, so with two
  // companies on one account the card said one company's name while the header
  // said the other's, and there was nothing on screen to tell the two kinds of
  // name apart. Warning about the collision was a plaster; not showing an
  // account at all is the fix. See docs/company-isolation.md.

  let membersLoadSeq = 0;

  function clearInviteLink(): void {
    const link = document.querySelector<HTMLInputElement>('#invite-link');
    const linkBox = document.querySelector<HTMLDivElement>('#invite-link-box');
    if (link !== null) link.value = '';
    if (linkBox !== null) show(linkBox, false);
  }

  function renderMembers(members: Member[]): void {
    memberBody.replaceChildren();
    for (const member of members) {
      const row = document.createElement('tr');

      const who = document.createElement('td');
      const fullNameSpan = document.createElement('span');
      fullNameSpan.dataset.noTranslate = 'true';
      fullNameSpan.textContent = member.full_name;
      who.append(fullNameSpan);
      if (member.is_self) {
        const you = document.createElement('span');
        you.className = 'org-deg';
        you.textContent = '(deg)';
        who.append(' ', you);
      }

      const role = document.createElement('td');
      if (ctx.mayManage()) {
        const select = document.createElement('select');
        select.className = 'role';
        select.setAttribute(
          'aria-label',
          t(`Rolle for ${member.full_name}`, `Role for ${member.full_name}`),
        );
        for (const [value, label] of ROLES) {
          const node = document.createElement('option');
          node.value = value;
          node.textContent = label;
          node.selected = value === member.role;
          select.append(node);
        }
        select.addEventListener('change', () => {
          if (!ctx.mayManage() || ctx.state.selskap === null) {
            select.value = member.role;
            return;
          }
          const companyId = ctx.state.selskap.id;
          select.disabled = true;
          void changeMemberRole(companyId, member.user_id, select.value)
            .then(() => {
              if (ctx.state.selskap?.id !== companyId) return undefined;
              return refreshAfterWrite(
                refresh,
                ctx.pageStatus,
                t('Rollen er oppdatert.', 'Role updated.'),
              );
            })
            .catch((error: unknown) => {
              if (ctx.state.selskap?.id !== companyId) return;
              // The server refused: the last owner, or granting owner as an
              // admin. Put the select back so it never shows a role that is
              // not the one in force.
              select.value = member.role;
              ctx.report(error, 'Rollen kunne ikke endres.');
            })
            .finally(() => {
              select.disabled = false;
            });
        });
        role.append(select);
      } else {
        role.textContent = roleLabel(member.role);
      }

      const actions = document.createElement('td');
      if (ctx.mayManage() || member.is_self) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn-link';
        button.textContent = member.is_self ? 'Gi fra deg tilgangen' : 'Fjern';
        button.addEventListener('click', () => {
          void leave(member, button);
        });
        actions.append(button);
      }

      const emailCell = cell(member.email);
      emailCell.dataset.noTranslate = 'true';
      row.append(who, emailCell, role, governmentCell(member), actions);
      memberBody.append(row);
    }
  }

  /**
   * Whether this colleague has shown who they are, and the way to do it.
   *
   * Only for yourself is there a button: linking is a personal ID-porten login
   * and nobody can do it on somebody else's behalf. For everybody else the
   * cell is a statement, and the honest one for an unlinked colleague is that
   * they have not, rather than a prompt to nag them from here.
   *
   * The name is shown when ID-porten gave one and it differs from the account's
   * own, because that difference is exactly what makes the register's board
   * list resolvable.
   */
  function governmentCell(member: Member): HTMLTableCellElement {
    const td = document.createElement('td');
    if (member.government_linked) {
      const mark = document.createElement('span');
      mark.className = 'org-tilgang org-tilgang-bekreftet';
      mark.textContent = 'Bekreftet';
      mark.title =
        member.government_verified_at === null
          ? 'Har logget inn med ID-porten.'
          : `Sist bekreftet ${isoDate(member.government_verified_at.slice(0, 10))}.`;
      td.append(mark);
      if (member.government_name !== null && member.government_name !== member.full_name) {
        const name = document.createElement('span');
        name.className = 'org-tilgang-detalj';
        name.dataset.noTranslate = 'true';
        name.textContent = member.government_name;
        td.append(name);
      }
      return td;
    }

    if (!member.is_self) {
      const nothing = document.createElement('span');
      nothing.className = 'org-tilgang org-tilgang-ingen';
      nothing.textContent = 'Ikke koblet';
      td.append(nothing);
      return td;
    }

    const link = document.createElement('a');
    link.className = 'btn-link';
    link.textContent = 'Koble til ID-porten';
    link.href = governmentLoginStartUrl('/organisasjon/', 'identitet');
    td.append(link);
    const why = document.createElement('span');
    why.className = 'org-tilgang-detalj';
    why.textContent = 'Da vet vi hvem du er i styret.';
    td.append(why);
    return td;
  }

  async function leave(member: Member, trigger: HTMLButtonElement): Promise<void> {
    if (trigger.disabled || ctx.state.selskap === null) return;
    if (!member.is_self && !ctx.mayManage()) return;
    const question = member.is_self
      ? t(
          'Gi fra deg tilgangen til dette regnskapet? Du kommer ikke inn i det igjen uten en ny invitasjon.',
          'Give up your access to this company? You will not be able to regain access without a new invitation.',
        )
      : t(
          `Fjerne ${member.full_name} sin tilgang til dette regnskapet?`,
          `Remove ${member.full_name}'s access to this company?`,
        );
    if (!window.confirm(question)) return;
    const companyId = ctx.state.selskap.id;
    trigger.disabled = true;
    try {
      await removeMember(companyId, member.user_id);
      if (member.is_self) {
        // Clear stored active company before leaving so the next page never
        // pre-paints the company the caller just gave up access to.
        clearActiveCompany();
        window.location.href = '/';
        return;
      }
      if (ctx.state.selskap?.id !== companyId) return;
      await refreshAfterWrite(
        refresh,
        ctx.pageStatus,
        t(`${member.full_name} er fjernet fra selskapet.`, `${member.full_name} removed from the company.`),
      );
    } catch (error: unknown) {
      trigger.disabled = false;
      if (ctx.state.selskap?.id === companyId) {
        ctx.report(error, 'Medlemmet kunne ikke fjernes.');
      }
    }
  }

  function renderInvitations(invitations: Invitation[]): void {
    invitationBody.replaceChildren();
    for (const invitation of invitations) {
      const row = document.createElement('tr');

      // Name over address when there is one: an invitation sent from the board
      // list is about a person, and «Andreas Edvardsen Lindeman» is what an
      // administrator recognises. The address stays, because it is what the
      // invitation actually grants against.
      const who = document.createElement('td');
      if (invitation.full_name !== null) {
        const name = document.createElement('span');
        name.className = 'org-roller-navn';
        name.dataset.noTranslate = 'true';
        name.textContent = invitation.full_name;
        who.append(name);
      }
      const address = document.createElement('span');
      address.className = invitation.full_name === null ? '' : 'org-roller-orgnr';
      address.dataset.noTranslate = 'true';
      address.textContent = invitation.email;
      who.append(address);

      const actions = document.createElement('td');
      // Sending again is the ordinary repair for a message that never arrived,
      // and it was not possible before: only the token's hash is stored, so the
      // link could not be looked up and the whole invitation had to be redone.
      const again = document.createElement('button');
      again.type = 'button';
      again.className = 'btn-link';
      again.textContent = 'Send på nytt';
      again.addEventListener('click', () => {
        if (again.disabled || !ctx.mayManage() || ctx.state.selskap === null) return;
        const companyId = ctx.state.selskap.id;
        again.disabled = true;
        void resendInvitation(companyId, invitation.id)
          .then((sent) => {
            if (ctx.state.selskap?.id !== companyId) return undefined;
            const msg = reportInvitationSend(sent, {
              ok: `Invitasjonen er sendt på nytt til ${sent.email}.`,
              failed: `Vi fikk ikke sendt e-posten til ${sent.email} på nytt.`,
            });
            return refreshSafely(refresh, () =>
              setStatus(inviteStatus, refreshFailedNotice(msg.text), msg.tone),
            );
          })
          .catch((error: unknown) => {
            if (ctx.state.selskap?.id === companyId) {
              ctx.report(error, 'Invitasjonen kunne ikke sendes på nytt.');
            }
          })
          .finally(() => {
            again.disabled = false;
          });
      });
      const withdraw = document.createElement('button');
      withdraw.type = 'button';
      withdraw.className = 'btn-link';
      withdraw.textContent = 'Trekk tilbake';
      withdraw.addEventListener('click', () => {
        if (withdraw.disabled || !ctx.mayManage() || ctx.state.selskap === null) return;
        const companyId = ctx.state.selskap.id;
        withdraw.disabled = true;
        void revokeInvitation(companyId, invitation.id)
          .then(() => {
            if (ctx.state.selskap?.id !== companyId) return undefined;
            return refreshAfterWrite(
              refresh,
              ctx.pageStatus,
              t(`Invitasjonen til ${invitation.email} er trukket tilbake.`, `Invitation to ${invitation.email} withdrawn.`),
            );
          })
          .catch((error: unknown) => {
            withdraw.disabled = false;
            if (ctx.state.selskap?.id === companyId) {
              ctx.report(error, 'Invitasjonen kunne ikke trekkes tilbake.');
            }
          });
      });
      actions.append(again, withdraw);

      const inviterCell = cell(invitation.invited_by ?? 'Ukjent');
      if (invitation.invited_by !== null) inviterCell.dataset.noTranslate = 'true';
      row.append(
        who,
        cell(roleLabel(invitation.role)),
        inviterCell,
        cell(isoDate(invitation.expires_at.slice(0, 10))),
        actions,
      );
      invitationBody.append(row);
    }
    // A heading with nothing under it is a question about something that is not
    // happening. The card appears when there is an invitation to show.
    show(el('#invitations-card'), invitations.length > 0);
  }

  async function refresh(): Promise<void> {
    const company = ctx.state.selskap;
    if (company === null || !canInCompany(company, 'member:read')) {
      membersLoadSeq += 1;
      memberBody.replaceChildren();
      invitationBody.replaceChildren();
      clearInviteLink();
      show(el('#invitations-card'), false);
      return;
    }
    const seq = ++membersLoadSeq;
    const companyId = company.id;
    const isTest = isTestCompany(company);
    const members = await listMembers(companyId);
    if (seq !== membersLoadSeq || ctx.state.selskap?.id !== companyId) return;
    renderMembers(members);
    if (ctx.mayManage() && !isTest) {
      const invitations = await listInvitations(companyId);
      if (seq !== membersLoadSeq || ctx.state.selskap?.id !== companyId) return;
      renderInvitations(invitations);
    } else {
      invitationBody.replaceChildren();
      clearInviteLink();
      show(el('#invitations-card'), false);
    }
    if (isTest) {
      show(el('#invite-vis'), false);
      show(el('#invite'), false);
      clearInviteLink();
      setStatus(
        inviteStatus,
        t(
          'Invitasjoner er deaktivert for testforetak. Testforetak er personlige øvingsregnskap og kan slettes med en gang.',
          'Invitations are disabled for test companies. Test companies are personal practice books and can be deleted immediately.',
        ),
        'ok',
      );
    }
    if (ctx.state.selskap?.id === companyId) {
      await ctx.actions.loadStoredRegister(ctx.state.selskap);
    }
  }

  /**
   * Open the invite panel, for a person the register named or for nobody yet.
   *
   * The form asks for an address and a role, and never for a name: the name is
   * a label on the invitation, and asking for one turned "give my colleague
   * access" into a form with something to fill in first.
   *
   * The board list is the one place a name exists before the invitation does,
   * so it is the one place that carries one. It goes into the hidden field and
   * onto the screen as `#invite-for`, and the cursor goes to the address,
   * because that is the one thing the register cannot tell us. Opened from
   * anywhere else the field is cleared, so a name from an abandoned invitation
   * cannot ride along on the next one.
   */
  function openInvite(fullName?: string): void {
    if (!ctx.mayManage() || isTestCompany(ctx.state.selskap)) return;
    ctx.actions.setActiveOrgTab('tilgang', { updateHash: true });
    const form = el<HTMLFormElement>('#invite-form');
    const nameField = form.querySelector<HTMLInputElement>('[name="full_name"]');
    const emailField = form.querySelector<HTMLInputElement>('[name="email"]');
    const forWhom = el<HTMLParagraphElement>('#invite-for');

    setStatus(inviteStatus, '');
    clearInviteLink();
    if (nameField !== null) nameField.value = fullName ?? '';
    if (fullName !== undefined) {
      forWhom.textContent = `Invitasjon til ${fullName}, fra styret i Enhetsregisteret.`;
    }
    show(forWhom, fullName !== undefined);
    show(el('#invite'), true);
    show(el('#invite-vis'), false);
    emailField?.focus();
    // The panel sits under the member table and the register list is further
    // down the page, so an invitation started from a board row would otherwise
    // open somewhere the reader is not looking.
    el('#invite').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  /**
   * Say whether the message went out, and offer the link only when it did not.
   *
   * Shared by the first send and by "send again", so the two cannot drift into
   * saying different things about the same outcome. The link is a fallback, not
   * the result: when the email arrived, showing it invites somebody to send a
   * second copy of a message already sitting in an inbox.
   */
  function reportInvitationSend(
    invitation: Invitation,
    words: { ok: string; failed: string },
  ): { text: string; tone: 'ok' | 'error' } {
    const linkBox = el<HTMLDivElement>('#invite-link-box');
    const link = el<HTMLInputElement>('#invite-link');
    const sent = invitation.email_sent === true;
    // Lenken uansett, se merknaden over #invite-link-box: «sendt» betyr levert
    // til Cloudflare, ikke at den kom fram.
    if (invitation.invite_url !== null) {
      link.value = invitation.invite_url;
      show(el('#invite-link-ikke-sendt'), !sent);
      show(el('#invite-link-sendt'), sent);
      show(el('#invite'), true);
      show(linkBox, true);
    } else {
      link.value = '';
      show(linkBox, false);
    }
    const text = sent ? words.ok : words.failed;
    const tone: 'ok' | 'error' = sent ? 'ok' : 'error';
    setStatus(inviteStatus, text, tone);
    return { text, tone };
  }

  function wireInviteForm(): void {
    const form = el<HTMLFormElement>('#invite-form');
    const submit = el<HTMLButtonElement>('#invite-submit');
    const panel = el<HTMLDivElement>('#invite');
    const open = el<HTMLButtonElement>('#invite-vis');
    const linkBox = el<HTMLDivElement>('#invite-link-box');
    const link = el<HTMLInputElement>('#invite-link');

    link.setAttribute('aria-label', t('Invitasjonslenke', 'Invitation link'));
    window.addEventListener('pagehide', clearInviteLink);

    open.addEventListener('click', () => openInvite());
    el<HTMLButtonElement>('#invite-avbryt').addEventListener('click', () => {
      form.reset();
      clearInviteLink();
      show(el('#invite-for'), false);
      setStatus(inviteStatus, '');
      show(panel, false);
      show(open, ctx.mayManage() && !isTestCompany(ctx.state.selskap));
    });

    el<HTMLButtonElement>('#copy-link').addEventListener('click', () => {
      void navigator.clipboard.writeText(link.value).then(
        () => setStatus(inviteStatus, 'Lenken er kopiert.', 'ok'),
        // Clipboard access can be refused; selecting the text still works.
        () => link.select(),
      );
    });

    const roleSelect = form.querySelector<HTMLSelectElement>('#invite-role-select');
    const portalWrap = el<HTMLElement>('#invite-portal-wrap');
    const syncPortalVisibility = () => {
      show(portalWrap, roleSelect?.value === 'ansatt');
    };
    roleSelect?.addEventListener('change', syncPortalVisibility);
    syncPortalVisibility();

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (submit.disabled || !ctx.mayManage() || isTestCompany(ctx.state.selskap) || ctx.state.selskap === null) {
        return;
      }
      const companyId = ctx.state.selskap.id;
      const data = new FormData(form);
      const email = String(data.get('email') ?? '').trim();
      const fullName = String(data.get('full_name') ?? '').trim();
      const role = String(data.get('role') ?? 'member');
      const rawPortal = String(data.get('portal') ?? '');
      const portal =
        role === 'ansatt' && (rawPortal === 'timelister' || rawPortal === 'ansatt')
          ? rawPortal
          : undefined;
      submit.disabled = true;
      setStatus(inviteStatus, '');
      void inviteMember(
        companyId,
        email,
        role,
        fullName === '' ? null : fullName,
        portal ? { portal } : undefined,
      )
        .then((invitation) => {
          if (ctx.state.selskap?.id !== companyId) return undefined;
          const msg = reportInvitationSend(invitation, {
            ok: `Invitasjonen er sendt til ${invitation.email}.`,
            failed: `Invitasjonen for ${invitation.email} er opprettet, men e-posten gikk ikke ut.`,
          });
          form.reset();
          syncPortalVisibility();
          show(el('#invite-for'), false);
          return refreshSafely(refresh, () =>
            setStatus(inviteStatus, refreshFailedNotice(msg.text), msg.tone),
          );
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== companyId) return;
          setStatus(
            inviteStatus,
            error instanceof ApiError ? error.message : 'Invitasjonen ble ikke opprettet.',
          );
        })
        .finally(() => {
          submit.disabled = false;
        });
    });
  }

  return {
    refresh,
    openInvite,
    wireInviteForm,
  };
}
