import Link from "next/link";

import type { LiveState } from "@/store/liveFleet";
import { StatusBar } from "./StatusBar";

export type View = "commuter" | "operator";

const TABS: { id: View; label: string; hint: string }[] = [
  { id: "commuter", label: "Commuter", hint: "Plan a trip and see how full the buses are" },
  { id: "operator", label: "Operator", hint: "Watch the whole fleet, alerts and route loads" },
];

export function Header({ view, onView, live, onOpenAssistant }: { view: View; onView: (view: View) => void; live: LiveState; onOpenAssistant: () => void }) {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b border-line bg-surface px-4">
      <div className="flex items-center gap-6">
        <h1 className="text-base font-semibold">BMTC Bus Occupancy</h1>
        <nav className="flex gap-1" role="tablist" aria-label="Choose a view">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              role="tab"
              aria-selected={view === tab.id}
              title={tab.hint}
              onClick={() => onView(tab.id)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${view === tab.id ? "bg-accent text-white" : "text-muted hover:bg-bg"}`}
            >
              {tab.label}
            </button>
          ))}
        </nav>
      </div>
      <div className="flex items-center gap-4">
        <StatusBar live={live} />
        <Link href="/evaluation" className="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-bg">Evaluation</Link>
        <Link href="/pipeline" className="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-bg" title="Kafka topics, partitions, offsets, throughput and lag">
          Pipeline
        </Link>
        <button onClick={onOpenAssistant} className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-bg">
          AI assistant
        </button>
      </div>
    </header>
  );
}
