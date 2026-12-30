import type { AssistantRole, ChatResponse } from "@/types/transit";

export interface Rate { numerator: number; denominator: number }
type Metric = "tool_use" | "grounding" | "unsupported" | "intervention" | "commuter" | "operator" | "precision" | "recall" | "f1";
type Claim = { text: string; evidence: string; supported: boolean };

export interface EvaluationCase {
  case: { id: string; prompt: string; role: AssistantRole; family: string; fixture: string; expected: string; actions?: unknown[] };
  status: string;
  reason?: string;
  http_status?: number;
  body?: ChatResponse;
  score?: { tool_pass: boolean; selection_pass: boolean; arguments_pass: boolean; tp: number; fp: number; fn: number };
  review?: { reason: string; claims: Claim[] };
  intervention_pass?: boolean;
  latency_ms?: number;
}

export interface EvaluationReport {
  schema_version: number;
  mode: "scripted" | "gemini";
  model: string;
  started_at: string;
  catalog_size: number;
  cases: EvaluationCase[];
  summary: {
    metrics: Partial<Record<Metric, Rate>>;
    counts: Record<string, number>;
    mean_latency_ms: number | null;
    timed_requests: number;
  };
}

export function parseReport(raw: string): EvaluationReport {
  const r: EvaluationReport = JSON.parse(raw);
  if (r?.schema_version !== 1 || !["scripted", "gemini"].includes(r.mode) || !Array.isArray(r.cases)
    || typeof r.model !== "string" || typeof r.started_at !== "string" || !Number.isInteger(r.catalog_size)
    || !r.summary?.counts || !r.summary.metrics || !Object.values(r.summary.counts).every(Number.isInteger)
    || !Object.values(r.summary.metrics).every(rate => rate && Number.isInteger(rate.numerator) && Number.isInteger(rate.denominator))
    || !Number.isInteger(r.summary.timed_requests)
    || !(r.summary.mean_latency_ms === null || Number.isFinite(r.summary.mean_latency_ms))
    || !r.cases.every(row => row?.case && ["commuter", "operator"].includes(row.case.role)
      && [row.case.id, row.case.prompt, row.case.family, row.case.fixture, row.case.expected, row.status].every(value => typeof value === "string")
      && (!row.score || [row.score.tp, row.score.fp, row.score.fn].every(Number.isInteger))
      && (!row.review || (typeof row.review.reason === "string" && Array.isArray(row.review.claims)
        && row.review.claims.every(claim => claim && typeof claim.supported === "boolean")))
      && (!row.body || (typeof row.body.reply === "string" && Array.isArray(row.body.tool_traces)
        && row.body.tool_traces.every(trace => typeof trace?.tool === "string" && trace.args && typeof trace.args === "object")
        && (!row.body.events || (Array.isArray(row.body.events) && row.body.events.every(event =>
          typeof event?.node === "string" && Array.isArray(event.tools) && event.tools.every(name => typeof name === "string")))))))) {
    throw new Error("Choose a version 1 agent evaluation report.");
  }
  return r;
}

export function rateText(rate?: Rate) {
  return rate?.denominator ? `${(100 * rate.numerator / rate.denominator).toFixed(1)}%` : "N/A";
}

export function durationText(ms?: number | null) {
  if (ms == null || !Number.isFinite(ms)) return "N/A";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}

export function compareAgents(report: EvaluationReport) {
  return (["commuter", "operator"] as const).map(role => {
    const rows = report.cases.filter(row => row.case.role === role);
    const scores = rows.flatMap(row => row.score ? [row.score] : []);
    const claims = rows.flatMap(row => row.review?.claims ?? []);
    const successful = rows.filter(row => row.body && Number.isFinite(row.latency_ms));
    const finished = rows.filter(row => ["passed", "failed"].includes(row.status));
    const interventions = finished.filter(row => row.case.actions);
    const { tp, fp, fn } = scores.reduce((sum, score) => ({
      tp: sum.tp + score.tp, fp: sum.fp + score.fp, fn: sum.fn + score.fn,
    }), { tp: 0, fp: 0, fn: 0 });
    return {
      role,
      toolUse: { numerator: scores.filter(score => score.tool_pass).length, denominator: scores.length },
      precision: { numerator: tp, denominator: tp + fp },
      recall: { numerator: tp, denominator: tp + fn },
      f1: { numerator: 2 * tp, denominator: 2 * tp + fp + fn },
      grounding: { numerator: claims.filter(claim => claim.supported).length, denominator: claims.length },
      intervention: { numerator: interventions.filter(row => row.intervention_pass).length, denominator: interventions.length },
      success: report.summary.metrics[role] ?? { numerator: finished.filter(row => row.status === "passed").length, denominator: finished.length },
      meanLatency: successful.length ? successful.reduce((total, row) => total + row.latency_ms!, 0) / successful.length : null,
      timed: successful.length,
    };
  });
}
