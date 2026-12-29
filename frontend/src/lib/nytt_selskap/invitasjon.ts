/**
 * Step 3 optional colleague/accountant invitation controller for `/nytt-selskap/`.
 */

import { ApiError, inviteMember, type Company, type Invitation } from '../api';
import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { canInCompany } from '../session';

export function mountStep3Invitations(getCreatedCompany: () => Company | null): void {
  const invitasjonForm = el<HTMLFormElement>('#invitasjon-form');
  const invitasjonStatus = el<HTMLParagraphElement>('#invitasjon-status');
  const invitert = el<HTMLUListElement>('#invitert');
  const inviterKnapp = el<HTMLButtonElement>('#inviter');

  function tegnInvitasjon(invitation: Invitation): void {
    const row = document.createElement('li');
    const top = document.createElement('div');
    top.className = 'oppsett-invitert-topp';
    const address = document.createElement('span');
    address.className = 'oppsett-invitert-adresse';
    address.dataset.noTranslate = '';
    address.textContent = invitation.email;
    const answer = document.createElement('span');
    answer.className = 'oppsett-invitert-svar';
    answer.dataset.tone = invitation.email_sent === true ? 'ok' : 'nøytral';
    answer.textContent =
      invitation.email_sent === true
        ? t(
            'E-post sendt. Kommer den ikke fram, send lenken selv:',
            'Email sent. If it does not arrive, share the link yourself:',
          )
        : t(
            'Vi fikk ikke sendt e-posten. Send lenken selv:',
            'We could not send the email. Share the link yourself:',
          );
    top.append(address, answer);
    row.append(top);

    if (invitation.invite_url !== null && invitation.invite_url !== '') {
      const copyRow = document.createElement('div');
      copyRow.className = 'oppsett-kopirad';
      const field = document.createElement('input');
      field.type = 'text';
      field.readOnly = true;
      field.value = invitation.invite_url;
      field.setAttribute(
        'aria-label',
        t(`Invitasjonslenke for ${invitation.email}`, `Invitation link for ${invitation.email}`),
      );
      const copy = document.createElement('button');
      copy.type = 'button';
      copy.className = 'btn btn-ghost btn-small';
      copy.textContent = t('Kopier', 'Copy');
      copy.addEventListener('click', () => {
        if (navigator.clipboard?.writeText) {
          void navigator.clipboard.writeText(field.value).then(
            () => {
              copy.textContent = t('Kopiert', 'Copied');
            },
            () => field.select(),
          );
        } else {
          field.select();
        }
      });
      copyRow.append(field, copy);
      row.append(copyRow);
    }

    invitert.append(row);
    show(invitert, true);
  }

  invitasjonForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (inviterKnapp.disabled) return;
    const company = getCreatedCompany();
    if (company === null || !canInCompany(company, 'member:manage')) return;
    const companyId = company.id;
    const data = new FormData(invitasjonForm);
    const email = String(data.get('email') ?? '').trim();
    if (email === '') {
      setStatus(
        invitasjonStatus,
        t(
          'Skriv inn e-postadressen til personen du vil invitere.',
          'Enter the email address of the person you want to invite.',
        ),
      );
      el<HTMLInputElement>('input[name="email"]', invitasjonForm).focus();
      return;
    }
    inviterKnapp.disabled = true;
    setStatus(invitasjonStatus, '');
    void inviteMember(companyId, email, String(data.get('role') ?? 'member'))
      .then((invitation) => {
        if (getCreatedCompany()?.id !== companyId) return;
        tegnInvitasjon(invitation);
        invitasjonForm.reset();
        el<HTMLInputElement>('input[name="email"]', invitasjonForm).focus();
      })
      .catch((error: unknown) => {
        if (getCreatedCompany()?.id !== companyId) return;
        setStatus(
          invitasjonStatus,
          error instanceof ApiError
            ? error.message
            : t('Invitasjonen ble ikke opprettet.', 'The invitation was not created.'),
        );
      })
      .finally(() => {
        inviterKnapp.disabled = false;
      });
  });
}
