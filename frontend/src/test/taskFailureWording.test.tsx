import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { DraftFailure } from "../components/campaignBuild/DraftRetry";
import { plainAiError } from "../lib/aiErrors";

let platform = false;
vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true, me: { is_platform_admin: platform, workspace: { is_platform: platform } } }) }));

const mount = (node: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>);
const TRUNC = "OpenRouter (nvidia/nemotron-3.5-super-vl:free) stopped at the output-token limit after 4,000 tokens [http_200]; the partial JSON was discarded";
const SCHEMA = "Invalid AI output: ad_groups.0.ads.0.descriptions: List should have at most 4 items after validation, not 6";
const failed = (error: string, error_kind: string, extra: any = {}) => ({ id: "t1", status: "FAILED", error: "x", draft_retry: { available: true }, ...extra,
  draft_attempts: [{ attempt: 1, kind: "initial", status: "failed", calls: [{ provider: "openrouter", model: "m", attempt: 1, ok: false, error, error_kind }] }] });

describe("plain-language AI failures", () => {
  it("classifies truncation and schema errors only", () => {
    expect(plainAiError(TRUNC)).toMatch(/too long and was cut off/);
    expect(plainAiError(SCHEMA)).toMatch(/did not match the required format/);
    expect(plainAiError("HTTP 413 too large")).toBeNull();
  });

  it("customers see plain wording with the technical text behind Details", () => {
    platform = false;
    mount(<DraftFailure task={failed(TRUNC, "output_truncated")} />);
    expect(screen.getByText(/too long and was cut off./)).toBeInTheDocument();
    expect(screen.getByText("Details")).toBeInTheDocument();
    expect(screen.getByText(/the partial JSON was discarded/).closest("details")).not.toBeNull();
  });

  it("platform admins keep the full technical text", () => {
    platform = true;
    mount(<DraftFailure task={failed(SCHEMA, "schema_invalid")} />);
    expect(screen.getByText(/List should have at most 4 items/)).toBeInTheDocument();
    expect(screen.queryByText("Details")).toBeNull();
  });
});

describe("used-up AI allowance", () => {
  const task = { id: "t2", status: "FAILED", error: "You have used all 40 AI runs included this month.",
    draft_retry: { available: false, limit_reached: { metric: "ai_runs", limit: 40, resets_at: "2027-01-01T00:00:00+00:00" } },
    draft_attempts: [{ attempt: 1, kind: "initial", status: "failed", limit: { metric: "ai_runs", limit: 40 }, calls: [] }] };

  it("says so plainly, links to Billing and offers no Retry draft", () => {
    platform = false;
    mount(<DraftFailure task={task} />);
    expect(screen.getByText("Your plan's AI allowance is used up")).toBeInTheDocument();
    expect(screen.getByText(/used all 40 AI runs/)).toBeInTheDocument();
    expect(screen.getByText(/allowance resets on/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry draft" })).toBeNull();
    expect(screen.queryByText("AI drafting failed")).toBeNull();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/billing");
  });
});
