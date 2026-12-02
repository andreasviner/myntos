export type AppLanguage = 'nb' | 'en';

export type TranslationDict = Readonly<Record<string, string>>;

export interface PatternRule {
  readonly pattern: RegExp;
  readonly replace: string | ((substring: string, ...args: string[]) => string);
}

export interface TranslationBundle {
  readonly exact: TranslationDict;
  readonly patterns?: readonly PatternRule[];
}
