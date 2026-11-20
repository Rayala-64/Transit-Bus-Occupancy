import { ACTION_LABEL } from "@/lib/agent";
import type { ApproveResponse, PendingAction } from "@/types/transit";

/** A proposed action waiting for a person. Nothing happens until Approve or Reject is clicked. */
export function ApprovalCard({
  action, decision, error, deciding, onDecide,
}: {
  action: PendingAction;
  decision: ApproveResponse | null;
  error: string | null;
  deciding: boolean;
  onDecide: (decision: "approve" | "reject") => void;
}) {
  const details: [string, string][] = [
    ["Action", ACTION_LABEL[action.action_type]],
    ["Route", action.route_name],
    ...(action.target_vehicle_id ? [["Bus", action.target_vehicle_id] as [string, string]] : []),
    ...(action.target_stop_name ? [["Stop", action.target_stop_name] as [string, string]] : []),
    ["Reason", action.rationale],
  ];
  const approved = decision?.decision === "APPROVED";

  return (
    <section className="mt-2 rounded-md border-2 border-accent bg-surface p-3" aria-label="Action waiting for approval">
      <h3 className="mb-2 text-sm font-semibold">{decision ? (approved ? "Action approved" : "Action rejected") : "Approval needed"}</h3>
      <dl className="space-y-1 text-sm">
        {details.map(([label, value]) => (
          <div key={label} className="grid grid-cols-[4.5rem_1fr] gap-2">
            <dt className="text-muted">{label}</dt>
            <dd className="font-medium">{value}</dd>
          </div>
        ))}
      </dl>

      {decision ? (
        <p className="mt-2 text-sm">{decision.reply}</p>
      ) : (
        <>
          <p className="mt-2 text-xs text-muted">The assistant only proposes. Nothing is changed until you decide.</p>
          {error && <p className="mt-2 rounded bg-[#fef3c7] p-2 text-sm" role="alert">{error}</p>}
          <div className="mt-2 flex gap-2">
            <button disabled={deciding} onClick={() => onDecide("approve")} className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">
              {deciding ? "Working…" : "Approve"}
            </button>
            <button disabled={deciding} onClick={() => onDecide("reject")} className="rounded-md border border-line px-3 py-1.5 text-sm font-medium hover:bg-bg disabled:opacity-50">
              Reject
            </button>
          </div>
        </>
      )}
    </section>
  );
}
