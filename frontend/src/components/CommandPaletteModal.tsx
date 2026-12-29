import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  BellRing,
  Bookmark,
  BookOpen,
  Code2,
  CornerDownLeft,
  Database,
  KeyRound,
  MessageSquare,
  MessageSquarePlus,
  Moon,
  Search,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Sun,
  X,
} from "lucide-react";
import type { KnowledgeBaseSummary, SavedReportSummary, SessionSummary } from "../types/api";
import type { UiTheme } from "../lib/uiTheme";

interface PaletteItem {
  id: string;
  group: string;
  label: string;
  sub?: string;
  icon: ReactNode;
  onSelect: () => void;
}

interface CommandPaletteModalProps {
  open: boolean;
  onClose: () => void;
  sessions: SessionSummary[];
  savedReports: SavedReportSummary[];
  knowledgeBases: KnowledgeBaseSummary[];
  uiTheme: UiTheme;
  isAdmin: boolean;
  onNewChat: () => void;
  onSelectSession: (id: string) => void;
  onSelectSavedReport: (id: string) => void;
  onSelectKb: (id: string) => void;
  onToggleReportMode: () => void;
  onOpenDataHub: () => void;
  onOpenMetricCatalog?: () => void;
  onOpenMetricAlerts?: () => void;
  onOpenSqlWorkbench?: () => void;
  onOpenPreferences?: () => void;
  onOpenApiKeys?: () => void;
  onToggleTheme: () => void;
  onOpenAdmin?: () => void;
}

