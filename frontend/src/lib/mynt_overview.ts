/**
 * Mynt beside the question box on the signed-in overview.
 *
 * He stands still until somebody does something, answers it with something small,
 * and is still again. `home_mynt.ts` fetches this when the figures are in place,
 * and never for somebody who has asked for less motion.
 *
 * After minutes without a touch he finds something to do, and then he falls asleep.
 * That is only there for the one who happens to see it.
 */

import { ACTS } from './mynt_acts';
import type { Act } from './mynt_acts';
import { Actor } from './mynt_actor';
import type { KiWork } from './home_mynt';
import {
  ANSWER,
  ASLEEP,
  AT_EASE,
  CALCULATE,
  DOZE_OFF,
  FETCH_CALCULATOR,
  GREET,
  NOD,
  PEEK,
  WAKE_UP,
  leaning,
} from './mynt_overview_acts';
import { stage } from './mynt_stage';

/** The day he last waved, so that he does it once a day and not on every visit. */
const GREETED_KEY = 'myntos.mynt-vinket';
/** A pointer that only crosses him on its way elsewhere should not start him. */
const POINT_DELAY_MS = 120;
const BORED_AFTER_MS = 180_000;
const SLEEPY_AFTER_MS = 60_000;
const SLEEP_BREATH_MS = 60_000;

/** True the first time it is asked each day. Without storage he never waves by himself. */
function firstToday(): boolean {
  const now = new Date();
  const today = `${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}`;
  try {
    if (localStorage.getItem(GREETED_KEY) === today) return false;
    localStorage.setItem(GREETED_KEY, today);
    return localStorage.getItem(GREETED_KEY) === today;
  } catch {
    return false;
  }
}

/** How far along its line the caret is, in pixels. Good enough for a pair of eyes. */
function caretAlong(box: HTMLTextAreaElement, pen: CanvasRenderingContext2D | null): number {
  const style = getComputedStyle(box);
  const start = Number.parseFloat(style.paddingLeft) || 0;
  const room = box.clientWidth - start * 2;
  if (pen === null || room <= 0) return start;
  pen.font = style.font;
  const before = box.value.slice(0, box.selectionEnd);
  const line = before.slice(before.lastIndexOf('\n') + 1);
  return start + (pen.measureText(line).width % room);
}

