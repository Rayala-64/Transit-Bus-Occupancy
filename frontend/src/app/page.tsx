import { Dashboard } from "@/components/Dashboard";
import { SessionGuard } from "@/components/SessionGuard";
import { requireAccount } from "@/lib/session";

export default async function Page() {
  const account = await requireAccount();
  return (
    <SessionGuard account={account}>
      <Dashboard key={account.email} email={account.email} view={account.role} />
    </SessionGuard>
  );
}
