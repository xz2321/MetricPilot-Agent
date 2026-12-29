import { describe, expect, it } from "vitest";
import { buildClientChartOption, getAvailableChartModes } from "../chartBuilder";

const SAMPLE_MULTI = [
  { channel: "天猫", category: "智能穿戴", gmv: 12000, refund_amount: 300 },
  { channel: "抖音", category: "智能穿戴", gmv: 9500, refund_amount: 600 },
  { channel: "京东", category: "音频设备", gmv: 8000, refund_amount: 200 },
  { channel: "拼多多", category: "家居生活", gmv: 4500, refund_amount: 150 },
];

const SAMPLE_FUNNEL = [
  { stage: "曝光", users: 10000 },
  { stage: "点击", users: 3200 },
  { stage: "下单", users: 900 },
  { stage: "支付", users: 720 },
];

describe("chartBuilder", () => {
  it("computes available chart modes based on data shape", () => {
    expect(getAvailableChartModes([], ["a", "b"])).toEqual(["auto"]);
    expect(getAvailableChartModes([{ name: "x" }], ["name"])).toEqual(["auto"]);

    const modes = getAvailableChartModes(SAMPLE_MULTI, [
      "channel",
      "category",
      "gmv",
      "refund_amount",
    ]);
    expect(modes).toContain("bar");
    expect(modes).toContain("horizontal_bar");
    expect(modes).toContain("line");
    expect(modes).toContain("pie");
    expect(modes).toContain("funnel");
    expect(modes).toContain("pareto");
    expect(modes).toContain("stacked_bar");
    expect(modes).toContain("heatmap");
    expect(modes).toContain("scatter");
    expect(modes).toContain("waterfall");
  });

  it("returns null for auto or invalid inputs", () => {
    expect(buildClientChartOption(SAMPLE_FUNNEL, ["stage", "users"], "T", "auto")).toBeNull();
    expect(buildClientChartOption([], ["stage", "users"], "T", "bar")).toBeNull();
  });

  it("builds bar, horizontal_bar, line, and pie options", () => {
    const bar = buildClientChartOption(SAMPLE_FUNNEL, ["stage", "users"], "转化柱图", "bar");
    expect((bar?.series as Array<{ type: string }>)[0].type).toBe("bar");
    expect((bar?.xAxis as { name?: string }).name).toBe("stage");

    const hbar = buildClientChartOption(
      SAMPLE_FUNNEL,
      ["stage", "users"],
      "转化条形图",
      "horizontal_bar"
    );
    expect((hbar?.series as Array<{ type: string }>)[0].type).toBe("bar");
    expect((hbar?.yAxis as { type: string; name?: string }).type).toBe("category");
    expect((hbar?.yAxis as { name?: string }).name).toBe("stage");

    const line = buildClientChartOption(SAMPLE_FUNNEL, ["stage", "users"], "折线", "line");
    expect((line?.series as Array<{ type: string }>)[0].type).toBe("line");
    expect((line?.xAxis as { name?: string }).name).toBe("stage");

    const pie = buildClientChartOption(SAMPLE_FUNNEL, ["stage", "users"], "占比", "pie");
    expect((pie?.series as Array<{ type: string }>)[0].type).toBe("pie");
  });

  it("builds funnel, pareto, stacked_bar, heatmap, scatter, and waterfall options", () => {
    const funnel = buildClientChartOption(SAMPLE_FUNNEL, ["stage", "users"], "漏斗", "funnel");
    expect((funnel?.series as Array<{ type: string }>)[0].type).toBe("funnel");

    const pareto = buildClientChartOption(SAMPLE_FUNNEL, ["stage", "users"], "帕累托", "pareto");
    const pSeries = pareto?.series as Array<{ type: string }>;
    expect(pSeries.some((s) => s.type === "bar")).toBe(true);
    expect(pSeries.some((s) => s.type === "line")).toBe(true);
    expect((pareto?.xAxis as { name?: string }).name).toBe("stage");

    const stacked = buildClientChartOption(
      SAMPLE_MULTI,
      ["channel", "category", "gmv", "refund_amount"],
      "堆叠",
      "stacked_bar"
    );
    expect(stacked).not.toBeNull();
    expect((stacked?.series as Array<{ stack?: string }>).every((s) => Boolean(s.stack))).toBe(true);
    expect((stacked?.xAxis as { name?: string }).name).toBe("channel");

    const stackedSorted = buildClientChartOption(
      [
        { month: "2025-10", channel: "天猫", gmv: 100 },
        { month: "2025-10", channel: "抖音", gmv: 80 },
        { month: "2025-03", channel: "天猫", gmv: 90 },
        { month: "2025-03", channel: "抖音", gmv: 70 },
      ],
      ["month", "channel", "gmv"],
      "时间排序",
      "stacked_bar"
    );
    expect((stackedSorted?.xAxis as { name?: string }).name).toBe("month");
    expect((stackedSorted?.xAxis as { data?: string[] }).data).toEqual(["2025-03", "2025-10"]);

    const heatmap = buildClientChartOption(
      SAMPLE_MULTI,
      ["channel", "category", "gmv", "refund_amount"],
      "热力图",
      "heatmap"
    );
    expect((heatmap?.series as Array<{ type: string }>)[0].type).toBe("heatmap");

    const scatter = buildClientChartOption(
      SAMPLE_MULTI,
      ["channel", "category", "gmv", "refund_amount"],
      "散点",
      "scatter"
    );
    expect((scatter?.series as Array<{ type: string }>)[0].type).toBe("scatter");

    const waterfall = buildClientChartOption(
      SAMPLE_MULTI,
      ["channel", "gmv"],
      "瀑布图",
      "waterfall"
    );
    expect(waterfall).not.toBeNull();
    expect((waterfall?.series as Array<{ stack?: string }>).some((s) => s.stack === "waterfall")).toBe(true);
  });
});
