/**
 * DOM table renderers for `/hr/` (Personalmapper, Arbeidsavtaler, Sjekklister,
 * Kurs og sertifikater, Utstyrsregister).
 *
 * Extracted from `src/pages/hr.astro` so the page stays modular, employee and
 * entity names always carry `data-no-translate`, and row-level action buttons
 * lock sibling buttons during in-flight writes.
 */

import { ApiError, type Employee } from '../api';
import {
  deleteHrCertificate,
  deleteHrChecklistItem,
  deleteHrContract,
  deleteHrEquipment,
  fetchHrContractPdf,
  updateHrChecklistItem,
  updateHrContract,
  updateHrEquipment,
  type HrCertificate,
  type HrChecklistItem,
  type HrContract,
  type HrEquipment,
  type HrProfile,
} from '../api_hr';
import { refreshAfterWrite } from '../async_guards';
import { el, setStatus, show, tableCell as cell } from '../dom';
import { formatDecimalInput, isoDate, kroner, todayIso } from '../format';
import {
  certificateExpiryMeta,
  checklistProgress,
  contractStatusMeta,
  contractTypeLabel,
} from '../hr';
import { t, translateText } from '../i18n';
import { setRowButtonsDisabled, triggerPdfDownload } from './forms';

function noTranslateCell(text: string, style?: boolean | string): HTMLTableCellElement {
  const td = cell(text, style);
  td.dataset.noTranslate = '';
  return td;
}

export function renderProfilesTable(params: {
  employees: readonly Employee[];
  profiles: readonly HrProfile[];
  writable: boolean;
  onEdit: (emp: Employee, prof?: HrProfile) => void;
}): void {
  const byEmp = new Map<number, HrProfile>();
  for (const p of params.profiles) byEmp.set(p.employee_id, p);

  const tbody = el('#profiles-body');
  tbody.replaceChildren(
    ...params.employees.map((emp) => {
      const prof = byEmp.get(emp.id);
      const tr = document.createElement('tr');

      const titleTd = document.createElement('td');
      if (prof?.job_title || prof?.department_name) {
        titleTd.dataset.noTranslate = '';
        titleTd.textContent = prof.job_title
          ? `${prof.job_title}${prof.department_name ? ` · ${prof.department_name}` : ''}`
          : (prof.department_name ?? '');
      } else {
        titleTd.textContent = t('Ikke utfylt', 'Not filled in');
      }

      const managerTd = prof?.manager_name
        ? noTranslateCell(prof.manager_name)
        : cell('–');

      const kinTd = document.createElement('td');
      if (prof?.next_of_kin_name) {
        kinTd.dataset.noTranslate = '';
        kinTd.textContent = `${prof.next_of_kin_name}${prof.next_of_kin_relation ? ` (${prof.next_of_kin_relation})` : ''}${prof.next_of_kin_phone ? ` · ${prof.next_of_kin_phone}` : ''}`;
      } else {
        kinTd.textContent = t('Ikke registrert', 'Not registered');
      }

      const noticeProb = prof
        ? t(
            `${prof.notice_period_months} mnd oppsigelse${prof.probation_end_date ? ` · prøvetid til ${isoDate(prof.probation_end_date)}` : ''}`,
            `${prof.notice_period_months} mo. notice${prof.probation_end_date ? ` · probation until ${isoDate(prof.probation_end_date)}` : ''}`,
          )
        : t('Standard 3 mnd', 'Default 3 months');

      tr.append(
        noTranslateCell(`${emp.full_name} (${emp.fnr_masked})`),
        titleTd,
        managerTd,
        kinTd,
        cell(noticeProb),
      );

      const actTd = document.createElement('td');
      if (params.writable) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-ghost btn-small';
        btn.textContent = t('Endre personalmappe', 'Edit personnel file');
        btn.addEventListener('click', () => params.onEdit(emp, prof));
        actTd.append(btn);
      }
      tr.append(actTd);
      return tr;
    }),
  );
  show(el('#profiles-wrap'), params.employees.length > 0);
  show(el('#profiles-empty'), params.employees.length === 0);
}

