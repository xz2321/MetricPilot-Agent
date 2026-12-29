import { describe, expect, it } from "vitest";
import {
  applyMentionSelection,
  buildMentionCandidates,
  detectMentionTrigger,
  filterMentionCandidates,
} from "../composerUtils";
import type { KnowledgeBaseCatalog } from "../../types/api";

const SAMPLE_CATALOG: KnowledgeBaseCatalog = {
  id: "retail_demo",
  name: "全渠道零售",
  description: "演示库",
  dialect: "postgres",
  tables: [
    {
      id: "t1",
      name: "fact_orders",
      role: "fact",
      description: "订单事实表",
      row_count: 1000,
      columns: [
        {
          id: "c1",
          name: "gmv",
          data_type: "numeric",
          role: "measure",
          description: "成交总额",
          aliases: ["销售额"],
          enum_values: [],
        },
        {
          id: "c2",
          name: "channel_name",
          data_type: "text",
          role: "dimension",
          description: "渠道名称",
          aliases: [],
          enum_values: [],
        },
      ],
    },
  ],
  metrics: [
    {
      id: "m1",
      name: "毛利率",
      aliases: ["gross_margin"],
      description: "毛利占净销售额比例",
      formula_sql: "SUM(profit)/NULLIF(SUM(net_sales),0)",
      is_default: true,
    },
  ],
};

describe("composerUtils", () => {
  it("detects @ and # triggers at start or after whitespace/punctuation", () => {
    expect(detectMentionTrigger("@毛利", 3)).toEqual({
      trigger: "@",
      query: "毛利",
      startIndex: 0,
      endIndex: 3,
    });
    expect(detectMentionTrigger("按月查看 #fact", 10)).toEqual({
      trigger: "#",
      query: "fact",
      startIndex: 5,
      endIndex: 10,
    });
    expect(detectMentionTrigger("email@domain.com", 16)).toBeNull();
  });

  it("prioritizes metrics for @ and tables for #", () => {
    const candidates = buildMentionCandidates(SAMPLE_CATALOG);
    const atList = filterMentionCandidates(candidates, "@", "");
    const hashList = filterMentionCandidates(candidates, "#", "");

    expect(atList[0]?.kind).toBe("metric");
    expect(atList[0]?.label).toBe("毛利率");
    expect(hashList[0]?.kind).toBe("table");
    expect(hashList[0]?.label).toBe("fact_orders");
  });

  it("matches by alias and description case-insensitively", () => {
    const candidates = buildMentionCandidates(SAMPLE_CATALOG);
    const matched = filterMentionCandidates(candidates, "@", "gross_margin");
    expect(matched).toHaveLength(1);
    expect(matched[0].label).toBe("毛利率");
  });

  it("replaces trigger token cleanly and advances cursor", () => {
    const result = applyMentionSelection("对比 @毛利 按月", 3, 6, "毛利率");
    expect(result.nextText).toBe("对比 毛利率  按月");
    expect(result.nextCursor).toBe(7);
  });
});
