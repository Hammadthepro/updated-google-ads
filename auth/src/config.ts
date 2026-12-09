// Environment for the auth service. The same .env as the backend: one source of truth for the database, secret and SMTP settings.

export type MailConfig = { host: string; port: number; user: string; password: string; from: string; secure: boolean } | null;

export type AuthConfig = {
  appEnv: string;
  production: boolean;
  appUrl: string;
  trustedOrigins: string[];
  databaseUrl: string;
  secret: string;
  sessionTtlSeconds: number;
  secureCookies: boolean;
  /** Env fallback only: the live client comes from the backend (see runtime.ts). */
  google: { clientId: string; clientSecret: string } | null;
  backendInternalUrl: string;
  mail: MailConfig;
  port: number;
};

const env = (name: string, fallback = ""): string => (process.env[name] ?? "").trim() || fallback;

/** SQLAlchemy URLs (postgresql+psycopg://) -> node-postgres URLs (postgresql://). sslmode is kept. */
export function toPgUrl(url: string): string {
  return url.replace(/^postgres(ql)?\+[a-z0-9]+:\/\//i, "postgresql://");
}

function mailConfig(production: boolean): MailConfig {
  const host = env("SMTP_HOST");
  if (host) {
    const port = Number(env("SMTP_PORT", "587"));
    return { host, port, user: env("SMTP_USER"), password: env("SMTP_PASSWORD"), from: env("SMTP_FROM", "no-reply@localhost"), secure: port === 465 };
  }
  // Development only: a local mail catcher (Mailpit in docker-compose) so verification and reset emails can be opened for real.
  const dev = env("MAIL_DEV_HOST");
  if (dev && !production) {
    const [h, p] = dev.split(":");
    return { host: h, port: Number(p || 1025), user: "", password: "", from: env("SMTP_FROM", "no-reply@localhost"), secure: false };
  }
  return null;
}

export function loadConfig(): AuthConfig {
  const appEnv = env("APP_ENV", "development");
  const production = appEnv === "production";
  const appUrl = env("APP_URL", "http://localhost:5173").replace(/\/$/, "");
  const secret = env("BETTER_AUTH_SECRET") || env("APP_SECRET_KEY");
  if (secret.length < 32) {
    throw new Error("BETTER_AUTH_SECRET (or APP_SECRET_KEY) must be at least 32 characters; run scripts/create-env.sh");
  }
  if (production) {
    const problems: string[] = [];
    let host = "";
    try { host = new URL(appUrl).hostname; } catch { /* reported below */ }
    if (!appUrl.startsWith("https://") || !host || ["localhost", "127.0.0.1", "[::1]"].includes(host)) problems.push("APP_URL must be the public https:// address of the app");
    if (secret.startsWith("dev-")) problems.push("BETTER_AUTH_SECRET / APP_SECRET_KEY must not be a development default");
    if (env("SESSION_COOKIE_SECURE", "true") !== "true") problems.push("SESSION_COOKIE_SECURE must be true");
    if (!env("SMTP_HOST")) problems.push("SMTP_HOST is required (sign-up verification and password-reset emails)");
    if (problems.length) throw new Error(`Production configuration is not safe: ${problems.join("; ")}`);
  }
  const databaseUrl = toPgUrl(env("COMPOSE_DATABASE_URL") || env("DATABASE_URL"));
  if (!databaseUrl) throw new Error("DATABASE_URL is not set");
  const origins = env("CORS_ORIGINS").split(",").map((o) => o.trim()).filter(Boolean);
  const clientId = env("GOOGLE_CLIENT_ID");
  const clientSecret = env("GOOGLE_CLIENT_SECRET");
  return {
    appEnv,
    production,
    appUrl,
    trustedOrigins: Array.from(new Set([appUrl, ...origins])),
    databaseUrl,
    secret,
    sessionTtlSeconds: Math.max(1, Number(env("SESSION_TTL_HOURS", "168"))) * 3600,
    secureCookies: env("SESSION_COOKIE_SECURE", production ? "true" : "false") === "true",
    google: clientId && clientSecret ? { clientId, clientSecret } : null,
    backendInternalUrl: env("BACKEND_INTERNAL_URL", "http://backend:8000").replace(/\/$/, ""),
    mail: mailConfig(production),
    port: Number(env("AUTH_PORT", "3001")),
  };
}
