import { useEffect, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Loader2,
  Plus,
  Power,
  RefreshCw,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  XCircle,
} from "lucide-react";
import {
  createGoldenSqlExample,
  deleteGoldenSqlExample,
  fetchGoldenSqlExamples,
  fetchQueryFeedbacks,
  reviewQueryFeedback,
  updateGoldenSqlExample,
} from "../lib/api";
import type {
  GoldenSqlExample,
  KnowledgeBaseSummary,
  QueryFeedbackItem,
  QueryFeedbackStats,
} from "../types/api";

interface AdminFeedbackTabProps {
  knowledgeBases: KnowledgeBaseSummary[];
  onStatsLoaded?: (stats: QueryFeedbackStats) => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}

export function AdminFeedbackTab({
  knowledgeBases,
  onStatsLoaded,
  onError,
  onNotice,
}: AdminFeedbackTabProps) {
  const [subTab, setSubTab] = useState<"reviews" | "golden">("reviews");
  const [stats, setStats] = useState<QueryFeedbackStats | null>(null);
  const [feedbacks, setFeedbacks] = useState<QueryFeedbackItem[]>([]);
  const [statusFilter, setStatusFilter] = useState("pending");
  const [kbFilter, setKbFilter] = useState("");
  const [goldens, setGoldens] = useState<GoldenSqlExample[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  const [reviewingId, setReviewingId] = useState<string | null>(null);
  const [reviewQuestion, setReviewQuestion] = useState("");
  const [reviewSql, setReviewSql] = useState("");
  const [reviewRule, setReviewRule] = useState("");

  const [showNewGolden, setShowNewGolden] = useState(false);
  const [newKbId, setNewKbId] = useState(knowledgeBases[0]?.id || "");
  const [newQuestion, setNewQuestion] = useState("");
  const [newSql, setNewSql] = useState("");
  const [newRule, setNewRule] = useState("");

  const loadAll = async (opts?: { status?: string; kbId?: string }) => {
    setLoading(true);
    try {
      const targetStatus = opts?.status ?? statusFilter;
      const targetKb = opts?.kbId ?? kbFilter;
      const [fbRes, goldList] = await Promise.all([
        fetchQueryFeedbacks({
          status: targetStatus || undefined,
          knowledge_base_id: targetKb || undefined,
          limit: 80,
        }),
        fetchGoldenSqlExamples(targetKb || undefined),
      ]);
      setStats(fbRes.stats);
      setFeedbacks(fbRes.items);
      setGoldens(goldList);
      onStatsLoaded?.(fbRes.stats);
    } catch (err) {
      onError(err instanceof Error ? err.message : "加载反馈与黄金案例失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!newKbId && knowledgeBases.length > 0) {
      setNewKbId(knowledgeBases[0].id);
    }
  }, [knowledgeBases, newKbId]);

  const openReview = (item: QueryFeedbackItem) => {
    setReviewingId(item.id);
    setReviewQuestion(item.query_text || "");
    setReviewSql(item.expected_sql || item.generated_sql || "");
    setReviewRule(item.correction_note || "");
  };

  const handleReview = async (item: QueryFeedbackItem, action: "approve" | "reject") => {
    setBusyId(item.id);
    onError(null);
    onNotice(null);
    try {
      await reviewQueryFeedback(item.id, {
        action,
        question: action === "approve" ? reviewQuestion.trim() || item.query_text : undefined,
        sql: action === "approve" ? reviewSql.trim() || item.expected_sql || item.generated_sql : undefined,
        business_rule: action === "approve" ? reviewRule.trim() : "",
      });
      setReviewingId(null);
      onNotice(action === "approve" ? "已审核通过并收录至黄金 SQL 案例库" : "已驳回该条反馈");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "审核操作失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateGolden = async (e: FormEvent) => {
    e.preventDefault();
    if (!newKbId || !newQuestion.trim() || !newSql.trim()) {
      onError("请填写知识库、典型问题和标准 SQL");
      return;
    }
    setBusyId("create-golden");
    onError(null);
    onNotice(null);
    try {
      await createGoldenSqlExample({
        knowledge_base_id: newKbId,
        question: newQuestion.trim(),
        sql: newSql.trim(),
        business_rule: newRule.trim(),
        is_active: true,
      });
      setNewQuestion("");
      setNewSql("");
      setNewRule("");
      setShowNewGolden(false);
      onNotice("已新增黄金 SQL 案例并同步向量索引");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "新增黄金案例失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleGolden = async (g: GoldenSqlExample) => {
    setBusyId(g.id);
    onError(null);
    try {
      await updateGoldenSqlExample(g.id, { is_active: !g.is_active });
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "更新状态失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteGolden = async (g: GoldenSqlExample) => {
    if (!window.confirm("确定删除该条黄金 SQL 案例吗？")) return;
    setBusyId(g.id);
    onError(null);
    try {
      await deleteGoldenSqlExample(g.id);
      onNotice("已删除黄金 SQL 案例");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4">
      {stats && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-3">
            <div className="text-[11px] text-amber-700">待审核反馈</div>
            <div className="mt-1 text-lg font-bold text-amber-900">{stats.pending_count}</div>
          </div>
          <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3">
            <div className="text-[11px] text-emerald-700">正向点赞</div>
            <div className="mt-1 text-lg font-bold text-emerald-800">{stats.up_count}</div>
          </div>
          <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-3">
            <div className="text-[11px] text-rose-700">口径纠偏</div>
            <div className="mt-1 text-lg font-bold text-rose-800">{stats.down_count}</div>
          </div>
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-3">
            <div className="text-[11px] text-indigo-700">生效黄金案例</div>
            <div className="mt-1 text-lg font-bold text-indigo-800">{stats.golden_count}</div>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-lg bg-slate-100 p-1">
          <button
            type="button"
            onClick={() => setSubTab("reviews")}
            className={`rounded-md px-3 py-1 text-xs font-medium transition ${
              subTab === "reviews"
                ? "bg-white text-indigo-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            用户反馈审核（{feedbacks.length}）
          </button>
          <button
            type="button"
            onClick={() => setSubTab("golden")}
            className={`rounded-md px-3 py-1 text-xs font-medium transition ${
              subTab === "golden"
                ? "bg-white text-indigo-700 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            黄金 SQL 案例库（{goldens.length}）
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={kbFilter}
            onChange={(e) => {
              const v = e.target.value;
              setKbFilter(v);
              void loadAll({ kbId: v });
            }}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 outline-none"
          >
            <option value="">全部知识库</option>
            {knowledgeBases.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name}
              </option>
            ))}
          </select>

          {subTab === "reviews" && (
            <select
              value={statusFilter}
              onChange={(e) => {
                const v = e.target.value;
                setStatusFilter(v);
                void loadAll({ status: v });
              }}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 outline-none"
            >
              <option value="pending">仅看待审核</option>
              <option value="approved">已收录</option>
              <option value="rejected">已驳回</option>
              <option value="">全部状态</option>
            </select>
          )}

          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </button>

          {subTab === "golden" && (
            <button
              type="button"
              onClick={() => setShowNewGolden((v) => !v)}
              className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              {showNewGolden ? "收起表单" : "新增黄金案例"}
            </button>
          )}
        </div>
      </div>

      {subTab === "reviews" ? (
        feedbacks.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-xs text-slate-500">
            当前筛选条件下暂无反馈记录。
          </div>
        ) : (
          <div className="space-y-2.5">
            {feedbacks.map((item) => {
              const isReviewing = reviewingId === item.id;
              const isBusy = busyId === item.id;
              return (
                <div
                  key={item.id}
                  className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          item.rating === "up"
                            ? "bg-emerald-50 text-emerald-700"
                            : "bg-amber-50 text-amber-700"
                        }`}
                      >
                        {item.rating === "up" ? (
                          <ThumbsUp className="h-2.5 w-2.5" />
                        ) : (
                          <ThumbsDown className="h-2.5 w-2.5" />
                        )}
                        {item.rating === "up" ? "点赞" : "纠偏"}
                      </span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                        {item.kb_name || item.knowledge_base_id}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        提交人：{item.username || "未知"}
                      </span>
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                          item.status === "approved"
                            ? "bg-indigo-50 text-indigo-700"
                            : item.status === "rejected"
                              ? "bg-slate-100 text-slate-500"
                              : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        {item.status === "approved"
                          ? "已收录"
                          : item.status === "rejected"
                            ? "已驳回"
                            : "待审核"}
                      </span>
                    </div>

                    {item.status === "pending" && !isReviewing && (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => openReview(item)}
                          className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-indigo-500"
                        >
                          <Sparkles className="h-3 w-3" />
                          审核收录
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleReview(item, "reject")}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
                        >
                          <XCircle className="h-3 w-3" />
                          驳回
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="text-xs font-medium text-slate-900">
                    问题：{item.query_text || "（未记录问题文本）"}
                  </div>
                  {item.correction_note && (
                    <div className="rounded-md bg-amber-50/70 px-2.5 py-1.5 text-xs text-amber-900">
                      用户纠偏说明：{item.correction_note}
                    </div>
                  )}
                  {(item.expected_sql || item.generated_sql) && (
                    <pre className="max-h-28 overflow-auto rounded-lg bg-slate-900 p-2.5 font-mono text-[10px] text-slate-100">
                      {item.expected_sql || item.generated_sql}
                    </pre>
                  )}

                  {isReviewing && (
                    <div className="space-y-2 rounded-lg border border-indigo-200 bg-indigo-50/40 p-3">
                      <input
                        value={reviewQuestion}
                        onChange={(e) => setReviewQuestion(e.target.value)}
                        placeholder="典型业务问题"
                        className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
                      />
                      <textarea
                        rows={4}
                        value={reviewSql}
                        onChange={(e) => setReviewSql(e.target.value)}
                        placeholder="标准只读 SQL（入库前将执行 sqlglot 安全校验）"
                        className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 font-mono text-[11px] outline-none focus:border-indigo-500"
                      />
                      <input
                        value={reviewRule}
                        onChange={(e) => setReviewRule(e.target.value)}
                        placeholder="口径说明（可选，会参与向量检索）"
                        className="w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-indigo-500"
                      />
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setReviewingId(null)}
                          className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-600"
                        >
                          取消
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleReview(item, "approve")}
                          className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          {isBusy ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <CheckCircle2 className="h-3.5 w-3.5" />
                          )}
                          通过并收录
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )
      ) : (
        <div className="space-y-3">
          {showNewGolden && (
            <form
              onSubmit={(e) => void handleCreateGolden(e)}
              className="space-y-2.5 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4"
            >
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <select
                  value={newKbId}
                  onChange={(e) => setNewKbId(e.target.value)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none"
                >
                  {knowledgeBases.map((kb) => (
                    <option key={kb.id} value={kb.id}>
                      {kb.name}
                    </option>
                  ))}
                </select>
                <input
                  value={newRule}
                  onChange={(e) => setNewRule(e.target.value)}
                  placeholder="口径备注（可选，如：剔除已取消订单）"
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none"
                />
              </div>
              <input
                value={newQuestion}
                onChange={(e) => setNewQuestion(e.target.value)}
                placeholder="典型业务问题，如：统计各渠道复购率"
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs outline-none"
              />
              <textarea
                rows={4}
                value={newSql}
                onChange={(e) => setNewSql(e.target.value)}
                placeholder="SELECT ...（仅支持单条只读 SQL，入库前自动校验表白名单）"
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-[11px] outline-none"
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowNewGolden(false)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={busyId === "create-golden"}
                  className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {busyId === "create-golden" && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  保存并同步向量
                </button>
              </div>
            </form>
          )}

          {goldens.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-xs text-slate-500">
              暂无黄金 SQL 案例。审核通过用户反馈或手动新增后，SQL Agent 遇到相似提问会自动复用！
            </div>
          ) : (
            <div className="space-y-2.5">
              {goldens.map((g) => (
                <div
                  key={g.id}
                  className={`rounded-xl border p-3.5 space-y-2 ${
                    g.is_active
                      ? "border-slate-200 bg-white"
                      : "border-slate-200/70 bg-slate-50 opacity-70"
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs font-semibold text-slate-900">{g.question}</span>
                      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700">
                        {g.kb_name || g.knowledge_base_id}
                      </span>
                      <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] text-emerald-700">
                        命中 {g.hit_count} 次
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        disabled={busyId === g.id}
                        onClick={() => void handleToggleGolden(g)}
                        className="rounded-md border border-slate-200 bg-white p-1 text-slate-600 hover:bg-slate-50"
                        title={g.is_active ? "停用" : "启用"}
                      >
                        <Power
                          className={`h-3.5 w-3.5 ${
                            g.is_active ? "text-emerald-600" : "text-slate-400"
                          }`}
                        />
                      </button>
                      <button
                        type="button"
                        disabled={busyId === g.id}
                        onClick={() => void handleDeleteGolden(g)}
                        className="rounded-md border border-slate-200 bg-white p-1 text-slate-400 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600"
                        title="删除"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  {g.business_rule && (
                    <div className="text-[11px] text-slate-600">口径说明：{g.business_rule}</div>
                  )}
                  <pre className="max-h-28 overflow-auto rounded-lg bg-slate-900 p-2.5 font-mono text-[10px] text-slate-100">
                    {g.sql}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
