/**
 * Sender-approval actions for Mottatt (`/innkommende/`):
 * - One-click approval from the proactive Søppelpost burst banner
 * - Approving an individual sender or domain from the mail detail panel
 *
 * Extracted from `pages/innkommende.astro` with concurrency guards and
 * `refreshSafely` error isolation so a post-commit list reload failure never
 * reports an already-approved sender as failed.
 */

import {
  ApiError,
  addApprovedEmailSender,
  getIncomingMail,
  type InboundEmailSettings,
  type IncomingMailDetail,
} from './api';
import { refreshFailedNotice, refreshSafely } from './async_guards';
import { clearStatus, el, setStatus } from './dom';
import { t } from './i18n';

export interface MottakSenderActionsDeps {
  pageStatus: HTMLParagraphElement;
  spamClusterStatus: HTMLParagraphElement;
  mailSecurityStatus: HTMLParagraphElement;
  mailSpamStatus: HTMLParagraphElement;
  getCompanyId: () => number;
  getEmailSettings: () => InboundEmailSettings | null;
  setEmailSettings: (next: InboundEmailSettings) => void;
  getSelectedMail: () => IncomingMailDetail | null;
  drawChannelCards: () => void;
  drawMailDetail: (doc: IncomingMailDetail) => void;
  refreshList: (append?: boolean) => Promise<void>;
}

export interface MottakSenderActions {
  approveFromClusterBanner(sender: string, triggerBtn: HTMLButtonElement): Promise<void>;
  approveSenderEntry(entry: string): Promise<void>;
}

export function createMottakSenderActions(deps: MottakSenderActionsDeps): MottakSenderActions {
  let approvingCluster = false;
  let approvingDetail = false;

  const approveFromClusterBanner = async (
    sender: string,
    triggerBtn: HTMLButtonElement,
  ): Promise<void> => {
    if (approvingCluster) return;
    approvingCluster = true;
    triggerBtn.disabled = true;
    clearStatus(deps.spamClusterStatus);
    try {
      const res = await addApprovedEmailSender(deps.getCompanyId(), {
        sender,
        move_spam_to_inbox: true,
      });
      deps.setEmailSettings(res.settings);
      deps.drawChannelCards();
      const message =
        res.rescued_from_spam === 1
          ? t(
              `Godkjente ${res.sender} og flyttet 1 e-post fra Søppelpost til Innboks.`,
              `Approved ${res.sender} and moved 1 email from Spam to Inbox.`,
            )
          : t(
              `Godkjente ${res.sender} og flyttet ${res.rescued_from_spam} e-poster fra Søppelpost til Innboks.`,
              `Approved ${res.sender} and moved ${res.rescued_from_spam} emails from Spam to Inbox.`,
            );
      const ok = await refreshSafely(() => deps.refreshList(false));
      setStatus(deps.pageStatus, ok ? message : refreshFailedNotice(message), 'ok');
    } catch (error: unknown) {
      setStatus(
        deps.spamClusterStatus,
        error instanceof ApiError
          ? error.message
          : t('Fikk ikke godkjent avsenderen.', 'Could not approve the sender.'),
      );
    } finally {
      approvingCluster = false;
      triggerBtn.disabled = false;
    }
  };

  const approveSenderEntry = async (entry: string): Promise<void> => {
    const selectedMail = deps.getSelectedMail();
    if (approvingDetail || deps.getEmailSettings() === null || selectedMail === null) return;
    const mailId = selectedMail.id;
    const approveBtn = el<HTMLButtonElement>('#approve-sender-btn');
    const domainBtn = el<HTMLButtonElement>('#approve-domain-btn');
    const spamApproveBtn = el<HTMLButtonElement>('#mail-spam-approve-btn');
    const spamRescueBtn = el<HTMLButtonElement>('#mail-spam-rescue-btn');
    approvingDetail = true;
    approveBtn.disabled = true;
    domainBtn.disabled = true;
    spamApproveBtn.disabled = true;
    spamRescueBtn.disabled = true;
    clearStatus(deps.mailSecurityStatus);
    clearStatus(deps.mailSpamStatus);
    try {
      const res = await addApprovedEmailSender(deps.getCompanyId(), {
        sender: entry,
        move_spam_to_inbox: true,
      });
      deps.setEmailSettings(res.settings);
      deps.drawChannelCards();
      const message =
        res.rescued_from_spam > 0
          ? res.rescued_from_spam === 1
            ? t(
                `La til ${res.sender} i godkjente avsendere og flyttet 1 e-post fra Søppelpost til Innboks.`,
                `Added ${res.sender} to approved senders and moved 1 email from Spam to Inbox.`,
              )
            : t(
                `La til ${res.sender} i godkjente avsendere og flyttet ${res.rescued_from_spam} e-poster fra Søppelpost til Innboks.`,
                `Added ${res.sender} to approved senders and moved ${res.rescued_from_spam} emails from Spam to Inbox.`,
              )
          : res.already_approved
            ? t(`${res.sender} var allerede godkjent.`, `${res.sender} was already approved.`)
            : t(`La til ${res.sender} i godkjente avsendere.`, `Added ${res.sender} to approved senders.`);
      const ok = await refreshSafely(async () => {
        await deps.refreshList();
        if (deps.getSelectedMail()?.id !== mailId) return;
        const refreshed = await getIncomingMail(deps.getCompanyId(), mailId);
        if (deps.getSelectedMail()?.id !== mailId) return;
        deps.drawMailDetail(refreshed);
      });
      if (deps.getSelectedMail()?.id !== mailId) return;
      setStatus(deps.mailSecurityStatus, ok ? message : refreshFailedNotice(message), 'ok');
    } catch (error: unknown) {
      if (deps.getSelectedMail()?.id !== mailId) return;
      setStatus(
        deps.mailSecurityStatus,
        error instanceof ApiError
          ? error.message
          : t('Fikk ikke lagret godkjent avsender.', 'Could not save approved sender.'),
      );
    } finally {
      approvingDetail = false;
      approveBtn.disabled = false;
      domainBtn.disabled = false;
      spamApproveBtn.disabled = false;
      spamRescueBtn.disabled = false;
    }
  };

  return { approveFromClusterBanner, approveSenderEntry };
}
