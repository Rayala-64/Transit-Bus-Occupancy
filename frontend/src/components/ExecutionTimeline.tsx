"use client";

import { useState } from "react";
import type { ApproveResponse, ChatResponse } from "@/types/transit";
import { durationText } from "@/lib/evaluation";
import { graphNode, LangGraphWorkflow, nodeLabels } from "./LangGraphWorkflow";
import { ToolObservation, ToolTrace } from "./ToolTrace";

interface Props {
  response: ChatResponse;
  decision?: ApproveResponse | null;
  requestLatency?: number;
  reviewedClaims?: { text: string; evidence: string; supported: boolean }[];
  expanded?: boolean;
}

export function ExecutionTimeline({ response, decision, requestLatency, reviewedClaims, expanded = false }: Props) {
  const [selected, setSelected] = useState<string | null>(null);
  const chatEvents = response.events ?? [];
  const decisionEvents = decision?.events ?? [];
  const events = [...chatEvents, ...decisionEvents];
  const traces = response.tool_traces;
  const unmatched = new Set(traces.keys());
  const steps = events.map((event, index) => {
    const observations = event.tools.flatMap(name => {
      const traceIndex = [...unmatched].find(i => traces[i].tool === name);
      if (traceIndex === undefined) return [];
      unmatched.delete(traceIndex);
      return [traces[traceIndex]];
    });
    return { event, index, observations };
  });
  const visible = selected ? steps.filter(step => graphNode(step.event) === selected) : steps;
  const pending = response.status === "PENDING_APPROVAL";
  const approval = decision ? `${decision.decision === "APPROVED" ? "Approved" : "Rejected"} · action #${decision.action_id}`
    : pending ? "Awaiting approval" : "No approval required";
  const flagged = response.ungrounded_numbers ?? [];
  const grounding = reviewedClaims
    ? reviewedClaims.length ? `${reviewedClaims.filter(claim => claim.supported).length}/${reviewedClaims.length} claims supported` : "No numerical claims reviewed"
    : pending ? "Runtime check skipped at approval"
    : !chatEvents.some(event => event.node === "finish") ? "No grounding step captured"
    : flagged.length ? `${flagged.length} flagged · ${flagged.join(", ")}` : "No numbers flagged by runtime";

  return <details open={expanded || undefined} className="my-2 rounded-xl border border-line bg-surface p-3 sm:p-4">
    <summary className="cursor-pointer font-semibold">Workflow & execution</summary>
    <dl className="my-4 grid grid-cols-2 gap-3 rounded-lg bg-bg/80 p-3 text-sm">
      <div><dt className="text-xs text-muted">Selected agent</dt><dd>{nodeLabels[response.delegated_to] ?? "Unavailable"}</dd></div>
      <div><dt className="text-xs text-muted">Chat execution</dt>
        <dd>{durationText(response.duration_ms ?? requestLatency)}{response.duration_ms == null && requestLatency != null && " (request)"}</dd>
        {decision?.duration_ms != null && <dd className="text-xs text-muted">{durationText(decision.duration_ms)} to process decision</dd>}
      </div>
      <div><dt className="text-xs text-muted">Grounding</dt><dd>{grounding}</dd></div>
      <div><dt className="text-xs text-muted">Approval</dt><dd>{approval}</dd></div>
    </dl>
    {events.length > 0 ? <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <LangGraphWorkflow events={events} selected={selected} onSelect={setSelected} />
      <section aria-label="Execution timeline" className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          <h3 className="font-semibold">Execution timeline</h3>
          {selected && <button type="button" className="text-xs text-accent underline" onClick={() => setSelected(null)}>Show all steps</button>}
        </div>
        {visible.length === 0 && <p className="text-sm text-muted">No recorded steps for {nodeLabels[selected ?? ""]}.</p>}
        <ol className="ml-2 space-y-3 border-l border-line pl-4">
          {visible.map(({ event, index, observations }) => <li key={index} className="relative space-y-2 text-sm">
            <span aria-hidden="true" className="absolute top-1.5 -left-[21px] size-2 rounded-full bg-cyan-300" />
            <div className="flex flex-wrap items-baseline justify-between gap-x-2">
              <p><span className="mr-2 text-xs tabular-nums text-muted">{index + 1}</span>{nodeLabels[event.node] ?? event.node}</p>
              {event.elapsed_ms != null && <span className="text-xs tabular-nums text-muted">
                +{durationText(event.elapsed_ms)} {index >= chatEvents.length ? "after resume" : "from start"}
              </span>}
            </div>
            {observations.map((trace, i) => <details key={i} className="rounded-md border border-line bg-bg p-2">
              <summary className="cursor-pointer break-all text-xs font-medium text-accent">{trace.tool}</summary>
              <div className="mt-2"><ToolObservation trace={trace} /></div>
            </details>)}
            {observations.length === 0 && event.tools.length > 0 && <p className="break-all text-xs text-muted">{event.tools.join(", ")}</p>}
          </li>)}
        </ol>
      </section>
    </div> : <p className="text-sm text-muted">This response has no recorded workflow steps.</p>}
    {unmatched.size > 0 && <ToolTrace traces={[...unmatched].map(index => traces[index])} />}
  </details>;
}
