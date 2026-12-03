// HTTP entry point. nginx forwards /api/auth/* here; everything else goes to the FastAPI backend.
import { createServer } from "node:http";
import { toNodeHandler } from "better-auth/node";
import { handleGoogleGrant } from "./internal.js";
import { createRuntime, refreshGoogleClient, schemaProblems } from "./runtime.js";

const rt = createRuntime();
let handle = toNodeHandler(rt.auth);

const GOOGLE_POLL_MS = 60_000;

/** Picks up the backend's Google OAuth client; the node handler is rebuilt together with the Better Auth instance. */
async function refreshGoogle(): Promise<void> {
  try {
    if (await refreshGoogleClient(rt)) {
      handle = toNodeHandler(rt.auth);
      console.log(`auth: Google client changed, sign-in ${rt.google ? "enabled" : "disabled"}`);
    }
  } catch (err) {
    console.error(`auth: Google client refresh failed (${(err as Error).message})`);
  }
}

async function main(): Promise<void> {
  await refreshGoogle(); // backend may not be up yet: the env fallback stays in place and the poll below keeps trying
  // The API never starts against a schema Better Auth cannot use (same rule as the backend's "alembic upgrade head" first).
  for (let attempt = 1; ; attempt++) {
    try {
      const problems = await schemaProblems(rt);
      if (problems.length) {
        console.error(`auth: database schema is not ready for Better Auth:\n  ${problems.join("\n  ")}`);
        if (attempt >= 30) process.exit(1);
      } else break;
    } catch (err) {
      console.error(`auth: database not reachable yet (${(err as Error).message})`);
      if (attempt >= 30) process.exit(1);
    }
    await new Promise((r) => setTimeout(r, 2000)); // the backend container applies migrations on start
  }

  createServer((req, res) => {
    if (req.url === "/healthz") {
      res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ status: "ok", email: rt.mailer.configured,
        google: !!rt.google }));
      return;
    }
    if (req.url?.split("?")[0] === "/internal/google-grant") {
      void handleGoogleGrant(req, res, { pool: rt.pool, secret: rt.config.secret, getKey: async () => (await rt.auth.$context).secretConfig });
      return;
    }
    if (!req.url?.startsWith("/api/auth")) {
      res.writeHead(404).end();
      return;
    }
    handle(req, res).catch((err) => {
      console.error("auth: unhandled error", err);
      if (!res.headersSent) res.writeHead(500, { "content-type": "application/json" }).end('{"message":"Internal error"}');
    });
  }).listen(rt.config.port, () => {
    console.log(`auth: listening on :${rt.config.port} (email ${rt.mailer.configured ? "configured" : "NOT configured"}, ` +
      `Google sign-in ${rt.google ? "enabled" : "disabled"})`);
  });
  setInterval(() => void refreshGoogle(), GOOGLE_POLL_MS).unref();
}

main();
