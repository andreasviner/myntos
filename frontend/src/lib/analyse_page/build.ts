/** Node building and the few things every part of the Analyse page needs. */

import { ApiError } from '../api';
import type { Filters } from '../analyse_filters';
import { feedbackLink } from '../feedback';
import { openFeedbackDialog } from '../feedbackwidget';
import { t } from '../i18n';

/** What the parts of the page know about whose books these are and who is looking. */
export interface PageContext {
  companyId: number;
  today: string;
  /** May start readings and reports, confirm, dismiss and save topics. */
  canWrite: boolean;
  /** May turn KI on and delete what it has stored. */
  canManage: boolean;
  /** Ask a new question of the books, as a new step in the browser's history. */
  go(filters: Filters): void;
  /** Ask the same question again, after something behind the figures changed. */
  refresh(): void;
}

type Child = Node | string | null | undefined;

interface Props {
  class?: string;
  /** The company's own words, or a document's: shown as they are, never translated. */
  own?: boolean;
  data?: Record<string, string>;
  attrs?: Record<string, string>;
}

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Props = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (props.class !== undefined) node.className = props.class;
  if (props.own === true) node.setAttribute('data-no-translate', '');
  for (const [name, value] of Object.entries(props.data ?? {})) node.dataset[name] = value;
  for (const [name, value] of Object.entries(props.attrs ?? {})) node.setAttribute(name, value);
  node.append(...children.filter((child): child is Node | string => child !== null && child !== undefined));
  return node;
}

export function pressable(label: Child, className: string, onPress: (button: HTMLButtonElement) => void): HTMLButtonElement {
  const button = h('button', { class: className, attrs: { type: 'button' } }, label);
  button.addEventListener('click', () => onPress(button));
  return button;
}

export function linkTo(href: string, label: string, className?: string): HTMLAnchorElement {
  return h('a', { class: className, attrs: { href } }, label);
}

/**
 * Opens the feedback form with the run number attached as hidden debugging
 * context (never shown on the page or inside the visible input fields). With it
 * we can see which step went wrong, for as long as that is kept (30 days).
 */
export function reportProblem(runId: number): HTMLButtonElement {
  return pressable(t('Meld fra om feil', 'Report a problem'), 'btn-link', () => {
    const context = `kjøring #${runId}`;
    if (!openFeedbackDialog({ kind: 'bug', context })) {
      window.location.href = feedbackLink('', { kind: 'bug', page: '/analyse/', context });
    }
  });
}

/** What to tell somebody when a request failed: the backend's own words when it had any. */
export function errorText(error: unknown, otherwise: string): string {
  return error instanceof ApiError ? error.message : otherwise;
}

/**
 * Run `work` with the buttons in `scope` off, so nothing is sent twice. A
 * failure is given to `onError`, and the buttons come back.
 */
export async function whileBusy(
  scope: ParentNode,
  work: () => Promise<void>,
  onError: (error: unknown) => void,
): Promise<void> {
  const buttons = [...scope.querySelectorAll('button')].filter((button) => !button.disabled);
  for (const button of buttons) button.disabled = true;
  try {
    await work();
  } catch (error: unknown) {
    onError(error);
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

export function browserStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}
