declare module '*.css';

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_MCP_SERVER_IDS?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
