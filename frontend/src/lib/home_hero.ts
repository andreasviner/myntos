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
 * With a mouse, pointing at a phrase makes him do that job again, his eyes follow
 * the pointer, and he waves when it reaches him. With reduced motion he is still.
 */

import { ACTS, PACE } from './mynt_acts';
import type { ActName } from './mynt_acts';
import { Actor } from './mynt_actor';
import { stage as onStage } from './mynt_stage';

/** A pointer that only crosses the text on its way elsewhere should not start him. */
const POINT_DELAY_MS = 90;
/** How far the milled edge of the disc turns for each job, in ticks. */
const TICKS_PER_JOB = 4;

const isAct = (name: string | undefined): name is ActName => name !== undefined && name in ACTS;

export function initHomeHero(): void {
  const stage = document.querySelector<HTMLElement>('[data-hero-stage]');
  const svg = stage?.querySelector<SVGSVGElement>('[data-hero-mynt]');
  const ticks = stage?.querySelector<SVGElement>('[data-hero-ticks]');
  const phrases = [...document.querySelectorAll<HTMLElement>('[data-hero-does]')];
  if (!stage || !svg || !ticks) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const mynt = new Actor();
  const shown = onStage(svg, stage, mynt);
  const act = (name: ActName): void => {
    mynt.play(ACTS[name]);
    if (name !== 'wave') {
      const step = 360 / Number(ticks.dataset.heroTicks);
      ticks.animate(
        [{ transform: 'rotate(0deg)' }, { transform: `rotate(${step * TICKS_PER_JOB}deg)` }],
        { duration: 700 / PACE, easing: 'cubic-bezier(0.16, 1, 0.3, 1)' },
      );
    }
    shown.wake();
  };

  for (const phrase of phrases) {
    const job = phrase.dataset.heroDoes;
    if (!isAct(job)) continue;
    phrase.addEventListener('animationstart', () => act(job));
    let timer = 0;
    phrase.addEventListener('pointerenter', ({ pointerType }) => {
      if (pointerType === 'mouse') timer = window.setTimeout(act, POINT_DELAY_MS, job);
    });
    phrase.addEventListener('pointerleave', () => window.clearTimeout(timer));
  }

  stage.addEventListener('pointerenter', ({ pointerType }) => {
    if (pointerType === 'mouse' && !mynt.busy) act('wave');
  });
  stage.addEventListener('click', () => {
    if (!mynt.busy) act('wave');
  });
  document.addEventListener(
    'pointermove',
    ({ pointerType, clientX, clientY }) => {
      if (pointerType !== 'mouse' || !shown.onScreen) return;
      const { left, top, width } = stage.getBoundingClientRect();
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
  act(isAct(reading?.dataset.heroDoes) ? reading.dataset.heroDoes : 'wave');
}
