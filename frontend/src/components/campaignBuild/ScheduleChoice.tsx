import { api } from "../../api/client";
import { useAuth } from "../../lib/auth";
import { useAction } from "../../lib/hooks";
import { Badge, Button, Card, ErrorBox, Notice } from "../ui";

/** The campaign's ad schedule as validation sees it. "All days and hours" is a valid, explicit choice (no schedule criteria in Google Ads);
 *  an AI's schedule note is advice and is never applied by itself. Choosing re-validates the stored plan into a new approval version. */
export function ScheduleChoice({ task }: { task: any }) {
  const { can } = useAuth();
  const s = task.ad_schedule;
  const choose = useAction((mode: string) => api.post(`/tasks/${task.id}/ad-schedule`, { mode }), [["task", task.id], ["tasks"]]);
  if (!s) return null;
  if (!s.blocking && s.mode) {
    return <p className="text-sm text-slate-600" aria-label="Ad schedule">Ad schedule: <b>{s.label}</b> <Badge tone="green">valid</Badge></p>;
  }
  return (
    <Card title="Ad schedule needed" >
      <div className="space-y-2 text-sm" aria-label="Ad schedule">
        <Notice tone="red">{s.message}</Notice>
        {s.ai_suggestion && <p className="text-slate-600">The AI suggested: “{s.ai_suggestion}” — a suggestion only; choose the schedule here.</p>}
        {can("tasks.run") && (
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={choose.isPending} onClick={() => choose.mutate("all_hours")}>{choose.isPending ? "Validating…" : "Run all days and hours"}</Button>
            {s.has_business_hours && <Button disabled={choose.isPending} onClick={() => choose.mutate("business_hours")}>Use business hours</Button>}
          </div>)}
        <p className="text-xs text-slate-500">The stored plan is validated again into a new approval version; nothing is drafted again or sent to Google Ads.</p>
        <ErrorBox error={choose.error} />
      </div>
    </Card>
  );
}
