/**
 * Company members table, government-access badges, invitations list, and invite form.
 */

import { ApiError, changeMemberRole, governmentLoginStartUrl, type Invitation, inviteMember, listInvitations, listMembers, type Member, removeMember, resendInvitation, revokeInvitation } from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate } from '../format';
import { t } from '../i18n';
import { isTestCompany } from '../session';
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

  function renderMembers(members: Member[]): void {
    memberBody.replaceChildren();
    for (const member of members) {
      const row = document.createElement('tr');

      const who = document.createElement('td');
      who.textContent = member.full_name;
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
        for (const [value, label] of ROLES) {
          const node = document.createElement('option');
          node.value = value;
          node.textContent = label;
          node.selected = value === member.role;
          select.append(node);
        }
        select.addEventListener('change', () => {
          void changeMemberRole(ctx.bokene().id, member.user_id, select.value)
            .then(() => refresh())
            .catch((error: unknown) => {
              // The server refused: the last owner, or granting owner as an
              // admin. Put the select back so it never shows a role that is
              // not the one in force.
              select.value = member.role;
              ctx.report(error, 'Rollen kunne ikke endres.');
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
          void leave(member);
        });
        actions.append(button);
      }

      row.append(who, cell(member.email), role, governmentCell(member), actions);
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

  async function leave(member: Member): Promise<void> {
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
    try {
      await removeMember(ctx.bokene().id, member.user_id);
      if (member.is_self) {
        window.location.href = '/';
        return;
      }
      await refresh();
    } catch (error: unknown) {
      ctx.report(error, 'Medlemmet kunne ikke fjernes.');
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
        name.textContent = invitation.full_name;
        who.append(name);
      }
      const address = document.createElement('span');
      address.className = invitation.full_name === null ? '' : 'org-roller-orgnr';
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
        again.disabled = true;
        void resendInvitation(ctx.bokene().id, invitation.id)
          .then(async (sent) => {
            reportInvitationSend(sent, {
              ok: `Invitasjonen er sendt på nytt til ${sent.email}.`,
              failed: `Vi fikk ikke sendt e-posten til ${sent.email} på nytt.`,
            });
            await refresh();
          })
          .catch((error: unknown) => ctx.report(error, 'Invitasjonen kunne ikke sendes på nytt.'))
          .finally(() => {
            again.disabled = false;
          });
      });
      const withdraw = document.createElement('button');
      withdraw.type = 'button';
      withdraw.className = 'btn-link';
      withdraw.textContent = 'Trekk tilbake';
      withdraw.addEventListener('click', () => {
        void revokeInvitation(ctx.bokene().id, invitation.id)
          .then(() => refresh())
          .catch((error: unknown) => ctx.report(error, 'Invitasjonen kunne ikke trekkes tilbake.'));
      });
      actions.append(again, withdraw);

      row.append(
        who,
        cell(roleLabel(invitation.role)),
        cell(invitation.invited_by ?? 'Ukjent'),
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
    const isTest = isTestCompany(ctx.state.selskap);
    renderMembers(await listMembers(ctx.bokene().id));
    if (ctx.mayManage() && !isTest) renderInvitations(await listInvitations(ctx.bokene().id));
    else show(el('#invitations-card'), false);
    if (isTest) {
      show(el('#invite-vis'), false);
      show(el('#invite'), false);
      setStatus(
        inviteStatus,
        t(
          'Invitasjoner er deaktivert for testforetak. Testforetak er personlige øvingsregnskap og kan slettes med en gang.',
          'Invitations are disabled for test companies. Test companies are personal practice books and can be deleted immediately.',
        ),
        'ok',
      );
    }
    if (ctx.state.selskap !== null) await ctx.actions.loadStoredRegister(ctx.state.selskap);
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
    ctx.actions.setActiveOrgTab('tilgang', { updateHash: true });
    const form = el<HTMLFormElement>('#invite-form');
    const nameField = form.querySelector<HTMLInputElement>('[name="full_name"]');
    const emailField = form.querySelector<HTMLInputElement>('[name="email"]');
    const forWhom = el<HTMLParagraphElement>('#invite-for');

    setStatus(inviteStatus, '');
    show(el('#invite-link-box'), false);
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
  ): void {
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
      show(linkBox, false);
    }
    setStatus(inviteStatus, sent ? words.ok : words.failed, sent ? 'ok' : 'error');
  }

  function wireInviteForm(): void {
    const form = el<HTMLFormElement>('#invite-form');
    const submit = el<HTMLButtonElement>('#invite-submit');
    const panel = el<HTMLDivElement>('#invite');
    const open = el<HTMLButtonElement>('#invite-vis');
    const linkBox = el<HTMLDivElement>('#invite-link-box');
    const link = el<HTMLInputElement>('#invite-link');

    open.addEventListener('click', () => openInvite());
    el<HTMLButtonElement>('#invite-avbryt').addEventListener('click', () => {
      form.reset();
      show(linkBox, false);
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
        ctx.bokene().id,
        email,
        role,
        fullName === '' ? null : fullName,
        portal ? { portal } : undefined,
      )
        .then(async (invitation) => {
          reportInvitationSend(invitation, {
            ok: `Invitasjonen er sendt til ${invitation.email}.`,
            failed: `Invitasjonen for ${invitation.email} er opprettet, men e-posten gikk ikke ut.`,
          });
          form.reset();
          show(el('#invite-for'), false);
          await refresh();
        })
        .catch((error: unknown) => {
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
