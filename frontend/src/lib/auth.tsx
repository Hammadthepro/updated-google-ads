import { createContext, ReactNode, useContext } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { authClient } from "./authClient";

export type User = { id: string; email: string; name: string; role: string; permissions: string[]; client_ids?: string[]; email_verified?: boolean };
export type Me = {
  user: User;
  workspace: { id: string; name: string; status: string; is_platform: boolean; is_owner: boolean };
  plan: { id: string; code: string; name: string; is_free: boolean } | null;
  subscription_status: string;
  features: Record<string, boolean>;
  onboarding: { completed: boolean; skipped: boolean; steps: Record<string, string> };
  is_platform_admin: boolean;
};
type Ctx = { me: Me | null; user: User | null; loading: boolean; can: (p: string) => boolean; has: (feature: string) => boolean;
  /** Refetches the session; resolves once the new profile is in the cache. */
  refresh: () => Promise<void>; logout: () => Promise<void> };

const AuthCtx = createContext<Ctx>({ me: null, user: null, loading: true, can: () => false, has: () => false, refresh: async () => {}, logout: async () => {} });

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const q = useQuery<Me>({ queryKey: ["me"], queryFn: () => api.get("/auth/me"), retry: false, staleTime: 30_000 });
  const me = q.data ?? null;
  const user = me?.user ?? null;
  const value: Ctx = {
    me,
    user,
    loading: q.isLoading,
    can: (p) => !!user?.permissions.includes(p),
    has: (f) => !!me?.features?.[f],
    refresh: () => qc.invalidateQueries({ queryKey: ["me"] }),
    logout: async () => {
      try { await authClient.signOut(); } finally {
        qc.clear();
        window.location.href = "/login";
      }
    },
  };
  return <AuthCtx.Provider value={value}>{children}</AuthCtx.Provider>;
}

export const useAuth = () => useContext(AuthCtx);

export const ROLE_LABEL: Record<string, string> = {
  SUPER_ADMIN: "Super Admin", ADMIN: "Admin", CAMPAIGN_MANAGER: "Campaign Manager", ANALYST: "Analyst",
};