export function renderContractsTable(params: {
  companyId: number;
  contracts: readonly HrContract[];
  writable: boolean;
  statusEl: HTMLElement;
  onRefreshAll: () => Promise<void>;
}): void {
  const tbody = el('#contracts-body');
  tbody.replaceChildren(
    ...params.contracts.map((ct) => {
      const tr = document.createElement('tr');
      const st = contractStatusMeta(ct.status);
      const statusTd = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.dataset.tone = st.tone;
      badge.textContent = translateText(st.label);
      statusTd.append(badge);

      const titleCell = document.createElement('td');
      const titleSpan = document.createElement('span');
      titleSpan.dataset.noTranslate = '';
      titleSpan.textContent = ct.title;
      titleCell.append(
        titleSpan,
        document.createTextNode(` · ${translateText(contractTypeLabel(ct.contract_type))}`),
      );

      const periodCell = document.createElement('td');
      const periodRange = ct.end_date
        ? `${isoDate(ct.start_date)} – ${isoDate(ct.end_date)}`
        : `${isoDate(ct.start_date)} ${t('(løpende)', '(permanent)')}`;
      const workplaceSpan = document.createElement('span');
      workplaceSpan.dataset.noTranslate = '';
      workplaceSpan.textContent = ct.workplace;
      periodCell.append(
        document.createTextNode(`${periodRange} · `),
        workplaceSpan,
        document.createTextNode(
          t(
            ` (${formatDecimalInput(ct.weekly_hours)} t/uke)`,
            ` (${formatDecimalInput(ct.weekly_hours)} h/week)`,
          ),
        ),
      );

      const pay = ct.monthly_salary
        ? t(`${kroner(ct.monthly_salary)}/mnd`, `${kroner(ct.monthly_salary)}/mo`)
        : ct.hourly_rate
          ? t(`${kroner(ct.hourly_rate)}/time`, `${kroner(ct.hourly_rate)}/h`)
          : t('Etter avtale', 'By agreement');

      tr.append(noTranslateCell(ct.employee_name), titleCell, periodCell, cell(pay), statusTd);

      const actTd = document.createElement('td');
      const wrap = document.createElement('span');
      wrap.className = 'table-actions';

      const pdfBtn = document.createElement('button');
      pdfBtn.type = 'button';
      pdfBtn.className = 'btn btn-ghost btn-small';
      pdfBtn.textContent = t('Last ned PDF', 'Download PDF');
      pdfBtn.addEventListener('click', () => {
        if (pdfBtn.disabled) return;
        pdfBtn.disabled = true;
        setStatus(params.statusEl, '');
        void fetchHrContractPdf(params.companyId, ct.id)
          .then((blob) => triggerPdfDownload(blob, `arbeidsavtale-${ct.id}.pdf`))
          .catch((err: unknown) => {
            setStatus(
              params.statusEl,
              err instanceof ApiError
                ? err.message
                : t(
                    'Klarte ikke å laste ned arbeidsavtale.',
                    'Could not download the employment contract.',
                  ),
            );
          })
          .finally(() => {
            pdfBtn.disabled = false;
          });
      });
      wrap.append(pdfBtn);

      if (params.writable) {
        const runContractMutation = (
          action: () => Promise<unknown>,
          successMsg: string,
          errorFallback: string,
        ): void => {
          setRowButtonsDisabled(wrap, true);
          setStatus(params.statusEl, '');
          void action()
            .then(() => refreshAfterWrite(params.onRefreshAll, params.statusEl, successMsg))
            .catch((err: unknown) => {
              setRowButtonsDisabled(wrap, false);
              setStatus(params.statusEl, err instanceof ApiError ? err.message : errorFallback);
            });
        };

        if (ct.status === 'utkast') {
          const sendBtn = document.createElement('button');
          sendBtn.type = 'button';
          sendBtn.className = 'btn btn-ghost btn-small';
          sendBtn.textContent = t('Send til signering', 'Send for signature');
          sendBtn.addEventListener('click', () => {
            if (sendBtn.disabled) return;
            runContractMutation(
              () => updateHrContract(params.companyId, ct.id, { status: 'sendt' }),
              t(
                'Arbeidsavtalen er sendt til signering.',
                'Employment contract sent for signing.',
              ),
              t('Klarte ikke å oppdatere avtalestatus.', 'Could not update contract status.'),
            );
          });
          wrap.append(sendBtn);
        }

        if (ct.status === 'utkast' || ct.status === 'sendt') {
          const signBtn = document.createElement('button');
          signBtn.type = 'button';
          signBtn.className = 'btn btn-primary btn-small';
          signBtn.textContent = t('Marker signert', 'Mark signed');
          signBtn.addEventListener('click', () => {
            if (signBtn.disabled) return;
            runContractMutation(
              () => updateHrContract(params.companyId, ct.id, { status: 'signert' }),
              t(
                'Arbeidsavtalen er markert som signert.',
                'Employment contract marked as signed.',
              ),
              t('Klarte ikke å markere som signert.', 'Could not mark contract as signed.'),
            );
          });
          wrap.append(signBtn);
        }

        if (ct.status === 'signert') {
          const endBtn = document.createElement('button');
          endBtn.type = 'button';
          endBtn.className = 'btn btn-ghost btn-small';
          endBtn.textContent = t('Avslutt', 'Terminate');
          endBtn.addEventListener('click', () => {
            if (endBtn.disabled) return;
            runContractMutation(
              () => updateHrContract(params.companyId, ct.id, { status: 'avsluttet' }),
              t('Arbeidsavtalen er avsluttet.', 'Employment contract ended.'),
              t('Klarte ikke å avslutte avtalen.', 'Could not terminate the contract.'),
            );
          });
          wrap.append(endBtn);
        }

        if (ct.status === 'utkast') {
          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = t('Slett', 'Delete');
          delBtn.addEventListener('click', () => {
            if (delBtn.disabled) return;
            runContractMutation(
              () => deleteHrContract(params.companyId, ct.id),
              t('Utkastet er slettet.', 'Draft deleted.'),
              t('Klarte ikke å slette utkastet.', 'Could not delete the draft.'),
            );
          });
          wrap.append(delBtn);
        }
      }

      actTd.append(wrap);
      tr.append(actTd);
      return tr;
    }),
  );
  show(el('#contracts-wrap'), params.contracts.length > 0);
  show(el('#contracts-empty'), params.contracts.length === 0);
}

