export type ChartViewMode =
  | "auto"
  | "bar"
  | "horizontal_bar"
  | "line"
  | "pie"
  | "stacked_bar"
  | "heatmap"
  | "scatter"
  | "funnel"
  | "pareto"
  | "waterfall";

export const CHART_MODE_LABELS: Record<ChartViewMode, string> = {
  auto: "自动",
  bar: "柱状",
  horizontal_bar: "条形",
  line: "折线",
  pie: "环形",
  stacked_bar: "堆叠",
  heatmap: "热力",
  scatter: "散点",
  funnel: "漏斗",
  pareto: "帕累托",
  waterfall: "瀑布",
};

const RATE_LIKE_RE = /(rate|ratio|margin|pct|percent|率|占比|比例)/i;
const FUNNEL_STAGE_KEYWORDS = [
  "曝光",
  "浏览",
  "访问",
  "点击",
  "加购",
  "收藏",
  "下单",
  "提交",
  "支付",
  "付款",
  "成交",
  "完成",
  "复购",
];

function isNumericCell(val: unknown): boolean {
  if (typeof val === "number") return Number.isFinite(val);
  if (typeof val === "string") {
    const trimmed = val.trim();
    return trimmed !== "" && !Number.isNaN(Number(trimmed));
  }
  return false;
}

function toNum(val: unknown): number {
  const n = Number(val);
  return Number.isFinite(n) ? n : 0;
}

function splitColumns(
  rows: Array<Record<string, unknown>>,
  cols: string[]
): { xCols: string[]; numCols: string[] } {
  const numCols = cols.filter((c) => rows.some((r) => isNumericCell(r[c])));
  const nonNumCols = cols.filter((c) => !numCols.includes(c));
  const xCols = nonNumCols.length ? nonNumCols.slice(0, 3) : [cols[0]];
  const metricCols = numCols.filter((c) => !xCols.includes(c));
  return { xCols, numCols: metricCols };
}

const ISO_PERIOD_RE = /^\d{4}-\d{2}(?:-\d{2})?$/;

function sortPeriodsNaturally(values: string[]): string[] {
  if (values.every((v) => isNumericCell(v))) {
    return [...values].sort((a, b) => Number(a) - Number(b));
  }
  if (values.every((v) => ISO_PERIOD_RE.test(v))) {
    return [...values].sort();
  }
  return values;
}

function formatX(row: Record<string, unknown>, xCols: string[]): string {
  return (
    xCols
      .map((c) => String(row[c] ?? "").trim())
      .filter(Boolean)
      .join(" · ") || "未知"
  );
}

function pickPrimaryMetric(numCols: string[], title: string): string {
  const lower = title.toLowerCase();
  if (lower.includes("退款") || lower.includes("refund")) {
    const found = numCols.find((c) => /refund|退款/i.test(c));
    if (found) return found;
  }
  if (lower.includes("毛利") || lower.includes("margin") || lower.includes("profit")) {
    const found = numCols.find((c) => /profit|margin|毛利/i.test(c));
    if (found) return found;
  }
  const preferred = ["gmv", "net_sales", "gross_profit", "sales", "revenue", "amount", "count"];
  for (const p of preferred) {
    const found = numCols.find((c) => c.toLowerCase().includes(p));
    if (found) return found;
  }
  return numCols[0];
}

function median(vals: number[]): number {
  if (!vals.length) return 0;
  const sorted = [...vals].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0 ? (sorted[mid - 1] + sorted[mid]) / 2 : sorted[mid];
}

export function getAvailableChartModes(
  rows: Array<Record<string, unknown>>,
  cols: string[]
): ChartViewMode[] {
  if (!rows.length || cols.length < 2) return ["auto"];
  const { xCols, numCols } = splitColumns(rows, cols);
  if (!numCols.length) return ["auto"];

  const modes: ChartViewMode[] = ["auto", "bar", "horizontal_bar", "line"];
  const firstMetric = numCols[0];
  const hasNonNeg = rows.some((r) => toNum(r[firstMetric]) > 0);
  if (hasNonNeg && rows.length >= 2) {
    modes.push("pie", "funnel", "pareto");
  }
  if (xCols.length >= 2 || numCols.length >= 2) {
    modes.push("stacked_bar");
  }
  if (xCols.length >= 2 && rows.length >= 3) {
    modes.push("heatmap");
  }
  if (numCols.length >= 2 && rows.length >= 2) {
    modes.push("scatter");
  }
  if (rows.length >= 2 && rows.length <= 16) {
    modes.push("waterfall");
  }
  return modes;
}

