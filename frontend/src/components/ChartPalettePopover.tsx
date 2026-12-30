import { Check } from "lucide-react";
import {
  CHART_PALETTES,
  saveDefaultChartTheme,
  type ChartThemePref,
} from "../lib/chartThemes";

interface ChartPalettePopoverProps {
  activeTheme: ChartThemePref;
  globalTheme: ChartThemePref;
  localOverride: ChartThemePref | null;
  customHex: string;
  onSelectLocal: (pref: ChartThemePref | null) => void;
  onSaveGlobal: (pref: ChartThemePref) => void;
  onClose: () => void;
}

export function ChartPalettePopover({
  activeTheme,
  globalTheme,
  localOverride,
  customHex,
  onSelectLocal,
  onSaveGlobal,
  onClose,
}: ChartPalettePopoverProps) {
  return (
    <div
      className="absolute right-0 top-full z-30 mt-1.5 w-64 rounded-xl border border-slate-200 bg-white p-3 shadow-xl"
      onClick={(e) => e.stopPropagation()}
    >
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-800">图表配色</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500">
          {localOverride ? "仅当前图" : "全局默认"}
        </span>
      </div>
      <div className="space-y-1">
        {CHART_PALETTES.map((pal) => {
          const isSelected = activeTheme.id === pal.id;
          return (
            <button
              key={pal.id}
              type="button"
              onClick={() => onSelectLocal({ id: pal.id })}
              className={`flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-left text-xs transition ${
                isSelected
                  ? "bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200"
                  : "text-slate-700 hover:bg-slate-50"
              }`}
            >
              <span className="flex items-center gap-1.5 font-medium">
                {pal.label}
                {isSelected && <Check className="h-3 w-3 text-indigo-600" />}
              </span>
              <span className="flex items-center gap-1">
                {pal.colors.slice(0, 5).map((c) => (
                  <span
                    key={c}
                    className="h-3 w-3 rounded-full ring-1 ring-black/10"
                    style={{ backgroundColor: c }}
                  />
                ))}
              </span>
            </button>
          );
        })}
      </div>

      <div className="mt-2.5 flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50/70 px-2.5 py-1.5">
        <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-700">
          <input
            type="color"
            value={customHex}
            onChange={(e) => onSelectLocal({ id: "custom", customColor: e.target.value })}
            className="h-5 w-6 cursor-pointer rounded border-0 bg-transparent p-0"
            aria-label="自定义主色"
          />
          <span className="font-medium">自定义主色</span>
        </label>
        <span className="font-mono text-[11px] text-slate-500">{customHex}</span>
      </div>

      <div className="mt-2.5 flex items-center justify-between gap-2 border-t border-slate-100 pt-2">
        <button
          type="button"
          onClick={() => {
            saveDefaultChartTheme(activeTheme);
            onSaveGlobal(activeTheme);
            onClose();
          }}
          className="flex-1 rounded-lg bg-slate-900 px-2 py-1.5 text-[11px] font-medium text-white transition hover:bg-slate-800"
        >
          设为全局默认
        </button>
        {(activeTheme.id !== "default" || localOverride !== null) && (
          <button
            type="button"
            onClick={() => {
              if (globalTheme.id === "default") {
                onSelectLocal(null);
              } else {
                onSelectLocal({ id: "default" });
              }
            }}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
          >
            恢复默认
          </button>
        )}
      </div>
    </div>
  );
}
