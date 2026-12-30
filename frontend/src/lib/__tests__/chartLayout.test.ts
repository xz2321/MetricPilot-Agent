import { describe, expect, it } from "vitest";
import {
  buildRenderOption,
  extractToggleableSeriesNames,
  filterOptionSeries,
} from "../chartLayout";

describe("chartLayout", () => {
  it("extracts category xAxis title out of ECharts canvas and adds it to PNG export subtext", () => {
    const base = {
      title: { text: "物料对比", subtext: "前 10 项" },
      xAxis: { type: "category", name: "material_id · material_name", data: ["A", "B"] },
      yAxis: { type: "value", name: "unit_cost" },
      series: [{ name: "unit_cost", type: "bar", data: [10, 20] }],
    };

    const screen = buildRenderOption(base, 640);
    expect(screen.xAxisLabel).toBe("物料编号 (material_id) · 物料名称 (material_name)");
    expect((screen.renderOption.xAxis as Record<string, unknown>).name).toBeUndefined();

    const exported = buildRenderOption(base, 1280, { forExport: true });
    const titleObj = exported.renderOption.title as { subtext?: string };
    expect(titleObj.subtext).toContain("横轴：物料编号 (material_id) · 物料名称 (material_name)");
  });

  it("keeps value xAxis.name inside canvas and applies dark mode styling", () => {
    const scatter = {
      xAxis: { type: "value", name: "unit_cost" },
      yAxis: { type: "value", name: "safety_stock" },
      series: [{ name: "items", type: "scatter", data: [[10, 20]] }],
    };
    const res = buildRenderOption(scatter, 640, { darkMode: true });
    const xAxis = res.renderOption.xAxis as {
      name?: string;
      nameTextStyle?: { color?: string };
    };
    expect(res.xAxisLabel).toBe("");
    expect(xAxis.name).toBe("单位成本 (unit_cost)");
    expect(xAxis.nameTextStyle?.color).toBe("#94a3b8");
  });

  it("extracts toggleable series and filters hidden metrics while keeping legend synced", () => {
    const multi = {
      legend: { data: ["safety_stock", "unit_cost", "lead_time_days"], top: "bottom" },
      series: [
        { name: "safety_stock", type: "bar", data: [1000, 2000] },
        { name: "unit_cost", type: "line", data: [50, 120] },
        { name: "lead_time_days", type: "line", data: [7, 14] },
      ],
    };
    expect(extractToggleableSeriesNames(multi)).toEqual([
      "safety_stock",
      "unit_cost",
      "lead_time_days",
    ]);

    const filtered = filterOptionSeries(multi, new Set(["safety_stock"]));
    expect((filtered.series as Array<{ name: string }>).map((s) => s.name)).toEqual([
      "unit_cost",
      "lead_time_days",
    ]);
    expect((filtered.legend as { data: string[] }).data).toEqual([
      "unit_cost",
      "lead_time_days",
    ]);

    // Non-cartesian charts do not expose series toggles
    expect(
      extractToggleableSeriesNames({
        series: [
          { name: "a", type: "pie", data: [] },
          { name: "b", type: "pie", data: [] },
        ],
      })
    ).toEqual([]);
  });
});
