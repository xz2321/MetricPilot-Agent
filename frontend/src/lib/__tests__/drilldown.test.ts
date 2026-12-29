import { describe, expect, it } from "vitest";
import { buildDrilldownActions, extractChartClickDatum } from "../drilldown";

describe("drilldown helpers", () => {
  it("extracts dimension name, series name, and formatted numeric value", () => {
    const datum = extractChartClickDatum(
      {
        name: "2025-07",
        seriesName: "准时交付率",
        value: 82.456,
      },
      "2025年准时交付率趋势"
    );

    expect(datum).toEqual({
      name: "2025-07",
      seriesName: "准时交付率",
      value: "82.46",
      chartTitle: "2025年准时交付率趋势",
    });
  });

  it("ignores auto-generated series0 names and falls back to data.name", () => {
    const datum = extractChartClickDatum({
      seriesName: "series0",
      data: { name: "华东芯片科技", value: [3, 128500] },
    });

    expect(datum).toEqual({
      name: "华东芯片科技",
      value: "128,500",
    });
  });

  it("returns null when clicked item has no label", () => {
    expect(extractChartClickDatum({ value: 42 })).toBeNull();
    expect(extractChartClickDatum(null)).toBeNull();
  });

  it("builds 3 contextual Chinese drilldown prompts", () => {
    const actions = buildDrilldownActions({
      name: "智能穿戴",
      seriesName: "GMV",
      chartTitle: "品类销售额对比",
    });

    expect(actions).toHaveLength(3);
    expect(actions.map((a) => a.key)).toEqual(["reason", "detail", "compare"]);
    for (const action of actions) {
      expect(action.prompt).toContain("智能穿戴");
      expect(action.prompt).toContain("GMV");
      expect(action.prompt).toContain("品类销售额对比");
    }
  });
});
