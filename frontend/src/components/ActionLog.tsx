"use client";

import { ACTION_LABEL } from "@/lib/agent";
import { api } from "@/lib/api";
import { usePolling } from "@/lib/usePolling";
import { localTime } from "@/lib/localTime";

/** What operators decided on the assistant's proposals: the audit trail. */
export function ActionLog() {
  const log = usePolling(() => api.actions(8), 5000, "actions");
  const rows = log.data ?? [];
  return (
    <section className="rounded-lg border border-line bg-surface p-4" aria-label="Operator decisions">
      <h2 className="mb-2 text-base font-semibold">
        Operator decisions <span className="font-normal text-muted">({rows.length})</span>
      </h2>
      {rows.length === 0 ? (
        <p className="text-sm text-muted">{log.error ?? "No decision yet. Actions the assistant proposes appear here once you approve or reject them."}</p>
      ) : (
        <ul className="space-y-1.5 text-sm">
          {rows.map((row) => (
            <li key={row.action_id} className="flex items-start gap-2">
              <span className={`mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-xs font-medium ${row.status === "APPROVED" ? "bg-accent-soft text-accent" : "bg-bg text-muted"}`}>
                {row.status === "APPROVED" ? "Approved" : "Rejected"}
              </span>
              <span>
                {ACTION_LABEL[row.action_type]}
                <span className="text-muted">
                  {" "}
                  · {row.route_name ?? row.route_id}
                  {row.target_vehicle_id ? ` · ${row.target_vehicle_id}` : ""}
                  {row.target_stop_name ? ` · ${row.target_stop_name}` : ""}
                  {row.decided_at && <span title="Decision time (local)"> · {localTime(row.decided_at)}</span>}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
