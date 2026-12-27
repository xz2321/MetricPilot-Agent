import { useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  BellRing,
  CheckCircle2,
  Clock,
  History,
  Loader2,
  Play,
  Plus,
  Power,
  Trash2,
  X,
} from "lucide-react";
import {
  ackMetricAlertEvent,
  createMetricAlert,
  deleteMetricAlert,
  fetchMetricAlertEvents,
  fetchMetricAlerts,
  runMetricAlert,
  updateMetricAlert,
} from "../lib/api";
import type {
  KnowledgeBaseSummary,
  MetricAlertEvent,
  MetricAlertRule,
} from "../types/api";
import type { MetricAlertPrefill } from "./MetricCatalogModal";

interface MetricAlertsModalProps {
  open: boolean;
  knowledgeBases: KnowledgeBaseSummary[];
  initialKbId: string;
  initialDraft?: MetricAlertPrefill | null;
  onClose: () => void;
  onChanged?: () => void;
}

const CHANNEL_LABELS: Record<MetricAlertRule["channel_type"], string> = {
  feishu: "飞书机器人",
  dingtalk: "钉钉机器人",
  wecom: "企业微信",
  webhook: "通用 Webhook",
  email: "邮件 (SMTP)",
};

const TARGET_PLACEHOLDERS: Record<MetricAlertRule["channel_type"], string> = {
  feishu: "https://open.feishu.cn/open-apis/bot/v2/hook/...",
  dingtalk: "https://oapi.dingtalk.com/robot/send?access_token=...",
  wecom: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...",
  webhook: "https://your-service.example.com/webhook/alert",
  email: "ops@company.com, lead@company.com",
};

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  ok: { label: "正常", cls: "bg-emerald-50 text-emerald-700" },
  triggered: { label: "已触发告警", cls: "bg-rose-100 text-rose-700" },
  cooldown: { label: "冷却静默", cls: "bg-amber-50 text-amber-700" },
  error: { label: "检测异常", cls: "bg-rose-50 text-rose-600" },
};

const SEVERITY_BADGE: Record<MetricAlertRule["severity"], { label: string; cls: string }> = {
  critical: { label: "严重", cls: "bg-rose-600 text-white" },
  warning: { label: "警告", cls: "bg-amber-500 text-white" },
  info: { label: "提示", cls: "bg-sky-500 text-white" },
};

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

