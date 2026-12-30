import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { EvaluationDashboard } from "@/components/EvaluationDashboard";
import { parseReport, type EvaluationReport } from "@/lib/evaluation";

export const dynamic = "force-dynamic";

export default async function EvaluationPage() {
  let report: EvaluationReport | null = null;
  try {
    const reportPath = resolve(process.cwd(), "..", "agent-evaluation-gemini.json");
    report = parseReport(await readFile(reportPath, "utf8"));
  } catch {
    // The dashboard also accepts report exports when no saved run is available.
  }
  return <EvaluationDashboard initialReport={report} />;
}