export function CommandPaletteModal({
  open,
  onClose,
  sessions,
  savedReports,
  knowledgeBases,
  uiTheme,
  isAdmin,
  onNewChat,
  onSelectSession,
  onSelectSavedReport,
  onSelectKb,
  onToggleReportMode,
  onOpenDataHub,
  onOpenMetricCatalog,
  onOpenMetricAlerts,
  onOpenSqlWorkbench,
  onOpenPreferences,
  onOpenApiKeys,
  onToggleTheme,
  onOpenAdmin,
}: CommandPaletteModalProps) {
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const q = query.trim().toLowerCase();
    const all: PaletteItem[] = [
      {
        id: "act-new",
        group: "快捷操作",
        label: "新建分析对话",
        icon: <MessageSquarePlus className="h-3.5 w-3.5 text-indigo-600" />,
        onSelect: () => {
          onNewChat();
          onClose();
        },
      },
      {
        id: "act-report-mode",
        group: "快捷操作",
        label: "切换「一句话报表」模式",
        icon: <Sparkles className="h-3.5 w-3.5 text-violet-600" />,
        onSelect: () => {
          onToggleReportMode();
          onClose();
        },
      },
      {
        id: "act-data-hub",
        group: "快捷操作",
        label: "打开数据中心（上传 / 外库 / ER 图）",
        icon: <Database className="h-3.5 w-3.5 text-emerald-600" />,
        onSelect: () => {
          onOpenDataHub();
          onClose();
        },
      },
      ...(onOpenMetricCatalog
        ? [
            {
              id: "act-catalog",
              group: "快捷操作",
              label: "浏览指标字典与数据目录",
              icon: <BookOpen className="h-3.5 w-3.5 text-sky-600" />,
              onSelect: () => {
                onOpenMetricCatalog();
                onClose();
              },
            },
          ]
        : []),
      ...(onOpenMetricAlerts
        ? [
            {
              id: "act-alerts",
              group: "快捷操作",
              label: "打开自定义指标阈值告警（主动盯盘）",
              icon: <BellRing className="h-3.5 w-3.5 text-amber-600" />,
              onSelect: () => {
                onOpenMetricAlerts();
                onClose();
              },
            },
          ]
        : []),
      ...(onOpenSqlWorkbench
        ? [
            {
              id: "act-sql-wb",
              group: "快捷操作",
              label: "打开轻量 SQL 工作台",
              icon: <Code2 className="h-3.5 w-3.5 text-violet-600" />,
              onSelect: () => {
                onOpenSqlWorkbench();
                onClose();
              },
            },
          ]
        : []),
      ...(onOpenPreferences
        ? [
            {
              id: "act-prefs",
              group: "快捷操作",
              label: "个人分析偏好记忆设置",
              icon: <SlidersHorizontal className="h-3.5 w-3.5 text-indigo-600" />,
              onSelect: () => {
                onOpenPreferences();
                onClose();
              },
            },
          ]
        : []),
      ...(onOpenApiKeys
        ? [
            {
              id: "act-apikeys",
              group: "快捷操作",
              label: "开放 API Key 与群机器人双向问数",
              icon: <KeyRound className="h-3.5 w-3.5 text-orange-600" />,
              onSelect: () => {
                onOpenApiKeys();
                onClose();
              },
            },
          ]
        : []),
      {
        id: "act-theme",
        group: "快捷操作",
        label: uiTheme === "dark" ? "切换到浅色模式" : "切换到暗色模式",
        icon:
          uiTheme === "dark" ? (
            <Sun className="h-3.5 w-3.5 text-amber-500" />
          ) : (
            <Moon className="h-3.5 w-3.5 text-slate-600" />
          ),
        onSelect: () => {
          onToggleTheme();
          onClose();
        },
      },
    ];
    if (isAdmin && onOpenAdmin) {
      all.push({
        id: "act-admin",
        group: "快捷操作",
        label: "打开管理后台",
        icon: <Shield className="h-3.5 w-3.5 text-indigo-600" />,
        onSelect: () => {
          onOpenAdmin();
          onClose();
        },
      });
    }

    for (const r of savedReports) {
      all.push({
        id: `rep-${r.id}`,
        group: "常用报表与看板",
        label: r.title,
        sub: `${r.kb_name || r.knowledge_base_id} · ${r.section_count} 张卡`,
        icon: <Bookmark className="h-3.5 w-3.5 text-indigo-500" />,
        onSelect: () => {
          onSelectSavedReport(r.id);
          onClose();
        },
      });
    }
    for (const kb of knowledgeBases) {
      all.push({
        id: `kb-${kb.id}`,
        group: "切换知识库",
        label: kb.name,
        sub: `${kb.table_count} 表 · ${kb.dialect}`,
        icon: <Database className="h-3.5 w-3.5 text-sky-600" />,
        onSelect: () => {
          onSelectKb(kb.id);
          onClose();
        },
      });
    }
    for (const s of sessions.slice(0, 30)) {
      all.push({
        id: `sess-${s.id}`,
        group: "历史会话",
        label: s.title,
        sub: s.updated_at ? new Date(s.updated_at).toLocaleString() : "",
        icon: <MessageSquare className="h-3.5 w-3.5 text-slate-400" />,
        onSelect: () => {
          onSelectSession(s.id);
          onClose();
        },
      });
    }

    if (!q) return all.slice(0, 24);
    return all
      .filter(
        (item) =>
          item.label.toLowerCase().includes(q) ||
          (item.sub || "").toLowerCase().includes(q) ||
          item.group.toLowerCase().includes(q)
      )
      .slice(0, 24);
  }, [
    query,
    savedReports,
    sessions,
    knowledgeBases,
    uiTheme,
    isAdmin,
    onNewChat,
    onToggleReportMode,
    onOpenDataHub,
    onOpenMetricCatalog,
    onOpenMetricAlerts,
    onToggleTheme,
    onOpenAdmin,
    onSelectSavedReport,
    onSelectKb,
    onSelectSession,
    onClose,
  ]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  if (!open) return null;

  const grouped = new Map<string, Array<{ item: PaletteItem; flatIdx: number }>>();
  items.forEach((item, idx) => {
    const arr = grouped.get(item.group) ?? [];
    arr.push({ item, flatIdx: idx });
    grouped.set(item.group, arr);
  });

  return (
    <div
      className="fixed inset-0 z-[70] flex items-start justify-center bg-slate-900/45 px-4 pt-[12vh] backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 border-b border-slate-200 px-4 py-3">
          <Search className="h-4 w-4 shrink-0 text-slate-400" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                onClose();
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIdx((i) => Math.min(items.length - 1, i + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIdx((i) => Math.max(0, i - 1));
              } else if (e.key === "Enter" && items[activeIdx]) {
                e.preventDefault();
                items[activeIdx].onSelect();
              }
            }}
            placeholder="搜索历史会话、常用报表、知识库或快捷操作..."
            className="w-full bg-transparent text-sm text-slate-900 outline-none placeholder:text-slate-400"
          />
          <button
            type="button"
            onClick={onClose}
            className="shrink-0 rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-500 transition hover:bg-slate-100 hover:text-slate-700"
            title="按 ESC 或点击关闭"
          >
            ESC
          </button>
          <button
            type="button"
            onClick={onClose}
            className="shrink-0 rounded-lg p-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭搜索面板"
            title="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-96 overflow-y-auto p-2">
          {items.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">未找到匹配结果</div>
          ) : (
            Array.from(grouped.entries()).map(([group, entries]) => (
              <div key={group} className="mb-2 last:mb-0">
                <div className="px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  {group}
                </div>
                {entries.map(({ item, flatIdx }) => (
                  <button
                    key={item.id}
                    type="button"
                    onMouseEnter={() => setActiveIdx(flatIdx)}
                    onClick={item.onSelect}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-xs transition ${
                      flatIdx === activeIdx
                        ? "bg-indigo-50 text-indigo-800"
                        : "text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <span className="shrink-0">{item.icon}</span>
                      <span className="truncate font-medium">{item.label}</span>
                    </span>
                    <span className="flex shrink-0 items-center gap-2 text-[10px] text-slate-400">
                      {item.sub && <span className="max-w-[160px] truncate">{item.sub}</span>}
                      {flatIdx === activeIdx && <CornerDownLeft className="h-3 w-3 text-indigo-500" />}
                    </span>
                  </button>
                ))}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
