import { formatBilingualLabel } from "./labels";
import { applyChartPalette, type ChartThemePref } from "./chartThemes";

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function estimateLabelUnits(text: string): number {
  let units = 0;
  for (const ch of text) {
    units += /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/.test(ch) ? 1.7 : 1;
  }
  return units;
}

export function extractCategoryLabels(option: Record<string, unknown>): string[] {
  if (!isRecord(option.xAxis) || option.xAxis.type !== "category") return [];
  if (!Array.isArray(option.xAxis.data)) return [];
  return option.xAxis.data.map((d) => String(d ?? ""));
}

export function hasBottomLegend(option: Record<string, unknown>): boolean {
  const legend = option.legend;
  if (!isRecord(legend)) return false;
  if (legend.show === false) return false;
  if (legend.top === "bottom" || legend.bottom !== undefined) return true;
  return Array.isArray(legend.data) && legend.data.length > 0 && legend.top === undefined;
}

const NON_TOGGLE_SERIES_TYPES = new Set([
  "pie",
  "funnel",
  "radar",
  "sankey",
  "treemap",
  "sunburst",
  "gauge",
  "heatmap",
  "scatter",
]);

export function extractToggleableSeriesNames(option: Record<string, unknown>): string[] {
  if (!Array.isArray(option.series)) return [];
  const names: string[] = [];
  for (const item of option.series) {
    if (!isRecord(item)) continue;
    const stype = String(item.type || "");
    if (NON_TOGGLE_SERIES_TYPES.has(stype)) return [];
    const rawName = typeof item.name === "string" ? item.name.trim() : "";
    if (!rawName || rawName === "辅助基线") continue;
    if (!names.includes(rawName)) names.push(rawName);
  }
  return names.length >= 2 ? names : [];
}

export function filterOptionSeries(
  option: Record<string, unknown>,
  hiddenRawNames: Set<string>
): Record<string, unknown> {
  if (hiddenRawNames.size === 0 || !Array.isArray(option.series)) return option;
  const keptSeries = option.series.filter((item) => {
    if (!isRecord(item)) return true;
    const rawName = typeof item.name === "string" ? item.name.trim() : "";
    if (!rawName || rawName === "辅助基线") return true;
    return !hiddenRawNames.has(rawName);
  });
  if (keptSeries.length === 0) return option;
  const nextOption: Record<string, unknown> = { ...option, series: keptSeries };
  if (isRecord(option.legend) && Array.isArray(option.legend.data)) {
    nextOption.legend = {
      ...option.legend,
      data: option.legend.data.filter((d) =>
        typeof d === "string" ? !hiddenRawNames.has(d.trim()) : true
      ),
    };
  }
  return nextOption;
}

