import { useState, type FormEvent } from "react";
import { KeyRound, Loader2, Shield, UserCheck, UserX } from "lucide-react";
import {
  adminCreateUser,
  adminResetUserPassword,
  adminUpdateUser,
} from "../lib/api";
import type { AdminUserSummary, UserProfile } from "../types/api";

interface AdminUsersTabProps {
  currentUser: UserProfile;
  users: AdminUserSummary[];
  loading: boolean;
  showCreateForm: boolean;
  onCloseCreateForm: () => void;
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function AdminUsersTab({
  currentUser,
  users,
  loading,
  showCreateForm,
  onCloseCreateForm,
  onRefresh,
  onError,
  onNotice,
}: AdminUsersTabProps) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [newUsername, setNewUsername] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<"user" | "admin">("user");

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    if (!newUsername.trim() || newPassword.length < 6) {
      onError("请填写用户名且密码至少 6 位");
      return;
    }
    setBusyId("create");
    onError(null);
    onNotice(null);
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
      onCloseCreateForm();
      onNotice("已创建新用户");
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "创建用户失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleRole = async (u: AdminUserSummary) => {
    const nextRole = u.role === "admin" ? "user" : "admin";
    setBusyId(u.id);
    onError(null);
    onNotice(null);
    try {
      await adminUpdateUser(u.id, { role: nextRole });
      onNotice(`已将「${u.username}」设为${nextRole === "admin" ? "管理员" : "普通成员"}`);
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "更新角色失败");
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
    onError(null);
    onNotice(null);
    try {
      await adminUpdateUser(u.id, { is_active: nextActive });
      onNotice(`已${nextActive ? "启用" : "停用"}用户「${u.username}」`);
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "更新状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleResetPassword = async (u: AdminUserSummary) => {
    const pwd = window.prompt(`为用户「${u.username}」设置新密码（至少 6 位）：`);
    if (pwd === null) return;
    if (pwd.length < 6) {
      onError("新密码长度至少为 6 位");
      return;
    }
    setBusyId(u.id);
    onError(null);
    onNotice(null);
    try {
      await adminResetUserPassword(u.id, pwd);
      onNotice(`已重置「${u.username}」的密码`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "重置密码失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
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
  );
}