export function MetricAlertsModal({
  open,
  knowledgeBases,
  initialKbId,
  initialDraft,
  onClose,
  onChanged,
}: MetricAlertsModalProps) {
  const [rules, setRules] = useState<MetricAlertRule[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [showForm, setShowForm] = useState(false);
  const [kbId, setKbId] = useState(initialKbId);
  const [name, setName] = useState("");
  const [metricLabel, setMetricLabel] = useState("");
  const [sqlQuery, setSqlQuery] = useState("");
  const [operator, setOperator] = useState<MetricAlertRule["operator"]>(">");
  const [threshold, setThreshold] = useState("15");
  const [unit, setUnit] = useState("%");
  const [severity, setSeverity] = useState<MetricAlertRule["severity"]>("warning");
  const [channelType, setChannelType] = useState<MetricAlertRule["channel_type"]>("feishu");
  const [target, setTarget] = useState("");
  const [secret, setSecret] = useState("");
  const [scheduleKind, setScheduleKind] = useState<MetricAlertRule["schedule_kind"]>("interval");
  const [scheduleTime, setScheduleTime] = useState("09:00");
  const [scheduleWeekday, setScheduleWeekday] = useState(0);
  const [intervalMinutes, setIntervalMinutes] = useState(60);
  const [cooldownMinutes, setCooldownMinutes] = useState(120);

  const [expandedRuleId, setExpandedRuleId] = useState<string | null>(null);
  const [eventsByRule, setEventsByRule] = useState<Record<string, MetricAlertEvent[]>>({});

  const loadRules = async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchMetricAlerts();
      setRules(list);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载告警规则失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    void loadRules();
    setNotice(null);
    setError(null);
    if (initialDraft) {
      setShowForm(true);
      setKbId(initialDraft.kbId || initialKbId || knowledgeBases[0]?.id || "");
      setName(initialDraft.name || "");
      setMetricLabel(initialDraft.metricLabel || "");
      setSqlQuery(initialDraft.sqlQuery || "");
    } else {
      setShowForm(false);
      setKbId(initialKbId || knowledgeBases[0]?.id || "");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialDraft]);

  if (!open) return null;

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    const thr = Number(threshold);
    if (!name.trim() || !sqlQuery.trim() || !target.trim() || !Number.isFinite(thr)) {
      setError("请完整填写规则名称、监测 SQL、有效阈值数字与推送目标");
      return;
    }
    setBusyId("create");
    setError(null);
    setNotice(null);
    try {
      await createMetricAlert({
        knowledge_base_id: kbId,
        name: name.trim(),
        metric_label: metricLabel.trim() || name.trim(),
        sql_query: sqlQuery.trim(),
        operator,
        threshold: thr,
        unit: unit.trim(),
        severity,
        channel_type: channelType,
        target: target.trim(),
        secret: secret.trim() || null,
        schedule_kind: scheduleKind,
        schedule_time: scheduleTime || "09:00",
        schedule_weekday: scheduleKind === "weekly" ? scheduleWeekday : null,
        interval_minutes: Math.max(5, intervalMinutes),
        cooldown_minutes: Math.max(0, cooldownMinutes),
        is_enabled: true,
      });
      setName("");
      setMetricLabel("");
      setSqlQuery("");
      setTarget("");
      setSecret("");
      setShowForm(false);
      setNotice("已创建指标阈值告警规则（SQL 已通过只读安全校验，推送目标已加密保存）");
      await loadRules();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建告警规则失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleRunNow = async (rule: MetricAlertRule) => {
    setBusyId(rule.id);
    setError(null);
    setNotice(null);
    try {
      const ev = await runMetricAlert(rule.id);
      if (ev.status === "error") {
        setError(ev.summary_text || "检测失败");
      } else {
        setNotice(ev.summary_text);
      }
      await loadRules();
      const events = await fetchMetricAlertEvents(rule.id);
      setEventsByRule((prev) => ({ ...prev, [rule.id]: events }));
      setExpandedRuleId(rule.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "立即检测失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggle = async (rule: MetricAlertRule) => {
    setBusyId(rule.id);
    try {
      await updateMetricAlert(rule.id, { is_enabled: !rule.is_enabled });
      await loadRules();
    } catch (err) {
      setError(err instanceof Error ? err.message : "切换状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (rule: MetricAlertRule) => {
    if (!window.confirm(`确定删除告警规则「${rule.name}」吗？`)) return;
    setBusyId(rule.id);
    try {
      await deleteMetricAlert(rule.id);
      setNotice(`已删除「${rule.name}」`);
      await loadRules();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleEvents = async (ruleId: string) => {
    if (expandedRuleId === ruleId) {
      setExpandedRuleId(null);
      return;
    }
    setExpandedRuleId(ruleId);
    try {
      const events = await fetchMetricAlertEvents(ruleId);
      setEventsByRule((prev) => ({ ...prev, [ruleId]: events }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载告警记录失败");
    }
  };

  const handleAckEvent = async (ruleId: string, eventId: string) => {
    try {
      await ackMetricAlertEvent(eventId);
      const events = await fetchMetricAlertEvents(ruleId);
      setEventsByRule((prev) => ({ ...prev, [ruleId]: events }));
      await loadRules();
    } catch (err) {
      setError(err instanceof Error ? err.message : "确认告警失败");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        className="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-50 text-amber-600">
              <BellRing className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900">自定义指标阈值告警（主动盯盘）</h2>
              <p className="text-[11px] text-slate-500">
                定时零模型执行只读 SQL 监测核心指标，越界自动推送飞书 / 钉钉 / 企微 / Webhook / 邮件（带冷却防刷屏）
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="关闭告警窗口"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
              <span className="inline-flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                {notice}
              </span>
              <button type="button" onClick={() => setNotice(null)} className="text-emerald-600 hover:text-emerald-800">
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-600">
              已配置告警规则（{rules.length} 条）
            </span>
            <button
              type="button"
              onClick={() => setShowForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              {showForm ? "收起表单" : "新增告警规则"}
            </button>
          </div>

          {showForm && (
            <form
              onSubmit={(e) => void handleCreate(e)}
              className="space-y-3 rounded-xl border border-amber-200 bg-amber-50/40 p-4"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">规则名称</label>
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="如：抖音渠道退款率超标预警"
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">所属知识库</label>
                  <select
                    value={kbId}
                    onChange={(e) => setKbId(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none focus:border-indigo-500"
                  >
                    {knowledgeBases.map((kb) => (
                      <option key={kb.id} value={kb.id}>
                        {kb.name} ({kb.dialect})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[11px] font-medium text-slate-700">
                  监测 SQL（仅允许单条只读 SELECT，首行首个数字字段用于阈值比较）
                </label>
                <textarea
                  value={sqlQuery}
                  onChange={(e) => setSqlQuery(e.target.value)}
                  rows={3}
                  placeholder="SELECT ROUND(SUM(refund_amount)*100.0/NULLIF(SUM(gmv),0), 2) AS refund_rate FROM fact_orders"
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-[11px] outline-none focus:border-indigo-500"
                  spellCheck={false}
                />
              </div>

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">触发条件</label>
                  <select
                    value={operator}
                    onChange={(e) => setOperator(e.target.value as MetricAlertRule["operator"])}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value=">">&gt; 大于</option>
                    <option value=">=">&gt;= 大于等于</option>
                    <option value="<">&lt; 小于</option>
                    <option value="<=">&lt;= 小于等于</option>
                    <option value="==">== 等于</option>
                    <option value="!=">!= 不等于</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">阈值</label>
                  <input
                    type="number"
                    step="any"
                    value={threshold}
                    onChange={(e) => setThreshold(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">单位（可选）</label>
                  <input
                    value={unit}
                    onChange={(e) => setUnit(e.target.value)}
                    placeholder="% / 元 / 单"
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">告警级别</label>
                  <select
                    value={severity}
                    onChange={(e) => setSeverity(e.target.value as MetricAlertRule["severity"])}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="critical">严重 (Critical)</option>
                    <option value="warning">警告 (Warning)</option>
                    <option value="info">提示 (Info)</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">检测频率</label>
                  <select
                    value={scheduleKind}
                    onChange={(e) => setScheduleKind(e.target.value as MetricAlertRule["schedule_kind"])}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="interval">固定间隔（分钟）</option>
                    <option value="daily">每天定时</option>
                    <option value="weekly">每周定时</option>
                  </select>
                </div>
                {scheduleKind === "interval" ? (
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-700">间隔分钟</label>
                    <input
                      type="number"
                      min={5}
                      max={10080}
                      value={intervalMinutes}
                      onChange={(e) => setIntervalMinutes(Number(e.target.value))}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                    />
                  </div>
                ) : (
                  <div className="flex gap-2">
                    {scheduleKind === "weekly" && (
                      <select
                        value={scheduleWeekday}
                        onChange={(e) => setScheduleWeekday(Number(e.target.value))}
                        className="w-20 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                      >
                        {WEEKDAYS.map((wd, idx) => (
                          <option key={wd} value={idx}>
                            {wd}
                          </option>
                        ))}
                      </select>
                    )}
                    <input
                      type="time"
                      value={scheduleTime}
                      onChange={(e) => setScheduleTime(e.target.value)}
                      className="flex-1 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                    />
                  </div>
                )}
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    防刷屏冷却（分钟）
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={10080}
                    value={cooldownMinutes}
                    onChange={(e) => setCooldownMinutes(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">通知渠道</label>
                  <select
                    value={channelType}
                    onChange={(e) => setChannelType(e.target.value as MetricAlertRule["channel_type"])}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                  >
                    <option value="feishu">飞书机器人</option>
                    <option value="dingtalk">钉钉机器人</option>
                    <option value="wecom">企业微信</option>
                    <option value="webhook">通用 Webhook</option>
                    <option value="email">邮件 (SMTP)</option>
                  </select>
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    {channelType === "email" ? "收件人邮箱（逗号分隔）" : "Webhook 地址（加密存储）"}
                  </label>
                  <input
                    value={target}
                    onChange={(e) => setTarget(e.target.value)}
                    placeholder={TARGET_PLACEHOLDERS[channelType]}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs"
                  />
                </div>
              </div>

              {channelType !== "email" && (
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-slate-700">
                    加签密钥 Secret（可选）
                  </label>
                  <input
                    type="password"
                    value={secret}
                    onChange={(e) => setSecret(e.target.value)}
                    placeholder="留空则不加签"
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs"
                  />
                </div>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setShowForm(false)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={busyId === "create"}
                  className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-amber-500 disabled:opacity-50"
                >
                  {busyId === "create" && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  保存告警规则
                </button>
              </div>
            </form>
          )}

          {loading ? (
            <div className="flex items-center justify-center py-10 text-xs text-slate-400">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              加载告警规则中...
            </div>
          ) : rules.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-xs text-slate-400">
              还没有配置任何指标阈值告警规则，也可以在「指标目录」里一键导入官方指标公式。
            </div>
          ) : (
            <div className="space-y-3">
              {rules.map((rule) => {
                const st = rule.last_status ? STATUS_BADGE[rule.last_status] : null;
                const sev = SEVERITY_BADGE[rule.severity] || SEVERITY_BADGE.warning;
                const isExpanded = expandedRuleId === rule.id;
                const events = eventsByRule[rule.id] || [];
                return (
                  <div
                    key={rule.id}
                    className="rounded-xl border border-slate-200 bg-white p-3.5 shadow-2xs"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${sev.cls}`}>
                            {sev.label}
                          </span>
                          <span className="text-xs font-semibold text-slate-900">{rule.name}</span>
                          {rule.unread_count > 0 && (
                            <span className="rounded-full bg-rose-500 px-1.5 py-0.5 text-[10px] font-bold text-white">
                              {rule.unread_count} 条未读
                            </span>
                          )}
                          {st && (
                            <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${st.cls}`}>
                              {st.label}
                            </span>
                          )}
                          {!rule.is_enabled && (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                              已暂停
                            </span>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                          <span>知识库：{rule.kb_name || rule.knowledge_base_id}</span>
                          <span className="font-mono text-slate-700">
                            条件：{rule.operator} {rule.threshold}
                            {rule.unit}
                          </span>
                          <span>
                            {CHANNEL_LABELS[rule.channel_type]}：{rule.target_preview}
                          </span>
                          <span className="inline-flex items-center gap-1">
                            <Clock className="h-3 w-3" />
                            {rule.schedule_kind === "interval"
                              ? `每 ${rule.interval_minutes} 分钟`
                              : rule.schedule_kind === "weekly"
                                ? `每${WEEKDAYS[rule.schedule_weekday ?? 0]} ${rule.schedule_time}`
                                : `每天 ${rule.schedule_time}`}
                            · 冷却 {rule.cooldown_minutes}m
                          </span>
                        </div>
                        {rule.last_message && (
                          <div className="text-[11px] text-slate-600">{rule.last_message}</div>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          disabled={busyId === rule.id}
                          onClick={() => void handleRunNow(rule)}
                          className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                          title="立即执行检测（跳过冷却期）"
                        >
                          {busyId === rule.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Play className="h-3 w-3" />
                          )}
                          立即检测
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleToggleEvents(rule.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                        >
                          <History className="h-3 w-3" />
                          记录
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleToggle(rule)}
                          className="rounded-lg border border-slate-200 p-1 text-slate-500 hover:bg-slate-50"
                          title={rule.is_enabled ? "暂停规则" : "启用规则"}
                        >
                          <Power className={`h-3.5 w-3.5 ${rule.is_enabled ? "text-emerald-600" : "text-slate-400"}`} />
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDelete(rule)}
                          className="rounded-lg border border-slate-200 p-1 text-slate-400 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                          title="删除规则"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="mt-3 space-y-1.5 border-t border-slate-100 pt-2.5">
                        {events.length === 0 ? (
                          <div className="text-[11px] text-slate-400">暂无检测记录</div>
                        ) : (
                          events.map((ev) => {
                            const evSt = STATUS_BADGE[ev.status] || STATUS_BADGE.ok;
                            return (
                              <div
                                key={ev.id}
                                className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 text-[11px]"
                              >
                                <div className="flex min-w-0 flex-1 items-center gap-2">
                                  <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${evSt.cls}`}>
                                    {evSt.label}
                                  </span>
                                  <span className="truncate text-slate-700">{ev.summary_text}</span>
                                </div>
                                <div className="flex shrink-0 items-center gap-2 text-[10px] text-slate-400">
                                  <span>{ev.trigger === "manual" ? "手动" : "定时"}</span>
                                  <span>{new Date(ev.created_at).toLocaleString()}</span>
                                  {ev.status === "triggered" && !ev.is_acknowledged && (
                                    <button
                                      type="button"
                                      onClick={() => void handleAckEvent(rule.id, ev.id)}
                                      className="rounded border border-indigo-200 bg-white px-1.5 py-0.5 font-medium text-indigo-700 hover:bg-indigo-50"
                                    >
                                      确认已读
                                    </button>
                                  )}
                                </div>
                              </div>
                            );
                          })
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
