import { useState, type FormEvent } from "react";
import {
  Globe,
  KeyRound,
  Loader2,
  Lock,
  Pencil,
  Power,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {
  createMcpServer,
  deleteMcpServer,
  discoverMcpTools,
  discoverSavedMcpServer,
  updateMcpServer,
} from "../lib/api";
import type { McpServerSummary, McpToolDef } from "../types/api";

interface AdminMcpTabProps {
  mcpServers: McpServerSummary[];
  formOpen: boolean;
  editingMcp: McpServerSummary | null;
  onStartEdit: (srv: McpServerSummary) => void;
  onResetForm: () => void;
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function AdminMcpTab({
  mcpServers,
  formOpen,
  editingMcp,
  onStartEdit,
  onResetForm,
  onRefresh,
  onError,
  onNotice,
}: AdminMcpTabProps) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [mcpName, setMcpName] = useState("");
  const [mcpDesc, setMcpDesc] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpToken, setMcpToken] = useState("");
  const [mcpClearToken, setMcpClearToken] = useState(false);
  const [mcpVisibility, setMcpVisibility] = useState<"public" | "private">("public");
  const [mcpDiscovered, setMcpDiscovered] = useState<McpToolDef[]>([]);
  const [mcpEnabledTools, setMcpEnabledTools] = useState<string[]>([]);
  const [mcpDiscovering, setMcpDiscovering] = useState(false);
  const [hydratedId, setHydratedId] = useState<string | null>(null);

  if (editingMcp && hydratedId !== editingMcp.id) {
    setHydratedId(editingMcp.id);
    setMcpName(editingMcp.name);
    setMcpDesc(editingMcp.description || "");
    setMcpUrl(editingMcp.url);
    setMcpToken("");
    setMcpClearToken(false);
    setMcpVisibility(editingMcp.visibility);
    setMcpDiscovered(editingMcp.discovered_tools || []);
    setMcpEnabledTools(editingMcp.enabled_tools || []);
  } else if (!editingMcp && hydratedId !== null) {
    setHydratedId(null);
    setMcpName("");
    setMcpDesc("");
    setMcpUrl("");
    setMcpToken("");
    setMcpClearToken(false);
    setMcpVisibility("public");
    setMcpDiscovered([]);
    setMcpEnabledTools([]);
  }

  const handleMcpDiscover = async () => {
    if (!mcpUrl.trim()) {
      onError("请填写 MCP 服务地址");
      return;
    }
    setMcpDiscovering(true);
    onError(null);
    onNotice(null);
    try {
      let tools: McpToolDef[];
      if (editingMcp && !mcpToken.trim() && !mcpClearToken && mcpUrl.trim() === editingMcp.url) {
        const updated = await discoverSavedMcpServer(editingMcp.id);
        tools = updated.discovered_tools || [];
        await onRefresh();
      } else {
        tools = await discoverMcpTools(mcpUrl.trim(), mcpToken.trim() || null);
      }
      setMcpDiscovered(tools);
      const valid = new Set(tools.map((t) => t.name));
      setMcpEnabledTools((prev) => {
        const kept = prev.filter((n) => valid.has(n));
        return kept.length > 0 ? kept : tools.map((t) => t.name);
      });
      onNotice(`已发现 ${tools.length} 个 MCP 工具`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "发现工具失败");
    } finally {
      setMcpDiscovering(false);
    }
  };

  const handleSaveMcp = async (e: FormEvent) => {
    e.preventDefault();
    if (!mcpName.trim() || !mcpUrl.trim()) {
      onError("请填写 MCP 名称和地址");
      return;
    }
    setBusyId("mcp-save");
    onError(null);
    onNotice(null);
    try {
      if (editingMcp) {
        await updateMcpServer(editingMcp.id, {
          name: mcpName.trim(),
          description: mcpDesc.trim(),
          url: mcpUrl.trim(),
          token: mcpToken.trim() || undefined,
          clear_token: mcpClearToken,
          discovered_tools: mcpDiscovered,
          enabled_tools: mcpEnabledTools,
          visibility: mcpVisibility,
        });
        onNotice(`已更新 MCP 服务「${mcpName.trim()}」`);
      } else {
        await createMcpServer({
          name: mcpName.trim(),
          description: mcpDesc.trim(),
          url: mcpUrl.trim(),
          token: mcpToken.trim() || null,
          discovered_tools: mcpDiscovered,
          enabled_tools: mcpEnabledTools,
          is_enabled: true,
          visibility: mcpVisibility,
        });
        onNotice(`已创建 MCP 服务「${mcpName.trim()}」`);
      }
      await onRefresh();
      onResetForm();
    } catch (err) {
      onError(err instanceof Error ? err.message : "保存 MCP 服务失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleEnabled = async (srv: McpServerSummary) => {
    setBusyId(srv.id);
    onError(null);
    onNotice(null);
    try {
      await updateMcpServer(srv.id, { is_enabled: !srv.is_enabled });
      await onRefresh();
      onNotice(`MCP 服务「${srv.name}」已${!srv.is_enabled ? "启用" : "停用"}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "更新状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleVisibility = async (srv: McpServerSummary) => {
    const nextVis = srv.visibility === "public" ? "private" : "public";
    setBusyId(srv.id);
    onError(null);
    onNotice(null);
    try {
      await updateMcpServer(srv.id, { visibility: nextVis });
      await onRefresh();
      onNotice(`MCP 服务「${srv.name}」已设为${nextVis === "public" ? "公共" : "私有"}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "切换可见性失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRefreshRow = async (srv: McpServerSummary) => {
    setBusyId(srv.id);
    onError(null);
    onNotice(null);
    try {
      const updated = await discoverSavedMcpServer(srv.id);
      await onRefresh();
      onNotice(`已刷新「${updated.name}」，发现 ${updated.discovered_tools.length} 个工具`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "刷新工具列表失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (srv: McpServerSummary) => {
    if (!window.confirm(`确认删除 MCP 服务「${srv.name}」？`)) return;
    setBusyId(srv.id);
    onError(null);
    onNotice(null);
    try {
      await deleteMcpServer(srv.id);
      await onRefresh();
      onNotice(`已删除 MCP 服务「${srv.name}」`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除 MCP 服务失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-3">
      {formOpen && (
        <form
          onSubmit={(e) => void handleSaveMcp(e)}
          className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4"
        >
          <div className="text-xs font-semibold text-indigo-900">
            {editingMcp ? `配置 MCP 服务：${editingMcp.name}` : "新增平台 MCP 服务"}
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <input
              value={mcpName}
              onChange={(e) => setMcpName(e.target.value)}
              placeholder="服务名称（必填）"
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
            />
            <input
              value={mcpDesc}
              onChange={(e) => setMcpDesc(e.target.value)}
              placeholder="描述说明（可选）"
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
            />
          </div>
          <input
            type="url"
            value={mcpUrl}
            onChange={(e) => setMcpUrl(e.target.value)}
            placeholder="https://your-mcp-server/mcp 或 http://localhost:9001/mcp"
            className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="password"
              value={mcpToken}
              onChange={(e) => {
                setMcpToken(e.target.value);
                if (e.target.value) setMcpClearToken(false);
              }}
              placeholder={
                editingMcp?.has_token
                  ? "已保存 Token（留空保持不变）"
                  : "可选 Bearer Token（加密存储）"
              }
              className="min-w-[200px] flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
            />
            {editingMcp?.has_token && (
              <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-slate-600">
                <input
                  type="checkbox"
                  checked={mcpClearToken}
                  onChange={(e) => {
                    setMcpClearToken(e.target.checked);
                    if (e.target.checked) setMcpToken("");
                  }}
                />
                清除 Token
              </label>
            )}
            <select
              value={mcpVisibility}
              onChange={(e) => setMcpVisibility(e.target.value as "public" | "private")}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
            >
              <option value="public">公共（全员可用）</option>
              <option value="private">私有（仅管理员/所有者）</option>
            </select>
            <button
              type="button"
              disabled={mcpDiscovering || !mcpUrl.trim()}
              onClick={() => void handleMcpDiscover()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
            >
              {mcpDiscovering ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              发现工具
            </button>
          </div>
          {mcpDiscovered.length > 0 && (
            <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-slate-200 bg-white p-2.5">
              <div className="text-[11px] font-medium text-slate-500">
                勾选允许调用的工具（{mcpEnabledTools.length} / {mcpDiscovered.length}）：
              </div>
              {mcpDiscovered.map((tool) => (
                <label
                  key={tool.name}
                  className="flex cursor-pointer items-start gap-2 rounded p-1 hover:bg-slate-50"
                >
                  <input
                    type="checkbox"
                    checked={mcpEnabledTools.includes(tool.name)}
                    onChange={() =>
                      setMcpEnabledTools((prev) =>
                        prev.includes(tool.name)
                          ? prev.filter((t) => t !== tool.name)
                          : [...prev, tool.name]
                      )
                    }
                    className="mt-0.5"
                  />
                  <div className="text-xs">
                    <div className="font-mono font-semibold text-slate-900">{tool.name}</div>
                    <div className="text-[11px] text-slate-500">{tool.description || "无描述"}</div>
                  </div>
                </label>
              ))}
            </div>
          )}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onResetForm}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busyId === "mcp-save"}
              className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {busyId === "mcp-save" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              保存
            </button>
          </div>
        </form>
      )}

      {mcpServers.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-xs text-slate-500">
          暂无 MCP 服务，点击右上角「新增 MCP 服务」即可下发给全员使用
        </div>
      ) : (
        mcpServers.map((srv) => {
          const isPublic = srv.visibility === "public";
          const busy = busyId === srv.id;
          return (
            <div
              key={srv.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4"
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold text-slate-900">{srv.name}</span>
                  <span
                    className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      isPublic ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"
                    }`}
                  >
                    {isPublic ? (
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
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      srv.is_enabled ? "bg-indigo-50 text-indigo-700" : "bg-rose-50 text-rose-600"
                    }`}
                  >
                    {srv.is_enabled ? "已启用" : "已停用"}
                  </span>
                  {srv.has_token && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                      <KeyRound className="h-2.5 w-2.5" />
                      加密 Token
                    </span>
                  )}
                </div>
                <div className="mt-1 truncate font-mono text-[11px] text-slate-500">
                  {srv.url} · 工具 {srv.enabled_tools.length}/{srv.discovered_tools.length} · 所有者：
                  {srv.owner_name || srv.owner_id || "系统"}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleRefreshRow(srv)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  <RefreshCw className="h-3 w-3" />
                  刷新
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onStartEdit(srv)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  <Pencil className="h-3 w-3" />
                  配置工具
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleToggleEnabled(srv)}
                  className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium disabled:opacity-40 ${
                    srv.is_enabled
                      ? "border-rose-200 text-rose-600 hover:bg-rose-50"
                      : "border-emerald-200 text-emerald-700 hover:bg-emerald-50"
                  }`}
                >
                  <Power className="h-3 w-3" />
                  {srv.is_enabled ? "停用" : "启用"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleToggleVisibility(srv)}
                  className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium disabled:opacity-40 ${
                    isPublic
                      ? "border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100"
                      : "border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                  }`}
                >
                  {isPublic ? "设为私有" : "设为公共"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleDelete(srv)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-40"
                >
                  <Trash2 className="h-3 w-3" />
                  删除
                </button>
              </div>
            </div>
          );
        })
      )}
    </div>
  );
}
