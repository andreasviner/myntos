/**
 * Active browser/device sessions list (`#innlogginger`) extracted from `/konto/`.
 */

import {
  ApiError,
  endAccountSession,
  endOtherAccountSessions,
  listAccountSessions,
  type AccountSession,
} from '../api';
import { clearStatus, el, setStatus, show } from '../dom';

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export interface KontoSessionsController {
  refresh(): Promise<void>;
}

export function mountKontoSessions(
  timeFormatter: Intl.DateTimeFormat,
): KontoSessionsController {
  const sessionStatus = el<HTMLParagraphElement>('#innlogging-status');
  const sessionList = el<HTMLUListElement>('#sesjoner');
  const endOthers = el<HTMLButtonElement>('#logg-ut-andre');

  function sessionRow(row: AccountSession): HTMLLIElement {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const device = document.createElement('span');
    device.className = 'enhet';
    device.textContent = row.device ?? 'Ukjent nettleser';
    text.append(device);
    if (row.current) {
      const here = document.createElement('span');
      here.className = 'her';
      here.textContent = 'Denne enheten';
      text.append(here);
    }
    const times = document.createElement('span');
    times.className = 'tider';
    times.textContent =
      `Logget inn ${timeFormatter.format(new Date(row.created_at))}, ` +
      `sist brukt ${timeFormatter.format(new Date(row.last_seen_at))}`;
    text.append(times);
    item.append(text);

    // Denne enheten logges ut med «Logg ut» øverst, som alle andre steder.
    if (!row.current) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-ghost btn-small';
      button.textContent = 'Logg ut';
      button.addEventListener('click', () => {
        if (button.disabled) return;
        button.disabled = true;
        void endAccountSession(row.id)
          .then(refresh)
          .catch((error: unknown) => {
            setStatus(sessionStatus, errorMessage(error, 'Vi fikk ikke logget ut enheten.'));
            button.disabled = false;
          });
      });
      item.append(button);
    }
    return item;
  }

  async function refresh(): Promise<void> {
    clearStatus(sessionStatus);
    try {
      const rows = await listAccountSessions();
      sessionList.replaceChildren(...rows.map(sessionRow));
      show(
        endOthers,
        rows.some((row) => !row.current),
      );
    } catch (error: unknown) {
      setStatus(sessionStatus, errorMessage(error, 'Vi fikk ikke hentet innloggingene.'));
    } finally {
      el('#innlogging-laster').hidden = true;
    }
  }

  endOthers.addEventListener('click', () => {
    if (endOthers.disabled) return;
    endOthers.disabled = true;
    void endOtherAccountSessions()
      .then(refresh)
      .then(() => {
        setStatus(sessionStatus, 'Alle andre enheter er logget ut.', 'ok');
      })
      .catch((error: unknown) => {
        setStatus(sessionStatus, errorMessage(error, 'Vi fikk ikke logget ut de andre enhetene.'));
      })
      .finally(() => {
        endOthers.disabled = false;
      });
  });

  return { refresh };
}
