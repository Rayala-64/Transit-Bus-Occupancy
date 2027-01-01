import { redirect } from "next/navigation";
import { currentAccount } from "@/lib/session";
import { ThemeSwitch } from "@/components/AccountControls";
import { SignInForm } from "./SignInForm";
import { SessionGuard } from "@/components/SessionGuard";
import { BusScene } from "./BusScene";

export default async function LoginPage() {
  if (await currentAccount()) redirect("/");
  return (
    <main className="grid min-h-dvh lg:grid-cols-[52%_1fr]">
      <section className="city-panel relative flex flex-col overflow-hidden px-6 py-5 text-white sm:px-12 lg:px-[5vw] lg:py-12">
        <div className="flex items-center gap-3 text-2xl font-bold tracking-tight">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" aria-hidden>
            <rect width="40" height="40" rx="12" fill="#77ebde"/>
            <g stroke="#112542" strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round">
              <rect x="10" y="8" width="20" height="22" rx="5"/>
              <path d="M10 21h20M14 30v2m12-2v2M17 12h6m-8 13h1m8 0h1"/>
            </g>
          </svg>
          Bus-Pulse
        </div>
        <div className="relative z-10 mt-[9vh] hidden lg:block">
          <p className="mb-4 flex items-center gap-2 text-xs font-semibold tracking-[0.18em] text-[#99eee4] uppercase">
            <span className="h-0.5 w-7 bg-current"/> Bengaluru transit
          </p>
          <h1 className="text-[clamp(2.4rem,4vw,4.5rem)] leading-[1.08] font-semibold tracking-[-0.045em]">
            Know how full<br/>your bus is<span className="text-[#70e4d4]">.</span>
          </h1>
          <p className="mt-5 max-w-100 text-lg leading-relaxed text-[#cfdbf3]">Check crowding before you board or monitor the entire BMTC fleet as it moves.</p>
        </div>
        <BusScene />
      </section>
      <section className="relative flex flex-col bg-surface px-6 py-6 sm:px-12">
        <div className="absolute top-6 right-6 max-lg:-top-[4.85rem] lg:right-10"><ThemeSwitch /></div>
        <div className="mx-auto my-auto w-full max-w-[390px] py-7 lg:pt-14 lg:pb-0">
          <SessionGuard><SignInForm /></SessionGuard>
        </div>
      </section>
    </main>
  );
}
