import { BellRing, Menu, Moon, Search, Sun } from "lucide-react";
import type { UiTheme } from "../lib/uiTheme";

interface MobileHeaderProps {
  activeKbName?: string;
  pendingDraftCount: number;
  unreadAlertCount: number;
  uiTheme: UiTheme;
  onOpenSidebar: () => void;
  onOpenDrafts: () => void;
  onOpenCommandPalette: () => void;
  onOpenAlerts: () => void;
  onToggleTheme: () => void;
}

export function MobileHeader({
  activeKbName,
  pendingDraftCount,
  unreadAlertCount,
  uiTheme,
  onOpenSidebar,
  onOpenDrafts,
  onOpenCommandPalette,
  onOpenAlerts,
  onToggleTheme,
}: MobileHeaderProps) {
  return (
    <header className="flex items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2 lg:hidden">
      <div className="flex min-w-0 items-center gap-2">
        <button
          type="button"
          onClick={onOpenSidebar}
          className="relative shrink-0 rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
          aria-label="打开侧边栏"
        >
          <Menu className="h-5 w-5" />
          {pendingDraftCount + unreadAlertCount > 0 && (
            <span className="absolute -right-0.5 -top-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white">
              {pendingDraftCount + unreadAlertCount}
            </span>
          )}
        </button>
        <div className="min-w-0">
          <div className="text-sm font-semibold leading-tight text-slate-900">
            MetricPilot
          </div>
          {activeKbName && (
            <div className="max-w-[140px] truncate text-[10px] text-slate-500">
              {activeKbName}
            </div>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1.5">
        {pendingDraftCount > 0 && (
          <button
            type="button"
            onClick={onOpenDrafts}
            className="rounded-full bg-rose-500 px-2 py-0.5 text-[10px] font-bold text-white transition hover:bg-rose-600"
          >
            待审 {pendingDraftCount}
          </button>
        )}
        <button
          type="button"
          onClick={onOpenCommandPalette}
          className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          aria-label="搜索命令面板"
          title="搜索 (Ctrl+K)"
        >
          <Search className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={onOpenAlerts}
          className="relative rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          aria-label="阈值告警"
          title="指标阈值告警"
        >
          <BellRing className="h-4 w-4" />
          {unreadAlertCount > 0 && (
            <span className="absolute right-0.5 top-0.5 h-2 w-2 rounded-full bg-rose-500 ring-1 ring-white" />
          )}
        </button>
        <button
          type="button"
          onClick={onToggleTheme}
          className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
          aria-label={uiTheme === "dark" ? "切换浅色模式" : "切换暗色模式"}
          title={uiTheme === "dark" ? "切换浅色模式" : "切换暗色模式"}
        >
          {uiTheme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>
    </header>
  );
}
