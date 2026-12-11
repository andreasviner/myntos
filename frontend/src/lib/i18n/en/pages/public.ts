import type { TranslationBundle } from '../../types';
import core from './public_core';
import dpa from './public_dpa';
import geo from './public_geo';
import guidesLegal from './public_guides_legal';

const bundle: TranslationBundle = {
  exact: { ...core.exact, ...guidesLegal.exact, ...geo.exact, ...dpa.exact },
  patterns: [
    ...(core.patterns ?? []),
    ...(guidesLegal.patterns ?? []),
    ...(geo.patterns ?? []),
    ...(dpa.patterns ?? []),
  ],
};

export default bundle;
