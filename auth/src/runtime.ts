// Builds the configured auth instance and checks that the database schema matches what Better Auth expects.
// The Google OAuth client is owned by the backend (admin Integrations page); it is re-read every minute and the Better Auth
// instance is rebuilt only when the client id/secret actually change. GOOGLE_CLIENT_ID/SECRET are the fallback.
import pg from "pg";
import { getMigrations } from "better-auth/db/migration";
import { createAuth, type Auth } from "./auth.js";
import { loadConfig, type AuthConfig } from "./config.js";
import { fetchBackendGoogleClient, type GoogleClient } from "./internal.js";
import { Mailer } from "./mailer.js";

export type Runtime = { config: AuthConfig; pool: pg.Pool; mailer: Mailer; auth: Auth; google: GoogleClient | null };
export type ClientFetcher = () => Promise<GoogleClient | null | undefined>;

export function createRuntime(): Runtime {
  const config = loadConfig();
  const pool = new pg.Pool({ connectionString: config.databaseUrl, max: 10, idleTimeoutMillis: 30_000 });
  const mailer = new Mailer(config.mail);
  return { config, pool, mailer, google: config.google, auth: createAuth(config, pool, mailer, config.google) };
}

export const sameClient = (a: GoogleClient | null, b: GoogleClient | null): boolean =>
  a === b || (!!a && !!b && a.clientId === b.clientId && a.clientSecret === b.clientSecret);

/** Backend first, environment fallback. undefined = the backend could not be asked (the caller keeps its current client). */
export async function resolveGoogleClient(config: AuthConfig, fetchClient?: ClientFetcher): Promise<GoogleClient | null | undefined> {
  const fetcher = fetchClient ?? (() => fetchBackendGoogleClient(config.backendInternalUrl, config.secret));
  const fromBackend = await fetcher();
  return fromBackend === undefined ? undefined : fromBackend ?? config.google;
}

/** Re-resolves the client; rebuilds rt.auth only when it changed. Returns true when a rebuild happened. */
export async function refreshGoogleClient(
  rt: Runtime, fetchClient?: ClientFetcher,
  build: (google: GoogleClient | null) => Auth = (g) => createAuth(rt.config, rt.pool, rt.mailer, g),
): Promise<boolean> {
  const next = await resolveGoogleClient(rt.config, fetchClient);
  if (next === undefined || sameClient(next, rt.google)) return false; // backend unreachable: keep the current client
  rt.auth = build(next);
  rt.google = next;
  return true;
}

/** Better Auth's own migration planner must find nothing to create or add: the schema is owned by Alembic (migration 0024). */
export async function schemaProblems(rt: Runtime): Promise<string[]> {
  const plan = await getMigrations(rt.auth.options, { throwOnUnsafe: false });
  return [
    ...plan.toBeCreated.map((t) => `missing table ${t.table}`),
    ...plan.toBeAdded.map((t) => `table ${t.table} is missing columns: ${Object.keys(t.fields).join(", ")}`),
  ];
}
