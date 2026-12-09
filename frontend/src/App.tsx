import { ComponentType, Suspense } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import Layout from "./components/Layout";
import { Spinner } from "./components/ui";
import { AuthProvider, useAuth } from "./lib/auth";
import { lazyWithRetry } from "./lib/lazyImport";
import { Agent } from "./pages/Agent";

/** A route-level chunk: pages load on first visit, and a stale chunk after a deploy is retried once. */
function page<M>(load: () => Promise<M>, pick: (m: M) => ComponentType<any>, name: string) {
  return lazyWithRetry(() => load().then((m) => ({ default: pick(m) })), name);
}

const auth = () => import("./pages/auth/AuthPages");
const SignIn = page(auth, (m) => m.SignIn, "sign in");
const SignUp = page(auth, (m) => m.SignUp, "sign up");
const ForgotPassword = page(auth, (m) => m.ForgotPassword, "password reset");
const ResetPassword = page(auth, (m) => m.ResetPassword, "password reset");
const pub = () => import("./pages/public/PublicPages");
const Landing = page(pub, (m) => m.Landing, "home");
const Pricing = page(pub, (m) => m.Pricing, "pricing");
const PrivacyPolicy = page(() => import("./pages/PrivacyPolicy"), (m) => m.default, "privacy policy");
const TermsOfService = page(() => import("./pages/TermsOfService"), (m) => m.default, "terms of service");
const ws = () => import("./pages/saas/Workspace");
const GetStarted = page(ws, (m) => m.GetStarted, "get started");
const GoogleIntegrationsPage = page(ws, (m) => m.GoogleIntegrationsPage, "Google connections");
const ModelsAndUsage = page(ws, (m) => m.ModelsAndUsage, "AI model");
const acct = () => import("./pages/saas/BillingAccount");
const Billing = page(acct, (m) => m.Billing, "billing");
const AccountSettings = page(acct, (m) => m.AccountSettings, "account");
const Admin = page(() => import("./pages/admin/Admin"), (m) => m.default, "admin");
const Dashboard = page(() => import("./pages/Dashboard"), (m) => m.default, "overview");
const clients = () => import("./pages/Clients");
const Clients = page(clients, (m) => m.Clients, "clients");
const ClientDetail = page(clients, (m) => m.ClientDetail, "client");
const form = () => import("./pages/ClientForm");
const NewClient = page(form, (m) => m.NewClient, "new client");
const EditClient = page(form, (m) => m.EditClient, "edit client");
const Onboarding = page(() => import("./pages/Onboarding"), (m) => m.Onboarding, "new client");
const AuditReportPage = page(() => import("./pages/AuditReportPage"), (m) => m.AuditReportPage, "audit report");
const biz = () => import("./pages/Businesses");
const Businesses = page(biz, (m) => m.Businesses, "businesses");
const BusinessDetail = page(biz, (m) => m.BusinessDetail, "business");
const Accounts = page(() => import("./pages/Accounts"), (m) => m.default, "accounts");
const tasks = () => import("./pages/Tasks");
const Tasks = page(tasks, (m) => m.Tasks, "work queue");
const TaskDetail = page(tasks, (m) => m.TaskDetail, "task");
const audits = () => import("./pages/Audits");
const Audits = page(audits, (m) => m.Audits, "audits");
const AuditDetail = page(audits, (m) => m.AuditDetail, "audit");
const planner = () => import("./pages/Planner");
const Planner = page(planner, (m) => m.Planner, "plans");
const PlanDetail = page(planner, (m) => m.PlanDetail, "plan");
const approvals = () => import("./pages/Approvals");
const Approvals = page(approvals, (m) => m.Approvals, "approvals");
const ApprovalDetail = page(approvals, (m) => m.ApprovalDetail, "approval");
const Monitor = page(() => import("./pages/Monitor"), (m) => m.default, "monitoring");
const Weekly = page(() => import("./pages/Weekly"), (m) => m.default, "reports");
const Experiments = page(() => import("./pages/Experiments"), (m) => m.default, "experiments");
const Learning = page(() => import("./pages/Learning"), (m) => m.default, "playbook");
const Users = page(() => import("./pages/Users"), (m) => m.default, "users");
const Integrations = page(() => import("./pages/Integrations"), (m) => m.default, "integrations");
const Settings = page(() => import("./pages/Settings"), (m) => m.default, "settings");
const Activity = page(() => import("./pages/Activity"), (m) => m.default, "activity");
const WorkspaceHub = page(() => import("./pages/WorkspaceHub"), (m) => m.default, "settings");

