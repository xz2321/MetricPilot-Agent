import { useEffect, useState } from "react";
import { Check, Loader2, SlidersHorizontal, X } from "lucide-react";
import { fetchUserPreferences, saveUserPreferences } from "../lib/api";
import type { UserPreferences } from "../types/api";

interface UserPreferencesModalProps {
  open: boolean;
  onClose: () => void;
}

const EMPTY_PREFS: UserPreferences = {
  default_time_range: "",
  default_unit: "",
  concise_mode: false,
  max_bullets: 5,
  preferred_dimensions: [],
  custom_instructions: "",
};

export function UserPreferencesModal({ open, onClose }: UserPreferencesModalProps) {
  const [prefs, setPrefs] = useState<UserPreferences>(EMPTY_PREFS);
  const [dimsText, setDimsText] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError(null);
    setSavedMsg("");
    fetchUserPreferences()
      .then((res) => {
        setPrefs(res);
        setDimsText((res.preferred_dimensions || []).join("，"));
      })
      .catch((err) => setError(err instanceof Error ? err.message : "加载偏好失败"))
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    setSavedMsg("");
    try {
      const dims = dimsText
        .split(/[,，、\s]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const saved = await saveUserPreferences({
        ...prefs,
        preferred_dimensions: dims,
      });
      setPrefs(saved);
      setDimsText((saved.preferred_dimensions || []).join("，"));
      setSavedMsg("已保存，后续分析对话将自动生效");
      window.setTimeout(() => setSavedMsg(""), 2600);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-indigo-600" />
            <div>
              <h3 className="text-sm font-bold text-slate-900">个人分析偏好记忆</h3>
              <p className="text-[11px] text-slate-500">
                自动注入每次问数与结论生成 Prompt，跨会话持久生效
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭偏好设置"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-5 text-xs">
          {loading ? (
            <div className="flex items-center gap-2 py-8 justify-center text-slate-500">
              <Loader2 className="h-4 w-4 animate-spin" />
              加载中...
            </div>
          ) : (
            <>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="space-y-1">
                  <span className="font-medium text-slate-700">默认时间范围</span>
                  <input
                    type="text"
                    value={prefs.default_time_range}
                    onChange={(e) =>
                      setPrefs((p) => ({ ...p, default_time_range: e.target.value }))
                    }
                    placeholder="例如：近 30 天 / 今年以来"
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 outline-none focus:border-indigo-500"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-medium text-slate-700">默认数值单位</span>
                  <select
                    value={prefs.default_unit}
                    onChange={(e) =>
                      setPrefs((p) => ({ ...p, default_unit: e.target.value }))
                    }
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 outline-none focus:border-indigo-500"
                  >
                    <option value="">自动（沿用原表）</option>
                    <option value="万元（保留2位小数）">万元（保留2位小数）</option>
                    <option value="元（千分位展示）">元（千分位展示）</option>
                    <option value="百分比（保留1位小数）">百分比（保留1位小数）</option>
                  </select>
                </label>
              </div>

              <div className="flex flex-wrap items-center gap-4">
                <label className="flex items-center gap-2 text-slate-700">
                  <input
                    type="checkbox"
                    checked={prefs.concise_mode}
                    onChange={(e) =>
                      setPrefs((p) => ({ ...p, concise_mode: e.target.checked }))
                    }
                    className="rounded border-slate-300"
                  />
                  简洁汇报模式（结论前置、减少铺垫）
                </label>
                <label className="flex items-center gap-1.5 text-slate-700">
                  <span>要点上限</span>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={prefs.max_bullets ?? ""}
                    onChange={(e) =>
                      setPrefs((p) => ({
                        ...p,
                        max_bullets: e.target.value ? Number(e.target.value) : null,
                      }))
                    }
                    className="w-16 rounded-lg border border-slate-200 px-2 py-1 text-center outline-none focus:border-indigo-500"
                  />
                  <span>条</span>
                </label>
              </div>

              <label className="block space-y-1">
                <span className="font-medium text-slate-700">常用下钻维度（逗号分隔）</span>
                <input
                  type="text"
                  value={dimsText}
                  onChange={(e) => setDimsText(e.target.value)}
                  placeholder="例如：渠道，品类，大区，供应商"
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 outline-none focus:border-indigo-500"
                />
              </label>

              <label className="block space-y-1">
                <span className="font-medium text-slate-700">自定义分析指令</span>
                <textarea
                  rows={3}
                  value={prefs.custom_instructions}
                  onChange={(e) =>
                    setPrefs((p) => ({ ...p, custom_instructions: e.target.value }))
                  }
                  placeholder="例如：每次分析金额同比时同时提示异常波动原因，并在末尾给出 1 条可落地的业务建议。"
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 outline-none focus:border-indigo-500"
                />
              </label>

              {error && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-700">
                  {error}
                </div>
              )}
              {savedMsg && (
                <div className="flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-emerald-700">
                  <Check className="h-3.5 w-3.5" />
                  {savedMsg}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg border border-slate-200 px-3 py-1.5 font-medium text-slate-600 hover:bg-slate-50"
                >
                  关闭
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void handleSave()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  保存偏好
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
