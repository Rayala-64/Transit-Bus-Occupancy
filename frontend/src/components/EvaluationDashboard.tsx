"use client";

import Link from "next/link";
import { useState } from "react";
import { EvaluationMetrics } from "./EvaluationMetrics";
import { AccountControls } from "./AccountControls";
import { ExecutionTimeline } from "./ExecutionTimeline";
import { durationText, parseReport, type EvaluationCase, type EvaluationReport } from "@/lib/evaluation";

function CaseEvidence({ row }: { row: EvaluationCase }) {
  return <article className="min-w-0 rounded-xl border border-line bg-surface p-4 sm:p-5">
    <p className="text-xs font-medium uppercase tracking-wide text-muted">{row.case.id} · {row.case.family} · {row.case.role}</p>
    <h3 className="mt-1 text-lg font-semibold">{row.case.prompt}</h3>
    <div className="my-4 grid gap-3 sm:grid-cols-2">
      <section className="rounded-lg border border-line bg-bg/70 p-3">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-muted">Expected outcome</h4>
        <p className="mt-1 text-sm">{row.case.expected}</p>
      </section>
      <section className="rounded-lg border border-line bg-bg/70 p-3">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-muted">Observed outcome</h4>
        <p className="mt-1 break-words text-sm">{row.body?.reply ?? row.reason ?? row.status}</p>
      </section>
    </div>
    <p className="mb-3 text-xs text-muted">Fixture · {row.case.fixture} <span className="ml-2 capitalize">{row.status}</span></p>
    {row.body ? <ExecutionTimeline key={row.case.id} response={row.body} requestLatency={row.latency_ms} reviewedClaims={row.review?.claims} expanded />
      : row.latency_ms != null && <p className="text-sm text-muted">Request duration · {durationText(row.latency_ms)}</p>}
    {row.score && <p className="mt-3 text-sm">
      Tool selection · {row.score.selection_pass ? "Pass" : "Fail"} <span className="ml-3">Arguments · {row.score.arguments_pass ? "Pass" : "Fail"}</span>
    </p>}
    {row.review && <p className="mt-2 text-sm"><strong>Verdict</strong> · {row.review.reason}</p>}
    {row.score && <details className="mt-3 text-sm">
      <summary className="cursor-pointer text-accent">Scoring evidence</summary>
      <pre className="mt-2 max-h-72 overflow-auto rounded bg-bg p-3 text-xs">{JSON.stringify({ checks: row.score, review: row.review, accepted_actions: row.case.actions }, null, 2)}</pre>
    </details>}
  </article>;
}

export function EvaluationDashboard({ initialReport, email }: { initialReport: EvaluationReport | null; email?: string }) {
  const [report, setReport] = useState(initialReport);
  const [error, setError] = useState("");
  const [role, setRole] = useState("");
  const [status, setStatus] = useState("");
  const [family, setFamily] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const rows = report?.cases.filter(row => (!role || row.case.role === role) && (!status || row.status === status) && (!family || row.case.family === family)) ?? [];
  const selected = rows.find(row => row.case.id === selectedId) ?? rows[0];
  const limited = report?.cases.filter(row => row.http_status === 429).length ?? 0;

  return <main className="mx-auto max-w-[1500px] space-y-5 px-4 py-5 sm:px-8 sm:py-8">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <Link href="/" className="text-sm text-accent hover:underline">← Fleet dashboard</Link>
      <AccountControls email={email} />
    </div>
    <header className="flex flex-wrap items-end justify-between gap-4 rounded-xl border border-line bg-surface/90 p-5 sm:p-6">
      <div className="min-w-0">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">Agent evaluation</h1>
        {report && <p className="mt-2 break-words text-sm text-muted">
          {report.mode === "scripted" ? "Scripted workflow check" : "Gemini evaluation"} · {report.model} · {report.cases.length} of {report.catalog_size} cases recorded
        </p>}
        {report && <p className="mt-1 text-xs text-muted">
          <time dateTime={report.started_at}>{report.started_at.slice(0, 10)}</time>
          {" · "}{Object.entries(report.summary.counts).map(([name, count]) => `${count} ${name}`).join(" · ")}
        </p>}
      </div>
      <label className="max-w-full text-sm font-medium">Open an evaluation report
        <input className="mt-1 block max-w-full text-xs text-muted file:mr-2 file:rounded-md file:border file:border-line file:bg-accent-soft file:px-3 file:py-2 file:text-ink"
          type="file" accept=".json,application/json" onChange={async event => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            if (!file) return;
            try {
              setReport(parseReport(await file.text()));
              setError(""); setRole(""); setFamily(""); setStatus(""); setSelectedId("");
            } catch {
              setError("This file could not be read as an agent evaluation report.");
            }
          }} />
      </label>
    </header>
    {error && <p role="alert" className="rounded-lg border border-line bg-warn-soft p-3">{error}</p>}
    {!report ? <p className="rounded-xl border border-line bg-surface p-5 text-muted">Load a JSON export to see evaluation results and execution evidence.</p> : <>
      {limited > 0 && <p className="rounded-lg border border-amber-500/30 bg-warn-soft/60 px-4 py-2 text-sm text-amber-100">
        {limited} {limited === 1 ? "request" : "requests"} reached a rate or quota limit (HTTP 429). Rate limits count toward task outcomes.
      </p>}
      <EvaluationMetrics report={report} />
      <section className="space-y-3" aria-label="Case evidence">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 className="text-xl font-semibold">Case evidence</h2>
          <div className="flex flex-wrap gap-2">{([
            ["Role", role, setRole, report.cases.map(row => row.case.role)],
            ["Family", family, setFamily, report.cases.map(row => row.case.family)],
            ["Outcome", status, setStatus, report.cases.map(row => row.status)],
          ] as const).map(([label, value, set, options]) => <label key={label} className="text-xs text-muted">{label}
            <select value={value} onChange={event => set(event.target.value)} className="ml-1 rounded border border-line bg-surface p-1.5 text-ink">
              <option value="">All</option>{[...new Set(options)].map(option => <option key={option}>{option}</option>)}
            </select>
          </label>)}</div>
        </div>
        {selected ? <div className="grid min-w-0 gap-3 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <label className="block text-sm lg:hidden">Select a case
            <select className="mt-1 block w-full rounded border border-line bg-surface p-2" value={selected.case.id} onChange={event => setSelectedId(event.target.value)}>
              {rows.map(row => <option key={row.case.id} value={row.case.id}>{row.case.id} · {row.case.prompt}</option>)}
            </select>
          </label>
          <nav aria-label="Evaluation cases" className="hidden max-h-[570px] space-y-1 overflow-auto rounded-xl border border-line bg-surface p-2 lg:block">
            {rows.map(row => <button key={row.case.id} type="button" aria-current={row === selected || undefined} onClick={() => setSelectedId(row.case.id)}
              className={`w-full rounded-md px-3 py-2 text-left text-sm ${row === selected ? "bg-accent-soft" : "hover:bg-bg"}`}>
              <span className="block text-xs font-medium text-muted">{row.case.id} · <span className="capitalize">{row.status}</span></span>
              {row.case.prompt}
            </button>)}
          </nav>
          <CaseEvidence key={selected.case.id} row={selected} />
        </div> : <p className="text-sm text-muted">No matching cases.</p>}
      </section>
    </>}
  </main>;
}
