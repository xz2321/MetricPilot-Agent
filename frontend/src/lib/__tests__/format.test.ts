import { describe, expect, it } from "vitest";
import { buildExcelTableHtml, formatCellValue, isNumericValue } from "../format";

describe("format utilities", () => {
  it("detects numeric values accurately", () => {
    expect(isNumericValue(42)).toBe(true);
    expect(isNumericValue(-12.34)).toBe(true);
    expect(isNumericValue("1024.5")).toBe(true);
    expect(isNumericValue(Number.NaN)).toBe(false);
    expect(isNumericValue("abc")).toBe(false);
    expect(isNumericValue("")).toBe(false);
    expect(isNumericValue(null)).toBe(false);
  });

  it("formats cells for display across types", () => {
    expect(formatCellValue(null)).toBe("—");
    expect(formatCellValue(undefined)).toBe("—");
    expect(formatCellValue(1234567.891)).toBe("1,234,567.89");
    expect(formatCellValue("9876.5")).toBe("9,876.5");
    expect(formatCellValue("2025-03-01")).toBe("2025-03-01");
    expect(formatCellValue("1234567890123456789")).toBe("1234567890123456789");
  });

  it("builds escaped Excel HTML table with bilingual headers", () => {
    const html = buildExcelTableHtml(
      ["channel", "gmv"],
      [{ channel: "<script>alert(1)</script>", gmv: 1234.5 }],
      { channel: "渠道 (channel)", gmv: "成交额 (gmv)" }
    );
    expect(html).toContain("渠道 (channel)");
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(html).not.toContain("<script>");
    expect(html).toContain("1234.5");
  });
});
