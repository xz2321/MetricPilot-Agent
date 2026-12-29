export interface ChartClickDatum {
  name: string;
  seriesName?: string;
  value?: string;
  chartTitle?: string;
}

export interface DrilldownAction {
  key: "reason" | "detail" | "compare";
  label: string;
  prompt: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function formatClickValue(raw: unknown): string | undefined {
  if (raw === null || raw === undefined || raw === "") return undefined;
  if (typeof raw === "number") {
    return Number.isFinite(raw)
      ? raw.toLocaleString("zh-CN", { maximumFractionDigits: 2 })
      : undefined;
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    return trimmed || undefined;
  }
  if (Array.isArray(raw)) {
    const numeric = [...raw]
      .reverse()
      .find((item) => typeof item === "number" && Number.isFinite(item));
    if (typeof numeric === "number") {
      return numeric.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
    }
    const last = raw[raw.length - 1];
    return typeof last === "string" && last.trim() ? last.trim() : undefined;
  }
  if (isRecord(raw) && "value" in raw) {
    return formatClickValue(raw.value);
  }
  return undefined;
}

export function extractChartClickDatum(
  params: unknown,
  chartTitle?: string
): ChartClickDatum | null {
  if (!isRecord(params)) return null;

  const dataObj = isRecord(params.data) ? params.data : undefined;
  const rawName =
    typeof params.name === "string" && params.name.trim()
      ? params.name.trim()
      : typeof dataObj?.name === "string" && dataObj.name.trim()
        ? dataObj.name.trim()
        : "";

  if (!rawName) return null;

  const rawSeries =
    typeof params.seriesName === "string" ? params.seriesName.trim() : "";
  const seriesName =
    rawSeries && !/^series\d+$/i.test(rawSeries) ? rawSeries : undefined;

  const value = formatClickValue(params.value ?? dataObj?.value);
  const cleanTitle = chartTitle?.trim() || undefined;

  return {
    name: rawName,
    ...(seriesName ? { seriesName } : {}),
    ...(value ? { value } : {}),
    ...(cleanTitle ? { chartTitle: cleanTitle } : {}),
  };
}

export function buildDrilldownActions(datum: ChartClickDatum): DrilldownAction[] {
  const titleCtx = datum.chartTitle ? `「${datum.chartTitle}」中` : "";
  const seriesCtx = datum.seriesName ? `（指标：${datum.seriesName}）` : "";
  const subject = `${titleCtx}「${datum.name}」${seriesCtx}`;

  return [
    {
      key: "reason",
      label: "拆解波动原因",
      prompt: `请针对${subject}深入拆解核心波动原因与主要贡献因素，并给出量化结论`,
    },
    {
      key: "detail",
      label: "下钻细粒度明细",
      prompt: `请下钻查看${subject}的下一级维度构成与 Top 明细数据`,
    },
    {
      key: "compare",
      label: "对比均值/同期",
      prompt: `请将${subject}与整体均值及前后周期/同期进行对比分析，指出异常差距`,
    },
  ];
}
