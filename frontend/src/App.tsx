import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  ApiError,
  clearStoredSession,
  fetchJsonWithTimeout,
  loadStoredBootId,
  loadStoredToken,
  loadStoredUserName,
  saveStoredSession,
} from './apiClient';
import { ApplicationPicker, normalizeApplications } from './ApplicationPicker';
import { AuthPage } from './AuthPage';
import type {
  AnalyticsResult,
  DashboardSpec,
  RegisteredApplication,
  RegisteredCapability,
} from './contracts';
import { DashboardView } from './DashboardView';
import {
  asRecord,
  collectArtifacts,
  collectNarratives,
  extractAnalytics,
  formatClock,
  humanize,
  isNarrativeKey,
  makeId,
  normalizeCapabilities,
  responseText,
} from './payloadUtils';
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

const configuredApi = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';
const configuredServers = import.meta.env.VITE_MCP_SERVER_IDS || '';

export function App() {
  const [apiBase, setApiBase] = useState(configuredApi);
  const [serverIds, setServerIds] = useState(configuredServers);
  const [token, setToken] = useState(loadStoredToken);
  const [userName, setUserName] = useState(loadStoredUserName);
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
  const discoveryAbortRef = useRef<AbortController | null>(null);
  const discoverySeqRef = useRef(0);

  const endpoint = useMemo(() => apiBase.replace(/\/+$/, ''), [apiBase]);
  const applicationCount = applications.length;
  const latestAnalysis = [...messages].reverse().find((entry) => extractAnalytics(entry.payload));

  function resetSessionState(message = '') {
    discoveryAbortRef.current?.abort();
    clearStoredSession();
    setToken('');
    setUserName('');
    setApplications([]);
    setSelected(null);
    setCapabilities([]);
    setMessages([]);
    setConversationId(makeId());
    setDraft('');
    setDashboard(null);
    setResults({});
    setActiveView('conversation');
    setBusy(false);
    setConnecting(false);
    setError(message);
  }

  function handleUnauthorized(message = 'Session expired or invalid. Please sign in again.') {
    resetSessionState(message);
  }

  useEffect(() => {
    if (!token) return;
    let active = true;
    void fetchJsonWithTimeout(`${endpoint}/auth/boot`, {})
      .then((raw) => {
        if (!active) return;
        const health = asRecord(raw);
        const serverBootId = typeof health.boot_id === 'string' ? health.boot_id : '';
        const storedBootId = loadStoredBootId();
        if (serverBootId && storedBootId !== serverBootId) {
          handleUnauthorized('Project restarted. Please sign in again.');
          return;
        }
        if (configuredServers.trim()) void discoverApplications();
      })
      .catch(() => {
        if (active) handleUnauthorized('Backend unavailable or restarted. Please sign in.');
      });
    return () => {
      active = false;
      discoveryAbortRef.current?.abort();
    };
    // Initial boot-id verification ensures a backend restart always returns to sign-in.
  }, []);

  async function requestJson(
    path: string,
    init: RequestInit = {},
    signal?: AbortSignal,
    overrideToken?: string,
  ): Promise<unknown> {
    return fetchJsonWithTimeout(`${endpoint}${path}`, init, {
      token: overrideToken ?? token,
      signal,
      onUnauthorized: () => handleUnauthorized(),
    });
  }

  async function discoverApplications(overrideToken?: string, overrideUser?: string) {
    const activeToken = (overrideToken ?? token).trim();
    const servers = serverIds.split(',').map((value) => value.trim()).filter(Boolean);
    if (servers.length === 0 || !activeToken) {
      setError('Enter a registered server ID and sign in (or provide an access token) to discover sources.');
      return;
    }
    discoveryAbortRef.current?.abort();
    const controller = new AbortController();
    discoveryAbortRef.current = controller;
    const seq = ++discoverySeqRef.current;

    setConnecting(true);
    setError('');
    saveStoredSession(activeToken, overrideUser);

    try {
      const settled = await Promise.allSettled(
        servers.map(async (serverId) => {
          const payload = await requestJson(
            `/data/${encodeURIComponent(serverId)}/applications`,
            {},
            controller.signal,
            activeToken,
          );
          return normalizeApplications(payload).map((application) => ({ ...application, server_id: serverId }));
        }),
      );

      if (controller.signal.aborted || seq !== discoverySeqRef.current) return;

      const next: SourceApplication[] = [];
      const failedServers: string[] = [];
      let sawUnauthorized = false;

      settled.forEach((outcome, index) => {
        const serverId = servers[index];
        if (outcome.status === 'fulfilled') {
          next.push(...outcome.value);
        } else {
          if (outcome.reason instanceof ApiError && outcome.reason.isAuthError) {
            sawUnauthorized = true;
          }
          const reasonMsg = outcome.reason instanceof Error ? outcome.reason.message : 'unreachable';
          failedServers.push(`${serverId}: ${reasonMsg}`);
        }
      });

      if (sawUnauthorized && next.length === 0) {
        handleUnauthorized();
        return;
      }

      if (next.length > 0) {
        setApplications(next);
        setSelected((current) =>
          next.find((application) => application.id === current?.id && application.server_id === current?.server_id) ??
          next[0] ??
          null,
        );
      } else if (failedServers.length > 0) {
        // Only clear if every server failed and none returned data.
        setApplications([]);
        setSelected(null);
      } else {
        setApplications([]);
        setSelected(null);
        setError('No applications were returned by the registered servers.');
      }

      if (failedServers.length > 0) {
        setError(
          next.length > 0
            ? `Some sources failed to load (${failedServers.join('; ')}). Healthy sources remain available.`
            : `Source discovery failed (${failedServers.join('; ')}).`,
        );
      }
    } finally {
      if (seq === discoverySeqRef.current) {
        setConnecting(false);
      }
    }
  }

  async function submitAccountAuth(
    mode: 'login' | 'register',
    accountUsername: string,
    accountPassword: string,
    entToken: string,
  ) {
    if (!accountUsername.trim() || !accountPassword) {
      setError('Enter a username and password.');
      return;
    }
    if (mode === 'register' && !entToken.trim()) {
      setError('Enter the enterprise access token once to create your account.');
      return;
    }
    setConnecting(true);
    setError('');
    try {
      const path = mode === 'register' ? '/auth/register' : '/auth/login';
      const body = mode === 'register'
        ? { username: accountUsername.trim(), password: accountPassword, enterprise_token: entToken.trim() }
        : { username: accountUsername.trim(), password: accountPassword };
      let payload: Record<string, unknown>;
      try {
        const raw = await fetchJsonWithTimeout(`${endpoint}${path}`, {
          method: 'POST',
          body: JSON.stringify(body),
        });
        payload = asRecord(raw);
      } catch (cause) {
        if (cause instanceof ApiError) throw cause;
        throw new Error(`Cannot reach backend at ${endpoint}. Make sure run_project.bat is running.`);
      }
      const nextToken = String(payload.access_token || '');
      const nextUser = String(payload.user_id || accountUsername.trim());
      const nextBootId = typeof payload.boot_id === 'string' ? payload.boot_id : undefined;
      if (!nextToken) throw new Error('Authentication did not return an access token.');
      setToken(nextToken);
      setUserName(nextUser);
      saveStoredSession(nextToken, nextUser, nextBootId);
      await discoverApplications(nextToken, nextUser);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Authentication failed.');
      setConnecting(false);
    }
  }

  async function submitTokenAuth(rawToken: string) {
    const trimmed = rawToken.trim();
    if (!trimmed) {
      setError('Enter an enterprise access token.');
      return;
    }
    try {
      const health = asRecord(await fetchJsonWithTimeout(`${endpoint}/auth/boot`, {}));
      const bootId = typeof health.boot_id === 'string' ? health.boot_id : undefined;
      saveStoredSession(trimmed, 'Enterprise user', bootId);
    } catch {
      saveStoredSession(trimmed, 'Enterprise user');
    }
    setToken(trimmed);
    setUserName('Enterprise user');
    await discoverApplications(trimmed, 'Enterprise user');
  }

  function signOut() {
    resetSessionState('');
  }

  useEffect(() => {
    if (!selected || !token) {
      setCapabilities([]);
      return;
    }
    const controller = new AbortController();
    void requestJson(
      `/data/${encodeURIComponent(selected.server_id)}/applications/${encodeURIComponent(selected.id)}/capabilities`,
      {},
      controller.signal,
    ).then((payload) => {
      if (!controller.signal.aborted) setCapabilities(normalizeCapabilities(payload));
    }).catch((cause: unknown) => {
      if (controller.signal.aborted) return;
      setCapabilities([]);
      if (cause instanceof Error) setError(cause.message);
    });
    return () => { controller.abort(); };
    // requestJson is bound to the current connection configuration.
  }, [selected?.id, selected?.server_id, token, endpoint]);

  function chooseApplication(application: RegisteredApplication) {
    const source = applications.find((candidate) =>
      candidate.id === application.id && candidate.server_id === (application as SourceApplication).server_id,
    );
    if (source) {
      if (source.id !== selected?.id || source.server_id !== selected?.server_id) {
        setConversationId(makeId());
        setError('');
      }
      setSelected(source);
    }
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

  if (!token) {
    return (
      <AuthPage
        apiBase={apiBase}
        serverIds={serverIds}
        busy={connecting}
        error={error}
        onClearError={() => setError('')}
        onChangeApiBase={setApiBase}
        onChangeServerIds={setServerIds}
        onAccountAuth={submitAccountAuth}
        onTokenAuth={submitTokenAuth}
      />
    );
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
        <div className="sidebar-build-id" style={{ fontSize: '0.72rem', opacity: 0.65, padding: '0 0.75rem 0.5rem' }}>
          Build: {typeof __APP_BUILD_ID__ !== 'undefined' ? __APP_BUILD_ID__ : 'dev'}
        </div>
        <div className="user-card">
          <span className="user-avatar">{userName ? userName.slice(0, 1).toUpperCase() : (token ? 'U' : 'G')}</span>
          <span className="user-copy"><strong>{userName || (token ? 'Signed-in user' : 'Guest session')}</strong><small>{token ? 'Authenticated' : 'Sign in required'}</small></span>
          <button className="text-action" type="button" onClick={signOut} aria-label="Sign out">Sign Out</button>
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
              <strong>{selected ? `Connected to ${selected.name}` : 'Select or refresh data sources'}</strong>
              <span>{selected ? `${capabilities.length} capabilities available · ${selected.server_id}` : 'Discover registered MCP applications to get started.'}</span>
            </div>
            <div className="connection-controls">
              <label className="sr-only" htmlFor="server-ids">Server IDs</label>
              <input id="server-ids" value={serverIds} onChange={(event) => setServerIds(event.target.value)} placeholder="Registered server IDs" />
              <button className="connect-button" type="button" onClick={() => void discoverApplications()} disabled={connecting}>
                {connecting ? <span className="button-spinner" /> : null}{connecting ? 'Refreshing' : 'Refresh Sources'}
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
              <Suggestion icon="↗" title="Trend over time" detail="Show total value over time" onClick={setDraft} />
              <Suggestion icon="◫" title="Compare groups" detail="Count records by category" onClick={setDraft} />
              <Suggestion icon="⌁" title="Top performers" detail="Show top 5 records by value" onClick={setDraft} />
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
