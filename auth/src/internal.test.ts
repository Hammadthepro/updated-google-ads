import { test } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import type { IncomingMessage, ServerResponse } from "node:http";
import { symmetricEncrypt } from "better-auth/crypto";
import type { Pool } from "pg";
import { fetchBackendGoogleClient, handleGoogleGrant, internalToken, INTERNAL_HEADER, verifyInternalToken } from "./internal.js";
import type { AuthConfig } from "./config.js";
import { refreshGoogleClient, resolveGoogleClient, type Runtime } from "./runtime.js";
import type { Auth } from "./auth.js";

const SECRET = "s".repeat(40);

test("internal token is HMAC-SHA256 of the fixed message; good, bad and missing headers", () => {
  const expected = createHmac("sha256", SECRET).update("countersign-internal-v1").digest("hex");
  assert.equal(internalToken(SECRET), expected);
  assert.equal(verifyInternalToken(expected, SECRET), true);
  assert.equal(verifyInternalToken("0".repeat(64), SECRET), false);
  assert.equal(verifyInternalToken("short", SECRET), false);
  assert.equal(verifyInternalToken(undefined, SECRET), false);
  assert.equal(verifyInternalToken(expected, "t".repeat(40)), false);
});

function fakeRes() {
  const out = { status: 0, body: "" };
  const res = { writeHead(s: number) { out.status = s; return res; }, end(b: string) { out.body = b; } } as unknown as ServerResponse;
  return { out, res };
}
const req = (url: string, token?: string, method = "GET") =>
  ({ url, method, headers: token === undefined ? {} : { [INTERNAL_HEADER]: token } }) as unknown as IncomingMessage;
const poolWith = (rows: unknown[], seen: unknown[][] = []) =>
  ({ query: async (_sql: string, params: unknown[]) => { seen.push(params); return { rows }; } }) as unknown as Pool;

test("grant handler: unauthorized without or with a wrong token, never touches the database", async () => {
  const seen: unknown[][] = [];
  for (const token of [undefined, "bad"]) {
    const { out, res } = fakeRes();
    await handleGoogleGrant(req("/internal/google-grant?user_id=u1", token), res, { pool: poolWith([], seen), secret: SECRET, getKey: async () => SECRET });
    assert.equal(out.status, 401);
  }
  assert.equal(seen.length, 0);
});

test("grant handler: not found, and missing user_id", async () => {
  const ok = internalToken(SECRET);
  let r = fakeRes();
  await handleGoogleGrant(req("/internal/google-grant?user_id=u1", ok), r.res, { pool: poolWith([]), secret: SECRET, getKey: async () => SECRET });
  assert.deepEqual([r.out.status, JSON.parse(r.out.body)], [200, { found: false }]);
  r = fakeRes();
  await handleGoogleGrant(req("/internal/google-grant", ok), r.res, { pool: poolWith([]), secret: SECRET, getKey: async () => SECRET });
  assert.equal(r.out.status, 400);
});

test("grant handler: found, tokens decrypted with Better Auth's helper; legacy plaintext passes through", async () => {
  const seen: unknown[][] = [];
  const when = new Date("2026-12-04T10:00:00Z");
  const rows = [{
    account_id: "g-123", scope: "openid email https://www.googleapis.com/auth/adwords",
    refresh_token: await symmetricEncrypt({ key: SECRET, data: "1//refresh" }), access_token: "ya29.plain",
    access_token_expires_at: when, updated_at: when,
  }];
  const { out, res } = fakeRes();
  await handleGoogleGrant(req("/internal/google-grant?user_id=u1", internalToken(SECRET)), res, { pool: poolWith(rows, seen), secret: SECRET, getKey: async () => SECRET });
  assert.equal(out.status, 200);
  assert.deepEqual(JSON.parse(out.body), {
    found: true, google_account_id: "g-123", scope: rows[0].scope, refresh_token: "1//refresh", access_token: "ya29.plain",
    access_token_expires_at: when.toISOString(), updated_at: when.toISOString(),
  });
  assert.deepEqual(seen[0], ["u1"]);
});

