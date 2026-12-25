import { useEffect, useState, type FormEvent } from "react";
import {
  Activity,
  AlertCircle,
  Building2,
  Copy,
  Database,
  Eye,
  Gauge,
  Globe,
  KeyRound,
  Loader2,
  Lock,
  Pencil,
  Plug,
  Plus,
  Power,
  RefreshCw,
  Search,
  Shield,
  Sparkles,
  Trash2,
  UserCheck,
  UserPlus,
  UserX,
  Users,
  X,
} from "lucide-react";
import {
  adminCreateUser,
  adminResetUserPassword,
  adminUpdateUser,
  batchDeleteAdminActionAuditLogs,
  batchDeleteAdminAuditLogs,
  clearAdminActionAuditLogs,
  clearAdminAuditLogs,
  createMcpServer,
  deleteMcpServer,
  discoverMcpTools,
  discoverSavedMcpServer,
  fetchAdminActionAuditLogs,
  fetchAdminAuditLogDetail,
  fetchAdminAuditLogs,
  fetchAdminOverview,
  fetchAdminUsers,
  fetchQueryFeedbacks,
  updateKbVisibility,
  updateMcpServer,
} from "../lib/api";
import { formatBilingualLabel } from "../lib/labels";
import { AdminAccessTab } from "./AdminAccessTab";
import { AdminFeedbackTab } from "./AdminFeedbackTab";
import { AdminObservabilityTab } from "./AdminObservabilityTab";
import type {
  AdminActionAuditItem,
  AdminOverview,
  AdminUserSummary,
  AuditLogDetail,
  AuditLogItem,
  AuditLogStats,
  KnowledgeBaseSummary,
  McpServerSummary,
  McpToolDef,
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
}

