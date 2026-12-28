import { afterEach, describe, expect, it, vi } from 'vitest';

import { mountComposer } from './composer';

type Handler = (event: object) => void;

/** The two elements the composer needs, without a browser. */
function box(finePointer: boolean) {
  const on: Record<string, Handler> = {};
  const listen = (name: string, handler: Handler): void => {
    on[name] = handler;
  };
  const field = {
    value: '',
    scrollHeight: 500,
    style: { height: '' },
    blur: vi.fn(),
    focus: vi.fn(),
    addEventListener: listen,
  };
  const body = {};
  vi.stubGlobal('window', { matchMedia: () => ({ matches: finePointer }) });
  vi.stubGlobal('document', { activeElement: body, body });
  const onAsk = vi.fn();
  const composer = mountComposer(
    { addEventListener: listen } as unknown as HTMLFormElement,
    field as unknown as HTMLTextAreaElement,
    onAsk,
  );
  const press = (key: string, more: object = {}) => {
    const preventDefault = vi.fn();
    on.keydown?.({ key, shiftKey: false, isComposing: false, preventDefault, ...more });
    return preventDefault;
  };
  return { composer, field, onAsk, press };
}

afterEach(() => vi.unstubAllGlobals());

describe('a KI box', () => {
  it('sends on Enter and makes a new line on Shift+Enter', () => {
    const { onAsk, press } = box(true);
    expect(press('Enter')).toHaveBeenCalled();
    expect(onAsk).toHaveBeenCalledTimes(1);
    expect(press('Enter', { shiftKey: true })).not.toHaveBeenCalled();
    expect(onAsk).toHaveBeenCalledTimes(1);
  });

  it('does not send while a letter is being composed', () => {
    const { onAsk, press } = box(true);
    press('Enter', { isComposing: true });
    expect(onAsk).not.toHaveBeenCalled();
  });

  it('grows with the text, but not past its limit, and shrinks when emptied', () => {
    const { composer, field } = box(true);
    composer.set('  Lag en faktura  ');
    expect(composer.text).toBe('Lag en faktura');
    expect(field.style.height).toBe('192px');
    composer.set('');
    expect(field.style.height).toBe('');
  });

  it('puts the keyboard of a phone away, and does not bring it back', () => {
    const { composer, field } = box(false);
    composer.sent();
    composer.answered();
    expect(field.blur).toHaveBeenCalled();
    expect(field.focus).not.toHaveBeenCalled();
  });

  it('is ready for the next question where there is a real keyboard', () => {
    const { composer, field } = box(true);
    composer.sent();
    composer.answered();
    expect(field.blur).not.toHaveBeenCalled();
    expect(field.focus).toHaveBeenCalled();
  });
});
