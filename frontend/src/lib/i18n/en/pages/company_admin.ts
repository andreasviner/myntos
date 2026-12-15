import type { TranslationBundle } from '../../types';
import core from './company_admin_core';
import kontohjelp from './company_admin_kontohjelp';

const bundle: TranslationBundle = {
  exact: {
    ...core.exact,
    ...kontohjelp.exact,
    'Become VAT-registered (50 000 kr threshold, etterfakturering, and § 8-6)':
      'Become VAT-registered (50 000 kr threshold, etterfakturering, and § 8-6)',
  },
  patterns: [...(core.patterns ?? []), ...(kontohjelp.patterns ?? [])],
};

export default bundle;
