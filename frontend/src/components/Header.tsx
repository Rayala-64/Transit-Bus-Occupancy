import Link from "next/link";

import type { LiveState } from "@/store/liveFleet";
import { StatusBar } from "./StatusBar";
import { AccountControls } from "./AccountControls";

export type View = "commuter" | "operator";

export function Header({ view, live, onOpenAssistant, email }: { view: View; live: LiveState; onOpenAssistant: () => void; email: string }) {
  return (
    <header className="flex min-h-15 shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-3 py-2">
      <div className="flex flex-wrap items-center gap-2 xl:gap-5">
        <h1 className="text-base font-semibold">Bus-Pulse</h1>
        <span className="rounded-md bg-accent-soft px-3 py-1.5 text-sm font-medium text-accent">
          {view === "operator" ? "Operator" : "Commuter"}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <StatusBar live={live} />
        {view === "operator" && (
          <>
            <Link href="/evaluation" className="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-bg">Evaluation</Link>
            <Link href="/pipeline" className="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-bg" title="Kafka topics, partitions, offsets, throughput and lag">
              Pipeline
            </Link>
          </>
        )}
        <button onClick={onOpenAssistant} className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-bg">
          AI assistant
        </button>
        <AccountControls email={email} />
      </div>
    </header>
  );
}
