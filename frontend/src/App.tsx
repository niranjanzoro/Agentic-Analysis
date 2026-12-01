import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { ApplicationPicker, normalizeApplications } from './ApplicationPicker';
import type {
  AnalyticsResult,
  DashboardSpec,
  RegisteredApplication,
  RegisteredCapability,
} from './contracts';
import { DashboardView } from './DashboardView';
import { AnalyticsResultView } from './VisualizationView';
import './dashboard.css';

interface SourceApplication extends RegisteredApplication {
  server_id: string;
}

interface ChatEntry {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  payload?: unknown;
  createdAt: string;
}

const configuredApi = import.meta.env.VITE_API_BASE_URL || '';
const configuredServers = import.meta.env.VITE_MCP_SERVER_IDS || '';

export function App() {
  const [apiBase, setApiBase] = useState(configuredApi);
  const [serverIds, setServerIds] = useState(configuredServers);
  const [token, setToken] = useState(() => sessionStorage.getItem('analytics-access-token') || '');
  const [applications, setApplications] = useState<SourceApplication[]>([]);
  const [selected, setSelected] = useState<SourceApplication | null>(null);
  const [capabilities, setCapabilities] = useState<RegisteredCapability[]>([]);
  const [messages, setMessages] = useState<ChatEntry[]>([]);
  const [conversationId, setConversationId] = useState(makeId);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState('');
  const [dashboard, setDashboard] = useState<DashboardSpec | null>(null);
  const [results, setResults] = useState<Record<string, AnalyticsResult>>({});
  const [activeView, setActiveView] = useState<'conversation' | 'dashboard'>('conversation');

  const endpoint = useMemo(() => apiBase.replace(/\/+$/, ''), [apiBase]);
  const applicationCount = applications.length;
  const latestAnalysis = [...messages].reverse().find((entry) => extractAnalytics(entry.payload));

  useEffect(() => {
    if (configuredServers.trim() && token) void discoverApplications();
    // Initial auto-discovery uses environment configuration and the saved session credential.
  }, []);

  async function requestJson(path: string, init: RequestInit = {}): Promise<unknown> {
    const response = await fetch(`${endpoint}${path}`, {
      ...init,
      headers: {
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(readError(body, response.status));
    return body;
  }

  async function discoverApplications() {
    const servers = serverIds.split(',').map((value) => value.trim()).filter(Boolean);
    if (servers.length === 0 || !token.trim()) {
      setError('Enter a registered server ID and access token to discover sources.');
      return;
    }
    setConnecting(true);
    setError('');
    sessionStorage.setItem('analytics-access-token', token.trim());
    try {
      const discovered = await Promise.all(servers.map(async (serverId) => {
        const payload = await requestJson(`/data/${encodeURIComponent(serverId)}/applications`);
        return normalizeApplications(payload).map((application) => ({ ...application, server_id: serverId }));
      }));
      const next = discovered.flat();
      setApplications(next);
      setSelected((current) => next.find((application) =>
        application.id === current?.id && application.server_id === current?.server_id,
      ) ?? next[0] ?? null);
      if (next.length === 0) setError('No applications were returned by the registered servers.');
    } catch (cause) {
      setApplications([]);
      setSelected(null);
      setError(cause instanceof Error ? cause.message : 'Source discovery failed.');
    } finally {
      setConnecting(false);
    }
  }

  useEffect(() => {
    if (!selected || !token) {
      setCapabilities([]);
      return;
    }
    let cancelled = false;
    void requestJson(
      `/data/${encodeURIComponent(selected.server_id)}/applications/${encodeURIComponent(selected.id)}/capabilities`,
    ).then((payload) => {
      if (!cancelled) setCapabilities(normalizeCapabilities(payload));
    }).catch((cause: unknown) => {
      if (!cancelled) setCapabilities([]);
      if (!cancelled && cause instanceof Error) setError(cause.message);
    });
    return () => { cancelled = true; };
    // requestJson is bound to the current connection configuration.
  }, [selected?.id, selected?.server_id, token, endpoint]);

  function chooseApplication(application: RegisteredApplication) {
    const source = applications.find((candidate) =>
      candidate.id === application.id && candidate.server_id === (application as SourceApplication).server_id,
    );
    if (source) setSelected(source);
  }

  async function submitRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || busy) return;
    if (!token.trim()) {
      setError('Connect with your enterprise access token before sending a request.');
      return;
    }
    const userEntry: ChatEntry = {
      id: makeId(), role: 'user', text, createdAt: new Date().toISOString(),
    };
    setMessages((current) => [...current, userEntry]);
    setDraft('');
    setBusy(true);
    setError('');
    try {
      const payload = await requestJson('/requests', {
        method: 'POST', body: JSON.stringify({
          text,
          server_id: selected?.server_id,
          application_id: selected?.id,
          conversation_id: conversationId,
        }),
      });
      const response = asRecord(payload);
      if (typeof response.conversation_id === 'string') setConversationId(response.conversation_id);
      const resultPayload = 'result' in response ? response.result : payload;
      const answerText = responseText(resultPayload);
      const assistantEntry: ChatEntry = {
        id: makeId(), role: 'assistant', text: answerText,
        payload: resultPayload,
        createdAt: new Date().toISOString(),
      };
      setMessages((current) => [...current, assistantEntry]);
      const artifacts = collectArtifacts(assistantEntry.payload);
      if (artifacts.dashboard) {
        setDashboard(artifacts.dashboard);
        setResults((current) => ({ ...current, ...artifacts.results }));
        setActiveView('dashboard');
      }
      if (artifacts.results && Object.keys(artifacts.results).length) {
        setResults((current) => ({ ...current, ...artifacts.results }));
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The request could not be completed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-shell">
      <aside className="sidebar">
        <a className="brand" href="#home" aria-label="Analytics workspace home">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <span>Northstar<span className="brand-product">ANALYTICS</span></span>
        </a>

        <div className="workspace-switcher">
          <span className="workspace-avatar">W</span>
          <span><strong>Workspace</strong><small>Enterprise</small></span>
          <span className="switcher-chevron" aria-hidden="true">⌄</span>
        </div>

        <div className="sidebar-section-label"><span>YOUR WORKSPACE</span></div>
        <nav className="primary-nav" aria-label="Workspace navigation">
          <button className={activeView === 'conversation' ? 'nav-item active' : 'nav-item'} onClick={() => setActiveView('conversation')} type="button">
            <NavGlyph kind="conversation" /> <span>Ask & explore</span><kbd>⌘ K</kbd>
          </button>
          <button className={activeView === 'dashboard' ? 'nav-item active' : 'nav-item'} onClick={() => setActiveView('dashboard')} type="button">
            <NavGlyph kind="dashboard" /> <span>Dashboards</span>
          </button>
        </nav>

        <div className="source-heading">
          <span className="sidebar-section-label">REGISTERED APPLICATIONS</span>
          <span className="source-count">{applicationCount}</span>
        </div>
        <ApplicationPicker
          applications={applications}
          selectedId={selected ? `${selected.server_id}::${selected.id}` : ''}
          onSelect={chooseApplication}
        />

        <div className="sidebar-spacer" />
        <div className="sidebar-status">
          <span className={`status-light${token ? ' connected' : ''}`} />
          <span>{token ? `${applicationCount} sources discovered` : 'Not connected'}</span>
        </div>
        <div className="user-card">
          <span className="user-avatar">{token ? 'U' : 'G'}</span>
          <span className="user-copy"><strong>{token ? 'Signed-in user' : 'Guest session'}</strong><small>Secure workspace</small></span>
          <button className="icon-button user-menu" type="button" aria-label="Connection settings" onClick={() => document.getElementById('connection-panel')?.scrollIntoView({ behavior: 'smooth' })}>···</button>
        </div>
      </aside>

      <main className="main-panel">
        <header className="topbar">
          <div className="breadcrumb"><span>Workspace</span><span className="breadcrumb-separator">/</span><strong>{activeView === 'dashboard' ? 'Dashboards' : 'Ask & explore'}</strong></div>
          <div className="topbar-actions">
            <span className="privacy-badge"><span aria-hidden="true">◆</span> Private workspace</span>
            <button className="help-button" type="button" aria-label="Help">?</button>
          </div>
        </header>

        <div className="content-scroll">
          <section id="connection-panel" className="connection-card">
            <div className="connection-copy">
              <span className="eyebrow">DATA CONNECTION</span>
              <strong>{selected ? `Connected to ${selected.name}` : 'Connect your data workspace'}</strong>
              <span>{selected ? `${capabilities.length} capabilities available · ${selected.server_id}` : 'Discover registered MCP applications to get started.'}</span>
            </div>
            <div className="connection-controls">
              <label className="sr-only" htmlFor="api-origin">API address</label>
              <input id="api-origin" value={apiBase} onChange={(event) => setApiBase(event.target.value)} placeholder="API base URL (optional)" />
              <label className="sr-only" htmlFor="server-ids">Server IDs</label>
              <input id="server-ids" value={serverIds} onChange={(event) => setServerIds(event.target.value)} placeholder="Registered server IDs" />
              <label className="sr-only" htmlFor="access-token">Access token</label>
              <input id="access-token" value={token} onChange={(event) => setToken(event.target.value)} placeholder="Enterprise access token" type="password" autoComplete="current-password" />
              <button className="connect-button" type="button" onClick={() => void discoverApplications()} disabled={connecting}>
                {connecting ? <span className="button-spinner" /> : null}{connecting ? 'Connecting' : 'Connect'}
              </button>
            </div>
          </section>

          {error && <div className="error-banner" role="alert"><span>{error}</span><button type="button" onClick={() => setError('')} aria-label="Dismiss">×</button></div>}

          {activeView === 'dashboard' ? (
            dashboard ? (
              <DashboardView dashboard={dashboard} results={results} />
            ) : (
              <section className="empty-view">
                <span className="empty-icon"><NavGlyph kind="dashboard" /></span>
                <h1>Your dashboard will take shape here</h1>
                <p>Ask a question about a registered data source. When a dashboard is returned, its widgets will render from the dashboard specification.</p>
                <button type="button" className="text-action" onClick={() => setActiveView('conversation')}>Start exploring <span aria-hidden="true">→</span></button>
              </section>
            )
          ) : (
            <ConversationWorkspace
              messages={messages}
              draft={draft}
              setDraft={setDraft}
              submitRequest={submitRequest}
              busy={busy}
              selected={selected}
              capabilities={capabilities}
              latestAnalysis={latestAnalysis?.payload}
            />
          )}
        </div>
      </main>
    </div>
  );
}

function ConversationWorkspace({
  messages, draft, setDraft, submitRequest, busy, selected, capabilities, latestAnalysis,
}: {
  messages: ChatEntry[];
  draft: string;
  setDraft: (value: string) => void;
  submitRequest: (event: FormEvent<HTMLFormElement>) => void;
  busy: boolean;
  selected: SourceApplication | null;
  capabilities: RegisteredCapability[];
  latestAnalysis: unknown;
}) {
  return (
    <div className="conversation-layout">
      <section className="conversation-column" aria-label="Analytics conversation">
        {messages.length === 0 ? (
          <div className="welcome-panel">
            <span className="eyebrow"><span className="eyebrow-line" /> INTELLIGENCE, IN CONTEXT</span>
            <h1>Good questions<br /><em>find their own shape.</em></h1>
            <p>Explore your connected data in plain language. Results adapt to the structure and meaning of each source.</p>
            {selected ? (
              <div className="active-source-note"><span className="source-pulse" /><span>Exploring <strong>{selected.name}</strong></span><span className="source-note-separator">·</span><span>{capabilities.length} source capabilities</span></div>
            ) : (
              <div className="active-source-note"><span className="source-pulse muted" /><span>Choose an application from your registered sources to begin.</span></div>
            )}
            <div className="suggestion-heading"><span>START WITH A QUESTION</span><span className="suggestion-rule" /></div>
            <div className="suggestion-grid">
              <Suggestion icon="↗" title="Find a pattern" detail="What is changing over time?" onClick={setDraft} />
              <Suggestion icon="◫" title="Compare groups" detail="How do categories differ?" onClick={setDraft} />
              <Suggestion icon="⌁" title="Understand a shift" detail="What might explain this change?" onClick={setDraft} />
            </div>
          </div>
        ) : (
          <div className="message-list">
            <div className="conversation-date"><span /> CURRENT SESSION <span /></div>
            {messages.map((message) => (
              <article className={`message ${message.role}`} key={message.id}>
                <div className="message-avatar">{message.role === 'user' ? 'U' : <span className="mini-brand-mark"><i /><i /><i /></span>}</div>
                <div className="message-body">
                  <div className="message-meta"><strong>{message.role === 'user' ? 'You' : 'Northstar'}</strong><time>{formatClock(message.createdAt)}</time></div>
                  <p>{message.text}</p>
                  {message.role === 'assistant' && Boolean(message.payload) && <ResponseArtifacts value={message.payload} />}
                </div>
              </article>
            ))}
            {busy && <div className="thinking-indicator"><span className="thinking-dots"><i /><i /><i /></span>Reading your request and shaping the result…</div>}
          </div>
        )}

        <form className="composer" onSubmit={submitRequest}>
          <label className="sr-only" htmlFor="request-draft">Ask a question about your data</label>
          <textarea
            id="request-draft"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
            placeholder={selected ? `Ask anything about ${selected.name}…` : 'Connect a source, then ask a question…'}
            rows={2}
            disabled={busy}
          />
          <div className="composer-toolbar">
            <div className="composer-context">
              {selected ? <><span className="context-pulse" />{selected.name}</> : <span>Select a registered source to add context</span>}
            </div>
            <div className="composer-actions">
              <span className="composer-hint">↵ to send · shift ↵ for new line</span>
              <button className="send-button" type="submit" disabled={busy || !draft.trim()} aria-label="Send request"><span>↑</span></button>
            </div>
          </div>
        </form>
        <p className="composer-disclaimer">Responses are generated from connected sources and may need verification.</p>
      </section>

      <aside className="context-rail" aria-label="Request context">
        <div className="context-header"><span className="eyebrow">SOURCE CONTEXT</span><button type="button" className="icon-button" aria-label="Source context options">···</button></div>
        {selected ? (
          <>
            <div className="context-source-card">
              <span className="context-source-glyph">{selected.name.slice(0, 1).toUpperCase()}</span>
              <span><strong>{selected.name}</strong><small>{selected.id}</small></span>
            </div>
            <div className="context-metadata-row"><span>Server</span><strong>{selected.server_id}</strong></div>
            <div className="context-metadata-row"><span>Capabilities</span><strong>{capabilities.length}</strong></div>
            <div className="context-divider" />
            <div className="capabilities-heading"><span>AVAILABLE TOOLS</span><span>{capabilities.length}</span></div>
            {capabilities.length ? (
              <ul className="capability-list">
                {capabilities.map((capability, index) => (
                  <li key={`${capability.id ?? capability.name ?? capability.tool}-${index}`}>
                    <span className="capability-indicator" />
                    <span><strong>{capability.name ?? capability.tool ?? capability.id ?? 'Capability'}</strong>{capability.description && <small>{capability.description}</small>}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="context-empty">No capability metadata is available yet.</p>}
          </>
        ) : (
          <div className="context-empty-state"><span className="context-empty-icon">⌘</span><strong>No source selected</strong><p>Connect a registered server and select an application to see its available capabilities.</p></div>
        )}
        <div className="context-insight-card">
          <span className="insight-spark">✳</span>
          <strong>{latestAnalysis ? 'Latest result ready' : 'Context-aware analysis'}</strong>
          <p>{latestAnalysis ? 'The most recent response is rendered using its returned result and visualization metadata.' : 'Each request uses the selected source context. Results and fields are discovered at runtime.'}</p>
        </div>
      </aside>
    </div>
  );
}

function ResponseArtifacts({ value }: { value: unknown }) {
  const artifacts = collectArtifacts(value);
  const narratives = collectNarratives(value);
  return (
    <div className="response-artifacts">
      {artifacts.analytics && <div className="inline-result"><AnalyticsResultView value={artifacts.analytics} /></div>}
      {artifacts.dashboard && (
        <div className="inline-dashboard"><DashboardView dashboard={artifacts.dashboard} results={artifacts.results} /></div>
      )}
      {narratives.map((item, index) => <ArtifactList key={`${item.title}-${index}`} title={item.title} values={item.values} />)}
      {!artifacts.analytics && !artifacts.dashboard && narratives.length === 0 && (
        <GenericPayload value={value} />
      )}
    </div>
  );
}

function ArtifactList({ title, values }: { title: string; values: string[] }) {
  return <section className="narrative-artifact"><h3>{title}</h3><ul>{values.map((value, index) => <li key={`${value}-${index}`}>{value}</li>)}</ul></section>;
}

function GenericPayload({ value }: { value: unknown }) {
  const record = asRecord(value);
  const analytics = extractAnalytics(value);
  if (analytics) return <div className="inline-result"><AnalyticsResultView value={analytics} /></div>;
  const fields = Object.entries(record).filter(([key, item]) =>
    !isNarrativeKey(key) && (item === null || ['string', 'number', 'boolean'].includes(typeof item)),
  );
  if (!fields.length) return <p className="artifact-note">The response completed. Its structured result is available in the details below.</p>;
  return <dl className="generic-details">{fields.map(([key, item]) => <div key={key}><dt>{humanize(key)}</dt><dd>{String(item ?? '—')}</dd></div>)}</dl>;
}

function Suggestion({ icon, title, detail, onClick }: { icon: string; title: string; detail: string; onClick: (value: string) => void }) {
  return <button className="suggestion-card" type="button" onClick={() => onClick(detail)}><span className="suggestion-icon">{icon}</span><span><strong>{title}</strong><small>{detail}</small></span><span className="suggestion-arrow">↗</span></button>;
}

function NavGlyph({ kind }: { kind: 'conversation' | 'dashboard' }) {
  return kind === 'conversation' ? (
    <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.25 4.5A1.75 1.75 0 0 1 5 2.75h10A1.75 1.75 0 0 1 16.75 4.5v7A1.75 1.75 0 0 1 15 13.25H8.5l-4 3v-3.15a1.75 1.75 0 0 1-1.25-1.6z" /><path d="M6.5 6.5h7M6.5 9.5h4.5" /></svg>
  ) : (
    <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="2.75" y="3" width="6" height="5.5" rx="1" /><rect x="11.25" y="3" width="6" height="3" rx="1" /><rect x="11.25" y="8.5" width="6" height="8.5" rx="1" /><rect x="2.75" y="11" width="6" height="6" rx="1" /></svg>
  );
}

function normalizeCapabilities(payload: unknown): RegisteredCapability[] {
  const record = asRecord(payload);
  const list = Array.isArray(payload) ? payload : record.capabilities ?? record.tools ?? [];
  return Array.isArray(list) ? list.filter((item): item is RegisteredCapability => Boolean(item) && typeof item === 'object') : [];
}

function extractAnalytics(value: unknown): AnalyticsResult | null {
  const record = asRecord(value);
  const result = asRecord(record.result);
  const visualization = asRecord(record.visualization);
  if (Array.isArray(result.columns) && Array.isArray(result.rows) && typeof visualization.mark === 'string') {
    return value as AnalyticsResult;
  }
  if (isQueryResult(record) && typeof visualization.mark === 'string') {
    return { result: record as unknown as AnalyticsResult['result'], visualization: visualization as unknown as AnalyticsResult['visualization'] };
  }
  return null;
}

function isQueryResult(value: Record<string, unknown>): boolean {
  return Array.isArray(value.columns) && Array.isArray(value.rows);
}

function collectArtifacts(value: unknown): { analytics: AnalyticsResult | null; dashboard: DashboardSpec | null; results: Record<string, AnalyticsResult> } {
  const visited = new Set<object>();
  const found: { analytics: AnalyticsResult | null; dashboard: DashboardSpec | null; results: Record<string, AnalyticsResult> } = { analytics: null, dashboard: null, results: {} };
  const visit = (candidate: unknown) => {
    if (!candidate || typeof candidate !== 'object' || visited.has(candidate)) return;
    visited.add(candidate);
    const record = candidate as Record<string, unknown>;
    const analytics = extractAnalytics(candidate);
    if (analytics) found.analytics = analytics;
    if (isDashboard(record.dashboard)) found.dashboard = record.dashboard;
    if (isDashboard(record)) found.dashboard = record as unknown as DashboardSpec;
    if (record.artifact_id && analytics && typeof record.artifact_id === 'string') found.results[record.artifact_id] = analytics;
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
  if (found.analytics && !Object.keys(found.results).length) found.results['latest-result'] = found.analytics;
  return found;
}

function isDashboard(value: unknown): value is DashboardSpec {
  const record = asRecord(value);
  return typeof record.title === 'string' && Array.isArray(record.widgets) && typeof record.grid_columns === 'number';
}

function responseText(value: unknown): string {
  const record = asRecord(value);
  for (const key of ['summary', 'message', 'clarification']) {
    if (typeof record[key] === 'string' && record[key]) return record[key] as string;
  }
  if (record.result && typeof record.result === 'object') return 'Your analysis is ready.';
  return 'Your request has been processed.';
}

function readError(payload: unknown, status: number): string {
  const record = asRecord(payload);
  const detail = asRecord(record.detail);
  if (typeof detail.message === 'string') return detail.message;
  return `Request failed (${status}). Check the connection and access policy.`;
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.flatMap((item) => typeof item === 'string' ? [item] : []) : [];
}

function collectNarratives(value: unknown): Array<{ title: string; values: string[] }> {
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
        if (values.length) found.set(humanize(key), [...(found.get(humanize(key)) ?? []), ...values]);
      }
      visit(child);
    }
  };
  visit(value);
  return [...found.entries()].map(([title, values]) => ({ title, values }));
}

function isNarrativeKey(key: string): boolean {
  return ['insight', 'insights', 'recommendation', 'recommendations', 'interpretation']
    .includes(key.toLocaleLowerCase());
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function humanize(value: string): string {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function makeId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function formatClock(value: string): string {
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(new Date(value));
}
