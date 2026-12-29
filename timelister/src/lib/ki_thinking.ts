/**
 * Collapsible live thinking indicator for employee KI chat on `timelister.myntos.no`.
 * Delegates to `portal-shared/ki_thinking.ts`.
 */

import {
  createEmployeeThinkingBlock as createSharedThinkingBlock,
  type EmployeeThinkingBlock,
} from '../../../portal-shared/ki_thinking';
import { t } from './i18n';

export type { EmployeeThinkingBlock };

export function createEmployeeThinkingBlock(initialLabel?: string): EmployeeThinkingBlock {
  return createSharedThinkingBlock(t, initialLabel);
}
