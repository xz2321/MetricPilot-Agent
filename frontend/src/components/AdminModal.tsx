import { useEffect, useState } from "react";
import {
  Activity,
  AlertCircle,
  Building2,
  Cpu,
  Database,
  FlaskConical,
  Gauge,
  Globe,
  Loader2,
  Lock,
  Plug,
  Plus,
  Shield,
  Sparkles,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import {
  fetchAdminOverview,
  fetchAdminUsers,
  fetchQueryFeedbacks,
  updateKbVisibility,
} from "../lib/api";
import { AdminAccessTab } from "./AdminAccessTab";
import { AdminAuditTab } from "./AdminAuditTab";
import { AdminEvalTab } from "./AdminEvalTab";
import { AdminFeedbackTab } from "./AdminFeedbackTab";
import { AdminLlmTab } from "./AdminLlmTab";
import { AdminMcpTab } from "./AdminMcpTab";
import { AdminObservabilityTab } from "./AdminObservabilityTab";
import { AdminUsersTab } from "./AdminUsersTab";
import type {
  AdminOverview,
  AdminUserSummary,
  KnowledgeBaseSummary,
  McpServerSummary,
  UserProfile,
} from "../types/api";

interface AdminModalProps {
  open: boolean;
  onClose: () => void;
  currentUser: UserProfile;
  knowledgeBases: KnowledgeBaseSummary[];
  onRefreshKbs: () => Promise<void>;
  mcpServers: McpServerSummary[];
  onRefreshMcpServers: () => Promise<void>;
  initialTab?: "users" | "kbs" | "mcp" | "audit" | "feedback" | "observability" | "access" | "llm" | "evals";
  initialObservabilitySubTab?: "metrics" | "traces";
  initialTraceId?: string | null;
}

export function AdminModal({
  open,
  onClose,
  currentUser,
  knowledgeBases,
  onRefreshKbs,
  mcpServers,
  onRefreshMcpServers,
  initialTab,
  initialObservabilitySubTab = "metrics",
  initialTraceId = null,
}: AdminModalProps) {
  const [tab, setTab] = useState<
    "users" | "kbs" | "mcp" | "audit" | "feedback" | "observability" | "access" | "llm" | "evals"
  >("users");
  const [pendingFeedbackCount, setPendingFeedbackCount] = useState(0);
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUserSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showCreateUserForm, setShowCreateUserForm] = useState(false);
  const [mcpFormOpen, setMcpFormOpen] = useState(false);
  const [editingMcp, setEditingMcp] = useState<McpServerSummary | null>(null);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    setNotice(null);
  }, [tab]);

  const loadAdminData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, list] = await Promise.all([fetchAdminOverview(), fetchAdminUsers()]);
      setOverview(ov);
      setUsers(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载管理数据失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      if (initialTab) {
        setTab(initialTab);
      }
      setNotice(null);
      setError(null);
      void loadAdminData();
      void fetchQueryFeedbacks({ status: "pending", limit: 1 })
        .then((res) => setPendingFeedbackCount(res.stats.pending_count))
        .catch(() => {});
    }
  }, [open]);

  if (!open) return null;

  const handleToggleKbVisibility = async (kb: KnowledgeBaseSummary) => {
    const nextVis = kb.visibility === "public" ? "private" : "public";
    setBusyId(kb.id);
    setError(null);
    setNotice(null);
    try {
      await updateKbVisibility(kb.id, nextVis);
      await Promise.all([onRefreshKbs(), loadAdminData()]);
      setNotice(`知识库「${kb.name}」已设为${nextVis === "public" ? "公共" : "私有"}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换权限失败");
    } finally {
      setBusyId(null);
    }
  };

  const tabClass = (active: boolean) =>
    `inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
      active
        ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
        : "text-slate-600 hover:text-slate-900"
    }`;

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-white">
      <div className="flex h-full w-full flex-col overflow-hidden bg-white">
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white">
              <Shield className="h-4.5 w-4.5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-slate-900">管理后台</h3>
              <p className="text-xs text-slate-500">
                账号角色、部门与数据安全、知识库权限、MCP 服务、审计日志、纠偏案例及成本监控
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <X className="h-4 w-4" />
            返回对话
          </button>
        </div>

        <div className="border-b border-slate-200 bg-slate-50/70 px-6 py-2.5">
          <div className="flex w-full flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1">
              <button type="button" onClick={() => setTab("users")} className={tabClass(tab === "users")}>
                <Users className="h-3.5 w-3.5" />
                用户管理 ({users.length})
              </button>
              <button type="button" onClick={() => setTab("kbs")} className={tabClass(tab === "kbs")}>
                <Database className="h-3.5 w-3.5" />
                知识库权限 ({knowledgeBases.length})
              </button>
              <button type="button" onClick={() => setTab("mcp")} className={tabClass(tab === "mcp")}>
                <Plug className="h-3.5 w-3.5" />
                MCP 工具 ({mcpServers.length})
              </button>
              <button type="button" onClick={() => setTab("audit")} className={tabClass(tab === "audit")}>
                <Activity className="h-3.5 w-3.5" />
                审计日志
              </button>
              <button type="button" onClick={() => setTab("feedback")} className={tabClass(tab === "feedback")}>
                <Sparkles className="h-3.5 w-3.5" />
                纠偏与案例
                {pendingFeedbackCount > 0 && (
                  <span className="ml-0.5 rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-bold text-white">
                    {pendingFeedbackCount}
                  </span>
                )}
              </button>
              <button
                type="button"
                onClick={() => setTab("observability")}
                className={tabClass(tab === "observability")}
              >
                <Gauge className="h-3.5 w-3.5" />
                成本与监控
              </button>
              <button type="button" onClick={() => setTab("access")} className={tabClass(tab === "access")}>
                <Building2 className="h-3.5 w-3.5" />
                部门与安全
              </button>
              <button type="button" onClick={() => setTab("llm")} className={tabClass(tab === "llm")}>
                <Cpu className="h-3.5 w-3.5" />
                模型配置
              </button>
              <button type="button" onClick={() => setTab("evals")} className={tabClass(tab === "evals")}>
                <FlaskConical className="h-3.5 w-3.5" />
                质量评测
              </button>
            </div>
            {tab === "users" && (
              <button
                type="button"
                onClick={() => setShowCreateUserForm((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-slate-800"
              >
                <UserPlus className="h-3.5 w-3.5" />
                {showCreateUserForm ? "收起表单" : "新建用户"}
              </button>
            )}
            {tab === "mcp" && (
              <button
                type="button"
                onClick={() => {
                  if (mcpFormOpen && !editingMcp) {
                    setMcpFormOpen(false);
                  } else {
                    setEditingMcp(null);
                    setMcpFormOpen(true);
                  }
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-slate-800"
              >
                <Plus className="h-3.5 w-3.5" />
                {mcpFormOpen && !editingMcp ? "收起表单" : "新增 MCP 服务"}
              </button>
            )}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-5">
          <div className="w-full space-y-4">
            {error && (
              <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{error}</span>
              </div>
            )}
            {notice && (
              <div className="flex items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                <span>{notice}</span>
                <button
                  type="button"
                  onClick={() => setNotice(null)}
                  className="rounded p-0.5 text-emerald-600 hover:bg-emerald-100 hover:text-emerald-800"
                  title="关闭提示"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {overview && (
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5">
                  <div className="text-[11px] font-medium text-slate-500">总用户 / 活跃</div>
                  <div className="mt-1 text-lg font-bold text-slate-900">
                    {overview.total_users}
                    <span className="ml-1 text-xs font-medium text-emerald-600">
                      ({overview.active_users} 活跃)
                    </span>
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5">
                  <div className="text-[11px] font-medium text-slate-500">管理员人数</div>
                  <div className="mt-1 text-lg font-bold text-indigo-700">
                    {overview.admin_count}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5">
                  <div className="text-[11px] font-medium text-slate-500">公共 / 私有知识库</div>
                  <div className="mt-1 text-lg font-bold text-slate-900">
                    {overview.public_kbs}
                    <span className="mx-1 text-xs font-normal text-slate-400">/</span>
                    {overview.private_kbs}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5">
                  <div className="text-[11px] font-medium text-slate-500">MCP 服务 (公共/总计)</div>
                  <div className="mt-1 text-lg font-bold text-emerald-700">
                    {overview.public_mcp_servers ?? 0}
                    <span className="mx-1 text-xs font-normal text-slate-400">/</span>
                    {overview.total_mcp_servers ?? mcpServers.length}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5">
                  <div className="text-[11px] font-medium text-slate-500">总会话 / 总报表</div>
                  <div className="mt-1 text-lg font-bold text-slate-900">
                    {overview.total_sessions}
                    <span className="mx-1 text-xs font-normal text-slate-400">/</span>
                    {overview.total_saved_reports}
                  </div>
                </div>
              </div>
            )}

            {tab === "users" ? (
              <AdminUsersTab
                currentUser={currentUser}
                users={users}
                loading={loading}
                showCreateForm={showCreateUserForm}
                onCloseCreateForm={() => setShowCreateUserForm(false)}
                onRefresh={loadAdminData}
                onError={setError}
                onNotice={setNotice}
              />
            ) : tab === "kbs" ? (
              <div className="space-y-2.5">
                {knowledgeBases.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-xs text-slate-500">
                    暂无知识库
                  </div>
                ) : (
                  knowledgeBases.map((kb) => {
                    const isPublic = kb.visibility === "public";
                    const busy = busyId === kb.id;
                    return (
                      <div
                        key={kb.id}
                        className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-semibold text-slate-900">{kb.name}</span>
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                              {kb.dialect}
                            </span>
                            <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                              {kb.table_count} 张表
                            </span>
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
                          </div>
                          <div className="mt-1 text-[11px] text-slate-500">
                            所有者：{kb.owner_name || kb.owner_id || "系统"} · ID：{kb.id}
                          </div>
                        </div>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleToggleKbVisibility(kb)}
                          className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition disabled:opacity-50 ${
                            isPublic
                              ? "border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100"
                              : "border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                          }`}
                        >
                          {busy ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : isPublic ? (
                            <Lock className="h-3.5 w-3.5" />
                          ) : (
                            <Globe className="h-3.5 w-3.5" />
                          )}
                          {isPublic ? "设为私有" : "设为公共"}
                        </button>
                      </div>
                    );
                  })
                )}
              </div>
            ) : tab === "mcp" ? (
              <AdminMcpTab
                mcpServers={mcpServers}
                formOpen={mcpFormOpen}
                editingMcp={editingMcp}
                onStartEdit={(srv) => {
                  setEditingMcp(srv);
                  setMcpFormOpen(true);
                }}
                onResetForm={() => {
                  setEditingMcp(null);
                  setMcpFormOpen(false);
                }}
                onRefresh={async () => {
                  await Promise.all([onRefreshMcpServers(), loadAdminData()]);
                }}
                onError={setError}
                onNotice={setNotice}
              />
            ) : tab === "audit" ? (
              <AdminAuditTab onError={setError} onNotice={setNotice} />
            ) : tab === "feedback" ? (
              <AdminFeedbackTab
                knowledgeBases={knowledgeBases}
                onStatsLoaded={(st) => setPendingFeedbackCount(st.pending_count)}
                onError={setError}
                onNotice={setNotice}
              />
            ) : tab === "observability" ? (
              <AdminObservabilityTab
                knowledgeBases={knowledgeBases}
                initialSubTab={initialObservabilitySubTab}
                initialTraceId={initialTraceId}
                onError={setError}
                onNotice={setNotice}
              />
            ) : tab === "access" ? (
              <AdminAccessTab
                users={users}
                knowledgeBases={knowledgeBases}
                onRefreshUsers={loadAdminData}
                onRefreshKbs={onRefreshKbs}
                onError={setError}
                onNotice={setNotice}
              />
            ) : tab === "llm" ? (
              <AdminLlmTab onError={setError} onNotice={setNotice} />
            ) : tab === "evals" ? (
              <AdminEvalTab knowledgeBases={knowledgeBases} />
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
