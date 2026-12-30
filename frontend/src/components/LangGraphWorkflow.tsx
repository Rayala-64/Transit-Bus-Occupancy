import { Fragment } from "react";
import type { ExecutionEvent } from "@/types/transit";

export const nodeLabels: Record<string, string> = {
  coordinator: "Coordinator",
  commuter_agent: "Commuter Agent",
  operator_agent: "Operator Agent",
  commuter_tools: "Commuter ToolNode",
  operator_tools: "Operator ToolNode",
  finish: "Grounding & finish",
  await_approval: "Human approval (HITL)",
  execute_fleet_action: "Record decision",
  approval_pending: "Approval requested",
  approval_resumed: "Execution resumed",
};

const paths = [
  ["coordinator", "commuter_agent", "finish"],
  ["commuter_agent", "commuter_tools"],
  ["coordinator", "operator_agent", "finish"],
  ["operator_agent", "operator_tools"],
  ["operator_tools", "await_approval", "execute_fleet_action", "finish"],
];

export function graphNode(event: ExecutionEvent) {
  return ["approval_pending", "approval_resumed"].includes(event.node) ? "await_approval" : event.node;
}

interface Props {
  events: ExecutionEvent[];
  selected: string | null;
  onSelect: (node: string | null) => void;
}

export function LangGraphWorkflow({ events, selected, onSelect }: Props) {
  const nodes = events.map(graphNode);
  const visited = new Set(nodes);
  const edges = new Set(nodes.slice(1).map((node, index) => `${nodes[index]}:${node}`));

  function edge(from: string, to: string, direction: string) {
    const executed = edges.has(`${from}:${to}`);
    return <span role="img" aria-label={`${nodeLabels[from]} to ${nodeLabels[to]}, ${executed ? "executed" : "not executed"}`}
      className={executed ? "text-cyan-300" : "text-muted/40"}>{direction}</span>;
  }

  return <section aria-label="LangGraph workflow" className="min-w-0 space-y-3">
    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
      <h3 className="font-semibold">LangGraph workflow</h3>
      <span className="text-xs text-muted"><span aria-hidden="true" className="mr-1 text-cyan-300">●</span> Executed path</span>
    </div>
    <div className="space-y-2 rounded-xl border border-line bg-bg/80 p-3">
      {paths.map(path => <div className="flex flex-wrap items-center gap-1.5 text-xs sm:gap-2" key={path.join(":")}>
        {path.map((node, index) => <Fragment key={node}>
          {index > 0 && <span className="flex gap-0.5">
            {edge(path[index - 1], node, "→")}
            {path.length === 2 && edge(node, path[index - 1], "←")}
          </span>}
          <button type="button" aria-pressed={selected === node} title={visited.has(node) ? "Executed" : "Not executed"}
            onClick={() => onSelect(selected === node ? null : node)}
            className={`rounded-md border px-2 py-1.5 text-left font-medium ${visited.has(node) ? "border-cyan-300/50 bg-cyan-300/10 text-cyan-100" : "border-line text-muted"} ${selected === node ? "ring-2 ring-accent" : ""}`}>
            {nodeLabels[node]}
          </button>
        </Fragment>)}
      </div>)}
    </div>
  </section>;
}
