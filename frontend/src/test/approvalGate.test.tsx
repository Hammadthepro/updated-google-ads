import { render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ApprovalDetail } from "../pages/Approvals";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));

const approval = (over: any = {}) => ({ id: "a1", title: "Build campaign", status: "VALIDATION_FAILED", payload_version: 1, payload_hash: "h".repeat(64),
  requested_by_email: "x@y.z", created_at: "2026-11-20T10:00:00Z", context: {}, current_state: {}, proposed_state: {}, payload: { operations: [] },
  risks: [], reason: "", expected_effect: "", events: [], history: [], approval_type: "CREATE_CAMPAIGN",
  validation: { passed: false, errors: [{ code: "NO_KEYWORDS", message: "Ad group has no keywords", severity: "error" }], warnings: [] },
  technical_blockers: [{ code: "NO_KEYWORDS", message: "Ad group has no keywords", severity: "error" }],
  approval_gate: { blocked_by: "technical_validation", advisory_findings_block: false }, ...over });

function mount(a: any) {
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(a))) as any;
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={["/approvals/a1"]}><Routes><Route path="/approvals/:id" element={<ApprovalDetail />} /></Routes></MemoryRouter></QueryClientProvider>);
}

describe("Approval gate: technical blockers vs advisory AI recommendations", () => {
  it("shows technical publishing blockers as blocking, and says advisory AI recommendations never block", async () => {
    mount(approval());
    expect(await screen.findByText("Remaining blockers")).toBeInTheDocument();
    expect(screen.getByText(/1 technical publishing blocker\(s\)/)).toBeInTheDocument();
    expect(screen.getByText(/advisory AI recommendations never do/)).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Blockers" })).getByText("NO_KEYWORDS")).toBeInTheDocument();
  });
  it("says there are no blockers when technical validation passed", async () => {
    mount(approval({ status: "PENDING_APPROVAL", validation: { passed: true, errors: [], warnings: [] }, technical_blockers: [], approval_gate: { blocked_by: null, advisory_findings_block: false } }));
    expect(await screen.findByText(/No technical publishing blockers/)).toBeInTheDocument();
  });
});
