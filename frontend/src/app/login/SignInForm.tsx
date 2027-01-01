"use client";

import { useActionState, useState } from "react";
import { signIn } from "../actions";

function PasswordField({ confirm = false, signup }: { confirm?: boolean; signup: boolean }) {
  const [visible, setVisible] = useState(false);
  const name = confirm ? "confirm" : "password";
  return (
    <div>
      <label htmlFor={name}>{confirm ? "Confirm password" : "Password"}</label>
      <div className="relative">
        <input className="pr-12" id={name} name={name} type={visible ? "text" : "password"}
          autoComplete={signup ? "new-password" : "current-password"} minLength={8} maxLength={128} required
          placeholder={confirm ? "Repeat your password" : signup ? "At least 8 characters" : "Enter your password"} />
        <button className="absolute inset-y-0 right-0 grid w-12 place-items-center text-muted hover:text-accent"
          type="button" onClick={() => setVisible(!visible)} aria-label={`${visible ? "Hide" : "Show"} ${confirm ? "confirmed password" : "password"}`}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden>
            <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" />
            {visible && <path d="m3 3 18 18" />}
          </svg>
        </button>
      </div>
    </div>
  );
}

type Registration = { email: string };

function Credentials({ signup, registration, onCreated }: {
  signup: boolean;
  registration?: Registration;
  onCreated: (registration: Registration) => void;
}) {
  const [email, setEmail] = useState(registration?.email ?? "");
  const [role, setRole] = useState("commuter");
  const [error, submit, pending] = useActionState(async (_: string, data: FormData) => {
    const result = await signIn(data);
    if ("error" in result) return result.error;
    onCreated({ email });
    return "";
  }, "");
  return (
    <form action={submit} className="credentials space-y-4" aria-label={signup ? "Create account" : "Log in"}>
      <input type="hidden" name="mode" value={signup ? "signup" : "login"} />
      <div>
        <label htmlFor="email">Email address</label>
        <input id="email" name="email" autoComplete="email" type="email" required maxLength={254}
          value={email} onChange={event => setEmail(event.target.value)} placeholder="you@example.com" />
      </div>
      {!signup && <div>
        <label htmlFor="role">Role</label>
        <div className="relative">
          <select id="role" name="role" className="cursor-pointer appearance-none pr-12" required
            value={role} onChange={event => setRole(event.target.value)}>
            <option value="commuter">Commuter</option>
            <option value="operator">Operator</option>
          </select>
          <svg className="pointer-events-none absolute top-1/2 right-4 -translate-y-1/2 text-muted" width="18" height="18" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="m6 9 6 6 6-6" />
          </svg>
        </div>
      </div>}
      <PasswordField key={signup ? "new" : "current"} signup={signup} />
      {signup && <PasswordField signup confirm />}
      {error && <p role="alert" className="rounded-lg bg-warn-soft px-3 py-2 text-sm">{error}</p>}
      <button type="submit" className="mt-2 flex min-h-12 w-full items-center justify-center gap-3 rounded-lg font-semibold text-white shadow-sm hover:brightness-110 disabled:cursor-wait disabled:opacity-65" disabled={pending}>
        {pending ? "Please wait…" : signup ? "Create account" : "Log in"}
        <svg width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" viewBox="0 0 24 24" aria-hidden><path d="M4 12h16m-6-6 6 6-6 6"/></svg>
      </button>
    </form>
  );
}

export function SignInForm() {
  const [signup, setSignup] = useState(false);
  const [registration, setRegistration] = useState<Registration>();
  return (
    <>
      <h2 className="text-4xl font-semibold tracking-tight">{signup ? "Commuter signup" : "Welcome back"}</h2>
      <p className="mt-2 text-muted" role="status">
        {signup ? "Create an account to plan your trips." : registration ? "Commuter account created. Enter your password to log in." : "Log in to your Bus-Pulse dashboard."}
      </p>
      <div className="my-5 flex rounded-xl border border-line bg-bg p-1" role="group" aria-label="Account options">
        {["Log in", "Sign up"].map((label, i) => (
          <button key={label} type="button" aria-pressed={signup === Boolean(i)} onClick={() => {
            if (signup !== Boolean(i)) setRegistration(undefined);
            setSignup(Boolean(i));
          }}
            className="flex-1 rounded-lg py-2 text-sm font-semibold text-muted hover:text-ink aria-pressed:bg-surface aria-pressed:text-accent aria-pressed:shadow-sm">{label}</button>
        ))}
      </div>
      <Credentials key={String(signup)} signup={signup} registration={registration} onCreated={details => {
        setRegistration(details);
        setSignup(false);
      }} />
      <p className="mt-4 text-center text-sm text-muted">{signup ? "Already have an Operator account? Use Log in." : "Select the role assigned to your account."}</p>
    </>
  );
}