export function buildClientChartOption(
  rows: Array<Record<string, unknown>>,
  cols: string[],
  title: string,
  mode: ChartViewMode
): Record<string, unknown> | null {
  if (mode === "auto" || !rows.length || cols.length < 2) return null;
  const { xCols, numCols } = splitColumns(rows, cols);
  if (!numCols.length) return null;

  const primary = pickPrimaryMetric(numCols, title);

  if (mode === "pie") {
    const plotRows = rows.slice(0, 10);
    return {
      title: { text: title, left: "center" },
      tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
      legend: { type: "scroll", orient: "horizontal", bottom: 0 },
      series: [
        {
          name: primary,
          type: "pie",
          center: ["50%", "44%"],
          radius: ["36%", "60%"],
          data: plotRows.map((r) => ({
            name: formatX(r, xCols),
            value: Math.max(0, toNum(r[primary])),
          })),
        },
      ],
    };
  }

  if (mode === "funnel") {
    const pairs = rows.slice(0, 10).map((r) => ({
      name: formatX(r, xCols),
      value: Math.max(0, Math.round(toNum(r[primary]) * 100) / 100),
    }));
    const hasStageOrder = pairs.every((p) =>
      FUNNEL_STAGE_KEYWORDS.some((kw) => p.name.includes(kw))
    );
    if (!hasStageOrder) {
      pairs.sort((a, b) => b.value - a.value);
    }
    return {
      title: { text: title, left: "center" },
      tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
      legend: { type: "scroll", orient: "horizontal", bottom: 0 },
      series: [
        {
          name: primary,
          type: "funnel",
          left: "12%",
          top: 56,
          bottom: 44,
          width: "76%",
          sort: "none",
          gap: 2,
          label: { show: true, position: "inside", formatter: "{b}: {c}" },
          data: pairs,
        },
      ],
    };
  }

  if (mode === "horizontal_bar") {
    const sorted = [...rows]
      .sort((a, b) => toNum(b[primary]) - toNum(a[primary]))
      .slice(0, 12);
    return {
      title: {
        text: title,
        left: "left",
        ...(rows.length > 12 ? { subtext: `展示前 12 项（共 ${rows.length} 项）` } : {}),
      },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      grid: { left: "4%", right: "8%", top: 66, bottom: 36, containLabel: true },
      xAxis: { type: "value", name: primary },
      yAxis: {
        type: "category",
        name: xCols.join(" · "),
        nameTextStyle: { align: "left" },
        data: sorted.map((r) => formatX(r, xCols)),
        inverse: true,
      },
      series: [
        {
          name: primary,
          type: "bar",
          barMaxWidth: 24,
          label: { show: true, position: "right" },
          data: sorted.map((r) => Math.round(toNum(r[primary]) * 100) / 100),
        },
      ],
    };
  }

  if (mode === "pareto") {
    const sorted = [...rows]
      .filter((r) => toNum(r[primary]) >= 0)
      .sort((a, b) => toNum(b[primary]) - toNum(a[primary]));
    const total = sorted.reduce((acc, r) => acc + toNum(r[primary]), 0);
    if (sorted.length < 2 || total <= 0) return null;
    const topRows = sorted.slice(0, 12);
    let cum = 0;
    const cumPcts = topRows.map((r) => {
      cum += toNum(r[primary]);
      return Math.round((cum / total) * 10000) / 100;
    });
    return {
      title: {
        text: title,
        left: "left",
        ...(sorted.length > 12 ? { subtext: `帕累托展示前 12 项（共 ${sorted.length} 项）` } : {}),
      },
      tooltip: { trigger: "axis" },
      legend: { data: [primary, "累计占比 (%)"], top: "bottom" },
      grid: { left: "4%", right: "5%", top: 66, bottom: 52, containLabel: true },
      xAxis: {
        type: "category",
        name: xCols.join(" · "),
        data: topRows.map((r) => formatX(r, xCols)),
        axisLabel: { interval: 0, rotate: topRows.length >= 6 ? 22 : 0 },
      },
      yAxis: [
        { type: "value", name: primary, nameTextStyle: { align: "left" } },
        { type: "value", name: "累计占比 (%)", min: 0, max: 100, nameTextStyle: { align: "right" } },
      ],
      series: [
        {
          name: primary,
          type: "bar",
          barMaxWidth: 32,
          yAxisIndex: 0,
          data: topRows.map((r) => Math.round(toNum(r[primary]) * 100) / 100),
        },
        {
          name: "累计占比 (%)",
          type: "line",
          smooth: true,
          yAxisIndex: 1,
          data: cumPcts,
          markLine: {
            silent: true,
            lineStyle: { type: "dashed", color: "#f43f5e" },
            data: [{ yAxis: 80, name: "80% 帕累托线" }],
          },
        },
      ],
    };
  }

  if (mode === "scatter" && numCols.length >= 2) {
    const rateCol = numCols.find((c) => RATE_LIKE_RE.test(c));
    const amtCol = numCols.find((c) => !RATE_LIKE_RE.test(c));
    const xCol = amtCol && rateCol ? amtCol : numCols[0];
    const yCol = amtCol && rateCol ? rateCol : numCols[1];
    const sizeCol = numCols.find((c) => c !== xCol && c !== yCol);
    const plotRows = rows.slice(0, 40);
    const xs = plotRows.map((r) => Math.round(toNum(r[xCol]) * 100) / 100);
    const ys = plotRows.map((r) => Math.round(toNum(r[yCol]) * 100) / 100);
    const sizes = sizeCol ? plotRows.map((r) => Math.max(0, toNum(r[sizeCol]))) : [];
    const sMin = sizes.length ? Math.min(...sizes) : 0;
    const sMax = sizes.length ? Math.max(...sizes) : 0;
    const xMed = Math.round(median(xs) * 100) / 100;
    const yMed = Math.round(median(ys) * 100) / 100;

    return {
      title: {
        text: title,
        left: "left",
        subtext: `虚线为中位数四象限分割（${xCol}=${xMed}，${yCol}=${yMed}）`,
      },
      tooltip: { trigger: "item" },
      grid: { left: "4%", right: "6%", top: 66, bottom: 44, containLabel: true },
      xAxis: {
        type: "value",
        name: xCol,
        nameLocation: "middle",
        nameGap: 26,
        splitLine: { lineStyle: { type: "dashed" } },
      },
      yAxis: {
        type: "value",
        name: yCol,
        nameTextStyle: { align: "left" },
        splitLine: { lineStyle: { type: "dashed" } },
      },
      series: [
        {
          name: `${xCol} vs ${yCol}`,
          type: "scatter",
          data: plotRows.map((r, idx) => ({
            name: formatX(r, xCols),
            value: [xs[idx], ys[idx], sizeCol ? Math.round(toNum(r[sizeCol]) * 100) / 100 : 1],
            symbolSize:
              sizeCol && sMax > sMin
                ? Math.round((10 + ((sizes[idx] - sMin) / (sMax - sMin)) * 24) * 10) / 10
                : 14,
          })),
          label: {
            show: plotRows.length <= 18,
            position: "top",
            formatter: "{b}",
            fontSize: 10,
          },
          markLine: {
            silent: true,
            lineStyle: { type: "dashed", color: "#94a3b8" },
            data: [
              { xAxis: xMed, name: `${xCol}中位数` },
              { yAxis: yMed, name: `${yCol}中位数` },
            ],
          },
        },
      ],
    };
  }

  if (mode === "heatmap" && xCols.length >= 2) {
    const xKey = xCols[0];
    const yKey = xCols[1];
    const isRate = RATE_LIKE_RE.test(primary);
    const agg = new Map<string, number[]>();
    const xTotals = new Map<string, number>();
    const yTotals = new Map<string, number>();
    for (const r of rows) {
      const xv = String(r[xKey] ?? "未知").trim() || "未知";
      const yv = String(r[yKey] ?? "未知").trim() || "未知";
      const v = toNum(r[primary]);
      const pairKey = `${xv}\u0000${yv}`;
      const list = agg.get(pairKey) || [];
      list.push(v);
      agg.set(pairKey, list);
      xTotals.set(xv, (xTotals.get(xv) || 0) + v);
      yTotals.set(yv, (yTotals.get(yv) || 0) + v);
    }
    const xVals = [...xTotals.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 12)
      .map(([k]) => k);
    const yVals = [...yTotals.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 12)
      .map(([k]) => k);

    const dataPts: Array<[number, number, number]> = [];
    const nums: number[] = [];
    xVals.forEach((xv, xi) => {
      yVals.forEach((yv, yi) => {
        const vals = agg.get(`${xv}\u0000${yv}`);
        if (!vals) return;
        const val = isRate
          ? Math.round((vals.reduce((a, b) => a + b, 0) / vals.length) * 100) / 100
          : Math.round(vals.reduce((a, b) => a + b, 0) * 100) / 100;
        dataPts.push([xi, yi, val]);
        nums.push(val);
      });
    });
    if (!dataPts.length) return null;
    const vmin = Math.min(...nums);
    const vmax = Math.max(vmin + 1, Math.max(...nums));
    const isWarm = /refund|退款/i.test(primary);

    return {
      title: { text: title, left: "left" },
      tooltip: { position: "top" },
      grid: { left: "4%", right: "4%", top: 48, bottom: 62, containLabel: true },
      xAxis: {
        type: "category",
        name: xKey,
        data: xVals,
        splitArea: { show: true },
        axisLabel: { interval: 0, rotate: xVals.length >= 6 ? 22 : 0 },
      },
      yAxis: { type: "category", data: yVals, splitArea: { show: true } },
      visualMap: {
        min: Math.round(vmin * 100) / 100,
        max: Math.round(vmax * 100) / 100,
        calculable: true,
        orient: "horizontal",
        left: "center",
        bottom: 0,
        inRange: {
          color: isWarm
            ? ["#fff7ed", "#fdba74", "#ea580c", "#b91c1c"]
            : ["#eef2ff", "#818cf8", "#4f46e5", "#312e81"],
        },
      },
      series: [
        {
          name: primary,
          type: "heatmap",
          data: dataPts,
          label: { show: xVals.length * yVals.length <= 64 },
        },
      ],
    };
  }

  if (mode === "stacked_bar") {
    if (xCols.length >= 2) {
      const xKey = xCols[0];
      const sKey = xCols[1];
      const periods = sortPeriodsNaturally([
        ...new Set(rows.map((r) => String(r[xKey] ?? "").trim()).filter(Boolean)),
      ]).slice(0, 14);
      const seriesTotals = new Map<string, number>();
      const pivot = new Map<string, Map<string, number>>();
      for (const r of rows) {
        const xv = String(r[xKey] ?? "").trim();
        const sv = String(r[sKey] ?? "未知").trim() || "未知";
        const val = toNum(r[primary]);
        if (!xv) continue;
        seriesTotals.set(sv, (seriesTotals.get(sv) || 0) + val);
        const inner = pivot.get(sv) || new Map<string, number>();
        inner.set(xv, (inner.get(xv) || 0) + val);
        pivot.set(sv, inner);
      }
      const topSeries = [...seriesTotals.entries()]
        .sort((a, b) => b[1] - a[1])
        .slice(0, 8)
        .map(([k]) => k);
      if (topSeries.length >= 2 && periods.length >= 2) {
        return {
          title: { text: title, left: "left" },
          tooltip: { trigger: "axis" },
          legend: { type: "scroll", data: topSeries, top: "bottom" },
          grid: { left: "4%", right: "4%", top: 66, bottom: 52, containLabel: true },
          xAxis: { type: "category", name: xKey, data: periods },
          yAxis: { type: "value", name: primary, nameTextStyle: { align: "left" } },
          series: topSeries.map((sName) => ({
            name: sName,
            type: "bar",
            stack: "total",
            barMaxWidth: 34,
            data: periods.map((p) => Math.round((pivot.get(sName)?.get(p) || 0) * 100) / 100),
          })),
        };
      }
    }
    const additive = numCols.filter((c) => !RATE_LIKE_RE.test(c));
    const selected = (additive.length >= 2 ? additive : numCols).slice(0, 4);
    const plotRows = rows.slice(0, 12);
    return {
      title: { text: title, left: "left" },
      tooltip: { trigger: "axis" },
      legend: { type: "scroll", data: selected, top: "bottom" },
      grid: { left: "4%", right: "4%", top: 66, bottom: 52, containLabel: true },
      xAxis: {
        type: "category",
        name: xCols.join(" · "),
        data: plotRows.map((r) => formatX(r, xCols)),
        axisLabel: { interval: 0, rotate: plotRows.length >= 6 ? 22 : 0 },
      },
      yAxis: { type: "value" },
      series: selected.map((m) => ({
        name: m,
        type: "bar",
        stack: "total",
        barMaxWidth: 34,
        data: plotRows.map((r) => Math.round(toNum(r[m]) * 100) / 100),
      })),
    };
  }

  if (mode === "waterfall") {
    const plotRows = rows.slice(0, 12);
    const deltaCol =
      numCols.find((c) => /delta|diff|change|增减|变动|净增/i.test(c)) || primary;
    const labels = [...plotRows.map((r) => formatX(r, xCols)), "合计"];
    const assist: Array<number | string> = [];
    const posVals: Array<number | string> = [];
    const negVals: Array<number | string> = [];
    const totalVals: Array<number | string> = [];
    let running = 0;

    for (const r of plotRows) {
      const val = Math.round(toNum(r[deltaCol]) * 100) / 100;
      if (val >= 0) {
        assist.push(Math.round(running * 100) / 100);
        posVals.push(val);
        negVals.push("-");
        totalVals.push("-");
      } else {
        assist.push(Math.round((running + val) * 100) / 100);
        posVals.push("-");
        negVals.push(Math.abs(val));
        totalVals.push("-");
      }
      running += val;
    }
    assist.push(0);
    posVals.push("-");
    negVals.push("-");
    totalVals.push(Math.round(running * 100) / 100);

    const series: Array<Record<string, unknown>> = [
      {
        name: "辅助基线",
        type: "bar",
        stack: "waterfall",
        silent: true,
        itemStyle: { borderColor: "transparent", color: "transparent" },
        emphasis: { itemStyle: { borderColor: "transparent", color: "transparent" } },
        data: assist,
      },
      {
        name: "正向增量",
        type: "bar",
        stack: "waterfall",
        barMaxWidth: 34,
        itemStyle: { color: "#10b981" },
        label: { show: true, position: "top" },
        data: posVals,
      },
    ];
    const legendNames = ["正向增量"];
    if (negVals.some((v) => v !== "-")) {
      series.push({
        name: "负向影响",
        type: "bar",
        stack: "waterfall",
        barMaxWidth: 34,
        itemStyle: { color: "#f43f5e" },
        label: { show: true, position: "bottom" },
        data: negVals,
      });
      legendNames.push("负向影响");
    }
    series.push({
      name: "汇总",
      type: "bar",
      stack: "waterfall",
      barMaxWidth: 34,
      itemStyle: { color: "#4f46e5" },
      label: { show: true, position: "top" },
      data: totalVals,
    });
    legendNames.push("汇总");

    return {
      title: { text: title, left: "left" },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      legend: { data: legendNames, top: "bottom" },
      grid: { left: "4%", right: "4%", top: 66, bottom: 52, containLabel: true },
      xAxis: {
        type: "category",
        name: xCols.join(" · "),
        data: labels,
        axisLabel: { interval: 0, rotate: labels.length >= 6 ? 22 : 0 },
      },
      yAxis: { type: "value", name: deltaCol, nameTextStyle: { align: "left" } },
      series,
    };
  }

  // Fallback for "bar" and "line"
  const plotRows = rows.slice(0, 12);
  const xLabels = plotRows.map((r) => formatX(r, xCols));
  const selected = numCols.slice(0, 3);
  return {
    title: {
      text: title,
      left: "left",
      ...(rows.length > 12 ? { subtext: `展示前 12 项（共 ${rows.length} 项）` } : {}),
    },
    tooltip: { trigger: "axis" },
    legend: selected.length > 1 ? { data: selected, top: "bottom" } : undefined,
    grid: {
      left: "4%",
      right: "4%",
      top: rows.length > 12 ? 86 : 66,
      bottom: selected.length > 1 ? 52 : 44,
      containLabel: true,
    },
    xAxis: {
      type: "category",
      name: xCols.join(" · "),
      data: xLabels,
      boundaryGap: mode !== "line",
      axisLabel: { interval: 0, rotate: plotRows.length >= 6 ? 22 : 0 },
    },
    yAxis: { type: "value" },
    series: selected.map((m) => ({
      name: m,
      type: mode === "line" ? "line" : "bar",
      smooth: mode === "line",
      data: plotRows.map((r) => Math.round(toNum(r[m]) * 100) / 100),
    })),
  };
}
