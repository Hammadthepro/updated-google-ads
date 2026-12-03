import { Component, type ErrorInfo, type ReactNode } from "react";
import { isChunkLoadError } from "../lib/lazyImport";

type Props = {
  children: ReactNode;
  label?: string;
  /** Rendered instead of the default message (e.g. a 2D visualization when the 3D one fails). */
  fallback?: (error: Error, reset: () => void) => ReactNode;
  onError?: (error: Error) => void;
  /** Changing it clears the error (e.g. the route path, so navigating away recovers). */
  resetKey?: unknown;
};

/** Keeps the page usable when one part cannot render: that part shows a fallback instead of blanking the whole application. A module
 *  that could not be loaded (stale deployment, expired Codespaces port login) gets a manual "Reload" button, never an automatic reload. */
export class ErrorBoundary extends Component<Props, { error: Error | null; key: unknown }> {
  state = { error: null as Error | null, key: this.props.resetKey };
  static getDerivedStateFromError(error: Error) { return { error }; }
  static getDerivedStateFromProps(p: Props, s: { error: Error | null; key: unknown }) {
    return p.resetKey !== s.key ? { error: null, key: p.resetKey } : null;
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[${this.props.label ?? "section"}]`, error, info.componentStack);
    this.props.onError?.(error);
  }
  reset = () => this.setState({ error: null });
  render() {
    const e = this.state.error;
    if (!e) return this.props.children;
    if (this.props.fallback) return this.props.fallback(e, this.reset);
    const chunk = isChunkLoadError(e);
    return (
      <div role="alert" className="rounded-ctrl border border-rule border-l-[3px] border-l-hold bg-hold-soft px-4 py-3 text-sm text-fg">
        {this.props.label ?? "This section"} could not be displayed{chunk ? "" : `: ${e.message}`}.
        {chunk ? <> Part of the app could not be downloaded: the app was probably updated since this page was opened, or the Codespaces
          port session expired. <button type="button" className="font-medium underline underline-offset-2 hover:text-hold-text" onClick={() => window.location.reload()}>Reload the page</button></> :
          " The rest of the page still works."}
      </div>);
  }
}
