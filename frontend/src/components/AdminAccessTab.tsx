import { useEffect, useState, type FormEvent } from "react";
import {
  Building2,
  CheckCircle2,
  EyeOff,
  Filter,
  Loader2,
  Plus,
  Play,
  Power,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import {
  createAdminDepartment,
  createAdminPolicy,
  deleteAdminDepartment,
  deleteAdminPolicy,
  fetchAdminDepartments,
  fetchAdminPolicies,
  fetchPolicySuggestions,
  previewAdminAccessPolicy,
  setAdminUserDepartments,
  updateAdminPolicy,
  updateKbVisibility,
} from "../lib/api";
import type {
  AdminUserSummary,
  DepartmentItem,
  KbAccessPolicyItem,
  KnowledgeBaseSummary,
  PolicyPreviewResponse,
  SensitiveColumnSuggestion,
} from "../types/api";

interface AdminAccessTabProps {
  users: AdminUserSummary[];
  knowledgeBases: KnowledgeBaseSummary[];
  onRefreshUsers: () => Promise<void>;
  onRefreshKbs: () => Promise<void>;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

const MASK_LABELS: Record<KbAccessPolicyItem["mask_strategy"], string> = {
  phone: "手机号 (138****1234)",
  email: "邮箱 (ab***@xx.com)",
  id_card: "身份证 (首4尾4)",
  bank_card: "银行卡 (首4尾4)",
  name: "姓名 (张*三)",
  redact: "完全隐藏 (***已脱敏***)",
  hash: "哈希摘要 (SHA256)",
};

export function AdminAccessTab({
  users,
  knowledgeBases,
  onRefreshUsers,
  onRefreshKbs,
  onError,
  onNotice,
}: AdminAccessTabProps) {
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [policies, setPolicies] = useState<KbAccessPolicyItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [previewUserId, setPreviewUserId] = useState("");
  const [previewKbId, setPreviewKbId] = useState("");
  const [previewSql, setPreviewSql] = useState("SELECT * FROM fact_orders LIMIT 5");
  const [previewExecute, setPreviewExecute] = useState(true);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewResult, setPreviewResult] = useState<PolicyPreviewResponse | null>(null);

  const handleRunPolicyPreview = async () => {
    const uid = previewUserId || users[0]?.id || "";
    const kbid = previewKbId || knowledgeBases[0]?.id || "";
    if (!uid || !kbid || !previewSql.trim()) {
      onError("请选择测试用户、知识库并填写预览 SQL");
      return;
    }
    setPreviewBusy(true);
    onError(null);
    try {
      const res = await previewAdminAccessPolicy({
        user_id: uid,
        knowledge_base_id: kbid,
        sql: previewSql.trim(),
        execute_sample: previewExecute,
      });
      setPreviewResult(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : "权限试跑失败");
    } finally {
      setPreviewBusy(false);
    }
  };

  const [newDeptName, setNewDeptName] = useState("");
  const [newDeptDesc, setNewDeptDesc] = useState("");

  const [userDeptDrafts, setUserDeptDrafts] = useState<Record<string, string[]>>({});
  const [kbDeptDrafts, setKbDeptDrafts] = useState<Record<string, string[]>>({});

  const [showPolForm, setShowPolForm] = useState(false);
  const [polKbId, setPolKbId] = useState(knowledgeBases[0]?.id || "");
  const [polName, setPolName] = useState("");
  const [polType, setPolType] = useState<"rls" | "mask">("rls");
  const [polTargetType, setPolTargetType] =
    useState<KbAccessPolicyItem["target_type"]>("all_users");
  const [polTargetId, setPolTargetId] = useState("");
  const [polTable, setPolTable] = useState("");
  const [polCol, setPolCol] = useState("");
  const [polValues, setPolValues] = useState("");
  const [polMask, setPolMask] = useState<KbAccessPolicyItem["mask_strategy"]>("phone");
  const [scanKbId, setScanKbId] = useState(knowledgeBases[0]?.id || "");
  const [scanning, setScanning] = useState(false);
  const [suggestions, setSuggestions] = useState<SensitiveColumnSuggestion[] | null>(null);
  const [batchProtecting, setBatchProtecting] = useState(false);

  const handleScanSensitive = async () => {
    const targetKbId = scanKbId || polKbId || knowledgeBases[0]?.id || "";
    if (!targetKbId) {
      onError("请先选择要扫描的知识库");
      return;
    }
    setScanning(true);
    onError(null);
    try {
      const res = await fetchPolicySuggestions(targetKbId);
      setSuggestions(res.suggestions);
      setScanKbId(targetKbId);
      onNotice(
        res.suggestions.length > 0
          ? `扫描完成，发现 ${res.suggestions.length} 个疑似敏感字段`
          : "扫描完成，未发现疑似敏感字段"
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "扫描敏感字段失败");
    } finally {
      setScanning(false);
    }
  };

  const handleProtectSuggestion = async (s: SensitiveColumnSuggestion) => {
    const targetKbId = scanKbId || polKbId || knowledgeBases[0]?.id || "";
    if (!targetKbId) return;
    const key = `protect-${s.table_name}.${s.column_name}`;
    setBusyId(key);
    onError(null);
    try {
      await createAdminPolicy({
        knowledge_base_id: targetKbId,
        name: `自动脱敏·${s.table_name}.${s.column_name}`,
        target_type: "all_users",
        target_id: "",
        policy_type: "mask",
        table_name: s.table_name,
        column_name: s.column_name,
        allowed_values: [],
        mask_strategy: s.suggested_strategy,
        is_enabled: true,
      });
      await loadAll();
      setSuggestions((prev) =>
        prev
          ? prev.map((item) =>
              item.table_name === s.table_name && item.column_name === s.column_name
                ? { ...item, already_protected: true }
                : item
            )
          : prev
      );
      onNotice(`已为 ${s.table_name}.${s.column_name} 启用脱敏保护`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "启用脱敏失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleProtectAllSuggestions = async () => {
    const targetKbId = scanKbId || polKbId || knowledgeBases[0]?.id || "";
    const pending = (suggestions || []).filter((s) => !s.already_protected);
    if (!targetKbId || pending.length === 0) return;
    setBatchProtecting(true);
    onError(null);
    try {
      for (const s of pending) {
        await createAdminPolicy({
          knowledge_base_id: targetKbId,
          name: `自动脱敏·${s.table_name}.${s.column_name}`,
          target_type: "all_users",
          target_id: "",
          policy_type: "mask",
          table_name: s.table_name,
          column_name: s.column_name,
          allowed_values: [],
          mask_strategy: s.suggested_strategy,
          is_enabled: true,
        });
      }
      await loadAll();
      setSuggestions((prev) =>
        prev ? prev.map((item) => ({ ...item, already_protected: true })) : prev
      );
      onNotice(`已批量为 ${pending.length} 个敏感字段启用脱敏保护`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "批量启用脱敏失败");
    } finally {
      setBatchProtecting(false);
    }
  };

  const loadAll = async () => {
    setLoading(true);
    try {
      const [depts, pols] = await Promise.all([
        fetchAdminDepartments(),
        fetchAdminPolicies(),
      ]);
      setDepartments(depts);
      setPolicies(pols);
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载部门与安全策略失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const next: Record<string, string[]> = {};
    for (const u of users) next[u.id] = u.department_ids || [];
    setUserDeptDrafts(next);
  }, [users]);

  useEffect(() => {
    const next: Record<string, string[]> = {};
    for (const kb of knowledgeBases) next[kb.id] = kb.department_ids || [];
    setKbDeptDrafts(next);
    if (!polKbId && knowledgeBases.length > 0) setPolKbId(knowledgeBases[0].id);
  }, [knowledgeBases, polKbId]);

  const handleCreateDept = async (e: FormEvent) => {
    e.preventDefault();
    if (!newDeptName.trim()) return;
    setBusyId("dept-create");
    onError(null);
    onNotice(null);
    try {
      await createAdminDepartment(newDeptName.trim(), newDeptDesc.trim());
      setNewDeptName("");
      setNewDeptDesc("");
      onNotice("已创建部门");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "创建部门失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteDept = async (dept: DepartmentItem) => {
    if (!window.confirm(`确定删除部门「${dept.name}」？关联关系将被清除。`)) return;
    setBusyId(dept.id);
    onError(null);
    try {
      await deleteAdminDepartment(dept.id);
      await Promise.all([loadAll(), onRefreshUsers(), onRefreshKbs()]);
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除部门失败");
    } finally {
      setBusyId(null);
    }
  };

  const toggleDraftItem = (
    setter: React.Dispatch<React.SetStateAction<Record<string, string[]>>>,
    ownerId: string,
    deptId: string
  ) => {
    setter((prev) => {
      const cur = new Set(prev[ownerId] || []);
      if (cur.has(deptId)) cur.delete(deptId);
      else cur.add(deptId);
      return { ...prev, [ownerId]: Array.from(cur) };
    });
  };

  const handleSaveUserDepts = async (u: AdminUserSummary) => {
    setBusyId(`u-${u.id}`);
    onError(null);
    onNotice(null);
    try {
      await setAdminUserDepartments(u.id, userDeptDrafts[u.id] || []);
      await Promise.all([onRefreshUsers(), loadAll()]);
      onNotice(`已保存「${u.username}」的部门归属`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "保存用户部门失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleSaveKbSharing = async (
    kb: KnowledgeBaseSummary,
    vis: "public" | "team" | "private"
  ) => {
    setBusyId(`kb-${kb.id}`);
    onError(null);
    onNotice(null);
    try {
      await updateKbVisibility(kb.id, vis, vis === "team" ? kbDeptDrafts[kb.id] || [] : []);
      await Promise.all([onRefreshKbs(), loadAll()]);
      onNotice(
        `知识库「${kb.name}」已设为${
          vis === "public" ? "全员公共" : vis === "team" ? "部门共享" : "私有"
        }`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "更新共享策略失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleCreatePolicy = async (e: FormEvent) => {
    e.preventDefault();
    if (!polKbId || !polName.trim() || !polCol.trim()) {
      onError("请填写知识库、策略名称与目标字段名");
      return;
    }
    setBusyId("pol-create");
    onError(null);
    onNotice(null);
    try {
      await createAdminPolicy({
        knowledge_base_id: polKbId,
        name: polName.trim(),
        target_type: polTargetType,
        target_id: polTargetType === "all_users" ? "" : polTargetId.trim(),
        policy_type: polType,
        table_name: polTable.trim(),
        column_name: polCol.trim(),
        allowed_values:
          polType === "rls"
            ? polValues
                .split(/[,，]/)
                .map((s) => s.trim())
                .filter(Boolean)
            : [],
        mask_strategy: polMask,
        is_enabled: true,
      });
      setPolName("");
      setPolTable("");
      setPolCol("");
      setPolValues("");
      setShowPolForm(false);
      onNotice("已创建数据安全策略");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "创建策略失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleTogglePolicy = async (p: KbAccessPolicyItem) => {
    setBusyId(p.id);
    try {
      await updateAdminPolicy(p.id, { is_enabled: !p.is_enabled });
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "切换策略状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeletePolicy = async (p: KbAccessPolicyItem) => {
    if (!window.confirm(`确定删除策略「${p.name}」吗？`)) return;
    setBusyId(p.id);
    try {
      await deleteAdminPolicy(p.id);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除策略失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-5">
      {/* 1. Departments */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-900">
            <Building2 className="h-4 w-4 text-indigo-600" />
            企业部门管理（{departments.length}）
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
            刷新
          </button>
        </div>

        <form onSubmit={(e) => void handleCreateDept(e)} className="flex flex-wrap gap-2">
          <input
            value={newDeptName}
            onChange={(e) => setNewDeptName(e.target.value)}
            placeholder="新部门名称，如：华东销售部 / 财务组"
            className="flex-1 min-w-[180px] rounded-lg border border-slate-200 px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <input
            value={newDeptDesc}
            onChange={(e) => setNewDeptDesc(e.target.value)}
            placeholder="描述（可选）"
            className="flex-1 min-w-[160px] rounded-lg border border-slate-200 px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
          />
          <button
            type="submit"
            disabled={busyId === "dept-create"}
            className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            新增部门
          </button>
        </form>

        {departments.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {departments.map((d) => (
              <div
                key={d.id}
                className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs"
              >
                <span className="font-semibold text-slate-800">{d.name}</span>
                <span className="text-[10px] text-slate-500">
                  {d.member_count} 人 · {d.kb_count} 库
                </span>
                <button
                  type="button"
                  disabled={busyId === d.id}
                  onClick={() => void handleDeleteDept(d)}
                  className="text-slate-400 hover:text-rose-600"
                  title="删除部门"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 2. User department assignment & KB team sharing */}
      {departments.length > 0 && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
            <div className="text-xs font-semibold text-slate-900">用户所属部门分配</div>
            <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
              {users.map((u) => (
                <div
                  key={u.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 p-2"
                >
                  <span className="text-xs font-medium text-slate-800">{u.username}</span>
                  <div className="flex flex-wrap items-center gap-1">
                    {departments.map((d) => {
                      const active = (userDeptDrafts[u.id] || []).includes(d.id);
                      return (
                        <button
                          key={d.id}
                          type="button"
                          onClick={() => toggleDraftItem(setUserDeptDrafts, u.id, d.id)}
                          className={`rounded px-2 py-0.5 text-[10px] font-medium transition ${
                            active
                              ? "bg-indigo-600 text-white"
                              : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-100"
                          }`}
                        >
                          {d.name}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      disabled={busyId === `u-${u.id}`}
                      onClick={() => void handleSaveUserDepts(u)}
                      className="inline-flex items-center gap-0.5 rounded bg-emerald-600 px-2 py-0.5 text-[10px] font-medium text-white hover:bg-emerald-500"
                    >
                      <Save className="h-2.5 w-2.5" />
                      保存
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2.5">
            <div className="text-xs font-semibold text-slate-900">知识库部门共享设置</div>
            <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
              {knowledgeBases.map((kb) => (
                <div
                  key={kb.id}
                  className="space-y-1.5 rounded-lg bg-slate-50 p-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-slate-800">{kb.name}</span>
                    <div className="flex items-center gap-1">
                      {(["public", "team", "private"] as const).map((vis) => (
                        <button
                          key={vis}
                          type="button"
                          disabled={busyId === `kb-${kb.id}`}
                          onClick={() => void handleSaveKbSharing(kb, vis)}
                          className={`rounded px-2 py-0.5 text-[10px] font-medium ${
                            (kb.visibility || "private") === vis
                              ? "bg-indigo-600 text-white"
                              : "border border-slate-200 bg-white text-slate-600"
                          }`}
                        >
                          {vis === "public" ? "公共" : vis === "team" ? "部门" : "私有"}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    {departments.map((d) => {
                      const active = (kbDeptDrafts[kb.id] || []).includes(d.id);
                      return (
                        <button
                          key={d.id}
                          type="button"
                          onClick={() => toggleDraftItem(setKbDeptDrafts, kb.id, d.id)}
                          className={`rounded px-2 py-0.5 text-[10px] ${
                            active
                              ? "bg-violet-600 text-white"
                              : "border border-slate-200 bg-white text-slate-500"
                          }`}
                        >
                          {d.name}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      disabled={busyId === `kb-${kb.id}`}
                      onClick={() => void handleSaveKbSharing(kb, "team")}
                      className="rounded bg-violet-50 px-2 py-0.5 text-[10px] font-medium text-violet-700 hover:bg-violet-100"
                    >
                      按所选部门共享
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* 3. RLS & Column Masking Policies */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-900">
            <Filter className="h-4 w-4 text-amber-600" />
            行级过滤（RLS）与敏感字段脱敏策略（{policies.length}）
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {knowledgeBases.length > 0 && (
              <div className="flex items-center gap-1.5">
                <select
                  value={scanKbId || polKbId || knowledgeBases[0]?.id || ""}
                  onChange={(e) => setScanKbId(e.target.value)}
                  className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs outline-none"
                  aria-label="选择要扫描的知识库"
                >
                  {knowledgeBases.map((kb) => (
                    <option key={kb.id} value={kb.id}>
                      {kb.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={scanning}
                  onClick={() => void handleScanSensitive()}
                  className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                >
                  {scanning ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  一键扫描敏感字段
                </button>
              </div>
            )}
            <button
              type="button"
              onClick={() => setShowPolForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              {showPolForm ? "收起表单" : "新增策略"}
            </button>
          </div>
        </div>

        {suggestions && (
          <div className="rounded-xl border border-rose-200 bg-rose-50/40 p-3 space-y-2 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-semibold text-rose-900">
                <ShieldCheck className="h-4 w-4 text-rose-600" />
                敏感字段扫描结果（{suggestions.length}）
              </div>
              <div className="flex items-center gap-2">
                {suggestions.some((s) => !s.already_protected) && (
                  <button
                    type="button"
                    disabled={batchProtecting}
                    onClick={() => void handleProtectAllSuggestions()}
                    className="inline-flex items-center gap-1 rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-rose-500 disabled:opacity-50"
                  >
                    {batchProtecting && <Loader2 className="h-3 w-3 animate-spin" />}
                    全部启用保护
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setSuggestions(null)}
                  className="rounded-md px-2 py-1 text-[11px] text-slate-500 hover:bg-white/70"
                >
                  关闭
                </button>
              </div>
            </div>
            {suggestions.length === 0 ? (
              <div className="text-[11px] text-slate-500">
                未在当前知识库元数据中识别到明显的手机号、邮箱、身份证、银行卡、姓名或成本底价字段。
              </div>
            ) : (
              <div className="max-h-60 space-y-1.5 overflow-y-auto pr-1">
                {suggestions.map((s) => {
                  const rowKey = `${s.table_name}.${s.column_name}`;
                  return (
                    <div
                      key={rowKey}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-100 bg-white px-2.5 py-1.5"
                    >
                      <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                        <span className="font-mono font-semibold text-slate-800">{rowKey}</span>
                        {s.description && (
                          <span className="text-[11px] text-slate-500">({s.description})</span>
                        )}
                        <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700">
                          {s.reason}
                        </span>
                        <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                          推荐：{MASK_LABELS[s.suggested_strategy]}
                        </span>
                      </div>
                      {s.already_protected ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
                          <CheckCircle2 className="h-3 w-3" />
                          已受保护
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={busyId === `protect-${rowKey}` || batchProtecting}
                          onClick={() => void handleProtectSuggestion(s)}
                          className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                        >
                          {busyId === `protect-${rowKey}` && (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          )}
                          一键保护
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {showPolForm && (
          <form
            onSubmit={(e) => void handleCreatePolicy(e)}
            className="grid grid-cols-1 gap-2.5 rounded-xl border border-amber-200 bg-amber-50/40 p-3 sm:grid-cols-3"
          >
            <select
              value={polKbId}
              onChange={(e) => setPolKbId(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
            >
              {knowledgeBases.map((kb) => (
                <option key={kb.id} value={kb.id}>
                  {kb.name}
                </option>
              ))}
            </select>
            <input
              value={polName}
              onChange={(e) => setPolName(e.target.value)}
              placeholder="策略名称，如：华东大区行隔离"
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
            />
            <select
              value={polType}
              onChange={(e) => setPolType(e.target.value as "rls" | "mask")}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
            >
              <option value="rls">行级过滤（RLS）</option>
              <option value="mask">敏感字段脱敏（Mask）</option>
            </select>

            <select
              value={polTargetType}
              onChange={(e) =>
                setPolTargetType(e.target.value as KbAccessPolicyItem["target_type"])
              }
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
            >
              <option value="all_users">全部普通用户</option>
              <option value="department">指定部门</option>
              <option value="user">指定用户 ID</option>
            </select>
            {polTargetType === "department" ? (
              <select
                value={polTargetId}
                onChange={(e) => setPolTargetId(e.target.value)}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
              >
                <option value="">选择部门</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            ) : polTargetType === "user" ? (
              <select
                value={polTargetId}
                onChange={(e) => setPolTargetId(e.target.value)}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
              >
                <option value="">选择用户</option>
                {users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.username}
                  </option>
                ))}
              </select>
            ) : (
              <input
                disabled
                placeholder="全员普通用户生效（管理员不受限）"
                className="rounded-lg border border-slate-200 bg-slate-100 px-2.5 py-1.5 text-xs text-slate-400"
              />
            )}

            <input
              value={polTable}
              onChange={(e) => setPolTable(e.target.value)}
              placeholder="表名（可选，留空匹配全部表）"
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs outline-none"
            />
            <input
              value={polCol}
              onChange={(e) => setPolCol(e.target.value)}
              placeholder="字段名（必填，如 region / phone）"
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-xs outline-none"
            />
            {polType === "rls" ? (
              <input
                value={polValues}
                onChange={(e) => setPolValues(e.target.value)}
                placeholder="允许取值（逗号分隔，如：华东,华南）"
                className="sm:col-span-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
              />
            ) : (
              <select
                value={polMask}
                onChange={(e) =>
                  setPolMask(e.target.value as KbAccessPolicyItem["mask_strategy"])
                }
                className="sm:col-span-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none"
              >
                {Object.entries(MASK_LABELS).map(([k, lbl]) => (
                  <option key={k} value={k}>
                    {lbl}
                  </option>
                ))}
              </select>
            )}

            <div className="sm:col-span-3 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowPolForm(false)}
                className="rounded-md border border-slate-200 bg-white px-3 py-1 text-xs text-slate-600"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={busyId === "pol-create"}
                className="inline-flex items-center gap-1 rounded-md bg-amber-600 px-3 py-1 text-xs font-medium text-white hover:bg-amber-500"
              >
                {busyId === "pol-create" && <Loader2 className="h-3 w-3 animate-spin" />}
                保存策略
              </button>
            </div>
          </form>
        )}

        {policies.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-200 py-6 text-center text-xs text-slate-500">
            暂未配置 RLS 或敏感字段脱敏策略。普通用户执行 SQL 与零模型刷新报表时会自动强制生效。
          </div>
        ) : (
          <div className="space-y-2">
            {policies.map((p) => (
              <div
                key={p.id}
                className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-2.5 text-xs ${
                  p.is_enabled ? "border-slate-200 bg-white" : "border-slate-200/70 bg-slate-50 opacity-65"
                }`}
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      p.policy_type === "rls"
                        ? "bg-indigo-50 text-indigo-700"
                        : "bg-rose-50 text-rose-700"
                    }`}
                  >
                    {p.policy_type === "rls" ? (
                      <>
                        <Filter className="h-2.5 w-2.5" />
                        RLS
                      </>
                    ) : (
                      <>
                        <EyeOff className="h-2.5 w-2.5" />
                        脱敏
                      </>
                    )}
                  </span>
                  <span className="font-semibold text-slate-800">{p.name}</span>
                  <span className="font-mono text-[10px] text-slate-500">
                    {p.table_name ? `${p.table_name}.` : "*. "}
                    {p.column_name}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {p.policy_type === "rls"
                      ? `允许：[${p.allowed_values.join(", ") || "空（全拦截）"}]`
                      : MASK_LABELS[p.mask_strategy] || p.mask_strategy}
                  </span>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => void handleTogglePolicy(p)}
                    className="rounded border border-slate-200 p-1 hover:bg-slate-50"
                    title={p.is_enabled ? "停用" : "启用"}
                  >
                    <Power
                      className={`h-3.5 w-3.5 ${
                        p.is_enabled ? "text-emerald-600" : "text-slate-400"
                      }`}
                    />
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeletePolicy(p)}
                    className="rounded border border-slate-200 p-1 text-slate-400 hover:border-rose-200 hover:text-rose-600"
                    title="删除策略"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-indigo-200/80 bg-indigo-50/30 p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h4 className="text-sm font-semibold text-slate-900">权限规则试跑预览（沙盒）</h4>
            <p className="text-[11px] text-slate-500">
              选择任意成员与知识库，模拟该成员执行 SQL 后自动注入的行级过滤（RLS）与列脱敏效果
            </p>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <select
            value={previewUserId || users[0]?.id || ""}
            onChange={(e) => setPreviewUserId(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          >
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.display_name || u.username}（@{u.username} · {u.role === "admin" ? "管理员" : "成员"}）
              </option>
            ))}
          </select>
          <select
            value={previewKbId || knowledgeBases[0]?.id || ""}
            onChange={(e) => {
              const nextKbId = e.target.value;
              setPreviewKbId(nextKbId);
              const kb = knowledgeBases.find((k) => k.id === nextKbId);
              if (kb?.tables?.[0]) {
                setPreviewSql(`SELECT * FROM ${kb.tables[0]} LIMIT 5`);
              }
            }}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
          >
            {knowledgeBases.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name}（{kb.tables.slice(0, 2).join(", ")}）
              </option>
            ))}
          </select>
        </div>
        <textarea
          rows={2}
          value={previewSql}
          onChange={(e) => setPreviewSql(e.target.value)}
          className="w-full rounded-lg border border-slate-200 bg-white p-2 font-mono text-xs outline-none focus:border-indigo-500"
          placeholder="输入待验证的 SELECT 查询..."
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
            <input
              type="checkbox"
              checked={previewExecute}
              onChange={(e) => setPreviewExecute(e.target.checked)}
              className="rounded border-slate-300"
            />
            执行样例查询（最多返回 10 行脱敏结果）
          </label>
          <button
            type="button"
            disabled={previewBusy}
            onClick={() => void handleRunPolicyPreview()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {previewBusy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            试跑验证
          </button>
        </div>

        {previewResult && (
          <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                  previewResult.can_access_kb
                    ? "bg-emerald-50 text-emerald-700"
                    : "bg-rose-50 text-rose-700"
                }`}
              >
                知识库权限：{previewResult.can_access_kb ? "允许访问" : "已拦截（无权限）"}
              </span>
              <span className="rounded bg-indigo-50 px-2 py-0.5 text-[10px] text-indigo-700">
                命中 RLS：{previewResult.rls_rules.length} 条
              </span>
              <span className="rounded bg-rose-50 px-2 py-0.5 text-[10px] text-rose-700">
                命中脱敏：{previewResult.mask_rules.length} 条
              </span>
            </div>
            <div>
              <div className="mb-1 text-[10px] font-semibold text-slate-500">改写后实际执行 SQL：</div>
              <pre className="overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-100">
                {previewResult.rewritten_sql}
              </pre>
            </div>
            {previewResult.execution_error && (
              <div className="rounded bg-rose-50 px-2 py-1 text-[11px] text-rose-700">
                样例查询执行失败：{previewResult.execution_error}
              </div>
            )}
            {previewResult.sample_columns.length > 0 && previewResult.sample_rows.length > 0 && (
              <div className="overflow-x-auto rounded border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-[11px]">
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      {previewResult.sample_columns.map((c) => (
                        <th key={c} className="whitespace-nowrap px-2 py-1">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {previewResult.sample_rows.map((row, idx) => (
                      <tr key={idx}>
                        {previewResult.sample_columns.map((c) => (
                          <td key={c} className="whitespace-nowrap px-2 py-1 text-slate-700">
                            {row[c] === null || row[c] === undefined ? "-" : String(row[c])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
