import type { TranslationBundle } from '../../types';
import core from './public_core';
import guidesLegal from './public_guides_legal';

const bundle: TranslationBundle = {
  exact: { ...core.exact, ...guidesLegal.exact },
  patterns: [...(core.patterns ?? []), ...(guidesLegal.patterns ?? [])],
};

export default bundle;
