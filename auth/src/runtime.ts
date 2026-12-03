// Builds the configured auth instance once and checks that the database schema matches what Better Auth expects.
import pg from "pg";
import { getMigrations } from "better-auth/db/migration";
import { createAuth, type Auth } from "./auth.js";
import { loadConfig, type AuthConfig } from "./config.js";
import { Mailer } from "./mailer.js";

export type Runtime = { config: AuthConfig; pool: pg.Pool; mailer: Mailer; auth: Auth };

export function createRuntime(): Runtime {
  const config = loadConfig();
  const pool = new pg.Pool({ connectionString: config.databaseUrl, max: 10, idleTimeoutMillis: 30_000 });
  const mailer = new Mailer(config.mail);
  return { config, pool, mailer, auth: createAuth(config, pool, mailer) };
}

/** Better Auth's own migration planner must find nothing to create or add: the schema is owned by Alembic (migration 0024). */
export async function schemaProblems(rt: Runtime): Promise<string[]> {
  const plan = await getMigrations(rt.auth.options, { throwOnUnsafe: false });
  return [
    ...plan.toBeCreated.map((t) => `missing table ${t.table}`),
    ...plan.toBeAdded.map((t) => `table ${t.table} is missing columns: ${Object.keys(t.fields).join(", ")}`),
  ];
}
