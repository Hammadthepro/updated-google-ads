import { useState } from "react";
import { api } from "../api/client";
import { useAction } from "../lib/hooks";
import { Button, ErrorBox, Input, Notice } from "./ui";

export type CurrencyReviewData = { from: string; to: string; amount: number; proposed: number | null; rate: number | null; as_of: string | null; source: string | null;
  /** "task": the task's own figure (confirmed on the task); "business" or absent: the client's budget (confirmed on the business). */
  kind?: "task" | "business"; field?: "monthly_budget" | "max_cpc"; business_id?: string };

const num = (v: number, max = 2) => v.toLocaleString("en-US", { maximumFractionDigits: max });
const day = (s: string | null) => { const d = s ? new Date(s) : null; return d && !isNaN(d.getTime()) ? d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : null; };

/** Shown while a client's budget is still in the old currency: the team confirms or edits the converted amount. */
export function CurrencyReview({ review, businessId, taskId, invalidate = [] }: { review: CurrencyReviewData; businessId?: string | null; taskId?: string | null; invalidate?: string[][] }) {
  const [value, setValue] = useState<string>(review.proposed != null ? String(review.proposed) : "");
  const onTask = review.kind === "task";
  const target = onTask ? (taskId ? `/tasks/${taskId}/budget-currency` : null)
    : ((review.business_id ?? businessId) ? `/businesses/${review.business_id ?? businessId}/budget-currency` : null);
  const what = review.field === "max_cpc" ? "maximum CPC" : "budget";
  const confirm = useAction((monthly_budget: number) => api.post(target!, { monthly_budget }),
    [["clients"], ["client"], ["businesses"], ["business"], ["tasks"], ["task"], ...invalidate]);
  const { from, to } = review;
  const rated = review.proposed != null && review.rate != null;
  const asOf = day(review.as_of);
  const amount = Number(value);
  const valid = value.trim() !== "" && Number.isFinite(amount) && amount > 0;
  return (
    <Notice tone="amber">
      <div className="space-y-3" data-testid="currency-review">
        <p className="text-sm">
          {onTask ? <>This task's Google Ads account uses {to}. The task's {what} is {from} {num(review.amount)}.{" "}</>
            : <>This client's Google Ads account uses {to}. The budget is {from} {num(review.amount)}.{" "}</>}
          {rated
            ? <>At today's rate (1 {from} = {num(review.rate!)} {to}{review.source ? `, ${review.source}` : ""}{asOf ? `, ${asOf}` : ""}) that is about {to} {num(review.proposed!, 0)}. Confirm or edit:</>
            : <>Today's exchange rate isn't available. Enter the {what} in {to}:</>}
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <div className="w-48"><Input type="number" min={0} aria-label={review.field === "max_cpc" ? `Maximum CPC (${to})` : `Monthly budget (${to})`} value={value} onChange={(e) => setValue(e.target.value)} /></div>
          <Button variant="primary" disabled={!valid || !target || confirm.isPending} onClick={() => confirm.mutate(amount)}>
            {confirm.isPending ? "Saving…" : `Confirm ${what} in ${to}`}</Button>
        </div>
        <ErrorBox error={confirm.error} />
      </div>
    </Notice>
  );
}
