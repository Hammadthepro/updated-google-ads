import { render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { isChunkLoadError, lazyWithRetry } from "../lib/lazyImport";

// The live failure: after a redeploy (or an expired Codespaces port login) the lazy 3D chunk came back as text/html, the dynamic import
// rejected with "Failed to fetch dynamically imported module", and with no boundary the whole application unmounted (white page).
const stale = () => Promise.reject(new TypeError("Failed to fetch dynamically imported module: http://x/assets/Scene3D-CFLrtEdY.js"));

describe("a failed lazy 3D module never blanks the page", () => {
  it("retries once, then shows the 2D fallback while the rest of the page stays", async () => {
    const factory = vi.fn(stale);
    const Scene3D = lazyWithRetry(factory, "3D visualization", 10);
    const reload = vi.fn();
    Object.defineProperty(window, "location", { value: { ...window.location, reload }, writable: true });
    render(<main>
      <h1>Task page</h1>
      <ErrorBoundary label="3D visualization" fallback={() => <div>2D map</div>}>
        <Suspense fallback={<div>loading</div>}><Scene3D /></Suspense>
      </ErrorBoundary>
      <section>Campaign structure</section>
    </main>);
    expect(await screen.findByText("2D map")).toBeInTheDocument();
    expect(screen.getByText("Task page")).toBeInTheDocument();
    expect(screen.getByText("Campaign structure")).toBeInTheDocument();
    expect(factory).toHaveBeenCalledTimes(2);  // one retry, no loop
    expect(reload).not.toHaveBeenCalled();     // never an automatic reload
  });

  it("without a custom fallback it explains the cause and offers a manual reload", async () => {
    const Broken = lazyWithRetry(stale, "report", 10);
    render(<ErrorBoundary label="This page"><Suspense fallback={null}><Broken /></Suspense></ErrorBoundary>);
    expect(await screen.findByRole("alert")).toHaveTextContent("the app was probably updated since this page was opened");
    expect(screen.getByRole("button", { name: "Reload the page" })).toBeInTheDocument();
    expect(isChunkLoadError(new TypeError("Failed to fetch dynamically imported module: x"))).toBe(true);
    expect(isChunkLoadError(new Error("x is undefined"))).toBe(false);
  });

  it("a route boundary recovers when the path changes", async () => {
    const Bad = () => { throw new Error("boom"); };
    const { rerender } = render(<ErrorBoundary label="This page" resetKey="/a"><Bad /></ErrorBoundary>);
    expect(screen.getByRole("alert")).toHaveTextContent("boom");
    rerender(<ErrorBoundary label="This page" resetKey="/b"><div>Other page</div></ErrorBoundary>);
    expect(screen.getByText("Other page")).toBeInTheDocument();
  });
});
