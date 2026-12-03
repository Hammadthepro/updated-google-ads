import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

/** An admin mutation with busy/error state that refreshes every admin query afterwards. */
export function useAdminAction() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  const run = async <T,>(key: string, fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(key);
    setError(null);
    try {
      const out = await fn();
      await qc.invalidateQueries({ queryKey: ["admin"] });
      return out;
    } catch (e) {
      setError(e);
      return undefined;
    } finally {
      setBusy("");
    }
  };
  return { busy, error, run };
}

/** "" -> null (unlimited), otherwise a whole number. */
export const numOrNull = (v: string): number | null => (v.trim() === "" ? null : Math.max(0, Math.round(Number(v))));
