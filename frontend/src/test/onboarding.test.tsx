import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { Onboarding } from "../pages/Onboarding";
import { TaskForm } from "../pages/Tasks";

vi.mock("../lib/auth", () => ({ useAuth: () => ({ can: () => true }) }));
const json = (b: any, status = 200) => new Response(JSON.stringify(b), { status, headers: { "content-type": "application/json" } });
const rec = (value: any, status: string, source = "", extra: any = {}) => ({ value, status, source, source_url: source ? "https://x.example/" : null, note: "", edited: false, ...extra });
const ORDER = ["website", "name", "category", "phone", "email", "lead_form_url", "thank_you_url", "gtm_id", "gbp_url", "address", "services", "selling_points", "service_areas"];
const session = (over: any = {}) => ({
  id: "ob1", website_url: "https://www.lakeview.example/", status: "READY_FOR_REVIEW", order: ORDER, error: "", client_id: null,
  labels: Object.fromEntries(ORDER.map((k) => [k, { name: "Business name", phone: "Business phone", thank_you_url: "Thank-you / conversion page", service_areas: "Service areas (cities and ZIP codes)", services: "Services and products", selling_points: "Key selling points" }[k] ?? k])),
  summary: { verified: 3, needs_verification: 2, not_found: 1 }, research: { notes: ["Google Places: matched the listing with the same website."] },
  fields: { website: rec("https://www.lakeview.example/", "verified", "Entered by the team"), name: rec("Lakeview Roofing", "verified", "Website structured data + Google Places"),
    category: rec("Roofing contractor", "verified", "Google Places"), phone: rec("(555) 777-1200", "verified", "Website + Google Places"),
    email: rec("hello@lakeview.example", "needs_verification", "Website (email link)"), lead_form_url: rec("https://www.lakeview.example/contact", "needs_verification", "Website (form found)"),
    thank_you_url: rec(null, "not_found", "", { note: "No thank-you page was found; it was not assumed to exist." }), gtm_id: rec("GTM-SIM1234", "verified", "Website page source"),
    gbp_url: rec(null, "not_found"), address: rec("410 Example Blvd, Austin, TX 78701", "verified", "Google Places"),
    services: { items: [{ value: "Roof Repair", status: "needs_verification", source: "Website navigation menu" }], status: "needs_verification", note: "", edited: false },
    selling_points: { items: [], status: "not_found", note: "", edited: false },
    service_areas: { items: [{ value: "Austin, TX", status: "verified", source: "Google Places" }, { value: "78664", status: "needs_verification", source: "Website structured data (areaServed)" }], status: "needs_verification", note: "", edited: false } },
  ...over });

function mount(entry: string, element: JSX.Element, path = "/clients/new") {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[entry]}><Routes><Route path={path} element={element} /><Route path="/clients/:id" element={<div>client page</div>} /><Route path="/tasks/:id" element={<div>task page</div>} /></Routes></MemoryRouter>
  </QueryClientProvider>);
}

