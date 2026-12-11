// Better Auth configuration. Better Auth is the authentication framework; PostgreSQL (the application's database) stores everything.
//
// Tables (created by the backend's Alembic migration 0024, verified at start-up with Better Auth's migration planner):
//   user -> users (the application's existing table: ids, roles and every relationship are preserved)
//   session -> auth_sessions, account -> auth_accounts, verification -> auth_verifications, rateLimit -> auth_rate_limits
// The FastAPI backend authenticates API calls by verifying the same signed session cookie against auth_sessions.
import { randomUUID } from "node:crypto";
import { betterAuth } from "better-auth";
import { APIError } from "better-auth/api";
import type { Pool } from "pg";
import type { AuthConfig } from "./config.js";
import type { GoogleClient } from "./internal.js";
import { Mailer, resetMail, verificationMail } from "./mailer.js";

/** camelCase Better Auth field -> snake_case column, for every field we map. */
const snake = <K extends string>(...fields: K[]) =>
  Object.fromEntries(fields.map((f) => [f, f.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`)])) as Record<K, string>;

/** Ids in the same format as the application's own (32 hex characters). */
const newId = () => randomUUID().replace(/-/g, "");

/** Suspended users and workspaces cannot start a session (checked on every sign-in path: password, Google, auto sign-in). */
async function assertActive(pool: Pool, userId: string): Promise<void> {
  const { rows } = await pool.query(
    `SELECT u.is_active, u.suspended_reason, w.status AS ws_status, w.suspended_reason AS ws_reason
       FROM users u LEFT JOIN workspaces w ON w.id = u.workspace_id WHERE u.id = $1`, [userId]);
  const row = rows[0];
  if (!row) throw new APIError("UNAUTHORIZED", { message: "Unknown account" });
  if (!row.is_active) {
    throw new APIError("FORBIDDEN", { message: `This account is suspended${row.suspended_reason ? `: ${row.suspended_reason}` : ""}`, code: "ACCOUNT_SUSPENDED" });
  }
  if (row.ws_status === "SUSPENDED") {
    throw new APIError("FORBIDDEN", { message: `This workspace is suspended${row.ws_reason ? `: ${row.ws_reason}` : ""}`, code: "WORKSPACE_SUSPENDED" });
  }
}

export function createAuth(config: AuthConfig, pool: Pool, mailer: Mailer, google: GoogleClient | null) {
  return betterAuth({
    appName: "Auto Ads Pilot",
    baseURL: config.appUrl,
    basePath: "/api/auth",
    secret: config.secret,
    database: pool,
    trustedOrigins: config.trustedOrigins,
    telemetry: { enabled: false },

    user: {
      modelName: "users",
      fields: snake("emailVerified", "createdAt", "updatedAt"),
      changeEmail: { enabled: false }, // email is the account identity across billing and integrations
    },
    session: {
      modelName: "auth_sessions",
      fields: snake("userId", "expiresAt", "ipAddress", "userAgent", "createdAt", "updatedAt"),
      expiresIn: config.sessionTtlSeconds,
      updateAge: Math.min(3600, Math.floor(config.sessionTtlSeconds / 2)),
      cookieCache: { enabled: false }, // the backend re-checks every request against the database (suspension is immediate)
    },
    account: {
      modelName: "auth_accounts",
      fields: snake("userId", "accountId", "providerId", "accessToken", "refreshToken", "idToken", "accessTokenExpiresAt",
        "refreshTokenExpiresAt", "createdAt", "updatedAt"),
      encryptOAuthTokens: true,
      // Signing in with Google links to an existing account with the same (Google-verified) email.
      accountLinking: { enabled: true, trustedProviders: ["google"] },
    },
    verification: { modelName: "auth_verifications", fields: snake("expiresAt", "createdAt", "updatedAt") },
    rateLimit: {
      enabled: true,
      storage: "database",
      modelName: "auth_rate_limits",
      fields: snake("lastRequest"),
      window: 60,
      max: 120,
      customRules: {
        "/sign-in/email": { window: 60, max: 10 },
        "/sign-up/email": { window: 60, max: 5 },
        "/request-password-reset": { window: 300, max: 5 },
        "/send-verification-email": { window: 300, max: 5 },
      },
    },

    emailAndPassword: {
      enabled: true,
      requireEmailVerification: true,
      minPasswordLength: 8,
      maxPasswordLength: 128,
      autoSignIn: false,
      revokeSessionsOnPasswordReset: true,
      resetPasswordTokenExpiresIn: 3600,
      sendResetPassword: async ({ user, url }) => mailer.send(resetMail(user.email, url)),
    },
    emailVerification: {
      sendOnSignUp: true,
      sendOnSignIn: true,
      autoSignInAfterVerification: true,
      expiresIn: 24 * 3600,
      sendVerificationEmail: async ({ user, url }) => mailer.send(verificationMail(user.email, url)),
    },
    // Google sign-in. Base scopes are the default identity ones (openid, email, profile); the frontend adds the Google Ads / GA4 /
    // Search Console scopes per request (body.scopes), so one consent screen covers sign-in and the product connections. Offline
    // access yields the refresh token the backend imports through /internal/google-grant.
    socialProviders: google
      ? { google: { clientId: google.clientId, clientSecret: google.clientSecret, accessType: "offline", prompt: "select_account" } }
      : {},

    databaseHooks: {
      session: { create: { before: async (session) => { await assertActive(pool, session.userId); } } },
    },

    advanced: {
      cookiePrefix: "gaa",
      useSecureCookies: config.secureCookies,
      defaultCookieAttributes: { httpOnly: true, sameSite: "lax", path: "/" },
      database: { generateId: newId },
      ipAddress: { ipAddressHeaders: ["x-real-ip"] }, // set by nginx from the TCP peer, never from a client header
    },
  });
}

export type Auth = ReturnType<typeof createAuth>;
