import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthPage } from './AuthPage';
import { DashboardView } from './DashboardView';
import {
  clearStoredSession,
  fetchJsonWithTimeout,
  loadStoredToken,
} from './apiClient';

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (key: string) => store.get(key) ?? null,
    key: (index: number) => [...store.keys()][index] ?? null,
    removeItem: (key: string) => {
      store.delete(key);
    },
    setItem: (key: string, value: string) => {
      store.set(key, value);
    },
  };
}

describe('Frontend resilience, auth, and accessibility', () => {
  beforeEach(() => {
    vi.stubGlobal('localStorage', createMemoryStorage());
    vi.stubGlobal('sessionStorage', createMemoryStorage());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('migrates legacy localStorage token to sessionStorage and triggers onUnauthorized on 401', async () => {
    localStorage.setItem('analytics-access-token', 'legacy-tok');
    expect(loadStoredToken()).toBe('legacy-tok');
    expect(localStorage.getItem('analytics-access-token')).toBeNull();
    expect(sessionStorage.getItem('analytics-access-token')).toBe('legacy-tok');

    let unauthorizedCalled = false;
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: { message: 'Expired token' } }), { status: 401 }),
    );
    await expect(
      fetchJsonWithTimeout('http://localhost:8000/data/source-a/applications', {}, {
        token: 'legacy-tok',
        onUnauthorized: () => {
          unauthorizedCalled = true;
          clearStoredSession();
        },
      }),
    ).rejects.toThrow('Expired token');
    expect(unauthorizedCalled).toBe(true);
    expect(sessionStorage.getItem('analytics-access-token')).toBeNull();
  });

  it('aborts and reports timeout in fetchJsonWithTimeout', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementationOnce(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        }),
    );
    await expect(
      fetchJsonWithTimeout('http://localhost:8000/health', {}, { timeoutMs: 25 }),
    ).rejects.toThrow(/timed out/i);
  });

  it('renders accessible tablist and tabpanel associations in AuthPage', () => {
    const html = renderToStaticMarkup(
      createElement(AuthPage, {
        apiBase: 'http://localhost:8000',
        serverIds: 'source-a',
        busy: false,
        error: '',
        onClearError: () => {},
        onChangeApiBase: () => {},
        onChangeServerIds: () => {},
        onAccountAuth: async () => {},
        onTokenAuth: async () => {},
      }),
    );
    expect(html).toContain('role="tablist"');
    expect(html).toContain('aria-controls="auth-tabpanel"');
    expect(html).toContain('role="tabpanel"');
    expect(html).toContain('aria-labelledby="auth-tab-login"');
  });

  it('clamps widget column span to dashboard grid_columns', () => {
    const html = renderToStaticMarkup(
      createElement(DashboardView, {
        dashboard: {
          spec_version: '1.0',
          title: 'Clamped Grid',
          purpose: 'Verify bounds',
          grid_columns: 2,
          widgets: [
            {
              widget_id: 'w1',
              title: 'Wide Widget',
              artifact_id: 'missing',
              field_ids: [],
              position: { column: 1, row: 0, column_span: 5 },
              semantic_metadata: { description: '', units: {} },
              visualization: {
                spec_version: '1.0',
                task: 'table',
                mark: 'table',
                encodings: {},
                aggregation: 'none',
                cardinality: {},
                accessibility_description: '',
                alternatives: [],
                rationale: '',
              },
            },
          ],
        },
        results: {},
      }),
    );
    expect(html).toContain('grid-column:2 / span 1');
  });
});
