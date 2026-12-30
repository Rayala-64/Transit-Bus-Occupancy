import { compareAgents, durationText, rateText, type EvaluationReport, type Rate } from "@/lib/evaluation";

function Ratio({ rate }: { rate?: Rate }) {
  return <><span className="font-semibold tabular-nums">{rateText(rate)}</span>
    <span className="ml-1.5 text-xs text-muted">{rate?.denominator ? `${rate.numerator}/${rate.denominator}` : "0 assessed"}</span></>;
}

export function EvaluationMetrics({ report }: { report: EvaluationReport }) {
  const { metrics, mean_latency_ms: latency, timed_requests: timedRequests } = report.summary;
  const taskRates = [metrics.commuter, metrics.operator].filter(rate => rate !== undefined);
  const success = {
    numerator: taskRates.reduce((sum, rate) => sum + rate.numerator, 0),
    denominator: taskRates.reduce((sum, rate) => sum + rate.denominator, 0),
  };
  const cards = [
    { title: "Tool-use accuracy", value: metrics.tool_use, note: "Correct tools and arguments" },
    { title: "Numerical grounding accuracy", value: metrics.grounding, note: `Unsupported claims · ${rateText(metrics.unsupported)}` },
    { title: "Fleet intervention accuracy", value: metrics.intervention, note: "Correct decisions across attempted cases" },
    { title: "Task success", value: success, note: "Completed tasks across both agents" },
  ];

  return <div className="space-y-5">
    <section aria-label="Run metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {cards.map(({ title, value, note }) => <article key={title} className="rounded-xl border border-line bg-surface p-4">
        <h2 className="text-sm font-medium text-muted">{title}</h2>
        <p className="mt-2 text-2xl"><Ratio rate={value} /></p>
        <p className="mt-1 text-xs text-muted">{note}</p>
      </article>)}
    </section>
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,2.5fr)]">
      <section className="rounded-xl border border-line bg-surface p-4">
        <h2 className="font-semibold">Tool selection</h2>
        <dl className="mt-3 grid grid-cols-3 gap-2 text-sm">
          {([["Precision", "precision"], ["Recall", "recall"], ["F1 score", "f1"]] as const).map(([label, key]) => <div key={key}>
            <dt className="text-xs text-muted">{label}</dt><dd className="mt-1"><Ratio rate={metrics[key]} /></dd>
          </div>)}
        </dl>
        <div className="mt-4 border-t border-line pt-3">
          <h2 className="text-sm font-medium text-muted">Average response latency</h2>
          <p className="mt-1 text-xl font-semibold tabular-nums">{durationText(latency)}</p>
          <p className="text-xs text-muted">{timedRequests} timed successful requests</p>
        </div>
      </section>
      <section className="min-w-0 rounded-xl border border-line bg-surface p-4">
        <h2 className="font-semibold">Agent performance comparison</h2>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[29rem] border-collapse text-left text-sm">
            <thead className="text-xs text-muted"><tr>
              {["Agent", "Task success", "Tool accuracy", "Precision", "Recall", "F1", "Grounding", "Intervention", "Avg. latency"].map(label =>
                <th key={label} scope="col" className="px-2 py-2 font-medium">{label}</th>)}
            </tr></thead>
            <tbody>{compareAgents(report).map(agent => <tr key={agent.role} className="border-t border-line">
              <th scope="row" className="px-2 py-2 capitalize">{agent.role}</th>
              <td className="px-2 py-2"><Ratio rate={agent.success} /></td>
              {[agent.toolUse, agent.precision, agent.recall, agent.f1, agent.grounding, agent.intervention].map((rate, index) =>
                <td key={index} className="px-2 py-2" title={`${rate.numerator}/${rate.denominator} assessed`}>{rateText(rate)}</td>)}
              <td className="px-2 py-2 tabular-nums" title={`${agent.timed} timed requests`}>{durationText(agent.meanLatency)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </section>
    </div>
  </div>;
}