export function AdminModal({
  open,
  onClose,
  currentUser,
  knowledgeBases,
  onRefreshKbs,
  mcpServers,
  onRefreshMcpServers,
}: AdminModalProps) {
  const [tab, setTab] = useState<
    "users" | "kbs" | "mcp" | "audit" | "feedback" | "observability" | "access"
  >("users");
  const [pendingFeedbackCount, setPendingFeedbackCount] = useState(0);
  const [auditStats, setAuditStats] = useState<AuditLogStats | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [auditStatus, setAuditStatus] = useState("");
  const [auditKeyword, setAuditKeyword] = useState("");
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditSubTab, setAuditSubTab] = useState<"sql" | "admin">("sql");
  const [adminActionLogs, setAdminActionLogs] = useState<AdminActionAuditItem[]>([]);
  const [adminActionTotal, setAdminActionTotal] = useState(0);
  const [adminActionQuery, setAdminActionQuery] = useState("");
  const [adminActionLoading, setAdminActionLoading] = useState(false);
  const [selectedSqlLog, setSelectedSqlLog] = useState<AuditLogItem | null>(null);
  const [sqlLogDetail, setSqlLogDetail] = useState<AuditLogDetail | null>(null);
  const [sqlLogDetailLoading, setSqlLogDetailLoading] = useState(false);
  const [sqlLogDetailError, setSqlLogDetailError] = useState<string | null>(null);
  const [selectedAdminLog, setSelectedAdminLog] = useState<AdminActionAuditItem | null>(null);
  const [copiedAuditKey, setCopiedAuditKey] = useState<string | null>(null);
  const [selectedSqlLogIds, setSelectedSqlLogIds] = useState<string[]>([]);
  const [selectedAdminLogIds, setSelectedAdminLogIds] = useState<string[]>([]);
  const [auditDeleteBusy, setAuditDeleteBusy] = useState(false);

  const toggleSqlLogId = (id: string) => {
    setSelectedSqlLogIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const toggleAllSqlLogs = () => {
    if (auditLogs.length > 0 && selectedSqlLogIds.length === auditLogs.length) {
      setSelectedSqlLogIds([]);
    } else {
      setSelectedSqlLogIds(auditLogs.map((l) => l.id));
    }
  };

  const toggleAdminLogId = (id: string) => {
    setSelectedAdminLogIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const toggleAllAdminLogs = () => {
    if (adminActionLogs.length > 0 && selectedAdminLogIds.length === adminActionLogs.length) {
      setSelectedAdminLogIds([]);
    } else {
      setSelectedAdminLogIds(adminActionLogs.map((l) => l.id));
    }
  };

  const handleBatchDeleteSqlLogs = async () => {
    if (selectedSqlLogIds.length === 0) return;
    if (
      !window.confirm(
        `确认删除选中的 ${selectedSqlLogIds.length} 条问数 SQL 审计日志？删除后无法恢复。`
      )
    ) {
      return;
    }
    setAuditDeleteBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await batchDeleteAdminAuditLogs(selectedSqlLogIds);
      setNotice(`已删除 ${res.deleted_count} 条问数 SQL 审计日志`);
      setSelectedSqlLogIds([]);
      await loadAuditLogs();
      if (adminActionLogs.length > 0 || adminActionTotal > 0) {
        void loadAdminActionLogs();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除审计日志失败");
    } finally {
      setAuditDeleteBusy(false);
    }
  };

  const handleClearSqlLogs = async () => {
    if (!window.confirm("确认一键清空全部问数 SQL 审计日志？清空后无法恢复。")) {
      return;
    }
    setAuditDeleteBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await clearAdminAuditLogs();
      setNotice(`已清空 ${res.deleted_count} 条问数 SQL 审计日志`);
      setSelectedSqlLogIds([]);
      await loadAuditLogs();
      if (adminActionLogs.length > 0 || adminActionTotal > 0) {
        void loadAdminActionLogs();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "清空审计日志失败");
    } finally {
      setAuditDeleteBusy(false);
    }
  };

  const handleBatchDeleteAdminLogs = async () => {
    if (selectedAdminLogIds.length === 0) return;
    if (
      !window.confirm(
        `确认删除选中的 ${selectedAdminLogIds.length} 条管理操作审计日志？删除后无法恢复。`
      )
    ) {
      return;
    }
    setAuditDeleteBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await batchDeleteAdminActionAuditLogs(selectedAdminLogIds);
      setNotice(`已删除 ${res.deleted_count} 条管理操作审计日志`);
      setSelectedAdminLogIds([]);
      await loadAdminActionLogs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除管理操作审计失败");
    } finally {
      setAuditDeleteBusy(false);
    }
  };

  const handleClearAdminLogs = async () => {
    if (!window.confirm("确认一键清空全部管理操作审计日志？清空后无法恢复。")) {
      return;
    }
    setAuditDeleteBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await clearAdminActionAuditLogs();
      setNotice(`已清空 ${res.deleted_count} 条管理操作审计日志`);
      setSelectedAdminLogIds([]);
      await loadAdminActionLogs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "清空管理操作审计失败");
    } finally {
      setAuditDeleteBusy(false);
    }
  };

  const openSqlLogDetail = async (log: AuditLogItem) => {
    setSelectedSqlLog(log);
    setSqlLogDetail(null);
    setSqlLogDetailError(null);
    setSqlLogDetailLoading(true);
    try {
      const detail = await fetchAdminAuditLogDetail(log.id);
      setSqlLogDetail(detail);
    } catch (err) {
      setSqlLogDetailError(err instanceof Error ? err.message : "加载审计详情失败");
    } finally {
      setSqlLogDetailLoading(false);
    }
  };

  const copyAuditText = (key: string, text: string) => {
    void navigator.clipboard?.writeText(text);
    setCopiedAuditKey(key);
    window.setTimeout(() => {
      setCopiedAuditKey((prev) => (prev === key ? null : prev));
    }, 1800);
  };
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUserSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    setNotice(null);
  }, [tab]);

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [newUsername, setNewUsername] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<"user" | "admin">("user");

  const [mcpFormOpen, setMcpFormOpen] = useState(false);
  const [editingMcp, setEditingMcp] = useState<McpServerSummary | null>(null);
  const [mcpName, setMcpName] = useState("");
  const [mcpDesc, setMcpDesc] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpToken, setMcpToken] = useState("");
  const [mcpClearToken, setMcpClearToken] = useState(false);
  const [mcpVisibility, setMcpVisibility] = useState<"public" | "private">("public");
  const [mcpDiscovered, setMcpDiscovered] = useState<McpToolDef[]>([]);
  const [mcpEnabledTools, setMcpEnabledTools] = useState<string[]>([]);
  const [mcpDiscovering, setMcpDiscovering] = useState(false);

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

  const loadAuditLogs = async (opts?: { status?: string; keyword?: string }) => {
    setAuditLoading(true);
    try {
      const data = await fetchAdminAuditLogs({
        limit: 80,
        status: (opts?.status ?? auditStatus) || undefined,
        keyword: (opts?.keyword ?? auditKeyword) || undefined,
      });
      setAuditStats(data.stats);
      setAuditLogs(data.items);
      setSelectedSqlLogIds([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载审计日志失败");
    } finally {
      setAuditLoading(false);
    }
  };

  const loadAdminActionLogs = async (qOverride?: string) => {
    setAdminActionLoading(true);
    try {
      const data = await fetchAdminActionAuditLogs({
        q: (qOverride ?? adminActionQuery) || undefined,
        limit: 80,
      });
      setAdminActionLogs(data.items);
      setAdminActionTotal(data.total);
      setSelectedAdminLogIds([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载管理操作审计失败");
    } finally {
      setAdminActionLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      setNotice(null);
      setError(null);
      void loadAdminData();
      void loadAuditLogs();
      void fetchQueryFeedbacks({ status: "pending", limit: 1 })
        .then((res) => setPendingFeedbackCount(res.stats.pending_count))
        .catch(() => {});
    }
  }, [open]);

  if (!open) return null;

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    if (!newUsername.trim() || newPassword.length < 6) {
      setError("请填写用户名且密码至少 6 位");
      return;
    }
    setBusyId("create");
    setError(null);
    setNotice(null);
    try {
      await adminCreateUser({
        username: newUsername.trim(),
        password: newPassword,
        display_name: newDisplayName.trim(),
        role: newRole,
      });
      setNewUsername("");
      setNewDisplayName("");
      setNewPassword("");
      setNewRole("user");
      setShowCreateForm(false);
      setNotice("已创建新用户");
      await loadAdminData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建用户失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleRole = async (u: AdminUserSummary) => {
    const nextRole = u.role === "admin" ? "user" : "admin";
    setBusyId(u.id);
    setError(null);
    setNotice(null);
    try {
      await adminUpdateUser(u.id, { role: nextRole });
      setNotice(`已将「${u.username}」设为${nextRole === "admin" ? "管理员" : "普通成员"}`);
      await loadAdminData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新角色失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleActive = async (u: AdminUserSummary) => {
    const nextActive = !u.is_active;
    if (
      !nextActive &&
      !window.confirm(`确认停用用户「${u.display_name || u.username}」？停用后将无法登录和访问 API。`)
    ) {
      return;
    }
    setBusyId(u.id);
    setError(null);
    setNotice(null);
    try {
      await adminUpdateUser(u.id, { is_active: nextActive });
      setNotice(`已${nextActive ? "启用" : "停用"}用户「${u.username}」`);
      await loadAdminData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleResetPassword = async (u: AdminUserSummary) => {
    const pwd = window.prompt(`为用户「${u.username}」设置新密码（至少 6 位）：`);
    if (pwd === null) return;
    if (pwd.length < 6) {
      setError("新密码长度至少为 6 位");
      return;
    }
    setBusyId(u.id);
    setError(null);
    setNotice(null);
    try {
      await adminResetUserPassword(u.id, pwd);
      setNotice(`已重置「${u.username}」的密码`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "重置密码失败");
    } finally {
      setBusyId(null);
    }
  };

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

  const resetMcpForm = () => {
    setMcpFormOpen(false);
    setEditingMcp(null);
    setMcpName("");
    setMcpDesc("");
    setMcpUrl("");
    setMcpToken("");
    setMcpClearToken(false);
    setMcpVisibility("public");
    setMcpDiscovered([]);
    setMcpEnabledTools([]);
  };

  const openEditMcp = (srv: McpServerSummary) => {
    setError(null);
    setNotice(null);
    setEditingMcp(srv);
    setMcpName(srv.name);
    setMcpDesc(srv.description || "");
    setMcpUrl(srv.url);
    setMcpToken("");
    setMcpClearToken(false);
    setMcpVisibility(srv.visibility);
    setMcpDiscovered(srv.discovered_tools || []);
    setMcpEnabledTools(srv.enabled_tools || []);
    setMcpFormOpen(true);
  };

  const handleMcpDiscover = async () => {
    if (!mcpUrl.trim()) {
      setError("请填写 MCP 服务地址");
      return;
    }
    setMcpDiscovering(true);
    setError(null);
    setNotice(null);
    try {
      let tools: McpToolDef[];
      if (editingMcp && !mcpToken.trim() && !mcpClearToken && mcpUrl.trim() === editingMcp.url) {
        const updated = await discoverSavedMcpServer(editingMcp.id);
        tools = updated.discovered_tools || [];
        await onRefreshMcpServers();
      } else {
        tools = await discoverMcpTools(mcpUrl.trim(), mcpToken.trim() || null);
      }
      setMcpDiscovered(tools);
      const valid = new Set(tools.map((t) => t.name));
      setMcpEnabledTools((prev) => {
        const kept = prev.filter((n) => valid.has(n));
        return kept.length > 0 ? kept : tools.map((t) => t.name);
      });
      setNotice(`已发现 ${tools.length} 个 MCP 工具`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "发现工具失败");
    } finally {
      setMcpDiscovering(false);
    }
  };

  const handleSaveMcp = async (e: FormEvent) => {
    e.preventDefault();
    if (!mcpName.trim() || !mcpUrl.trim()) {
      setError("请填写 MCP 名称和地址");
      return;
    }
    setBusyId("mcp-save");
    setError(null);
    setNotice(null);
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
        setNotice(`已更新 MCP 服务「${mcpName.trim()}」`);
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
        setNotice(`已创建 MCP 服务「${mcpName.trim()}」`);
      }
      await Promise.all([onRefreshMcpServers(), loadAdminData()]);
      resetMcpForm();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存 MCP 服务失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleMcpEnabled = async (srv: McpServerSummary) => {
    setBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      await updateMcpServer(srv.id, { is_enabled: !srv.is_enabled });
      await Promise.all([onRefreshMcpServers(), loadAdminData()]);
      setNotice(`MCP 服务「${srv.name}」已${!srv.is_enabled ? "启用" : "停用"}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleMcpVisibility = async (srv: McpServerSummary) => {
    const nextVis = srv.visibility === "public" ? "private" : "public";
    setBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      await updateMcpServer(srv.id, { visibility: nextVis });
      await Promise.all([onRefreshMcpServers(), loadAdminData()]);
      setNotice(`MCP 服务「${srv.name}」已设为${nextVis === "public" ? "公共" : "私有"}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换可见性失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRefreshMcpRow = async (srv: McpServerSummary) => {
    setBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      const updated = await discoverSavedMcpServer(srv.id);
      await onRefreshMcpServers();
      setNotice(`已刷新「${updated.name}」，发现 ${updated.discovered_tools.length} 个工具`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "刷新工具失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteMcp = async (srv: McpServerSummary) => {
    if (!window.confirm(`确认删除 MCP 服务「${srv.name}」？`)) return;
    setBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      await deleteMcpServer(srv.id);
      await Promise.all([onRefreshMcpServers(), loadAdminData()]);
      setNotice(`已删除 MCP 服务「${srv.name}」`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除 MCP 服务失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex h-screen w-screen flex-col bg-slate-50">
      <div className="flex h-full w-full flex-col overflow-hidden">
        <div className="border-b border-slate-200 bg-white px-6 py-3.5">
          <div className="flex w-full items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white">
                <Shield className="h-4.5 w-4.5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-slate-900">管理后台</h2>
                <p className="text-xs text-slate-500">
                  账号角色、部门与数据安全、知识库权限、MCP 服务、审计日志、纠偏案例及成本监控
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 hover:text-slate-900"
              aria-label="关闭管理后台"
            >
              <X className="h-4 w-4" />
              <span>返回对话</span>
            </button>
          </div>
        </div>

        <div className="border-b border-slate-200 bg-white/80 px-6 py-2.5">
          <div className="flex w-full flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              onClick={() => setTab("users")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "users"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Users className="h-3.5 w-3.5" />
              用户管理 ({users.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("kbs")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "kbs"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Database className="h-3.5 w-3.5" />
              知识库权限 ({knowledgeBases.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("mcp")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "mcp"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Plug className="h-3.5 w-3.5" />
              MCP 工具 ({mcpServers.length})
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("audit");
                void loadAuditLogs();
              }}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "audit"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Activity className="h-3.5 w-3.5" />
              审计日志
            </button>
            <button
              type="button"
              onClick={() => setTab("feedback")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "feedback"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              纠偏与案例
              {pendingFeedbackCount > 0 && (
                <span className="ml-0.5 rounded-full bg-amber-500 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white">
                  {pendingFeedbackCount}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={() => setTab("observability")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "observability"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Gauge className="h-3.5 w-3.5" />
              成本与监控
            </button>
            <button
              type="button"
              onClick={() => setTab("access")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === "access"
                  ? "bg-white text-indigo-700 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Building2 className="h-3.5 w-3.5" />
              部门与安全
            </button>
          </div>
          {tab === "users" && (
            <button
              type="button"
              onClick={() => setShowCreateForm((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white transition hover:bg-slate-800"
            >
              <UserPlus className="h-3.5 w-3.5" />
              {showCreateForm ? "收起表单" : "新建用户"}
            </button>
          )}
          {tab === "mcp" && (
            <button
              type="button"
              onClick={() => (mcpFormOpen && !editingMcp ? resetMcpForm() : (() => { resetMcpForm(); setMcpFormOpen(true); })())}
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
            <>
              {showCreateForm && (
                <form
                  onSubmit={(e) => void handleCreateUser(e)}
                  className="grid grid-cols-1 gap-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 sm:grid-cols-5"
                >
                  <input
                    value={newUsername}
                    onChange={(e) => setNewUsername(e.target.value)}
                    placeholder="用户名（必填）"
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                  <input
                    value={newDisplayName}
                    onChange={(e) => setNewDisplayName(e.target.value)}
                    placeholder="显示名称"
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                  <input
                    type="password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="初始密码（>=6位）"
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                  <select
                    value={newRole}
                    onChange={(e) => setNewRole(e.target.value as "user" | "admin")}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  >
                    <option value="user">普通成员</option>
                    <option value="admin">管理员</option>
                  </select>
                  <button
                    type="submit"
                    disabled={busyId === "create"}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-60"
                  >
                    {busyId === "create" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    确认创建
                  </button>
                </form>
              )}

              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                    <tr>
                      <th className="px-4 py-2.5">用户</th>
                      <th className="px-4 py-2.5">角色</th>
                      <th className="px-4 py-2.5">状态</th>
                      <th className="px-4 py-2.5">知识库 / 会话 / 报表</th>
                      <th className="px-4 py-2.5 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {loading && users.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="px-4 py-8 text-center text-slate-400">
                          <Loader2 className="mx-auto mb-1 h-4 w-4 animate-spin" />
                          加载中...
                        </td>
                      </tr>
                    ) : (
                      users.map((u) => {
                        const isSelf = u.id === currentUser.id;
                        const busy = busyId === u.id;
                        return (
                          <tr key={u.id} className="hover:bg-slate-50/60">
                            <td className="px-4 py-3">
                              <div className="font-semibold text-slate-900">
                                {u.display_name || u.username}
                                {isSelf && (
                                  <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-normal text-slate-500">
                                    当前
                                  </span>
                                )}
                              </div>
                              <div className="font-mono text-[11px] text-slate-500">
                                @{u.username}
                              </div>
                            </td>
                            <td className="px-4 py-3">
                              <span
                                className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ${
                                  u.role === "admin"
                                    ? "bg-indigo-50 text-indigo-700"
                                    : "bg-slate-100 text-slate-600"
                                }`}
                              >
                                {u.role === "admin" ? "管理员" : "成员"}
                              </span>
                            </td>
                            <td className="px-4 py-3">
                              <span
                                className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium ${
                                  u.is_active
                                    ? "bg-emerald-50 text-emerald-700"
                                    : "bg-rose-50 text-rose-700"
                                }`}
                              >
                                {u.is_active ? "正常" : "已停用"}
                              </span>
                            </td>
                            <td className="px-4 py-3 text-slate-600">
                              {u.kb_count} / {u.session_count} / {u.report_count}
                            </td>
                            <td className="px-4 py-3">
                              <div className="flex items-center justify-end gap-1.5">
                                <button
                                  type="button"
                                  disabled={isSelf || busy}
                                  onClick={() => void handleToggleRole(u)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                                  title={isSelf ? "不能修改自己的角色" : "切换管理员/成员"}
                                >
                                  <Shield className="h-3 w-3" />
                                  {u.role === "admin" ? "降为成员" : "设为管理"}
                                </button>
                                <button
                                  type="button"
                                  disabled={isSelf || busy}
                                  onClick={() => void handleToggleActive(u)}
                                  className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium disabled:cursor-not-allowed disabled:opacity-40 ${
                                    u.is_active
                                      ? "border-rose-200 text-rose-600 hover:bg-rose-50"
                                      : "border-emerald-200 text-emerald-700 hover:bg-emerald-50"
                                  }`}
                                  title={isSelf ? "不能停用当前账号" : ""}
                                >
                                  {u.is_active ? (
                                    <>
                                      <UserX className="h-3 w-3" />
                                      停用
                                    </>
                                  ) : (
                                    <>
                                      <UserCheck className="h-3 w-3" />
                                      启用
                                    </>
                                  )}
                                </button>
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => void handleResetPassword(u)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                                >
                                  <KeyRound className="h-3 w-3" />
                                  重置密码
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </>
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
                          <span className="text-sm font-semibold text-slate-900">
                            {kb.name}
                          </span>
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                            {kb.dialect}
                          </span>
                          <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                            {kb.table_count} 张表
                          </span>
                          <span
                            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                              isPublic
                                ? "bg-emerald-50 text-emerald-700"
                                : "bg-amber-50 text-amber-700"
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
            <div className="space-y-3">
              {mcpFormOpen && (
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
                            <div className="font-mono font-semibold text-slate-900">
                              {tool.name}
                            </div>
                            <div className="text-[11px] text-slate-500">
                              {tool.description || "无描述"}
                            </div>
                          </div>
                        </label>
                      ))}
                    </div>
                  )}
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={resetMcpForm}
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
                          <span className="text-sm font-semibold text-slate-900">
                            {srv.name}
                          </span>
                          <span
                            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                              isPublic
                                ? "bg-emerald-50 text-emerald-700"
                                : "bg-amber-50 text-amber-700"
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
                              srv.is_enabled
                                ? "bg-indigo-50 text-indigo-700"
                                : "bg-rose-50 text-rose-600"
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
                          {srv.url} · 工具 {srv.enabled_tools.length}/{srv.discovered_tools.length} · 所有者：{srv.owner_name || srv.owner_id || "系统"}
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleRefreshMcpRow(srv)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                        >
                          <RefreshCw className="h-3 w-3" />
                          刷新
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => openEditMcp(srv)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                        >
                          <Pencil className="h-3 w-3" />
                          配置工具
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleToggleMcpEnabled(srv)}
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
                          onClick={() => void handleToggleMcpVisibility(srv)}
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
                          onClick={() => void handleDeleteMcp(srv)}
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
          ) : tab === "audit" ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 pb-2">
                <button
                  type="button"
                  onClick={() => setAuditSubTab("sql")}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    auditSubTab === "sql"
                      ? "bg-indigo-600 text-white"
                      : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                  }`}
                >
                  问数 SQL 审计
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAuditSubTab("admin");
                    void loadAdminActionLogs();
                  }}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                    auditSubTab === "admin"
                      ? "bg-indigo-600 text-white"
                      : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                  }`}
                >
                  管理操作审计 ({adminActionTotal})
                </button>
              </div>

              {auditSubTab === "admin" ? (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative min-w-[200px] flex-1">
                      <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                      <input
                        value={adminActionQuery}
                        onChange={(e) => setAdminActionQuery(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") void loadAdminActionLogs();
                        }}
                        placeholder="按操作人、动作（如 policy.create）、目标 ID 搜索..."
                        className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pr-3 pl-8 text-xs outline-none focus:border-indigo-500"
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => void loadAdminActionLogs()}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      {adminActionLoading ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      刷新
                    </button>
                    {selectedAdminLogIds.length > 0 && (
                      <button
                        type="button"
                        disabled={auditDeleteBusy}
                        onClick={() => void handleBatchDeleteAdminLogs()}
                        className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        删除所选 ({selectedAdminLogIds.length})
                      </button>
                    )}
                    {adminActionLogs.length > 0 && (
                      <button
                        type="button"
                        disabled={auditDeleteBusy}
                        onClick={() => void handleClearAdminLogs()}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        一键清空
                      </button>
                    )}
                  </div>

                  <div className="overflow-x-auto rounded-xl border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                      <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                        <tr>
                          <th className="w-9 px-3 py-2">
                            <input
                              type="checkbox"
                              checked={
                                adminActionLogs.length > 0 &&
                                selectedAdminLogIds.length === adminActionLogs.length
                              }
                              onChange={toggleAllAdminLogs}
                              className="rounded border-slate-300"
                              title="全选/取消全选"
                            />
                          </th>
                          <th className="px-3 py-2">时间</th>
                          <th className="px-3 py-2">操作人</th>
                          <th className="px-3 py-2">动作</th>
                          <th className="px-3 py-2">目标对象</th>
                          <th className="px-3 py-2">变更摘要</th>
                          <th className="px-3 py-2 text-right">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {adminActionLogs.length === 0 ? (
                          <tr>
                            <td colSpan={7} className="px-4 py-8 text-center text-slate-400">
                              暂无管理操作审计记录
                            </td>
                          </tr>
                        ) : (
                          adminActionLogs.map((item) => (
                            <tr
                              key={item.id}
                              onClick={() => setSelectedAdminLog(item)}
                              className="cursor-pointer align-top transition hover:bg-indigo-50/40"
                            >
                              <td
                                className="px-3 py-2"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <input
                                  type="checkbox"
                                  checked={selectedAdminLogIds.includes(item.id)}
                                  onChange={() => toggleAdminLogId(item.id)}
                                  className="rounded border-slate-300"
                                />
                              </td>
                              <td className="whitespace-nowrap px-3 py-2 font-mono text-[10px] text-slate-500">
                                {item.created_at
                                  ? new Date(item.created_at).toLocaleString("zh-CN", {
                                      month: "2-digit",
                                      day: "2-digit",
                                      hour: "2-digit",
                                      minute: "2-digit",
                                      second: "2-digit",
                                    })
                                  : "-"}
                              </td>
                              <td className="whitespace-nowrap px-3 py-2 font-medium text-slate-800">
                                @{item.actor_username || "-"}
                              </td>
                              <td className="whitespace-nowrap px-3 py-2">
                                <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-700">
                                  {item.action}
                                </span>
                              </td>
                              <td className="whitespace-nowrap px-3 py-2 font-mono text-[10px] text-slate-600">
                                {item.target_type}:{item.target_id}
                              </td>
                              <td className="max-w-md truncate px-3 py-2 font-mono text-[10px] text-slate-500">
                                {JSON.stringify(item.detail || {})}
                              </td>
                              <td className="whitespace-nowrap px-3 py-2 text-right">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setSelectedAdminLog(item);
                                  }}
                                  className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:border-indigo-300 hover:bg-indigo-50"
                                >
                                  <Eye className="h-3 w-3" />
                                  查看
                                </button>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : (
              <>
              {auditStats && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                    <div className="text-[11px] text-slate-500">累计问数</div>
                    <div className="mt-1 text-lg font-bold text-slate-900">
                      {auditStats.total_queries}
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                    <div className="text-[11px] text-slate-500">今日问数</div>
                    <div className="mt-1 text-lg font-bold text-indigo-700">
                      {auditStats.today_queries}
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                    <div className="text-[11px] text-slate-500">成功率</div>
                    <div className="mt-1 text-lg font-bold text-emerald-700">
                      {auditStats.success_rate}%
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3">
                    <div className="text-[11px] text-slate-500">平均耗时</div>
                    <div className="mt-1 text-lg font-bold text-slate-900">
                      {(auditStats.avg_elapsed_ms / 1000).toFixed(1)}s
                    </div>
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative min-w-[200px] flex-1">
                  <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                  <input
                    value={auditKeyword}
                    onChange={(e) => setAuditKeyword(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void loadAuditLogs();
                    }}
                    placeholder="按用户、问题关键词、知识库或 SQL 搜索..."
                    className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pr-3 pl-8 text-xs outline-none focus:border-indigo-500"
                  />
                </div>
                <select
                  value={auditStatus}
                  onChange={(e) => {
                    setAuditStatus(e.target.value);
                    void loadAuditLogs({ status: e.target.value });
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
                >
                  <option value="">全部状态</option>
                  <option value="ok">成功</option>
                  <option value="error">失败</option>
                  <option value="clarification">需澄清</option>
                </select>
                <button
                  type="button"
                  onClick={() => void loadAuditLogs()}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  {auditLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  查询
                </button>
                {selectedSqlLogIds.length > 0 && (
                  <button
                    type="button"
                    disabled={auditDeleteBusy}
                    onClick={() => void handleBatchDeleteSqlLogs()}
                    className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    删除所选 ({selectedSqlLogIds.length})
                  </button>
                )}
                {auditLogs.length > 0 && (
                  <button
                    type="button"
                    disabled={auditDeleteBusy}
                    onClick={() => void handleClearSqlLogs()}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    一键清空
                  </button>
                )}
              </div>

              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                    <tr>
                      <th className="w-9 px-3 py-2">
                        <input
                          type="checkbox"
                          checked={
                            auditLogs.length > 0 &&
                            selectedSqlLogIds.length === auditLogs.length
                          }
                          onChange={toggleAllSqlLogs}
                          className="rounded border-slate-300"
                          title="全选/取消全选"
                        />
                      </th>
                      <th className="px-3 py-2">时间</th>
                      <th className="px-3 py-2">用户</th>
                      <th className="px-3 py-2">模式 / 库</th>
                      <th className="px-3 py-2">问题与 SQL 摘要</th>
                      <th className="px-3 py-2 text-right">耗时</th>
                      <th className="px-3 py-2">状态</th>
                      <th className="px-3 py-2 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {auditLogs.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="px-4 py-8 text-center text-slate-400">
                          暂无审计日志记录
                        </td>
                      </tr>
                    ) : (
                      auditLogs.map((log) => (
                        <tr
                          key={log.id}
                          onClick={() => void openSqlLogDetail(log)}
                          className="cursor-pointer align-top transition hover:bg-indigo-50/40"
                        >
                          <td
                            className="px-3 py-2"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <input
                              type="checkbox"
                              checked={selectedSqlLogIds.includes(log.id)}
                              onChange={() => toggleSqlLogId(log.id)}
                              className="rounded border-slate-300"
                            />
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 font-mono text-[10px] text-slate-500">
                            {log.created_at
                              ? new Date(log.created_at).toLocaleString("zh-CN", {
                                  month: "2-digit",
                                  day: "2-digit",
                                  hour: "2-digit",
                                  minute: "2-digit",
                                  second: "2-digit",
                                })
                              : "-"}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 font-medium text-slate-800">
                            @{log.username || "-"}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-[11px] text-slate-600">
                            <div>{formatBilingualLabel(log.mode)}</div>
                            <div className="font-mono text-[10px] text-slate-400">
                              {log.knowledge_base_id}
                            </div>
                          </td>
                          <td className="max-w-sm px-3 py-2">
                            <div className="truncate font-medium text-slate-800" title={log.query_text}>
                              {log.query_text || "（自主体检）"}
                            </div>
                            {log.sql_preview && (
                              <div
                                className="mt-0.5 truncate font-mono text-[10px] text-slate-400"
                                title={log.sql_preview}
                              >
                                SQL({log.sql_count}): {log.sql_preview}
                              </div>
                            )}
                            {log.error_message && (
                              <div className="mt-0.5 truncate text-[10px] text-rose-600" title={log.error_message}>
                                {log.error_message}
                              </div>
                            )}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-right font-mono text-[11px] text-slate-600">
                            {(log.elapsed_ms / 1000).toFixed(1)}s
                          </td>
                          <td className="whitespace-nowrap px-3 py-2">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                log.status === "ok"
                                  ? "bg-emerald-50 text-emerald-700"
                                  : log.status === "error"
                                    ? "bg-rose-50 text-rose-700"
                                    : "bg-amber-50 text-amber-700"
                              }`}
                            >
                              {log.status === "ok"
                                ? "成功"
                                : log.status === "error"
                                  ? "失败"
                                  : "需澄清"}
                            </span>
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-right">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                void openSqlLogDetail(log);
                              }}
                              className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-indigo-700 hover:border-indigo-300 hover:bg-indigo-50"
                            >
                              <Eye className="h-3 w-3" />
                              查看
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
              </>
              )}
            </div>
          ) : null}
          {tab === "feedback" && (
            <AdminFeedbackTab
              knowledgeBases={knowledgeBases}
              onStatsLoaded={(st) => setPendingFeedbackCount(st.pending_count)}
              onError={setError}
              onNotice={setNotice}
            />
          )}
          {tab === "observability" && (
            <AdminObservabilityTab onError={setError} onNotice={setNotice} />
          )}
          {tab === "access" && (
            <AdminAccessTab
              users={users}
              knowledgeBases={knowledgeBases}
              onRefreshUsers={loadAdminData}
              onRefreshKbs={onRefreshKbs}
              onError={setError}
              onNotice={setNotice}
            />
          )}
          </div>
        </div>
      </div>

      {selectedSqlLog && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/50 p-4"
          onClick={() => setSelectedSqlLog(null)}
        >
          <div
            className="flex max-h-[88vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h4 className="text-sm font-bold text-slate-900">问数 SQL 审计详情</h4>
                <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                  ID: {selectedSqlLog.id}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedSqlLog(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-xs">
              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                  用户：@{selectedSqlLog.username || "-"}
                </span>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-600">
                  知识库：{selectedSqlLog.knowledge_base_id}
                </span>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-600">
                  模式：{formatBilingualLabel(selectedSqlLog.mode)}
                </span>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-slate-700">
                  耗时：{(selectedSqlLog.elapsed_ms / 1000).toFixed(2)}s
                </span>
                <span
                  className={`rounded-full px-2.5 py-0.5 font-semibold ${
                    selectedSqlLog.status === "ok"
                      ? "bg-emerald-50 text-emerald-700"
                      : selectedSqlLog.status === "error"
                        ? "bg-rose-50 text-rose-700"
                        : "bg-amber-50 text-amber-700"
                  }`}
                >
                  {selectedSqlLog.status === "ok"
                    ? "成功"
                    : selectedSqlLog.status === "error"
                      ? "失败"
                      : "需澄清"}
                </span>
                {sqlLogDetail?.cache_hit && (
                  <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-700 ring-1 ring-emerald-200/70">
                    ⚡ 热点缓存命中 · 0 Token
                  </span>
                )}
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                <div className="text-[10px] font-semibold text-slate-500">原始提问</div>
                <div className="mt-1 whitespace-pre-wrap text-sm font-medium text-slate-900">
                  {selectedSqlLog.query_text || "（自主体检）"}
                </div>
                {selectedSqlLog.created_at && (
                  <div className="mt-1 font-mono text-[10px] text-slate-400">
                    {new Date(selectedSqlLog.created_at).toLocaleString("zh-CN")}
                  </div>
                )}
              </div>

              <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">输入 Tokens</div>
                  <div className="mt-0.5 font-mono font-semibold text-slate-800">
                    {(sqlLogDetail?.prompt_tokens ?? selectedSqlLog.prompt_tokens ?? 0).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">输出 Tokens</div>
                  <div className="mt-0.5 font-mono font-semibold text-slate-800">
                    {(sqlLogDetail?.completion_tokens ?? selectedSqlLog.completion_tokens ?? 0).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">总 Tokens</div>
                  <div className="mt-0.5 font-mono font-semibold text-indigo-700">
                    {(sqlLogDetail?.total_tokens ?? selectedSqlLog.total_tokens ?? 0).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">模型调用</div>
                  <div className="mt-0.5 font-mono font-semibold text-slate-800">
                    {sqlLogDetail?.llm_calls ?? selectedSqlLog.llm_calls ?? 0} 次
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
                  <div className="text-[10px] text-slate-400">预估费用</div>
                  <div className="mt-0.5 font-mono font-semibold text-emerald-700">
                    ¥{(sqlLogDetail?.estimated_cost_cny ?? selectedSqlLog.estimated_cost_cny ?? 0).toFixed(4)}
                  </div>
                </div>
              </div>

              {(sqlLogDetail?.error_message || selectedSqlLog.error_message) && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-rose-800">
                  <div className="text-[10px] font-semibold">错误信息</div>
                  <div className="mt-1 whitespace-pre-wrap font-mono text-[11px]">
                    {sqlLogDetail?.error_message || selectedSqlLog.error_message}
                  </div>
                </div>
              )}

              {sqlLogDetailLoading ? (
                <div className="flex items-center justify-center gap-2 py-8 text-slate-500">
                  <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
                  <span>正在加载完整 SQL 与回复摘要...</span>
                </div>
              ) : sqlLogDetailError ? (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-800">
                  {sqlLogDetailError}
                </div>
              ) : (
                <>
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-semibold text-slate-700">
                        执行 SQL 明细（{sqlLogDetail?.sql_entries?.length || 0} 条）
                      </span>
                      {sqlLogDetail?.session_deleted && (
                        <span className="text-[10px] text-amber-600">
                          原会话已清理，仅展示审计表中的 SQL 摘要
                        </span>
                      )}
                    </div>
                    {sqlLogDetail?.sql_entries && sqlLogDetail.sql_entries.length > 0 ? (
                      sqlLogDetail.sql_entries.map((entry, idx) => (
                        <div
                          key={`${entry.title}-${idx}`}
                          className="overflow-hidden rounded-xl border border-slate-200"
                        >
                          <div className="flex items-center justify-between bg-slate-50 px-3 py-1.5 text-[11px]">
                            <span className="font-medium text-slate-700">{entry.title}</span>
                            <button
                              type="button"
                              onClick={() => copyAuditText(`sql-${idx}`, entry.sql)}
                              className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
                            >
                              <Copy className="h-3 w-3" />
                              {copiedAuditKey === `sql-${idx}` ? "已复制" : "复制 SQL"}
                            </button>
                          </div>
                          <pre className="max-h-72 overflow-auto bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100 whitespace-pre-wrap break-all">
                            {entry.sql}
                          </pre>
                        </div>
                      ))
                    ) : (
                      <div className="rounded-lg border border-dashed border-slate-200 py-4 text-center text-slate-400">
                        本次请求无 SQL 执行记录
                      </div>
                    )}
                  </div>

                  {sqlLogDetail?.answer_text && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold text-slate-700">回复内容摘要</div>
                      <div className="max-h-56 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs leading-relaxed text-slate-700">
                        {sqlLogDetail.answer_text}
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {selectedAdminLog && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/50 p-4"
          onClick={() => setSelectedAdminLog(null)}
        >
          <div
            className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h4 className="text-sm font-bold text-slate-900">管理操作审计详情</h4>
                <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                  ID: {selectedAdminLog.id}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSelectedAdminLog(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4 text-xs">
              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-medium text-slate-700">
                  操作人：@{selectedAdminLog.actor_username || "-"}
                </span>
                <span className="rounded bg-indigo-50 px-2 py-0.5 font-mono font-semibold text-indigo-700">
                  {selectedAdminLog.action}
                </span>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-slate-600">
                  {selectedAdminLog.target_type}:{selectedAdminLog.target_id}
                </span>
                {selectedAdminLog.created_at && (
                  <span className="text-slate-400">
                    {new Date(selectedAdminLog.created_at).toLocaleString("zh-CN")}
                  </span>
                )}
              </div>
              <div className="overflow-hidden rounded-xl border border-slate-200">
                <div className="flex items-center justify-between bg-slate-50 px-3 py-1.5 text-[11px]">
                  <span className="font-medium text-slate-700">变更详情（JSON）</span>
                  <button
                    type="button"
                    onClick={() =>
                      copyAuditText(
                        "admin-json",
                        JSON.stringify(selectedAdminLog.detail || {}, null, 2)
                      )
                    }
                    className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 text-[10px] text-slate-600 hover:border-indigo-300 hover:text-indigo-700"
                  >
                    <Copy className="h-3 w-3" />
                    {copiedAuditKey === "admin-json" ? "已复制" : "复制 JSON"}
                  </button>
                </div>
                <pre className="max-h-96 overflow-auto bg-slate-900 p-3 font-mono text-[11px] leading-relaxed text-slate-100 whitespace-pre-wrap break-all">
                  {JSON.stringify(selectedAdminLog.detail || {}, null, 2)}
                </pre>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
