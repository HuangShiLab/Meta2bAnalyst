import { request } from '@playwright/test';

/**
 * Delete the sessions an end-to-end run created in the classroom account.
 *
 * Loading a demo dataset makes a session of a few MB every time. Left
 * behind, they fill the account's 500 MB quota until the demo can no longer
 * be loaded (HTTP 413). Only sessions created since `startedAt` (UTC,
 * `YYYY-MM-DDTHH:MM:SS`) and carrying the names the specs give them are
 * touched, so nothing of a person using the account is removed.
 *
 * Does nothing without E2E_BASE_URL: the preview server has no backend.
 */
export async function deleteSessionsCreatedSince(
  startedAt: string,
  namePatterns: RegExp[] = [/^Demo - /, /^Dataset /],
): Promise<void> {
  const base = process.env.E2E_BASE_URL;
  if (!base) return;
  const ctx = await request.newContext({ baseURL: base });
  try {
    const login = await ctx.post('/api/v1/auth/login', {
      data: { username: 'student01', password: 'Meta2b-2026' },
    });
    const token = (await login.json()).token as string;
    const headers = { Authorization: `Bearer ${token}` };
    const now = new Date().toISOString().slice(0, 19);
    for (let skip = 0; ; skip += 100) {
      const res = await ctx.get(`/api/v1/sessions?skip=${skip}&limit=100`, { headers });
      // the list endpoint answers {"sessions": [...], "total": n}
      const list: Array<{ id: string; name?: string; created_at?: string }> =
        (await res.json()).sessions ?? [];
      for (const s of list) {
        const created = (s.created_at ?? '').slice(0, 19);
        if (created >= startedAt && created <= now && namePatterns.some((p) => p.test(s.name ?? ''))) {
          await ctx.delete(`/api/v1/sessions/${s.id}`, { headers });
        }
      }
      if (list.length < 100) break;
    }
  } finally {
    await ctx.dispose();
  }
}
