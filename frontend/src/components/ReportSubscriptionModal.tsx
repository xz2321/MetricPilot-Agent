import { useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  Bell,
  CheckCircle2,
  Clock,
  ExternalLink,
  History,
  Loader2,
  Plus,
  Power,
  Send,
  Trash2,
  X,
} from "lucide-react";
import {
  createReportSubscription,
  deleteReportSubscription,
  fetchReportSubscriptions,
  fetchSubscriptionLogs,
  runReportSubscription,
  updateReportSubscription,
} from "../lib/api";
import type { ReportDeliveryLog, ReportSubscription } from "../types/api";

interface ReportSubscriptionModalProps {
  open: boolean;
  reportId: string;
  reportTitle: string;
  onClose: () => void;
}

const CHANNEL_LABELS: Record<ReportSubscription["channel_type"], string> = {
  feishu: "飞书机器人",
  dingtalk: "钉钉机器人",
  wecom: "企业微信",
  webhook: "通用 Webhook",
  email: "邮件 (SMTP)",
};

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

const WEBHOOK_PLACEHOLDERS: Record<ReportSubscription["channel_type"], string> = {
  feishu: "https://open.feishu.cn/open-apis/bot/v2/hook/...",
  dingtalk: "https://oapi.dingtalk.com/robot/send?access_token=...",
  wecom: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...",
  webhook: "https://your-service.example.com/webhook/report",
  email: "ceo@company.com, ops@company.com",
};

function formatSchedule(sub: ReportSubscription): string {
  if (sub.schedule_kind === "interval") {
    return `每 ${sub.interval_minutes} 分钟`;
  }
  if (sub.schedule_kind === "weekly") {
    const wd = WEEKDAYS[sub.schedule_weekday ?? 0] ?? "周一";
    return `每${wd} ${sub.schedule_time}`;
  }
  return `每天 ${sub.schedule_time}`;
}

