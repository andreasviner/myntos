/**
 * The writing part of a KI box: Enter sends, Shift+Enter is a new line, and the
 * field grows with the text. Loads nothing, so a page can have it from the start
 * and fetch the conversation when somebody asks.
 */

const TALLEST_PX = 192;

export interface Composer {
  readonly text: string;
  set(text: string): void;
  /** The question is sent. A phone's keyboard is put away, since it covers the answer. */
  sent(): void;
  /** The answer is here. Where there is a real keyboard, the next question can be typed at once. */
  answered(): void;
}

export function mountComposer(
  form: HTMLFormElement,
  field: HTMLTextAreaElement,
  onAsk: () => void,
): Composer {
  const fit = (): void => {
    field.style.height = '';
    if (field.value !== '') field.style.height = `${Math.min(field.scrollHeight, TALLEST_PX)}px`;
  };

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    onAsk();
  });
  field.addEventListener('keydown', (event) => {
    // While a letter is being composed (é, or a whole word in some languages) Enter ends that.
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    onAsk();
  });
  field.addEventListener('input', fit);

  return {
    get text() {
      return field.value.trim();
    },
    set: (text) => {
      field.value = text;
      fit();
    },
    sent: () => {
      if (!window.matchMedia('(pointer: fine)').matches) field.blur();
    },
    answered: () => {
      // Only when nothing else has been taken hold of in the meantime.
      const free = document.activeElement === null || document.activeElement === document.body;
      if (free && window.matchMedia('(pointer: fine)').matches) field.focus({ preventScroll: true });
    },
  };
}
