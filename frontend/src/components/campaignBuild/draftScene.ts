/** What the drafting scene shows, derived ONLY from recorded backend events of the latest drafting run. Pure and unit-tested.
 *  A phase lights up only when an event for it exists; token counts appear only when the provider reported them. */
import type { ResearchEvent } from "../research/model";

export type PhaseState = "waiting" | "running" | "done" | "failed";
export type Phase = { key: string; label: string; state: PhaseState; detail?: string };
export type GroupNode = { name: string; keywords: number; negatives: number; ads: number; state: "planned" | "writing" | "written" };
export type DraftSceneModel = {
  started: boolean; finished: boolean;
  main: { provider?: string; model?: string; state: "idle" | "requesting" | "waiting" | "done" | "failed"; tokensIn: number; tokensOut: number; requests: number; waitSeconds?: number; text: string };
  phases: Phase[]; groups: GroupNode[];
};

const isDraft = (d: any) => String(d.purpose ?? "").startsWith("DRAFT");

export function draftScene(events: ResearchEvent[]): DraftSceneModel {
  let start = -1;
  for (let i = events.length - 1; i >= 0; i--) if (events[i].kind === "stage_started" && events[i].stage === "draft") { start = i; break; }
  const m: DraftSceneModel = {
    started: start >= 0, finished: false,
    main: { state: "idle", tokensIn: 0, tokensOut: 0, requests: 0, text: "Waiting for drafting to start" },
    phases: [
      { key: "prepare", label: "Request preparation", state: "waiting" },
      { key: "structure", label: "Campaign structure", state: "waiting" },
      { key: "groups", label: "Ad groups & keywords", state: "waiting" },
      { key: "copy", label: "Ad copy", state: "waiting" },
      { key: "validate", label: "Draft validation", state: "waiting" },
    ],
    groups: [],
  };
  if (start < 0) return m;
  const ph = (k: string) => m.phases.find((p) => p.key === k)!;
  ph("prepare").state = "running";
  let staged = false;
  for (const e of events.slice(start)) {
    const d = e.data ?? {};
    if (e.kind === "stage_completed" && e.stage === "draft") { m.finished = true; }
    if (e.kind === "stage_failed" && e.stage === "draft") { m.finished = true; m.main.state = "failed"; }
    if (e.kind === "note" && e.stage === "draft" && Array.isArray(d.ad_groups)) {  // staged: the plan is fixed, contents follow
      staged = true;
      ph("structure").state = "done";
      m.groups = d.ad_groups.map((name: string) => ({ name, keywords: 0, negatives: 0, ads: 0, state: "planned" as const }));
      ph("groups").state = "running";
    }
    if (e.kind === "plan_stored") {
      m.groups = (d.ad_groups ?? []).map((g: any) => ({ name: g.name, keywords: g.keywords ?? 0, negatives: g.negatives ?? 0, ads: g.ads ?? 0, state: "written" as const }));
      for (const k of ["structure", "groups", "copy"]) ph(k).state = "done";
      ph("groups").detail = `${m.groups.length} ad group(s) · ${m.groups.reduce((a, g) => a + g.keywords, 0)} keywords`;
      ph("copy").detail = `${m.groups.reduce((a, g) => a + g.ads, 0)} ad(s)`;
    }
    if (e.stage === "validate" && e.kind === "stage_started") ph("validate").state = "running";
    if (e.stage === "validate" && e.kind === "stage_completed") ph("validate").state = "done";
    if (e.stage === "validate" && e.kind === "stage_failed") ph("validate").state = "failed";
    if (!["ai_request", "ai_result", "ai_failed", "ai_waiting"].includes(e.kind)) continue;
    if (!isDraft(d)) continue;
    const sub = String(d.step ?? d.stage ?? "");
    m.main.provider = d.provider ?? m.main.provider; m.main.model = d.model ?? m.main.model;
    if (e.kind === "ai_request") {
      m.main.requests += 1; m.main.state = "requesting"; m.main.text = e.title; m.main.waitSeconds = undefined;
      ph("prepare").state = "done";
      if (sub.startsWith("ad group")) {
        staged = true; ph("groups").state = "running"; ph("copy").state = "running";
        const nums = (sub.match(/\d+/g) ?? []).map(Number);
        const [a, b] = [nums[0] ?? 1, nums[1] ?? nums[0] ?? 1];
        m.groups.forEach((g, i) => { if (i + 1 >= a && i + 1 <= b && g.state === "planned") g.state = "writing"; });
      } else if (ph("structure").state !== "done") ph("structure").state = "running";
    }
    if (e.kind === "ai_waiting") { m.main.state = "waiting"; m.main.text = e.title; m.main.waitSeconds = d.seconds; }
    if (e.kind === "ai_result") {
      m.main.tokensIn += d.usage_in ?? 0; m.main.tokensOut += d.usage_out ?? 0; m.main.state = "done"; m.main.text = e.title;
      if (sub === "campaign plan") ph("structure").state = "done";
      if (sub.startsWith("ad group")) m.groups.forEach((g) => { if (g.state === "writing") g.state = "written"; });
      if (!staged && !sub) for (const k of ["structure", "groups", "copy"]) if (ph(k).state !== "done") ph(k).state = "done";
    }
    if (e.kind === "ai_failed" && e.level === "error") {
      m.main.state = "failed"; m.main.text = d.reason ?? e.title;
      for (const k of ["structure", "groups", "copy"]) if (ph(k).state === "running") ph(k).state = "failed";
    }
  }
  return m;
}
