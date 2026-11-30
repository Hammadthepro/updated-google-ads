import { render, screen, within } from "@testing-library/react";
import { EvidenceQuality } from "../components/ResearchAppendix";

const es = {
  answered: 4, total_questions: 5, quality_tiers: { high: 3, medium: 2, low: 4 },
  questions: [
    { key: "offer", question: "What does the client offer, in its own words?", status: "Answered", confidence: "high", sources: [{ title: "Drain Cleaning | Northside", url: "https://n.example/drain" }], other_evidence: [] },
    { key: "demand", question: "What do people search for, and how often?", status: "Partially answered", confidence: "low", sources: [], other_evidence: ["Keyword Planner: 42 idea(s)"],
      missing: "Keywords were found, but no search volume was measured for the selected ones: how often they are searched is unknown." },
    { key: "ads", question: "Which competitors advertise on these searches, and with what message?", status: "Not verified", confidence: "none", sources: [], other_evidence: [] },
  ],
  top_sources: [{ title: "Drain Cleaning | Northside", url: "https://n.example/drain", authority: "client website", quality_score: 100, quality_tier: "high", relevance_reason: "names the service “Drain Cleaning”" },
    { title: "google: “drain cleaning”", url: null, authority: "Google results page", quality_score: 80, quality_tier: "high" }],
  excluded: { rejected: 2, failed: 1, duplicates_merged: 3 },
  effort: { client_pages_read: 7, competitor_sites_read: 3, search_queries: 4, served_from_cache: 2, live_provider_calls: 2, crawls_stopped_early: ["enough evidence after 7 pages"] },
  policy: "Sources are ranked by authority.",
};

describe("Evidence quality summary", () => {
  it("shows answered and unverified questions, quality tiers, the top sources and the research effort instead of raw counts", () => {
    render(<EvidenceQuality es={es} />);
    expect(screen.getByText(/4 of 5 research questions answered/)).toBeInTheDocument();
    const qs = screen.getByRole("list", { name: "Research questions" });
    expect(within(qs).getByText("Answered · high")).toBeInTheDocument();
    expect(within(qs).getByText("Not verified")).toBeInTheDocument();
    expect(within(qs).getByText("Partially answered")).toBeInTheDocument();  // ideas are not measured demand
    expect(within(qs).getByText(/no search volume was measured/)).toBeInTheDocument();
    const top = screen.getByRole("list", { name: "Top sources" });
    expect(within(top).getAllByRole("listitem")).toHaveLength(2);
    expect(within(top).getByText("client website · 100/100")).toBeInTheDocument();
    expect(screen.getByText(/2 rejected and 1 failed \(excluded\)/)).toBeInTheDocument();
    expect(screen.getByText(/2 from cache, 2 live/)).toBeInTheDocument();
    expect(screen.getByText(/stopped early: enough evidence after 7 pages/)).toBeInTheDocument();
  });
});
