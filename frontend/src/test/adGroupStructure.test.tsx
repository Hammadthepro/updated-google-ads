import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { DraftView, keywordCount } from "../pages/Planner";

const g = (name: string, texts: string[]) => ({ name, landing_page: "https://x.example", ads: [], keywords: texts.map((t) => ({ text: t, match_type: "PHRASE" })) });

describe("Ad group keyword counts and theme status", () => {
  it("counts unique keyword texts (phrase + exact of one keyword is one)", () => {
    expect(keywordCount({ keywords: [{ text: "Drain Cleaning", match_type: "PHRASE" }, { text: "drain cleaning", match_type: "EXACT" }, { text: "drain repair", match_type: "EXACT" }] })).toBe(2);
  });
  it("shows each ad group's keyword count, its status and why, and overlaps between groups", () => {
    const draft = { campaign_name: "C", ad_groups: [g("Drain Cleaning", ["a", "b", "c", "d", "e"]), g("Water Heaters", ["water heater repair"])] };
    const structure = { min: 5, max: 20, overlaps: [{ keywords: ["drain cleaning service"], ad_groups: ["Drain Cleaning", "Plumbing"], exact: true }],
      ad_groups: [{ ad_group: "Drain Cleaning", status: "ok", status_reason: "5 keywords (within 5-20)", off_theme: [], mixed_locations: false, places: [] },
        { ad_group: "Water Heaters", status: "too_few", status_reason: "1 genuinely relevant keyword(s) (fewer than 5). This ad group needs further keyword research.", off_theme: [], mixed_locations: false, places: [] }] };
    render(<MemoryRouter><DraftView draft={draft} structure={structure} /></MemoryRouter>);
    expect(screen.getByText("5 keywords")).toBeInTheDocument();
    expect(screen.getByText("1 keywords")).toBeInTheDocument();
    expect(screen.getByText("Needs more research")).toBeInTheDocument();
    expect(screen.getByText(/needs further keyword research/)).toBeInTheDocument();
    expect(screen.getByText(/Keywords in more than one ad group/)).toBeInTheDocument();
  });
});
