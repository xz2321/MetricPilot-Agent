import { useState } from "react";
import { ArrowUp, Database, LayoutDashboard, Plug, RefreshCw, Sparkles, Square } from "lucide-react";

interface ComposerProps {
  kbName: string;
  enabledMcpCount: number;
  streaming: boolean;
  reportMode: boolean;
  bypassCache?: boolean;
  onToggleReportMode: () => void;
  onToggleBypassCache?: () => void;
  onRunAutonomous: (focusQuery: string) => void;
  onSend: (query: string) => void;
  onStop: () => void;
}

export function Composer({
  kbName,
  enabledMcpCount,
  streaming,
  reportMode,
  bypassCache = false,
  onToggleReportMode,
  onToggleBypassCache,
  onRunAutonomous,
  onSend,
  onStop,
}: ComposerProps) {
  const [text, setText] = useState("");

  const submit = () => {
    const trimmed = text.trim();
    if (!trimmed || streaming) return;
    onSend(trimmed);
    setText("");
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <div className="print:hidden border-t border-slate-200 bg-white/95 px-4 py-3 backdrop-blur-xs">
      <div className="mx-auto max-w-4xl">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
            <Database className="h-3 w-3 text-indigo-600" />
            {kbName || "未选择知识库"}
          </span>
          <button
            type="button"
            onClick={onToggleReportMode}
            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-medium transition ${
              reportMode
                ? "border-indigo-500 bg-indigo-600 text-white shadow-2xs"
                : "border-slate-200 bg-white text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
            }`}
            title="开启后将一句话需求自动规划为多卡片可视化经营报表（支持导出 Excel / PDF）"
          >
            <LayoutDashboard className="h-3 w-3" />
            一句话报表{reportMode ? "：已开启" : ""}
          </button>
          <button
            type="button"
            disabled={streaming || !kbName}
            onClick={() => {
              const focus = text.trim();
              onRunAutonomous(focus);
              if (focus) setText("");
            }}
            className="inline-flex items-center gap-1 rounded-full border border-violet-200 bg-violet-50 px-2.5 py-0.5 font-medium text-violet-700 transition hover:border-violet-400 hover:bg-violet-100 disabled:opacity-50"
            title="无需提问：Agent 自主读取当前知识库，完成全局摸底、异常扫描、假设下钻验证并输出带证据链的经营诊断建议"
          >
            <Sparkles className="h-3 w-3" />
            AI 自主体检
          </button>
          {onToggleBypassCache && (
            <button
              type="button"
              onClick={onToggleBypassCache}
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-medium transition ${
                bypassCache
                  ? "border-amber-400 bg-amber-50 text-amber-800"
                  : "border-slate-200 bg-white text-slate-500 hover:border-slate-300 hover:text-slate-700"
              }`}
              title="默认命中短时热点缓存可 0 Token 秒回；开启后本次提问强制重查最新数据"
            >
              <RefreshCw className="h-3 w-3" />
              跳过缓存{bypassCache ? "：已开启" : ""}
            </button>
          )}
          {enabledMcpCount > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-700">
              <Plug className="h-3 w-3" />
              已挂载 {enabledMcpCount} 个 MCP 工具
            </span>
          )}
        </div>

        <div className="flex items-end gap-2 rounded-2xl border border-slate-300 bg-white p-2 shadow-xs focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/15">
          <textarea
            rows={2}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              reportMode
                ? "输入一句话报表需求（例如：生成2025年全渠道零售经营复盘报表）... Enter 生成"
                : "输入业务问题（支持趋势分析、原因拆解、多轮追问）... Enter 发送，Shift+Enter 换行"
            }
            className="max-h-40 flex-1 resize-none bg-transparent px-2 py-1 text-sm text-slate-900 outline-none placeholder:text-slate-400"
          />

          {streaming ? (
            <button
              type="button"
              onClick={onStop}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-rose-600 text-white transition hover:bg-rose-500"
              title="停止生成"
            >
              <Square className="h-4 w-4 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              disabled={!text.trim()}
              onClick={submit}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-white transition hover:bg-indigo-500 disabled:bg-slate-200 disabled:text-slate-400"
              title="发送问题"
            >
              <ArrowUp className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