export function renderChecklistTable(params: {
  companyId: number;
  items: readonly HrChecklistItem[];
  writable: boolean;
  statusEl: HTMLElement;
  onRefresh: () => Promise<void>;
}): void {
  const prog = checklistProgress(params.items);
  el('#checklist-progress-badge').textContent =
    prog.total > 0
      ? t(
          `Fullført ${prog.done} av ${prog.total} (${prog.percent} %)`,
          `Completed ${prog.done} of ${prog.total} (${prog.percent}%)`,
        )
      : t('Ingen punkter', 'No items');

  const tbody = el('#checklist-body');
  tbody.replaceChildren(
    ...params.items.map((item) => {
      const tr = document.createElement('tr');
      const cbTd = document.createElement('td');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = item.completed;
      cb.disabled = !params.writable;
      cb.setAttribute(
        'aria-label',
        t(`Marker «${item.title}» som fullført`, `Mark "${item.title}" as completed`),
      );
      cb.addEventListener('change', () => {
        if (!params.writable) return;
        cb.disabled = true;
        void updateHrChecklistItem(params.companyId, item.id, { completed: cb.checked })
          .then(() =>
            refreshAfterWrite(
              params.onRefresh,
              params.statusEl,
              cb.checked
                ? t('Oppgaven er markert som fullført.', 'Task marked as completed.')
                : t('Oppgaven er åpnet igjen.', 'Task reopened.'),
            ),
          )
          .catch((err: unknown) => {
            cb.checked = !cb.checked;
            setStatus(
              params.statusEl,
              err instanceof ApiError
                ? err.message
                : t('Klarte ikke å oppdatere oppgaven.', 'Could not update the task.'),
            );
          })
          .finally(() => {
            cb.disabled = !params.writable;
          });
      });
      cbTd.append(cb);

      const titleTd = cell(item.title, item.completed ? 'task-done' : undefined);
      const empTd = noTranslateCell(item.employee_name);
      const dueTd = cell(item.due_date ? isoDate(item.due_date) : '–');
      const actTd = document.createElement('td');
      if (params.writable) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small';
        delBtn.textContent = t('Slett', 'Delete');
        delBtn.addEventListener('click', () => {
          if (delBtn.disabled) return;
          delBtn.disabled = true;
          void deleteHrChecklistItem(params.companyId, item.id)
            .then(() =>
              refreshAfterWrite(
                params.onRefresh,
                params.statusEl,
                t('Oppgaven er slettet.', 'Task deleted.'),
              ),
            )
            .catch((err: unknown) => {
              delBtn.disabled = false;
              setStatus(
                params.statusEl,
                err instanceof ApiError
                  ? err.message
                  : t('Klarte ikke å slette oppgaven.', 'Could not delete the task.'),
              );
            });
        });
        actTd.append(delBtn);
      }
      tr.append(cbTd, titleTd, empTd, dueTd, actTd);
      return tr;
    }),
  );

  show(el('#checklist-wrap'), params.items.length > 0);
  show(el('#checklist-empty'), params.items.length === 0);
}

