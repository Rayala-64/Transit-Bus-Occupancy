import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { accounts, sessionAccount } from "./accounts";

export const SESSION = "pulse-session";

export async function currentAccount() {
  const token = (await cookies()).get(SESSION)?.value;
  return token ? sessionAccount(accounts(), token) : undefined;
}

export async function requireAccount(operatorOnly = false) {
  const account = await currentAccount();
  if (!account) redirect("/login");
  if (operatorOnly && account.role !== "operator") redirect("/");
  return account;
}
