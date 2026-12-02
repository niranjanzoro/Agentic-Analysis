import type {
  AnalyticsResult,
  DashboardSpec,
  RegisteredCapability,
} from './contracts';

export function normalizeCapabilities(payload: unknown): RegisteredCapability[] {
  const record = asRecord(payload);
  const list = Array.isArray(payload) ? payload : record.capabilities ?? record.tools ?? [];
  return Array.isArray(list)
    ? list.filter((item): item is RegisteredCapability => Boolean(item) && typeof item === 'object')
    : [];
}

export function extractAnalytics(value: unknown): AnalyticsResult | null {
  const record = asRecord(value);
  const result = asRecord(record.result);
  const visualization = asRecord(record.visualization);
  if (Array.isArray(result.columns) && Array.isArray(result.rows) && typeof visualization.mark === 'string') {
    return value as AnalyticsResult;
  }
  if (isQueryResult(record) && typeof visualization.mark === 'string') {
    return {
      result: record as unknown as AnalyticsResult['result'],
      visualization: visualization as unknown as AnalyticsResult['visualization'],
    };
  }
  return null;
}

function isQueryResult(value: Record<string, unknown>): boolean {
  return Array.isArray(value.columns) && Array.isArray(value.rows);
}

export function collectArtifacts(value: unknown): {
  analytics: AnalyticsResult | null;
  dashboard: DashboardSpec | null;
  results: Record<string, AnalyticsResult>;
} {
  const visited = new Set<object>();
  const found: {
    analytics: AnalyticsResult | null;
    dashboard: DashboardSpec | null;
    results: Record<string, AnalyticsResult>;
  } = { analytics: null, dashboard: null, results: {} };

  const visit = (candidate: unknown) => {
    if (!candidate || typeof candidate !== 'object' || visited.has(candidate)) return;
    visited.add(candidate);
    const record = candidate as Record<string, unknown>;
    const analytics = extractAnalytics(candidate);
    if (analytics) found.analytics = analytics;
    if (isDashboard(record.dashboard)) found.dashboard = record.dashboard;
    if (isDashboard(record)) found.dashboard = record as unknown as DashboardSpec;
    if (record.artifact_id && analytics && typeof record.artifact_id === 'string') {
      found.results[record.artifact_id] = analytics;
    }
    for (const [key, child] of Object.entries(record)) {
      if (key === 'results' && child && typeof child === 'object' && !Array.isArray(child)) {
        for (const [artifactId, artifact] of Object.entries(child as Record<string, unknown>)) {
          const result = extractAnalytics(artifact);
          if (result) found.results[artifactId] = result;
        }
      }
      visit(child);
    }
  };
  visit(value);
  if (found.analytics && !Object.keys(found.results).length) {
    found.results['latest-result'] = found.analytics;
  }
  return found;
}

function isDashboard(value: unknown): value is DashboardSpec {
  const record = asRecord(value);
  return typeof record.title === 'string' && Array.isArray(record.widgets) && typeof record.grid_columns === 'number';
}

export function responseText(value: unknown): string {
  const record = asRecord(value);
  const nestedResult = asRecord(record.result);
  const nestedInterp = asRecord(nestedResult.interpretation ?? record.interpretation);
  for (const candidate of [record, nestedResult, nestedInterp]) {
    for (const key of ['summary', 'message', 'clarification']) {
      if (typeof candidate[key] === 'string' && candidate[key]) return candidate[key] as string;
    }
  }
  if (record.result && typeof record.result === 'object') return 'Your analysis is ready.';
  return 'Your request has been processed.';
}

export function readError(payload: unknown, status: number): string {
  const record = asRecord(payload);
  const detail = asRecord(record.detail);
  if (typeof detail.message === 'string') return detail.message;
  return `Request failed (${status}). Check the connection and access policy.`;
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (typeof item === 'string') return [item];
    if (item && typeof item === 'object' && typeof (item as Record<string, unknown>).text === 'string') {
      return [(item as Record<string, unknown>).text as string];
    }
    return [];
  });
}

export function collectNarratives(value: unknown): Array<{ title: string; values: string[] }> {
  const found = new Map<string, string[]>();
  const visited = new Set<object>();
  const visit = (candidate: unknown) => {
    if (!candidate || typeof candidate !== 'object' || visited.has(candidate)) return;
    visited.add(candidate);
    if (Array.isArray(candidate)) {
      candidate.forEach(visit);
      return;
    }
    for (const [key, child] of Object.entries(candidate as Record<string, unknown>)) {
      if (isNarrativeKey(key)) {
        const values = typeof child === 'string' ? [child] : stringList(child);
        if (values.length) {
          const title = humanize(key);
          const existing = found.get(title) ?? [];
          found.set(title, [...new Set([...existing, ...values])]);
        }
      }
      visit(child);
    }
  };
  visit(value);
  return [...found.entries()].map(([title, values]) => ({ title, values }));
}

export function isNarrativeKey(key: string): boolean {
  return [
    'insight',
    'insights',
    'observations',
    'comparisons',
    'trends',
    'anomalies',
    'data_limitations',
    'recommendation',
    'recommendations',
    'interpretation',
  ].includes(key.toLocaleLowerCase());
}

export function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function humanize(value: string): string {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function makeId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function formatClock(value: string): string {
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(new Date(value));
}
