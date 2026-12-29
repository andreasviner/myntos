/**
 * The one company this Timelister page is about, and the consistency wall around it.
 * Uses origin-scoped key `myntos.timelister.company` via `portal-shared/tenant.ts`.
 */

import {
  createTenantStore,
  type ActiveCompany,
} from '../../../portal-shared/tenant';
import type { Company } from './api';

export type { ActiveCompany };

export const tenantStore = createTenantStore<Company>('myntos.timelister.company');

export const {
  activeCompany,
  activeCompanyId,
  setActiveCompany,
  clearActiveCompany,
  forgetActiveCompanyName,
  companyChangedInOtherTab,
} = tenantStore;
