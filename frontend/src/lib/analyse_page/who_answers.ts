/** Whether the books or the KI should answer what was typed in the box on Analyse. */

import type { AnalysisAnswer } from '../api';
import { filtersUsed, isNarrowed } from '../analyse_filters';

/** The search takes no longer question than this (`sporsmal` on `GET …/analyse/sok`). */
export const LONGEST_SEARCH = 300;

export interface Typed {
  length: number;
  /** A conversation with the KI is on screen, so this is the next thing said in it. */
  inConversation: boolean;
  hasFiles: boolean;
}

/** The books are not even asked: the search cannot read a file, a conversation or a whole letter. */
export function goesStraightToKi({ length, inConversation, hasFiles }: Typed): boolean {
  return inConversation || hasFiles || length > LONGEST_SEARCH;
}

/** No sum answers it: it asks for something else, names nothing we know, or nothing was found. */
export function isForKi(found: AnalysisAnswer, today: string): boolean {
  return found.forstatt.til_ki || found.antall_treff === 0 || !isNarrowed(filtersUsed(found, today));
}
