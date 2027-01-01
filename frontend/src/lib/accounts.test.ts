// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { authenticate, demoEmail, endSession, openAccounts, saveDemoAccount, sessionAccount } from "./accounts";

describe("Local dashboard accounts", () => {
  let db: ReturnType<typeof openAccounts>;
  const email = "rider@example.test";
  const password = "test-only passphrase";

  beforeEach(() => { db = openAccounts(":memory:"); });
  afterEach(() => db.close());

  it.each(["operator", "commuter"] as const)("updates the demo %s login and retires the old session", async role => {
    await saveDemoAccount(db, role, " Rider@EXAMPLE.test ", password);
    const first = await authenticate(db, "login", email, password, role);
    if (!("token" in first)) throw Error("Failed demo login");
    const renamed = "updated@example.test";
    await saveDemoAccount(db, role, renamed, "second password");
    expect(demoEmail(db, role)).toBe(renamed);
    expect(sessionAccount(db, first.token)).toBeUndefined();
    expect(await authenticate(db, "login", email, password, role)).toHaveProperty("error");
    expect(await authenticate(db, "login", renamed, password, role)).toHaveProperty("error");
    expect(await authenticate(db, "login", renamed, "second password", role)).toHaveProperty("token");
    await saveDemoAccount(db, role, renamed, "third password");
    expect(await authenticate(db, "login", renamed, "third password", role)).toHaveProperty("token");
    expect(db.prepare("SELECT COUNT(*) AS count FROM accounts").get()?.count).toBe(1);
  });

  it("never takes over another account or changes its role on a conflict", async () => {
    await authenticate(db, "signup", email, password, "commuter");
    const staff = "staff@example.test";
    await saveDemoAccount(db, "operator", staff, password);
    await expect(saveDemoAccount(db, "operator", email, "different password")).rejects.toThrow("already registered");
    await expect(saveDemoAccount(db, "commuter", staff, password)).rejects.toThrow("already registered");
    await expect(saveDemoAccount(db, "operator", staff, "short")).rejects.toThrow("password");
    expect(demoEmail(db, "operator")).toBe(staff);
    expect(demoEmail(db, "commuter")).toBeUndefined();
    expect(await authenticate(db, "login", email, password, "commuter")).toHaveProperty("token");
    expect(await authenticate(db, "login", staff, password, "operator")).toHaveProperty("token");
  });

  it.each(["commuter", "operator"] as const)("requires a separate login and checks the registered %s role", async role => {
    const other = role === "operator" ? "commuter" : "operator";
    expect(await authenticate(db, "signup", " Rider@EXAMPLE.test ", password, "commuter")).toEqual({ created: true });
    if (role === "operator") db.prepare("UPDATE accounts SET role = 'operator' WHERE email = ?").run(email);
    expect(await authenticate(db, "signup", email, "new password", other)).toHaveProperty("error");
    expect(await authenticate(db, "login", email, "new password", role)).toHaveProperty("error");
    expect(await authenticate(db, "login", email, password, other)).toHaveProperty("error");
    expect(db.prepare("SELECT COUNT(*) AS count FROM sessions").get()?.count).toBe(0);
    const first = await authenticate(db, "login", email, password, role);
    const second = await authenticate(db, "login", email, password, role);
    if (!("token" in first && "token" in second)) throw Error("Failed login");
    expect(sessionAccount(db, first.token)).toEqual({ email, role });
    expect(second.token).not.toBe(first.token);
    endSession(db, first.token);
    expect(sessionAccount(db, first.token)).toBeUndefined();
    expect(sessionAccount(db, second.token)).toEqual({ email, role });
    db.exec("UPDATE sessions SET expires = 0");
    expect(sessionAccount(db, second.token)).toBeUndefined();
  });

  it("rejects an operator role injected into public signup", async () => {
    expect(await authenticate(db, "signup", email, password, "operator")).toHaveProperty("error");
    expect(db.prepare("SELECT COUNT(*) AS count FROM accounts").get()?.count).toBe(0);
    expect(db.prepare("SELECT COUNT(*) AS count FROM sessions").get()?.count).toBe(0);
  });

  it("prevents legacy accounts from claiming operator on their first login", async () => {
    await authenticate(db, "signup", email, password, "commuter");
    db.exec("UPDATE accounts SET role = NULL");
    expect(await authenticate(db, "login", email, password, "operator")).toHaveProperty("error");
    expect(db.prepare("SELECT role FROM accounts").get()?.role).toBeNull();
    expect(await authenticate(db, "login", email, password, "commuter")).toHaveProperty("token");
    expect(await authenticate(db, "login", email, password, "operator")).toHaveProperty("error");
  });

  it("rejects invalid credentials and unsupported actions", async () => {
    expect(await authenticate(db, "signup", "no-email", password, "commuter")).toHaveProperty("error");
    expect(await authenticate(db, "signup", email, "short", "commuter")).toHaveProperty("error");
    expect(await authenticate(db, "other", email, password, "commuter")).toHaveProperty("error");
    expect(db.prepare("SELECT COUNT(*) AS count FROM accounts").get()?.count).toBe(0);
  });
});
