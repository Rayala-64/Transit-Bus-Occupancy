"use client";

import { useEffect, useState, type ReactNode } from "react";
import type { AssistantRole } from "@/types/transit";

type Identity = { email: string; role: AssistantRole };

// Tabs share a cookie, but an already rendered dashboard can still show the previous account.
// Send only an invalidation signal. Always ask the server which account is now active.
export function SessionGuard({ account, children }: { account?: Identity; children: ReactNode }) {
  const [status, setStatus] = useState<"ready" | "leaving" | "unavailable">("ready");
  useEffect(() => {
    const channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("pulse-account") : null;
    channel?.postMessage("check");
    if (!account) return () => channel?.close();

    let request: AbortController | undefined;
    async function check() {
      request?.abort();
      const controller = new AbortController();
      request = controller;
      try {
        const response = await fetch("/api/session", { cache: "no-store", signal: controller.signal });
        if (!response.ok && response.status !== 401) throw Error("Unable to verify account");
        const current: Identity | null = response.ok ? await response.json() : null;
        if (controller.signal.aborted) return;
        if (current?.email !== account?.email || current?.role !== account?.role) {
          setStatus("leaving");
          // A full navigation also clears cached pages, open drawers and live subscriptions.
          window.location.replace(current ? "/" : "/login");
        } else {
          setStatus("ready");
        }
      } catch {
        if (!controller.signal.aborted) setStatus("unavailable");
      }
    }
    function onVisible() {
      if (document.visibilityState === "visible") void check();
    }
    if (channel) channel.onmessage = check;
    window.addEventListener("pageshow", check);
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", onVisible);
    const timer = window.setInterval(onVisible, 30_000);
    void check();
    return () => {
      request?.abort();
      channel?.close();
      window.clearInterval(timer);
      window.removeEventListener("pageshow", check);
      window.removeEventListener("focus", check);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [account]);
  if (status === "unavailable") {
    return <p role="alert" className="p-4">Unable to verify your session. <button className="underline" onClick={() => window.location.reload()}>Retry</button></p>;
  }
  return status === "leaving" ? <p role="status" className="p-4 text-muted">Updating your session…</p> : children;
}
