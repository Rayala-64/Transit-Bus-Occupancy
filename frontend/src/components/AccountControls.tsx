"use client";

import { logout } from "@/app/actions";

export function ThemeSwitch() {
  function toggleTheme() {
    const root = document.documentElement;
    const theme = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = theme;
    document.cookie = `pulse-theme=${theme}; Path=/; Max-Age=31536000; SameSite=Lax`;
  }

  return (
    <button type="button" onClick={toggleTheme} className="theme-switch inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-lg border border-line bg-surface px-2.5 text-sm font-medium hover:bg-accent-soft"
      aria-label="Switch between light and dark mode">
      <svg width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" viewBox="0 0 24 24" aria-hidden>
        <g className="sun"><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5" /></g>
        <path className="moon" d="M21 14.2A9.4 9.4 0 0 1 9.8 3 9.4 9.4 0 1 0 21 14.2Z" />
      </svg>
      <span className="sun">Light</span><span className="moon">Dark</span>
    </button>
  );
}

export function AccountControls({ email }: { email?: string }) {
  return (
    <div className="flex shrink-0 items-center gap-2">
      <ThemeSwitch />
      <form action={logout}>
        <button title={email ? `Log out of ${email}` : "Log out"} className="flex h-9 items-center gap-2 rounded-lg border border-line px-2.5 text-sm font-medium hover:bg-accent-soft">
          <svg width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" viewBox="0 0 24 24" aria-hidden>
            <path d="M10 4H4v16h6m-1-8h12m-4-4 4 4-4 4" />
          </svg>
          Log out
        </button>
      </form>
    </div>
  );
}
