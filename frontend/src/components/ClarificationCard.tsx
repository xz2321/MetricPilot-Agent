import { useState } from "react";
import { Check, HelpCircle, Send } from "lucide-react";
import type { ClarificationPayload } from "../types/api";

interface ClarificationCardProps {
  clarification: ClarificationPayload;
  disabled?: boolean;
  onConfirm: (value: string) => void;
}

export function ClarificationCard({
  clarification,
  disabled = false,
  onConfirm,
}: ClarificationCardProps) {
  const [customText, setCustomText] = useState("");
  const resolved = Boolean(clarification.resolvedValue);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = customText.trim();
    if (!trimmed || disabled || resolved) return;
    onConfirm(trimmed);
    setCustomText("");
  };

  return (
    <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-amber-900">
          <HelpCircle className="h-4 w-4 text-amber-600" />
          需要您确认统计口径（第 {clarification.round} 轮追问）
        </div>
        {resolved && (
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
            <Check className="h-3 w-3" />
            已选择：{clarification.resolvedValue}
          </span>
        )}
      </div>

      <p className="mt-2 text-sm text-slate-800">{clarification.question}</p>

      {clarification.options.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {clarification.options.map((opt) => {
            const isChosen = clarification.resolvedValue === opt;
            return (
              <button
                key={opt}
                type="button"
                disabled={disabled || resolved}
                onClick={() => onConfirm(opt)}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                  isChosen
                    ? "border-indigo-600 bg-indigo-600 text-white"
                    : resolved || disabled
                      ? "border-slate-200 bg-white/60 text-slate-400 cursor-not-allowed"
                      : "border-amber-300 bg-white text-slate-800 hover:border-indigo-500 hover:text-indigo-700 shadow-xs"
                }`}
              >
                {opt}
              </button>
            );
          })}
        </div>
      )}

      {!resolved && (
        <form onSubmit={handleSubmit} className="mt-3 flex gap-2">
          <input
            type="text"
            value={customText}
            onChange={(e) => setCustomText(e.target.value)}
            placeholder="或直接输入补充条件（如：按月看2025年净销售额）..."
            disabled={disabled}
            className="flex-1 rounded-lg border border-amber-200 bg-white px-3 py-1.5 text-xs text-slate-800 outline-none focus:border-indigo-500"
          />
          <button
            type="submit"
            disabled={disabled || !customText.trim()}
            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-indigo-500 disabled:opacity-40"
          >
            <Send className="h-3 w-3" />
            确认
          </button>
        </form>
      )}
    </div>
  );
}
