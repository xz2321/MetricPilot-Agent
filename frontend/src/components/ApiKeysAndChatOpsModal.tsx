import { useEffect, useState } from "react";
import {
  Bot,
  Check,
  Copy,
  KeyRound,
  Loader2,
  Plus,
  Send,
  Trash2,
  X,
} from "lucide-react";
import {
  createApiKey,
  fetchApiKeys,
  revokeApiKey,
  testChatOpsWebhook,
} from "../lib/api";
import type { ApiKeyItem, KnowledgeBaseSummary } from "../types/api";

interface ApiKeysAndChatOpsModalProps {
  open: boolean;
  knowledgeBases: KnowledgeBaseSummary[];
  initialKbId: string;
  onClose: () => void;
}

export function ApiKeysAndChatOpsModal({
  open,
  knowledgeBases,
  initialKbId,
  onClose,
}: ApiKeysAndChatOpsModalProps) {
  const [tab, setTab] = useState<"keys" | "chatops">("keys");
  const [keys, setKeys] = useState<ApiKeyItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState("");
  const [expiresDays, setExpiresDays] = useState(90);
  const [creating, setCreating] = useState(false);
  const [freshKey, setFreshKey] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [platform, setPlatform] = useState<"feishu" | "dingtalk" | "wecom">("feishu");
  const [simKbId, setSimKbId] = useState(initialKbId);
  const [simQuery, setSimQuery] = useState("统计最近月份核心指标表现");
  const [simBusy, setSimBusy] = useState(false);
  const [simResult, setSimResult] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      setKeys(await fetchApiKeys());
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载 API Key 失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      setFreshKey(null);
      setSimKbId(initialKbId || knowledgeBases[0]?.id || "");
      void load();
    }
  }, [open, initialKbId]);

  if (!open) return null;

  const handleCreate = async () => {
    if (!newName.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const created = await createApiKey({
        name: newName.trim(),
        expires_days: expiresDays,
      });
      setFreshKey(created.api_key || null);
      setNewName("");
      setKeys((prev) => [created, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "签发 API Key 失败");
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (id: string) => {
    try {
      await revokeApiKey(id);
      setKeys((prev) => prev.filter((k) => k.id !== id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "吊销失败");
    }
  };

  const handleTestWebhook = async () => {
    if (!simQuery.trim()) return;
    setSimBusy(true);
    setSimResult(null);
    setError(null);
    try {
      const res = await testChatOpsWebhook(platform, simQuery.trim(), simKbId);
      setSimResult(JSON.stringify(res, null, 2));
    } catch (err) {
      setError(err instanceof Error ? err.message : "回调模拟失败");
    } finally {
      setSimBusy(false);
    }
  };

  const webhookUrl = `${window.location.origin}/api/open/v1/chatops/${platform}?knowledge_base_id=${encodeURIComponent(simKbId || "retail_demo")}`;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-indigo-600" />
            <div>
              <h3 className="text-sm font-bold text-slate-900">开放 API Key 与群机器人双向问数</h3>
              <p className="text-[11px] text-slate-500">
                签发继承本人 RBAC/RLS 权限的 `mp_sk_...` 密钥，对接 ERP / 飞书 / 钉钉 / 企业微信
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭 API Key 弹窗"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex gap-2 border-b border-slate-200 bg-slate-50/70 px-5 py-2 text-xs">
          <button
            type="button"
            onClick={() => setTab("keys")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
              tab === "keys"
                ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <KeyRound className="h-3.5 w-3.5" />
            API Key 管理 ({keys.length})
          </button>
          <button
            type="button"
            onClick={() => setTab("chatops")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
              tab === "chatops"
                ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Bot className="h-3.5 w-3.5" />
            群机器人 ChatOps
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 text-xs space-y-4">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-700">
              {error}
            </div>
          )}

          {tab === "keys" ? (
            <>
              <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                <input
                  type="text"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="密钥用途，例如：飞书经营群机器人 / ERP 同步"
                  className="min-w-[200px] flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 outline-none focus:border-indigo-500"
                />
                <select
                  value={expiresDays}
                  onChange={(e) => setExpiresDays(Number(e.target.value))}
                  className="rounded-lg border border-slate-200 bg-white px-2 py-1.5"
                >
                  <option value={30}>30 天</option>
                  <option value={90}>90 天</option>
                  <option value={365}>1 年</option>
                </select>
                <button
                  type="button"
                  disabled={creating || !newName.trim()}
                  onClick={() => void handleCreate()}
                  className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {creating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                  签发密钥
                </button>
              </div>

              {freshKey && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 space-y-2">
                  <div className="font-semibold text-amber-900">
                    新密钥已生成（仅展示这一次，请立即妥善保存）
                  </div>
                  <div className="flex items-center gap-2">
                    <code className="flex-1 truncate rounded bg-white px-2.5 py-1.5 font-mono text-[11px] text-slate-900 ring-1 ring-amber-200">
                      {freshKey}
                    </code>
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard.writeText(freshKey).then(() => {
                          setCopiedKey(true);
                          window.setTimeout(() => setCopiedKey(false), 1800);
                        });
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-white px-2.5 py-1.5 font-medium text-amber-800 hover:bg-amber-100"
                    >
                      {copiedKey ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                      {copiedKey ? "已复制" : "复制"}
                    </button>
                  </div>
                </div>
              )}

              <div className="space-y-2">
                {loading ? (
                  <div className="flex items-center justify-center gap-2 py-6 text-slate-500">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    加载中...
                  </div>
                ) : keys.length === 0 ? (
                  <div className="rounded-xl bg-slate-50 py-6 text-center text-slate-500">
                    暂未签发 API Key
                  </div>
                ) : (
                  keys.map((item) => (
                    <div
                      key={item.id}
                      className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-3.5 py-2.5"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="font-semibold text-slate-900">{item.name}</div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-500">
                          <span>{item.key_prefix}</span>
                          <span>调用 {item.request_count} 次</span>
                          {item.expires_at && (
                            <span>至 {new Date(item.expires_at).toLocaleDateString()}</span>
                          )}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleRevoke(item.id)}
                        className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                        title="吊销并删除"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  ))
                )}
              </div>

              <div className="rounded-xl bg-slate-950 p-3 font-mono text-[10px] leading-relaxed text-slate-200 overflow-x-auto">
                {`curl -X POST "${window.location.origin}/api/open/v1/ask" \\
  -H "X-API-Key: mp_sk_你的密钥" \\
  -H "Content-Type: application/json" \\
  -d '{"query":"按月查看今年GMV趋势","knowledge_base_id":"${simKbId || "retail_demo"}"}'`}
              </div>
            </>
          ) : (
            <div className="space-y-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="space-y-1">
                  <span className="font-medium text-slate-700">目标办公平台</span>
                  <select
                    value={platform}
                    onChange={(e) => setPlatform(e.target.value as "feishu" | "dingtalk" | "wecom")}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
                  >
                    <option value="feishu">飞书（Feishu 交互卡片）</option>
                    <option value="dingtalk">钉钉（DingTalk Markdown）</option>
                    <option value="wecom">企业微信（WeCom Markdown）</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="font-medium text-slate-700">默认查询知识库</span>
                  <select
                    value={simKbId}
                    onChange={(e) => setSimKbId(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
                  >
                    {knowledgeBases.map((kb) => (
                      <option key={kb.id} value={kb.id}>
                        {kb.name} ({kb.id})
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 space-y-1">
                <div className="text-[11px] font-semibold text-slate-700">回调接收地址（鉴权 header 传 X-API-Key）</div>
                <div className="break-all font-mono text-[11px] text-indigo-700">{webhookUrl}</div>
                <div className="text-[10px] text-slate-500">
                  飞书事件订阅首次握手 `url_verification` 会自动原样返回 `challenge`。配置环境变量
                  `CHATOPS_FEISHU_VERIFICATION_TOKEN` / `CHATOPS_DINGTALK_SECRET` 可开启严格验签，
                  配置 `CHATOPS_FEISHU_REPLY_WEBHOOK` 可异步回推交互卡片。
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-slate-700">在线模拟 @机器人 提问</div>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={simQuery}
                    onChange={(e) => setSimQuery(e.target.value)}
                    className="flex-1 rounded-lg border border-slate-200 px-2.5 py-1.5 outline-none focus:border-indigo-500"
                  />
                  <button
                    type="button"
                    disabled={simBusy || !simQuery.trim()}
                    onClick={() => void handleTestWebhook()}
                    className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                  >
                    {simBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                    模拟触发
                  </button>
                </div>
              </div>

              {simResult && (
                <pre className="max-h-64 overflow-auto rounded-xl bg-slate-950 p-3 font-mono text-[10px] text-emerald-300">
                  {simResult}
                </pre>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
