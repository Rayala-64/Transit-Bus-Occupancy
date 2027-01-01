import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SessionGuard } from "./SessionGuard";

const operator = { email: "staff@example.test", role: "operator" } as const;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("removes a stale fleet panel when another tab logs in as a commuter", async () => {
  let notify: () => void;
  class Channel {
    set onmessage(callback: () => void) { notify = callback; }
    postMessage() {}
    close() {}
  }
  vi.stubGlobal("BroadcastChannel", Channel);
  const fetchSession = vi.fn().mockResolvedValueOnce(Response.json(operator))
    .mockResolvedValueOnce(Response.json({ email: "rider@example.test", role: "commuter" }));
  vi.stubGlobal("fetch", fetchSession);
  render(<SessionGuard account={operator}><p>Fleet dashboard</p></SessionGuard>);
  await waitFor(() => expect(fetchSession).toHaveBeenCalledTimes(1));
  expect(screen.getByText("Fleet dashboard")).toBeTruthy();
  notify!();
  expect(await screen.findByRole("status")).toBeTruthy();
  expect(screen.queryByText("Fleet dashboard")).toBeNull();
});

it("rechecks the session when returning to a tab and hides the dashboard on expiry", async () => {
  const fetchSession = vi.fn().mockResolvedValueOnce(Response.json(operator))
    .mockResolvedValueOnce(new Response(null, { status: 401 }));
  vi.stubGlobal("fetch", fetchSession);
  render(<SessionGuard account={operator}><p>Pipeline</p></SessionGuard>);
  fireEvent.focus(window);
  expect(await screen.findByRole("status")).toBeTruthy();
  expect(screen.queryByText("Pipeline")).toBeNull();
});

it("withholds the previous dashboard when verification fails and recovers on focus", async () => {
  const fetchSession = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(Response.json(operator));
  vi.stubGlobal("fetch", fetchSession);
  render(<SessionGuard account={operator}><p>Fleet dashboard</p></SessionGuard>);
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.queryByText("Fleet dashboard")).toBeNull();
  fireEvent.focus(window);
  expect(await screen.findByText("Fleet dashboard")).toBeTruthy();
});
