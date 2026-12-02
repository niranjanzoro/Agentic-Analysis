import { useRef, useState, type FormEvent, type KeyboardEvent } from 'react';

type AuthMode = 'login' | 'register' | 'token';
const AUTH_TABS: Array<{ id: AuthMode; label: string }> = [
  { id: 'login', label: 'Sign In' },
  { id: 'register', label: 'Create Account' },
  { id: 'token', label: 'Token' },
];

interface AuthPageProps {
  apiBase: string;
  serverIds: string;
  busy: boolean;
  error: string;
  onClearError: () => void;
  onChangeApiBase: (value: string) => void;
  onChangeServerIds: (value: string) => void;
  onAccountAuth: (mode: 'login' | 'register', username: string, password: string, enterpriseToken: string) => Promise<void>;
  onTokenAuth: (token: string) => Promise<void>;
}

export function AuthPage({
  apiBase,
  serverIds,
  busy,
  error,
  onClearError,
  onChangeApiBase,
  onChangeServerIds,
  onAccountAuth,
  onTokenAuth,
}: AuthPageProps) {
  const [mode, setMode] = useState<AuthMode>('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [enterpriseToken, setEnterpriseToken] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const tabRefs = useRef<Partial<Record<AuthMode, HTMLButtonElement | null>>>({});

  function selectTab(nextMode: AuthMode) {
    setMode(nextMode);
    onClearError();
    tabRefs.current[nextMode]?.focus();
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | null = null;
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % AUTH_TABS.length;
    else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + AUTH_TABS.length) % AUTH_TABS.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = AUTH_TABS.length - 1;
    if (nextIndex !== null) {
      event.preventDefault();
      selectTab(AUTH_TABS[nextIndex].id);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mode === 'token') {
      await onTokenAuth(enterpriseToken);
      return;
    }
    await onAccountAuth(mode, username, password, enterpriseToken);
  }

  return (
    <main className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <div>
            <strong>Northstar</strong>
            <span className="brand-product">ANALYTICS</span>
          </div>
        </div>

        <h1 className="auth-title">
          {mode === 'login' ? 'Sign in to your workspace' : mode === 'register' ? 'Create your account' : 'Connect with enterprise token'}
        </h1>
        <p className="auth-subtitle">
          {mode === 'login'
            ? 'Enter your username and password to access your connected data sources.'
            : mode === 'register'
              ? 'Use your enterprise access token once to create a personal sign-in.'
              : 'Authenticate directly using your enterprise bearer token.'}
        </p>

        <div className="auth-tabs" role="tablist" aria-label="Authentication mode">
          {AUTH_TABS.map((tab, index) => (
            <button
              key={tab.id}
              ref={(el) => { tabRefs.current[tab.id] = el; }}
              id={`auth-tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={mode === tab.id}
              aria-controls="auth-tabpanel"
              tabIndex={mode === tab.id ? 0 : -1}
              className={mode === tab.id ? 'auth-tab active' : 'auth-tab'}
              onClick={() => selectTab(tab.id)}
              onKeyDown={(event) => handleTabKeyDown(event, index)}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {error && (
          <div className="error-banner" role="alert">
            <span>{error}</span>
            <button type="button" onClick={onClearError} aria-label="Dismiss">×</button>
          </div>
        )}

        <form
          id="auth-tabpanel"
          role="tabpanel"
          aria-labelledby={`auth-tab-${mode}`}
          className="auth-form"
          onSubmit={(e) => void handleSubmit(e)}
        >
          {mode !== 'token' && (
            <>
              <div className="auth-field">
                <label htmlFor="auth-username">Username</label>
                <input
                  id="auth-username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="e.g. niranjan"
                  autoComplete="username"
                  required
                />
              </div>
              <div className="auth-field">
                <label htmlFor="auth-password">Password</label>
                <input
                  id="auth-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Minimum 6 characters"
                  autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                  required
                />
              </div>
            </>
          )}

          {(mode === 'register' || mode === 'token') && (
            <div className="auth-field">
              <label htmlFor="auth-enterprise-token">
                {mode === 'register' ? 'Enterprise Access Token (one-time)' : 'Enterprise Access Token'}
              </label>
              <input
                id="auth-enterprise-token"
                type="password"
                value={enterpriseToken}
                onChange={(e) => setEnterpriseToken(e.target.value)}
                placeholder="Paste your DEV_AUTH_TOKEN or enterprise token"
                required
              />
            </div>
          )}

          <button className="auth-submit" type="submit" disabled={busy}>
            {busy ? <span className="button-spinner" /> : null}
            {busy
              ? 'Connecting…'
              : mode === 'login'
                ? 'Sign In'
                : mode === 'register'
                  ? 'Create Account & Sign In'
                  : 'Connect'}
          </button>
        </form>

        <div className="auth-advanced">
          <button type="button" className="text-action" onClick={() => setShowAdvanced((v) => !v)}>
            {showAdvanced ? 'Hide connection settings' : 'Connection settings'}
          </button>
          {showAdvanced && (
            <div className="auth-advanced-fields">
              <div className="auth-field">
                <label htmlFor="auth-api-base">Backend API URL</label>
                <input id="auth-api-base" value={apiBase} onChange={(e) => onChangeApiBase(e.target.value)} />
              </div>
              <div className="auth-field">
                <label htmlFor="auth-server-ids">MCP Server IDs</label>
                <input id="auth-server-ids" value={serverIds} onChange={(e) => onChangeServerIds(e.target.value)} />
              </div>
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
