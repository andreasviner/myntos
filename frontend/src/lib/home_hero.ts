/**
 * Mynt acts out the lead sentence on the signed-out front page, once.
 *
 * The clock is the CSS animation on the four phrases in the lead
 * (`home-hero.css`): each phrase goes from muted to ink in turn, and Mynt starts
 * on the job when the `animationstart` of its phrase arrives. That keeps words and
 * figure in step however late this script is, and there is nothing to undo when it
 * never runs: the sentence is finished, and Mynt stands with his hand in the air.
 * It is a script of its own, inside the page, so he does not wait for any other.
 *
 * Once the intro is finished he occasionally does something small on his own
 * (calculator, receipt, paper plane, curious look, or stretch) while the visitor
 * is around. After a quiet spell without input he yawns and falls asleep like the
 * overview mascot until something moves. With reduced motion he is still.
 */

import {
  ACTS,
  ASLEEP,
  AT_EASE,
  DOZE_OFF,
  PACE,
  STARTS,
  WAKE_UP,
  lengthOf,
  pickIdleAct,
} from './mynt_acts';
import type { Act, ActName } from './mynt_acts';
import { Actor } from './mynt_actor';
import { stage as onStage } from './mynt_stage';

/** A pointer that only crosses the text on its way elsewhere should not start him. */
const POINT_DELAY_MS = 90;
/** How far the milled edge of the disc turns for each job, in ticks. */
const TICKS_PER_JOB = 4;
/** Gap before the first spontaneous idle act once the lead intro ends. */
const FIRST_IDLE_MIN_MS = 4_000;
const FIRST_IDLE_MAX_MS = 7_000;
/** Gap between spontaneous idle acts while awake and visible. */
const IDLE_MIN_MS = 6_500;
const IDLE_MAX_MS = 13_500;
/** Quiet period without input before he yawns and falls asleep. */
const AFK_AFTER_MS = 60_000;
/** How long he keeps breathing gently in his sleep before resting completely. */
const SLEEP_BREATH_MS = 60_000;
/** Retry delay if AFK fires while he is mid-act, so he finishes before yawning. */
const SLEEP_RETRY_MS = 1_500;

const isAct = (name: string | undefined): name is ActName => name !== undefined && name in ACTS;
const between = (min: number, max: number): number => min + Math.random() * (max - min);

