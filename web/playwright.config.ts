import { defineConfig, devices } from '@playwright/test';

// MM_E2E_PORT lets parallel worktrees run e2e side by side; each must use its own
// port: a run refuses to start on one already in use, never testing another server's app.
const port = Number(process.env.MM_E2E_PORT ?? 5174);
const desktop = { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 900 } };
// CI tests the built app: the dev server hands every page hundreds of separate modules, which
// made each test about twice as slow. Locally the dev server stays (no build step, live edits);
// CI=1 or MM_E2E_BUILT=1 runs what CI runs. React's development-only checks (StrictMode's double
// effects) therefore run only against the dev server.
const built = Boolean(process.env.CI || process.env.MM_E2E_BUILT);
const dist = `node_modules/.e2e-dist-${port}`; // per port, so parallel runs don't share it
const EXTENSION_SPECS = /companion-(extension|watched)\.spec\.ts$/;

// Headless pinning tests for behavior first evaluated headed (F9). The API is
// replaced by recorded fixtures (e2e/fixtures) and card images are stubbed, so
// the suite is offline and deterministic — no `mm serve` or network needed. Vite's /api proxy
// points at a closed port: a request sent while a page closes (the Edit counts draft, keepalive)
// escapes the mocks, and would otherwise be written to the collection of a running `mm serve`.
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  reporter: [['list']],
  use: {
    baseURL: `http://localhost:${port}`,
    permissions: ['clipboard-read', 'clipboard-write'],
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'chromium', testIgnore: EXTENSION_SPECS, use: desktop },
    // The real-extension specs each launch their own persistent Chromium with the unpacked
    // extension; several at once on a loaded machine flake (service-worker start-up races).
    // One worker for them only — they still run alongside the rest of the suite.
    { name: 'extension', testMatch: EXTENSION_SPECS, workers: 1, use: desktop },
  ],
  webServer: {
    command: built
      ? `npx vite build --outDir ${dist} --emptyOutDir && npx vite preview --outDir ${dist} --port ${port} --strictPort`
      : `npx vite --port ${port} --strictPort`,
    url: `http://localhost:${port}`,
    env: { MM_API_PORT: '1' },
    // A server already there (your own `npm run dev` moves to 5174 when 5173 is taken) proxies to the real API.
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