export function buildRenderOption(
  option: Record<string, unknown>,
  containerWidth: number,
  opts?: {
    forExport?: boolean;
    exportTitle?: string;
    exportSubtext?: string;
    themePref?: ChartThemePref;
    darkMode?: boolean;
  }
): {
  renderOption: Record<string, unknown>;
  headerTitle: string;
  headerSubtext: string;
  xAxisLabel: string;
  extraHeightMode: "normal" | "tall" | "xtall";
} {
  const titleObj = isRecord(option.title) ? option.title : undefined;
  const headerTitle =
    typeof titleObj?.text === "string" && titleObj.text.trim() ? titleObj.text.trim() : "";
  const headerSubtext =
    typeof titleObj?.subtext === "string" && titleObj.subtext.trim() ? titleObj.subtext.trim() : "";

  const forExport = Boolean(opts?.forExport);
  const renderOption: Record<string, unknown> = {
    ...option,
    ...(forExport ? { animation: false } : {}),
    title:
      forExport && (opts?.exportTitle || headerTitle)
        ? {
            show: true,
            text: opts?.exportTitle || headerTitle,
            subtext: opts?.exportSubtext || headerSubtext || undefined,
            left: 20,
            top: 14,
            textStyle: { fontSize: 16, fontWeight: 600, color: "#0f172a" },
            subtextStyle: { fontSize: 12, color: "#64748b" },
          }
        : { show: false },
  };

  const series = Array.isArray(option.series)
    ? option.series.map((s) => {
        if (!isRecord(s)) return s;
        if (typeof s.name === "string" && s.name.trim()) {
          return { ...s, name: formatBilingualLabel(s.name) };
        }
        return s;
      })
    : [];
  renderOption.series = series;

  if (isRecord(option.legend) && Array.isArray(option.legend.data)) {
    renderOption.legend = {
      ...option.legend,
      data: option.legend.data.map((item) =>
        typeof item === "string" ? formatBilingualLabel(item) : item
      ),
    };
  }

  if (Array.isArray(option.yAxis)) {
    renderOption.yAxis = option.yAxis.map((axis) =>
      isRecord(axis) && typeof axis.name === "string" && axis.name.trim()
        ? { ...axis, name: formatBilingualLabel(axis.name) }
        : axis
    );
  } else if (
    isRecord(option.yAxis) &&
    typeof option.yAxis.name === "string" &&
    option.yAxis.name.trim()
  ) {
    renderOption.yAxis = {
      ...option.yAxis,
      name: formatBilingualLabel(option.yAxis.name),
    };
  }
  const isNoGrid = series.some(
    (s) =>
      isRecord(s) &&
      ["pie", "funnel", "radar", "sankey", "treemap", "sunburst", "gauge"].includes(
        String(s.type || "")
      )
  );
  const isHeatmap = series.some((s) => isRecord(s) && s.type === "heatmap");
  const isScatter = series.some((s) => isRecord(s) && s.type === "scatter");

  let extraHeightMode: "normal" | "tall" | "xtall" = "normal";
  let xAxisLabel = "";
  let hasValueXAxisName = false;

  if (!isNoGrid && option.xAxis) {
    let isRotated = false;
    let computedGridLeft: number | string = "3%";

    if (isScatter && isRecord(renderOption.tooltip) && !renderOption.tooltip.formatter) {
      const xName =
        isRecord(option.xAxis) && typeof option.xAxis.name === "string" ? option.xAxis.name : "X";
      const yName =
        isRecord(option.yAxis) && typeof option.yAxis.name === "string" ? option.yAxis.name : "Y";
      renderOption.tooltip = {
        ...renderOption.tooltip,
        formatter: (params: unknown) => {
          if (!isRecord(params)) return "";
          const name = typeof params.name === "string" ? params.name : "";
          const val = Array.isArray(params.value) ? params.value : [];
          return `${name}<br/>${xName}: ${val[0] ?? ""}<br/>${yName}: ${val[1] ?? ""}`;
        },
      };
    }

    if (isRecord(option.xAxis)) {
      const xAxis = { ...option.xAxis };
      if (typeof xAxis.name === "string" && xAxis.name.trim()) {
        const formattedAxisName = formatBilingualLabel(xAxis.name);
        if (xAxis.type === "category") {
          xAxisLabel = formattedAxisName;
          delete xAxis.name;
          delete xAxis.nameLocation;
          delete xAxis.nameGap;
        } else {
          xAxis.name = formattedAxisName;
          hasValueXAxisName = true;
        }
      }
      const labels = Array.isArray(xAxis.data) ? xAxis.data.map((d) => String(d ?? "")) : [];
      const hasComposite = labels.some((lbl) => lbl.includes(" · "));

      if (xAxis.type === "category" && labels.length > 0) {
        const existingLabel = isRecord(xAxis.axisLabel) ? { ...xAxis.axisLabel } : {};
        delete existingLabel.overflow;
        delete existingLabel.width;

        const maxDisplayUnits = Math.max(
          ...labels.map((lbl) => {
            if (!lbl.includes(" · ")) return estimateLabelUnits(lbl);
            const parts = lbl
              .split(" · ")
              .map((p) => p.trim())
              .filter(Boolean);
            return Math.max(
              estimateLabelUnits(parts.join("·")),
              ...parts.map((p) => estimateLabelUnits(p))
            );
          }),
          1
        );
        const usableWidth = Math.max(240, containerWidth - 96);
        const slotWidth = usableWidth / Math.max(labels.length, 1);

        const twoLineUnits = hasComposite
          ? Math.max(
              ...labels.map((lbl) => {
                const parts = lbl
                  .split(" · ")
                  .map((p) => p.trim())
                  .filter(Boolean);
                if (parts.length <= 1) return estimateLabelUnits(lbl);
                return Math.max(
                  estimateLabelUnits(parts[0]),
                  estimateLabelUnits(parts.slice(1).join(" · "))
                );
              }),
              1
            )
          : maxDisplayUnits;

        const horizontalFits = slotWidth >= twoLineUnits * 7.5 + 14;
        const formattedLabels = labels.map((lbl) => lbl.replace(/\s*·\s*/g, "·"));
        const singleLineUnits = Math.max(
          ...formattedLabels.map((lbl) => estimateLabelUnits(lbl)),
          1
        );

        let rotateDeg = 0;
        let labelFontSize = forExport ? 12 : 11;

        if (horizontalFits) {
          isRotated = false;
          rotateDeg = 0;
          xAxis.axisLabel = {
            ...existingLabel,
            rotate: 0,
            interval: 0,
            hideOverlap: true,
            fontSize: labelFontSize,
            lineHeight: forExport ? 16 : 14,
            margin: 10,
            formatter: hasComposite
              ? (val: string) => {
                  const parts = String(val ?? "")
                    .split(" · ")
                    .map((p) => p.trim())
                    .filter(Boolean);
                  if (parts.length <= 1) return String(val ?? "");
                  return `${parts[0]}\n${parts.slice(1).join(" · ")}`;
                }
              : existingLabel.formatter,
          };
        } else if (slotWidth >= 26) {
          isRotated = true;
          rotateDeg = singleLineUnits >= 16 ? 45 : 40;
          xAxis.axisLabel = {
            ...existingLabel,
            rotate: rotateDeg,
            interval: 0,
            hideOverlap: true,
            fontSize: labelFontSize,
            lineHeight: forExport ? 15 : 13,
            margin: 10,
            formatter: (val: string) => String(val ?? "").replace(/\s*·\s*/g, "·"),
          };
        } else {
          isRotated = true;
          rotateDeg = 45;
          labelFontSize = 10;
          delete existingLabel.interval;
          xAxis.axisLabel = {
            ...existingLabel,
            rotate: 45,
            hideOverlap: true,
            fontSize: 10,
            lineHeight: 13,
            margin: 10,
            formatter: (val: string) => String(val ?? "").replace(/\s*·\s*/g, "·"),
          };
        }

        if (isRotated && rotateDeg > 0) {
          const rad = (rotateDeg * Math.PI) / 180;
          const charPx = labelFontSize * 0.66;
          let maxLeftOverhang = 0;
          for (let i = 0; i < Math.min(3, formattedLabels.length); i++) {
            const projLeft = estimateLabelUnits(formattedLabels[i]) * charPx * Math.cos(rad);
            const availRightOfYAxis = (i + 0.5) * slotWidth;
            maxLeftOverhang = Math.max(maxLeftOverhang, projLeft - availRightOfYAxis);
          }
          const yAxisBuffer = 36;
          const computedLeft =
            Math.ceil(Math.max(0, maxLeftOverhang - yAxisBuffer)) + (forExport ? 28 : 16);
          const maxAllowedLeft = Math.round(containerWidth * (forExport ? 0.3 : 0.28));
          computedGridLeft = Math.max(forExport ? 36 : 16, Math.min(maxAllowedLeft, computedLeft));

          const maxVerticalDrop = Math.ceil(singleLineUnits * charPx * Math.sin(rad));
          if (maxVerticalDrop >= 115) {
            extraHeightMode = "xtall";
          } else if (singleLineUnits >= 8) {
            extraHeightMode = "tall";
          }
        }
      }
      if (hasValueXAxisName) {
        const axisNameColor = opts?.darkMode && !forExport ? "#94a3b8" : "#64748b";
        const prevNameStyle = isRecord(xAxis.nameTextStyle) ? xAxis.nameTextStyle : {};
        xAxis.nameLocation = xAxis.nameLocation ?? "middle";
        xAxis.nameGap = xAxis.nameGap ?? 26;
        xAxis.nameTextStyle = {
          ...prevNameStyle,
          fontSize: forExport ? 12 : 11,
          color: axisNameColor,
        };
      }
      renderOption.xAxis = xAxis;
    }

    if (forExport && xAxisLabel && isRecord(renderOption.title) && renderOption.title.show === true) {
      const prevSubtext =
        typeof renderOption.title.subtext === "string" ? renderOption.title.subtext.trim() : "";
      const axisText = `横轴：${xAxisLabel}`;
      renderOption.title = {
        ...renderOption.title,
        subtext: prevSubtext ? `${prevSubtext} · ${axisText}` : axisText,
      };
    }

    const existingGrid = isRecord(option.grid) ? option.grid : {};
    const legendAtBottom = hasBottomLegend(option);
    const hasExportSubtext = Boolean(opts?.exportSubtext || headerSubtext || xAxisLabel);
    const topPad = forExport ? (hasExportSubtext ? 86 : 66) : isHeatmap ? 18 : 40;
    let bottomPad = isHeatmap
      ? 62
      : legendAtBottom
        ? isRotated
          ? 48
          : 42
        : isRotated
          ? 20
          : 16;
    if (!isHeatmap && hasValueXAxisName) {
      bottomPad += 20;
      if (legendAtBottom) {
        const baseLegend = isRecord(renderOption.legend)
          ? renderOption.legend
          : isRecord(option.legend)
            ? option.legend
            : undefined;
        if (baseLegend) {
          const nextLegend = { ...baseLegend };
          delete nextLegend.top;
          nextLegend.bottom = 0;
          renderOption.legend = nextLegend;
        }
      }
    }

    renderOption.grid = {
      ...existingGrid,
      left: computedGridLeft,
      right: "4%",
      top: topPad,
      bottom: bottomPad,
      containLabel: true,
    };
  }

  const paletteApplied = opts?.themePref
    ? applyChartPalette(renderOption, opts.themePref)
    : renderOption;

  const finalOption: Record<string, unknown> =
    opts?.darkMode && !forExport
      ? (() => {
          const patchAxis = (axis: unknown): unknown => {
            if (Array.isArray(axis)) return axis.map(patchAxis);
            if (!isRecord(axis)) return axis;
            const prevLabel = isRecord(axis.axisLabel) ? axis.axisLabel : {};
            const prevName = isRecord(axis.nameTextStyle) ? axis.nameTextStyle : {};
            const prevSplit = isRecord(axis.splitLine) ? axis.splitLine : {};
            const prevSplitStyle = isRecord(prevSplit.lineStyle) ? prevSplit.lineStyle : {};
            const prevLine = isRecord(axis.axisLine) ? axis.axisLine : {};
            const prevLineStyle = isRecord(prevLine.lineStyle) ? prevLine.lineStyle : {};
            return {
              ...axis,
              axisLabel: { ...prevLabel, color: "#cbd5e1" },
              nameTextStyle: { ...prevName, color: "#94a3b8" },
              axisLine: { ...prevLine, lineStyle: { ...prevLineStyle, color: "#334155" } },
              splitLine: { ...prevSplit, lineStyle: { ...prevSplitStyle, color: "#1e293b" } },
            };
          };
          const prevLegend = isRecord(paletteApplied.legend) ? paletteApplied.legend : undefined;
          const prevTooltip = isRecord(paletteApplied.tooltip) ? paletteApplied.tooltip : undefined;
          return {
            ...paletteApplied,
            textStyle: {
              ...(isRecord(paletteApplied.textStyle) ? paletteApplied.textStyle : {}),
              color: "#cbd5e1",
            },
            ...(paletteApplied.xAxis ? { xAxis: patchAxis(paletteApplied.xAxis) } : {}),
            ...(paletteApplied.yAxis ? { yAxis: patchAxis(paletteApplied.yAxis) } : {}),
            ...(prevLegend
              ? {
                  legend: {
                    ...prevLegend,
                    textStyle: {
                      ...(isRecord(prevLegend.textStyle) ? prevLegend.textStyle : {}),
                      color: "#cbd5e1",
                    },
                  },
                }
              : {}),
            ...(prevTooltip
              ? {
                  tooltip: {
                    ...prevTooltip,
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    textStyle: {
                      ...(isRecord(prevTooltip.textStyle) ? prevTooltip.textStyle : {}),
                      color: "#e2e8f0",
                    },
                  },
                }
              : {}),
          };
        })()
      : paletteApplied;

  return {
    renderOption: finalOption,
    headerTitle,
    headerSubtext,
    xAxisLabel,
    extraHeightMode,
  };
}