const Loading = () => <div className="p-10"><Spinner /></div>;

function AgentRedirect() {
  const loc = useLocation();
  return <Navigate to={{ pathname: "/", search: loc.search }} replace />;
}

/** Signed-in only. Customer workspaces that have not finished (or skipped) setup are taken to it first. */
function Protected({ children }: { children: JSX.Element }) {
  const { me, loading } = useAuth();
  const loc = useLocation();
  if (loading) return <Loading />;
  if (!me) return <Navigate to={loc.pathname === "/" ? "/welcome" : "/login"} state={{ from: loc.pathname + loc.search }} replace />;
  const setupDone = me.workspace.is_platform || me.onboarding.completed || me.onboarding.skipped;
  if (!setupDone && loc.pathname !== "/get-started") return <Navigate to="/get-started" replace />;
  return children;
}

/** Signed-in visitors skip the sign-in pages. */
function GuestOnly({ children }: { children: JSX.Element }) {
  const { me, loading } = useAuth();
  const loc = useLocation() as { state?: { from?: string } };
  if (loading) return <Loading />;
  return me ? <Navigate to={loc.state?.from || "/"} replace /> : children;
}

function AdminOnly({ children }: { children: JSX.Element }) {
  const { me } = useAuth();
  return me?.is_platform_admin ? children : <Navigate to="/" replace />;
}

/** Company configuration (provider keys, Ads API access, settings) belongs to the platform workspace only. */
function PlatformOnly({ children }: { children: JSX.Element }) {
  const { me } = useAuth();
  return me?.workspace.is_platform ? children : <Navigate to="/integrations/google" replace />;
}

export default function App() {
  return (
    <AuthProvider>
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/welcome" element={<Landing />} />
          <Route path="/pricing" element={<Pricing />} />
          <Route path="/privacy" element={<PrivacyPolicy />} />
          <Route path="/terms" element={<TermsOfService />} />
          <Route path="/login" element={<GuestOnly><SignIn /></GuestOnly>} />
          <Route path="/signup" element={<GuestOnly><SignUp /></GuestOnly>} />
          <Route path="/forgot-password" element={<ForgotPassword />} />
          <Route path="/reset-password" element={<ResetPassword />} />
          <Route path="/get-started" element={<Protected><GetStarted /></Protected>} />
          <Route element={<Protected><Layout /></Protected>}>
            <Route index element={<Agent />} />
            <Route path="agent" element={<AgentRedirect />} />
            <Route path="overview" element={<Dashboard />} />
            <Route path="clients" element={<Clients />} />
            <Route path="clients/new" element={<Onboarding />} />
            <Route path="clients/new/manual" element={<NewClient />} />
            <Route path="clients/:id" element={<ClientDetail />} />
            <Route path="clients/:id/edit" element={<EditClient />} />
            <Route path="audit-reports/:id" element={<AuditReportPage />} />
            <Route path="businesses" element={<Businesses />} />
            <Route path="businesses/:id" element={<BusinessDetail />} />
            <Route path="accounts" element={<Accounts />} />
            <Route path="tasks" element={<Tasks />} />
            <Route path="tasks/:id" element={<TaskDetail />} />
            <Route path="audits" element={<Audits />} />
            <Route path="audits/:id" element={<AuditDetail />} />
            <Route path="planner" element={<Planner />} />
            <Route path="planner/:id" element={<PlanDetail />} />
            <Route path="approvals" element={<Approvals />} />
            <Route path="approvals/:id" element={<ApprovalDetail />} />
            <Route path="monitor" element={<Monitor />} />
            <Route path="weekly" element={<Weekly />} />
            <Route path="experiments" element={<Experiments />} />
            <Route path="learning" element={<Learning />} />
            <Route path="users" element={<Users />} />
            <Route path="integrations" element={<PlatformOnly><Integrations /></PlatformOnly>} />
            <Route path="integrations/google" element={<GoogleIntegrationsPage />} />
            <Route path="settings" element={<PlatformOnly><Settings /></PlatformOnly>} />
            <Route path="workspace" element={<WorkspaceHub />} />
            <Route path="activity" element={<Activity />} />
            <Route path="ai-model" element={<ModelsAndUsage />} />
            <Route path="billing" element={<Billing />} />
            <Route path="account" element={<AccountSettings />} />
            <Route path="admin" element={<AdminOnly><Admin /></AdminOnly>} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </Suspense>
    </AuthProvider>
  );
}
