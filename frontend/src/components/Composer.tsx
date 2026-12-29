import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUp,
  AtSign,
  BookmarkPlus,
  Database,
  LayoutDashboard,
  Play,
  Plug,
  RefreshCw,
  Sparkles,
  Square,
  Star,
  Trash2,
  X,
} from "lucide-react";
import {
  applyMentionSelection,
  buildMentionCandidates,
  detectMentionTrigger,
  filterMentionCandidates,
  type MentionCandidate,
  type MentionTrigger,
} from "../lib/composerUtils";
import {
  loadPromptTemplates,
  savePromptTemplates,
  type SavedPromptTemplate,
} from "../lib/storage";
import type { KnowledgeBaseCatalog } from "../types/api";

interface ComposerProps {
  kbId: string;
  kbName: string;
  userId?: string;
  catalog?: KnowledgeBaseCatalog | null;
  draftPrompt?: { text: string; seq: number } | null;
  enabledMcpCount: number;
  streaming: boolean;
  reportMode: boolean;
  bypassCache?: boolean;
  autoRouteKb?: boolean;
  onToggleReportMode: () => void;
  onToggleBypassCache?: () => void;
  onToggleAutoRouteKb?: () => void;
  onRunAutonomous: (focusQuery: string) => void;
  onSend: (query: string) => void;
  onStop: () => void;
}

const MENTION_KIND_META: Record<
  MentionCandidate["kind"],
  { label: string; badgeClass: string }
> = {
  metric: {
    label: "指标",
    badgeClass: "bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200/70",
  },
  table: {
    label: "数据表",
    badgeClass: "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200/70",
  },
  column: {
    label: "字段",
    badgeClass: "bg-slate-100 text-slate-600 ring-1 ring-slate-200/70",
  },
};

