import { test, expect, request } from '@playwright/test';

/**
 * The MCP endpoint (/mcp/) is outside /api/, so the platform's sign-in gate
 * does not cover it; it carries its own. An agent client must present a token:
 * its account's own (the tools then run as that account) or the deployment's
 * shared MCP token. Without one it is refused before any tool can run.
 *
 *   E2E_BASE_URL=http://localhost:8080 npx playwright test e2e/mcp_access.spec.ts --workers=1
 */
const LIVE = !!process.env.E2E_BASE_URL;
const BASE = process.env.E2E_BASE_URL || 'http://localhost:8080';
const API = `${BASE}/api/v1`;

const INITIALIZE = {
  jsonrpc: '2.0',
  id: 1,
  method: 'initialize',
  params: {
    protocolVersion: '2025-06-18',
    capabilities: {},
    clientInfo: { name: 'e2e-check', version: '0' },
  },
};
const MCP_HEADERS = { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' };

test.describe('MCP access (live stack)', () => {
  test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');

  test('without a token the endpoint refuses; with the account token it enters', async () => {
    const anonymous = await request.newContext({ baseURL: BASE });
    const refused = await anonymous.post(`${BASE}/mcp/`, { headers: MCP_HEADERS, data: INITIALIZE });
    expect(refused.status()).toBe(401);
    expect(await refused.text()).toContain('Authorization');
    await anonymous.dispose();

    const login = await request.newContext({ baseURL: BASE });
    const auth = await login.post(`${API}/auth/login`, {
      data: { username: 'student01', password: 'Meta2b-2026' },
    });
    expect(auth.status()).toBeLessThan(300);
    const token = (await auth.json()).token as string;
    await login.dispose();

    const signedIn = await request.newContext({
      baseURL: BASE,
      extraHTTPHeaders: { ...MCP_HEADERS, Authorization: `Bearer ${token}` },
    });
    const admitted = await signedIn.post(`${BASE}/mcp/`, { data: INITIALIZE });
    expect(admitted.status(), await admitted.text()).toBe(200);
    await signedIn.dispose();
  });
});
