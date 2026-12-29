/**
 * Puts Mynt on screen: draws his frames into the picture that is already in the
 * page, and only asks for new ones while he moves and somebody can see him.
 */

import type { Actor, Frame } from './mynt_actor';

/** Returns what puts a frame on screen. An attribute that has not changed is left alone. */
function painter(svg: SVGSVGElement): (frame: Frame) => void {
  const parts = (name: string): SVGElement[] => [
    ...svg.querySelectorAll<SVGElement>(`[data-mynt="${name}"]`),
  ];
  const part = (name: string): SVGElement => {
    const found = parts(name)[0];
    if (found === undefined) throw new Error(`Mynt has no ${name}`);
    return found;
  };
  const written = new WeakMap<Element, Record<string, string>>();
  const set = (node: Element, attribute: string, value: string): void => {
    const before = written.get(node) ?? {};
    if (before[attribute] === value) return;
    written.set(node, { ...before, [attribute]: value });
    node.setAttribute(attribute, value);
  };
  const show = (node: Element, shown: boolean): void =>
    set(node, 'display', shown ? 'inline' : 'none');

  const layer = (name: string) => svg.querySelector(`[data-mynt-layer="${name}"]`);
  const [behind, front] = [layer('behind'), layer('front')];
  const [shadow, body, eyes, closed, joy, mouth] = [
    'shadow',
    'body',
    'eyes',
    'closed',
    'joy',
    'mouth',
  ].map(part);
  const [legLeft, legRight, armLeft, armRight] = ['legLeft', 'legRight', 'armLeft', 'armRight'].map(part);
  const [held, check, flying, trail, waves] = ['held', 'check', 'flying', 'trail', 'waves'].map(part);
  const props = [...svg.querySelectorAll<SVGElement>('[data-mynt-prop]')];
  const [keys, figures, pieces] = ['key', 'figure', 'piece'].map(parts);
  let order = 'behind';

  return (frame) => {
    const wanted = !frame.inFront ? 'behind' : frame.finger ? 'finger' : 'front';
    if (wanted !== order) {
      order = wanted;
      // His hand is under the thing it holds, until he puts a finger on it.
      if (order === 'behind') behind?.append(armLeft!, armRight!, held!);
      else if (order === 'front') front?.append(armRight!, held!, armLeft!);
      else front?.append(held!, armLeft!, armRight!);
    }
    set(shadow!, 'transform', frame.shadow);
    set(legLeft!, 'd', frame.legLeft);
    set(legRight!, 'd', frame.legRight);
    set(armLeft!, 'd', frame.armLeft);
    set(armRight!, 'd', frame.armRight);
    set(body!, 'transform', frame.body);
    set(eyes!, 'transform', frame.eyes);
    show(eyes!, !frame.happy && !frame.closed);
    show(closed!, frame.closed);
    show(joy!, frame.happy);
    set(mouth!, 'd', frame.mouth);
    set(mouth!, 'fill-opacity', frame.mouth.endsWith('Z') ? '1' : '0');

    set(held!, 'transform', frame.held);
    for (const prop of props) show(prop, prop.dataset.myntProp === frame.prop);
    set(check!, 'stroke-dashoffset', (1 - frame.check).toFixed(2));
    set(check!, 'opacity', frame.check > 0 ? '1' : '0');
    keys!.forEach((key, i) => set(key, 'opacity', (frame.keys[i] ?? 0).toFixed(2)));
    figures!.forEach((figure, i) => set(figure, 'opacity', i < frame.figures ? '1' : '0'));

    set(waves!, 'transform', frame.waves);
    set(waves!, 'opacity', frame.waving.toFixed(2));

    const { plane, confetti } = frame;
    show(flying!, plane !== null);
    set(trail!, 'd', frame.trail);
    if (plane !== null) {
      set(
        flying!,
        'transform',
        `translate(${plane.x.toFixed(1)} ${plane.y.toFixed(1)}) rotate(${plane.turn.toFixed(1)}) scale(${plane.size.toFixed(3)}) translate(-14 -18)`,
      );
      set(flying!, 'opacity', plane.shown.toFixed(2));
      set(trail!, 'opacity', plane.shown.toFixed(2));
    }
    pieces!.forEach((piece, i) => {
      const at = confetti?.[i];
      set(piece, 'opacity', (at?.shown ?? 0).toFixed(2));
      if (at === undefined) return;
      set(piece, 'transform', `translate(${at.x.toFixed(1)} ${at.y.toFixed(1)}) rotate(${at.turn.toFixed(0)})`);
    });
  };
}

export interface Stage {
  /** Has to be called after something has happened to him, or he stays still. */
  wake(): void;
  /** Cancels animation and releases observers and document listeners. */
  stop(): void;
  readonly onScreen: boolean;
}

/** `area` is what has to be on screen for him to move. */
export function stage(
  svg: SVGSVGElement,
  area: Element,
  mynt: Actor,
  onVisible?: () => void,
  onHidden?: () => void,
): Stage {
  const paint = painter(svg);
  let onScreen = true;
  let frame = 0;
  let last = 0;
  let stopped = false;
  let pausedByHidden = false;

  const isDocHidden = (): boolean => typeof document !== 'undefined' && document.hidden === true;

  const cancelFrame = (): void => {
    if (frame !== 0) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
    last = 0;
  };

  const run = (now: number): void => {
    frame = 0;
    if (stopped) return;
    if ('isConnected' in area && !area.isConnected) {
      stop();
      return;
    }
    if (isDocHidden()) {
      last = 0;
      pausedByHidden = true;
      return;
    }
    // A slow device drops frames and not time, so he keeps up with the sentence.
    // After a real pause he goes on from where he was.
    const delta = last === 0 ? 16 : Math.max(0, Math.min(now - last, 150));
    const moving = mynt.tick(delta);
    last = now;
    paint(mynt.frame());
    frame = moving && onScreen && !isDocHidden() ? requestAnimationFrame(run) : 0;
    if (frame === 0) last = 0;
  };

  const wake = (): void => {
    if (stopped || !onScreen) return;
    if (isDocHidden()) {
      pausedByHidden = true;
      return;
    }
    if (frame === 0) frame = requestAnimationFrame(run);
  };

  const onVisibilityChange = (): void => {
    if (stopped) return;
    if (isDocHidden()) {
      if (frame !== 0) {
        cancelFrame();
        pausedByHidden = true;
      }
    } else if (pausedByHidden) {
      pausedByHidden = false;
      wake();
    }
  };

  const observer =
    typeof IntersectionObserver !== 'undefined'
      ? new IntersectionObserver((entries) => {
          if (stopped) return;
          const visible = entries.at(-1)?.isIntersecting === true;
          const returned = visible && !onScreen;
          const left = !visible && onScreen;
          onScreen = visible;
          if (!visible) {
            cancelFrame();
            if (left) onHidden?.();
            return;
          }
          wake();
          if (returned) onVisible?.();
        })
      : null;
  observer?.observe(area);

  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', onVisibilityChange);
  }

  const stop = (): void => {
    if (stopped) return;
    stopped = true;
    pausedByHidden = false;
    cancelFrame();
    observer?.disconnect();
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('visibilitychange', onVisibilityChange);
    }
  };

  return {
    wake,
    stop,
    get onScreen() {
      return onScreen;
    },
  };
}
