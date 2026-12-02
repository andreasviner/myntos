import type { TranslationBundle } from '../../types';
import core from './company_admin_core';
import kontohjelp from './company_admin_kontohjelp';

const bundle: TranslationBundle = {
  exact: { ...core.exact, ...kontohjelp.exact },
  patterns: [...(core.patterns ?? []), ...(kontohjelp.patterns ?? [])],
};

export default bundle;
