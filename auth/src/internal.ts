// Service-to-service endpoints (never under /api/..., so nginx does not route them from the internet) and the backend client lookup.
//
// Internal token: hex(HMAC_SHA256(key = BETTER_AUTH_SECRET or APP_SECRET_KEY, msg = "countersign-internal-v1")), sent as the
// X-Countersign-Internal header. The backend computes the same value with the same secret rule.
import { createHmac, timingSafeEqual } from "node:crypto";
import type { IncomingMessage, ServerResponse } from "node:http";
import { symmetricDecrypt } from "better-auth/crypto";
import type { SecretConfig } from "better-auth/crypto";
import type { Pool } from "pg";

export const INTERNAL_HEADER = "x-countersign-internal";
const INTERNAL_MESSAGE = "countersign-internal-v1";

export type GoogleClient = { clientId: string; clientSecret: string };
export type GoogleGrant =
  | { found: false }
  | { found: true; google_account_id: string; scope: string; refresh_token: string | null; access_token: string | null;
      access_token_expires_at: string | null; updated_at: string };

export function internalToken(secret: string): string {
  return createHmac("sha256", secret).update(INTERNAL_MESSAGE).digest("hex");
}

/** Constant-time check of the X-Countersign-Internal header value. */
export function verifyInternalToken(header: string | string[] | undefined, secret: string): boolean {
  if (typeof header !== "string" || !header) return false;
  const expected = Buffer.from(internalToken(secret));
  const given = Buffer.from(header);
  return given.length === expected.length && timingSafeEqual(given, expected);
}

type KeyProvider = () => Promise<string | SecretConfig>;
type Row = { account_id: string; scope: string | null; refresh_token: string | null; access_token: string | null;
  access_token_expires_at: Date | string | null; updated_at: Date | string };

const iso = (v: Date | string | null): string | null => (v == null ? null : new Date(v).toISOString());
const LEGACY_PLAINTEXT = /^ya29\.|^1\/\//; // Google access / refresh tokens stored before token encryption was switched on

/** Tokens are encrypted by Better Auth (hex or "$ba$" envelope); an older plaintext value is returned as is. */
async function decryptToken(token: string | null, key: string | SecretConfig): Promise<string | null> {
  if (!token) return null;
  if (LEGACY_PLAINTEXT.test(token)) return token;
  const encrypted = token.startsWith("$ba$") || (token.length % 2 === 0 && /^[0-9a-f]+$/i.test(token));
  if (!encrypted) return token;
  try {
    return await symmetricDecrypt({ key, data: token });
  } catch {
    return null; // undecryptable (secret rotated): treated as "no token" rather than leaking ciphertext
  }
}

export async function findGoogleGrant(pool: Pool, userId: string, getKey: KeyProvider): Promise<GoogleGrant> {
  const { rows } = await pool.query<Row>(
    `SELECT account_id, scope, refresh_token, access_token, access_token_expires_at, updated_at
       FROM auth_accounts WHERE provider_id = 'google' AND user_id = $1 ORDER BY updated_at DESC LIMIT 1`, [userId]);
  const row = rows[0];
  if (!row) return { found: false };
  const key = await getKey();
  return {
    found: true,
    google_account_id: row.account_id,
    scope: row.scope ?? "",
    refresh_token: await decryptToken(row.refresh_token, key),
    access_token: await decryptToken(row.access_token, key),
    access_token_expires_at: iso(row.access_token_expires_at),
    updated_at: iso(row.updated_at) as string,
  };
}

export type InternalDeps = { pool: Pool; secret: string; getKey: KeyProvider };

const json = (res: ServerResponse, status: number, body: unknown): void => {
  res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store" }).end(JSON.stringify(body));
};

/** Handles GET /internal/google-grant?user_id=... (the caller has matched the path). */
export async function handleGoogleGrant(req: IncomingMessage, res: ServerResponse, deps: InternalDeps): Promise<void> {
  if (!verifyInternalToken(req.headers[INTERNAL_HEADER], deps.secret)) return json(res, 401, { detail: "Unauthorized" });
  if (req.method !== "GET") return json(res, 405, { detail: "Method not allowed" });
  const userId = new URL(req.url ?? "", "http://internal").searchParams.get("user_id");
  if (!userId) return json(res, 400, { detail: "user_id is required" });
  try {
    json(res, 200, await findGoogleGrant(deps.pool, userId, deps.getKey));
  } catch (err) {
    console.error(`auth: google-grant lookup failed (${(err as Error).message})`);
    json(res, 500, { detail: "Lookup failed" });
  }
}

/** The platform Google OAuth client from the backend (GET /internal/google-client). Never throws.
 *  null = the backend answered that no client is configured; undefined = the backend could not be asked (down, restarting, 5xx),
 *  so the caller keeps whatever client it already has instead of switching sign-in off for a blip. */
export async function fetchBackendGoogleClient(
  backendUrl: string, secret: string, fetchImpl: typeof fetch = fetch, timeoutMs = 3000,
): Promise<GoogleClient | null | undefined> {
  try {
    const res = await fetchImpl(`${backendUrl.replace(/\/$/, "")}/internal/google-client`, {
      headers: { [INTERNAL_HEADER]: internalToken(secret) },
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) return undefined;
    const body = (await res.json()) as { client_id?: unknown; client_secret?: unknown };
    const clientId = typeof body.client_id === "string" ? body.client_id.trim() : "";
    const clientSecret = typeof body.client_secret === "string" ? body.client_secret.trim() : "";
    return clientId && clientSecret ? { clientId, clientSecret } : null;
  } catch {
    return undefined;
  }
}
