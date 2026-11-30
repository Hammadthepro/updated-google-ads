import { lazy, type ComponentType } from "react";

/** A code-split chunk that could not be loaded: the server answered with HTML (a stale hashed file name after a redeploy, or a
 *  Codespaces port-forward login page / 401), or the network dropped. */
export class ChunkLoadError extends Error {
  readonly isChunkLoadError = true;
  constructor(name: string, cause: unknown) {
    super(`The ${name} module could not be loaded (${cause instanceof Error ? cause.message : String(cause)})`);
    this.name = "ChunkLoadError";
  }
}

export function isChunkLoadError(e: unknown): boolean {
  const m = e instanceof Error ? `${e.name} ${e.message}` : String(e);
  return (e as any)?.isChunkLoadError === true || /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|ChunkLoadError|MIME type/i.test(m);
}

/** React.lazy with ONE delayed retry for a transient failure. It never reloads the page (no reload loops): a second failure is thrown as a
 *  ChunkLoadError for the nearest error boundary, which renders a fallback and offers a manual reload. */
export function lazyWithRetry<T extends ComponentType<any>>(factory: () => Promise<{ default: T }>, name: string, delayMs = 800) {
  return lazy(async () => {
    try {
      return await factory();
    } catch (first) {
      await new Promise((r) => setTimeout(r, delayMs));
      try {
        return await factory();
      } catch (second) {
        throw new ChunkLoadError(name, second ?? first);
      }
    }
  });
}
