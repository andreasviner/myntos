/** «Slett KI-analysene»: everything KI has stored about the company, never the books. */

import { deleteCompanyKiAnalysisData } from '../api';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { errorText, whileBusy, type PageContext } from './build';

export function mountDelete(ctx: PageContext, kiOn: () => boolean, onDeleted: () => void): void {
  const section = el('#an-delete');
  const ask = el('#an-delete-ask');
  const confirm = el('#an-delete-confirm');
  const status = el('#an-delete-status');

  const open = (opened: boolean): void => {
    show(confirm, opened);
    show(ask, !opened);
  };

  show(section, ctx.canManage);
  ask.addEventListener('click', () => {
    clearStatus(status);
    open(true);
    el('#an-delete-cancel').focus();
  });
  el('#an-delete-cancel').addEventListener('click', () => {
    open(false);
    ask.focus();
  });
  el('#an-delete-submit').addEventListener('click', () => {
    clearStatus(status);
    void whileBusy(
      confirm,
      async () => {
        const { total } = await deleteCompanyKiAnalysisData(ctx.companyId);
        open(false);
        onDeleted();
        setStatus(status, deletedText(total, kiOn()), 'ok');
      },
      (error) =>
        setStatus(status, errorText(error, t('Vi fikk ikke slettet KI-analysene. Prøv igjen.', 'We could not delete the AI analyses. Try again.'))),
    );
  });
}

function deletedText(total: number, kiOn: boolean): string {
  if (total === 0) return t('Det var ingen lagrede KI-analyser å slette.', 'There were no stored AI analyses to delete.');
  const gone = t('Alle lagrede KI-analyser er slettet. Regnskapet er uendret.', 'All stored AI analyses are deleted. The books are unchanged.');
  return kiOn
    ? `${gone} ${t(
        'Så lenge KI er på, leses bilagene på nytt neste gang du åpner Analyse.',
        'As long as AI is on, the vouchers are read again the next time you open Analysis.',
      )}`
    : gone;
}
