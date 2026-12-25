import { useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Cpu,
  KeyRound,
  Loader2,
  Pencil,
  Play,
  Plus,
  Trash2,
  Zap,
} from "lucide-react";
import {
  createAdminLlmConfig,
  deleteAdminLlmConfig,
  fetchAdminLlmConfigs,
  testAdminLlmConfig,
  updateAdminLlmConfig,
} from "../lib/api";
import type { LlmConfigItem, LlmConfigListResponse } from "../types/api";

interface AdminLlmTabProps {
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

const PRESETS = [
  {
    label: "DeepSeek 强模型",
    name: "DeepSeek V4 Pro",
    provider: "deepseek",
    tier: "strong" as const,
    base_url: "https://api.deepseek.com",
    model_name: "deepseek-v4-pro",
  },
  {
    label: "DeepSeek 快模型",
    name: "DeepSeek Chat (快)",
    provider: "deepseek",
    tier: "fast" as const,
    base_url: "https://api.deepseek.com",
    model_name: "deepseek-chat",
  },
  {
    label: "通义千问 DashScope",
    name: "Qwen Plus",
    provider: "dashscope",
    tier: "strong" as const,
    base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model_name: "qwen-plus",
  },
  {
    label: "OpenAI 兼容",
    name: "OpenAI GPT-4o mini",
    provider: "openai_compatible",
    tier: "fast" as const,
    base_url: "https://api.openai.com/v1",
    model_name: "gpt-4o-mini",
  },
];

export function AdminLlmTab({ onError, onNotice }: AdminLlmTabProps) {
  const [data, setData] = useState<LlmConfigListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<LlmConfigItem | null>(null);

  const [name, setName] = useState("");
  const [provider, setProvider] = useState("deepseek");
  const [tier, setTier] = useState<"strong" | "fast">("strong");
  const [baseUrl, setBaseUrl] = useState("https://api.deepseek.com");
  const [modelName, setModelName] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearApiKey, setClearApiKey] = useState(false);
  const [temperature, setTemperature] = useState(0);
  const [timeoutSec, setTimeoutSec] = useState(60);
  const [isActive, setIsActive] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      setData(await fetchAdminLlmConfigs());
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载模型配置失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const resetForm = () => {
    setFormOpen(false);
    setEditing(null);
    setName("");
    setProvider("deepseek");
    setTier("strong");
    setBaseUrl("https://api.deepseek.com");
    setModelName("");
    setApiKey("");
    setClearApiKey(false);
    setTemperature(0);
    setTimeoutSec(60);
    setIsActive(false);
  };

  const applyPreset = (p: (typeof PRESETS)[number]) => {
    setFormOpen(true);
    setEditing(null);
    setName(p.name);
    setProvider(p.provider);
    setTier(p.tier);
    setBaseUrl(p.base_url);
    setModelName(p.model_name);
    setApiKey("");
    setClearApiKey(false);
  };

