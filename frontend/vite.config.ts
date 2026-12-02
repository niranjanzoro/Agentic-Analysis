import { execSync } from 'node:child_process';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

function resolveBuildId(): string {
  try {
    return execSync('git rev-parse --short HEAD', { stdio: ['ignore', 'pipe', 'ignore'] })
      .toString()
      .trim();
  } catch {
    return 'local';
  }
}

export default defineConfig({
  plugins: [react()],
  envDir: '..',
  define: {
    __APP_BUILD_ID__: JSON.stringify(`${resolveBuildId()}-${new Date().toISOString().slice(0, 16)}`),
  },
});