export function initHomeHero(): void {
  const stage = document.querySelector<HTMLElement>('[data-hero-stage]');
  const svg = stage?.querySelector<SVGSVGElement>('[data-hero-mynt]');
  const ticks = stage?.querySelector<SVGElement>('[data-hero-ticks]');
  const phrases = [...document.querySelectorAll<HTMLElement>('[data-hero-does]')];
  if (!stage || !svg || !ticks) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const mynt = new Actor();
  let introDone = false;
  let asleep = false;
  let idleTimer = 0;
  let afkTimer = 0;
  let introFallbackTimer = 0;
  let lastIdle: Act | null = null;

  const isPublicHidden = (): boolean =>
    document.documentElement.dataset.auth === 'inn' &&
    document.documentElement.dataset.homeView !== 'public';

  const canRunTimers = (): boolean =>
    introDone && !asleep && !document.hidden && shown.onScreen && !isPublicHidden();

  const clearTimers = (): void => {
    window.clearTimeout(idleTimer);
    window.clearTimeout(afkTimer);
  };

  const scheduleIdle = (delayMs: number): void => {
    window.clearTimeout(idleTimer);
    if (!canRunTimers()) return;
    idleTimer = window.setTimeout(() => {
      if (!canRunTimers()) return;
      if (mynt.busy) {
        scheduleIdle(between(IDLE_MIN_MS, IDLE_MAX_MS));
        return;
      }
      const nextIdle = pickIdleAct(lastIdle);
      lastIdle = nextIdle;
      playAct(nextIdle, false);
    }, delayMs);
  };

  const sleep = (): void => {
    asleep = true;
    clearTimers();
    mynt.look(null);
    mynt.base = ASLEEP;
    mynt.awakeMs = SLEEP_BREATH_MS;
    svg.dataset.asleep = '';
    mynt.play(DOZE_OFF);
    shown.wake();
  };

  const scheduleAfk = (delayMs = AFK_AFTER_MS): void => {
    window.clearTimeout(afkTimer);
    if (!canRunTimers()) return;
    afkTimer = window.setTimeout(() => {
      if (!canRunTimers()) return;
      if (mynt.busy) {
        scheduleAfk(SLEEP_RETRY_MS);
        return;
      }
      sleep();
    }, delayMs);
  };

  const finishIntroAfter = (durationMs: number): void => {
    if (introDone) return;
    introDone = true;
    window.clearTimeout(introFallbackTimer);
    if (canRunTimers()) {
      scheduleIdle(durationMs + between(FIRST_IDLE_MIN_MS, FIRST_IDLE_MAX_MS));
      scheduleAfk(durationMs + AFK_AFTER_MS);
    }
  };

  const shown = onStage(
    svg,
    stage,
    mynt,
    () => {
      if (canRunTimers()) {
        scheduleIdle(between(FIRST_IDLE_MIN_MS, FIRST_IDLE_MAX_MS));
        scheduleAfk();
      }
    },
    () => {
      clearTimers();
      mynt.look(null);
    },
  );

  const playAct = (what: Act, spinTicks: boolean): void => {
    window.clearTimeout(idleTimer);
    mynt.play(what);
    if (spinTicks) {
      const count = Number(ticks.dataset.heroTicks);
      if (Number.isFinite(count) && count > 0 && typeof ticks.animate === 'function') {
        const step = 360 / count;
        ticks.animate(
          [{ transform: 'rotate(0deg)' }, { transform: `rotate(${step * TICKS_PER_JOB}deg)` }],
          { duration: 700 / PACE, easing: 'cubic-bezier(0.16, 1, 0.3, 1)' },
        );
      }
    }
    shown.wake();
    if (canRunTimers()) {
      scheduleIdle(lengthOf(what) + between(IDLE_MIN_MS, IDLE_MAX_MS));
    }
  };

  const act = (name: ActName): void => {
    if (asleep) wakeFromSleep(false);
    playAct(ACTS[name], name !== 'wave');
  };

  const wakeFromSleep = (playWakeUp: boolean): void => {
    asleep = false;
    mynt.base = {};
    mynt.awakeMs = Actor.AWAKE_MS;
    delete svg.dataset.asleep;
    if (playWakeUp) {
      const wakeAct = shown.onScreen ? WAKE_UP : AT_EASE;
      mynt.play(wakeAct);
      shown.wake();
      scheduleIdle(lengthOf(wakeAct) + between(IDLE_MIN_MS, IDLE_MAX_MS));
      scheduleAfk(lengthOf(wakeAct) + AFK_AFTER_MS);
    } else {
      scheduleAfk();
    }
  };

  const touched = (event?: Event): void => {
    // Browsers also report a pointer that lies still when the page moves under it.
    if (
      typeof PointerEvent !== 'undefined' &&
      event instanceof PointerEvent &&
      event.type === 'pointermove'
    ) {
      if (event.movementX === 0 && event.movementY === 0) return;
    }
    if (!shown.onScreen || document.hidden || isPublicHidden()) return;
    if (asleep) {
      wakeFromSleep(true);
      return;
    }
    if (!introDone) return;
    scheduleAfk();
  };

  for (const event of ['pointermove', 'pointerdown', 'keydown', 'scroll']) {
    document.addEventListener(event, touched, { passive: true, capture: true });
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || isPublicHidden()) {
      clearTimers();
      return;
    }
    if (canRunTimers()) {
      scheduleIdle(between(FIRST_IDLE_MIN_MS, FIRST_IDLE_MAX_MS));
      scheduleAfk();
    }
  });

  for (const phrase of phrases) {
    const job = phrase.dataset.heroDoes;
    if (!isAct(job)) continue;
    phrase.addEventListener('animationstart', () => {
      act(job);
      if (job === 'arsoppgjor') finishIntroAfter(lengthOf(ACTS.arsoppgjor));
    });
    let timer = 0;
    phrase.addEventListener('pointerenter', ({ pointerType }) => {
      if (pointerType !== 'mouse') return;
      window.clearTimeout(timer);
      timer = window.setTimeout(act, POINT_DELAY_MS, job);
    });
    phrase.addEventListener('pointerleave', () => window.clearTimeout(timer));
  }

  stage.addEventListener('pointerenter', ({ pointerType }) => {
    if (pointerType === 'mouse' && !mynt.busy && !asleep) act('wave');
  });
  stage.addEventListener('click', () => {
    if (!mynt.busy && !asleep) act('wave');
  });
  document.addEventListener(
    'pointermove',
    ({ pointerType, clientX, clientY }) => {
      if (pointerType !== 'mouse' || !shown.onScreen || document.hidden || asleep || isPublicHidden()) return;
      const { left, top, width } = stage.getBoundingClientRect();
      if (width <= 0) return;
      const x = clientX - (left + width * 0.49);
      const y = clientY - (top + width * 0.4);
      // Close to him his eyes move less, so he does not squint at his own nose.
      const far = Math.max(width * 0.45, Math.hypot(x, y));
      mynt.look({ x: x / far, y: y / far });
      shown.wake();
    },
    { passive: true },
  );
  document.documentElement.addEventListener('pointerleave', () => mynt.look(null));

  // When signed in on the dashboard, the public hero is hidden by CSS. Skip
  // running initial animations/timers now; IntersectionObserver will wake him
  // if the user later navigates to the public view (e.g. /#kronel).
  if (isPublicHidden()) {
    introDone = true;
    return;
  }

  // A phrase that lit up before this script was ready has already sent its event,
  // so join in at the one being read now. Before the first one he waves.
  const reading = phrases.find((phrase) =>
    phrase.getAnimations().some((animation) => {
      const progress = animation.effect?.getComputedTiming().progress;
      const time = Number(animation.currentTime ?? 0);
      const delay = Number(animation.effect?.getTiming().delay ?? 0);
      return animation.playState === 'running' && time >= delay && typeof progress === 'number';
    }),
  );
  const initial: ActName = isAct(reading?.dataset.heroDoes) ? reading.dataset.heroDoes : 'wave';
  act(initial);
  if (initial === 'arsoppgjor') finishIntroAfter(lengthOf(ACTS.arsoppgjor));

  // If all four lead animations already finished (e.g. opened in a background tab),
  // start idle/AFK right after the initial act; otherwise set a fallback in case
  // `arsoppgjor`'s animationstart fired while the tab was hidden.
  const hasPendingIntro = phrases.some((phrase) =>
    phrase.getAnimations().some((animation) => animation.playState === 'running'),
  );
  if (!hasPendingIntro && !introDone) {
    finishIntroAfter(lengthOf(ACTS[initial]));
  } else if (!introDone) {
    introFallbackTimer = window.setTimeout(
      () => finishIntroAfter(0),
      STARTS.arsoppgjor + lengthOf(ACTS.arsoppgjor) + 500,
    );
  }
}
