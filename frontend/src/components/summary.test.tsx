// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { makeBus } from "@/test/fixtures";
import { SummaryTiles } from "./SummaryTiles";

afterEach(cleanup);

describe("SummaryTiles", () => {
  it("counts all buses, those with seats and the very crowded ones", () => {
    render(
      <SummaryTiles
        buses={[
          makeBus("BMTC_R1_01", { crowding_level: "LOW" }),
          makeBus("BMTC_R1_02", { crowding_level: "LOW" }),
          makeBus("BMTC_R1_03", { crowding_level: "HIGH" }),
          makeBus("BMTC_R1_04", { crowding_level: null }),
        ]}
      />,
    );
    expect(screen.getByLabelText("Buses live").textContent).toContain("4");
    expect(screen.getByLabelText("Seats available").textContent).toContain("2");
    expect(screen.getByLabelText("Very crowded").textContent).toContain("1");
  });
});
