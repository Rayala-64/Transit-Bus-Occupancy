import { createHash, randomBytes, scrypt, timingSafeEqual } from "node:crypto";
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { promisify } from "node:util";
import type { AssistantRole } from "@/types/transit";

const derive = promisify(scrypt);
const digest = (token: string) => createHash("sha256").update(token).digest("hex");
export const SESSION_SECONDS = 60 * 60 * 12;

// Only imported by the Next.js server. No account data goes into the public directory.
export function openAccounts(filename: string) {
  const db = new DatabaseSync(filename);
  db.exec(`
    PRAGMA busy_timeout = 3000;
    PRAGMA foreign_keys = ON;
    CREATE TABLE IF NOT EXISTS accounts (
      email TEXT PRIMARY KEY, salt TEXT NOT NULL, hash BLOB NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
      digest TEXT PRIMARY KEY, email TEXT NOT NULL REFERENCES accounts(email), expires INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS demo_accounts (
      role TEXT PRIMARY KEY CHECK (role IN ('commuter', 'operator')),
      email TEXT UNIQUE NOT NULL REFERENCES accounts(email) ON UPDATE CASCADE
    );
  `);
  // Accounts created before roles were introduced have commuter access only.
  if (!db.prepare("PRAGMA table_info(accounts)").all().some(column => column.name === "role")) {
    db.exec("ALTER TABLE accounts ADD COLUMN role TEXT DEFAULT 'commuter' CHECK (role IN ('commuter', 'operator'))");
  }
  db.exec("UPDATE accounts SET role = 'commuter' WHERE role IS NULL");
  return db;
}

let connection: DatabaseSync | undefined;
export function accounts() {
  if (!connection) {
    const dir = join(process.cwd(), ".accounts");
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    connection = openAccounts(join(dir, "accounts.sqlite"));
  }
  return connection;
}

function validateCredentials(email: string, password: string) {
  if (email.length > 254 || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
    return "Enter a valid email address.";
  }
  if (password.length < 8 || password.length > 128) {
    return "Use a password with 8 to 128 characters.";
  }
}

export async function authenticate(db: DatabaseSync, mode: string, address: string, password: string, role: AssistantRole): Promise<{ error: string } | { created: true } | { token: string }> {
  if (role !== "commuter" && role !== "operator") return { error: "Choose Commuter or Operator." };
  if (mode === "signup" && role !== "commuter") return { error: "Only Commuter accounts can be created here." };
  const email = address.trim().toLowerCase();
  const error = validateCredentials(email, password);
  if (error) return { error };
  const row = db.prepare("SELECT salt, hash, role FROM accounts WHERE email = ?").get(email);
  const salt = row ? String(row.salt) : randomBytes(16).toString("hex");
  const hash = await derive(password, salt, 64) as Buffer;
  if (mode === "signup") {
    const result = db.prepare("INSERT OR IGNORE INTO accounts (email, salt, hash, role) VALUES (?, ?, ?, 'commuter')").run(email, salt, hash);
    if (!result.changes) return { error: "This email already has an account. Log in to continue." };
    return { created: true };
  }
  if (mode !== "login" || !row || !timingSafeEqual(hash, row.hash as Uint8Array)) {
    return { error: "The email or password is incorrect." };
  }
  if ((row.role ?? "commuter") !== role) {
    return { error: "The selected role doesn’t match this account. Check the role and try again." };
  }
  const token = randomBytes(32).toString("hex");
  db.prepare("DELETE FROM sessions WHERE expires <= ?").run(Date.now());
  db.prepare("INSERT INTO sessions VALUES (?, ?, ?)").run(digest(token), email, Date.now() + SESSION_SECONDS * 1000);
  return { token };
}

export function sessionAccount(db: DatabaseSync, token: string) {
  const row = db.prepare(`
    SELECT email, role FROM sessions JOIN accounts USING (email)
    WHERE digest = ? AND expires > ?
  `).get(digest(token), Date.now());
  if (!row || (row.role !== "commuter" && row.role !== "operator")) return undefined;
  return { email: String(row.email), role: row.role as AssistantRole };
}

export function endSession(db: DatabaseSync, token: string) {
  db.prepare("DELETE FROM sessions WHERE digest = ?").run(digest(token));
}

export function demoEmail(db: DatabaseSync, role: AssistantRole) {
  return db.prepare("SELECT email FROM demo_accounts WHERE role = ?").get(role)?.email as string | undefined;
}

// Local terminal only. Never expose this function as a web action.
export async function saveDemoAccount(db: DatabaseSync, role: AssistantRole, address: string, password: string) {
  const email = address.trim().toLowerCase();
  const error = validateCredentials(email, password);
  if (error) throw new Error(error);
  const salt = randomBytes(16).toString("hex");
  const hash = await derive(password, salt, 64) as Buffer;
  db.exec("BEGIN IMMEDIATE");
  try {
    const previous = demoEmail(db, role);
    if (email !== previous && db.prepare("SELECT 1 FROM accounts WHERE email = ?").get(email)) {
      throw new Error("That email is already registered. Choose another email.");
    }
    if (previous) {
      db.prepare("DELETE FROM sessions WHERE email = ?").run(previous);
      const updated = db.prepare("UPDATE accounts SET email = ?, salt = ?, hash = ? WHERE email = ? AND role = ?")
        .run(email, salt, hash, previous, role);
      if (!updated.changes) throw new Error("The demo account role has changed. No changes were saved.");
    } else {
      db.prepare("INSERT INTO accounts (email, salt, hash, role) VALUES (?, ?, ?, ?)").run(email, salt, hash, role);
      db.prepare("INSERT INTO demo_accounts (role, email) VALUES (?, ?)").run(role, email);
    }
    db.exec("COMMIT");
    return email;
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}
