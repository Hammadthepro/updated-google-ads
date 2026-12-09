import { FormEvent, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import { authClient } from "../../lib/authClient";
import { useAuth } from "../../lib/auth";
import { AuthShell, Divider, GoogleButton } from "../../components/saas/AuthShell";
import { Button, ErrorBox, Field, Input, Notice, Spinner } from "../../components/ui";

const useAuthConfig = () => useQuery({ queryKey: ["auth-config"], queryFn: () => api.get("/auth/config"), staleTime: 300_000 });

/** Runs an async form action with busy/error state. */
function useSubmit() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await fn(); } catch (e) { setError(e); } finally { setBusy(false); }
  };
  return { busy, error, run, setError };
}

function GoogleOption({ next = "/" }: { next?: string }) {
  const cfg = useAuthConfig();
  const s = useSubmit();
  if (!cfg.data?.google) return null;
  return (
    <>
      <GoogleButton disabled={s.busy} onClick={() => s.run(() => authClient.signInWithGoogle(next))} />
      {s.error ? <div className="mt-3"><ErrorBox error={s.error} /></div> : null}
      <Divider />
    </>
  );
}

function ResendVerification({ email }: { email: string }) {
  const s = useSubmit();
  const [sent, setSent] = useState(false);
  if (sent) return <Notice tone="green">A new confirmation link is on its way to <b>{email}</b>.</Notice>;
  return (
    <div className="mt-3">
      <Button size="sm" disabled={s.busy || !email} onClick={() => s.run(async () => { await authClient.resendVerification(email); setSent(true); })}>
        Send the confirmation email again
      </Button>
      {s.error ? <div className="mt-2"><ErrorBox error={s.error} /></div> : null}
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ sign in
export function SignIn() {
  const { user, refresh } = useAuth();
  const qc = useQueryClient();
  const nav = useNavigate();
  const loc = useLocation() as { state?: { from?: string } };
  const [params] = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const s = useSubmit();
  if (user) return <Navigate to={loc.state?.from || "/"} replace />;
  const unverified = s.error instanceof ApiError && s.error.code === "EMAIL_NOT_VERIFIED";

  const submit = (e: FormEvent) => {
    e.preventDefault();
    s.run(async () => {
      await authClient.signIn(email.trim(), password);
      await qc.invalidateQueries({ queryKey: ["me"] });
      refresh();
      nav(loc.state?.from || "/", { replace: true });
    });
  };
  return (
    <AuthShell title="Sign in" subtitle="Welcome back." footer={<>New here? <Link className="font-medium text-fg underline underline-offset-2 hover:decoration-2" to="/signup">Create an account</Link><br /><span className="text-2xs"><Link className="underline underline-offset-2 hover:decoration-2" to="/terms">Terms</Link> · <Link className="underline underline-offset-2 hover:decoration-2" to="/privacy">Privacy</Link></span></>}>
      {params.get("verified") && <div className="mb-4"><Notice tone="green">Your email is confirmed. Sign in to continue.</Notice></div>}
      {params.get("error") && <div className="mb-4"><Notice tone="red">Sign-in with Google did not complete ({params.get("error")}). Try again.</Notice></div>}
      <GoogleOption next={loc.state?.from || "/"} />
      <form className="space-y-4" onSubmit={submit}>
        <Field label="Email"><Input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Password" hint={<Link className="text-fg underline underline-offset-2 hover:decoration-2" to="/forgot-password">Forgot your password?</Link>}>
          <Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" disabled={s.busy}>{s.busy ? "Signing in…" : "Sign in"}</Button>
      </form>
      {s.error ? <div className="mt-4"><ErrorBox error={s.error} />{unverified && <ResendVerification email={email.trim()} />}</div> : null}
    </AuthShell>
  );
}

// ------------------------------------------------------------------------------------------------ sign up
export function SignUp() {
  const { user } = useAuth();
  const [params] = useSearchParams();
  const [form, setForm] = useState({ name: "", email: "", password: "", confirm: "" });
  const [done, setDone] = useState(false);
  const s = useSubmit();
  if (user) return <Navigate to="/" replace />;
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (form.password !== form.confirm) return s.setError(new Error("The two passwords do not match."));
    if (form.password.length < 8) return s.setError(new Error("Use at least 8 characters for the password."));
    s.run(async () => { await authClient.signUp(form.name.trim(), form.email.trim(), form.password); setDone(true); });
  };
  if (done) return (
    <AuthShell title="Confirm your email" subtitle="One more step.">
      <p className="text-[13px] text-fg">We sent a confirmation link to <b>{form.email}</b>. Open it to activate your account; it is valid for 24 hours.</p>
      <ResendVerification email={form.email.trim()} />
      <p className="mt-4 text-[13px]"><Link className="text-fg underline underline-offset-2 hover:decoration-2" to="/login">Back to sign in</Link></p>
    </AuthShell>
  );
  return (
    <AuthShell title="Create your account" subtitle={params.get("plan") ? "Start free, then choose your plan inside the app." : "Start on the free plan. No card required."}
      footer={<>Already have an account? <Link className="font-medium text-fg underline underline-offset-2 hover:decoration-2" to="/login">Sign in</Link></>}>
      <GoogleOption next="/get-started" />
      <form className="space-y-4" onSubmit={submit}>
        <Field label="Your name"><Input autoComplete="name" required maxLength={200} value={form.name} onChange={set("name")} /></Field>
        <Field label="Work email"><Input type="email" autoComplete="email" required value={form.email} onChange={set("email")} /></Field>
        <Field label="Password" hint="At least 8 characters.">
          <Input type="password" autoComplete="new-password" required minLength={8} maxLength={128} value={form.password} onChange={set("password")} />
        </Field>
        <Field label="Repeat the password"><Input type="password" autoComplete="new-password" required value={form.confirm} onChange={set("confirm")} /></Field>
        <Button type="submit" variant="primary" disabled={s.busy}>{s.busy ? "Creating account…" : "Create account"}</Button>
      </form>
      {s.error ? <div className="mt-4"><ErrorBox error={s.error} /></div> : null}
      <p className="mt-4 text-2xs text-muted">By creating an account you agree to the <Link className="underline underline-offset-2 hover:decoration-2" to="/terms">Terms of Service</Link> and <Link className="underline underline-offset-2 hover:decoration-2" to="/privacy">Privacy Policy</Link>. Continue with Google asks once for your Google Ads, Analytics (read-only) and Search Console (read-only); you can untick any of them. With email sign-up you connect Google later, in one step.</p>
    </AuthShell>
  );
}

// ------------------------------------------------------------------------------------------------ password recovery
export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const s = useSubmit();
  return (
    <AuthShell title="Reset your password" footer={<Link className="text-fg underline underline-offset-2 hover:decoration-2" to="/login">Back to sign in</Link>}>
      {sent ? (
        <Notice tone="green">If an account exists for <b>{email}</b>, a reset link is on its way. It is valid for one hour.</Notice>
      ) : (
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); s.run(async () => { await authClient.requestPasswordReset(email.trim()); setSent(true); }); }}>
          <p className="text-[13px] text-muted">Enter the email you signed up with and we will send you a link to choose a new password.</p>
          <Field label="Email"><Input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <Button type="submit" variant="primary" disabled={s.busy}>{s.busy ? "Sending…" : "Send reset link"}</Button>
        </form>
      )}
      {s.error ? <div className="mt-4"><ErrorBox error={s.error} /></div> : null}
    </AuthShell>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [done, setDone] = useState(false);
  const s = useSubmit();
  if (!token || params.get("error")) return (
    <AuthShell title="Link expired">
      <Notice tone="red">This reset link is invalid or has expired.</Notice>
      <p className="mt-4 text-[13px]"><Link className="text-fg underline underline-offset-2 hover:decoration-2" to="/forgot-password">Request a new link</Link></p>
    </AuthShell>
  );
  return (
    <AuthShell title="Choose a new password" footer={<Link className="text-fg underline underline-offset-2 hover:decoration-2" to="/login">Back to sign in</Link>}>
      {done ? (
        <><Notice tone="green">Your password was changed and every other session was signed out.</Notice>
          <p className="mt-4 text-[13px]"><Link className="font-medium text-fg underline underline-offset-2 hover:decoration-2" to="/login">Sign in</Link></p></>
      ) : (
        <form className="space-y-4" onSubmit={(e) => {
          e.preventDefault();
          if (password !== confirm) return s.setError(new Error("The two passwords do not match."));
          s.run(async () => { await authClient.resetPassword(token, password); setDone(true); });
        }}>
          <Field label="New password" hint="At least 8 characters."><Input type="password" autoComplete="new-password" required minLength={8} maxLength={128} value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
          <Field label="Repeat the new password"><Input type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
          <Button type="submit" variant="primary" disabled={s.busy}>{s.busy ? "Saving…" : "Save new password"}</Button>
        </form>
      )}
      {s.error ? <div className="mt-4"><ErrorBox error={s.error} /></div> : null}
    </AuthShell>
  );
}

export function AuthLoading() {
  return <div className="flex min-h-screen items-center justify-center bg-paper"><Spinner /></div>;
}