  const startEdit = (item: LlmConfigItem) => {
    setEditing(item);
    setName(item.name);
    setProvider(item.provider);
    setTier(item.tier);
    setBaseUrl(item.base_url);
    setModelName(item.model_name);
    setApiKey("");
    setClearApiKey(false);
    setTemperature(item.temperature);
    setTimeoutSec(item.timeout_seconds);
    setIsActive(item.is_active);
    setFormOpen(true);
  };

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !baseUrl.trim() || !modelName.trim()) {
      onError("请填写配置名称、Base URL 和模型名称");
      return;
    }
    setBusyId("save");
    onError(null);
    try {
      if (editing) {
        await updateAdminLlmConfig(editing.id, {
          name: name.trim(),
          provider,
          tier,
          base_url: baseUrl.trim(),
          model_name: modelName.trim(),
          api_key: apiKey.trim() || undefined,
          clear_api_key: clearApiKey,
          temperature,
          timeout_seconds: timeoutSec,
          is_active: isActive,
        });
        onNotice(`已更新模型配置「${name.trim()}」`);
      } else {
        await createAdminLlmConfig({
          name: name.trim(),
          provider,
          tier,
          base_url: baseUrl.trim(),
          model_name: modelName.trim(),
          api_key: apiKey.trim(),
          temperature,
          timeout_seconds: timeoutSec,
          is_active: isActive,
        });
        onNotice(`已新增模型配置「${name.trim()}」`);
      }
      resetForm();
      await load();
    } catch (err) {
      onError(err instanceof Error ? err.message : "保存模型配置失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleTest = async (item?: LlmConfigItem) => {
    const targetId = item ? `test-${item.id}` : "test-form";
    setBusyId(targetId);
    onError(null);
    try {
      const res = await testAdminLlmConfig(
        item
          ? { config_id: item.id }
          : {
              base_url: baseUrl.trim(),
              model_name: modelName.trim(),
              api_key: apiKey.trim() || undefined,
              timeout_seconds: Math.min(60, timeoutSec),
            }
      );
      if (res.ok) {
        onNotice(
          `连通成功：${res.model_name}（耗时 ${res.latency_ms}ms，回复：${res.reply_preview || "OK"}）`
        );
      } else {
        onError(`连通失败：${res.error || "未知错误"}`);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "测试连通性失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleActivate = async (item: LlmConfigItem) => {
    setBusyId(item.id);
    onError(null);
    try {
      await updateAdminLlmConfig(item.id, { is_active: true });
      onNotice(`已切换${item.tier === "fast" ? "快模型" : "强模型"}为「${item.model_name}」（热重载生效，无需重启）`);
      await load();
    } catch (err) {
      onError(err instanceof Error ? err.message : "切换启用模型失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (item: LlmConfigItem) => {
    if (!window.confirm(`确认删除模型配置「${item.name}」？`)) return;
    setBusyId(item.id);
    onError(null);
    try {
      await deleteAdminLlmConfig(item.id);
      onNotice(`已删除模型配置「${item.name}」`);
      await load();
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4">
      {data?.effective && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {(["strong", "fast"] as const).map((t) => {
            const eff = data.effective[t];
            return (
              <div
                key={t}
                className="rounded-xl border border-slate-200 bg-gradient-to-br from-white to-slate-50 p-4"
              >
                <div className="flex items-center justify-between">
                  <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-800">
                    {t === "strong" ? (
                      <Cpu className="h-4 w-4 text-indigo-600" />
                    ) : (
                      <Zap className="h-4 w-4 text-amber-500" />
                    )}
                    {t === "strong" ? "当前生效 · 强模型（修复 / 总结 / 诊断）" : "当前生效 · 快模型（路由 / 规划 / 首轮 SQL）"}
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      eff.source === "db"
                        ? "bg-emerald-50 text-emerald-700"
                        : "bg-slate-100 text-slate-600"
                    }`}
                  >
                    {eff.source === "db" ? "在线配置" : ".env 默认"}
                  </span>
                </div>
                <div className="mt-2 font-mono text-sm font-bold text-slate-900">
                  {eff.model_name}
                </div>
                <div className="mt-0.5 truncate text-[11px] text-slate-500">
                  {eff.name} · {eff.base_url}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] font-medium text-slate-500">快速预设：</span>
          {PRESETS.map((p) => (
            <button
              key={p.label}
              type="button"
              onClick={() => applyPreset(p)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
            >
              {p.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={() => {
            if (formOpen && !editing) resetForm();
            else {
              resetForm();
              setFormOpen(true);
            }
          }}
          className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
        >
          <Plus className="h-3.5 w-3.5" />
          {formOpen && !editing ? "收起表单" : "新增模型配置"}
        </button>
      </div>

      {formOpen && (
        <form
          onSubmit={(e) => void handleSave(e)}
          className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 text-xs"
        >
          <div className="font-semibold text-indigo-900">
            {editing ? `编辑模型配置：${editing.name}` : "新增 OpenAI 兼容模型配置"}
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="配置名称（如 DeepSeek 生产）"
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 outline-none focus:border-indigo-500"
            />
            <select
              value={tier}
              onChange={(e) => setTier(e.target.value as "strong" | "fast")}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 outline-none focus:border-indigo-500"
            >
              <option value="strong">强模型（修复 / 总结 / 自主诊断）</option>
              <option value="fast">快模型（路由 / 规划 / 首轮 SQL）</option>
            </select>
            <input
              value={modelName}
              onChange={(e) => setModelName(e.target.value)}
              placeholder="模型名（如 deepseek-chat / qwen-plus）"
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono outline-none focus:border-indigo-500"
            />
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <input
              type="url"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="API Base URL（如 https://api.deepseek.com）"
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono outline-none focus:border-indigo-500"
            />
            <input
              type="password"
              value={apiKey}
              onChange={(e) => {
                setApiKey(e.target.value);
                if (e.target.value) setClearApiKey(false);
              }}
              placeholder={
                editing?.has_api_key
                  ? `已保存 Key（${editing.api_key_preview}），留空保持不变`
                  : "API Key（加密存储于服务端）"
              }
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono outline-none focus:border-indigo-500"
            />
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <label className="inline-flex items-center gap-1.5 text-slate-600">
              <span>Temperature</span>
              <input
                type="number"
                step="0.1"
                min="0"
                max="2"
                value={temperature}
                onChange={(e) => setTemperature(Number(e.target.value))}
                className="w-16 rounded border border-slate-200 bg-white px-2 py-1"
              />
            </label>
            <label className="inline-flex items-center gap-1.5 text-slate-600">
              <span>超时(秒)</span>
              <input
                type="number"
                min="5"
                max="300"
                value={timeoutSec}
                onChange={(e) => setTimeoutSec(Number(e.target.value))}
                className="w-16 rounded border border-slate-200 bg-white px-2 py-1"
              />
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5 text-slate-700">
              <input
                type="checkbox"
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
              />
              保存后立即启用（热重载）
            </label>
            {editing?.has_api_key && (
              <label className="inline-flex cursor-pointer items-center gap-1 text-slate-600">
                <input
                  type="checkbox"
                  checked={clearApiKey}
                  onChange={(e) => {
                    setClearApiKey(e.target.checked);
                    if (e.target.checked) setApiKey("");
                  }}
                />
                清除已存 Key
              </label>
            )}
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={busyId === "test-form"}
              onClick={() => void handleTest()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              {busyId === "test-form" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              测试连通性
            </button>
            <button
              type="button"
              onClick={resetForm}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-slate-600 hover:bg-slate-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busyId === "save"}
              className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {busyId === "save" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              保存配置
            </button>
          </div>
        </form>
      )}

      {loading && !data ? (
        <div className="py-8 text-center text-xs text-slate-400">
          <Loader2 className="mx-auto mb-1 h-4 w-4 animate-spin" />
          加载中...
        </div>
      ) : (data?.items || []).length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-xs text-slate-500">
          暂无在线保存的模型配置，当前正在使用 <code>.env</code> 环境变量默认模型。
        </div>
      ) : (
        <div className="space-y-2.5">
          {(data?.items || []).map((item) => {
            const busy = busyId === item.id || busyId === `test-${item.id}`;
            return (
              <div
                key={item.id}
                className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-white p-4 ${
                  item.is_active ? "border-emerald-300 ring-1 ring-emerald-200/70" : "border-slate-200"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">{item.name}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        item.tier === "strong"
                          ? "bg-indigo-50 text-indigo-700"
                          : "bg-amber-50 text-amber-700"
                      }`}
                    >
                      {item.tier === "strong" ? "强模型" : "快模型"}
                    </span>
                    {item.is_active && (
                      <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700">
                        <CheckCircle2 className="h-3 w-3" />
                        当前启用
                      </span>
                    )}
                    {item.has_api_key && (
                      <span className="inline-flex items-center gap-0.5 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                        <KeyRound className="h-2.5 w-2.5" />
                        {item.api_key_preview}
                      </span>
                    )}
                  </div>
                  <div className="mt-1 truncate font-mono text-[11px] text-slate-500">
                    {item.model_name} · {item.base_url} · temp={item.temperature} · timeout={item.timeout_seconds}s
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleTest(item)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    {busyId === `test-${item.id}` ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Play className="h-3 w-3" />
                    )}
                    测通
                  </button>
                  {!item.is_active && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleActivate(item)}
                      className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-emerald-700 hover:bg-emerald-100 disabled:opacity-40"
                    >
                      设为启用
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => startEdit(item)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    <Pencil className="h-3 w-3" />
                    编辑
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDelete(item)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-40"
                  >
                    <Trash2 className="h-3 w-3" />
                    删除
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