export function Composer({
  kbId,
  kbName,
  userId = "anon",
  catalog = null,
  draftPrompt = null,
  enabledMcpCount,
  streaming,
  reportMode,
  bypassCache = false,
  autoRouteKb = false,
  onToggleReportMode,
  onToggleBypassCache,
  onToggleAutoRouteKb,
  onRunAutonomous,
  onSend,
  onStop,
}: ComposerProps) {
  const [text, setText] = useState("");
  const [mentionTrigger, setMentionTrigger] = useState<MentionTrigger | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [showAllKbTemplates, setShowAllKbTemplates] = useState(false);
  const [templates, setTemplates] = useState<SavedPromptTemplate[]>(() =>
    loadPromptTemplates(userId)
  );
  const [favoriteHint, setFavoriteHint] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const templatesRef = useRef<HTMLDivElement | null>(null);
  const hintTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setTemplates(loadPromptTemplates(userId));
  }, [userId]);

  useEffect(() => {
    if (!draftPrompt) return;
    setText(draftPrompt.text);
    setMentionTrigger(null);
    window.requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      const end = draftPrompt.text.length;
      el.setSelectionRange(end, end);
    });
  }, [draftPrompt?.seq]);

  useEffect(() => {
    return () => {
      if (hintTimerRef.current !== null) {
        window.clearTimeout(hintTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!templatesOpen) return;
    const onMouseDown = (e: MouseEvent) => {
      if (templatesRef.current && !templatesRef.current.contains(e.target as Node)) {
        setTemplatesOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setTemplatesOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [templatesOpen]);

  const allCandidates = useMemo(() => buildMentionCandidates(catalog), [catalog]);
  const mentionMatches = useMemo(() => {
    if (!mentionTrigger) return [];
    return filterMentionCandidates(
      allCandidates,
      mentionTrigger.trigger,
      mentionTrigger.query,
      8
    );
  }, [allCandidates, mentionTrigger]);

  useEffect(() => {
    setMentionIndex(0);
  }, [mentionTrigger?.trigger, mentionTrigger?.query]);

  const kbTemplates = useMemo(
    () => templates.filter((t) => t.kbId === kbId),
    [templates, kbId]
  );
  const visibleTemplates = showAllKbTemplates ? templates : kbTemplates;

  const flashHint = (msg: string) => {
    if (hintTimerRef.current !== null) {
      window.clearTimeout(hintTimerRef.current);
      hintTimerRef.current = null;
    }
    setFavoriteHint(msg);
    if (msg) {
      hintTimerRef.current = window.setTimeout(() => {
        setFavoriteHint("");
        hintTimerRef.current = null;
      }, 2200);
    }
  };

  const syncMentionFromCursor = (value: string, cursorPos: number | null) => {
    if (cursorPos === null) {
      setMentionTrigger(null);
      return;
    }
    const trigger = detectMentionTrigger(value, cursorPos);
    setMentionTrigger(trigger);
  };

  const selectMention = (candidate: MentionCandidate) => {
    if (!mentionTrigger) return;
    const { nextText, nextCursor } = applyMentionSelection(
      text,
      mentionTrigger.startIndex,
      mentionTrigger.endIndex,
      candidate.insertText
    );
    setText(nextText);
    setMentionTrigger(null);
    window.requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(nextCursor, nextCursor);
    });
  };

  const insertAtTrigger = () => {
    const el = textareaRef.current;
    const start = el?.selectionStart ?? text.length;
    const end = el?.selectionEnd ?? text.length;
    const prevChar = start > 0 ? text[start - 1] : "";
    const prefix = prevChar && !/\s/.test(prevChar) ? " @" : "@";
    const nextText = `${text.slice(0, start)}${prefix}${text.slice(end)}`;
    const nextCursor = start + prefix.length;
    setText(nextText);
    setMentionTrigger(detectMentionTrigger(nextText, nextCursor));
    window.requestAnimationFrame(() => {
      const target = textareaRef.current;
      if (!target) return;
      target.focus();
      target.setSelectionRange(nextCursor, nextCursor);
    });
  };

  const saveCurrentAsTemplate = () => {
    const trimmed = text.trim();
    if (!trimmed) {
      flashHint("请先在输入框填写问题");
      return;
    }
    if (templates.some((t) => t.kbId === kbId && t.prompt === trimmed)) {
      flashHint("该问法已在收藏中");
      return;
    }
    const nextItem: SavedPromptTemplate = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      kbId,
      title: trimmed.length > 28 ? `${trimmed.slice(0, 28)}…` : trimmed,
      prompt: trimmed,
      createdAt: new Date().toISOString(),
    };
    const next = [nextItem, ...templates].slice(0, 40);
    setTemplates(next);
    savePromptTemplates(userId, next);
    flashHint("已收藏到常用问法");
  };

  const deleteTemplate = (id: string) => {
    const next = templates.filter((t) => t.id !== id);
    setTemplates(next);
    savePromptTemplates(userId, next);
  };

  const submit = () => {
    const trimmed = text.trim();
    if (!trimmed || streaming) return;
    setMentionTrigger(null);
    onSend(trimmed);
    setText("");
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (mentionTrigger && mentionMatches.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setMentionIndex((i) => (i + 1) % mentionMatches.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setMentionIndex((i) => (i - 1 + mentionMatches.length) % mentionMatches.length);
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        selectMention(mentionMatches[mentionIndex] || mentionMatches[0]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setMentionTrigger(null);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <div className="print:hidden border-t border-slate-200 bg-white/95 px-2.5 py-2.5 backdrop-blur-xs sm:px-4 sm:py-3">
      <div className="mx-auto max-w-4xl">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500 sm:gap-2">
          <span className="inline-flex max-w-[160px] items-center gap-1 truncate rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700 sm:max-w-none">
            <Database className="h-3 w-3 shrink-0 text-indigo-600" />
            <span className="truncate">{kbName || "未选择知识库"}</span>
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
              setMentionTrigger(null);
              onRunAutonomous(focus);
              if (focus) setText("");
            }}
            className="inline-flex items-center gap-1 rounded-full border border-violet-200 bg-violet-50 px-2.5 py-0.5 font-medium text-violet-700 transition hover:border-violet-400 hover:bg-violet-100 disabled:opacity-50"
            title="无需提问：Agent 自主读取当前知识库，完成全局摸底、异常扫描、假设下钻验证并输出带证据链的经营诊断建议"
          >
            <Sparkles className="h-3 w-3" />
            AI 自主体检
          </button>
          <button
            type="button"
            onClick={insertAtTrigger}
            className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-white px-2.5 py-0.5 font-medium text-slate-600 transition hover:border-indigo-300 hover:text-indigo-700"
            title="输入 @ 联想指标与字段，输入 # 联想数据表"
          >
            <AtSign className="h-3 w-3" />
            指标 / #表
          </button>
          <div ref={templatesRef} className="relative">
            <button
              type="button"
              onClick={() => setTemplatesOpen((v) => !v)}
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-medium transition ${
                templatesOpen
                  ? "border-amber-400 bg-amber-50 text-amber-800"
                  : "border-slate-200 bg-white text-slate-600 hover:border-amber-300 hover:text-amber-700"
              }`}
              title="管理并一键调用常用分析问法"
            >
              <Star className="h-3 w-3" />
              常用问法
              {kbTemplates.length > 0 && (
                <span className="rounded-full bg-amber-100 px-1.5 text-[10px] font-semibold text-amber-800">
                  {kbTemplates.length}
                </span>
              )}
            </button>

            {templatesOpen && (
              <div className="absolute bottom-full left-0 z-30 mb-2 w-80 max-w-[calc(100vw-2rem)] rounded-xl border border-slate-200 bg-white p-3 shadow-xl sm:w-96">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                    <Star className="h-3.5 w-3.5 text-amber-500" />
                    常用问法收藏
                  </div>
                  <div className="flex items-center gap-1.5">
                    {templates.length > kbTemplates.length && (
                      <button
                        type="button"
                        onClick={() => setShowAllKbTemplates((v) => !v)}
                        className="rounded border border-slate-200 px-1.5 py-0.5 text-[10px] text-slate-600 hover:bg-slate-50"
                      >
                        {showAllKbTemplates ? "仅当前库" : `全部 (${templates.length})`}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setTemplatesOpen(false)}
                      className="rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                      aria-label="关闭常用问法"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={saveCurrentAsTemplate}
                  disabled={!text.trim()}
                  className="mb-2 flex w-full items-center justify-center gap-1.5 rounded-lg border border-dashed border-amber-300 bg-amber-50/70 px-2.5 py-1.5 text-[11px] font-medium text-amber-800 transition hover:bg-amber-100 disabled:opacity-50"
                >
                  <BookmarkPlus className="h-3.5 w-3.5" />
                  {text.trim() ? "收藏当前输入框中的问题" : "先在输入框输入问题即可收藏"}
                </button>

                {visibleTemplates.length === 0 ? (
                  <div className="rounded-lg bg-slate-50 px-3 py-4 text-center text-[11px] text-slate-500">
                    当前知识库暂无收藏问法，把高频复盘问题收藏起来即可一键复用。
                  </div>
                ) : (
                  <div className="max-h-56 space-y-1.5 overflow-y-auto pr-0.5">
                    {visibleTemplates.map((tpl) => (
                      <div
                        key={tpl.id}
                        className="group flex items-start justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50/60 px-2.5 py-2 transition hover:border-indigo-200 hover:bg-indigo-50/40"
                      >
                        <button
                          type="button"
                          onClick={() => {
                            setText(tpl.prompt);
                            setTemplatesOpen(false);
                            window.requestAnimationFrame(() => textareaRef.current?.focus());
                          }}
                          className="min-w-0 flex-1 text-left"
                          title="点击填入输入框"
                        >
                          <div className="truncate text-xs font-medium text-slate-800">
                            {tpl.title}
                          </div>
                          <div className="mt-0.5 line-clamp-2 text-[10px] text-slate-500">
                            {tpl.prompt}
                          </div>
                        </button>
                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            disabled={streaming}
                            onClick={() => {
                              setTemplatesOpen(false);
                              onSend(tpl.prompt);
                            }}
                            className="rounded p-1 text-indigo-600 transition hover:bg-indigo-100 disabled:opacity-40"
                            title="立即发送"
                            aria-label="立即发送"
                          >
                            <Play className="h-3 w-3 fill-current" />
                          </button>
                          <button
                            type="button"
                            onClick={() => deleteTemplate(tpl.id)}
                            className="rounded p-1 text-slate-400 transition hover:bg-rose-50 hover:text-rose-600"
                            title="删除收藏"
                            aria-label="删除收藏"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
          {onToggleAutoRouteKb && (
            <button
              type="button"
              onClick={onToggleAutoRouteKb}
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-medium transition ${
                autoRouteKb
                  ? "border-sky-400 bg-sky-50 text-sky-700"
                  : "border-slate-200 bg-white text-slate-500 hover:border-sky-300 hover:text-sky-700"
              }`}
              title="开启后提问时根据关键词/指标自动匹配最相关的知识库，无需手动切换"
            >
              <Database className="h-3 w-3" />
              自动选库{autoRouteKb ? "：已开启" : ""}
            </button>
          )}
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
          {favoriteHint && (
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
              {favoriteHint}
            </span>
          )}
        </div>

        <div className="relative">
          {mentionTrigger && (
            <div className="absolute bottom-full left-0 z-30 mb-2 w-full max-w-lg overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl">
              <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50 px-3 py-1.5 text-[10px] text-slate-500">
                <span>
                  {mentionTrigger.trigger === "#"
                    ? "引用数据表 / 字段（↑↓ 选择，Enter 插入）"
                    : "引用标准指标 / 表 / 字段（↑↓ 选择，Enter 插入）"}
                </span>
                <button
                  type="button"
                  onClick={() => setMentionTrigger(null)}
                  className="text-slate-400 hover:text-slate-700"
                >
                  ESC
                </button>
              </div>
              {mentionMatches.length === 0 ? (
                <div className="px-3 py-3 text-xs text-slate-500">
                  {allCandidates.length === 0
                    ? "当前知识库暂无可联想的指标或表元数据"
                    : "未找到匹配的指标、表或字段"}
                </div>
              ) : (
                <div className="max-h-60 overflow-y-auto py-1">
                  {mentionMatches.map((cand, idx) => {
                    const meta = MENTION_KIND_META[cand.kind];
                    const active = idx === mentionIndex;
                    return (
                      <button
                        key={cand.id}
                        type="button"
                        onMouseDown={(e) => {
                          e.preventDefault();
                          selectMention(cand);
                        }}
                        onMouseEnter={() => setMentionIndex(idx)}
                        className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs transition ${
                          active ? "bg-indigo-50 text-indigo-900" : "text-slate-700 hover:bg-slate-50"
                        }`}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${meta.badgeClass}`}
                            >
                              {meta.label}
                            </span>
                            <span className="truncate font-medium">{cand.label}</span>
                          </div>
                          {cand.subLabel && (
                            <div className="mt-0.5 truncate text-[10px] text-slate-500">
                              {cand.subLabel}
                            </div>
                          )}
                        </div>
                        <span className="shrink-0 font-mono text-[10px] text-slate-400">
                          {cand.insertText}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          <div className="flex items-end gap-2 rounded-2xl border border-slate-300 bg-white p-2 shadow-xs focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/15">
            <textarea
              ref={textareaRef}
              rows={2}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                syncMentionFromCursor(e.target.value, e.target.selectionStart);
              }}
              onClick={(e) =>
                syncMentionFromCursor(
                  e.currentTarget.value,
                  e.currentTarget.selectionStart
                )
              }
              onKeyUp={(e) => {
                if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
                  syncMentionFromCursor(
                    e.currentTarget.value,
                    e.currentTarget.selectionStart
                  );
                }
              }}
              onKeyDown={handleKeyDown}
              placeholder={
                reportMode
                  ? "输入一句话报表需求（可输入 @ 选指标、# 选表）... Enter 生成"
                  : "输入业务问题（支持 @指标 / #表 补全、多轮追问）... Enter 发送，Shift+Enter 换行"
              }
              className="max-h-40 flex-1 resize-none bg-transparent px-2 py-1 text-sm text-slate-900 outline-none placeholder:text-slate-400"
            />

            {text.trim() && !streaming && (
              <button
                type="button"
                onClick={saveCurrentAsTemplate}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-amber-500 transition hover:border-amber-300 hover:bg-amber-50"
                title="收藏为常用问法"
                aria-label="收藏为常用问法"
              >
                <BookmarkPlus className="h-4 w-4" />
              </button>
            )}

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
    </div>
  );
}
