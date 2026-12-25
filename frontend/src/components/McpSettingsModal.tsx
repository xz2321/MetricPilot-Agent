import { useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  Check,
  Copy,
  Globe,
  KeyRound,
  Loader2,
  Lock,
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from "lucide-react";
import {
  createMcpServer,
  deleteMcpServer,
  discoverMcpTools,
  discoverSavedMcpServer,
  updateMcpServer,
} from "../lib/api";
import { formatBilingualLabel, splitBilingualLabel } from "../lib/labels";
import type { McpServerSummary, McpToolDef } from "../types/api";

interface McpSettingsModalProps {
  open: boolean;
  onClose: () => void;
  isAdmin: boolean;
  servers: McpServerSummary[];
  selectedToolsByServer: Record<string, string[]>;
  onChangeSelectedTools: (next: Record<string, string[]>) => void;
  onRefresh: () => Promise<void>;
}

export function McpSettingsModal({
  open,
  onClose,
  isAdmin,
  servers,
  selectedToolsByServer,
  onChangeSelectedTools,
  onRefresh,
}: McpSettingsModalProps) {
  const [copiedEndpoint, setCopiedEndpoint] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const [formOpen, setFormOpen] = useState(false);
  const [editingServer, setEditingServer] = useState<McpServerSummary | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [clearToken, setClearToken] = useState(false);
  const [visibility, setVisibility] = useState<"public" | "private">("private");
  const [discoveredTools, setDiscoveredTools] = useState<McpToolDef[]>([]);
  const [enabledTools, setEnabledTools] = useState<string[]>([]);
  const [discovering, setDiscovering] = useState(false);

  if (!open) return null;

  const serverEndpoint = `${window.location.origin}/mcp`;

  const resetForm = () => {
    setFormOpen(false);
    setEditingServer(null);
    setName("");
    setDescription("");
    setUrl("");
    setToken("");
    setClearToken(false);
    setVisibility(isAdmin ? "public" : "private");
    setDiscoveredTools([]);
    setEnabledTools([]);
  };

  const openCreateForm = () => {
    setError(null);
    setNotice(null);
    setEditingServer(null);
    setName("");
    setDescription("");
    setUrl("");
    setToken("");
    setClearToken(false);
    setVisibility(isAdmin ? "public" : "private");
    setDiscoveredTools([]);
    setEnabledTools([]);
    setFormOpen(true);
  };

  const openEditForm = (srv: McpServerSummary) => {
    setError(null);
    setNotice(null);
    setEditingServer(srv);
    setName(srv.name);
    setDescription(srv.description || "");
    setUrl(srv.url);
    setToken("");
    setClearToken(false);
    setVisibility(srv.visibility);
    setDiscoveredTools(srv.discovered_tools || []);
    setEnabledTools(srv.enabled_tools || []);
    setFormOpen(true);
  };

  const getSelectedTools = (srv: McpServerSummary): string[] => {
    const allowed = new Set(srv.enabled_tools);
    return (selectedToolsByServer[srv.id] || []).filter((t) => allowed.has(t));
  };

  const toggleAllServerTools = (srv: McpServerSummary) => {
    if (!srv.is_enabled || srv.enabled_tools.length === 0) return;
    const current = getSelectedTools(srv);
    const next = { ...selectedToolsByServer };
    if (current.length === srv.enabled_tools.length) {
      delete next[srv.id];
    } else {
      next[srv.id] = [...srv.enabled_tools];
    }
    onChangeSelectedTools(next);
  };

  const toggleSingleServerTool = (srv: McpServerSummary, toolName: string) => {
    if (!srv.is_enabled || !srv.enabled_tools.includes(toolName)) return;
    const current = getSelectedTools(srv);
    const next = { ...selectedToolsByServer };
    const updated = current.includes(toolName)
      ? current.filter((t) => t !== toolName)
      : [...current, toolName];
    if (updated.length === 0) {
      delete next[srv.id];
    } else {
      next[srv.id] = updated;
    }
    onChangeSelectedTools(next);
  };

  const toggleTool = (toolName: string) => {
    setEnabledTools((prev) =>
      prev.includes(toolName) ? prev.filter((t) => t !== toolName) : [...prev, toolName]
    );
  };

  const handleFormDiscover = async () => {
    if (!url.trim()) {
      setError("请先填写 MCP 服务地址");
      return;
    }
    setDiscovering(true);
    setError(null);
    setNotice(null);
    try {
      let tools: McpToolDef[];
      if (editingServer && !token.trim() && !clearToken && url.trim() === editingServer.url) {
        const updated = await discoverSavedMcpServer(editingServer.id);
        tools = updated.discovered_tools || [];
        await onRefresh();
      } else {
        tools = await discoverMcpTools(url.trim(), token.trim() || null);
      }
      setDiscoveredTools(tools);
      const validNames = new Set(tools.map((t) => t.name));
      setEnabledTools((prev) => {
        const kept = prev.filter((n) => validNames.has(n));
        return kept.length > 0 ? kept : tools.map((t) => t.name);
      });
      setNotice(`成功发现 ${tools.length} 个工具`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "连接 MCP 服务失败");
    } finally {
      setDiscovering(false);
    }
  };

  const handleSubmitForm = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !url.trim()) {
      setError("请填写服务名称和 URL");
      return;
    }
    setBusyId("save-form");
    setError(null);
    setNotice(null);
    try {
      if (editingServer) {
        await updateMcpServer(editingServer.id, {
          name: name.trim(),
          description: description.trim(),
          url: url.trim(),
          token: token.trim() || undefined,
          clear_token: clearToken,
          discovered_tools: discoveredTools,
          enabled_tools: enabledTools,
          ...(isAdmin ? { visibility } : {}),
        });
        await onRefresh();
        setNotice(`已更新 MCP 服务「${name.trim()}」`);
      } else {
        const created = await createMcpServer({
          name: name.trim(),
          description: description.trim(),
          url: url.trim(),
          token: token.trim() || null,
          discovered_tools: discoveredTools,
          enabled_tools: enabledTools,
          is_enabled: true,
          visibility: isAdmin ? visibility : "private",
        });
        await onRefresh();
        if (created.is_enabled && created.enabled_tools.length > 0) {
          onChangeSelectedTools({
            ...selectedToolsByServer,
            [created.id]: [...created.enabled_tools],
          });
        }
        setNotice(`已添加 MCP 服务「${created.name}」`);
      }
      resetForm();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存 MCP 服务失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRediscoverRow = async (srv: McpServerSummary) => {
    setBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      const updated = await discoverSavedMcpServer(srv.id);
      await onRefresh();
      setNotice(`已刷新「${updated.name}」，共发现 ${updated.discovered_tools.length} 个工具`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "刷新工具失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteRow = async (srv: McpServerSummary) => {
    if (!window.confirm(`确认删除 MCP 服务「${srv.name}」？`)) return;
    setBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      await deleteMcpServer(srv.id);
      const next = { ...selectedToolsByServer };
      delete next[srv.id];
      onChangeSelectedTools(next);
      await onRefresh();
      setNotice(`已删除「${srv.name}」`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  const activeCount = servers.filter(
    (s) => s.is_enabled && getSelectedTools(s).length > 0
  ).length;
  const activeToolCount = servers
    .filter((s) => s.is_enabled)
    .reduce((sum, s) => sum + getSelectedTools(s).length, 0);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-3 backdrop-blur-xs">
      <div className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Plug className="h-4 w-4 text-emerald-600" />
            <h2 className="text-base font-semibold text-slate-900">
              双向 MCP 工具连接中心
            </h2>
            {activeCount > 0 && (
              <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                已选 {activeCount} 服务 · {activeToolCount} 工具
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto p-5">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5">
            <div className="text-xs font-semibold text-slate-800">
              MetricPilot 对外 MCP 服务端（Streamable HTTP · 仅暴露公共知识库）
            </div>
            <p className="mt-1 text-[11px] text-slate-500">
              可在 Cursor / Claude Desktop 或其他 Agent 中挂载，调用{" "}
              <code className="font-mono">list_knowledge_bases</code>、
              <code className="font-mono">query_data</code>、
              <code className="font-mono">analyze_question</code> 与{" "}
              <code className="font-mono">kb://&#123;kb_id&#125;/schema</code>。
            </p>
            <div className="mt-2 flex items-center gap-2">
              <code className="flex-1 truncate rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-800">
                {serverEndpoint}
              </code>
              <button
                type="button"
                onClick={async () => {
                  await navigator.clipboard.writeText(serverEndpoint);
                  setCopiedEndpoint(true);
                  setTimeout(() => setCopiedEndpoint(false), 1500);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {copiedEndpoint ? (
                  <>
                    <Check className="h-3.5 w-3.5 text-emerald-600" />
                    已复制
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" />
                    复制
                  </>
                )}
              </button>
            </div>
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
              {notice}
            </div>
          )}

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-xs font-semibold text-slate-800">
                  外部 MCP 工具服务（公共下发 + 我的私有）
                </div>
                <div className="text-[11px] text-slate-500">
                  点击单个工具标签可按需勾选；勾选服务左侧复选框可全选/取消该服务
                </div>
              </div>
              <button
                type="button"
                onClick={() => (formOpen && !editingServer ? resetForm() : openCreateForm())}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                <Plus className="h-3.5 w-3.5" />
                {formOpen && !editingServer ? "收起表单" : "新增私有 MCP"}
              </button>
            </div>

            {formOpen && (
              <form
                onSubmit={(e) => void handleSubmitForm(e)}
                className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4"
              >
                <div className="text-xs font-semibold text-indigo-900">
                  {editingServer ? `编辑 MCP 服务：${editingServer.name}` : "添加外部 MCP 服务"}
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="服务名称，如：活动日历服务"
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                  <input
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="简短用途说明（可选）"
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                </div>
                <input
                  type="url"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://your-mcp-server/mcp 或 http://localhost:9001/mcp"
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                />
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="password"
                    value={token}
                    onChange={(e) => {
                      setToken(e.target.value);
                      if (e.target.value) setClearToken(false);
                    }}
                    placeholder={
                      editingServer?.has_token
                        ? "已保存 Token（留空保持不变）"
                        : "可选 Bearer Token（服务端加密存储）"
                    }
                    className="min-w-[200px] flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                  {editingServer?.has_token && (
                    <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={clearToken}
                        onChange={(e) => {
                          setClearToken(e.target.checked);
                          if (e.target.checked) setToken("");
                        }}
                      />
                      清除旧 Token
                    </label>
                  )}
                  {isAdmin && (
                    <select
                      value={visibility}
                      onChange={(e) => setVisibility(e.target.value as "public" | "private")}
                      className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
                    >
                      <option value="public">公共（全员可用）</option>
                      <option value="private">私有（仅自己可见）</option>
                    </select>
                  )}
                  <button
                    type="button"
                    disabled={discovering || !url.trim()}
                    onClick={() => void handleFormDiscover()}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    {discovering ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5" />
                    )}
                    测试并发现工具
                  </button>
                </div>

                {discoveredTools.length > 0 && (
                  <div className="space-y-1 rounded-lg border border-slate-200 bg-white p-2.5">
                    <div className="text-[11px] font-medium text-slate-500">
                      勾选允许调用的工具（已选 {enabledTools.length} / {discoveredTools.length}）：
                    </div>
                    <div className="max-h-40 space-y-1 overflow-y-auto">
                      {discoveredTools.map((tool) => (
                        <label
                          key={tool.name}
                          className="flex cursor-pointer items-start gap-2 rounded p-1.5 hover:bg-slate-50"
                        >
                          <input
                            type="checkbox"
                            checked={enabledTools.includes(tool.name)}
                            onChange={() => toggleTool(tool.name)}
                            className="mt-0.5"
                          />
                          <div className="text-xs">
                            <div className="font-mono font-semibold text-slate-900">
                              {formatBilingualLabel(tool.name)}
                            </div>
                            <div className="text-[11px] text-slate-500">
                              {tool.description || "无描述"}
                            </div>
                          </div>
                        </label>
                      ))}
                    </div>
                  </div>
                )}

                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={resetForm}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                  >
                    取消
                  </button>
                  <button
                    type="submit"
                    disabled={busyId === "save-form"}
                    className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                  >
                    {busyId === "save-form" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    {editingServer ? "保存修改" : "保存服务"}
                  </button>
                </div>
              </form>
            )}

            {servers.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-xs text-slate-500">
                暂无可用的外部 MCP 服务。可点击右上角「新增私有 MCP」，或联系管理员在管理后台下发公共工具。
              </div>
            ) : (
              <div className="space-y-2.5">
                {servers.map((srv) => {
                  const usable = srv.is_enabled && srv.enabled_tools.length > 0;
                  const pickedTools = usable ? getSelectedTools(srv) : [];
                  const allChecked = usable && pickedTools.length === srv.enabled_tools.length;
                  const partialChecked = usable && pickedTools.length > 0 && !allChecked;
                  const hasAny = pickedTools.length > 0;
                  const busy = busyId === srv.id;
                  return (
                    <div
                      key={srv.id}
                      className={`rounded-xl border p-3.5 transition ${
                        hasAny && usable
                          ? "border-emerald-300 bg-emerald-50/30"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-start gap-2.5">
                            <input
                              type="checkbox"
                              disabled={!usable}
                              checked={allChecked}
                              ref={(el) => {
                                if (el) el.indeterminate = partialChecked;
                              }}
                              onChange={() => toggleAllServerTools(srv)}
                              aria-label={`全选或取消 ${srv.name} 的全部工具`}
                              className="mt-0.5 cursor-pointer disabled:cursor-not-allowed"
                            />
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <button
                                  type="button"
                                  disabled={!usable}
                                  onClick={() => toggleAllServerTools(srv)}
                                  className="text-left text-xs font-semibold text-slate-900 hover:text-indigo-700 disabled:cursor-not-allowed"
                                >
                                  {srv.name}
                                </button>
                                <span
                                  className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                    srv.visibility === "public"
                                      ? "bg-emerald-50 text-emerald-700"
                                      : "bg-amber-50 text-amber-700"
                                  }`}
                                >
                                  {srv.visibility === "public" ? (
                                    <>
                                      <Globe className="h-2.5 w-2.5" />
                                      公共
                                    </>
                                  ) : (
                                    <>
                                      <Lock className="h-2.5 w-2.5" />
                                      私有
                                    </>
                                  )}
                                </span>
                                {usable && (
                                  <span
                                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                      hasAny
                                        ? "bg-indigo-50 text-indigo-700"
                                        : "bg-slate-100 text-slate-500"
                                    }`}
                                  >
                                    已选 {pickedTools.length}/{srv.enabled_tools.length}
                                  </span>
                                )}
                                {!srv.is_enabled && (
                                  <span className="rounded bg-rose-50 px-1.5 py-0.5 text-[10px] font-medium text-rose-600">
                                    已停用
                                  </span>
                                )}
                                {srv.has_token && (
                                  <span className="inline-flex items-center gap-0.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                                    <KeyRound className="h-2.5 w-2.5" />
                                    已配 Token
                                  </span>
                                )}
                              </div>
                              {srv.description && (
                                <div className="mt-0.5 text-[11px] text-slate-500">
                                  {srv.description}
                                </div>
                              )}
                              <div className="mt-1 truncate font-mono text-[10px] text-slate-400">
                                {srv.url}
                                {srv.owner_name ? ` · 来自 ${srv.owner_name}` : ""}
                              </div>
                              {srv.enabled_tools.length > 0 ? (
                                <div className="mt-2 flex flex-wrap gap-1.5">
                                  {srv.enabled_tools.map((t) => {
                                    const toolChecked = pickedTools.includes(t);
                                    const { zh } = splitBilingualLabel(t);
                                    const toolDef = srv.discovered_tools.find(
                                      (d) => d.name === t
                                    );
                                    const tip = toolDef?.description
                                      ? `${toolDef.description}（点击${toolChecked ? "取消" : "启用"}）`
                                      : toolChecked
                                        ? "点击取消启用该工具"
                                        : "点击单独启用该工具";
                                    return (
                                      <button
                                        key={t}
                                        type="button"
                                        disabled={!srv.is_enabled}
                                        onClick={() => toggleSingleServerTool(srv, t)}
                                        aria-pressed={toolChecked}
                                        className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[10px] transition disabled:cursor-not-allowed disabled:opacity-50 ${
                                          toolChecked
                                            ? "border-emerald-400 bg-emerald-50 font-semibold text-emerald-800 shadow-2xs"
                                            : "border-slate-200 bg-slate-50 text-slate-600 hover:border-indigo-300 hover:bg-indigo-50/60 hover:text-indigo-700"
                                        }`}
                                        title={tip}
                                      >
                                        {toolChecked && <Check className="h-2.5 w-2.5 text-emerald-600" />}
                                        {zh ? (
                                          <span>
                                            {zh}{" "}
                                            <span className="font-mono opacity-70">({t})</span>
                                          </span>
                                        ) : (
                                          <span className="font-mono">{t}</span>
                                        )}
                                      </button>
                                    );
                                  })}
                                </div>
                              ) : (
                                <div className="mt-1 text-[10px] text-amber-600">
                                  尚未勾选可用工具，无法在对话中挂载
                                </div>
                              )}
                            </div>
                          </div>
                        </div>

                        {srv.can_edit && (
                          <div className="flex items-center gap-1">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleRediscoverRow(srv)}
                              className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-50 hover:text-slate-800 disabled:opacity-40"
                              title="重新发现工具"
                            >
                              {busy ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <RefreshCw className="h-3.5 w-3.5" />
                              )}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => openEditForm(srv)}
                              className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-50 hover:text-slate-800"
                              title="编辑"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleDeleteRow(srv)}
                              className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                              title="删除"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        <div className="flex justify-end border-t border-slate-200 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500"
          >
            完成
          </button>
        </div>
      </div>
    </div>
  );
}