export function ReportSubscriptionModal({
  open,
  reportId,
  reportTitle,
  onClose,
}: ReportSubscriptionModalProps) {
  const [subs, setSubs] = useState<ReportSubscription[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [lastShareUrl, setLastShareUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("每日经营早报");
  const [channelType, setChannelType] = useState<ReportSubscription["channel_type"]>("feishu");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [secret, setSecret] = useState("");
  const [scheduleKind, setScheduleKind] = useState<ReportSubscription["schedule_kind"]>("daily");
  const [scheduleTime, setScheduleTime] = useState("09:00");
  const [scheduleWeekday, setScheduleWeekday] = useState(0);
  const [intervalMinutes, setIntervalMinutes] = useState(60);
  const [onlyOnAnomaly, setOnlyOnAnomaly] = useState(false);

  const [expandedLogSubId, setExpandedLogSubId] = useState<string | null>(null);
  const [logsBySubId, setLogsBySubId] = useState<Record<string, ReportDeliveryLog[]>>({});

  const loadSubscriptions = async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchReportSubscriptions(reportId);
      setSubs(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载订阅规则失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open && reportId) {
      void loadSubscriptions();
      setNotice(null);
      setError(null);
      setLastShareUrl(null);
      setShowForm(false);
      setExpandedLogSubId(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, reportId]);

  if (!open) return null;

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !webhookUrl.trim()) {
      setError("请填写订阅名称和 Webhook 地址");
      return;
    }
    setBusyId("create");
    setError(null);
    setNotice(null);
    try {
      await createReportSubscription(reportId, {
        name: name.trim(),
        channel_type: channelType,
        webhook_url: webhookUrl.trim(),
        secret: secret.trim() || null,
        schedule_kind: scheduleKind,
        schedule_time: scheduleTime || "09:00",
        schedule_weekday: scheduleKind === "weekly" ? scheduleWeekday : null,
        interval_minutes: scheduleKind === "interval" ? Math.max(5, intervalMinutes) : 1440,
        only_on_anomaly: onlyOnAnomaly,
        is_enabled: true,
      });
      setWebhookUrl("");
      setSecret("");
      setShowForm(false);
      setNotice("已创建定时推送规则（Webhook 地址已加密保存）");
      await loadSubscriptions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建订阅失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggle = async (sub: ReportSubscription) => {
    setBusyId(sub.id);
    setError(null);
    setNotice(null);
    try {
      await updateReportSubscription(sub.id, { is_enabled: !sub.is_enabled });
      await loadSubscriptions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (sub: ReportSubscription) => {
    if (!window.confirm(`确定删除推送规则「${sub.name}」吗？`)) return;
    setBusyId(sub.id);
    setError(null);
    setNotice(null);
    try {
      await deleteReportSubscription(sub.id);
      setNotice(`已删除「${sub.name}」`);
      await loadSubscriptions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRunNow = async (sub: ReportSubscription) => {
    setBusyId(sub.id);
    setError(null);
    setNotice(null);
    setLastShareUrl(null);
    try {
      const res = await runReportSubscription(sub.id);
      if (res.status === "ok") {
        setNotice(`已立即完成零模型刷新并推送：${res.summary_text}`);
        setLastShareUrl(res.share_url || null);
      } else if (res.status === "skipped") {
        setNotice(res.summary_text);
      } else {
        setError(res.summary_text || "推送失败");
      }
      await loadSubscriptions();
      const logs = await fetchSubscriptionLogs(sub.id);
      setLogsBySubId((prev) => ({ ...prev, [sub.id]: logs }));
      setExpandedLogSubId(sub.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "测试推送失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleLogs = async (subId: string) => {
    if (expandedLogSubId === subId) {
      setExpandedLogSubId(null);
      return;
    }
    setExpandedLogSubId(subId);
    try {
      const logs = await fetchSubscriptionLogs(subId);
      setLogsBySubId((prev) => ({ ...prev, [subId]: logs }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载推送日志失败");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
              <Bell className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold text-slate-900">
                定时刷新与消息推送
              </h2>
              <p className="truncate text-[11px] text-slate-500">
                报表：{reportTitle}（复用零模型刷新，自动推群机器人）
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          <div className="flex items-start gap-2 rounded-lg border border-indigo-200 bg-indigo-50/70 px-3 py-2 text-[11px] leading-relaxed text-indigo-800">
            <ExternalLink className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-600" />
            <span>
              每次推送自动生成并附带<strong>只读交互式看板分享链接</strong>（默认 7 天有效、自动隐藏 SQL）；
              飞书以卡片按钮呈现，钉钉/企微以 Markdown 链接呈现，通用 Webhook 附带 <code className="rounded bg-indigo-100 px-1 py-0.5 font-mono text-[10px]">share_url</code> 字段。
            </span>
          </div>
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
              <div className="flex items-start gap-2">
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{notice}</span>
              </div>
              {lastShareUrl && (
                <a
                  href={lastShareUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-emerald-300 bg-white px-2 py-0.5 text-[11px] font-medium text-emerald-700 hover:bg-emerald-100"
                >
                  <ExternalLink className="h-3 w-3" />
                  打开本次推送的只读看板
                </a>
              )}
            </div>
          )}

          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-600">
              已配置规则（{subs.length} 条）
            </span>
            <button
              type="button"
              onClick={() => setShowForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              {showForm ? "收起表单" : "新增推送规则"}
            </button>
          </div>

          {showForm && (
            <form
              onSubmit={(e) => void handleCreate(e)}
              className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    规则名称
                  </label>
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="如：每日经营早报"
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    推送渠道
                  </label>
                  <select
                    value={channelType}
                    onChange={(e) =>
                      setChannelType(e.target.value as ReportSubscription["channel_type"])
                    }
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  >
                    <option value="feishu">飞书群机器人（Feishu）</option>
                    <option value="dingtalk">钉钉群机器人（DingTalk）</option>
                    <option value="wecom">企业微信机器人（WeCom）</option>
                    <option value="webhook">通用 Webhook（HTTPS POST）</option>
                    <option value="email">邮件推送（SMTP HTML 早报）</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-700">
                  {channelType === "email"
                    ? "收件人邮箱（多个用逗号分隔，加密存储）"
                    : "Webhook 地址（加密存储，仅展示脱敏前缀）"}
                </label>
                <input
                  value={webhookUrl}
                  onChange={(e) => setWebhookUrl(e.target.value)}
                  placeholder={WEBHOOK_PLACEHOLDERS[channelType]}
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs outline-none focus:border-indigo-500"
                />
                {channelType === "email" && (
                  <p className="mt-1 text-[10px] text-slate-500">
                    需在后端 <code className="font-mono">.env</code> 配置 <code className="font-mono">SMTP_HOST</code> 等参数，邮件正文自动附带 HTML 摘要与只读看板按钮。
                  </p>
                )}
              </div>

              {channelType !== "email" && (
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    签名密钥 Secret（可选，飞书/钉钉加签或通用 Webhook HMAC）
                  </label>
                  <input
                    type="password"
                    value={secret}
                    onChange={(e) => setSecret(e.target.value)}
                    placeholder="留空则不加签"
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                </div>
              )}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    发送频率
                  </label>
                  <select
                    value={scheduleKind}
                    onChange={(e) =>
                      setScheduleKind(e.target.value as ReportSubscription["schedule_kind"])
                    }
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  >
                    <option value="daily">每天定时</option>
                    <option value="weekly">每周定时</option>
                    <option value="interval">固定间隔（分钟）</option>
                  </select>
                </div>

                {scheduleKind === "weekly" && (
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-700">
                      星期
                    </label>
                    <select
                      value={scheduleWeekday}
                      onChange={(e) => setScheduleWeekday(Number(e.target.value))}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                    >
                      {WEEKDAYS.map((w, i) => (
                        <option key={w} value={i}>
                          {w}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {scheduleKind === "interval" ? (
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-700">
                      间隔分钟数（≥5）
                    </label>
                    <input
                      type="number"
                      min={5}
                      max={10080}
                      value={intervalMinutes}
                      onChange={(e) => setIntervalMinutes(Number(e.target.value) || 60)}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                    />
                  </div>
                ) : (
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-700">
                      执行时间（北京时间）
                    </label>
                    <input
                      type="time"
                      value={scheduleTime}
                      onChange={(e) => setScheduleTime(e.target.value)}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                    />
                  </div>
                )}
              </div>

              <label className="flex items-center gap-2 text-xs text-slate-700">
                <input
                  type="checkbox"
                  checked={onlyOnAnomaly}
                  onChange={(e) => setOnlyOnAnomaly(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                仅在检测到数据异动预警时才推送（平时静默刷新，减少打扰）
              </label>

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setShowForm(false)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={busyId === "create"}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {busyId === "create" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  保存规则
                </button>
              </div>
            </form>
          )}

          {loading ? (
            <div className="flex items-center justify-center py-8 text-xs text-slate-400">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              正在加载...
            </div>
          ) : subs.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 py-8 text-center text-xs text-slate-500">
              暂未配置定时推送规则。点击上方「新增推送规则」，每天自动把最新 KPI 与异动预警送到群里。
            </div>
          ) : (
            <div className="space-y-2.5">
              {subs.map((sub) => {
                const isBusy = busyId === sub.id;
                const logs = logsBySubId[sub.id] || [];
                const showLogs = expandedLogSubId === sub.id;
                return (
                  <div
                    key={sub.id}
                    className={`rounded-xl border p-3.5 ${
                      sub.is_enabled
                        ? "border-slate-200 bg-white"
                        : "border-slate-200/70 bg-slate-50 opacity-75"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-xs font-semibold text-slate-900">{sub.name}</span>
                          <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                            {CHANNEL_LABELS[sub.channel_type]}
                          </span>
                          <span className="inline-flex items-center gap-0.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                            <Clock className="h-2.5 w-2.5" />
                            {formatSchedule(sub)}
                          </span>
                          {sub.only_on_anomaly && (
                            <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700">
                              仅异动推送
                            </span>
                          )}
                          {sub.last_status && (
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                sub.last_status === "ok"
                                  ? "bg-emerald-50 text-emerald-700"
                                  : sub.last_status === "skipped"
                                    ? "bg-slate-100 text-slate-600"
                                    : "bg-rose-50 text-rose-700"
                              }`}
                            >
                              上次：
                              {sub.last_status === "ok"
                                ? "成功"
                                : sub.last_status === "skipped"
                                  ? "跳过"
                                  : "失败"}
                            </span>
                          )}
                        </div>
                        <div className="mt-1 truncate font-mono text-[10px] text-slate-400">
                          {sub.webhook_preview}
                          {sub.has_secret ? " · 已启用签名" : ""}
                        </div>
                        <div className="mt-1 flex flex-wrap gap-3 text-[10px] text-slate-500">
                          {sub.next_run_at && (
                            <span>
                              下次执行：{new Date(sub.next_run_at).toLocaleString()}
                            </span>
                          )}
                          {sub.last_run_at && (
                            <span>
                              上次执行：{new Date(sub.last_run_at).toLocaleString()}
                            </span>
                          )}
                        </div>
                        {sub.last_error && (
                          <div className="mt-1 text-[10px] text-rose-600">{sub.last_error}</div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleRunNow(sub)}
                          className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                          title="立即刷新数据并发送一条测试消息"
                        >
                          {isBusy ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Send className="h-3 w-3" />
                          )}
                          立即推送
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleToggleLogs(sub.id)}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                        >
                          <History className="h-3 w-3" />
                          记录
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleToggle(sub)}
                          className="rounded-md border border-slate-200 bg-white p-1 text-slate-600 hover:bg-slate-50 disabled:opacity-50"
                          title={sub.is_enabled ? "暂停调度" : "启用调度"}
                        >
                          <Power
                            className={`h-3.5 w-3.5 ${
                              sub.is_enabled ? "text-emerald-600" : "text-slate-400"
                            }`}
                          />
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleDelete(sub)}
                          className="rounded-md border border-slate-200 bg-white p-1 text-slate-400 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600 disabled:opacity-50"
                          title="删除规则"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {showLogs && (
                      <div className="mt-3 space-y-1.5 border-t border-slate-100 pt-2.5">
                        {logs.length === 0 ? (
                          <div className="text-[11px] text-slate-400">暂无推送记录</div>
                        ) : (
                          logs.map((l) => (
                            <div
                              key={l.id}
                              className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-slate-50 px-2.5 py-1.5 text-[11px]"
                            >
                              <div className="flex min-w-0 items-center gap-1.5">
                                <span
                                  className={`shrink-0 rounded px-1 py-0.5 text-[10px] font-medium ${
                                    l.status === "ok"
                                      ? "bg-emerald-100 text-emerald-700"
                                      : l.status === "skipped"
                                        ? "bg-slate-200 text-slate-600"
                                        : "bg-rose-100 text-rose-700"
                                  }`}
                                >
                                  {l.trigger === "manual" ? "手动" : "定时"}·
                                  {l.status === "ok"
                                    ? "成功"
                                    : l.status === "skipped"
                                      ? "跳过"
                                      : "失败"}
                                </span>
                                <span className="truncate text-slate-600" title={l.summary_text}>
                                  {l.summary_text}
                                </span>
                              </div>
                              <span className="shrink-0 font-mono text-[10px] text-slate-400">
                                {new Date(l.created_at).toLocaleString()}
                              </span>
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
