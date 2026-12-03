// Better Auth (served at /api/auth by the auth service). Plain fetch: same-origin cookies; Better Auth checks the Origin header.
import { ApiError } from "../api/client";

async function call<T = any>(path: string, body?: unknown, method = "POST"): Promise<T> {
  const res = await fetch(`/api/auth${path}`, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json", Accept: "application/json" } : { Accept: "application/json" },
    credentials: "same-origin",
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!res.ok) {
    const code = data?.code ?? "error";
    throw new ApiError(res.status, code, friendly(code, data?.message ?? res.statusText), data ?? {});
  }
  return data as T;
}

/** Better Auth error codes, said the way a person needs to hear them. */
function friendly(code: string, fallback: string): string {
  const map: Record<string, string> = {
    INVALID_EMAIL_OR_PASSWORD: "The email or password is not correct.",
    EMAIL_NOT_VERIFIED: "Confirm your email address first: we sent you a link (you can send it again below).",
    USER_ALREADY_EXISTS: "An account with this email already exists. Sign in or reset your password.",
    USER_ALREADY_EXISTS_USE_ANOTHER_EMAIL: "An account with this email already exists. Sign in or reset your password.",
    PASSWORD_TOO_SHORT: "The password must be at least 8 characters.",
    PASSWORD_TOO_LONG: "The password is too long (128 characters at most).",
    INVALID_TOKEN: "This link is invalid or has expired. Request a new one.",
    ACCOUNT_SUSPENDED: "This account is suspended. Contact support.",
    WORKSPACE_SUSPENDED: "This workspace is suspended. Contact support.",
    TOO_MANY_REQUESTS: "Too many attempts. Wait a minute and try again.",
  };
  return map[code] ?? fallback;
}

const origin = () => window.location.origin;

/** The three product scopes "Continue with Google" asks for on top of identity: Google Ads, Analytics (read-only), Search Console (read-only). */
export const GOOGLE_PRODUCT_SCOPES = [
  "https://www.googleapis.com/auth/adwords",
  "https://www.googleapis.com/auth/analytics.readonly",
  "https://www.googleapis.com/auth/webmasters.readonly",
];

export const authClient = {
  signUp: (name: string, email: string, password: string) =>
    call("/sign-up/email", { name, email, password, callbackURL: `${origin()}/get-started` }),
  signIn: (email: string, password: string, rememberMe = true) =>
    call("/sign-in/email", { email, password, rememberMe, callbackURL: `${origin()}/` }),
  /** Google sign-in: identity (openid, email, profile) plus GOOGLE_PRODUCT_SCOPES in one consent screen, so the workspace's Google
   *  connections can be set up right away. Google may let the user untick any of them. Navigates away to Google. */
  signInWithGoogle: async (next = "/") => {
    const out = await call<{ url?: string }>("/sign-in/social", { provider: "google", scopes: GOOGLE_PRODUCT_SCOPES, callbackURL: `${origin()}${next}`,
      newUserCallbackURL: `${origin()}/get-started`, errorCallbackURL: `${origin()}/login` });
    if (out?.url) window.location.assign(out.url);
  },
  signOut: () => call("/sign-out", {}),
  resendVerification: (email: string) => call("/send-verification-email", { email, callbackURL: `${origin()}/get-started` }),
  requestPasswordReset: (email: string) => call("/request-password-reset", { email, redirectTo: `${origin()}/reset-password` }),
  resetPassword: (token: string, newPassword: string) => call("/reset-password", { token, newPassword }),
  changePassword: (currentPassword: string, newPassword: string) =>
    call("/change-password", { currentPassword, newPassword, revokeOtherSessions: true }),
  listSessions: () => call<any[]>("/list-sessions", undefined, "GET"),
  revokeOtherSessions: () => call("/revoke-other-sessions", {}),
};
