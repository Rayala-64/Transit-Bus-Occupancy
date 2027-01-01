import { createInterface } from "node:readline/promises";
import { Writable } from "node:stream";
import { accounts, demoEmail, saveDemoAccount } from "../src/lib/accounts.ts";

async function configure(role) {
  if (role !== "operator" && role !== "commuter") {
    throw new Error("Choose npm run demo:account -- operator or npm run demo:account -- commuter");
  }
  const db = accounts();
  const current = demoEmail(db, role);
  const suggested = current ?? `${role}.demo@buspulse.test`;
  let hidden = false;
  const output = new Writable({
    write(chunk, _, done) {
      if (!hidden) process.stdout.write(chunk);
      done();
    },
  });
  const prompt = createInterface({ input: process.stdin, output, terminal: true, historySize: 0 });
  try {
    console.log(`Bus-Pulse · ${role} · ${current ? "update demo login" : "create demo login"}`);
    const email = (await prompt.question(`Email [${suggested}]: `)).trim() || suggested;
    hidden = true;
    process.stdout.write("New password (hidden, 8–128 characters): ");
    const password = await prompt.question("");
    process.stdout.write("\nConfirm password: ");
    const confirm = await prompt.question("");
    process.stdout.write("\n");
    if (password !== confirm) throw new Error("Passwords don’t match. No changes were saved.");
    const saved = await saveDemoAccount(db, role, email, password);
    console.log(`Saved ${role} login for ${saved}. Sign in at http://localhost:3000/login`);
  } finally {
    prompt.close();
    db.close();
  }
}

configure(process.argv[2]).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
