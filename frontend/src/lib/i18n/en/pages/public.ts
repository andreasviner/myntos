import type { TranslationBundle } from '../../types';
import core from './public_core';
import dpa from './public_dpa';
import geo from './public_geo';
import guidesLegal from './public_guides_legal';
import ocrGuide from './public_ocr';
import statusSecurity from './public_status_security';

const bundle: TranslationBundle = {
  exact: {
    ...core.exact,
    ...guidesLegal.exact,
    ...geo.exact,
    ...dpa.exact,
    ...ocrGuide.exact,
    ...statusSecurity.exact,
  },
  patterns: [
    ...(core.patterns ?? []),
    ...(guidesLegal.patterns ?? []),
    ...(geo.patterns ?? []),
    ...(dpa.patterns ?? []),
    ...(ocrGuide.patterns ?? []),
    ...(statusSecurity.patterns ?? []),
  ],
};

export default bundle;