export function renderCertificatesTable(params: {
  companyId: number;
  certificates: readonly HrCertificate[];
  writable: boolean;
  statusEl: HTMLElement;
  onRefresh: () => Promise<void>;
}): void {
  const today = todayIso();
  const tbody = el('#certs-body');
  tbody.replaceChildren(
    ...params.certificates.map((cert) => {
      const tr = document.createElement('tr');
      const expMeta = certificateExpiryMeta(cert.expires_at, today);
      const statusTd = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.dataset.tone = expMeta.tone;
      badge.textContent = translateText(expMeta.label);
      statusTd.append(badge);

      const issuerParts = [
        cert.issuer,
        cert.certificate_number ? `Nr. ${cert.certificate_number}` : null,
      ].filter(Boolean);
      const issuerTd =
        issuerParts.length > 0 ? noTranslateCell(issuerParts.join(' · ')) : cell('–');

      tr.append(
        noTranslateCell(cert.employee_name),
        noTranslateCell(cert.name),
        issuerTd,
        cell(cert.expires_at ? isoDate(cert.expires_at) : t('Ingen', 'None')),
        statusTd,
      );

      const actTd = document.createElement('td');
      if (params.writable) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small';
        delBtn.textContent = t('Slett', 'Delete');
        delBtn.addEventListener('click', () => {
          if (delBtn.disabled) return;
          delBtn.disabled = true;
          void deleteHrCertificate(params.companyId, cert.id)
            .then(() =>
              refreshAfterWrite(
                params.onRefresh,
                params.statusEl,
                t('Sertifikatet er slettet.', 'Certificate deleted.'),
              ),
            )
            .catch((err: unknown) => {
              delBtn.disabled = false;
              setStatus(
                params.statusEl,
                err instanceof ApiError
                  ? err.message
                  : t('Klarte ikke å slette sertifikatet.', 'Could not delete the certificate.'),
              );
            });
        });
        actTd.append(delBtn);
      }
      tr.append(actTd);
      return tr;
    }),
  );
  show(el('#certs-wrap'), params.certificates.length > 0);
  show(el('#certs-empty'), params.certificates.length === 0);
}

export function renderEquipmentTable(params: {
  companyId: number;
  equipmentList: readonly HrEquipment[];
  writable: boolean;
  statusEl: HTMLElement;
  onRefresh: () => Promise<void>;
}): void {
  const tbody = el('#equip-body');
  tbody.replaceChildren(
    ...params.equipmentList.map((eq) => {
      const tr = document.createElement('tr');
      const itemLabel = eq.serial_number
        ? `${eq.item_name} (SN: ${eq.serial_number})`
        : eq.item_name;
      const retCell = document.createElement('td');
      if (eq.returned_on) {
        retCell.textContent = isoDate(eq.returned_on);
      } else {
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.dataset.tone = 'warning';
        badge.textContent = t('Utlevert', 'Handed out');
        retCell.append(badge);
      }
      tr.append(
        noTranslateCell(eq.employee_name),
        noTranslateCell(itemLabel),
        cell(isoDate(eq.handed_out_on)),
        retCell,
        cell(eq.value_nok ? kroner(eq.value_nok) : '–', 'num'),
      );

      const actTd = document.createElement('td');
      if (params.writable) {
        const wrap = document.createElement('span');
        wrap.className = 'table-actions';
        if (!eq.returned_on) {
          const retBtn = document.createElement('button');
          retBtn.type = 'button';
          retBtn.className = 'btn btn-primary btn-small';
          retBtn.textContent = t('Registrer innlevert', 'Mark returned');
          retBtn.addEventListener('click', () => {
            if (retBtn.disabled) return;
            const dateRaw = window.prompt(
              t('Innleveringsdato (ÅÅÅÅ-MM-DD):', 'Return date (YYYY-MM-DD):'),
              todayIso(),
            );
            const trimmed = dateRaw?.trim();
            if (!trimmed) return;
            setRowButtonsDisabled(wrap, true);
            setStatus(params.statusEl, '');
            void updateHrEquipment(params.companyId, eq.id, { returned_on: trimmed })
              .then(() =>
                refreshAfterWrite(
                  params.onRefresh,
                  params.statusEl,
                  t('Utstyret er registrert som innlevert.', 'Equipment marked as returned.'),
                ),
              )
              .catch((err: unknown) => {
                setRowButtonsDisabled(wrap, false);
                setStatus(
                  params.statusEl,
                  err instanceof ApiError
                    ? err.message
                    : t(
                        'Klarte ikke å registrere innlevering.',
                        'Could not record equipment return.',
                      ),
                );
              });
          });
          wrap.append(retBtn);
        }

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small';
        delBtn.textContent = t('Slett', 'Delete');
        delBtn.addEventListener('click', () => {
          if (delBtn.disabled) return;
          setRowButtonsDisabled(wrap, true);
          setStatus(params.statusEl, '');
          void deleteHrEquipment(params.companyId, eq.id)
            .then(() =>
              refreshAfterWrite(
                params.onRefresh,
                params.statusEl,
                t('Utstyrsposten er slettet.', 'Equipment entry deleted.'),
              ),
            )
            .catch((err: unknown) => {
              setRowButtonsDisabled(wrap, false);
              setStatus(
                params.statusEl,
                err instanceof ApiError
                  ? err.message
                  : t('Klarte ikke å slette utstyrsposten.', 'Could not delete the equipment entry.'),
              );
            });
        });
        wrap.append(delBtn);
        actTd.append(wrap);
      }
      tr.append(actTd);
      return tr;
    }),
  );
  show(el('#equip-wrap'), params.equipmentList.length > 0);
  show(el('#equip-empty'), params.equipmentList.length === 0);
}
