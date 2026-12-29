import { isNumericValue } from "./format";

export interface ColumnSummary {
  isNumeric: boolean;
  mode: "sum" | "avg" | "none";
  value: number | null;
  count: number;
}

const NON_AGGREGATABLE_COL_RE = /(^|_)(id|code|year|month|day|rank)$/i;
const AVG_COL_RE =
  /(rate|ratio|pct|percent|price|days?|avg|average|mean|score|margin|discount|aov|arpu|nrr|ltv|cac|share|cvr|ctr|roi|roas|率|占比|均值|平均|单价|天数|折扣|得分|毛利率|退货率|不良率|交付率|留存)/i;

export function filterTableRows(
  rows: Array<Record<string, unknown>>,
  columns: string[],
  keyword: string
): Array<Record<string, unknown>> {
  const q = keyword.trim().toLowerCase();
  if (!q) return rows;
  return rows.filter((row) =>
    columns.some((col) => {
      const val = row[col];
      if (val === null || val === undefined) return false;
      return String(val).toLowerCase().includes(q);
    })
  );
}

function toFiniteNumber(val: unknown): number | null {
  if (typeof val === "number") return Number.isFinite(val) ? val : null;
  if (typeof val === "string") {
    const cleaned = val.trim().replace(/,/g, "");
    if (!cleaned) return null;
    const num = Number(cleaned);
    return Number.isFinite(num) ? num : null;
  }
  return null;
}

export function computeTableSummary(
  rows: Array<Record<string, unknown>>,
  columns: string[]
): Record<string, ColumnSummary> {
  const summary: Record<string, ColumnSummary> = {};

  for (const col of columns) {
    if (rows.length < 2) {
      summary[col] = { isNumeric: false, mode: "none", value: null, count: 0 };
      continue;
    }

    const numericValues: number[] = [];
    let nonEmptyCount = 0;

    for (const row of rows) {
      const raw = row[col];
      if (raw === null || raw === undefined || raw === "") continue;
      nonEmptyCount += 1;
      if (isNumericValue(raw)) {
        const num = toFiniteNumber(raw);
        if (num !== null) numericValues.push(num);
      }
    }

    const isMostlyNumeric =
      nonEmptyCount > 0 && numericValues.length / nonEmptyCount >= 0.8;

    if (!isMostlyNumeric) {
      summary[col] = { isNumeric: false, mode: "none", value: null, count: 0 };
      continue;
    }

    if (NON_AGGREGATABLE_COL_RE.test(col.trim())) {
      summary[col] = {
        isNumeric: true,
        mode: "none",
        value: null,
        count: numericValues.length,
      };
      continue;
    }

    const total = numericValues.reduce((acc, n) => acc + n, 0);
    const mode: "sum" | "avg" = AVG_COL_RE.test(col) ? "avg" : "sum";
    const value = mode === "avg" ? total / numericValues.length : total;

    summary[col] = {
      isNumeric: true,
      mode,
      value,
      count: numericValues.length,
    };
  }

  return summary;
}

const SQL_AGG_RE = /\b(group\s+by|sum|count|avg|min|max)\s*(\(|\b)/i;
const SQL_SELECT_STAR_RE = /^\s*(?:with\b[\s\S]*?)?select\s+(?:distinct\s+)?(?:\w+\.)?\*\s*(?:,|\s+from\b)/i;

export function isDetailPreviewQuery(sql: string, colCount: number): boolean {
  const clean = (sql || "").replace(/--.*$/gm, "").trim();
  if (!clean) return false;
  const hasAgg = SQL_AGG_RE.test(clean);
  if (SQL_SELECT_STAR_RE.test(clean) && !/\bgroup\s+by\b/i.test(clean)) {
    return true;
  }
  if (colCount >= 6 && !hasAgg) {
    return true;
  }
  return false;
}
