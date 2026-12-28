// The bits every figure on /drift/ is written with, in a module of their own so
// `drift.ts` and the modules it gathers do not import each other.

export interface ActivityFact {
  label: string;
  value: string;
}

export function formatCount(value: number): string {
  return value.toLocaleString('nb-NO');
}

export function formatCountBreakdown(
  counts: Record<string, number>,
  order: readonly string[],
  labels: Record<string, string>,
): string {
  const keys = [...order, ...Object.keys(counts).filter((k) => !order.includes(k)).sort()];
  const parts: string[] = [];
  for (const key of keys) {
    const count = counts[key] ?? 0;
    if (count > 0) parts.push(`${formatCount(count)} ${labels[key] ?? key}`);
  }
  return parts.length > 0 ? parts.join(' · ') : 'Ingen';
}
