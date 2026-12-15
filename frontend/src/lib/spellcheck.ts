/**
 * Spell-check what the customer will read in the language it is written in.
 *
 * An invoice in English typed by a Norwegian is exactly where the browser's
 * default dictionary (the person's own language) is wrong, and a typo on an
 * issued invoice cannot be fixed afterwards: the document is frozen at issue
 * and, from 2027, the EHF the buyer received is the invoice. So the free text
 * and the line descriptions carry `lang` from the document's own language
 * select, not from the interface language.
 *
 * `lang` is a hint, not a command: Chrome and Safari pick among the
 * dictionaries the person has enabled, Firefox follows it when the dictionary
 * is installed. Either way it is the right hint, and the cost is nothing.
 */

export type DocumentLanguage = 'nb' | 'en';

/** The document language a `<select name="language">` value stands for. */
export function documentLanguage(value: string | null | undefined): DocumentLanguage {
  return value === 'en' ? 'en' : 'nb';
}

/** Marks a field as text the customer reads, so it follows the document language. */
export const DOCUMENT_TEXT_ATTR = 'data-doc-text';

/**
 * Keeps every `[data-doc-text]` field in `form` spell-checked in the form's
 * document language.
 *
 * Applied on focus as well as on a language change, because pages also set
 * the language select programmatically (a customer's default language, a
 * loaded draft), which fires no event, and line rows are added at any time.
 * Returns the sync function for callers that change the language in code and
 * want fields that are not focused to follow at once.
 */
export function bindDocumentSpellcheck(form: HTMLFormElement): () => void {
  const languageSelect = form.querySelector<HTMLSelectElement>('select[name="language"]');
  const apply = (node: HTMLElement): void => {
    node.spellcheck = true;
    node.lang = documentLanguage(languageSelect?.value);
  };
  const sync = (): void => {
    for (const node of form.querySelectorAll<HTMLElement>(`[${DOCUMENT_TEXT_ATTR}]`)) apply(node);
  };
  form.addEventListener('focusin', (event) => {
    if (event.target instanceof HTMLElement && event.target.hasAttribute(DOCUMENT_TEXT_ATTR)) {
      apply(event.target);
    }
  });
  languageSelect?.addEventListener('change', sync);
  sync();
  return sync;
}
