import type { TranslationBundle } from '../../types';
import core from './public_core';
import homeRedesign from './public_home';
import dpa from './public_dpa';
import geo from './public_geo';
import geo2027 from './public_geo_2027';
import guidesLegal from './public_guides_legal';
import ocrGuide from './public_ocr';
import ordbokUtdypning from './public_ordbok_utdypning';
import statusSecurity from './public_status_security';
import kvantesikkerhet from './public_kvantesikkerhet';
import llmsDocs from './public_llms';
import voecGuide from './public_voec';

const bundle: TranslationBundle = {
  exact: {
    ...core.exact,
    ...homeRedesign.exact,
    ...guidesLegal.exact,
    ...geo.exact,
    ...geo2027.exact,
    ...ordbokUtdypning.exact,
    ...dpa.exact,
    ...ocrGuide.exact,
    ...statusSecurity.exact,
    ...kvantesikkerhet.exact,
    ...llmsDocs.exact,
    ...voecGuide.exact,
  },
  patterns: [
    ...(core.patterns ?? []),
    ...(guidesLegal.patterns ?? []),
    ...(geo.patterns ?? []),
    ...(geo2027.patterns ?? []),
    ...(ordbokUtdypning.patterns ?? []),
    ...(dpa.patterns ?? []),
    ...(ocrGuide.patterns ?? []),
    ...(statusSecurity.patterns ?? []),
    ...(llmsDocs.patterns ?? []),
    ...(voecGuide.patterns ?? []),
  ],
};

export default bundle;
