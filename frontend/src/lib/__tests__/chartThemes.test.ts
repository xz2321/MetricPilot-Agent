import { describe, expect, it } from "vitest";
import {
  CHART_PALETTES,
  applyChartPalette,
  buildCustomPalette,
  normalizeHex,
} from "../chartThemes";

describe("chartThemes", () => {
  it("normalizes short/invalid hex strings safely", () => {
    expect(normalizeHex("#abc")).toBe("#aabbcc");
    expect(normalizeHex("#1E3A8A")).toBe("#1e3a8a");
    expect(normalizeHex("invalid")).toBe("#4f46e5");
    expect(normalizeHex(undefined)).toBe("#4f46e5");
  });

  it("builds a 6-color custom palette and 5-stop heatmap gradient", () => {
    const pal = buildCustomPalette("#e11d48");
    expect(pal.id).toBe("custom");
    expect(pal.colors).toHaveLength(6);
    expect(pal.colors[0]).toBe("#e11d48");
    expect(pal.colors.every((c) => /^#[0-9a-f]{6}$/.test(c))).toBe(true);
    expect(pal.heatmap).toHaveLength(5);
    expect(pal.heatmap.every((c) => /^#[0-9a-f]{6}$/.test(c))).toBe(true);
  });

  it("returns original option reference for default theme", () => {
    const opt = { series: [{ type: "bar", data: [1, 2, 3] }] };
    expect(applyChartPalette(opt, { id: "default" })).toBe(opt);
  });

  it("recolors series, area, line, data items, and visualMap without mutating input", () => {
    const original = {
      series: [
        {
          name: "占位",
          type: "bar",
          itemStyle: { color: "transparent" },
          data: [10],
        },
        {
          name: "销售额",
          type: "line",
          itemStyle: { color: "#4f46e5" },
          lineStyle: { color: "#4f46e5" },
          areaStyle: { opacity: 0.2 },
          data: [
            { value: 100, itemStyle: { color: "#4f46e5" } },
            { value: 200, itemStyle: { color: "#0ea5e9" } },
          ],
        },
        {
          name: "毛利额",
          type: "bar",
          itemStyle: { color: "#10b981" },
          data: [50, 80],
        },
      ],
      visualMap: {
        min: 0,
        max: 100,
        inRange: { color: ["#fff", "#000"] },
      },
    };
    const ocean = CHART_PALETTES.find((p) => p.id === "ocean")!;
    const out = applyChartPalette(original, { id: "ocean" });

    // Input remains untouched
    expect((original.series[1].itemStyle as { color: string }).color).toBe("#4f46e5");
    expect((original.visualMap.inRange as { color: string[] }).color).toEqual(["#fff", "#000"]);

    // Output applies ocean palette
    expect(out.color).toEqual(ocean.colors);
    const outSeries = out.series as Array<Record<string, unknown>>;
    // Waterfall transparent placeholder is preserved and does not consume palette index
    expect((outSeries[0].itemStyle as { color: string }).color).toBe("transparent");
    expect((outSeries[1].itemStyle as { color: string }).color).toBe(ocean.colors[0]);
    expect((outSeries[1].lineStyle as { color: string }).color).toBe(ocean.colors[0]);
    expect((outSeries[1].areaStyle as { color: string }).color).toMatch(/^rgba\(/);
    const outData = outSeries[1].data as Array<{ itemStyle: { color: string } }>;
    expect(outData[0].itemStyle.color).toBe(ocean.colors[0]);
    expect(outData[1].itemStyle.color).toBe(ocean.colors[1]);
    expect((outSeries[2].itemStyle as { color: string }).color).toBe(ocean.colors[1]);
    const outVm = out.visualMap as { inRange: { color: string[] } };
    expect(outVm.inRange.color).toEqual(ocean.heatmap);
  });
});
