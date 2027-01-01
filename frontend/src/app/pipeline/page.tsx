import { PipelineMonitor } from "@/components/PipelineMonitor";
import { SessionGuard } from "@/components/SessionGuard";
import { requireAccount } from "@/lib/session";

export default async function Page() {
  const account = await requireAccount(true);
  return <SessionGuard account={account}><PipelineMonitor email={account.email} /></SessionGuard>;
}
