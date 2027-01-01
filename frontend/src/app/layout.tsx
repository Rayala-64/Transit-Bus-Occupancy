import type { Metadata } from "next";
import type { ReactNode } from "react";
import { cookies } from "next/headers";

import "./globals.css";

export const metadata: Metadata = {
  title: "Bus-Pulse · BMTC Bus Occupancy",
  description: "Live bus crowding for commuters and transit operators",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  const theme = (await cookies()).get("pulse-theme")?.value === "light" ? "light" : "dark";
  return (
    <html lang="en" data-theme={theme}>
      <body>{children}</body>
    </html>
  );
}
