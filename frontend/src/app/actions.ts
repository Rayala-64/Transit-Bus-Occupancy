"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { accounts, authenticate, endSession, SESSION_SECONDS } from "@/lib/accounts";
import { SESSION } from "@/lib/session";

export async function signIn(data: FormData) {
  const mode = String(data.get("mode"));
  const requestedRole = data.get("role");
  if (mode === "signup" && requestedRole !== null && requestedRole !== "commuter") {
    return { error: "Only Commuter accounts can be created here." };
  }
  const role = mode === "signup" ? "commuter" : requestedRole;
  if (role !== "commuter" && role !== "operator") return { error: "Choose Commuter or Operator." };
  const password = String(data.get("password") ?? "");
  if (mode === "signup" && password !== data.get("confirm")) return { error: "The passwords don’t match." };
  const jar = await cookies();
  try {
    const db = accounts();
    const result = await authenticate(db, mode, String(data.get("email") ?? ""), password, role);
    if ("error" in result || "created" in result) return result;
    const previous = jar.get(SESSION)?.value;
    if (previous) endSession(db, previous);
    const options = {
      httpOnly: true, sameSite: "lax" as const, path: "/", maxAge: SESSION_SECONDS,
      secure: process.env.NODE_ENV === "production",
    };
    jar.set(SESSION, result.token, options);
  } catch {
    return { error: "Account storage is unavailable. Please try again." };
  }
  redirect("/");
}

export async function logout() {
  const jar = await cookies();
  const token = jar.get(SESSION)?.value;
  if (token) endSession(accounts(), token);
  jar.delete(SESSION);
  redirect("/login");
}
