import { beforeEach, describe, expect, it } from "vitest";
import {
  formatBilingualLabel,
  setDynamicColumnLabels,
  splitBilingualLabel,
} from "../labels";

describe("bilingual labels", () => {
  beforeEach(() => {
    setDynamicColumnLabels({});
  });

  it("translates known exact metrics and dimensions", () => {
    expect(splitBilingualLabel("gmv")).toEqual({ zh: "成交总额", raw: "gmv" });
    expect(formatBilingualLabel("order_count")).toBe("订单数 (order_count)");
    expect(formatBilingualLabel("channel_name")).toBe("销售渠道 (channel_name)");
  });

  it("preserves Chinese labels without duplicating", () => {
    expect(splitBilingualLabel("华东大区")).toEqual({ zh: null, raw: "华东大区" });
    expect(formatBilingualLabel("华东大区")).toBe("华东大区");
  });

  it("applies dynamic KB labels with higher priority than static dictionary", () => {
    setDynamicColumnLabels({
      gmv: "平台交易流水",
      custom_sla_score: "履约准时分",
      invalid_en_only: "SLA Score",
    });
    expect(formatBilingualLabel("gmv")).toBe("平台交易流水 (gmv)");
    expect(formatBilingualLabel("custom_sla_score")).toBe("履约准时分 (custom_sla_score)");
    // Non-CJK values are ignored
    expect(splitBilingualLabel("invalid_en_only").zh).toBeNull();
  });

  it("handles empty or unknown tokens safely", () => {
    expect(splitBilingualLabel("")).toEqual({ zh: null, raw: "" });
    expect(splitBilingualLabel("xyz_unknown_col")).toEqual({
      zh: null,
      raw: "xyz_unknown_col",
    });
  });

  it("translates composite separator labels segment by segment", () => {
    expect(formatBilingualLabel("material_id · material_name")).toBe(
      "物料编号 (material_id) · 物料名称 (material_name)"
    );
    expect(formatBilingualLabel("lead_time_days")).toBe("采购提前期(天) (lead_time_days)");
  });
});