export function startOverviewMynt(welcome: HTMLElement): (work: KiWork) => void {
  const svg = welcome.querySelector<SVGSVGElement>('[data-mynt-overview]');
  const area = svg?.parentElement;
  const box = welcome.querySelector<HTMLTextAreaElement>('#ki-home-input');
  if (!svg || !area || !box) return () => {};

  const mynt = new Actor({});
  const pen = document.createElement('canvas').getContext('2d');
  let work: KiWork = 'stopped';
  let asleep = false;
  let timer = 0;
  let pointing = 0;
  let tornDown = false;
  let filesObserver: MutationObserver | null = null;

  const clearTimer = (): void => {
    if (timer !== 0) {
      window.clearTimeout(timer);
      timer = 0;
    }
  };

  const clearSleepState = (): void => {
    if (!asleep) return;
    asleep = false;
    mynt.base = {};
    mynt.awakeMs = Actor.AWAKE_MS;
    delete svg.dataset.asleep;
  };

  const canWaitForQuiet = (): boolean =>
    !tornDown && !asleep && !document.hidden && shown.onScreen && work !== 'working';

  const teardown = (): void => {
    if (tornDown) return;
    tornDown = true;
    clearTimer();
    window.clearTimeout(pointing);
    pointing = 0;
    for (const event of ['pointermove', 'pointerdown', 'keydown', 'scroll']) {
      document.removeEventListener(event, touched, { capture: true });
    }
    document.removeEventListener('visibilitychange', onVisibilityChange);
    filesObserver?.disconnect();
    filesObserver = null;
    shown.stop();
  };

  const shown = stage(
    svg,
    area,
    mynt,
    () => {
      if (canWaitForQuiet()) waitForQuiet();
    },
    () => {
      clearTimer();
    },
  );

  const act = (what: Act, goesOn = false): void => {
    if (tornDown) return;
    mynt.play(what, goesOn);
    shown.wake();
  };

  // --- Minutes without a touch ---

  const wait = (then: () => void, ms: number): void => {
    clearTimer();
    if (!canWaitForQuiet()) return;
    timer = window.setTimeout(() => {
      timer = 0;
      if ('isConnected' in svg && !svg.isConnected) {
        teardown();
        return;
      }
      if (!canWaitForQuiet()) return;
      then();
    }, ms);
  };
  const waitForQuiet = (): void =>
    wait(() => {
      act(ACTS.faktura);
      wait(sleep, SLEEPY_AFTER_MS);
    }, BORED_AFTER_MS);
  const sleep = (): void => {
    clearTimer();
    asleep = true;
    mynt.look(null);
    mynt.base = ASLEEP;
    mynt.awakeMs = SLEEP_BREATH_MS;
    svg.dataset.asleep = '';
    act(DOZE_OFF);
  };
  const touched = (event?: Event): void => {
    if (tornDown) return;
    if ('isConnected' in svg && !svg.isConnected) {
      teardown();
      return;
    }
    // Browsers also report a pointer that lies still when the page moves under it.
    if (event instanceof PointerEvent && event.type === 'pointermove') {
      if (event.movementX === 0 && event.movementY === 0) return;
    }
    if (asleep) {
      clearSleepState();
      act(shown.onScreen ? WAKE_UP : AT_EASE);
    }
    waitForQuiet();
  };
  const onVisibilityChange = (): void => {
    if (tornDown) return;
    if ('isConnected' in svg && !svg.isConnected) {
      teardown();
      return;
    }
    if (document.hidden) clearTimer();
    else if (canWaitForQuiet()) waitForQuiet();
  };
  for (const event of ['pointermove', 'pointerdown', 'keydown', 'scroll']) {
    document.addEventListener(event, touched, { passive: true, capture: true });
  }
  document.addEventListener('visibilitychange', onVisibilityChange);

  // --- The question box ---

  const towards = (x: number, y: number): { x: number; y: number } => {
    const { left, top, width, height } = area.getBoundingClientRect();
    const [dx, dy] = [x - (left + width / 2), y - (top + height * 0.48)];
    const far = Math.hypot(dx, dy) || 1;
    return { x: dx / far, y: dy / far };
  };
  const follow = (): void => {
    touched();
    if (tornDown) return;
    const { left, top } = box.getBoundingClientRect();
    const at = towards(left + caretAlong(box, pen), top + 24);
    mynt.base = leaning(at.x);
    mynt.look(at);
    shown.wake();
  };
  box.addEventListener('focus', follow);
  box.addEventListener('input', follow);
  box.addEventListener('blur', () => {
    if (asleep || tornDown) return;
    mynt.base = {};
    mynt.look(null);
    shown.wake();
  });

  const files = welcome.querySelector('[data-ki-attachments]');
  if (files !== null && typeof MutationObserver !== 'undefined') {
    let count = files.childElementCount;
    filesObserver = new MutationObserver(() => {
      const before = count;
      count = files.childElementCount;
      if (count > before && work !== 'working') {
        clearSleepState();
        act(PEEK);
        waitForQuiet();
      }
    });
    filesObserver.observe(files, { childList: true });
  }

  // --- The pointer on him ---

  const greet = (): void => {
    if (!tornDown && !mynt.busy && !asleep && work !== 'working') act(GREET);
  };
  area.addEventListener('pointerenter', ({ pointerType }) => {
    if (pointerType === 'mouse' && !tornDown) {
      window.clearTimeout(pointing);
      pointing = window.setTimeout(greet, POINT_DELAY_MS);
    }
  });
  area.addEventListener('pointerleave', () => {
    window.clearTimeout(pointing);
    pointing = 0;
  });
  area.addEventListener('click', greet);

  waitForQuiet();
  if (document.activeElement === box) follow();
  if (!document.hidden && shown.onScreen && firstToday()) act(GREET);
  else shown.wake();

  return (next) => {
    if (tornDown || next === work) return;
    work = next;
    if (next === 'working') {
      clearSleepState();
      clearTimer();
      mynt.keep(CALCULATE);
      act(FETCH_CALCULATOR);
      return;
    }
    mynt.keep(null);
    if (next === 'stopped') act(AT_EASE);
    else if (mynt.finger) act(ANSWER, true);
    else act(NOD);
    waitForQuiet();
  };
}
