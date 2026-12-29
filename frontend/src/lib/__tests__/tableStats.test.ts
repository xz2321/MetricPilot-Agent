import { describe, expect, it } from "vitest";
import { computeTableSummary, filterTableRows, isDetailPreviewQuery } from "../tableStats";

describe("tableStats", () => {
  const columns = ["month", "order_id", "gmv", "refund_rate"];
  const rows = [
    { month: "2025-01", order_id: 101, gmv: 1000, refund_rate: 0.05 },
    { month: "2025-02", order_id: 102, gmv: 2000, refund_rate: 0.15 },
    { month: "2025-03", order_id: 103, gmv: 3000, refund_rate: 0.1 },
  ];

  it("filters rows across all columns case-insensitively", () => {
    expect(filterTableRows(rows, columns, "2025-02")).toHaveLength(1);
    expect(filterTableRows(rows, columns, "3000")[0]?.month).toBe("2025-03");
    expect(filterTableRows(rows, columns, "   ")).toHaveLength(3);
  });

  it("computes sum for additive columns, avg for rate columns, and skips id columns", () => {
    const summary = computeTableSummary(rows, columns);

    expect(summary.month.mode).toBe("none");
    expect(summary.order_id.mode).toBe("none");
    expect(summary.gmv.mode).toBe("sum");
    expect(summary.gmv.value).toBe(6000);
    expect(summary.refund_rate.mode).toBe("avg");
    expect(summary.refund_rate.value).toBeCloseTo(0.1, 6);
  });

  it("disables aggregation for single-row tables", () => {
    const summary = computeTableSummary([rows[0]], columns);
    expect(summary.gmv.mode).toBe("none");
  });

  it("detects raw SELECT * and wide non-aggregated detail previews", () => {
    expect(isDetailPreviewQuery("SELECT * FROM dim_materials LIMIT 50", 6)).toBe(true);
    expect(isDetailPreviewQuery("SELECT a, b, c, d, e, f FROM dim_materials", 6)).toBe(true);
    expect(
      isDetailPreviewQuery("SELECT category, SUM(gmv) FROM fact_orders GROUP BY category", 2)
    ).toBe(false);
    expect(
      isDetailPreviewQuery("SELECT month, gmv FROM monthly_summary LIMIT 12", 2)
    ).toBe(false);
  });
});