test("grant handler: null tokens stay null", async () => {
  const when = new Date();
  const rows = [{ account_id: "g", scope: null, refresh_token: null, access_token: null, access_token_expires_at: null, updated_at: when }];
  const { out, res } = fakeRes();
  await handleGoogleGrant(req("/internal/google-grant?user_id=u", internalToken(SECRET)), res, { pool: poolWith(rows), secret: SECRET, getKey: async () => SECRET });
  const body = JSON.parse(out.body);
  assert.deepEqual([body.refresh_token, body.access_token, body.access_token_expires_at, body.scope], [null, null, null, ""]);
});

const jsonFetch = (body: unknown, ok = true, seen: { url?: string; headers?: unknown } = {}) =>
  (async (url: string, init: RequestInit) => { seen.url = url; seen.headers = init.headers; return { ok, json: async () => body }; }) as unknown as typeof fetch;

test("backend client fetch: sends the token, parses, and never throws", async () => {
  const seen: { url?: string; headers?: unknown } = {};
  const c = await fetchBackendGoogleClient("http://backend:8000/", SECRET, jsonFetch({ client_id: " id ", client_secret: "sec" }, true, seen));
  assert.deepEqual(c, { clientId: "id", clientSecret: "sec" });
  assert.equal(seen.url, "http://backend:8000/internal/google-client");
  assert.deepEqual(seen.headers, { [INTERNAL_HEADER]: internalToken(SECRET) });
  assert.equal(await fetchBackendGoogleClient("http://b", SECRET, jsonFetch({})), null);
  assert.equal(await fetchBackendGoogleClient("http://b", SECRET, jsonFetch({ client_id: "a", client_secret: "b" }, false)), undefined);
  assert.equal(await fetchBackendGoogleClient("http://b", SECRET, (async () => { throw new Error("down"); }) as unknown as typeof fetch), undefined);
});

const config = (google: AuthConfig["google"]) => ({ secret: SECRET, backendInternalUrl: "http://backend:8000", google }) as AuthConfig;
const envClient = { clientId: "env-id", clientSecret: "env-secret" };

test("client resolution: backend wins, env is the fallback", async () => {
  const be = { clientId: "be-id", clientSecret: "be-secret" };
  assert.deepEqual(await resolveGoogleClient(config(envClient), async () => be), be);
  assert.deepEqual(await resolveGoogleClient(config(envClient), async () => null), envClient);
  assert.equal(await resolveGoogleClient(config(null), async () => null), null);
  assert.equal(await resolveGoogleClient(config(envClient), async () => undefined), undefined);
});

test("refresh rebuilds only when the client changes", async () => {
  const rt = { config: config(envClient), google: envClient, auth: "A0" } as unknown as Runtime;
  let builds = 0;
  const build = () => { builds++; return `A${builds}` as unknown as Auth; };
  const be = { clientId: "be-id", clientSecret: "be-secret" };
  assert.equal(await refreshGoogleClient(rt, async () => null, build), false); // env fallback == current
  assert.equal(await refreshGoogleClient(rt, async () => ({ ...be }), build), true);
  assert.equal(await refreshGoogleClient(rt, async () => ({ ...be }), build), false); // equal copy: no rebuild
  assert.equal(builds, 1);
  assert.deepEqual(rt.google, be);
  assert.equal(await refreshGoogleClient(rt, async () => ({ ...be, clientSecret: "rotated" }), build), true);
  assert.equal(await refreshGoogleClient(rt, async () => undefined, build), false); // backend unreachable: keep the current client
  assert.equal(rt.google?.clientSecret, "rotated");
  assert.equal(await refreshGoogleClient(rt, async () => null, build), true); // backend says none configured -> env fallback
  assert.deepEqual(rt.google, envClient);
  assert.equal(builds, 3);
});