describe("Website-first onboarding", () => {
  it("asks only for the website and starts the research", async () => {
    const posts: any[] = [];
    globalThis.fetch = vi.fn(async (u: any, init?: any) => { if (init?.method === "POST") { posts.push([String(u), JSON.parse(init.body)]); return json(session({ status: "RESEARCHING" })); } return json(session({ status: "RESEARCHING" })); }) as any;
    mount("/clients/new", <Onboarding />);
    expect(screen.getAllByRole("textbox")).toHaveLength(1);
    expect(screen.getByRole("link", { name: /Enter all details manually/ })).toHaveAttribute("href", "/clients/new/manual");
    fireEvent.change(screen.getByLabelText("Website URL"), { target: { value: "lakeview.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Research website" }));
    await waitFor(() => expect(posts).toEqual([["/api/v1/onboarding", { website: "lakeview.example" }]]));
    expect(await screen.findByText(/Reading the website/)).toBeInTheDocument();
  });

  it("shows every field with its status and source, and notes what was not assumed", async () => {
    globalThis.fetch = vi.fn(async () => json(session())) as any;
    mount("/clients/new?id=ob1", <Onboarding />);
    const table = await screen.findByRole("table", { name: "Researched fields" });
    const row = (label: string) => within(table).getByRole("row", { name: new RegExp(label) });
    expect(within(row("Business name")).getByText("Verified")).toBeInTheDocument();
    expect(within(row("Business name")).getByRole("link", { name: /Google Places/ })).toBeInTheDocument();
    expect(within(row("Thank-you")).getByText("Not found")).toBeInTheDocument();
    expect(within(row("Thank-you")).getByText(/not assumed to exist/)).toBeInTheDocument();
    expect(screen.getAllByText("Needs verification").length).toBeGreaterThan(0);
    expect(screen.getByText(/Google Places: matched the listing/)).toBeInTheDocument();
  });

  it("lets the team edit, remove and add, then confirms with the changes and shows server field errors", async () => {
    const posts: any[] = [];
    let fail = true;
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      if (init?.method === "POST") {
        posts.push([String(u), JSON.parse(init.body)]);
        if (fail) { fail = false; return json({ error: { code: "profile_invalid", message: "Please fix the highlighted fields", details: { fields: { phone: "Enter a valid phone" } } } }, 422); }
        return json({ client_id: "c9", onboarding: session({ status: "CONFIRMED" }) });
      }
      return json(session());
    }) as any;
    mount("/clients/new?id=ob1", <Onboarding />);
    fireEvent.change(await screen.findByLabelText("Business phone"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove 78664" }));
    fireEvent.change(screen.getByLabelText("Add to Service areas (cities and ZIP codes)"), { target: { value: "Round Rock, TX" } });
    fireEvent.click(within(screen.getByLabelText("Add to Service areas (cities and ZIP codes)").parentElement!).getByRole("button", { name: "Add" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm profile and create client" }));
    expect(await screen.findByText("Enter a valid phone")).toBeInTheDocument();
    expect(posts[0][0]).toBe("/api/v1/onboarding/ob1/confirm");
    expect(posts[0][1].fields).toEqual({ phone: "bad", service_areas: ["Austin, TX", "Round Rock, TX"] });
    expect(posts[0][1].targeting_mode).toBe("AREAS");
    fireEvent.change(screen.getByLabelText("Business phone"), { target: { value: "(555) 777-1299" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm profile and create client" }));
    expect(await screen.findByText("client page")).toBeInTheDocument();
  });
});

describe("Website review accuracy", () => {
  it("shows machine confidence, conflicts, grouped services and what was excluded (not proposed)", async () => {
    const intel = { conflicts: [{ field: "years_in_business", message: "The website states different founding years: “since 2008”; “over 10 years”", values: [2008, 2016] }],
      geography: [{ key: "city:new york:NY", label: "New York, NY", type: "city", role: "business_location" }, { key: "country:us", label: "United States", type: "country", role: "nationwide_claim" },
        { key: "city:miami:FL", label: "Miami, FL", type: "city", role: "case_study" }],
      rejected_services: [{ label: "Request a Proposal", reason: "a call to action" }, { label: "(212) 555-0142", reason: "a phone number" }],
      claims: [{ text: "Achieved 8x ROAS for an e-commerce client", kind: "case_study_metric", verification: "unverified_claim" }],
      forms: [{ purpose: "newsletter", confidence: 0.85, page: "https://x/", fields: ["email"] }] };
    const sess = session({ research: { notes: [], intelligence: intel } });
    sess.fields.name = { ...sess.fields.name, confidence: 0.95, method: "schema_organization", conflicts: ["Napollo Software Design"] };
    sess.fields.services.items = [{ value: "Search Engine Optimization", status: "needs_verification", source: "Website navigation menu", group: "Digital Marketing" }];
    globalThis.fetch = vi.fn(async () => json(sess)) as any;
    mount("/clients/new?id=ob1", <Onboarding />);
    expect(await screen.findByText("Machine confidence 95% · schema organization")).toBeInTheDocument();
    expect(screen.getByText("Also found: Napollo Software Design")).toBeInTheDocument();
    expect(screen.getByText("Digital Marketing")).toBeInTheDocument();
    expect(screen.getByText(/different founding years/)).toBeInTheDocument();
    expect(screen.getByText(/Other places mentioned \(2\)/)).toBeInTheDocument();
    expect(screen.getByText("United States · country · nationwide claim")).toBeInTheDocument();
    expect(screen.getByText("Request a Proposal — a call to action")).toBeInTheDocument();
    expect(screen.getByText("case study metric")).toBeInTheDocument();
  });
});

describe("Campaign task form: target locations from the verified profile", () => {
  it("prefills the profile's cities and ZIP codes as editable selections and sends the selection", async () => {
    const posts: any[] = [];
    const client = { id: "k1", name: "Lakeview", businesses: [{ id: "b1", name: "Lakeview", services: [{ id: "s1", name: "Roof Repair", is_excluded: false }],
      default_radius_miles: 20, service_areas: ["Austin, TX", "78664"], targeting_mode: "AREAS" }] };
    globalThis.fetch = vi.fn(async (u: any, init?: any) => {
      const url = String(u);
      if (init?.method === "POST") { posts.push([url, JSON.parse(init.body)]); return json({ id: "t1" }); }
      if (url.endsWith("/clients")) return json([client]);
      return json({ campaigns: [] });
    }) as any;
    mount("/tasks/new?client=k1", <TaskForm />, "/tasks/new");
    const austin = await screen.findByRole("checkbox", { name: "Austin, TX" });
    expect(austin).toBeChecked();
    expect(screen.queryByText("Radius (miles)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "78664" }));
    fireEvent.change(screen.getByLabelText("Add a location"), { target: { value: "Cedar Park, TX" } });
    fireEvent.click(screen.getByRole("button", { name: "Add location" }));
    const submit = screen.getAllByRole("button").find((b) => /create|run|start/i.test(b.textContent ?? "") && !/check/i.test(b.textContent ?? ""));
    fireEvent.click(submit!);
    await waitFor(() => expect(posts.some(([u]) => u === "/api/v1/tasks")).toBe(true));
    const body = posts.find(([u]) => u === "/api/v1/tasks")![1];
    expect(body.fields.service_areas).toEqual(["Austin, TX", "Cedar Park, TX"]);
  });
});

describe("Business-model-aware review", () => {
  it("shows the business model as an inference, the store details and provenance, and never calls a registration form a lead form", async () => {
    const intel = {
      business_model: { model: "ecommerce", label: "E-commerce (physical products)", confidence: 0.8, primary_conversion: "purchase", evidence: "2 product(s) in Product structured data" },
      review_summary: [{ topic: "Business model", provenance: "inferred", text: "x" }, { topic: "Shipping regions", provenance: "website_states", text: "Ships to: United States" },
        { topic: "Forms", provenance: "website_states", text: "Account registration ×1. No form was submitted." }],
      products: [{ name: "Self-Cleaning Leash", url: "https://s.example/products/leash", price: 34.99, currency: "USD", description: "", evidence: "Product structured data", confidence: 0.9 }],
      collections: [{ name: "Leashes", url: "https://s.example/collections/leashes" }],
      commerce: { paths: { cart: { url: "https://s.example/cart" } }, policies: [{ kind: "shipping", url: "https://s.example/policies/shipping", label: "Shipping Policy", read: true, summary: "Ships in 2 days." }],
        shipping_regions: [{ region: "United States", excluded: false }] },
      forms: [{ page: "https://s.example/m/create-account", purpose: "registration", type_label: "Account registration", is_conversion: false, confidence: 0.9, fields: ["email", "password"] }],
    };
    const s = session({ research: { notes: [], intelligence: intel } });
    s.fields.name = { ...s.fields.name, provenance: "website_states" };
    s.fields.category = { ...s.fields.category, provenance: "inferred" };
    globalThis.fetch = vi.fn(async () => json(s)) as any;
    mount("/clients/new?id=ob1", <Onboarding />);
    expect(await screen.findByText("E-commerce (physical products)")).toBeInTheDocument();
    expect(screen.getByText(/Inference · 80%/)).toBeInTheDocument();
    expect(screen.getByText(/Primary conversion: purchase/)).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Products" })).getByText("$34.99")).toBeInTheDocument();
    expect(screen.getByText(/Store paths \(read only/)).toBeInTheDocument();
    expect(screen.getAllByText("Website states").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Inference").length).toBeGreaterThan(0);
    expect(screen.getByText(/Account registration · 90%/)).toBeInTheDocument();
  });
});
